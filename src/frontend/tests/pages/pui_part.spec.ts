import { expect } from '@playwright/test';
import { createApi } from '../api';
import { test } from '../baseFixtures';
import { allaccessuser, readeruser } from '../defaults';
import {
  clearTableFilters,
  clickOnParamFilter,
  clickOnRowMenu,
  clickOnRowMenuItem,
  deletePart,
  expectTableColumnCount,
  getDetailsItem,
  getDetailsValue,
  getRowFromCell,
  loadTab,
  navigate,
  openDetailAction,
  setTableChoiceFilter,
  showParametricView,
  showTableView,
  submitForm,
  tableSearch
} from '../helpers';

import { adminuser } from '../defaults';

import { doCachedLogin } from '../login';
import { setPluginState, setSettingState } from '../settings';

/**
 * CHeck each panel tab for the "Parts" page
 */
test('Parts - Tabs', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  await page.getByRole('tab', { name: 'Parts' }).click();
  await page.waitForURL('**/part/category/index/**');

  await page
    .getByLabel('panel-tabs-partcategory')
    .getByRole('tab', { name: 'Parts' })
    .click();

  // Select a particular part from the table
  await clearTableFilters(page);
  await page.getByPlaceholder('Search').fill('1551');
  await page.waitForLoadState('networkidle');
  await page.getByText('1551ABK').click();

  await loadTab(page, 'Allocations');
  await loadTab(page, 'Used In');
  await loadTab(page, 'Pricing');
  await loadTab(page, 'Suppliers');
  await loadTab(page, 'Purchase Orders');
  await loadTab(page, 'Stock History');
  await loadTab(page, 'Attachments');
  await loadTab(page, 'Notes');
  await loadTab(page, 'Related Parts');

  // Related Parts
  await page.getByText('1551ACLR').click();
  await loadTab(page, 'Part Details', true);
  await loadTab(page, 'Parameters');

  await page
    .getByLabel('panel-tabs-part')
    .getByRole('tab', { name: 'Stock', exact: true })
    .click();

  await loadTab(page, 'Allocations');
  await loadTab(page, 'Used In');
  await loadTab(page, 'Pricing');

  await navigate(page, 'part/category/index/parts');
  await page.getByText('Blue Chair').click();
  await loadTab(page, 'Bill of Materials');
  await loadTab(page, 'Build Orders');
});

test('Parts - Image Selection', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/911/details' });

  await page.waitForLoadState('networkidle');
  await page.waitForTimeout(250);

  // Select a new image from the available images
  await page
    .getByRole('tabpanel', { name: 'Part Details' })
    .locator('img')
    .first()
    .hover();
  await page
    .getByRole('button', { name: 'action-button-select-from-' })
    .click();
  await page.getByRole('textbox', { name: 'part-thumb-search' }).fill('red');
  await page
    .locator('div')
    .filter({ hasText: /^chair_red\.png \(1\)$/ })
    .nth(1)
    .click();
  await page.getByRole('button', { name: 'Select' }).click();
  await page.getByText('The image has been updated successfully').waitFor();

  // Now remove the associated image
  await page
    .getByRole('tabpanel', { name: 'Part Details' })
    .locator('img')
    .first()
    .hover();
  await page
    .getByRole('button', { name: 'action-button-delete-image' })
    .click();
  await page.getByRole('button', { name: 'Remove' }).click();
  await page.getByText('The image has been removed successfully').waitFor();
});

// Test subscription logic for parts and categories
test('Parts - Subscriptions', async ({ browser }) => {
  const partName = 'M3x10 FHS-PLA';

  // Ensure a clean starting state (e.g. if a previous attempt failed mid-way)
  const api = await createApi({
    username: allaccessuser.username,
    password: allaccessuser.testcred
  });

  const parts = await (
    await api.get('part/', { params: { category: 3, search: partName } })
  ).json();
  const part = parts.find((p: any) => p.name === partName);
  expect(part).toBeTruthy();

  await api.patch('part/category/3/', { data: { starred: false } });
  await api.patch(`part/${part.pk}/`, { data: { starred: false } });
  await api.dispose();

  const page = await doCachedLogin(browser, { url: 'part/category/3/parts' });

  const subscribeButton = page.getByRole('button', {
    name: 'action-button-subscribe-to-'
  });
  const unsubscribeButton = page.getByRole('button', {
    name: 'action-button-unsubscribe-'
  });

  // Click to subscribe to this category
  await subscribeButton.click();
  await page.getByText('Subscription added').waitFor();
  await unsubscribeButton.waitFor();

  // Click to unsubscribe from this category
  await unsubscribeButton.click();
  await page.getByText('Subscription removed').waitFor();
  await subscribeButton.waitFor();

  // Navigate through to a part detail page
  await page.getByRole('cell', { name: `Thumbnail ${partName}` }).click();
  await page.getByText(`Part: ${partName}`).waitFor();

  // Click to subscribe to this part
  await subscribeButton.click();
  await page.getByText('Subscription added').waitFor();
  await unsubscribeButton.waitFor();

  // Click to unsubscribe from this part
  await unsubscribeButton.click();
  await page.getByText('Subscription removed').waitFor();
  await subscribeButton.waitFor();
});

test('Parts - Manufacturer Parts', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/84/' });

  // Load the "suppliers" tab
  await loadTab(page, 'Suppliers');
  await page.getByText('Hammond Manufacturing').click();

  // Wait for manufacturer part page to load
  await page.getByText('1551ACLR - 1551ACLR').waitFor();
  await loadTab(page, 'Parameters');
  await loadTab(page, 'Attachments');
});

test('Parts - Supplier Parts', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/15/suppliers' });

  await loadTab(page, 'Suppliers');
  await page.getByRole('cell', { name: 'DIG-84670-SJI' }).click();
  await loadTab(page, 'Received Stock'); //
  await loadTab(page, 'Purchase Orders');
  await loadTab(page, 'Pricing');
  await page.getByText('DIG-84670-SJI - R_550R_0805_1%').waitFor();
});

