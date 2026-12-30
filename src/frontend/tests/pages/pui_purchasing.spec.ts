import { expect } from '@playwright/test';
import { createApi } from '../api.ts';
import { generateUUID, test } from '../baseFixtures.ts';
import { adminuser, readeruser, stevenuser } from '../defaults.ts';
import {
  activateCalendarView,
  activateTableView,
  clearTableFilters,
  clickButtonIfVisible,
  clickOnRowMenu,
  getDetailsItem,
  getDetailsValue,
  getFormErrorAlert,
  getFormErrors,
  loadTab,
  navigate,
  openDetailAction,
  openFilterDrawer,
  selectTreeFieldOption,
  setTableChoiceFilter,
  showCalendarView,
  showParametricView,
  showTableView,
  submitForm,
  tableSearch,
  waitForDataOutput
} from '../helpers.ts';
import { doCachedLogin } from '../login.ts';
import {
  getPluginSettingValue,
  getPluginState,
  overrideGlobalSetting,
  setPluginState,
  setSettingState
} from '../settings.ts';

test('Purchasing - Index', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'purchasing/index/' });

  // Purchase Orders tab
  await loadTab(page, 'Purchase Orders');
  await showParametricView(page);
  await showCalendarView(page);
  await showTableView(page);

  // Check default filters are applied
  // By default, only outstanding orders are visible
  await page.getByText(/1 - \d+ \/ \d+/).waitFor();

  // Clearing the filters, more orders should be visible
  await clearTableFilters(page);
  await page.getByText(/1 - \d\d \/ \d\d/).waitFor();

  // Suppliers tab
  await loadTab(page, 'Suppliers');
  await showParametricView(page);
  await showTableView(page);

  // Check for expected values
  await clearTableFilters(page);
  await page.getByRole('cell', { name: 'DigiKey DigiKey' }).first().waitFor();

  // Supplier parts tab
  await loadTab(page, 'Supplier Parts');
  await showParametricView(page);
  await showTableView(page);

  // Check for expected values
  await clearTableFilters(page);
  await tableSearch(page, 'R_100K_0402');
  await page.getByText('R_100K_0402_1%').first().waitFor();
  await page.getByRole('cell', { name: 'RR05P100KDTR-ND' }).first().waitFor();

  // Manufacturers tab
  await loadTab(page, 'Manufacturers');
  await showParametricView(page);
  await showTableView(page);

  // Check for expected values
  await clearTableFilters(page);
  await page
    .getByRole('cell', { name: 'Hammond Manufacturing Hammond' })
    .first()
    .waitFor();

  // Manufacturer parts tab
  await loadTab(page, 'Manufacturer Parts');
  await showParametricView(page);
  await showTableView(page);

  // Check for expected values
  await clearTableFilters(page);
  await page.getByRole('cell', { name: 'ERA-2AEB104X' }).first().waitFor();
  await page
    .getByRole('cell', { name: 'Bourns Inc. Bourns Inc.' })
    .first()
    .waitFor();
});

test('Purchasing - Parameters', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'purchasing/purchase-order/12/parameters',
    user: stevenuser
  });

  // Create a new parameter against this purchase order
  await page
    .getByRole('button', { name: 'action-menu-add-parameters' })
    .click();
  await page
    .getByRole('menuitem', {
      name: 'action-menu-add-parameters-create-parameter'
    })
    .click();

  // Check for button to add a new template
  await page
    .getByRole('button', {
      name: 'action-button-create-new-parameter-template'
    })
    .click();
  await page
    .getByText('Create New Parameter Template', { exact: true })
    .first()
    .waitFor();
  await page.getByRole('textbox', { name: 'text-field-description' }).waitFor();
  await page.getByRole('textbox', { name: 'text-field-choices' }).waitFor();
  await page
    .getByLabel('Create New Parameter Template')
    .getByRole('button', { name: 'Cancel' })
    .click();

  // We will use a "SelectionList" to choose the value here

  // Select the template
  await page
    .getByRole('combobox', { name: 'related-field-template' })
    .fill('animal');
  await page.getByRole('option', { name: 'Animal Select an animal' }).click();

  // Select an animal
  await page.getByRole('combobox', { name: 'related-field-data' }).fill('cat');
  await page.getByRole('option', { name: 'Caracal' }).click();

  // Add a note and submit the form
  await page
    .getByRole('textbox', { name: 'text-field-note' })
    .fill('The caracal is an interesting beast');
  await page.getByRole('button', { name: 'Submit' }).click();

  // Let's edit this parameter to ensure the "edit" form works as expected
  await clickOnRowMenu(await page.getByRole('cell', { name: 'Caracal' }));
  await page.getByRole('menuitem', { name: 'Edit' }).click();

  await page.getByRole('combobox', { name: 'related-field-data' }).fill('ox');
  await page.getByRole('option', { name: 'Fennec Fox' }).click();
  await page.getByRole('button', { name: 'Submit' }).click();

  // Finally, delete the parameter
  await clickOnRowMenu(await page.getByRole('cell', { name: 'Fennec Fox' }));
  await page.getByRole('menuitem', { name: 'Delete' }).click();
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
});

