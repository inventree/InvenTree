import { type Page, expect } from '@playwright/test';
import { test } from '../baseFixtures.ts';
import { adminuser } from '../defaults.ts';
import {
  activateCalendarView,
  clearTableFilters,
  clearTableSearch,
  clickOnRowMenu,
  getDetailsItem,
  getDetailsValue,
  getRowFromCell,
  loadTab,
  navigate,
  openDetailAction,
  setTableChoiceFilter,
  showCalendarView,
  showParametricView,
  showTableView,
  submitForm,
  tableSearch,
  waitForDataOutput
} from '../helpers.ts';
import { doCachedLogin } from '../login.ts';

test('Build - Index', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'manufacturing/index/' });

  await loadTab(page, 'Build Orders');

  // Ensure all data views are available
  await showParametricView(page);
  await showCalendarView(page);
  await page.getByRole('button', { name: 'action-button-next-month' }).click();
  await showTableView(page);
});

test('Build Order - Basic Tests', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  // Navigate to the correct build order
  await page.getByRole('tab', { name: 'Manufacturing' }).click();
  await page.waitForURL('**/manufacturing/index/**');

  await loadTab(page, 'Build Orders');

  await clearTableFilters(page);

  // We have now loaded the "Build Order" table. Check for some expected texts
  await page.getByPlaceholder('Search').fill('7');
  await page.getByText('On Hold').first().waitFor();

  // Load a particular build order
  await page.getByRole('cell', { name: 'BO0017' }).click();

  await loadTab(page, 'Build Details');

  // This build order should be "on hold"
  await page.getByText('On Hold').first().waitFor();
  await page.getByText('Can Build').first().waitFor();
  await page.getByText('Completed Outputs').first().waitFor();

  // Edit the build order (via keyboard shortcut)
  await page.keyboard.press('Control+E');
  await page.getByLabel('text-field-title', { exact: true }).waitFor();
  await page.getByLabel('related-field-project_code').waitFor();
  await page.getByRole('button', { name: 'Cancel' }).click();

  await page.getByRole('button', { name: 'Issue Order' }).click();
  await page.getByRole('button', { name: 'Cancel' }).click();

  // Back to the build list
  await page.getByLabel('breadcrumb-0-manufacturing').click();

  // Load a different build order
  await page.getByPlaceholder('Search').fill('11');
  await page.getByRole('cell', { name: 'BO0011' }).click();

  // This build order should be "in production"
  await page.getByText('Production').first().waitFor();
  await page.getByRole('button', { name: 'Complete Order' }).click();
  await page.getByText('Accept Unallocated').waitFor();
  await page.getByRole('button', { name: 'Cancel' }).click();

  // Check for other expected actions
  await page.getByLabel('action-menu-build-order-').click();
  await page.getByLabel('action-menu-build-order-actions-edit').waitFor();
  await page.getByLabel('action-menu-build-order-actions-duplicate').waitFor();
  await page.getByLabel('action-menu-build-order-actions-hold').waitFor();
  await page.getByLabel('action-menu-build-order-actions-cancel').click();
  await page.getByText('Remove Incomplete Outputs').waitFor();
  await page.getByRole('button', { name: 'Cancel' }).click();

  // Click on some tabs
  await loadTab(page, 'Attachments');
  await loadTab(page, 'Notes');
  await loadTab(page, 'Incomplete Outputs');
  await loadTab(page, 'Required Parts');
  await loadTab(page, 'Allocated Stock');

  // Check for expected text in the table
  await page.getByText('R_10R_0402_1%').waitFor();
  await page
    .getByRole('cell', { name: 'R38, R39, R40, R41, R42, R43' })
    .waitFor();

  // Check "test results"
  await loadTab(page, 'Test Results');
  await page.getByText('Quantity: 25').waitFor();
  await page.getByText('Continuity Checks').waitFor();

  const button = await page
    .getByRole('row', { name: 'Quantity: 16' })
    .getByLabel('add-test-result');

  await button.click();
  await page
    .getByRole('textbox', { name: 'text-field-value', exact: true })
    .waitFor();
  await page.getByRole('button', { name: 'Cancel' }).click();

  // Click through to the "parent" build
  await loadTab(page, 'Build Details');
  await page.getByRole('link', { name: 'BO0010' }).click();
  await page
    .getByLabel('Build Details')
    .getByText('Making a high level assembly')
    .waitFor();
});

// Test tags filtering against Build Orders
test('Build Order - Tags', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'manufacturing/index/buildorders'
  });

  // Filter by tag
  await page
    .getByRole('button', { name: 'segmented-icon-control-table' })
    .click();
  await clearTableFilters(page);
  await page.getByRole('button', { name: 'table-select-filters' }).click();
  await page.getByRole('button', { name: 'Add Filter' }).click();
  await page.getByRole('combobox', { name: 'Filter' }).fill('tag');
  await page.getByRole('option', { name: 'Tags' }).click();
  await page.getByRole('combobox', { name: 'Value' }).click();

  // Check for expected tags
  await page.getByRole('option', { name: 'Furniture' }).waitFor();
  await page.getByRole('option', { name: 'Electronics' }).click();
  await page.getByRole('option', { name: 'PCB Assembly' }).click();

  // Apply the "Furniture" tag filter
  await page.getByRole('button', { name: 'apply-tags-filter' }).click();
  await page.getByRole('button', { name: 'filter-drawer-close' }).click();

  // Check for expected results
  await page.getByRole('cell', { name: 'BO0026' }).click();
  await page.getByText('Build Order: BO0026').first().waitFor();
  await page.getByText('100 x 002.01-PCBA | Widget').waitFor();

  // Check for tags displayed on BuildOrder detail page
  await page.getByText('Electronics', { exact: true }).first().waitFor();
  await page.getByText('PCB Assembly', { exact: true }).first().waitFor();

  // Edit the build order
  await page.keyboard.press('Control+E');

  const tagsField = await page.getByRole('combobox', {
    name: 'tags-field-tags'
  });

  await expect(tagsField).toBeVisible();

  // Existing tags are pre-filled in the edit form
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByText('Electronics', { exact: true })).toBeVisible();
  await expect(dialog.getByText('PCB Assembly', { exact: true })).toBeVisible();

  await page.getByRole('button', { name: 'Cancel' }).click();
});