test('Parts - BOM', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'part/category/index/parts'
  });

  // Display all active assemblies with validated BOMs
  await clearTableFilters(page);
  await setTableChoiceFilter(page, 'assembly', 'Yes');
  await setTableChoiceFilter(page, 'active', 'Yes');
  await setTableChoiceFilter(page, 'BOM Valid', 'Yes');

  // Navigate to BOM for a particular assembly
  await navigate(page, 'part/87/bom');
  await loadTab(page, 'Bill of Materials');

  // Check for pricing data to be displayed in the table
  await page
    .getByRole('cell', { name: /\$\d+\.\d+ - \$\d+\.\d+/ })
    .first()
    .waitFor();

  // Mouse-hover to display BOM validation info for this assembly
  await page.getByRole('button', { name: 'bom-validation-info' }).hover();
  await page
    .getByText('The Bill of Materials for this part has been validated')
    .waitFor();
  await page.getByText('Validated On: 2025-07-23').waitFor();
  await page.getByText('Robert Shuruncle').waitFor();

  // Move the mouse away
  await page.getByRole('tab', { name: 'Bill of Materials' }).hover();

  // Test sub-assembly row expansion (rows are inserted into the same table)
  const assemblyRow = page
    .getByRole('row')
    .filter({ hasText: 'Widget Board (assembled)' });

  await assemblyRow.getByRole('button', { name: 'nested-row-expand' }).click();
  await page.getByText('R_10R_0402_1%').waitFor();
  await page.getByText('MAX232IDR').waitFor();

  // Collapse the sub-assembly rows
  await assemblyRow
    .getByRole('button', { name: 'nested-row-collapse' })
    .click();
  await expect(page.getByText('MAX232IDR')).toHaveCount(0);

  // Re-expand (from cached data)
  await assemblyRow.getByRole('button', { name: 'nested-row-expand' }).click();
  await page.getByText('MAX232IDR').waitFor();

  // Enable BOM editing - sub-assembly rows are removed
  await page.getByRole('button', { name: 'action-button-edit-bom' }).click();
  await page
    .getByRole('button', { name: 'action-button-finish-editing-' })
    .waitFor();
  await expect(page.getByText('MAX232IDR')).toHaveCount(0);
  await expect(
    page.getByRole('button', { name: 'nested-row-expand' })
  ).toHaveCount(0);

  const cell = await page
    .getByRole('cell', { name: 'Thumbnail 1551ABK' })
    .first();

  await clickOnRowMenu(cell);

  // Check for expected context menu actions
  await page.getByRole('menuitem', { name: 'Edit', exact: true }).waitFor();
  await page.getByRole('menuitem', { name: 'Delete', exact: true }).waitFor();

  await page
    .getByRole('menuitem', { name: 'Edit Substitutes', exact: true })
    .click();
  await page.getByText('Edit BOM Substitutes').waitFor();
  await page.getByText('1551ACLR').first().waitFor();
  await page.getByText('1551AGY').first().waitFor();

  await page.getByLabel('related-field-part').fill('enclosure');
  await page.getByText('1591BTBU').click();

  await page.getByRole('button', { name: 'Add Substitute' }).waitFor();
  await page.getByRole('button', { name: 'Close' }).click();

  // Let's try a BOM which has a "raw amount" which considers the units of the underlying part
  await navigate(page, 'part/109/bom');

  // Wait for the BOM table to load before entering edit mode
  const paintCell = page
    .getByRole('cell', {
      name: 'Thumbnail Green Paint'
    })
    .first();
  await paintCell.waitFor();
  await page.waitForLoadState('networkidle');

  // Enter BOM edit mode - retry if the click is lost while the page is still loading
  await expect(async () => {
    const editButton = page.getByRole('button', {
      name: 'action-button-edit-bom'
    });

    if (await editButton.isVisible()) {
      await editButton.click();
    }

    await page
      .getByRole('button', { name: 'action-button-finish-editing-' })
      .waitFor({ timeout: 2500 });
  }).toPass({ timeout: 20000 });

  await clickOnRowMenuItem(page, paintCell, 'Edit');
  await expect(
    page.getByRole('textbox', { name: 'text-field-raw_amount' })
  ).toHaveValue(/quart/);

  // Try to assign invalid units to this item, which should be rejected by validation
  await page
    .getByRole('textbox', { name: 'text-field-raw_amount' })
    .fill('2 cm');
  await page.getByRole('button', { name: 'Submit' }).click();

  await page.getByText('Errors exist for one or more').waitFor();
  await page.getByText('Could not convert 2 cm to litres').waitFor();
  await page.getByRole('button', { name: 'Cancel' }).click();

  // Create a new BOM item with valid units
  await page.getByRole('button', { name: 'action-menu-add-bom-items' }).click();
  await page
    .getByRole('menuitem', { name: 'action-menu-add-bom-items-add' })
    .click();
  await page
    .getByRole('combobox', { name: 'related-field-sub_part' })
    .fill('red wire');
  await page
    .getByRole('option', { name: 'Thumbnail Silicon Wire 12AWG' })
    .click();
  await page
    .getByRole('textbox', { name: 'text-field-reference' })
    .fill('my-ref');
  await page
    .getByRole('textbox', { name: 'text-field-raw_amount' })
    .fill('3/4 inches');
  await page.getByRole('switch', { name: 'boolean-field-optional' }).click();
  await page.getByRole('button', { name: 'Submit' }).click();

  // Check for the value converted back to [m]
  await page.getByRole('cell', { name: '0.01905' }).first().waitFor();
  await page.getByRole('cell', { name: 'my-ref' }).first().waitFor();
  // Finish editing the BOM
  await page
    .getByRole('button', { name: 'action-button-finish-editing-' })
    .click();
  await page.getByRole('button', { name: 'action-button-edit-bom' }).waitFor();
});

/**
 * Expand and collapse sub-assembly BOMs within the BOM table
 */
test('Parts - BOM Nesting', async ({ browser }) => {
  // Assembly with multiple levels of sub-assemblies
  const page = await doCachedLogin(browser, { url: 'part/113/bom' });

  const row = (text: string) => page.getByRole('row').filter({ hasText: text });

  // Return the cell for a given row and column title
  const cell = async (rowText: string, column: string) => {
    const index = await page
      .locator('thead th')
      .evaluateAll(
        (headers, title) =>
          headers.findIndex((th) => th.textContent?.trim().startsWith(title)),
        column
      );

    expect(index).toBeGreaterThanOrEqual(0);

    return row(rowText).first().locator('td').nth(index);
  };

  const doohickey = row('Doohickey').first();
  await doohickey.waitFor();

  // Sub-assembly rows are not loaded initially
  await expect(page.getByText('M3x10 Torx')).toHaveCount(0);
  await expect(row('Widget Board (assembled)')).toHaveCount(1);

  // Expand the "Doohickey" sub-assembly (quantity 3)
  await doohickey.getByRole('button', { name: 'nested-row-expand' }).click();
  await page.getByText('M3x10 Torx').waitFor();
  await page.getByText('1551ABK').waitFor();

  // Nested "Widget Board (assembled)" row is inserted into the same table
  await expect(row('Widget Board (assembled)')).toHaveCount(2);

  // Pagination only counts the top-level rows
  await page.getByText('1 - 10 / 10').waitFor();

  // Quantity is multiplied by the parent quantity
  const m3x8Quantity = await cell('M3x8 Torx', 'Quantity');
  await expect(m3x8Quantity.getByText('12', { exact: true })).toBeVisible();
  await expect(m3x8Quantity.getByText('4 × 3', { exact: true })).toBeVisible();

  // Total price displays the multiplier and the base price
  await expect(await cell('M3x8 Torx', 'Total Price')).toContainText(
    /3 × \(\$[\d.,]+ - \$[\d.,]+\)/
  );

  // Can build is divided by the parent quantity
  const m3x8Build = await cell('M3x8 Torx', 'Can Build');
  const buildText = await m3x8Build.innerText();
  const buildMatch = buildText.match(/^([\d,]+)\s+([\d,.]+) ÷ 3$/);

  expect(buildMatch).not.toBeNull();

  const chained = Number(buildMatch![1].replaceAll(',', ''));
  const unit = Number(buildMatch![2].replaceAll(',', ''));

  expect(chained).toBe(Math.trunc(unit / 3));

  // Expand the nested "Widget Board (assembled)" sub-assembly (quantity 1)
  await row('Widget Board (assembled)')
    .nth(1)
    .getByRole('button', { name: 'nested-row-expand' })
    .click();
  await page.getByText('MAX232IDR').waitFor();

  // Quantity is multiplied through each level
  const capQuantity = await cell('C_1uF_0402', 'Quantity');
  await expect(capQuantity.getByText('57', { exact: true })).toBeVisible();
  await expect(
    capQuantity.getByText('19 × 1 × 3', { exact: true })
  ).toBeVisible();

  // Widget Board (PCB) line item with quantity 3
  const pcbQuantity = await cell('PCB3, PCB4, PCB5', 'Quantity');
  await expect(pcbQuantity.getByText('9', { exact: true })).toBeVisible();
  await expect(
    pcbQuantity.getByText('3 × 1 × 3', { exact: true })
  ).toBeVisible();

  // Collapse the nested sub-assembly - its rows are removed
  await row('Widget Board (assembled)')
    .nth(1)
    .getByRole('button', { name: 'nested-row-collapse' })
    .click();
  await expect(page.getByText('MAX232IDR')).toHaveCount(0);
  await expect(page.getByText('M3x10 Torx')).toHaveCount(1);

  // Collapse the top-level sub-assembly - all descendant rows are removed
  await doohickey.getByRole('button', { name: 'nested-row-collapse' }).click();
  await expect(page.getByText('M3x10 Torx')).toHaveCount(0);
  await expect(row('Widget Board (assembled)')).toHaveCount(1);

  // Re-expand - nested sub-assemblies remain collapsed
  await doohickey.getByRole('button', { name: 'nested-row-expand' }).click();
  await page.getByText('M3x10 Torx').waitFor();
  await expect(page.getByText('MAX232IDR')).toHaveCount(0);

  // Searching reloads the table, which discards sub-assembly rows
  await tableSearch(page, 'Doohickey');
  await expect(page.getByText('M3x10 Torx')).toHaveCount(0);
  await expect(
    page.getByRole('button', { name: 'nested-row-collapse' })
  ).toHaveCount(0);
});