test('Purchasing - Manufacturer Parts', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'purchasing/index/manufacturer-parts'
  });

  await tableSearch(page, 'CPF0402B100KE1');
  await page.getByText('R_100K_0402_1%').first().waitFor();
  await page.getByRole('cell', { name: 'CPF0402B100KE1' }).waitFor();

  // Check data exporter
  await page.getByRole('button', { name: 'table-export-data' }).click();
  await page.getByText('Select export plugin').waitFor();
  await page
    .getByRole('combobox', { name: 'choice-field-export_plugin' })
    .fill('CSV');
  await waitForDataOutput(page, () =>
    page.getByRole('button', { name: 'Export', exact: true }).click()
  );

  await loadTab(page, 'Manufacturers');
  await page.getByText('Murata Electronics').waitFor();
});

test('Purchase Orders - General', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  await page.getByRole('tab', { name: 'Purchasing' }).click();
  await page.waitForURL('**/purchasing/index/**');

  await tableSearch(page, 'PO0012');
  await page.getByRole('cell', { name: 'PO0012' }).click();
  await page.waitForLoadState('networkidle');

  await loadTab(page, 'Line Items');
  await loadTab(page, 'Received Stock');
  await loadTab(page, 'Parameters');
  await loadTab(page, 'Attachments');

  await page.getByRole('tab', { name: 'Purchasing' }).click();
  await loadTab(page, 'Suppliers');
  await page.getByText('Arrow', { exact: true }).click();
  await page.waitForTimeout(200);

  await loadTab(page, 'Supplied Parts');
  await loadTab(page, 'Purchase Orders');
  await loadTab(page, 'Stock Items');
  await loadTab(page, 'Contacts');
  await loadTab(page, 'Addresses');
  await loadTab(page, 'Attachments');

  await page.getByRole('tab', { name: 'Purchasing' }).click();
  await loadTab(page, 'Manufacturers');
  await page.getByText('AVX Corporation').click();
  await page.waitForTimeout(200);

  await loadTab(page, 'Addresses');
  await page.getByRole('cell', { name: 'West Branch' }).click();
  await page.locator('.mantine-ScrollArea-root').click();
  await page
    .getByRole('row', { name: 'West Branch Yes Surf Avenue 9' })
    .getByRole('button')
    .click();
  await page.getByRole('menuitem', { name: 'Edit' }).click();

  await page.getByLabel('text-field-title', { exact: true }).waitFor();
  await page.getByLabel('text-field-line2', { exact: true }).waitFor();

  // Read the current value of the cell, to ensure we always *change* it!
  const value = await page
    .getByLabel('text-field-line2', { exact: true })
    .inputValue();
  await page
    .getByLabel('text-field-line2', { exact: true })
    .fill(value == 'old' ? 'new' : 'old');

  await page.getByRole('button', { name: 'Submit' }).isEnabled();

  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByRole('tab', { name: 'Details' }).waitFor();
});

test('Purchase Orders - Line Items Total', async ({ browser }) => {
  const api = await createApi({});
  let orderId: number | undefined;

  try {
    const supplierParts = await api.get('company/part/', {
      params: { SKU: 'FUT-43861-DDU' }
    });
    expect(supplierParts.ok()).toBeTruthy();
    const [supplierPart] = await supplierParts.json();
    expect(supplierPart).toBeDefined();

    const order = await api.post('order/po/', {
      data: {
        supplier: supplierPart.supplier,
        order_currency: 'USD',
        description: 'Line items total test'
      }
    });
    expect(order.status(), await order.text()).toBe(201);
    orderId = (await order.json()).pk;

    const line = await api.post('order/po-line/', {
      data: {
        order: orderId,
        part: supplierPart.pk,
        quantity: 2,
        purchase_price: 10,
        purchase_price_currency: 'USD',
        auto_pricing: false
      }
    });
    expect(line.status(), await line.text()).toBe(201);

    const charge = await api.post('order/po-extra-line/', {
      data: {
        order: orderId,
        description: 'Shipping charge',
        quantity: 1,
        price: 5,
        price_currency: 'USD'
      }
    });
    expect(charge.status(), await charge.text()).toBe(201);

    const page = await doCachedLogin(browser, {
      url: `purchasing/purchase-order/${orderId}/line-items`
    });
    const total = page.getByRole('status', { name: 'Total Cost' });
    await expect(total).toHaveText(/^\$25(?:\.0+)?$/);

    const extraItems = page.getByRole('region', { name: 'Extra Line Items' });
    await clickOnRowMenu(
      extraItems.getByRole('cell', { name: 'Shipping charge' })
    );
    await page.getByRole('menuitem', { name: 'Edit', exact: true }).click();
    await page.getByLabel('number-field-price', { exact: true }).fill('8');
    await page.getByRole('button', { name: 'Submit', exact: true }).click();

    await expect(total).toHaveText(/^\$28(?:\.0+)?$/);
  } finally {
    try {
      if (orderId !== undefined) {
        const response = await api.delete(`order/po/${orderId}/`);
        expect(response.status(), await response.text()).toBe(204);
      }
    } finally {
      await api.dispose();
    }
  }
});

