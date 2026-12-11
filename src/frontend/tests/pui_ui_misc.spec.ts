/**
 * Tests for miscellaneous user interface behaviour:
 * - Server selection on the login page
 * - Unsaved changes guard when switching panels
 * - Global search options
 */

import { createApi } from './api.js';
import { expect, generateUUID, test } from './baseFixtures.js';
import { loginUrl } from './defaults.js';
import { navigate } from './helpers.js';
import { doCachedLogin } from './login.js';

test('Login - Server Selector', async ({ page }) => {
  await navigate(page, loginUrl);
  await page.getByRole('textbox', { name: 'login-username' }).waitFor();

  // Open the server selector (only available in development / demo mode)
  await page.locator('button:has(.tabler-icon-server)').click();
  await page.getByText('Select Server').waitFor();

  // Server information is displayed
  await page.getByText('Plugins').first().waitFor();
  await page.getByText('Worker', { exact: true }).first().waitFor();

  // Edit the list of available hosts
  await page.locator('button:has(.tabler-icon-edit)').click();
  await page.getByText('Edit host options').first().waitFor();
  await page.getByRole('button', { name: 'Add Host' }).click();
  await page.getByPlaceholder('Host').last().fill('http://localhost:8001');
  await page.getByPlaceholder('Name').last().fill('Playwright Host');
  await page.getByRole('button', { name: 'Save' }).click();

  // The new host is now available for selection
  await page.getByText('Plugins').first().waitFor();

  // Save the (unchanged) host selection, and return to the login form
  await page.locator('button:has(.tabler-icon-circle-check)').click();
  await page.getByRole('textbox', { name: 'login-username' }).waitFor();
});

test('Panels - Unsaved Changes', async ({ browser }) => {
  // Create a note to edit
  const api = await createApi({});
  const title = `PW Panel Note ${generateUUID().slice(0, 8)}`;
  const note = await (
    await api.post('note/', {
      data: { model_type: 'part', model_id: 82, title, content: '<p>x</p>' }
    })
  ).json();

  try {
    const page = await doCachedLogin(browser, {
      url: `part/82/notes?note=${title.toLowerCase().replace(/[^a-z0-9]/g, '-')}`
    });

    // Make an unsaved change to the note
    await page.getByRole('button', { name: 'edit-note' }).click();
    await page.locator('.tiptap.ProseMirror').first().focus();
    await page.keyboard.press('End');
    await page.keyboard.type(' unsaved');
    await page.getByText('Unsaved Changes').waitFor();

    // Attempt to switch panels - the user is asked to confirm
    await page.getByRole('tab', { name: 'Part Details', exact: true }).click();
    await page
      .getByText('You have unsaved changes. Are you sure you want to leave')
      .waitFor();
    await page.getByRole('button', { name: 'Stay' }).click();
    await expect(page).toHaveURL(/\/notes/);

    // Confirm leaving the panel
    await page.getByRole('tab', { name: 'Part Details', exact: true }).click();
    await page.getByRole('button', { name: 'Leave' }).click();
    await expect(page).toHaveURL(/\/details/);

    // Collapse and expand the panel list
    const sidebarToggle = page
      .locator('button:has(svg[class*="tabler-icon-layout-sidebar"])')
      .first();
    await sidebarToggle.click();
    await page.getByText('Expand panels').waitFor();
    await sidebarToggle.click();
    await page
      .getByRole('tab', { name: 'Part Details', exact: true })
      .waitFor();
  } finally {
    await api.delete(`note/${note.pk}/`);
    await api.dispose();
  }
});

test('Search - Options', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  await page.getByLabel('open-search').click();
  const input = page.getByLabel('global-search-input');
  await input.fill('widget');
  await page
    .getByText(/results/i)
    .first()
    .waitFor();

  // Toggle each of the search options (and restore them)
  const settings = page.locator('button:has(.tabler-icon-settings)');
  for (const option of ['Whole word search', 'Regex search', 'Notes search']) {
    for (let i = 0; i < 2; i++) {
      if (!(await page.getByLabel(option).isVisible())) {
        await settings.click();
      }
      await page.getByLabel(option).click();
      await page.waitForTimeout(250);
    }
  }

  // Refresh the search results
  await page.locator('button:has(.tabler-icon-refresh)').first().click();

  // View all results for a particular model type
  await page.getByLabel('view-all-results-part').click();
  await expect(page).toHaveURL(/\/part\/category\/index\/parts/);

  // Clear the search input
  await page.getByLabel('open-search').click();
  await page.getByLabel('global-search-input').fill('xyzzy-no-results');
  await page.locator('.tabler-icon-backspace').click();
  await expect(page.getByLabel('global-search-input')).toHaveValue('');
});

test('Settings - Load Errors', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  // Global and user settings cannot be loaded
  await page.route(/\/api\/settings\/(global|user)\/(\?.*)?$/, (route) =>
    route.fulfill({
      status: 400,
      contentType: 'application/json',
      headers: {
        'access-control-allow-origin':
          route.request().headers()['origin'] ?? '*',
        'access-control-allow-credentials': 'true'
      },
      body: JSON.stringify({ detail: 'Settings unavailable' })
    })
  );

  // The user interface still loads
  await page.reload();
  await page.getByRole('tab', { name: 'Dashboard' }).waitFor();
  await page.waitForLoadState('networkidle');

  await page.unrouteAll();
  await page.reload();
  await page.getByRole('tab', { name: 'Dashboard' }).waitFor();
});

test('Search - Return Orders', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  // Search results for return orders are rendered with customer details
  await page.getByLabel('open-search').click();
  await page.getByLabel('global-search-input').fill('RMA-000');
  await page.getByText('Return Orders').first().waitFor();
  await page
    .getByText(/RMA-000\d/)
    .first()
    .waitFor();
});