/**
 * Clicking a BOM row opens the sub-part (but not while editing the BOM)
 */
test('Parts - BOM Navigation', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/104/bom' });

  const cell = page.getByText('Blue Paint', { exact: true }).first();
  const details = page.getByRole('link', { name: 'details-part-89' });

  // While editing, clicking a row does not open the sub-part
  await page.getByRole('button', { name: 'action-button-edit-bom' }).click();
  await page
    .getByRole('button', { name: 'action-button-finish-editing-' })
    .waitFor();
  await cell.click();
  await page.waitForTimeout(500);
  await expect(details).toHaveCount(0);
  await expect(page).toHaveURL(/part\/104\/bom/);

  // Otherwise, clicking a row opens the sub-part
  // (either directly, or via the preview drawer, depending on user settings)
  await navigate(page, 'part/104/bom');
  await cell.click();
  await page.getByText('Part: Blue Paint').or(details).first().waitFor();

  // Sub-assembly rows can still be expanded and collapsed,
  // without opening the sub-assembly part
  await navigate(page, 'part/87/bom');

  const assemblyRow = page
    .getByRole('row')
    .filter({ hasText: 'Widget Board (assembled)' });
  const assemblyDetails = page.getByRole('link', { name: 'details-part-88' });

  await assemblyRow.getByRole('button', { name: 'nested-row-expand' }).click();
  await page.getByText('MAX232IDR').waitFor();
  await expect(assemblyDetails).toHaveCount(0);
  await expect(page).toHaveURL(/part\/87\/bom/);

  await assemblyRow
    .getByRole('button', { name: 'nested-row-collapse' })
    .click();
  await expect(page.getByText('MAX232IDR')).toHaveCount(0);
  await expect(assemblyDetails).toHaveCount(0);
  await expect(page).toHaveURL(/part\/87\/bom/);

  // Clicking a nested row opens the part for that row
  await assemblyRow.getByRole('button', { name: 'nested-row-expand' }).click();
  await page.getByText('MAX232IDR').click();
  await page
    .getByText('Part: MAX232IDR')
    .or(page.getByRole('link', { name: 'details-part-61' }))
    .first()
    .waitFor();
});

/**
 * Perform BOM validation process
 * Note that this is a "background task" which is monitored by the "useBackgroundTask" hook
 */
test('Parts - BOM Validation', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/107/bom' });

  // Enable BOM editing
  await page.getByRole('button', { name: 'action-button-edit-bom' }).click();
  await page
    .getByRole('button', { name: 'action-button-finish-editing-' })
    .waitFor();

  // Edit line item, to ensure BOM is not valid
  const cell = await page.getByRole('cell', { name: 'paint', exact: true });

  await clickOnRowMenu(cell);
  await page.getByRole('menuitem', { name: 'Edit', exact: true }).click();

  const input = await page.getByRole('textbox', {
    name: 'text-field-raw_amount'
  });

  const value = await input.inputValue();

  const nextValue = Number.parseFloat(value) + 0.24;

  await input.fill(`${nextValue.toFixed(3)}`);
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('BOM item updated').waitFor();

  // The BOM validation status is updated by a background task -
  // wait for the BOM to be marked as "not validated" before reloading the page
  const api = await createApi({});

  await expect
    .poll(
      async () =>
        (await (await api.get('part/107/bom-validate/')).json()).bom_validated,
      { timeout: 60000 }
    )
    .toBe(false);

  await api.dispose();

  await page.reload();
  await loadTab(page, 'Bill of Materials');

  // Run BOM validation step
  await page
    .getByRole('button', { name: 'action-button-validate-bom' })
    .click();
  await page.getByRole('button', { name: 'Submit' }).click();

  // Background task monitoring
  await page.getByText('Validating BOM').waitFor();
  await page.getByText('BOM validated').waitFor();

  await page.getByRole('button', { name: 'bom-validation-info' }).hover();
  await page.getByText('Validated By: allaccessAlly').waitFor();
});

test('Parts - BOM Comparison', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/104/bom' });

  await page
    .getByRole('button', { name: 'action-button-compare-bill-of' })
    .click();
  await page.getByText('Select an assembly to view').waitFor();
  await page
    .getByRole('combobox', { name: 'related-field-assembly' })
    .fill('blue round table');
  await page.getByText('Blue Round TableA round table').click();

  await page.getByRole('columnheader', { name: 'Quantity' }).first().waitFor();
  await page.getByRole('columnheader', { name: 'Changes' }).first().waitFor();

  await page.getByText('No changes').first().waitFor();
  await page.getByText('Part added to BOM').first().waitFor();
  await page.getByText('Removed from BOM').first().waitFor();

  // Change display mode
  await page
    .getByRole('combobox', { name: 'bom-compare-display-mode' })
    .click();
  await page.getByRole('option', { name: 'Show different Parts' }).click();

  // Use URL params to compare directly
  await navigate(page, 'part/108/bom?compare=107');
  await page.waitForLoadState('networkidle');
  await page.getByText('0.125').nth(1).waitFor();
  await page.getByText('Red Paint', { exact: true }).first().waitFor();
  await page.getByText('Blue Paint', { exact: true }).first().waitFor();
});

test('Parts - Used In', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/4/used_in' });

  // Check for expected elements
  await page.getByRole('button', { name: 'Assembly', exact: true }).waitFor();
  await page.getByText('R33, R34, R35, R36').waitFor();

  // Edit row
  const cell = await page.getByRole('cell', { name: 'Thumbnail Test Board 1' });
  await cell.click({ button: 'right' });
  await page.getByRole('menuitem', { name: 'Edit' }).first().click();
  await page.getByRole('textbox', { name: 'text-field-reference' }).waitFor();
  await page.getByRole('button', { name: 'Cancel' }).click();

  // Attempt to replace this part in multiple assemblies
  await page.getByRole('checkbox', { name: 'Select all records' }).click();
  await page.getByRole('button', { name: 'action-button-replace-' }).click();
  await page.getByText('This action cannot be easily undone').waitFor();

  // Submit the form - locked parts should throw an error
  await page.getByRole('button', { name: 'Replace', exact: true }).click();

  await page.getByText('Form Error').waitFor();
  await page
    .getByText('BOM item cannot be modified - assembly is locked')
    .waitFor();
});