test('Purchase Orders - Table', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  await page.getByRole('tab', { name: 'Purchasing' }).click();
  await page.waitForURL('**/purchasing/index/**');

  await loadTab(page, 'Purchase Orders');
  await activateTableView(page);

  await clearTableFilters(page);

  // Check for expected values
  // (search for specific orders, as the table is paginated)
  const expectedValues: [string, string][] = [
    ['PO0014', 'PCBWOY'],
    ['PO0011', 'Wire-E-Coyote'],
    ['PO0004', 'Cancelled'],
    ['PO0012', 'Pending'],
    ['PO0001', 'On Hold']
  ];

  for (const [reference, text] of expectedValues) {
    await tableSearch(page, reference);
    await page.getByRole('cell', { name: reference }).waitFor();
    await page.getByText(text).first().waitFor();
  }

  // Filter by 'has start date'
  await setTableChoiceFilter(page, 'Has Start Date', 'Yes');
  await tableSearch(page, 'PO0015');
  await page.getByRole('cell', { name: 'Scheduled purchase order' }).waitFor();

  // Click through to a particular purchase order
  await page.getByRole('cell', { name: 'PO0015' }).click();
  await page.getByRole('button', { name: 'Issue Order' }).waitFor();

  // Expected values
  await page.getByText('2025-06-12').waitFor(); // Start Date
  await page.getByText('2025-07-17').waitFor(); // Target Date

  // Creator of the order should be displayed
  await expect(getDetailsItem(page, 'Created By')).toContainText('steven');
});

test('Purchase Orders - Calendar', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  await page.getByRole('tab', { name: 'Purchasing' }).click();
  await page.waitForURL('**/purchasing/index/**');
  await loadTab(page, 'Purchase Orders');

  // Ensure view is in "calendar" mode
  await activateCalendarView(page);

  // Check for expected components
  await page.getByLabel('action-button-previous-month').waitFor();
  await page.getByLabel('action-button-next-month').waitFor();

  await page.getByLabel('calendar-select-month').click();
  await page.getByRole('button', { name: 'Jan' }).waitFor();
  await page.getByRole('button', { name: 'Feb' }).waitFor();
  await page.getByRole('button', { name: 'Dec' }).click();

  await page.getByText('December').first().waitFor();

  // Put back into table view
  await activateTableView(page);
});

test('Purchase Orders - Barcodes', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'purchasing/purchase-order/13/detail'
  });

  await page.getByRole('button', { name: 'Issue Order' }).waitFor();

  // Display QR code
  await openDetailAction(page, 'barcode', 'view');
  const qrCode = page.getByRole('img', { name: 'QR Code' });
  await expect(qrCode.locator('path')).toHaveCount(1);
  const qrBounds = await qrCode.evaluate((element) => {
    const { width, height } = element.getBoundingClientRect();
    return { width, height };
  });
  expect(qrBounds.width).toBeGreaterThan(0);
  expect(qrBounds.height).toBeCloseTo(qrBounds.width, 0);
  await page.getByRole('banner').getByRole('button').click();

  // Un-link barcode if a link exists
  await page.getByLabel('action-menu-barcode-actions').click();
  await page.waitForTimeout(100);

  if (
    await page
      .getByLabel('action-menu-barcode-actions-unlink-barcode')
      .isVisible()
  ) {
    await page.getByLabel('action-menu-barcode-actions-unlink-barcode').click();
    await page.getByRole('button', { name: 'Unlink Barcode' }).click();
    await page.waitForTimeout(100);
  } else {
    await page.keyboard.press('Escape');
  }

  // Link to barcode
  await openDetailAction(page, 'barcode', 'link-barcode');

  await page.getByLabel('barcode-input-scanner').click();

  // Simulate barcode scan
  await page.getByPlaceholder('Enter barcode data').fill('1234567890');
  await page.getByRole('button', { name: 'Scan', exact: true }).click();
  await page.waitForTimeout(250);

  await page.getByRole('button', { name: 'Issue Order' }).waitFor();

  // Ensure we can scan back to this page, with the associated barcode
  await page.getByRole('tab', { name: 'Sales' }).click();
  await page.waitForTimeout(250);

  await page.getByRole('button', { name: 'barcode-scan-button-any' }).click();

  await page.getByPlaceholder('Enter barcode data').fill('1234567890');
  await page.getByRole('button', { name: 'Scan', exact: true }).click();

  await page.getByText('Purchase Order: PO0013', { exact: true }).waitFor();

  // Unlink barcode
  await openDetailAction(page, 'barcode', 'unlink-barcode');
  await page.getByRole('heading', { name: 'Unlink Barcode' }).waitFor();
  await page.getByText('This will remove the link to').waitFor();
  await page.getByRole('button', { name: 'Unlink Barcode' }).click();
  await page.waitForTimeout(250);
  await page.getByRole('button', { name: 'Issue Order' }).waitFor();
});

test('Purchase Orders - Filters', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: readeruser
  });

  await page.getByRole('tab', { name: 'Purchasing' }).click();
  await page.waitForURL('**/purchasing/index/**');

  await loadTab(page, 'Purchase Orders');
  await activateTableView(page);

  // Open filters drawer
  await openFilterDrawer(page);
  await clickButtonIfVisible(page, 'Clear Filters');

  await page.getByRole('button', { name: 'Add Filter' }).click();

  // Check for expected filter options
  await page.getByPlaceholder('Select filter').fill('before');
  await page.getByRole('option', { name: 'Created Before' }).waitFor();
  await page.getByRole('option', { name: 'Completed Before' }).waitFor();
  await page.getByRole('option', { name: 'Target Date Before' }).waitFor();

  await page.getByPlaceholder('Select filter').fill('after');
  await page.getByRole('option', { name: 'Created After' }).waitFor();
  await page.getByRole('option', { name: 'Completed After' }).waitFor();
  await page.getByRole('option', { name: 'Target Date After' }).waitFor();
});