// Test that the build order reference field increments correctly
test('Build Order - Reference', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'manufacturing/index/buildorders'
  });

  await page
    .getByRole('button', { name: 'action-button-add-build-order' })
    .click();
  await page.getByRole('button', { name: 'Submit' }).waitFor();

  // Grab the next BuildOrder reference
  const reference: string = await page
    .getByRole('textbox', { name: 'text-field-reference' })
    .inputValue();
  expect(reference).toMatch(/BO\d+/);

  // Select a part
  await page.getByLabel('related-field-part').fill('MAST');
  await page.getByText('MAST | Master Assembly').click();

  // Submit the form
  await submitForm(page, 'Item Created');

  // Back to the "build order" page - to create a new order
  await navigate(page, 'manufacturing/index/buildorders');

  await page
    .getByRole('button', { name: 'action-button-add-build-order' })
    .click();
  await page.getByRole('button', { name: 'Submit' }).waitFor();

  const nextReference: string = await page
    .getByRole('textbox', { name: 'text-field-reference' })
    .inputValue();
  expect(nextReference).toMatch(/BO\d+/);

  // Ensure that the reference has incremented
  const refNumber = Number(reference.replace('BO', ''));
  const nextRefNumber = Number(nextReference.replace('BO', ''));
  expect(nextRefNumber).toBe(refNumber + 1);
});

test('Build Order - Calendar', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  await navigate(page, 'manufacturing/index/buildorders');
  await activateCalendarView(page);

  // Export calendar data
  await page.getByLabel('calendar-export-data').click();
  await waitForDataOutput(page, () =>
    page.getByRole('button', { name: 'Export', exact: true }).click()
  );

  // Check "part category" filter
  await page.getByLabel('calendar-select-filters').click();
  await page.getByRole('button', { name: 'Add Filter' }).click();
  await page.getByPlaceholder('Select filter').fill('category');
  await page
    .getByRole('option', { name: 'Part Category', exact: true })
    .click();
  await page.getByLabel('tree-field-filter-category').click();
  await page.getByText('Part category, level 1').click();
  await page.getByText('Filter by part category').waitFor();
  await page.getByText('Category 0').first().waitFor();

  // Required because we downloaded a file
  await page.context().close();
});

test('Build Order - Edit', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  await navigate(page, 'manufacturing/build-order/22/');

  // Check for expected text items
  await page.getByText('Building for sales order').first().waitFor();
  await page.getByText('2024-08-08').waitFor(); // Created date
  await page.getByText('2025-01-01').waitFor(); // Start date
  await page.getByText('2025-01-22').waitFor(); // Target date

  await page.keyboard.press('Control+E');

  // Edit start date
  await page.getByLabel('date-field-start_date').fill('2026-09-09');

  // Submit the form
  await page.getByRole('button', { name: 'Submit' }).click();

  // Expect error
  await page.getByText('Errors exist for one or more form fields').waitFor();
  await page.getByText('Target date must be after start date').waitFor();

  // Cancel the form
  await page.getByRole('button', { name: 'Cancel' }).click();
});

test('Build Order - Build Outputs', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  await navigate(page, 'manufacturing/index/');
  await loadTab(page, 'Build Orders');

  await clearTableFilters(page);

  // We have now loaded the "Build Order" table. Check for some expected texts
  await tableSearch(page, '1');
  await page.getByText('On Hold').first().waitFor();
  await page.getByText('Pending').first().waitFor();

  await tableSearch(page, 'BO0011');
  await page.getByRole('cell', { name: 'BO0011' }).click();
  await loadTab(page, 'Incomplete Outputs');
  await page.getByRole('cell', { name: 'BX-123' }).waitFor();
  await page.waitForLoadState('networkidle');

  // Check the "printing" actions for the selected outputs
  await page.getByRole('checkbox', { name: 'Select all records' }).click();
  await page
    .getByRole('tabpanel', { name: 'Incomplete Outputs' })
    .getByLabel('action-menu-printing-actions')
    .click();
  await page
    .getByRole('menuitem', {
      name: 'action-menu-printing-actions-print-labels'
    })
    .waitFor();
  await page
    .getByRole('menuitem', {
      name: 'action-menu-printing-actions-print-reports'
    })
    .click();
  await page.getByRole('button', { name: 'Print', exact: true }).click();
  await page.getByText('Errors exist for one or more form fields').waitFor();
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
  await page.getByRole('checkbox', { name: 'Select all records' }).check();

  // Create a new build output
  await page.getByLabel('action-button-add-build-output').click();
  await page.getByLabel('number-field-quantity').fill('5');

  const placeholder: string =
    (await page
      .getByLabel('text-field-serial_numbers', { exact: true })
      .getAttribute('placeholder')) || '';

  expect(placeholder).toContain('+');

  let sn = 1;

  sn = Number.parseInt(placeholder.split('+')[0].trim());

  // Generate some new serial numbers
  await page
    .getByLabel('text-field-serial_numbers', { exact: true })
    .fill(`${sn}, ${sn + 1}`);

  // Accept the suggested batch code
  await page
    .getByRole('img', { name: 'field-batch_code-accept-placeholder' })
    .click();

  await page.getByLabel('tree-field-location').click();
  await page.getByLabel('tree-field-location').fill('Reel');
  await page.getByText('Storage for component reels').click();
  await page.getByRole('button', { name: 'Submit' }).click();

  // Should be an error as the number of serial numbers doesn't match the quantity
  await page.getByText('Errors exist for one or more').waitFor();
  await page.getByText('Number of unique serial').waitFor();

  // Fix the quantity
  await page.getByLabel('number-field-quantity').fill('2');
  await page.waitForTimeout(250);
  await page.getByRole('button', { name: 'Submit' }).click();

  // Check that new serial numbers have been created
  await page
    .getByRole('cell', { name: `# ${sn}` })
    .first()
    .waitFor();
  await page
    .getByRole('cell', { name: `# ${sn + 1}` })
    .first()
    .waitFor();

  // Cancel one of the newly created outputs
  const cell = await page.getByRole('cell', { name: `# ${sn}` });
  const row = await getRowFromCell(cell);
  await row.getByLabel(/row-action-menu-/i).click();
  await page.getByRole('menuitem', { name: 'Cancel' }).click();
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Build outputs have been cancelled').waitFor();

  // Complete the other output
  const cell2 = await page.getByRole('cell', { name: `# ${sn + 1}` });
  const row2 = await getRowFromCell(cell2);
  await row2.getByLabel(/row-action-menu-/i).click();
  await page.getByRole('menuitem', { name: 'Complete' }).click();
  await page.getByLabel('tree-field-location').click();
  await page.getByLabel('tree-field-location').fill('Mechanical');
  await page.getByText('Mechanical Lab').click();
  await page.waitForTimeout(100);
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Build outputs have been completed').waitFor();

  // Check for expected UI elements in the "scrap output" dialog
  const cell3 = await page.getByRole('cell', { name: '16', exact: true });
  const row3 = await getRowFromCell(cell3);
  await row3.getByLabel(/row-action-menu-/i).click();
  await page.getByRole('menuitem', { name: 'Scrap' }).click();

  await page
    .getByText(
      'Selected build outputs will be completed, but marked as scrapped'
    )
    .waitFor();
  await page.getByRole('cell', { name: 'Quantity: 16' }).waitFor();

  // Adjust the quantity field - we will only 'partially' scrap this output
  await page.getByRole('textbox', { name: 'number-field-quantity' }).fill('10');

  // Next, adjust the "location" field - and check that the "quantity" field does not change
  // Ref: https://github.com/inventree/InvenTree/pull/12081
  await page.getByLabel('tree-field-location').fill('mechanical');
  await page.getByText('Mechanical Lab').click();
  await page.waitForTimeout(250);

  // Check the 'quantity' value again - it should not have changed
  const quantityValue = await page
    .getByRole('textbox', { name: 'number-field-quantity' })
    .inputValue();
  expect(quantityValue).toBe('10');

  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
});