test('Parts - Editing', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/104/details' });

  await page.getByText('A square table - with blue paint').first().waitFor();

  // Open part edit dialog
  await page.keyboard.press('Control+E');

  const keywords = await page
    .getByLabel('text-field-keywords', { exact: true })
    .inputValue();
  await page
    .getByLabel('text-field-keywords', { exact: true })
    .fill(keywords ? '' : 'table furniture');

  // Test URL validation
  await page
    .getByRole('textbox', { name: 'text-field-link', exact: true })
    .fill('htxp-??QQQ++');
  await page.waitForTimeout(200);
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Enter a valid URL.').waitFor();

  // Fill with an empty URL
  const description = await page
    .getByLabel('text-field-description', { exact: true })
    .inputValue();

  await page
    .getByRole('textbox', { name: 'text-field-link', exact: true })
    .fill('');
  await page
    .getByLabel('text-field-description', { exact: true })
    .fill(`${description}+`);
  await page.waitForTimeout(200);
  await submitForm(page, 'Item Updated');
});

test('Parts - Locking', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/104/bom' });

  await loadTab(page, 'Bill of Materials');

  // Enable BOM editing
  await page.getByRole('button', { name: 'action-button-edit-bom' }).click();
  await page
    .getByRole('button', { name: 'action-button-finish-editing-' })
    .waitFor();

  await page
    .getByRole('button', { name: 'action-menu-add-bom-items' })
    .waitFor();

  await loadTab(page, 'Parameters');
  await expect(async () => {
    await page.keyboard.press('Escape');
    await page
      .getByRole('button', { name: 'action-menu-add-parameters' })
      .click({ timeout: 3000 });
    await page
      .getByRole('menuitem', {
        name: 'action-menu-add-parameters-create-parameter'
      })
      .click({ timeout: 3000 });
  }).toPass({ timeout: 20000 });

  // Navigate to a known assembly which *is* locked
  await navigate(page, 'part/100/bom');
  await loadTab(page, 'Bill of Materials');
  await page.getByLabel('part-lock-icon').waitFor();
  await page.getByText('Part is Locked', { exact: true }).waitFor();

  // Check expected "badge" values
  await page.getByText('In Stock: 13').waitFor();
  await page.getByText(/Required: \d+/).waitFor();
  await page.getByText('In Production: 50').waitFor();

  // Check the "parameters" tab also
  await loadTab(page, 'Parameters');
  await page.getByText('This item is locked').waitFor();

  // Toggle the lock state via the lock icon (regression test)
  await loadTab(page, 'Bill of Materials');
  const lockIcon = page.getByLabel('part-lock-icon');

  try {
    // Unlock the part
    await lockIcon.click();
    await page.getByText('Part unlocked').waitFor();
    await expect(
      page.getByText('Part is Locked', { exact: true })
    ).not.toBeVisible();

    // Re-lock the part
    await expect(lockIcon).toBeEnabled();
    await lockIcon.click();
    await page.getByText('Part locked').waitFor();
    await page.getByText('Part is Locked', { exact: true }).waitFor();
  } finally {
    // Ensure the part is left locked, even if the test fails part-way
    const api = await createApi({});
    await api.patch('part/100/', { data: { locked: true } });
    await api.dispose();
  }
});

test('Parts - Details', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/113/details' });

  // Check for expected values on this page
  await page.getByText('Required for Orders').waitFor();
  await page.getByText('Allocated to Sales Orders').waitFor();
  await page.getByText('Can Build').waitFor();

  // The "allocated to sales order" quantity may vary, based on other tests
  await page.getByText(/0 \/ \d+/).waitFor();

  // Depending on the state of other tests, the "In Production" value may vary
  // This could be either 4 / 49, or 5 / 49
  await page.getByText(/[4|5] \/ \d+/).waitFor();

  // Badges
  await page.getByText(/Required: \d+/).waitFor();
  await page.getByText('No Stock').waitFor();
  await page.getByText(/In Production: [4|5]/).waitFor();

  await page.getByText('Creation Date').waitFor();
  await page.getByText('2022-04-29').waitFor();

  await page.getByText('Latest Serial Number').waitFor();

  // Non-consumable part
  await expect(getDetailsItem(page, 'Consumable Part')).toContainText('No');

  // Consumable part
  await navigate(page, 'part/921/details');

  await expect(getDetailsItem(page, 'Consumable Part')).toContainText('Yes');
});