test('Purchase Orders - Price Breaks', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'purchasing/purchase-order/14/line-items'
  });

  await page.getByRole('button', { name: 'action-menu-add-line-item' }).click();
  await page
    .getByRole('menuitem', { name: 'action-menu-add-line-item-add' })
    .click();

  await page.getByLabel('related-field-part').fill('002.01');
  await page.getByRole('option', { name: 'PCBWOY PCB-002.01' }).click();

  // Expected price-break values
  const priceBreaks = {
    1: 500,
    8: 500,
    10: 565,
    99: 565,
    999: 205
  };

  for (const [qty, expectedPrice] of Object.entries(priceBreaks)) {
    await page.getByLabel('number-field-quantity').fill(qty);

    await expect(
      page.getByRole('textbox', { name: 'number-field-purchase_price' })
    ).toHaveAttribute('placeholder', expectedPrice.toString(), {
      timeout: 500
    });
  }

  // Auto-fill the suggested sale price
  await page.getByLabel('field-purchase_price-accept-placeholder').click();

  await expect(
    page.getByRole('textbox', { name: 'number-field-purchase_price' })
  ).toHaveValue('205', { timeout: 500 });
});

test('Purchase Orders - Order Parts', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  // Open "Order Parts" wizard from the "parts" table
  await page.getByRole('tab', { name: 'Parts' }).click();
  await page.waitForURL('**/part/category/index/**');

  await page
    .getByLabel('panel-tabs-partcategory')
    .getByRole('tab', { name: 'Parts' })
    .click();

  // Select multiple parts
  for (let ii = 1; ii < 5; ii++) {
    await page.getByLabel(`Select record ${ii}`, { exact: true }).click();
  }

  await openDetailAction(page, 'part', 'order-parts');

  await page
    .getByRole('heading', { name: 'Order Parts' })
    .locator('div')
    .first()
    .waitFor();
  await page.getByRole('banner').getByRole('button').click();

  // Open "Order Parts" wizard from the "Stock Items" table
  await page.getByRole('tab', { name: 'Stock' }).click();
  await loadTab(page, 'Stock Items');

  // Select multiple stock items
  for (let ii = 2; ii < 7; ii += 2) {
    await page.getByLabel(`Select record ${ii}`, { exact: true }).click();
  }

  await page.getByRole('button', { name: 'action-button-order-items' }).click();
  await page.getByRole('banner').getByRole('button').click();

  // Order from the part detail page
  await navigate(page, 'part/69/');
  await page.waitForURL('**/part/69/**');

  await openDetailAction(page, 'stock', 'order');

  // Select supplier part
  await page.getByLabel('related-field-supplier_part').click();
  await page
    .getByRole('option', { name: 'Thumbnail DigiKey WM1731-ND' })
    .click();

  // Option to create a new supplier part
  await page.getByLabel('action-button-new-supplier-part').click();
  await page.getByLabel('related-field-supplier', { exact: true }).click();
  await page.getByText('Future').click();
  await page.getByRole('button', { name: 'Cancel' }).click();

  // Select purchase order
  await page.getByLabel('related-field-purchase_order').click();
  await page.getByText('PO0001').click();

  // Option to create a new purchase order
  await page.getByLabel('action-button-new-purchase-order').click();
  await page.getByLabel('related-field-project_code').click();
  await page.getByText('PRJ-PHO').click();
  await page.getByRole('button', { name: 'Cancel' }).click();

  await page.getByLabel('number-field-quantity').fill('100');

  // Add the part to the purchase order
  await page.getByLabel('action-button-add-to-selected').click();
  await page.getByLabel('number-field-quantity').fill('100');
  await page.waitForTimeout(250);
  await page.getByRole('button', { name: 'Submit' }).click();
  await page
    .getByText('All selected parts added to a purchase order')
    .waitFor();
});

/**
 * Tests for receiving items against a purchase order
 */
