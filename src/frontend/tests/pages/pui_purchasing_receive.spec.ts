import type { Page } from '@playwright/test';
import { createApi } from '../api';
import { expect, test } from '../baseFixtures';
import { clickOnRowMenu } from '../helpers';
import { doCachedLogin } from '../login';

/*
 * Tests for the per-row options in the "receive line items" form
 */

// Open the "receive line item" dialog for the line which matches the provided cell text
async function receiveLine(page: Page, cellText: string) {
  const cell = page.getByRole('cell', { name: cellText }).first();
  await cell.waitFor();
  await clickOnRowMenu(cell);
  await page.getByRole('menuitem', { name: 'Receive line item' }).click();
  await page.getByText('Receive Line Items').first().waitFor();
}

const button = (page: Page, name: string) =>
  page.getByRole('button', { name: `action-button-${name}`, exact: true });

test('Purchase Orders - Receive Row Options', async ({ browser }) => {
  // Set a default expiry for the (trackable) part, to test expiry date defaults
  const api = await createApi({});
  const partId = 907;
  const part = await (await api.get(`part/${partId}/`)).json();
  await api.patch(`part/${partId}/`, { data: { default_expiry: 30 } });

  try {
    const page = await doCachedLogin(browser, {
      url: 'purchasing/purchase-order/16/line-items'
    });

    await receiveLine(page, 'Widget Board (assembled)');

    // Adjust the quantity (updates the serial number generator)
    const quantity = page.getByRole('textbox', {
      name: 'number-field-quantity'
    });
    await quantity.fill('2');
    await page.waitForTimeout(250);

    // Serial numbers (trackable part)
    await button(page, 'assign-serial-numbers').click();
    await page.getByText('Serial Numbers', { exact: true }).waitFor();
    await button(page, 'assign-serial-numbers').click();
    await expect(page.getByText('Serial Numbers', { exact: true })).toHaveCount(
      0
    );

    // Expiry date (populated from the part default expiry)
    await button(page, 'set-expiry-date').click();
    await page.getByText('Expiry Date', { exact: true }).waitFor();
    await button(page, 'set-expiry-date').click();

    // Location
    await button(page, 'set-location').click();
    await page.getByText('Choose Location').waitFor();
    await button(page, 'set-location').click();

    // Batch code, packaging, status, note
    for (const name of [
      'assign-batch-code',
      'adjust-packaging',
      'change-status',
      'add-note'
    ]) {
      await button(page, name).click();
      await page.waitForTimeout(100);
      await button(page, name).click();
    }

    // Project code
    await button(page, 'assign-project-code').click();
    await page.getByText('Project Code', { exact: true }).first().waitFor();
    await button(page, 'assign-project-code').click();

    // Scan a barcode for the received item
    await button(page, 'scan-barcode').click();
    const barcodeDialog = page.getByRole('dialog', { name: 'Scan Barcode' });
    await barcodeDialog.getByLabel('Barcode data').fill('my-received-barcode');

    // The dialog closes automatically after a short delay
    await expect(barcodeDialog).toHaveCount(0, { timeout: 5000 });
    await button(page, 'unlink-barcode').click();
    await button(page, 'scan-barcode').waitFor();

    // Opening the barcode dialog and closing it without scanning
    await button(page, 'scan-barcode').click();
    await page
      .getByRole('dialog', { name: 'Scan Barcode' })
      .locator('.mantine-Modal-close')
      .click();

    // Remove the row - the form now has no items
    await button(page, 'remove-this-row').click();
    await page.getByRole('button', { name: 'Cancel' }).click();
  } finally {
    await api.patch(`part/${partId}/`, {
      data: { default_expiry: part.default_expiry ?? 0 }
    });
    await api.dispose();
  }
});

test('Purchase Orders - Receive Locations', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'purchasing/purchase-order/14/line-items'
  });

  // Receive a line which has a specified destination
  await page.getByRole('cell', { name: '002.01-PCB' }).first().waitFor();
  await page
    .getByRole('region', { name: 'Line Items', exact: true })
    .getByLabel('Select all records')
    .click();
  await page.getByLabel('action-button-receive-items').click();
  await page.getByText('Receive Line Items').first().waitFor();

  // Rows with a destination have the location field displayed by default
  await page.getByText('Item Destination selected').first().waitFor();

  // Select the line item destination for the first row
  await button(page, 'store-at-line-item-destination-').first().click();
  await page.getByText('Item Destination selected').first().waitFor();

  await page.getByRole('button', { name: 'Cancel' }).click();
});