test('Parts - Details - Upload image modal accepts pasted clipboard image', async ({
  browser
}) => {
  const page = await doCachedLogin(browser, { url: 'part/113/details' });

  await page
    .getByRole('tabpanel', { name: 'Part Details' })
    .locator('img')
    .first()
    .hover();

  const uploadButton = page
    .getByLabel('action-button-upload-new-image')
    .first();

  await uploadButton.waitFor();
  await uploadButton.hover();
  await uploadButton.click();

  const uploadModalTitle = page.getByText('Upload Image', { exact: true });
  await uploadModalTitle.waitFor();

  await page.evaluate((pngBase64: string) => {
    const binary = atob(pngBase64);
    const bytes = new Uint8Array(binary.length);

    for (let i = 0; i < binary.length; i++) {
      bytes[i] = binary.charCodeAt(i);
    }

    const imageFile = new File([bytes], 'pasted.png', { type: 'image/png' });
    const dataTransfer = new DataTransfer();
    dataTransfer.items.add(imageFile);

    const pasteEvent = new ClipboardEvent('paste', {
      bubbles: true,
      cancelable: true
    });

    // Firefox does not reliably honour `clipboardData` passed via the
    // ClipboardEvent constructor for synthetic paste events. Define it
    // directly so the app receives the same DataTransfer in all browsers.
    Object.defineProperty(pasteEvent, 'clipboardData', {
      value: dataTransfer
    });

    const pasteTarget = document.activeElement ?? document.body;
    pasteTarget.dispatchEvent(pasteEvent);
  }, 'iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAABhWlDQ1BJQ0MgcHJvZmlsZQAAKJF9kb9Lw0AcxV9TtSItDmYQEQlYneyiIo61CkWoEGqFVh3Mj/6CJg1Jiouj4Fpw8Mdi1cHFWVcHV0EQ/AHiHyBOii5S4veSQosYD4778O7e4+4dwDUqimZ1xQFNt810MiFkc6tC6BU9GAGPCEYlxTLmRDEF3/F1jwBb72Isy//cnyOi5i0FCAjEccUwbeIN4plN22C8T8wrJUklPieeMOmCxI9Mlz1+Y1x0mWOZvJlJzxPzxEKxg+UOVkqmRjxNHFU1nfK5rMcq4y3GWqWmtO7JXhjO6yvLTKc5jCQWsQQRAmTUUEYFNmK06qRYSNN+wsc/5PpFcsnkKkMhxwKq0CC5frA/+N2tVZia9JLCCaD7xXE+xoDQLtCsO873seM0T4DgM3Clt/3VBjD7SXq9rUWPgP5t4OK6rcl7wOUOMPhkSKbkSkGaXKEAvJ/RN+WAgVugb83rrbWP0wcgQ12lboCDQ2C8SNnrPu/u7ezt3zOt/n4Aps9yu33ABq8AAAAJcEhZcwAALiMAAC4jAXilP3YAAAAHdElNRQfqBh4UDgm4/dnOAAAAGXRFWHRDb21tZW50AENyZWF0ZWQgd2l0aCBHSU1QV4EOFwAAABpJREFUKM9jrPivzkAKYGIgEYxqGNUwdDQAACVQAb74u92bAAAAAElFTkSuQmCC');

  await expect(page.getByText('clipboard-image.png')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Submit' })).toBeEnabled();

  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Image uploaded').waitFor();

  await page.reload();

  // Now remove the associated image
  await page
    .getByRole('tabpanel', { name: 'Part Details' })
    .locator('img')
    .first()
    .hover();
  await page
    .getByRole('button', { name: 'action-button-delete-image' })
    .click();
  await page.getByRole('button', { name: 'Remove' }).click();
  await page.getByText('The image has been removed successfully').waitFor();
});

test('Parts - Requirements', async ({ browser }) => {
  // Navigate to the "Widget Assembly" part detail page
  // This part has multiple "variants"
  // We expect that the template page includes variant requirements
  const page = await doCachedLogin(browser, { url: 'part/77/details' });

  // Check top-level badges
  await page.getByText('In Stock: 209').waitFor();
  await page.getByText(/Allocated: \d/).waitFor();
  await page.getByText('Available: 204').waitFor();
  await page.getByText(/Required: 2\d+/).waitFor();
  await page.getByText(/In Production: 2\d\d/).waitFor();

  // Check requirements details
  await page.getByText('204 / 209').waitFor(); // Available stock
  await page.getByText(/0 \/ 1\d+/).waitFor(); // Allocated to build orders
  await page.getByText('5 / 175').waitFor(); // Allocated to sales orders
  await page.getByText(/24 \/ 2\d+/).waitFor(); // In production

  // Let's check out the "variants" for this part, too
  await navigate(page, 'part/81/details'); // WID-REV-A
  await page.getByText('WID-REV-A', { exact: true }).first().waitFor();
  await page.getByText('In Stock: 165').waitFor();
  await page.getByText('Required: 75').waitFor();

  await navigate(page, 'part/903/details'); // WID-REV-B
  await page.getByText('WID-REV-B', { exact: true }).first().waitFor();

  await page.getByText('In Stock: 44').waitFor();
  await page.getByText('Available: 39').waitFor();
  await page.getByText('Required: 100').waitFor();
  await page.getByText(/In Production: 1\d\d/).waitFor();

  await page.getByText('39 / 44').waitFor(); // Available stock
  await page.getByText('5 / 100').waitFor(); // Allocated to sales orders
  await page.getByText('10 / 125').waitFor(); // In production

  // Also check requirements for part with open build orders which have been partially consumed
  await navigate(page, 'part/105/details');

  await page.getByText('Available: 32').waitFor();
  await page.getByText('In Stock: 34').waitFor();
  await page.getByText(/Required: \d+/).waitFor();
});

test('Parts - Allocations', async ({ browser }) => {
  // Let's look at the allocations for a single stock item
  const page = await doCachedLogin(browser, { url: 'stock/item/324/' });
  await loadTab(page, 'Allocations');

  await page.getByRole('button', { name: 'Build Order Allocations' }).waitFor();
  await page.getByRole('cell', { name: 'Making some blue chairs' }).waitFor();
  await page.getByRole('cell', { name: 'Making tables for SO 0003' }).waitFor();

  // Let's look at the allocations for an entire part
  await navigate(page, 'part/74/details');

  // Check that the overall allocations are displayed correctly
  await page.getByText('11 / ').waitFor();
  await page.getByText('5 / ').waitFor();

  // Navigate to the "Allocations" tab
  await loadTab(page, 'Allocations');

  await page.getByRole('button', { name: 'Build Order Allocations' }).waitFor();
  await page.getByRole('button', { name: 'Sales Order Allocations' }).waitFor();

  // Expected order reference values
  await page.getByText('BO0001').waitFor();
  await page.getByText('BO0016').waitFor();
  await page.getByText('BO0019').waitFor();
  await page.getByText('SO0008').waitFor();
  await page.getByText('SO0025').waitFor();

  // Check "progress" bar of BO0001
  const build_order_cell = await page.getByRole('cell', { name: 'BO0001' });
  const build_order_row = await getRowFromCell(build_order_cell);
  await build_order_row.getByText('11 / 75').waitFor();

  // Expand allocations against BO0001
  await build_order_cell.click();
  await page.getByRole('cell', { name: '# 3', exact: true }).waitFor();
  await page.getByRole('cell', { name: 'Room 101', exact: true }).waitFor();
  await build_order_cell.click();

  // Check row options for BO0001
  await build_order_row.getByLabel(/row-action-menu/).click();
  await page.getByRole('menuitem', { name: 'View Build Order' }).waitFor();
  await page.keyboard.press('Escape');

  // Check "progress" bar of SO0025
  const sales_order_cell = await page.getByRole('cell', { name: 'SO0025' });
  const sales_order_row = await getRowFromCell(sales_order_cell);
  await sales_order_row.getByText('3 / 10').waitFor();

  // Expand allocations against SO0025
  await sales_order_cell.click();
  await page.getByRole('cell', { name: '161', exact: true });
  await page.getByRole('cell', { name: '169', exact: true });
  await page.getByRole('cell', { name: '170', exact: true });
  await sales_order_cell.click();

  // Check row options for SO0025
  await sales_order_row.getByLabel(/row-action-menu/).click();
  await page.getByRole('menuitem', { name: 'View Sales Order' }).waitFor();
  await page.keyboard.press('Escape');
});

test('Parts - Pricing (Nothing, BOM)', async ({ browser }) => {
  // Part with no history
  const page = await doCachedLogin(browser, {
    url: 'part/82/pricing',
    user: adminuser
  });

  // Ensure preview panel is enabled for this user
  await setSettingState({
    setting: 'ENABLE_PREVIEW_PANEL',
    value: true,
    type: 'user',
    user: adminuser
  });

  await page.getByText('Small plastic enclosure, black').waitFor();
  await loadTab(page, 'Part Pricing');
  await page.getByLabel('Part Pricing').getByText('Part Pricing').waitFor();
  await page.getByRole('button', { name: 'Pricing Overview' }).waitFor();
  await page.getByText('Last Updated').waitFor();
  await page.getByRole('button', { name: 'Purchase History' }).isDisabled();
  await page.getByRole('button', { name: 'Internal Pricing' }).isDisabled();
  await page.getByRole('button', { name: 'Supplier Pricing' }).isDisabled();

  // Part with history
  await navigate(page, 'part/108/pricing', { waitUntil: 'networkidle' });
  await page.getByText('A chair - with blue paint').waitFor();
  await loadTab(page, 'Part Pricing');
  await page.getByLabel('Part Pricing').getByText('Part Pricing').waitFor();
  await page.getByRole('button', { name: 'Pricing Overview' }).waitFor();
  await page.getByText('Last Updated').waitFor();
  await page.getByRole('button', { name: 'Internal Pricing' }).isDisabled();
  await page.getByRole('button', { name: 'Sale History' }).isDisabled();
  await page.getByRole('button', { name: 'Sale Pricing' }).isDisabled();
  await page.getByRole('button', { name: 'BOM Pricing' }).isEnabled();

  // Overview Graph
  const graph = page.getByLabel('pricing-overview-chart');
  await graph.waitFor();
  await graph
    .getByText(/^\$\d+/)
    .first()
    .waitFor();
  await graph.locator('tspan').filter({ hasText: 'BOM Pricing' }).waitFor();
  await graph.locator('tspan').filter({ hasText: 'Overall Pricing' }).waitFor();

  // BOM Pricing
  await page.getByRole('button', { name: 'BOM Pricing' }).click();
  await page.getByText('Bar Chart').click();
  await page.getByText('Pie Chart').click();
  await page.getByRole('button', { name: 'Quantity', exact: true }).waitFor();
  await page.getByRole('button', { name: 'Unit Price', exact: true }).waitFor();

  // View part details via detail drawer
  await page
    .getByRole('cell', { name: 'Thumbnail Blue Paint' })
    .first()
    .click();
  await page.getByRole('link', { name: 'details-part-' }).first().waitFor();
  await page.getByText('Allocated to Build Orders').waitFor();
  await page.getByText('440[litres]').waitFor();

  // Close the drawer with the escape key
  await page.keyboard.press('Escape');

  // We expect some pricing data to be displayed
  await page
    .getByLabel('BOM Pricing')
    .getByRole('cell', { name: /\$0\.\d+ - \$0\.\d+/ })
    .first()
    .waitFor();

  // BOM Pricing - link-jumping
  await page
    .getByLabel('BOM Pricing')
    .getByRole('table')
    .getByText('Wood Screw')
    .click();

  // We need to navigate via the preview drawer
  await page.getByRole('link', { name: 'details-part-98' }).click();

  await page.waitForURL('**/part/98/**');
});

test('Parts - Pricing (Supplier)', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/55/pricing' });

  await page.getByText('Ceramic capacitor, 100nF in').waitFor();
  await loadTab(page, 'Part Pricing');
  await page.getByLabel('Part Pricing').getByText('Part Pricing').waitFor();
  await page.getByRole('button', { name: 'Pricing Overview' }).waitFor();
  await page.getByText('Last Updated').waitFor();
  await page.getByRole('button', { name: 'Purchase History' }).isEnabled();
  await page.getByRole('button', { name: 'Internal Pricing' }).isDisabled();
  await page.getByRole('button', { name: 'Supplier Pricing' }).isEnabled();

  // Supplier Pricing
  await page.getByRole('button', { name: 'Supplier Pricing' }).click();
  await page.getByRole('button', { name: 'SKU', exact: true }).waitFor();

  // Supplier Pricing - link-jumping
  const target = page.getByText('ARR-26041-LPC').first();
  await target.waitFor();
  await target.click();
  // await page.waitForURL('**/purchasing/supplier-part/697/');
});