test('Purchase Orders - Receive Items', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  await page.getByRole('tab', { name: 'Purchasing' }).click();
  await page.waitForURL('**/purchasing/index/**');

  await tableSearch(page, 'PO0014');
  await page.getByRole('cell', { name: 'PO0014' }).click();

  await loadTab(page, 'Order Details');

  // Select all line items to receive
  await loadTab(page, 'Line Items');

  await page.getByRole('cell', { name: '002.02-PCB' }).waitFor();

  // Select all line items to receive
  await page
    .getByRole('region', { name: 'Line Items', exact: true })
    .getByLabel('Select all records')
    .click();
  await page.waitForTimeout(100);
  await page.getByLabel('action-button-receive-items').click();

  // Check for display of individual locations
  await page.getByText('Parts Bins').first().waitFor();
  await page.getByText('Room 101').first().waitFor();
  await page.getByText('Mechanical Lab').first().waitFor();

  // Editing the quantity for one row should not affect any other row
  // (regression test for per-row TableField memoization)
  const quantityInputs = page.getByRole('textbox', {
    name: 'number-field-quantity'
  });

  // .count() does not auto-wait, so explicitly wait for the second row's
  // input to be ready before relying on the total count being stable
  await expect(quantityInputs.nth(1)).toBeVisible();

  const rowCount = await quantityInputs.count();
  expect(rowCount).toBeGreaterThanOrEqual(2);

  await quantityInputs.nth(0).fill('11');
  await quantityInputs.nth(1).fill('22');
  await page.waitForTimeout(250);

  await expect(quantityInputs.nth(0)).toHaveValue('11');
  await expect(quantityInputs.nth(1)).toHaveValue('22');

  await page.getByRole('button', { name: 'Cancel' }).click();

  // Let's actually receive an item (with custom values)
  await navigate(page, 'purchasing/purchase-order/2/line-items');

  const cell = await page.getByText('Red Paint', { exact: true });

  // First, ensure that the row has sufficient quantity to receive
  // This is required to ensure the robustness of this test,
  // as the test data may be modified by other tests
  await clickOnRowMenu(cell);
  await page.getByRole('menuitem', { name: 'Edit' }).click();
  const quantityInput = await page.getByRole('textbox', {
    name: 'number-field-quantity'
  });
  const quantity = Number.parseInt(await quantityInput.inputValue());
  await quantityInput.fill((quantity + 100).toString());

  await submitForm(page, 'Item Updated');

  // Now, receive the items
  await clickOnRowMenu(cell);
  await page.getByRole('menuitem', { name: 'Receive line item' }).click();

  // Select destination location
  await selectTreeFieldOption(page, 'location', 'factory', 'Factory');

  // Receive only a *single* item
  await page.getByLabel('number-field-quantity').fill('1');
  await page.waitForTimeout(500);

  // Assign custom information
  await page.getByLabel('action-button-assign-batch-').click();
  await page.getByLabel('action-button-adjust-packaging').click();
  await page.getByLabel('action-button-change-status').click();
  await page.getByLabel('action-button-add-note').click();

  await page
    .getByLabel('text-field-line_batch_code', { exact: true })
    .fill('my-batch-code');
  await page.getByLabel('text-field-packaging', { exact: true }).fill('bucket');
  await page
    .getByLabel('text-field-note', { exact: true })
    .fill('The quick brown fox');
  await page.getByLabel('choice-field-status').click();
  await page.getByRole('option', { name: 'Destroyed' }).click();

  // Short timeout to allow for debouncing
  await page.waitForTimeout(200);

  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Items received').waitFor();

  await loadTab(page, 'Received Stock');
  await clearTableFilters(page);

  await tableSearch(page, 'my-batch-code');
  await page.getByRole('cell', { name: 'my-batch-code' }).first().waitFor();
});

test('Purchase Orders - Custom Location', async ({ browser }) => {
  // Unique batch code, so that retries do not match items from earlier attempts
  const batchCode = `po-custom-location-${generateUUID().slice(0, 8)}`;
  const page = await doCachedLogin(browser);

  await navigate(page, 'purchasing/purchase-order/14/line-items');

  // Line item pk=36 ("Widget Board" / 002.01-PCB) has no destination of its
  // own, so it falls back to the order's default destination ("Mechanical
  // Lab"). Target it via its target date, as its quantity gets bumped below
  // (and its part / IPN are shared with another line on this order).
  const row = page.getByRole('row').filter({ hasText: '2024-10-23' });
  await row.waitFor();

  // First, ensure that the row has sufficient quantity to receive
  // This is required to ensure the robustness of this test,
  // as the test data may be modified by other tests
  await row.getByLabel(/row-action-menu-/i).click();
  await page.getByRole('menuitem', { name: 'Edit' }).click();

  const quantityInput = page.getByRole('textbox', {
    name: 'number-field-quantity'
  });
  const quantity = Number.parseInt(await quantityInput.inputValue());
  await quantityInput.fill((quantity + 100).toString());

  await submitForm(page, 'Item Updated');

  // Now, receive a single unit into a location *different* from the
  // order's default destination ("Mechanical Lab")
  await row.getByLabel(/row-action-menu-/i).click();
  await page.getByRole('menuitem', { name: 'Receive line item' }).click();

  // Wait for the form to apply its initial data (the order's destination),
  // otherwise it can overwrite the location selected below
  const locationField = page.getByLabel('tree-field-location');
  await expect(locationField).toHaveValue(/Mechanical Lab/);

  await expect(async () => {
    await locationField.fill('storage room a');
    await page
      .getByText('Storage Room A (purple door)')
      .click({ timeout: 5000 });
    await expect(locationField).toHaveValue(/Storage Room A/, {
      timeout: 2000
    });
  }).toPass({ timeout: 30000 });

  await page.getByLabel('number-field-quantity').fill('1');
  await page.waitForTimeout(500);

  await page.getByLabel('action-button-assign-batch-').click();
  await page
    .getByLabel('text-field-line_batch_code', { exact: true })
    .fill(batchCode);

  // Short timeout to allow for debouncing
  await page.waitForTimeout(200);

  // Ensure the selected location has not been reset
  await expect(locationField).toHaveValue(/Storage Room A/);

  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Items received').waitFor();

  // Verify (via the UI) that the item was received into the location we
  // picked, and not the order's default destination
  await loadTab(page, 'Received Stock');
  await clearTableFilters(page);

  await tableSearch(page, batchCode);

  const receivedRow = page
    .getByRole('row')
    .filter({ hasText: batchCode })
    .first();

  await expect(receivedRow).toContainText('Storage Room A');
  await expect(receivedRow).not.toContainText('Mechanical Lab');

  // Cross-check against the API, in case the displayed location text does
  // not reflect the stock item's actual location
  const api = await createApi({});

  const locations = await api
    .get('stock/location/', { params: { search: 'Storage Room A' } })
    .then((res) => res.json());
  const targetLocation = locations.find(
    (loc: any) => loc.name === 'Storage Room A'
  );
  expect(targetLocation).toBeTruthy();

  const items = await api
    .get('stock/', { params: { batch: batchCode } })
    .then((res) => res.json());
  expect(items.length).toBeGreaterThan(0);

  // The batch code may be shared with stock items received by earlier runs
  // of this test, so check the most recently-created one
  const latestItem = items.reduce((a: any, b: any) => (b.pk > a.pk ? b : a));
  expect(latestItem.location).toBe(targetLocation.pk);

  // This supplier part has a pack quantity of 6, so receiving "1" (pack)
  // should result in a stock item with a quantity of 6 (base units)
  expect(latestItem.quantity).toBe(6);
});