test('Build Order - Allocation', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  await navigate(page, 'manufacturing/build-order/1/line-items');

  // Expand the R_10K_0805 line item
  await page.getByText('R_10K_0805_1%').first().click();
  await page.getByText('Reel Storage').waitFor();
  await page.getByText('R_10K_0805_1%').first().click();

  await page.reload();

  // The capacitor stock should be fully allocated
  const cell = await page.getByRole('cell', { name: /C_1uF_0805/ });
  const row = await getRowFromCell(cell);

  await row.getByText(/150 \/ 150/).waitFor();

  // Open the allocation menu for the red widget
  const mainRedWidget = await page.getByRole('cell', { name: 'Red Widget' });
  const mainRedRow = await getRowFromCell(mainRedWidget);

  await mainRedRow.getByLabel(/row-action-menu-/i).click();

  await page
    .getByRole('menuitem', { name: 'Allocate Stock', exact: true })
    .waitFor();

  await page.keyboard.press('Escape');

  // Expand this row
  await cell.click();
  await page.getByRole('cell', { name: '2022-4-27', exact: true }).waitFor();
  await page.getByRole('cell', { name: 'Reel Storage', exact: true }).waitFor();

  // Navigate to the "Incomplete Outputs" tab
  await loadTab(page, 'Incomplete Outputs');

  // Find output #7
  const output7 = await page
    .getByRole('cell', { name: '# 7' })
    .locator('xpath=ancestor::tr')
    .first();

  // Expecting 3/4 allocated outputs
  await output7.getByText('3 / 4').waitFor();

  // Expecting 0/3 completed tests
  await output7.getByText('0 / 3').waitFor();

  // Expand the output
  await output7.click();

  await page.getByText('Build Output Stock Allocation').waitFor();
  await page.getByText('Serial Number: 7').waitFor();

  // Data of expected rows
  const data = [
    {
      name: 'Red Widget',
      ipn: 'widget.red',
      available: '123',
      required: '3',
      allocated: '3'
    },
    {
      name: 'Blue Widget',
      ipn: 'widget.blue',
      available: '129',
      required: '5',
      allocated: '5'
    },
    {
      name: 'Pink Widget',
      ipn: 'widget.pink',
      available: '4',
      required: '4',
      allocated: '0'
    },
    {
      name: 'Green Widget',
      ipn: 'widget.green',
      available: '245',
      required: '6',
      allocated: '6'
    }
  ];

  // Check for expected rows
  for (let idx = 0; idx < data.length; idx++) {
    const item = data[idx];

    const cell = await page.getByRole('cell', { name: item.name });
    const row = await getRowFromCell(cell);
    const progress = `${item.allocated} / ${item.required}`;

    await row.getByRole('cell', { name: item.ipn }).first().waitFor();
    await row.getByRole('cell', { name: item.available }).first().waitFor();
    await row.getByRole('cell', { name: progress }).first().waitFor();
  }

  // Check for expected buttons on Red Widget
  const redWidget = await page.getByRole('cell', { name: 'Red Widget' });
  const redRow = await getRowFromCell(redWidget);

  await redRow.getByLabel(/row-action-menu-/i).click();

  const allocateStockBtn = page.getByRole('menuitem', {
    name: 'Allocate Stock',
    exact: true
  });
  await expect(allocateStockBtn).toBeEnabled();

  await page
    .getByRole('menuitem', { name: 'Deallocate Stock', exact: true })
    .waitFor();
});

