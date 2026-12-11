import type { Page } from '@playwright/test';
import { createApi } from '../api';
import { expect, test } from '../baseFixtures';
import { navigate } from '../helpers';
import { doCachedLogin } from '../login';

/*
 * Tests for the per-row options in the stock operation forms
 */

// Part used for these tests (not trackable, no default location)
const PART_ID = 82;
const DEFAULT_LOCATION = 7;

async function createStockItem(data: Record<string, any>): Promise<number> {
  const api = await createApi({});
  try {
    const response = await api.post('stock/', {
      data: { part: PART_ID, quantity: 5, location: 2, ...data }
    });
    expect(response.ok()).toBeTruthy();
    return (await response.json())[0].pk;
  } finally {
    await api.dispose();
  }
}

async function setDefaultLocation(location: number | null) {
  const api = await createApi({});
  try {
    await api.patch(`part/${PART_ID}/`, {
      data: { default_location: location }
    });
  } finally {
    await api.dispose();
  }
}

async function deleteStockItems(ids: number[]) {
  const api = await createApi({});
  try {
    for (const id of ids) {
      await api.delete(`stock/${id}/`);
    }
  } finally {
    await api.dispose();
  }
}

// Open an action from the "stock operations" menu on the stock item detail page
async function stockOperation(page: Page, action: string) {
  await page.waitForLoadState('networkidle');
  await page
    .getByRole('button', { name: 'action-menu-stock-operations' })
    .click();
  await page
    .getByRole('menuitem', { name: `action-menu-stock-operations-${action}` })
    .click();
}

// Confirm the "move to default location" dialog
async function confirmMove(page: Page, title: string) {
  const dialog = page.getByRole('dialog').filter({ hasText: title });
  await dialog.waitFor();
  await dialog.getByRole('button', { name: 'Submit' }).click();
  await expect(dialog).toHaveCount(0);
}

const button = (page: Page, name: string) =>
  page.getByRole('button', { name: `action-button-${name}`, exact: true });

test('Stock Forms - Move to Default Location', async ({ browser }) => {
  const ids: number[] = [];
  await setDefaultLocation(DEFAULT_LOCATION);

  try {
    ids.push(await createStockItem({}));
    ids.push(await createStockItem({ customer: 162 }));

    const page = await doCachedLogin(browser, {
      url: `stock/item/${ids[0]}/details`
    });

    // Transfer stock, using the "move to default location" row action
    await stockOperation(page, 'transfer-stock');
    await page.getByText('Transfer Stock').first().waitFor();

    // Toggle packaging and merge options for the row
    await button(page, 'adjust-packaging').click();
    await button(page, 'adjust-packaging').click();

    await button(page, 'move-to-default-location').click();
    await confirmMove(page, 'Confirm Stock Transfer');

    // The item is transferred directly, and the row is removed
    await page.getByRole('button', { name: 'Cancel' }).click();
    await page.reload();
    await page.getByText('Electronics Lab').first().waitFor();

    // A second "move to default" does nothing (item is already there)
    await stockOperation(page, 'transfer-stock');
    await button(page, 'move-to-default-location').click();
    await confirmMove(page, 'Confirm Stock Transfer');
    await page.getByRole('button', { name: 'Cancel' }).click();

    // Remove the only row from the transfer form
    await stockOperation(page, 'transfer-stock');
    await button(page, 'remove-this-row').click();
    await page.getByRole('button', { name: 'Cancel' }).click();

    // Return stock from a customer, using the default location
    await navigate(page, `stock/item/${ids[1]}/details`);
    await stockOperation(page, 'return-stock');
    await page
      .getByText('Return selected items into stock, to the specified location.')
      .waitFor();
    await button(page, 'move-to-default-location').click();
    await confirmMove(page, 'Confirm Stock Return');

    // The location field has been set to the default location
    await expect(
      page.getByRole('textbox', { name: 'tree-field-location' })
    ).toHaveValue(/Electronics Lab/);
    await page.getByRole('button', { name: 'Submit' }).click();
    await page.getByText('Stock returned').waitFor();
  } finally {
    await setDefaultLocation(null);
    await deleteStockItems(ids);
  }
});