test('Purchase Orders - Receive Virtual Items', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'purchasing/purchase-order/19'
  });

  // Duplicate this order
  await page.getByRole('button', { name: 'action-menu-order-actions' }).click();
  await page.getByRole('menuitem', { name: 'Duplicate' }).click();
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByRole('tab', { name: 'Order Details' }).waitFor();

  // Issue the new order
  await page.getByRole('button', { name: 'Issue Order' }).click();
  await page.getByRole('button', { name: 'Submit' }).click();

  // Receive the line item
  await loadTab(page, 'Line Items');
  await page.getByRole('cell', { name: 'Thumbnail CRM license' }).waitFor();

  await page
    .getByRole('region', { name: 'Line Items', exact: true })
    .getByLabel('Select all records')
    .click();
  await page
    .getByRole('button', { name: 'action-button-receive-items' })
    .click();

  await selectTreeFieldOption(page, 'location', 'factory', 'Factory');

  await page.getByRole('button', { name: 'Submit' }).click();

  // 1/1 items received
  await page.getByText('1 / 1', { exact: true }).waitFor();
});

test('Purchase Orders - Duplicate', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'purchasing/purchase-order/13/detail'
  });

  await openDetailAction(page, 'order', 'duplicate');

  // Ensure a new reference is suggested
  await expect(
    page.getByLabel('text-field-reference', { exact: true })
  ).not.toBeEmpty();

  // Submit the duplicate request and ensure it completes
  await expect(page.getByRole('button', { name: 'Submit' })).toBeEnabled();
  await page.getByRole('button', { name: 'Submit' }).click();

  // Wait for the modal to close and navigation to the *new* order
  // (the "Order Details" tab is already present for the original order)
  await expect(page.getByRole('button', { name: 'Submit' })).toBeHidden();
  await expect(page).toHaveURL(/purchase-order\/(?!13\/)\d+\//);
  await page.getByRole('tab', { name: 'Order Details' }).click();

  await page.getByText('Pending').first().waitFor();
});