test('Build Order - Auto Allocate Tracked', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'manufacturing/build-order/27/consumed-stock'
  });

  // Check some tabs along the way
  await loadTab(page, 'Child Build Orders');
  await page
    .getByRole('button', { name: 'action-button-add-build-order' })
    .waitFor();

  await loadTab(page, 'Incomplete Outputs');

  await page.getByRole('cell', { name: '0 / 6' }).waitFor();

  // Auto-allocate tracked stock
  await page
    .getByRole('button', { name: 'action-button-auto-allocate-' })
    .click();

  // Wait for auto-filled form field
  await page.getByText('Factory').waitFor();
  await page.getByRole('button', { name: 'Submit' }).click();

  // Wait for one of the required parts to be allocated
  await page.getByRole('cell', { name: '1 / 6' }).waitFor({ timeout: 7500 });

  // Deallocate the item to return to the initial state
  const cell = await page.getByRole('cell', { name: '# 555' });
  await clickOnRowMenu(cell);
  await page.getByRole('menuitem', { name: 'Deallocate' }).click();
  await page.getByRole('button', { name: 'Submit' }).click();

  await page.getByRole('cell', { name: '0 / 6' }).waitFor({ timeout: 7500 });
});

// Test partial stock consumption against build order
test('Build Order - Consume Stock', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'manufacturing/build-order/28/line-items'
  });

  // Duplicate this build order, to ensure a fresh run each time
  await page.getByRole('button', { name: 'action-menu-build-order-' }).click();
  await page.getByRole('menuitem', { name: 'Duplicate' }).click();
  await submitForm(page, 'Item Created');

  // Issue the order
  await page.getByRole('button', { name: 'Issue Order' }).click();
  await page.getByRole('button', { name: 'Submit' }).click();

  await page.getByText('Production').first().waitFor();
  await page.getByRole('button', { name: 'Complete Order' }).waitFor();

  // Navigate to the "required parts" tab - and auto-allocate stock
  await loadTab(page, 'Required Parts');
  await page
    .getByRole('button', { name: 'action-button-auto-allocate-' })
    .click();
  await page.getByRole('button', { name: 'Submit' }).click();

  // Task progress should be updated by the background worker thread
  await page.getByText('Allocating stock to build order').waitFor();
  await page.getByText('Stock allocation complete').waitFor();

  // Check for allocated stock
  await page.getByText('15 / 15').waitFor();
  await page.getByText('10 / 10').waitFor();
  await page.getByText('5 / 5').waitFor();

  // Consume a single allocated item against the order
  await loadTab(page, 'Allocated Stock');
  await page.getByRole('checkbox', { name: 'Select record 1' }).check();
  await page
    .getByRole('button', { name: 'action-button-consume-stock' })
    .click();
  await page
    .getByRole('textbox', { name: 'text-field-notes' })
    .fill('consuming a single item');
  await page.waitForTimeout(250);
  await page.getByRole('button', { name: 'Submit' }).click();

  // Confirm progress and success
  await page.getByText('Consuming allocated stock').waitFor();
  await page.getByText('Stock consumed successfully').waitFor();

  // Consume the rest of the stock via line items
  await loadTab(page, 'Required Parts');
  await page.getByText('10K resistor in 0805 SMD').first().waitFor();

  await page.getByRole('checkbox', { name: 'Select all records' }).check();
  await page
    .getByRole('button', { name: 'action-button-consume-stock' })
    .click();
  await page
    .getByRole('textbox', { name: 'text-field-notes' })
    .fill('consuming remaining items');
  await page.waitForTimeout(250);
  await page.getByRole('button', { name: 'Submit' }).click();

  await page.getByText('Consuming allocated stock').waitFor();
  await page.getByText('Stock consumed successfully').waitFor();

  await page.getByText('Fully consumed').first().waitFor();
  await page.getByText('15 / 15').first().waitFor();

  // There should now not be any allocated stock remaining
  await loadTab(page, 'Allocated Stock');
  await page.getByText('No records found').first().waitFor();

  await loadTab(page, 'Consumed Stock');
  await page.getByRole('cell', { name: 'Thumbnail C_1uF_0805' }).waitFor();
  await page.getByRole('cell', { name: 'Thumbnail M3x8 Torx' }).waitFor();
  await page.getByRole('cell', { name: 'Thumbnail R_10K_0805_1%' }).waitFor();
  await page.getByText('1 - 3 / 3').waitFor();
});

test('Build Order - Edit Allocation to Zero and History', async ({
  browser
}) => {
  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: 'manufacturing/build-order/28/line-items'
  });

  // Duplicate this build order, to ensure a fresh run each time
  await page.getByRole('button', { name: 'action-menu-build-order-' }).click();
  await page.getByRole('menuitem', { name: 'Duplicate' }).click();
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Item Created').waitFor();

  // Issue the order
  await page.getByRole('button', { name: 'Issue Order' }).click();
  await page.getByRole('button', { name: 'Submit' }).click();

  await page.getByText('Production').first().waitFor();
  await page.getByRole('button', { name: 'Complete Order' }).waitFor();

  // Auto-allocate stock
  await loadTab(page, 'Required Parts');
  await page
    .getByRole('button', { name: 'action-button-auto-allocate-' })
    .click();
  await page.getByRole('button', { name: 'Submit' }).click();

  await page.getByText('Allocating stock to build order').waitFor();
  await page.getByText('Stock allocation complete').waitFor();

  // Navigate to Allocated Stock (BuildAllocatedStockTable)
  const itemsResponsePromise = page.waitForResponse(
    (resp) =>
      resp.url().includes('/api/build/item/') &&
      resp.request().method() === 'GET' &&
      resp.status() === 200
  );
  await loadTab(page, 'Allocated Stock');
  const itemsData = await (await itemsResponsePromise).json();
  const firstStockItemId = (itemsData.results ?? itemsData)[0].stock_item;
  await page.getByText('1 - 3 / 3').waitFor();

  // Edit the first allocation to a non-zero quantity, then to 0 (which deletes it)
  const firstRow = page.getByRole('row').nth(1);

  await firstRow.getByLabel(/row-action-menu-/i).click();
  await page.getByRole('menuitem', { name: 'Edit' }).click();
  await page.getByLabel('number-field-quantity').fill('2');
  await page.getByRole('button', { name: 'Submit' }).click();
  await firstRow.getByRole('cell', { name: '2', exact: true }).waitFor();

  await firstRow.getByLabel(/row-action-menu-/i).click();
  await page.getByRole('menuitem', { name: 'Edit' }).click();
  await page.getByLabel('number-field-quantity').fill('0');
  await page.getByRole('button', { name: 'Submit' }).click();

  // Verify the deleted allocation row is removed from the table
  await page.getByText('1 - 2 / 2').waitFor();
  await expect(
    page.getByRole('cell', { name: 'Thumbnail R_10K_0805_1%' })
  ).toHaveCount(0);

  // Remove the next allocation via the row Remove action
  await page
    .getByRole('row')
    .nth(1)
    .getByLabel(/row-action-menu-/i)
    .click();
  await page.getByRole('menuitem', { name: 'Remove' }).click();
  await page.getByRole('button', { name: 'Remove', exact: true }).click();
  await page.getByText('1 - 1 / 1').waitFor();

  // Cancel the duplicated build order to release any remaining allocated stock
  await page.getByRole('button', { name: 'action-menu-build-order-' }).click();
  await page.getByRole('menuitem', { name: 'Cancel' }).click();
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Cancelled').first().waitFor();

  // Verify the stock allocation audit events appear in the stock item's History tab
  await navigate(page, `stock/item/${firstStockItemId}/history`);
  await loadTab(page, 'History', true);
  await page.getByText('Stock deallocated').first().waitFor();
  await page.getByText('Stock allocation edited').first().waitFor();
  await page.getByText('Stock allocated').first().waitFor();
  await page.getByText('Previous Quantity:').first().waitFor();
  await page.getByText('New Quantity:').first().waitFor();
});

