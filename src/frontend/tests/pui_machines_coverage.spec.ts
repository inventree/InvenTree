/**
 * Additional tests for the machine management UI (admin center):
 * machine type / driver detail drawers and the machine list table.
 */

import type { Page, Route } from '@playwright/test';
import { createApi } from './api';
import { expect, generateUUID, test } from './baseFixtures';
import { adminuser } from './defaults';
import {
  clickOnRowMenu,
  closeFilterDrawer,
  navigate,
  openFilterDrawer
} from './helpers';
import { doCachedLogin } from './login';
import { setPluginState } from './settings';

const PLUGIN = 'sample-printer-machine-plugin';
const DRIVER = 'sample-printer-driver';

// Ensure the sample machine plugin is active, and its driver is registered.
// Returns the original plugin state, so it can be restored afterwards.
async function enableSampleDriver(): Promise<boolean> {
  const api = await createApi({});
  try {
    const plugin = await (await api.get(`plugins/${PLUGIN}/`)).json();
    if (!plugin.active) {
      await setPluginState({ plugin: PLUGIN, state: true });
    }
    await expect
      .poll(
        async () => {
          const drivers = await (await api.get('machine/drivers/')).json();
          return drivers.map((d: any) => d.slug);
        },
        { timeout: 30000 }
      )
      .toContain(DRIVER);
    return plugin.active;
  } finally {
    await api.dispose();
  }
}

async function restorePluginState(wasActive: boolean) {
  if (!wasActive) {
    await setPluginState({ plugin: PLUGIN, state: false });
  }
}

// Return the accordion panel for the given admin-center machine section
const machineSection = (page: Page, name: string) =>
  page.getByRole('region', { name });

test('Machines - Type and Driver Drawers', async ({ browser }) => {
  const wasActive = await enableSampleDriver();

  try {
    const page = await doCachedLogin(browser, {
      user: adminuser,
      url: 'settings/admin/machine'
    });

    // Open the machine type drawer from the "Machine Types" table
    await page.getByRole('button', { name: 'Machine Types' }).click();
    await machineSection(page, 'Machine Types')
      .getByRole('cell', { name: 'Label Printer', exact: true })
      .click();
    await expect(page).toHaveURL(/machine\/type-label-printer/);

    const typeDrawer = page.getByRole('dialog');
    await typeDrawer.getByText('Machine Type Information').waitFor();
    await typeDrawer.getByText('label_printer.py').first().waitFor();

    // The drawer lists available drivers for this type (filtered table)
    const driverCell = typeDrawer.getByRole('cell', {
      name: 'Sample Label Printer Driver'
    });
    await driverCell.waitFor();
    await driverCell.click();

    // Machine driver drawer
    await expect(page).toHaveURL(/driver-sample-printer-driver/);
    const driverDrawer = page.getByRole('dialog').last();
    await driverDrawer.getByText('Machine driver information').waitFor();
    await driverDrawer.getByText('No errors reported').first().waitFor();

    // Refresh the driver information
    await driverDrawer
      .locator('.mantine-ActionIcon-root')
      .filter({ has: page.locator('.tabler-icon-refresh') })
      .first()
      .click();
    await driverDrawer.getByText('Label Printer').first().waitFor();

    // Unknown machine type / driver
    // Note: the drawers are rendered within the "Machine Types" panel
    await navigate(page, 'settings/admin/machine/type-not-a-real-type/');
    await page.getByRole('button', { name: 'Machine Types' }).click();
    await page.getByText('Machine type not found.').waitFor();
    await page.getByText('not-a-real-type').first().waitFor();

    await navigate(page, 'settings/admin/machine/driver-not-a-real-driver/');
    await page.getByRole('button', { name: 'Machine Types' }).click();
    await page.getByText('Machine driver not found.').waitFor();
    await page.getByText('not-a-real-driver').first().waitFor();
  } finally {
    await restorePluginState(wasActive);
  }
});

test('Machines - Machine Table and Drawer', async ({ browser }) => {
  const wasActive = await enableSampleDriver();
  const name = `pw-machine-${generateUUID().slice(0, 8)}`;
  const api = await createApi({});

  // Create an (inactive) machine via the API
  const response = await api.post('machine/', {
    data: {
      name,
      machine_type: 'label-printer',
      driver: DRIVER,
      active: false
    }
  });
  expect(response.ok()).toBeTruthy();
  const machine = await response.json();

  try {
    const page = await doCachedLogin(browser, {
      user: adminuser,
      url: 'settings/admin/machine'
    });

    const machines = machineSection(page, 'Machines');
    const cell = machines.getByRole('cell', { name, exact: true });
    await cell.waitFor();

    // Filter by machine type and driver
    await openFilterDrawer(page);
    await page.getByRole('button', { name: 'Add Filter' }).click();
    await page.getByPlaceholder('Select filter').fill('machine type');
    await page.getByRole('option', { name: 'Machine Type' }).click();
    await page.getByPlaceholder('Select filter value').click();
    await page.getByRole('option', { name: 'Label Printer' }).click();

    await page.getByRole('button', { name: 'Add Filter' }).click();
    await page.getByPlaceholder('Select filter').fill('driver');
    await page.getByRole('option', { name: 'Driver', exact: true }).click();
    await page.getByPlaceholder('Select filter value').click();
    await page
      .getByRole('option', { name: 'Sample Label Printer Driver' })
      .click();
    await closeFilterDrawer(page);
    await cell.waitFor();

    // Edit the machine from the row actions
    await clickOnRowMenu(cell);
    await page.getByRole('menuitem', { name: 'Edit' }).click();
    await page.getByLabel('text-field-name').fill(`${name}-x`);
    await page.getByRole('button', { name: 'Submit' }).click();
    const renamed = machines.getByRole('cell', {
      name: `${name}-x`,
      exact: true
    });
    await renamed.waitFor();

    // Open the machine drawer
    await renamed.click();
    await expect(page).toHaveURL(new RegExp(`machine-${machine.pk}`));
    const drawer = page.getByRole('dialog');
    await drawer.getByText('Machine Settings').first().waitFor();

    // Restart the machine from the drawer actions
    await drawer.getByLabel('action-menu-machine-actions').click();
    await page
      .getByRole('menuitem', { name: 'action-menu-machine-actions-restart' })
      .click();
    await page.getByText('Machine restarted').waitFor();

    // Edit the machine from the drawer
    await drawer.getByLabel('action-menu-machine-actions').click();
    await page
      .getByRole('menuitem', { name: 'action-menu-machine-actions-edit' })
      .click();
    await page.getByLabel('text-field-name').fill(name);
    await page.getByRole('button', { name: 'Submit' }).click();
    await drawer.getByText(name, { exact: true }).first().waitFor();

    // Delete the machine from the drawer
    await drawer.getByLabel('action-menu-machine-actions').click();
    await page
      .getByRole('menuitem', { name: 'action-menu-machine-actions-delete' })
      .click();
    await page.getByRole('button', { name: 'Delete' }).click();
    await page.getByText('Machine successfully deleted.').waitFor();
    await expect(page).not.toHaveURL(/machine-\d+/);
  } finally {
    await api.delete(`machine/${machine.pk}/`);
    await api.dispose();
    await restorePluginState(wasActive);
  }
});