test('Parts - Pricing (Variant)', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/106/pricing' });

  await page.getByText('A chair - available in multiple colors').waitFor();
  await loadTab(page, 'Part Pricing');
  await page.getByLabel('Part Pricing').getByText('Part Pricing').waitFor();
  await page.getByRole('button', { name: 'Pricing Overview' }).waitFor();
  await page.getByText('Last Updated').first().waitFor();
  await page.getByRole('button', { name: 'Internal Pricing' }).isEnabled();
  await page.getByRole('button', { name: 'BOM Pricing' }).isEnabled();
  await page.getByRole('button', { name: 'Variant Pricing' }).isEnabled();

  // Variant Pricing
  await page.getByRole('button', { name: 'Variant Pricing' }).click();

  // Variant Pricing - link-jumping
  const target = page.getByText('Green Chair').first();
  await target.waitFor();
  await target.click();
  await page.waitForURL('**/part/109/**');
});

test('Parts - Pricing (Internal)', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/65/pricing' });

  await page.getByText('Socket head cap screw, M2').waitFor();
  await loadTab(page, 'Part Pricing');
  await page.getByLabel('Part Pricing').getByText('Part Pricing').waitFor();
  await page.getByRole('button', { name: 'Pricing Overview' }).waitFor();
  await page.getByText('Last Updated').waitFor();
  await page.getByRole('button', { name: 'Purchase History' }).isDisabled();
  await page.getByRole('button', { name: 'Internal Pricing' }).isEnabled();
  await page.getByRole('button', { name: 'Supplier Pricing' }).isDisabled();

  // Internal Pricing
  await page.getByRole('button', { name: 'Internal Pricing' }).click();
  await page
    .getByRole('button', { name: 'Price Break', exact: true })
    .waitFor();

  // Internal Pricing - editing
  await page.getByRole('row', { name: '1 NZ$' }).getByRole('button').click();
  await page.getByRole('menuitem', { name: 'Edit' }).click();
  await page.getByText('Part *M2x4 SHCSSocket head').click();
  await page.getByText('Part *M2x4 SHCSSocket head').click();
});

test('Parts - Pricing (Purchase)', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/69/pricing' });

  await page.getByText('1.25mm Pitch, PicoBlade PCB').waitFor();
  await loadTab(page, 'Part Pricing');
  await page.getByLabel('Part Pricing').getByText('Part Pricing').waitFor();
  await page.getByRole('button', { name: 'Pricing Overview' }).waitFor();
  await page.getByText('Last Updated').waitFor();
  await page.getByRole('button', { name: 'Purchase History' }).isEnabled();
  await page.getByRole('button', { name: 'Internal Pricing' }).isDisabled();
  await page.getByRole('button', { name: 'Supplier Pricing' }).isDisabled();

  // Purchase History
  await page.getByRole('button', { name: 'Purchase History' }).click();
  await page
    .getByRole('button', { name: 'Purchase Order', exact: true })
    .waitFor();
  await page.getByText('2022-04-29').waitFor();
});

test('Parts - Attachments', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/69/attachments' });

  // Submit a new external link
  await page.getByLabel('action-button-add-external-').click();
  await page
    .getByLabel('text-field-link', { exact: true })
    .fill('https://www.google.com');
  await page
    .getByLabel('text-field-comment', { exact: true })
    .fill('a sample comment');

  // Note: Text field values are debounced for 250ms
  await page.waitForTimeout(300);

  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByRole('cell', { name: 'a sample comment' }).first().waitFor();

  // Launch dialog to upload a file
  await page.getByLabel('action-button-add-attachment').click();
  await page
    .getByLabel('text-field-comment', { exact: true })
    .fill('some comment');
  await page.getByRole('button', { name: 'Cancel' }).click();
});

test('Parts - Parameters by Category', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/category/4/parts' });

  await showParametricView(page);

  // Check for expected parameter columns
  for (const col of [
    'Total Stock',
    'Capacitance [F]',
    'Power [W]',
    'Resistance [ohms]'
  ]) {
    await page.getByRole('button', { name: col, exact: true }).waitFor();
  }

  await expectTableColumnCount(page, 9);

  // Now let's go to the "resistors" category
  await navigate(page, 'part/category/5/parts');
  await showParametricView(page);

  // Fewer parameter templates displayed here
  await expectTableColumnCount(page, 7);

  // Check for expected parameter columns
  for (const col of [
    'Total Stock',
    'Tolerance [percent]',
    'Power [W]',
    'Resistance [ohms]'
  ]) {
    await page.getByRole('button', { name: col, exact: true }).waitFor();
  }

  // Finally, let's go to the "capacitors" category, which has a different set of parameter templates
  await navigate(page, 'part/category/6/parts');
  await showParametricView(page);
  await expectTableColumnCount(page, 7);

  for (const col of [
    'Total Stock',
    'Tolerance [percent]',
    'Polarized',
    'Capacitance [F]'
  ]) {
    await page.getByRole('button', { name: col, exact: true }).waitFor();
  }

  // Reset to the table view
  await showTableView(page);
});