test('Build Order - Tracked Outputs', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'manufacturing/build-order/10/incomplete-outputs'
  });

  const cancelBuildOutput = async (cell: any) => {
    await clickOnRowMenu(cell);
    await page.getByRole('menuitem', { name: 'Cancel' }).click();
    await page.getByRole('button', { name: 'Submit', exact: true }).click();
    await page.getByText('Build outputs have been cancelled').waitFor();
  };

  // Ensure table has loaded
  await page.getByRole('cell', { name: '# 13' }).waitFor();

  // Check if the build output "#15" exists. If so, remove it.
  const existingCell = await page.getByRole('cell', { name: '# 15' });
  if (await existingCell.isVisible()) {
    await cancelBuildOutput(existingCell);
  }

  // Create a new build output, serial number 15
  await page
    .getByRole('button', { name: 'action-button-add-build-output' })
    .click();
  await page.getByLabel('number-field-quantity').fill('1');
  await page
    .getByLabel('text-field-serial_numbers', { exact: true })
    .fill('15');
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Build output created').waitFor();

  const cell = await page.getByRole('cell', { name: '# 15' });
  const row = await getRowFromCell(cell);

  // Open allocation menu for this output
  await clickOnRowMenu(cell);
  await page.getByRole('menuitem', { name: 'Allocate', exact: true }).click();

  // Select a particular tracked item to allocate
  const allocationCell = await page.getByRole('cell', { name: '002.01-PCBA' });
  const allocationRow = await getRowFromCell(allocationCell);
  await clickOnRowMenu(allocationCell);
  await page
    .getByRole('menuitem', { name: 'Allocate Stock', exact: true })
    .click();

  // Check for expected text
  await page
    .getByLabel('Build Output', { exact: true })
    .getByText('Serial Number: 15')
    .waitFor();

  // The stock item should be pre-filled based on serial number
  await page.getByRole('cell', { name: 'Thumbnail 002.01-PCBA |' }).waitFor();
  await page.getByRole('button', { name: 'Submit' }).isEnabled();
  await page.getByRole('button', { name: 'Submit' }).click();

  await page.getByText('Stock items allocated').waitFor();

  await allocationRow.getByText('1 / 1').waitFor();

  // Close the allocation wizard
  await page.getByRole('button', { name: 'close-allocation-drawer' }).click();

  // Check that the output is now allocated as expected
  await row.getByText('1 / 6').waitFor();
  await row.getByText('0 / 2').waitFor();

  // Cancel the build output to return to the original state
  await cancelBuildOutput(cell);

  // Next, complete a new output and auto-allocate items based on serial number
  // Cancel build output "#16" if it exists
  const existingCell16 = await page.getByRole('cell', { name: '# 16' });
  if (await existingCell16.isVisible()) {
    await cancelBuildOutput(existingCell16);
  }

  await page
    .getByRole('button', { name: 'action-button-add-build-output' })
    .click();
  await page.getByLabel('number-field-quantity').fill('1');
  await page
    .getByLabel('text-field-serial_numbers', { exact: true })
    .fill('16');
  await page
    .getByRole('switch', { name: 'boolean-field-auto_allocate' })
    .click();
  await page.getByRole('button', { name: 'Submit' }).click();

  const newCell = await page.getByRole('cell', { name: '# 16' });
  const newRow = await getRowFromCell(newCell);

  await newRow.getByText('1 / 6').waitFor();
  await newRow.getByText('0 / 2').waitFor();

  // Cancel this output too
  await cancelBuildOutput(newCell);
});

test('Build Order - Filters', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  await navigate(page, 'manufacturing/index/buildorders');

  await clearTableFilters(page);

  // Check for expected pagination text i.e. (1 - 24 / 24)
  // Note: Due to other concurrent tests, the number of build orders may vary
  await page.getByText(/1 - \d+ \/ \d+/).waitFor();
  await page.getByPlaceholder('Search').fill('23');
  await page.getByRole('cell', { name: 'BO0023' }).waitFor();

  // Toggle 'Outstanding' filter
  await setTableChoiceFilter(page, 'Outstanding', 'Yes');
  await tableSearch(page, '1');
  await page.getByRole('cell', { name: 'BO0017' }).waitFor();

  await clearTableFilters(page);
  await clearTableSearch(page);
  await setTableChoiceFilter(page, 'Outstanding', 'No');

  await page.getByText(/1 - \d+ \/ \d+/).waitFor();

  await clearTableFilters(page);

  // Filter by custom status code
  await setTableChoiceFilter(page, 'Status', 'Pending Approval');

  // Single result - navigate through to the build order
  await page.getByText('1 - 1 / 1').waitFor();
  await page.getByRole('cell', { name: 'BO0023' }).click();

  await page.getByText('On Hold').first().waitFor();
  await page.getByText('Pending Approval').first().waitFor();
});