test('Purchase Orders - Receive Project Code', async ({ browser }) => {
  const api = await createApi({ user: adminuser });
  const suffix = Date.now();
  let pcPoId: number | undefined;
  let pcLineId: number | undefined;
  let poId: number | undefined;
  const createdStockIds: number[] = [];

  try {
    await setSettingState({
      setting: 'PROJECT_CODES_ENABLED',
      value: true,
      type: 'global'
    });

    // Create two project codes (one for PO, one for a specific line item)
    const pcPoResp = await api.post('project-code/', {
      data: {
        code: `PO-PRJ-${suffix}`,
        description: 'PO receive test project code'
      }
    });
    await expect(pcPoResp).toBeOK();
    pcPoId = (await pcPoResp.json()).pk;

    const pcLineResp = await api.post('project-code/', {
      data: {
        code: `LINE-PRJ-${suffix}`,
        description: 'Line receive test project code'
      }
    });
    await expect(pcLineResp).toBeOK();
    pcLineId = (await pcLineResp.json()).pk;

    // Find a supplier with at least two supplier parts for non-virtual parts
    const spResp = await api.get('company/part/?limit=50&part_detail=true');
    await expect(spResp).toBeOK();
    const spData = await spResp.json();
    const spList = spData.results ?? spData;

    const bySupplier = new Map<number, any[]>();
    for (const sp of spList) {
      if (sp.part_detail?.virtual || sp.part_detail?.trackable) continue;
      const list = bySupplier.get(sp.supplier) ?? [];
      list.push(sp);
      bySupplier.set(sp.supplier, list);
    }

    let supplierId: number | undefined;
    let sp1: any;
    let sp2: any;
    for (const [sid, list] of bySupplier.entries()) {
      if (list.length >= 2) {
        supplierId = sid;
        sp1 = list[0];
        sp2 = list[1];
        break;
      }
    }
    expect(supplierId).toBeDefined();

    // Create a PO with pcPoId and destination location 1
    const poResp = await api.post('order/po/', {
      data: {
        supplier: supplierId,
        project_code: pcPoId,
        destination: 1,
        description: `Receive project code test ${suffix}`
      }
    });
    await expect(poResp).toBeOK();
    poId = (await poResp.json()).pk;

    // Line 1: no line project code (should inherit PO's project code)
    const line1Resp = await api.post('order/po-line/', {
      data: {
        order: poId,
        part: sp1.pk,
        quantity: 2
      }
    });
    await expect(line1Resp).toBeOK();

    // Line 2: explicit line project code (should take precedence over PO's project code)
    const line2Resp = await api.post('order/po-line/', {
      data: {
        order: poId,
        part: sp2.pk,
        quantity: 3,
        project_code: pcLineId
      }
    });
    await expect(line2Resp).toBeOK();

    // Issue the PO
    const issueResp = await api.post(`order/po/${poId}/issue/`);
    await expect(issueResp).toBeOK();

    // First verify that with PROJECT_CODES_ENABLED=false, project code fields are hidden
    // Note: override client-side, as changing the global setting in the database
    // would interfere with tests running concurrently in other workers
    const page = await doCachedLogin(browser, { user: adminuser });
    const restoreSetting = await overrideGlobalSetting(
      page,
      'PROJECT_CODES_ENABLED',
      false
    );

    // Select both line items, and open the "receive items" form
    const openReceiveForm = async () => {
      const lineItems = page.getByRole('region', {
        name: 'Line Items',
        exact: true
      });

      // Wait for both line items to load before selecting all records -
      // otherwise "select all" may be clicked while the table is still loading
      await lineItems
        .getByRole('checkbox', { name: 'Select record 2' })
        .waitFor();
      await lineItems.getByLabel('Select all records').click();

      const receiveButton = page.getByRole('button', {
        name: 'action-button-receive-items'
      });
      await expect(receiveButton).toBeEnabled();
      await receiveButton.click();
    };

    await navigate(page, `purchasing/purchase-order/${poId}/line-items`);

    await openReceiveForm();

    await page.getByLabel('text-field-batch_code').waitFor();
    await expect(page.getByLabel('related-field-project_code')).toBeHidden();
    await expect(
      page.getByRole('button', { name: 'action-button-assign-project-code' })
    ).toHaveCount(0);
    await page.getByRole('button', { name: 'Cancel' }).click();

    // Remove the override and reload to test propagation and line-level toggle
    await restoreSetting();
    await navigate(page, `purchasing/purchase-order/${poId}/line-items`);

    await openReceiveForm();

    // Top-level project_code field should be visible and pre-populated with PO project code
    await page.getByLabel('related-field-project_code').waitFor();
    await page.getByText(`PO-PRJ-${suffix}`).first().waitFor();

    // Line 2's project_code extra row should auto-open with the line item project code
    await page.getByText(`LINE-PRJ-${suffix}`).first().waitFor();

    // Toggle Line 1's Assign Project Code button open and then closed again
    const assignPcButtons = page.getByRole('button', {
      name: 'action-button-assign-project-code'
    });
    await expect(
      page.getByLabel('related-field-line_project_code')
    ).toHaveCount(1);
    await assignPcButtons.first().click();
    await expect(
      page.getByLabel('related-field-line_project_code')
    ).toHaveCount(2);
    await assignPcButtons.first().click();
    await expect(
      page.getByLabel('related-field-line_project_code')
    ).toHaveCount(1);

    // Submit the receive form
    await page.getByRole('button', { name: 'Submit' }).click();
    await page.getByText('Items received').first().waitFor();

    // Verify received stock items got the expected project codes
    const stockResp = await api.get(`stock/?purchase_order=${poId}`);
    await expect(stockResp).toBeOK();
    const stockData = await stockResp.json();
    const receivedItems = stockData.results ?? stockData;
    expect(receivedItems.length).toBe(2);

    for (const item of receivedItems) {
      createdStockIds.push(item.pk);
      if (item.supplier_part === sp1.pk) {
        expect(item.project_code).toBe(pcPoId);
      } else if (item.supplier_part === sp2.pk) {
        expect(item.project_code).toBe(pcLineId);
      }
    }
  } finally {
    for (const pk of createdStockIds) {
      await expect.soft(await api.delete(`stock/${pk}/`)).toBeOK();
    }
    if (poId) {
      await api.post(`order/po/${poId}/cancel/`);
      await expect.soft(await api.delete(`order/po/${poId}/`)).toBeOK();
    }
    if (pcLineId) {
      await expect.soft(await api.delete(`project-code/${pcLineId}/`)).toBeOK();
    }
    if (pcPoId) {
      await expect.soft(await api.delete(`project-code/${pcPoId}/`)).toBeOK();
    }
    await api.dispose();
  }
});