test('Parts - Parameters', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/915/parameters' });

  // Edit parameter defined with a SelectionListEntry
  const animalCell = await page.getByRole('cell', {
    name: 'Animal',
    exact: true
  });
  await clickOnRowMenu(animalCell);
  await page.getByRole('menuitem', { name: 'Edit' }).click();

  // Check the data field, which should be populated with the options defined in the "Animal" parameter template
  // If both values are present, we know that the correct SelectionListEntry has been loaded
  await page
    .getByText('Data *Parameter')
    .getByText(/Armadillo/i)
    .waitFor();
  await page
    .getByText('Data *Parameter')
    .getByText(/A mammal known for/i)
    .waitFor();

  // Check for other values
  await page
    .getByRole('combobox', { name: 'related-field-data' })
    .fill('horse');
  await page.getByText('The offspring of a male donkey').waitFor();
  await page.getByText('A small marine fish with a head').waitFor();
  await page.getByText('Zebra').click();

  // Close the edit dialog
  await page.getByRole('button', { name: 'Cancel' }).click();

  // check that "is polarized" parameter is not already present - if it is, delete it before proceeding with the rest of the test
  await page
    .getByText('Is this part polarized?')
    .waitFor({ state: 'detached', timeout: 1000 })
    .catch(async () => {
      const cell = await page.getByRole('cell', {
        name: 'Is this part polarized?'
      });
      const row = await getRowFromCell(cell);
      await row.getByLabel(/row-action-menu-/i).click();
      await page.getByRole('menuitem', { name: 'Delete' }).click();

      await page.getByRole('button', { name: 'Delete', exact: true }).click();
      await page.getByText('No records found').first().waitFor();
    });

  // Create a new template
  await page
    .getByRole('button', { name: 'action-menu-add-parameters' })
    .click();
  await page
    .getByRole('menuitem', {
      name: 'action-menu-add-parameters-create-parameter'
    })
    .click();

  // Select the "Color" parameter template (should create a "choice" field)
  await page.getByLabel('related-field-template').fill('Color');
  await page.getByRole('option', { name: 'Color Part color' }).click();
  await page.getByLabel('choice-field-data').click();
  await page.getByRole('option', { name: 'Green' }).click();

  await page
    .getByLabel('text-field-note', { exact: true })
    .fill('A custom note field');

  // Select the "polarized" parameter template (should create a "checkbox" field)
  await page.getByLabel('related-field-template').fill('Polarized');
  await page.getByRole('option', { name: 'Polarized Is this part' }).click();

  // Submit with "false" value
  await page.getByRole('button', { name: 'Submit' }).click();

  const cell = await page.getByRole('cell', {
    name: 'Is this part polarized?'
  });

  // Check for the expected values in the table
  const row = await getRowFromCell(cell);

  await row.getByRole('cell', { name: 'No', exact: true }).waitFor();
  await row.getByRole('cell', { name: 'allaccess' }).waitFor();
  await row.getByLabel(/row-action-menu-/i).click();
  await page.getByRole('menuitem', { name: 'Edit' }).click();

  // Toggle false to true
  await page.getByRole('switch', { name: 'boolean-field-data' }).click();
  await page.getByRole('button', { name: 'Submit' }).click();

  // Finally, delete the parameter
  await row.getByLabel(/row-action-menu-/i).click();
  await page.getByRole('menuitem', { name: 'Delete' }).click();

  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  await page.getByText('No records found').first().waitFor();
});

test('Parts - Parameter Filtering', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/' });

  await loadTab(page, 'Parts', true);

  await showParametricView(page);
  await clearTableFilters(page);

  // All parts should be available (no filters applied)
  // Record the unfiltered total, so we can check it is restored later
  const totalParts = page.getByText(/1 - \d+ \/ \d+/).first();
  await totalParts.waitFor();
  const totalText = await totalParts.innerText();

  const clearParamFilter = async (name: string) => {
    await clickOnParamFilter(page, name);
    await page.getByLabel(`clear-filter-${name}`).waitFor();
    await page.getByLabel(`clear-filter-${name}`).click();
  };

  // Let's filter by color
  await clickOnParamFilter(page, 'Color');
  await page.getByRole('option', { name: 'Red' }).click();

  // Only 10 parts available
  await page.getByText('/ 10').waitFor();

  // Reset the filter
  await clearParamFilter('Color');

  await page.getByText(totalText, { exact: true }).waitFor();
});

test('Parts - Test Results', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: '/part/74/test_results' });

  await page.waitForTimeout(200);

  await page.getByText(/1 - \d+ \/ 1\d\d/).waitFor();
  await page.getByText('Blue Paint Applied').waitFor();
});

test('Parts - Notes', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/71/details' });

  await loadTab(page, 'Notes');

  // Expect to see notes rendered for this part
  await page.getByRole('cell', { name: 'Red Widget' }).waitFor();
  await page.getByRole('cell', { name: 'Blue Widget' }).waitFor();
  await page.getByRole('cell', { name: 'Green Widget' }).waitFor();
  await page
    .getByRole('link', { name: 'Read more in the documentation' })
    .waitFor();

  // Let's try to create a new note, but cancel before submitting
  await page.getByRole('button', { name: 'Add Note' }).click();
  await page.getByLabel('related-field-template').fill('instructions');
  await page
    .getByRole('option', { name: 'Manufacturing Instructions' })
    .click();
  await page.getByText('Manufacturing Instructions').waitFor();
  await page.getByText('How to build this part').waitFor();
  await page.getByRole('button', { name: 'Cancel' }).click();

  // Enable editing for this note
  await page.getByRole('button', { name: 'edit-note' }).click();

  await page.getByRole('button', { name: 'Bold' }).waitFor();
  await page.getByRole('button', { name: 'Italic' }).waitFor();
  await page.getByRole('button', { name: 'Underline' }).waitFor();
  await page.getByRole('button', { name: 'Heading 1' }).waitFor();
  await page.getByRole('button', { name: 'Heading 2' }).waitFor();
  await page.getByRole('button', { name: 'Heading 3' }).waitFor();

  await page.getByRole('button', { name: 'finish-editing-note' }).click();

  // Duplicate this part - should show options for copying notes
  await page.getByRole('button', { name: 'action-menu-part-actions' }).click();
  await page
    .getByRole('menuitem', { name: 'action-menu-part-actions-duplicate' })
    .click();
  await page
    .getByRole('switch', { name: 'boolean-field-duplicate.copy_notes' })
    .waitFor();

  // Generate random IPN for copying
  const ipn = `IPN-${Math.floor(Math.random() * 100000)}`;
  await page.getByRole('textbox', { name: 'text-field-IPN' }).fill(ipn);
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.waitForLoadState('networkidle');
  await page.getByText(`Part: ${ipn}`).waitFor();

  // Check that the notes have been duplicated to this new part
  await loadTab(page, 'Notes');
  await page
    .getByRole('heading', { name: 'On Widgets (And Variants Thereof)' })
    .waitFor();
});

test('Parts - 404', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/99999/' });
  await page.getByText('Page Not Found', { exact: true }).waitFor();

  // Clear out any console error messages
  await page.evaluate(() => console.clear());
});