test('Build Order - Duplicate', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  await navigate(page, 'manufacturing/build-order/24/details');

  await openDetailAction(page, 'build-order', 'duplicate');

  // Ensure a new reference is suggested
  await expect(
    page.getByLabel('text-field-reference', { exact: true })
  ).not.toBeEmpty();

  await page
    .getByLabel('text-field-link', { exact: true })
    .fill('https://wiki.example.com/build');

  // Submit the duplicate request and ensure it completes
  await page.getByRole('button', { name: 'Submit' }).isEnabled();
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByRole('tab', { name: 'Build Details' }).waitFor();
  await page.getByRole('tab', { name: 'Build Details' }).click();

  await page.getByText('Pending').first().waitFor();

  // The external link should be displayed on the details panel
  await getDetailsValue(page, 'https://wiki.example.com/build').waitFor();

  // Create a build output
  await loadTab(page, 'Incomplete Outputs');
  await page
    .getByRole('button', { name: 'action-button-add-build-output' })
    .click();
  await page
    .getByRole('textbox', { name: 'text-field-batch_code' })
    .fill('BATCH-001');
  await page.getByRole('button', { name: 'Submit' }).click();

  // Cancel (delete) the build output
  const cell = await page.getByRole('cell', { name: 'BATCH-001' }).first();
  await clickOnRowMenu(cell);
  await page.getByRole('menuitem', { name: 'Cancel' }).click();
  await page.getByRole('button', { name: 'Submit' }).click();

  // no more build outputs
  await page.getByText('No records found').waitFor();

  // Cancel the build
  await page.getByRole('button', { name: 'action-menu-build-order-' }).click();
  await page
    .getByRole('menuitem', { name: 'action-menu-build-order-actions-cancel' })
    .click();

  await page
    .getByRole('switch', { name: 'boolean-field-remove_allocated_stock' })
    .click();
  await page
    .getByRole('switch', { name: 'boolean-field-remove_incomplete_outputs' })
    .click();
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Cancelled').first().waitFor();
});

// Tests for external build orders
test('Build Order - External', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'manufacturing/index/' });
  await loadTab(page, 'Build Orders');

  // Filter to show only external builds
  await clearTableFilters(page);
  await setTableChoiceFilter(page, 'External', 'Yes');
  await page.getByRole('cell', { name: 'BO0026' }).waitFor();
  await page.getByRole('cell', { name: 'BO0025' }).click();
  await page
    .locator('span')
    .filter({ hasText: /^External$/ })
    .waitFor();

  await loadTab(page, 'Allocated Stock');
  await loadTab(page, 'Incomplete Outputs');
  await page
    .getByText('This build order is fulfilled by an external purchase order')
    .waitFor();

  await loadTab(page, 'External Orders');
  await page.getByRole('cell', { name: 'PO0016' }).click();

  await loadTab(page, 'Attachments');
  await loadTab(page, 'Received Stock');
  await loadTab(page, 'Line Items');

  const cell = await page.getByRole('cell', {
    name: '002.01-PCBA',
    exact: true
  });
  await clickOnRowMenu(cell);

  await page.getByRole('menuitem', { name: 'Receive line item' }).waitFor();
  await page.getByRole('menuitem', { name: 'Duplicate' }).waitFor();
  await page.getByRole('menuitem', { name: 'Edit' }).waitFor();
  await page.getByRole('menuitem', { name: 'View Build Order' }).click();

  // Wait for navigation back to build order detail page
  await page.getByText('Build Order: BO0025', { exact: true }).waitFor();

  // Let's look at BO0026 too
  await navigate(page, 'manufacturing/build-order/26/details');
  await loadTab(page, 'External Orders');

  await clearTableFilters(page);

  await page.getByRole('cell', { name: 'PO0017' }).waitFor();
  await page.getByRole('cell', { name: 'PO0018' }).waitFor();
});

test('Build Order - BOM Quantity', async ({ browser }) => {
  // Validate required build order quantities (based on BOM values)

  const page = await doCachedLogin(browser, { url: 'part/81/bom' });

  // Expected quantity values for the BOM items
  await page.getByText('15(+50)').waitFor();
  await page.getByText('10(+100)').waitFor();

  await loadTab(page, 'Part Details', true);

  // Expected "can build" value: 13
  await getDetailsItem(page, 'Can Build').getByText('13').waitFor();

  await loadTab(page, 'Build Orders');
  await page.getByRole('cell', { name: 'BO0016' }).click();

  await loadTab(page, 'Required Parts');

  const line = await page
    .getByRole('cell', { name: 'Thumbnail R_10K_0805_1%' })
    .locator('div');
  const row2 = await getRowFromCell(line);
  await row2.getByText('1,175').first().waitFor();

  // Test table filtering against the "Required Parts" table
  await clearTableFilters(page);
  await page.getByText('1 - 7 / 7').waitFor();

  // Filter by "available" stock
  await setTableChoiceFilter(page, 'Available', 'Yes');
  await page.getByText('1 - 3 / 3').waitFor();

  await clearTableFilters(page);
  await setTableChoiceFilter(page, 'Available', 'No');
  await page.getByText('1 - 4 / 4').waitFor();
});