test('Stock Forms - Change Status Rows', async ({ browser }) => {
  const ids: number[] = [];

  try {
    ids.push(await createStockItem({ packaging: 'box' }));

    const page = await doCachedLogin(browser, {
      url: `stock/item/${ids[0]}/details`
    });

    // Transfer: toggle the per-row status and merge options
    await stockOperation(page, 'transfer-stock');
    await button(page, 'merge-into-existing-stock').click();
    await button(page, 'merge-into-existing-stock').click();
    await button(page, 'change-status').click();
    await page.getByRole('combobox', { name: 'choice-field-status' }).waitFor();
    await button(page, 'change-status').click();
    await button(page, 'remove-this-row').click();
    await page.getByRole('button', { name: 'Cancel' }).click();

    // Count / add / remove stock: remove the row
    for (const action of ['count-stock', 'add-stock', 'remove-stock']) {
      await stockOperation(page, action);
      await button(page, 'remove-this-row').click();
      await page.getByRole('button', { name: 'Cancel' }).click();
    }
  } finally {
    await deleteStockItems(ids);
  }
});

test('Stock Forms - Disassembly Rows', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'stock/item/1387/details' });

  await stockOperation(page, 'disassemble');
  await page.getByText('Disassemble Stock Item').first().waitFor();

  const row = page.getByRole('row', { name: /Thumbnail XT90-M/ }).first();

  // Toggle location and status options (closing them clears the values)
  await row.getByLabel('action-button-set-location').click();
  await page.getByText('Custom location for the component items').waitFor();
  await row.getByLabel('action-button-set-location').click();

  await row.getByLabel('action-button-change-status').click();
  await page.getByText('Status for the component items').waitFor();
  await row.getByLabel('action-button-change-status').click();

  // Manually edit the row quantity and unit price
  await row.getByRole('textbox', { name: 'number-field-quantity' }).fill('3');
  await row
    .getByRole('textbox', { name: 'number-field-purchase_price' })
    .fill('1.25');

  // Changing the number of assemblies no longer scales the edited row
  await page
    .getByRole('textbox', {
      name: 'number-field-quantity',
      description: 'Number of assemblies to disassemble'
    })
    .fill('2');
  await expect(
    row.getByRole('textbox', { name: 'number-field-quantity' })
  ).toHaveValue('3');

  // Remove a row
  await row.getByLabel('action-button-remove-this-row').click();
  await expect(page.getByRole('row', { name: /Thumbnail XT90-M/ })).toHaveCount(
    0
  );

  await page.getByRole('button', { name: 'Cancel' }).click();
});

test('Stock Forms - Find Serial Number', async ({ browser }) => {
  // Find a trackable part with serialized stock
  const api = await createApi({});
  const items = await (
    await api.get('stock/', {
      params: { serialized: true, limit: 1, part_detail: true }
    })
  ).json();
  await api.dispose();

  const item = items.results[0];

  const page = await doCachedLogin(browser, {
    url: `part/${item.part}/details`
  });

  const openSearch = async () => {
    await page.getByLabel('action-menu-stock-actions').click();
    await page.getByLabel('action-menu-stock-actions-search').click();
    await page.getByText('Find Serial Number').first().waitFor();
  };

  // Search for a serial number which does not exist
  await openSearch();
  await page.getByLabel('text-field-serial').fill('no-such-serial-xyz');
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('No matching items').waitFor();

  // Simulate multiple matches
  await page.route(/\/api\/stock\/\?/, (route) =>
    route.fulfill({ json: [{ pk: 1 }, { pk: 2 }] })
  );
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Multiple matching items').waitFor();
  await page.unrouteAll();

  // Simulate an invalid response
  await page.route(/\/api\/stock\/\?/, (route) =>
    route.fulfill({ json: [{ serial: 'abc' }] })
  );
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Invalid response from server').waitFor();
  await page.unrouteAll();

  // Search for a valid serial number - navigates to the stock item
  await page.getByLabel('text-field-serial').fill(item.serial);
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.waitForURL(`**/stock/item/${item.pk}/**`);
});