test('Parts - Revisions', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/917/details' });

  await page.getByText('ENCAB | Encabulator | C').first().waitFor();
  await page.getByText('Select Part Revision').waitFor();

  // Link to the "revision_of" part
  await getDetailsValue(page, 'ENCAB | Encabulator | B').waitFor();

  // Select a revision
  await page.getByText('ENCAB | Encabulator | CNo').click();
  await page
    .getByRole('option', {
      name: 'Thumbnail ENCAB | Encabulator | C4 No stock'
    })
    .click();

  await page.waitForURL('**/web/part/920/**');
  await page.getByText('Part: ENCAB | Encabulator | C4').first().waitFor();
  await page.getByRole('link', { name: 'ENCAB | Encabulator | C' }).waitFor();

  // Select the immediate parent revision
  await page.getByText('ENCAB | Encabulator | C4No').click();
  await page
    .getByRole('option', {
      name: 'Thumbnail ENCAB | Encabulator | C No stock',
      exact: true
    })
    .click();
  await page.waitForURL('**/web/part/917/**');
});

test('Parts - Bulk Edit', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'part/category/index/parts'
  });

  // Edit the category for multiple parts
  await page.getByLabel('Select record 1', { exact: true }).click();
  await page.getByLabel('Select record 2', { exact: true }).click();

  await openDetailAction(page, 'part', 'set-category');

  await page.getByLabel('tree-field-category').fill('rnitu');
  await page.getByText('Furniture and associated').click();
  await page.getByRole('button', { name: 'Update' }).click();
  await page.getByText('Items Updated').waitFor();
});

test('Parts - Add to BOM', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'part/category/index/parts'
  });

  await clearTableFilters(page);
  await tableSearch(page, 'R_100K_0');

  // Select multiple component parts
  await page.getByLabel('Select record 1', { exact: true }).click();
  await page.getByLabel('Select record 2', { exact: true }).click();

  await openDetailAction(page, 'part', 'add-to-bom');

  await page
    .getByRole('combobox', { name: 'related-field-part' })
    .fill('Green Round Table');
  await page
    .getByRole('option', { name: 'Thumbnail Green Round Table A round' })
    .click();

  // Each selected part is displayed as a row, with its own values
  const rows = page.getByLabel('table-field-items');
  await rows.getByText('R_100K_0402_1%').waitFor();
  await rows.getByText('R_100K_0603_1%').waitFor();

  await rows.getByLabel('number-field-quantity').nth(0).fill('3');
  await rows.getByLabel('number-field-quantity').nth(1).fill('5');
  await rows.getByLabel('text-field-reference').nth(1).fill('R5');
  await rows.getByLabel('boolean-field-optional').nth(1).check();

  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Parts added to BOM').waitFor();

  // The selected parts are now in the BOM of the assembly
  await navigate(page, 'part/101/bom');
  await page
    .getByText(/^R_100K_0/)
    .first()
    .waitFor();
});

test('Parts - Duplicate', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'part/74/details'
  });

  // Open "duplicate part" dialog
  await openDetailAction(page, 'part', 'duplicate');

  // Check for expected fields
  await page.getByText('Copy Image', { exact: true }).waitFor();
  await page.getByText('Copy Notes', { exact: true }).waitFor();
  await page.getByText('Copy Parameters', { exact: true }).waitFor();
  await page.getByText('Copy Tests', { exact: true }).waitFor();
});

test('Parts - Import supplier part', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'part/category/1/parts'
  });

  // Ensure that the sample supplier plugin is enabled
  await setPluginState({
    plugin: 'samplesupplier',
    state: true
  });

  await setSettingState({
    setting: 'SUPPLIER',
    value: 3,
    type: 'plugin',
    plugin: 'samplesupplier'
  });

  // cleanup old imported part if it exists
  await deletePart('BOLT-Steel-M5-5');
  await deletePart('BOLT-M5-5');

  await page.reload();
  await page.waitForLoadState('networkidle');

  // Open "Add parts" menu
  await page.getByRole('button', { name: 'action-menu-add-parts' }).click();

  await page
    .getByRole('menuitem', { name: 'action-menu-add-parts-create-part' })
    .waitFor();
  await page
    .getByRole('menuitem', { name: 'action-menu-add-parts-import-from-file' })
    .waitFor();
  await page
    .getByRole('menuitem', {
      name: 'action-menu-add-parts-import-from-supplier'
    })
    .click();

  await page
    .getByRole('textbox', { name: 'textbox-search-for-part' })
    .fill('M5');
  await page.waitForTimeout(250);
  await page
    .getByRole('textbox', { name: 'textbox-search-for-part' })
    .press('Enter');

  await page.getByText('Bolt M5x5mm Steel').waitFor();
  await page
    .getByRole('button', { name: 'action-button-import-part-BOLT-Steel-M5-5' })
    .click();

  await page.waitForLoadState('networkidle');
  await page.waitForTimeout(250);

  await page
    .getByRole('textbox', { name: 'tree-field-field' })
    .fill('electronics');
  await page.getByText('ElectronicsElectronic').click();

  await page
    .getByRole('button', { name: 'action-button-import-part-now' })
    .click();

  await page
    .getByRole('button', { name: 'action-button-import-create-parameters' })
    .dispatchEvent('click');
  await page
    .getByRole('button', { name: 'action-button-import-stock-next' })
    .dispatchEvent('click');
  await page
    .getByRole('button', { name: 'action-button-import-close' })
    .dispatchEvent('click');

  // cleanup imported part if it exists
  await deletePart('BOLT-Steel-M5-5');
  await deletePart('BOLT-M5-5');
});

test('Parts - Add button visible in Parametric View (admin)', async ({
  browser
}) => {
  const page = await doCachedLogin(browser, { url: 'part/category/4/parts' });

  await showParametricView(page);

  await expect(
    page.getByRole('button', { name: 'action-menu-add-parts' })
  ).toBeVisible();
});

test('Parts - Add button opens Create Part form in Parametric View', async ({
  browser
}) => {
  const page = await doCachedLogin(browser, { url: 'part/category/4/parts' });

  await showParametricView(page);

  await page.getByRole('button', { name: 'action-menu-add-parts' }).click();
  await page
    .getByRole('menuitem', { name: 'action-menu-add-parts-create-part' })
    .click();

  await expect(page.getByText('Add Part', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Cancel' }).click();
});

test('Parts - Add button hidden in Parametric View (reader)', async ({
  browser
}) => {
  const page = await doCachedLogin(browser, {
    url: 'part/category/4/parts',
    user: readeruser
  });

  await showParametricView(page);

  await expect(
    page.getByRole('button', { name: 'action-menu-add-parts' })
  ).toHaveCount(0);
});

test('Parts - Create part via Parametric View submits to API', async ({
  browser
}) => {
  const testPartName = 'TEST-PARAMETRIC-ADD-PART';

  await deletePart(testPartName);

  const page = await doCachedLogin(browser, { url: 'part/category/4/parts' });

  await showParametricView(page);

  await page.getByRole('button', { name: 'action-menu-add-parts' }).click();
  await page
    .getByRole('menuitem', { name: 'action-menu-add-parts-create-part' })
    .click();

  await page.getByLabel('text-field-name', { exact: true }).fill(testPartName);
  await page
    .getByLabel('text-field-description', { exact: true })
    .fill('Created from Parametric View integration test');

  await page.getByRole('button', { name: 'Submit' }).click();
  await page.waitForLoadState('networkidle');

  await page.getByText(testPartName).first().waitFor();

  await deletePart(testPartName);
});