// Fully allocated lines are displayed in the allocation form (not silently dropped),
// and any lines with zero quantity are skipped when the form is submitted
test('Build Order - Allocate Fully Allocated Lines', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  const buildId = 991830;

  const mockLine = (
    pk: number,
    name: string,
    quantity: number,
    allocated: number,
    consumed: number
  ) => ({
    pk,
    build: buildId,
    bom_item: pk,
    part: pk,
    part_detail: {
      pk,
      name,
      full_name: name,
      description: `${name} description`,
      active: true,
      trackable: false
    },
    bom_item_detail: { pk, sub_part: pk, quantity: 1 },
    quantity,
    allocated,
    consumed,
    available_stock: 1000,
    available_substitute_stock: 0,
    available_variant_stock: 0,
    in_production: 0,
    scheduled_to_build: 0,
    on_order: 0,
    trackable: false,
    allocations: allocated
      ? [{ pk, stock_item: pk, install_into: null, quantity: allocated }]
      : []
  });

  // Fully allocated lines are listed *before* the partially allocated line,
  // so that the submitted row index differs from the displayed row index
  const lines = [
    mockLine(991831, 'Mock Full Part', 10, 10, 0),
    mockLine(991832, 'Mock Consumed Part', 20, 0, 20),
    mockLine(991833, 'Mock Partial Part', 100, 40, 10)
  ];

  const submissions: any[] = [];

  await page.route('**/api/build/**', async (route) => {
    const url = new URL(route.request().url());
    const method = route.request().method();

    if (url.pathname === `/api/build/${buildId}/`) {
      await route.fulfill({
        json: {
          pk: buildId,
          reference: 'BO-ALLOCATE-TEST',
          title: 'Fully allocated lines',
          part: 991840,
          part_detail: {
            pk: 991840,
            name: 'Mock Assembly',
            full_name: 'Mock Assembly',
            assembly: true,
            active: true
          },
          quantity: 10,
          completed: 0,
          status: 20
        }
      });
    } else if (
      url.pathname === `/api/build/${buildId}/allocate/` &&
      method === 'POST'
    ) {
      submissions.push(route.request().postDataJSON());

      // Reject the first submission, with an error against the first submitted row
      if (submissions.length === 1) {
        await route.fulfill({
          status: 400,
          json: { items: [{ quantity: ['Mock quantity error'] }] }
        });
      } else {
        await route.fulfill({ status: 201, json: {} });
      }
    } else if (url.pathname === '/api/build/line/' && method === 'GET') {
      const results =
        url.searchParams.get('build') === `${buildId}` &&
        !url.searchParams.has('assembly')
          ? lines
          : [];
      await route.fulfill({
        json: url.searchParams.has('limit')
          ? { count: results.length, next: null, previous: null, results }
          : results
      });
    } else {
      await route.continue();
    }
  });

  await navigate(page, `manufacturing/build-order/${buildId}/line-items`);
  await page.getByText('Mock Partial Part', { exact: true }).waitFor();

  // Select all lines, and open the allocation form
  await page.getByRole('checkbox', { name: 'Select all records' }).check();
  await page
    .getByRole('button', { name: 'action-button-allocate-stock' })
    .click();

  const dialog = page.getByRole('dialog');
  const formRow = (name: string) =>
    dialog.getByRole('row').filter({ hasText: name });
  const quantity = (name: string) =>
    formRow(name).getByLabel('number-field-quantity');

  // All selected lines are displayed, and clearly marked
  await dialog.getByText('Fully Allocated Lines').waitFor();
  await formRow('Mock Full Part').getByText('Fully allocated').waitFor();
  await formRow('Mock Consumed Part').getByText('Fully consumed').waitFor();
  await expect(
    formRow('Mock Partial Part').getByText('Fully allocated')
  ).toHaveCount(0);

  await expect(quantity('Mock Full Part')).toHaveValue('0');
  await expect(quantity('Mock Consumed Part')).toHaveValue('0');
  await expect(quantity('Mock Partial Part')).toHaveValue('50');

  // Only the partially allocated line is submitted
  await dialog.getByRole('button', { name: 'Submit' }).click();

  // The error is displayed against the correct row, even though rows were skipped
  await formRow('Mock Partial Part').getByText('Mock quantity error').waitFor();
  await expect(
    formRow('Mock Full Part').getByText('Mock quantity error')
  ).toHaveCount(0);

  expect(submissions[0].items).toHaveLength(1);
  expect(submissions[0].items[0].build_line).toBe(991833);
  expect(submissions[0].items[0].quantity).toBe(50);

  // Over-allocate one of the fully allocated lines, and skip the others
  await quantity('Mock Full Part').fill('5');
  await quantity('Mock Partial Part').fill('0');
  await dialog.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Stock items allocated').waitFor();

  expect(submissions[1].items).toHaveLength(1);
  expect(submissions[1].items[0].build_line).toBe(991831);
  expect(submissions[1].items[0].quantity).toBe(5);
});