test('Purchase Orders - Receive Plugin Validation', async ({ browser }) => {
  // The SampleValidatorPlugin (when its RECEIVE_REQUIRE_BATCH_CODE setting is enabled)
  // rejects receipt of trackable parts without a batch code.
  // PO0016 has a single line item for "Widget Board (assembled)" (a trackable part).
  // Note: the plugin is enabled server-wide, so it is only active for the
  // minimum required time.
  const api = await createApi({});
  const partName = 'Widget Board (assembled)';

  // Record the received quantity before the test
  const lineResp = await api.get('order/po-line/', {
    params: { order: 16 }
  });
  await expect(lineResp).toBeOK();
  const lineData = await lineResp.json();
  const lines = lineData.results ?? lineData;
  expect(lines.length).toBe(1);
  const received = lines[0].received;

  try {
    // Enable the sample validation plugin, and the "require batch code" rule
    await setPluginState({ plugin: 'validator', state: true });
    await setSettingState({
      plugin: 'validator',
      setting: 'RECEIVE_REQUIRE_BATCH_CODE',
      value: true,
      type: 'plugin'
    });

    const page = await doCachedLogin(browser, {
      url: 'purchasing/purchase-order/16/line-items'
    });

    // Open the "receive items" form for the line item
    const lineItems = page.getByRole('region', {
      name: 'Line Items',
      exact: true
    });
    await lineItems.getByRole('cell', { name: partName }).first().waitFor();
    await lineItems.getByLabel('Select all records').click();
    await page
      .getByRole('button', { name: 'action-button-receive-items' })
      .click();

    // PO0016 has no destination, so a location must be selected
    await selectTreeFieldOption(page, 'location', 'factory', 'Factory');

    // Submit without a batch code - the plugin should reject the line item
    await page.getByRole('button', { name: 'Submit' }).click();

    // Fail fast (with the reported errors) if the form reports any other error
    await getFormErrorAlert(page).waitFor();
    const batchError = page
      .getByText(`A batch code is required to receive '${partName}'`)
      .first();

    await expect(batchError)
      .toBeVisible({ timeout: 5000 })
      .catch(async () => {
        throw new Error(
          `Expected batch code error, but the form reported: ${(await getFormErrors(page)).join('; ')}`
        );
      });

    // The form remains open, and nothing has been received
    await expect(page.getByRole('button', { name: 'Submit' })).toBeVisible();
    await page.getByRole('button', { name: 'Cancel' }).click();

    const afterResp = await api.get(`order/po-line/${lines[0].pk}/`);
    await expect(afterResp).toBeOK();
    expect((await afterResp.json()).received).toBe(received);
  } finally {
    await setSettingState({
      plugin: 'validator',
      setting: 'RECEIVE_REQUIRE_BATCH_CODE',
      value: false,
      type: 'plugin'
    });
    await setPluginState({ plugin: 'validator', state: false });
    await api.dispose();
  }
});

test('Purchasing - Supplier Part Lead Time', async ({ browser }) => {
  // The demo dataset may not include lead times, so set one via the API
  const api = await createApi({});
  const response = await api.patch('company/part/26/', {
    data: { lead_time_days: 84 }
  });
  expect(response.status()).toBe(200);
  await api.dispose();

  const page = await doCachedLogin(browser, {
    url: 'purchasing/supplier-part/26/details'
  });

  await page.getByText('RG16N100KWTR-ND').first().waitFor();
  await page.getByText('Lead Time', { exact: true }).waitFor();
  await getDetailsValue(page, '84 days').waitFor();
});

test('Purchasing - Supplier Part Update from Supplier', async ({ browser }) => {
  // Restore the plugin (and its setting) afterwards, so a dev server is left as it was
  const wasActive = await getPluginState('samplesupplierdata');

  // Enable the sample supplier data plugin, for all suppliers
  await setPluginState({ plugin: 'samplesupplierdata', state: true });

  const allSuppliers = await getPluginSettingValue(
    'samplesupplierdata',
    'ALL_SUPPLIERS'
  );

  await setSettingState({
    plugin: 'samplesupplierdata',
    setting: 'ALL_SUPPLIERS',
    value: true,
    type: 'plugin'
  });

  try {
    const page = await doCachedLogin(browser, {
      url: 'purchasing/supplier-part/26/details'
    });

    await page.getByText('RG16N100KWTR-ND').first().waitFor();

    // A plugin supports this part, so manual availability editing is not offered
    await page.waitForLoadState('networkidle');
    await page
      .getByRole('button', { name: 'action-menu-supplier-part' })
      .click();
    await page
      .getByRole('menuitem', {
        name: 'action-menu-supplier-part-actions-update-from-supplier'
      })
      .waitFor();
    await expect(
      page.getByRole('menuitem', {
        name: 'action-menu-supplier-part-actions-update-availability'
      })
    ).toHaveCount(0);
    await page.keyboard.press('Escape');

    // The sample plugin simulates a slow supplier, so allow time for the background task
    await openDetailAction(page, 'supplier-part', 'update-from-supplier');
    await page
      .getByText('Supplier part updated')
      .first()
      .waitFor({ timeout: 30000 });
  } finally {
    await setSettingState({
      plugin: 'samplesupplierdata',
      setting: 'ALL_SUPPLIERS',
      value: allSuppliers,
      type: 'plugin'
    });
    await setPluginState({ plugin: 'samplesupplierdata', state: wasActive });
  }
});

test('Purchasing - Supplier Part Manual Availability', async ({ browser }) => {
  // Without a supplier data plugin, availability is entered manually
  const wasActive = await getPluginState('samplesupplierdata');
  await setPluginState({ plugin: 'samplesupplierdata', state: false });

  try {
    const page = await doCachedLogin(browser, {
      url: 'purchasing/supplier-part/26/details'
    });

    await page.getByText('RG16N100KWTR-ND').first().waitFor();

    // Below 1000, so the value is displayed without a thousands separator
    const quantity = String(Math.floor(Math.random() * 900) + 100);

    await openDetailAction(page, 'supplier-part', 'update-availability');
    await page.getByLabel('number-field-available').fill(quantity);
    await submitForm(page, 'Availability updated');

    // The new quantity (and its update date) is shown in the details panel
    await getDetailsItem(page, 'Availability Updated').waitFor();
    await getDetailsItem(page, 'Supplier Availability')
      .filter({ hasText: quantity })
      .waitFor();
  } finally {
    await setPluginState({ plugin: 'samplesupplierdata', state: wasActive });
  }
});
