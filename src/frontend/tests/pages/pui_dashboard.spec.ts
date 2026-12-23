import type { Page } from '@playwright/test';
import { expect } from '@playwright/test';
import { createApi } from '../api.js';
import { test } from '../baseFixtures.js';
import { allaccessuser } from '../defaults.js';
import { doCachedLogin } from '../login.js';
import { setPluginState } from '../settings.js';

const resetDashboard = async (page: Page) => {
  await page.getByLabel('dashboard-menu').click();
  await page.getByRole('menuitem', { name: 'Clear Widgets' }).click();
};

test('Dashboard - Basic', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  // Reset dashboard widgets
  await resetDashboard(page);

  await page.getByText('Use the menu to add widgets').waitFor();

  // Let's add some widgets
  await page.getByLabel('dashboard-menu').click();
  await page.getByRole('menuitem', { name: 'Add Widget' }).click();
  await page.getByLabel('dashboard-widgets-filter-input').fill('overdue order');

  await page.getByLabel('add-widget-ovr-so').click();
  await page.getByLabel('add-widget-ovr-po').click();
  await page.getByLabel('dashboard-widgets-filter-input').fill('latest parts');
  await page.getByLabel('add-widget-latest-parts').click();

  await page.getByLabel('dashboard-widgets-filter-clear').click();

  // Close the widget
  await page.getByRole('banner').getByRole('button').click();

  await page.waitForTimeout(500);

  // Check that the widgets are visible
  await page.getByText('Overdue Sales Orders').waitFor();
  await page.getByText('Overdue Purchase Orders').waitFor();
  await page.getByText('Latest parts').waitFor();

  await expect(
    page.getByRole('link', { name: /Overdue Sales Orders/ })
  ).toHaveAttribute('href', /\/web\/sales\/index\/salesorders\?overdue=true$/);
  await expect(
    page.getByRole('link', { name: 'Latest parts' })
  ).toHaveAttribute(
    'href',
    /\/web\/part\/category\/index\/parts\?ordering=-id$/
  );

  // Let's remove one of the widgets
  await page.getByLabel('dashboard-menu').click();
  await page.getByRole('menuitem', { name: 'Remove Widgets' }).click();
  await page.getByLabel('remove-dashboard-item-ovr-so').click();

  // Accept the layout
  await page.getByLabel('dashboard-accept-layout').click();
});

test('Dashboard - Stocktake', async ({ browser }) => {
  // Trigger a "stocktake" report from the dashboard

  const page = await doCachedLogin(browser);

  // Reset dashboard widgets
  await resetDashboard(page);

  await page.getByLabel('dashboard-menu').click();
  await page.getByRole('menuitem', { name: 'Add Widget' }).click();
  await page.getByLabel('dashboard-widgets-filter-input').fill('stocktake');
  await page.getByRole('button', { name: 'add-widget-stk' }).click();

  await page.waitForTimeout(100);
  await page.keyboard.press('Escape');

  await page.getByRole('button', { name: 'Generate Stocktake Report' }).click();

  await page.getByText('Select a category to include').waitFor();
  await page.getByRole('button', { name: 'Generate', exact: true }).waitFor();
});

test('Dashboard - Plugins', async ({ browser }) => {
  // Ensure that the "SampleUI" plugin is enabled
  await setPluginState({
    plugin: 'sampleui',
    state: true
  });

  const page = await doCachedLogin(browser);

  await resetDashboard(page);

  // Add a dashboard widget from the SampleUI plugin
  await page.getByLabel('dashboard-menu').click();
  await page.getByRole('menuitem', { name: 'Add Widget' }).click();
  await page.getByLabel('dashboard-widgets-filter-input').fill('sample');

  // Add the widget
  await page.getByLabel(/add-widget-p-sampleui-sample-/).click();

  // Close the widget
  await page.getByRole('banner').getByRole('button').click();

  await page.waitForTimeout(500);

  // Check that the widget is visible
  await page.getByRole('heading', { name: 'Sample Dashboard Item' }).waitFor();
  await page.getByText('Hello world! This is a sample').waitFor();
});