test.describe('Build Order - Allocated part identity', () => {
  const buildId = 991810;
  const outputIds = [991811, 991812];
  const partDiffersLabel = 'Allocated part differs from the BOM part';

  function part(
    pk: number,
    name: string,
    revision: string | null,
    IPN: string | null,
    fullName: string
  ) {
    return {
      pk,
      name,
      full_name: fullName,
      revision,
      IPN,
      description: `${name} description`,
      active: true,
      trackable: true,
      assembly: false,
      testable: false
    };
  }

  function allocation(
    pk: number,
    actualPart: ReturnType<typeof part>,
    outputId = outputIds[0]
  ) {
    return {
      pk,
      stock_item: pk,
      part_detail: actualPart,
      install_into: outputId,
      quantity: 1,
      stock_item_detail: {
        pk,
        part: actualPart.pk,
        quantity: 1,
        serial: `COMP-${pk}`,
        batch: ''
      },
      location_detail: { pk: 991813, name: 'Allocation test location' }
    };
  }

  function line(
    requiredPart: ReturnType<typeof part>,
    allocations: ReturnType<typeof allocation>[]
  ) {
    return {
      pk: 991814,
      build: buildId,
      bom_item: 991815,
      part: requiredPart.pk,
      part_detail: requiredPart,
      bom_item_detail: {
        pk: 991815,
        sub_part: requiredPart.pk,
        quantity: 1,
        reference: 'MB',
        allow_variants: true
      },
      quantity: allocations.length,
      allocated: allocations.length,
      consumed: 0,
      available_stock: 10,
      available_substitute_stock: 0,
      available_variant_stock: 0,
      in_production: 0,
      scheduled_to_build: 0,
      on_order: 0,
      trackable: true,
      allocations
    };
  }

  async function mockAllocations(
    page: Page,
    buildLine: ReturnType<typeof line>
  ) {
    const assembly = {
      ...part(
        991816,
        'Allocation test assembly',
        '',
        'ALLOC-TEST',
        'ALLOC-TEST | Allocation test assembly'
      ),
      assembly: true
    };

    await page.route(`**/api/part/${assembly.pk}/bom-validate/**`, (route) =>
      route.fulfill({ json: { bom_validated: true } })
    );
    await page.route('**/api/build/**', async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname === `/api/build/${buildId}/`) {
        await route.fulfill({
          json: {
            pk: buildId,
            reference: 'BO-ALLOCATION-TEST',
            title: 'Allocated part identity',
            part: assembly.pk,
            part_detail: assembly,
            quantity: 2,
            completed: 0,
            status: 20
          }
        });
      } else if (
        url.pathname === '/api/build/line/' &&
        url.searchParams.get('build') === `${buildId}`
      ) {
        const lines = url.searchParams.has('assembly') ? [] : [buildLine];
        await route.fulfill({
          json: url.searchParams.has('limit')
            ? {
                count: lines.length,
                next: null,
                previous: null,
                results: lines
              }
            : lines
        });
      } else if (
        url.pathname === '/api/build/' &&
        url.searchParams.get('parent') === `${buildId}`
      ) {
        await route.fulfill({
          json: { count: 0, next: null, previous: null, results: [] }
        });
      } else {
        await route.continue();
      }
    });
    await page.route('**/api/stock/?*', async (route) => {
      if (
        new URL(route.request().url()).searchParams.get('build') !==
        `${buildId}`
      ) {
        await route.continue();
        return;
      }
      const outputs = outputIds.map((pk, index) => ({
        pk,
        part: assembly.pk,
        part_detail: assembly,
        build: buildId,
        is_building: true,
        quantity: 1,
        serial: `OUTPUT-${index + 1}`,
        status: 10
      }));
      await route.fulfill({
        json: {
          count: outputs.length,
          next: null,
          previous: null,
          results: outputs
        }
      });
    });
  }

  test('places difference icons and uses full names under marked parents', async ({
    browser
  }) => {
    const page = await doCachedLogin(browser);
    const required = part(
      991820,
      'ahr5e-mb',
      'v1.1',
      'AHR5E-MB-V1.1',
      'AHR5E-MB-V1.1 | ahr5e-mb | v1.1'
    );
    const older = part(
      991821,
      'ahr5e-mb',
      'v1.0',
      'AHR5E-MB-V1.0',
      'AHR5E-MB-V1.0 | ahr5e-mb | v1.0'
    );
    const allocations = [
      allocation(991830, required, outputIds[0]),
      allocation(991831, older, outputIds[1]),
      allocation(991832, required, outputIds[1])
    ];
    await mockAllocations(page, line(required, allocations));
    await navigate(
      page,
      `manufacturing/build-order/${buildId}/incomplete-outputs`
    );

    for (const [index, marked] of [false, true].entries()) {
      await page
        .getByRole('cell', { name: `# OUTPUT-${index + 1}`, exact: true })
        .click();
      const drawer = page.getByRole('dialog', {
        name: /Build Output Stock Allocation/
      });
      const parent = await getRowFromCell(
        drawer.getByRole('cell', { name: required.IPN!, exact: true })
      );
      const parentPart = parent
        .getByText(required.name, { exact: true })
        .locator('xpath=ancestor::td[1]');
      await expect(parentPart).toHaveText(required.name);
      await expect(
        parentPart.getByRole('img', { name: partDiffersLabel, exact: true })
      ).toHaveCount(marked ? 1 : 0);
      await parentPart.getByText(required.name, { exact: true }).click();

      for (const record of allocations.filter(
        (item) => item.install_into === outputIds[index]
      )) {
        const row = drawer
          .getByRole('cell', { name: `# COMP-${record.pk}`, exact: true })
          .locator('xpath=ancestor::tr[1]');
        const cell = row.getByRole('cell').first();
        await expect(cell).toHaveText(
          marked ? record.part_detail.full_name : record.part_detail.name
        );
        const icon = cell.getByRole('img', {
          name: partDiffersLabel,
          exact: true
        });
        if (record.part_detail.pk === required.pk) {
          await expect(icon).toHaveCount(0);
        } else {
          await expect(icon).toBeVisible();
        }
      }
      await drawer.getByLabel('close-allocation-drawer').click();
    }
  });
});

// Check the "partial auto-allocation" form options
// Note: This test does not submit any forms (no database changes)
test('Build Order - Auto Allocate Options', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'manufacturing/build-order/10/line-items'
  });

  // The auto-allocate form provides a "build quantity" option
  await page
    .getByRole('button', { name: 'action-button-auto-allocate-' })
    .click();
  await page.getByLabel('number-field-quantity').waitFor();
  await page.getByRole('button', { name: 'Cancel', exact: true }).click();

  // The "complete outputs" form provides an "auto allocate stock" option
  await loadTab(page, 'Incomplete Outputs');
  const cell = await page.getByRole('cell', { name: '# 13' });
  await clickOnRowMenu(cell);
  await page.getByRole('menuitem', { name: 'Complete' }).click();

  const autoAllocate = page.getByRole('switch', {
    name: 'boolean-field-auto_allocate_stock'
  });
  const sourceLocation = page.getByLabel(
    'tree-field-allocation_options.location'
  );
  const warning = page.getByText('this may result in over-allocation');

  await autoAllocate.waitFor();

  // Allocation options are hidden by default
  await expect(sourceLocation).toBeHidden();
  await expect(warning).toBeHidden();

  // Enabling auto-allocation shows the options, and a warning
  await autoAllocate.click();
  await sourceLocation.waitFor();
  // Check default values for the nested allocation options
  await expect(
    page.getByRole('switch', {
      name: 'boolean-field-allocation_options.interchangeable'
    })
  ).toBeChecked();
  await expect(
    page.getByRole('switch', {
      name: 'boolean-field-allocation_options.optional_items'
    })
  ).not.toBeChecked();
  await page
    .getByLabel('choice-field-allocation_options.stock_sort_by')
    .waitFor();
  await warning.waitFor();

  // Disabling auto-allocation hides them again
  await autoAllocate.click();
  await expect(sourceLocation).toBeHidden();
  await expect(warning).toBeHidden();

  await page.getByRole('button', { name: 'Cancel', exact: true }).click();
});