// Fulfill a (cross-origin) API request with a JSON response
async function fulfillJson(route: Route, status: number, body: any) {
  const origin = route.request().headers()['origin'] ?? '*';
  await route.fulfill({
    status,
    contentType: 'application/json',
    headers: {
      'access-control-allow-origin': origin,
      'access-control-allow-credentials': 'true'
    },
    body: JSON.stringify(body)
  });
}

// Machine types, drivers and machines with errors / warnings (mocked API data)
test('Machines - Errors and Plugin Providers', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: 'settings/admin/home'
  });

  // Note: '99999' in the machine keys means that requests for these
  // (non-existent) machines are ignored by the console error check
  const machine = (pk: string, name: string, extra: any) => ({
    pk,
    name,
    machine_type: 'pw-type',
    driver: 'pw-driver',
    initialized: true,
    active: true,
    status: 100,
    status_model: 'LabelPrinterStatus',
    status_text: '',
    machine_errors: [],
    is_driver_available: true,
    restart_required: false,
    properties: [],
    ...extra
  });

  const machines = [
    machine('pw-99999-warning', 'PW Warning Machine', { status: 200 }),
    machine('pw-99999-error', 'PW Error Machine', {
      machine_errors: ['PW machine error']
    })
  ];

  const provider = { pk: 99999, name: 'PW Provider Plugin', slug: 'pw' };

  await page.route(/\/api\/machine\/types\/(\?.*)?$/, (route) =>
    fulfillJson(route, 200, [
      {
        slug: 'pw-type',
        name: 'PW Machine Type',
        description: 'Mocked machine type',
        provider_file: 'pw_type.py',
        provider_plugin: provider,
        is_builtin: false
      }
    ])
  );
  await page.route(/\/api\/machine\/drivers\/(\?.*)?$/, (route) =>
    fulfillJson(route, 200, [
      {
        slug: 'pw-driver',
        name: 'PW Machine Driver',
        description: 'Mocked machine driver',
        provider_file: 'pw_driver.py',
        provider_plugin: provider,
        is_builtin: false,
        machine_type: 'pw-type',
        driver_errors: ['PW driver error']
      }
    ])
  );
  await page.route(/\/api\/machine\/(\?.*)?$/, (route) =>
    fulfillJson(route, 200, machines)
  );
  await page.route(/\/api\/machine\/pw-99999-[a-z]+\/$/, (route) =>
    fulfillJson(
      route,
      200,
      machines.find((m) => route.request().url().includes(m.pk))
    )
  );
  await page.route(/\/api\/machine\/pw-99999-[a-z]+\/settings\//, (route) =>
    fulfillJson(route, 200, [])
  );

  await navigate(page, 'settings/admin/machine');

  // Machine with errors: open the drawer
  await machineSection(page, 'Machines')
    .getByRole('cell', { name: 'PW Warning Machine' })
    .waitFor();
  await machineSection(page, 'Machines')
    .getByRole('cell', { name: 'PW Error Machine' })
    .click();
  const drawer = page.getByRole('dialog');
  await drawer.getByText('PW machine error').waitFor();
  await navigate(page, 'settings/admin/machine');

  // Machine type provided by a plugin
  await page.getByRole('button', { name: 'Machine Types' }).click();
  await machineSection(page, 'Machine Types')
    .getByRole('cell', { name: 'PW Machine Type' })
    .click();
  await page.getByRole('dialog').getByText('PW Provider Plugin').waitFor();

  // Driver (with errors) provided by a plugin
  await page
    .getByRole('dialog')
    .getByRole('cell', { name: 'PW Machine Driver' })
    .click();
  await expect(page).toHaveURL(/driver-pw-driver/);
  const driverDrawer = page.getByRole('dialog').last();
  await driverDrawer.getByText('PW driver error').waitFor();
  await driverDrawer.getByText('PW Provider Plugin').waitFor();

  // Machines for this driver are listed (and link to the machine drawer)
  await driverDrawer.getByRole('cell', { name: 'PW Warning Machine' }).click();
  await expect(page).toHaveURL(/machine-pw-99999-warning/);
});