test('Dashboard - Preserve widget sizes', async ({ browser }) => {
  // Regression: addWidget previously snapped every existing widget back to
  // its minW/minH. Fix is in DashboardLayout.tsx::addWidget (overrideSize=false).
  const TARGET_W = 10;
  const TARGET_H = 6;

  const readLayouts = (page: Page) =>
    page.evaluate(() => {
      const raw = localStorage.getItem('session-settings');
      return raw ? (JSON.parse(raw)?.state?.layouts ?? {}) : {};
    });

  const user = allaccessuser;

  const page = await doCachedLogin(browser, {
    user: user
  });
  await resetDashboard(page);
  await page.getByText('Use the menu to add widgets').waitFor();

  // Adding a widget sends several profile PATCHes in quick succession.
  // Hold back the first one, so it reaches the server last unless the app
  // sends them in order (previously a stale value could win the race).
  let delayedPatch = false;
  let delayedPatchDone: () => void = () => {};
  const delayedPatchFinished = new Promise<void>((resolve) => {
    delayedPatchDone = resolve;
  });

  await page.route('**/api/user/me/profile/', async (route) => {
    if (route.request().method() !== 'PATCH' || delayedPatch) {
      await route.continue();
      return;
    }

    delayedPatch = true;
    await new Promise((resolve) => setTimeout(resolve, 1000));
    // Send it, and wait for the server to apply it
    const response = await route.fetch();
    await route.fulfill({ response });
    delayedPatchDone();
  });

  // Add widget A; this also persists to the backend user profile.
  await page.getByLabel('dashboard-menu').click();
  await page.getByRole('menuitem', { name: 'Add Widget' }).click();
  await page.getByLabel('dashboard-widgets-filter-input').fill('overdue order');
  await page.getByLabel('add-widget-ovr-so').click();
  await page.getByRole('banner').getByRole('button').click();
  await page.getByText('Overdue Sales Orders').waitFor();

  // Return the (w, h) of widget A for each breakpoint, or null if any
  // breakpoint is missing it
  const sizesOf = (layouts: Record<string, any[]>) => {
    const bps = Object.keys(layouts);
    if (bps.length == 0) return null;
    const sizes: Record<string, [number, number]> = {};
    for (const bp of bps) {
      const entry = (layouts[bp] ?? []).find((i: any) => i?.i === 'ovr-so');
      if (!entry) return null;
      sizes[bp] = [entry.w, entry.h];
    }
    return sizes;
  };

  const allTarget = (sizes: Record<string, [number, number]> | null) =>
    !!sizes &&
    Object.values(sizes).every(([w, h]) => w === TARGET_W && h === TARGET_H);

  // The grid layout is written to localStorage asynchronously, once the
  // widget has rendered - wait until it contains widget A
  await expect
    .poll(async () => sizesOf(await readLayouts(page)), { timeout: 10000 })
    .not.toBeNull();

  const api = await createApi({
    username: user.username,
    password: user.testcred
  });

  // Wait for the held-back PATCH (and so every PATCH from the app) to land,
  // so they can't race with (and overwrite) the PATCH below
  await delayedPatchFinished;
  await page.unrouteAll({ behavior: 'wait' });

  await expect
    .poll(
      async () => {
        const profile = await (await api.get('user/me/profile/')).json();
        const widgets = profile?.widgets?.widgets ?? [];
        return widgets.includes('ovr-so')
          ? sizesOf(profile?.widgets?.layouts ?? {})
          : null;
      },
      { timeout: 10000 }
    )
    .not.toBeNull();

  const current = await readLayouts(page);
  const inflated: Record<string, any[]> = {};
  for (const bp of Object.keys(current)) {
    inflated[bp] = current[bp].map((it: any) =>
      it?.i === 'ovr-so' ? { ...it, w: TARGET_W, h: TARGET_H } : it
    );
  }

  // Inflate widget A on the backend profile and reload. The auth flow on
  // page load rehydrates layouts from the profile, not localStorage, so a
  // localStorage-only edit would be wiped out on reload.
  // Retried as a block, in case a late PATCH from the page clobbers ours.
  await expect(async () => {
    const response = await api.patch('user/me/profile/', {
      data: {
        widgets: {
          widgets: ['ovr-so'],
          layouts: inflated
        }
      }
    });
    expect(response.ok()).toBeTruthy();

    await page.reload();
    await page.getByText('Overdue Sales Orders').waitFor();

    // Sanity: profile rehydration produced the inflated values.
    await expect
      .poll(async () => allTarget(sizesOf(await readLayouts(page))), {
        timeout: 5000
      })
      .toBe(true);
  }).toPass({ timeout: 30000 });

  await api.dispose();

  // Add widget B. With the bug, this clobbered widget A back to minW/minH.
  await page.getByLabel('dashboard-menu').click();
  await page.getByRole('menuitem', { name: 'Add Widget' }).click();
  await page.getByLabel('dashboard-widgets-filter-input').fill('overdue order');
  await page.getByLabel('add-widget-ovr-po').click();
  await page.getByRole('banner').getByRole('button').click();
  await page.getByText('Overdue Purchase Orders').waitFor();

  // addWidget updates the layouts in the same render that shows widget B,
  // so any reset of widget A has happened by now. Allow a short settle for
  // any follow-up layout callback from react-grid-layout.
  // Note: widget B itself is not written to the stored layouts until the
  // grid reports a layout change, so it can't be waited on here.
  await page.waitForTimeout(500);

  const finalSizes = sizesOf(await readLayouts(page));
  expect(finalSizes, 'ovr-so missing from layouts').not.toBeNull();

  for (const [bp, [w, h]] of Object.entries(finalSizes ?? {})) {
    expect(w, `${bp}: ovr-so width was reset`).toBe(TARGET_W);
    expect(h, `${bp}: ovr-so height was reset`).toBe(TARGET_H);
  }
});
