import type { Page } from '@playwright/test';
import { createApi } from './api';
import { expect, generateUUID, test } from './baseFixtures';
import { adminuser, readeruser, stevenuser } from './defaults';
import {
  clickButtonIfVisible,
  getRowFromCell,
  navigate,
  showCalendarView
} from './helpers';
import { doCachedLogin } from './login';

/*
 * Tests targeting generic form / table components:
 * data importer, tree + icon fields, table filters, calendar, audit log
 */

// Fulfil a (cross-origin) API request with a JSON error response
async function fulfillError(route: any, body: any) {
  const origin = route.request().headers().origin ?? 'http://localhost:5173';
  await route.fulfill({
    status: 400,
    contentType: 'application/json',
    headers: {
      'access-control-allow-origin': origin,
      'access-control-allow-credentials': 'true'
    },
    body: JSON.stringify(body)
  });
}

// Delete any parts matching the provided name prefix
async function deletePartsByName(prefix: string) {
  const api = await createApi({});
  try {
    const response = await api.get('part/', { params: { search: prefix } });
    const parts = await response.json();
    for (const part of parts.results ?? parts) {
      if (part.name?.startsWith(prefix)) {
        await api.patch(`part/${part.pk}/`, { data: { active: false } });
        await api.delete(`part/${part.pk}/`);
      }
    }
  } finally {
    await api.dispose();
  }
}

async function deleteImportSession(pk: number | undefined) {
  if (!pk) return;
  const api = await createApi({});
  try {
    await api.delete(`importer/session/${pk}/`);
  } finally {
    await api.dispose();
  }
}

// Upload a CSV file via the admin center importer, returning the session ID
async function uploadPartData(page: Page, csv: string): Promise<number> {
  await page
    .getByRole('button', { name: 'action-button-create-import-' })
    .click();

  await page.locator('input[type="file"]').setInputFiles({
    name: 'parts.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(csv)
  });

  await page
    .getByRole('switch', { name: 'boolean-field-update_records' })
    .click();
  await page
    .getByRole('combobox', { name: 'choice-field-model_type' })
    .fill('part');
  await page.getByRole('option', { name: 'Part', exact: true }).click();

  const sessionResponse = page.waitForResponse(
    (r) =>
      r.request().method() === 'POST' &&
      new URL(r.url()).pathname === '/api/importer/session/'
  );
  await page.getByRole('button', { name: 'Submit' }).click();
  return (await (await sessionResponse).json()).pk;
}

// Importer: column mapping errors, lookup fields, default values,
// row / cell errors, cell editing, row deletion and import errors
test('Importing - Row errors and editing', async ({ browser }) => {
  const prefix = `PW-IMP-${generateUUID().slice(0, 8)}`;

  // Create a part which will be updated by the import
  const api = await createApi({});
  const part = await api.post('part/', {
    data: { name: `${prefix}-B`, description: 'Import target', category: 1 }
  });
  expect(part.ok()).toBeTruthy();
  const partId = (await part.json()).pk;
  await api.dispose();

  // Rows A + B update the part created above (row A has an invalid value),
  // row C refers to an unknown part
  const csv = [
    'id,name,description,category,tags,minimum_stock',
    `${partId},${prefix}-A,First part,1,"alpha,beta",abc`,
    `${partId},${prefix}-B,Second part,1,,5`,
    `99999998,${prefix}-C,Third part,1,,5`
  ].join('\n');

  let sessionId: number | undefined;

  try {
    const page = await doCachedLogin(browser, {
      user: stevenuser,
      url: 'settings/admin/import'
    });

    sessionId = await uploadPartData(page, csv);

    await page.getByText('Mapping data columns to database fields').waitFor();

    // Column mapping update fails -> error message displayed
    await page.route('**/api/importer/column-mapping/*/', (route) =>
      route.request().method() === 'PATCH'
        ? fulfillError(route, { column: 'Invalid column selection' })
        : route.fallback()
    );
    await page
      .getByRole('combobox', { name: 'import-column-map-keywords' })
      .click();
    await page.getByRole('option', { name: 'description' }).click();
    await page.getByText('Invalid column selection').waitFor();
    await page.unroute('**/api/importer/column-mapping/*/');

    // Change the lookup field for the category column
    const lookupUpdate = page.waitForResponse(
      (r) =>
        r.request().method() === 'PATCH' &&
        r.url().includes('/api/importer/column-mapping/')
    );
    await page
      .getByRole('combobox', { name: 'import-lookup-field-category' })
      .click();
    await page.getByRole('option', { name: 'pk', exact: true }).click();
    expect((await lookupUpdate).ok()).toBeTruthy();
    await expect(
      page.getByRole('combobox', { name: 'import-lookup-field-category' })
    ).toHaveValue('pk');

    // Provide a default value for the "keywords" field
    const defaultUpdate = page.waitForResponse(
      (r) =>
        r.request().method() === 'PATCH' &&
        new URL(r.url()).pathname === `/api/importer/session/${sessionId}/`
    );
    await page
      .getByRole('row')
      .filter({ hasText: 'Part keywords to improve visibility' })
      .getByRole('textbox', { name: 'text-field-field' })
      .fill('pw-keyword');
    expect((await defaultUpdate).ok()).toBeTruthy();

    await page.getByRole('button', { name: 'Accept Column Mapping' }).click();

    // Data rows are displayed
    await page.getByText(`${prefix}-A`).waitFor();
    await page.getByText('alpha, beta').waitFor();

    // Row errors are displayed in a hovercard
    const rowA = await getRowFromCell(
      page.getByRole('cell', { name: `${prefix}-A` })
    );
    await rowA.locator('svg.tabler-icon-exclamation-circle').first().hover();
    await page.getByText('Row contains errors').waitFor();
    await page
      .getByText(/^minimum_stock: /)
      .first()
      .waitFor();
    await page.mouse.move(0, 0);

    // Non-field errors are also displayed
    const rowC = await getRowFromCell(
      page.getByRole('cell', { name: `${prefix}-C` })
    );
    await rowC.locator('svg.tabler-icon-exclamation-circle').first().hover();
    await page.getByText('No record found with the provided ID').waitFor();
    await page.mouse.move(0, 0);

    // Cell errors are displayed in a hovercard
    await rowA.getByText('abc', { exact: true }).hover();
    await page
      .getByRole('dialog', { name: 'abc' })
      .getByText('Invalid value')
      .waitFor();
    await page.mouse.move(0, 0);

    // Clicking on the ID cell does nothing
    await rowA.getByRole('cell').nth(2).click();

    // Click on an invalid cell to edit just that field
    await rowA.getByText('abc', { exact: true }).click();
    await page.getByLabel('number-field-minimum_stock').fill('7');
    await page.getByRole('button', { name: 'Submit' }).click();
    await rowA.getByText('7', { exact: true }).waitFor();

    // Edit the entire row (the ID field is not editable)
    await rowA.getByLabel(/row-action-menu-/).click();
    await page.getByRole('menuitem', { name: 'Edit' }).click();
    await page.getByLabel('text-field-description').waitFor();
    await expect(page.getByLabel('number-field-id')).toHaveCount(0);
    await page.getByRole('button', { name: 'Cancel' }).click();

    // Delete a row
    await rowC.getByLabel(/row-action-menu-/).click();
    await page.getByRole('menuitem', { name: 'Delete' }).click();
    await page.getByRole('button', { name: 'Delete', exact: true }).click();
    await expect(page.getByRole('cell', { name: `${prefix}-C` })).toHaveCount(
      0
    );

    // Importing a row fails -> error notification
    await page.route('**/api/importer/session/*/accept_rows/', (route) =>
      fulfillError(route, { rows: 'Import failed' })
    );
    const rowB = await getRowFromCell(
      page.getByRole('cell', { name: `${prefix}-B` })
    );
    await rowB.getByLabel(/row-action-menu-/).click();
    await page.getByRole('menuitem', { name: 'Accept' }).click();
    await page.getByText('An error occurred while importing data').waitFor();
    await page.unroute('**/api/importer/session/*/accept_rows/');
  } finally {
    await deleteImportSession(sessionId);
    await deletePartsByName(prefix);
  }
});

// Importer: editing a related field applies the session field filters
test('Importing - Field filters', async ({ browser }) => {
  let sessionId: number | undefined;

  try {
    const page = await doCachedLogin(browser, {
      user: stevenuser,
      url: 'purchasing/purchase-order/15/line-items'
    });

    await page
      .getByRole('button', { name: 'action-menu-add-line-item' })
      .click();
    await page
      .getByRole('menuitem', {
        name: 'action-menu-add-line-item-import-line-items'
      })
      .click();

    await page
      .locator('input[type="file"]')
      .setInputFiles('./tests/fixtures/po_data.csv');

    const sessionResponse = page.waitForResponse(
      (r) =>
        r.request().method() === 'POST' &&
        new URL(r.url()).pathname === '/api/importer/session/'
    );
    await page.getByRole('button', { name: 'Submit' }).click();
    sessionId = (await (await sessionResponse).json()).pk;

    await page.getByRole('button', { name: 'Accept Column Mapping' }).click();
    await page.getByText('Importing Data').first().waitFor();

    // Click on the "part" cell of the first row - opens the edit form
    // for the supplier part (filtered by the supplier)
    const partRequest = page.waitForRequest(
      (r) =>
        r.url().includes('/api/company/part/') &&
        r.url().includes('supplier=') &&
        r.url().includes('active=true')
    );
    await page.getByText('WE-10AWG-WT').first().click();
    await page.getByLabel('related-field-part').click();
    await partRequest;
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Cancel' }).click();
    await expect(page.getByText('Edit Data')).toHaveCount(0);
  } finally {
    await deleteImportSession(sessionId);
  }
});

// Tree field (lazy loaded children, keyboard expansion, clear + navigate)
// and icon field (search, category / pack filters, select + deselect)
test('Forms - Tree and Icon fields', async ({ browser }) => {
  const api = await createApi({});
  const response = await api.post('stock/location/', {
    data: { name: `PW-LOC-${generateUUID().slice(0, 8)}`, description: 'x' }
  });
  expect(response.ok()).toBeTruthy();
  const locationId = (await response.json()).pk;

  try {
    const page = await doCachedLogin(browser, {
      user: stevenuser,
      url: `stock/location/${locationId}/details`
    });

    await page
      .getByRole('button', { name: 'action-menu-location-actions' })
      .click();
    await page
      .getByRole('menuitem', { name: 'action-menu-location-actions-edit' })
      .click();

    // --- Icon field ---
    const iconField = page.getByLabel('icon-field-custom_icon');
    await iconField.click();
    const search = page.getByPlaceholder('Search...');
    await search.fill('truck');
    await expect(page.locator('[title*="truck"]').first()).toBeVisible();

    // Clear the search term
    await search.locator('xpath=..').locator('svg').click();
    await expect(search).toHaveValue('');

    // Filter by icon pack and category
    await page.getByPlaceholder('Select pack').click();
    await page.getByRole('option').first().click();
    await page.getByPlaceholder('Select category').click();
    await page.getByRole('option').first().click();
    await page.getByText(/\d+ icons/).waitFor();

    // Select the first icon
    const firstIcon = page.locator('div[title]').first();
    const iconName = await firstIcon.getAttribute('title');
    await firstIcon.click();
    await expect(iconField).toContainText(iconName ?? '');

    // Re-open the dropdown (scrolls to the selected icon), and deselect it
    await iconField.click();
    await page.locator(`div[title="${iconName}"]`).click();
    await expect(iconField).toContainText('No icon selected');

    // Select again, and then clear via the close button
    await iconField.click();
    await page.locator('div[title]').first().click();
    await iconField.locator('xpath=..').locator('button').last().click();
    await expect(iconField).toContainText('No icon selected');

    // --- Tree field ---
    const treeField = page.getByLabel('tree-field-parent');
    await treeField.click();

    const option = (name: string) =>
      page
        .getByRole('option')
        .filter({ has: page.getByText(name, { exact: true }) });

    // Expand the "Factory" location (children are loaded on demand)
    const childRequest = page.waitForRequest(
      (r) =>
        r.url().includes('/api/stock/location/tree/') &&
        r.url().includes('parent=1')
    );
    await option('Factory').getByLabel('Expand').click();
    await childRequest;
    await option('Office Block').waitFor();

    // Collapse it again
    await option('Factory').getByLabel('Collapse').click();
    await expect(option('Office Block')).toHaveCount(0);

    // Expand a location via the keyboard
    await option('Electronics Lab')
      .getByLabel('Expand')
      .dispatchEvent('keydown', { key: 'Enter', bubbles: true });
    await option('Reel Storage').waitFor();

    // Select a sub-location
    await option('Reel Storage').click();
    await expect(treeField).toHaveValue(/Reel Storage/);

    // Clear the selected value
    await page.getByRole('button', { name: 'Clear' }).click();
    await expect(treeField).toHaveValue('');

    // Select again, and navigate to the selected location
    await treeField.click();
    await option('Factory').click();
    await page.getByRole('link', { name: 'View details' }).click();
    await page.waitForURL('**/stock/location/1/**');
  } finally {
    await api.delete(`stock/location/${locationId}/`, {
      data: { delete_stock_items: false, delete_sub_locations: false }
    });
    await api.dispose();
  }
});

// Table filter drawer: text filters, removing filters, cancel "add filter"
// and keyboard / cancel handling when saving a filter group
test('Tables - Filter drawer', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: stevenuser,
    url: 'stock/location/index/stock-items'
  });

  await page.getByLabel('table-select-filters').click();
  await clickButtonIfVisible(page, 'Clear Filters', 250);

  // Add (and then cancel) a new filter
  await page.getByRole('button', { name: 'Add Filter' }).click();
  await page.getByRole('button', { name: 'Cancel' }).click();
  await page.getByRole('button', { name: 'Add Filter' }).waitFor();

  // Add a text filter, applied using the "Enter" key
  await page.getByRole('button', { name: 'Add Filter' }).click();
  await page.getByPlaceholder('Select filter').fill('Batch Code');
  await page.getByRole('option', { name: 'Batch Code', exact: true }).click();
  await page.getByLabel('text-filter-batch').fill('BX-123');
  await page.getByLabel('text-filter-batch').press('Enter');

  const filterItem = page
    .locator('.mantine-Paper-root')
    .filter({ hasText: 'Filter items by batch code' });
  await filterItem.getByText('BX-123').waitFor();

  // Save the filter group: escape cancels, enter confirms
  const groupName = `pw-${generateUUID().slice(0, 6)}`;
  await page.getByRole('button', { name: 'Save Filters' }).click();
  await page.getByLabel('filter-group-name').fill(groupName);
  await page.getByLabel('filter-group-name').press('Escape');
  await page.waitForTimeout(500);
  if (!(await page.getByRole('button', { name: 'Save Filters' }).isVisible())) {
    await page.getByLabel('table-select-filters').click();
  }
  await page.getByRole('button', { name: 'Save Filters' }).click();
  await page.getByLabel('cancel-save-filter-set').click();
  await page.getByRole('button', { name: 'Save Filters' }).click();
  await page.getByLabel('filter-group-name').fill(groupName);
  await page.getByLabel('filter-group-name').press('Enter');
  await page.getByLabel(`load-filter-group-${groupName}`).waitFor();
  await page.getByLabel(`delete-filter-group-${groupName}`).click();
  await expect(page.getByLabel(`load-filter-group-${groupName}`)).toHaveCount(
    0
  );

  // Remove the filter
  await filterItem.last().getByRole('button').click();
  await expect(filterItem).toHaveCount(0);
  await page.getByLabel('filter-drawer-close').click();
});

// Column filter popover: remove an active filter from within the popover
test('Tables - Column filter popover', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: stevenuser,
    url: 'part/category/index/parts/'
  });

  await page.getByLabel('table-select-filters').click();
  await clickButtonIfVisible(page, 'Clear Filters', 250);
  await page.getByLabel('filter-drawer-close').click();

  const columnFilter = page
    .getByRole('button', { name: 'Part Not sorted' })
    .getByRole('button')
    .first();

  await columnFilter.click();
  await page.getByRole('combobox', { name: 'choice-filter-active' }).click();
  await page.getByRole('option', { name: 'Yes' }).click();

  // Multiple filters for this column -> popover stays open
  const popover = page
    .locator('.mantine-Popover-dropdown')
    .filter({ hasText: 'Active' });
  await popover.getByText('Yes', { exact: true }).waitFor();

  // Remove the active filter
  await popover.getByRole('button').first().click();
  await expect(popover).toHaveCount(0);
});

// Calendar: scrolling the multi-month view updates the displayed month
test('Calendar - Scroll view', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'purchasing/index/purchaseorders'
  });

  await showCalendarView(page);

  const header = page
    .locator('.mantine-Group-root')
    .filter({ has: page.getByLabel('calendar-select-month') })
    .last();

  const initial = await header.innerText();

  // Scroll the calendar container down by several months
  const scrollBox = page.locator('.fc').locator('xpath=..');
  await scrollBox.evaluate((el) => {
    el.scrollTop = 2500;
    el.dispatchEvent(new Event('scroll'));
  });

  await expect(header).not.toHaveText(initial);

  // Scroll back to the top
  await scrollBox.evaluate((el) => {
    el.scrollTop = 0;
    el.dispatchEvent(new Event('scroll'));
  });
  await expect(header).toHaveText(initial);
});

// Construct a mocked audit log entry
const auditEntry = (pk: number, data: Record<string, any>) => ({
  pk,
  timestamp: '2026-01-01 10:00',
  actor: null,
  actor_detail: null,
  actor_username: null,
  event_type: null,
  event_label: null,
  notes: null,
  deltas: null,
  model_type: 'part.part',
  model_label: 'Part',
  object_pk: '82',
  object_repr: `Mocked entry ${pk}`,
  parent_model_type: null,
  parent_object_pk: null,
  changes: {},
  cid: null,
  additional_data: null,
  remote_addr: null,
  remote_port: null,
  ...data
});

const auditChange = (data: Record<string, any>) => ({
  type: 'value',
  old: null,
  new: null,
  old_display: null,
  new_display: null,
  model_type: null,
  operation: null,
  objects: null,
  numeric: false,
  ...data
});

// Audit log: "access" actions, many-to-many changes, object values,
// deleted users and the expanded change detail table
test('Audit - Change details', async ({ browser }) => {
  const entries = [
    auditEntry(900001, {
      action: 3,
      actor_username: 'ghostuser',
      changes_detail: [
        auditChange({
          field: 'tags',
          label: 'Tags',
          type: 'm2m',
          operation: 'add',
          objects: ['red', 'blue']
        }),
        auditChange({
          field: 'metadata',
          label: 'Metadata',
          old: { a: 1 },
          new: { a: 2 }
        })
      ]
    }),
    auditEntry(900002, {
      action: 0,
      changes_detail: [
        auditChange({
          field: 'tags',
          label: 'Tags',
          type: 'm2m',
          operation: 'remove',
          objects: null
        }),
        auditChange({ field: 'name', label: 'Name', new: 'Created name' })
      ]
    })
  ];

  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: 'settings/admin/audit-log'
  });

  await page.route(/\/api\/audit\/\?/, async (route) => {
    if (route.request().method() !== 'GET') {
      return route.fallback();
    }
    const origin = route.request().headers().origin ?? 'http://localhost:5173';
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      headers: {
        'access-control-allow-origin': origin,
        'access-control-allow-credentials': 'true'
      },
      body: JSON.stringify({
        count: entries.length,
        next: null,
        previous: null,
        results: entries
      })
    });
  });

  await page.getByLabel('table-refresh').click();

  // Access action, deleted user, many-to-many changes
  await page.getByText('Accessed').first().waitFor();
  await page.getByText('ghostuser (deleted)').waitFor();
  await page.getByText('red, blue').first().waitFor();
  await page.getByText('Hidden').first().waitFor();
  await page.getByText('{"a":2}').first().waitFor();

  // Expand the "access" entry - shows both old + new values
  const accessRow = page
    .getByRole('row')
    .filter({ hasText: 'Mocked entry 900001' });
  const createRow = page
    .getByRole('row')
    .filter({ hasText: 'Mocked entry 900002' });
  await accessRow.getByText('Accessed').click();
  await page.getByRole('columnheader', { name: 'Old Value' }).waitFor();
  await page.getByRole('columnheader', { name: 'New Value' }).waitFor();
  await page.getByRole('cell', { name: '{"a":1}' }).first().waitFor();

  // Expand the "create" entry - shows only new values
  await accessRow.getByText('Accessed').click();
  await createRow.getByText('Created', { exact: true }).click();
  await page.getByRole('cell', { name: 'Created name' }).first().waitFor();
  await expect(
    page.getByRole('columnheader', { name: 'Old Value' })
  ).toHaveCount(0);

  await page.unroute(/\/api\/audit\/\?/);
});

// Update a user setting for the reader user
async function setReaderSetting(key: string, value: boolean) {
  const api = await createApi({
    username: readeruser.username,
    password: readeruser.testcred
  });
  try {
    const response = await api.patch(`settings/user/${key}/`, {
      data: { value }
    });
    expect(response.ok()).toBeTruthy();
  } finally {
    await api.dispose();
  }
}

// Table column renderers: full location / category paths, stock item
// status hovercards, owner column, hidden progress / percentage / link columns
test('Tables - Column renderers', async ({ browser }) => {
  const api = await createApi({});
  const stale = new Date(Date.now() + 20 * 24 * 3600 * 1000)
    .toISOString()
    .slice(0, 10);

  const part = await api.post('part/', {
    data: {
      name: `PW-COL-${generateUUID().slice(0, 8)}`,
      description: 'Column renderers',
      category: 1
    }
  });
  expect(part.ok()).toBeTruthy();
  const partId = (await part.json()).pk;

  const stockIds: number[] = [];

  for (const data of [
    { customer: 162, location: 1 },
    { expiry_date: stale, owner: 3 }
  ]) {
    const item = await api.post('stock/', {
      data: { part: partId, quantity: 2, ...data }
    });
    expect(item.ok()).toBeTruthy();
    stockIds.push((await item.json())[0].pk);
  }

  await setReaderSetting('SHOW_FULL_LOCATION_IN_TABLES', true);
  await setReaderSetting('SHOW_FULL_CATEGORY_IN_TABLES', true);

  try {
    const page = await doCachedLogin(browser, {
      user: readeruser,
      url: `part/${partId}/stock`
    });

    await page.getByLabel('table-select-filters').click();
    await clickButtonIfVisible(page, 'Clear Filters', 250);
    await page.getByLabel('filter-drawer-close').click();

    // Show the "owner" column
    await page.getByLabel('table-select-columns').click();
    await page.getByRole('menuitem', { name: 'Owner', exact: true }).click();
    await page.keyboard.press('Escape');

    // Stock item without a location (plain text path)
    const staleRow = page.getByRole('row').filter({ hasText: 'all access' });
    await staleRow
      .getByRole('cell', { name: '-', exact: true })
      .first()
      .waitFor();

    // Customer stock item - full location path displayed
    const customerRow = page
      .getByRole('row')
      .filter({ hasText: 'Factory' })
      .first();
    await customerRow.getByText('2', { exact: true }).first().hover();
    await page
      .getByText('This stock item has been assigned to a customer')
      .waitFor();

    await staleRow.getByText('2', { exact: true }).first().hover();
    await page.getByText('This stock item is stale').waitFor();

    // Installed stock items
    await navigate(page, 'part/74/stock');
    await page.getByLabel('table-select-filters').click();
    await clickButtonIfVisible(page, 'Clear Filters', 250);
    await page.getByLabel('filter-drawer-close').click();
    await page
      .getByRole('cell', { name: /Blue Widget/ })
      .first()
      .waitFor();

    // Full category path in the parts table
    await navigate(page, 'part/category/8/parts');
    await page.getByRole('cell', { name: 'Electronics/IC' }).first().waitFor();

    // Hidden columns in the sales order table
    await navigate(page, 'sales/index/salesorders');
    await page.getByLabel('table-select-columns').click();
    await page
      .getByRole('menuitem', { name: 'Allocated Lines', exact: true })
      .click();
    await page.getByRole('menuitem', { name: 'Link', exact: true }).click();
    await page.keyboard.press('Escape');
    await page
      .getByRole('button', { name: 'Allocated Lines Not sorted' })
      .waitFor();

    // Discount column in the sales order line item table
    await navigate(page, 'sales/sales-order/1716/line-items');
    await page.getByLabel('table-select-columns').first().click();
    await page.getByRole('menuitem', { name: 'Discount', exact: true }).click();
    await page.keyboard.press('Escape');
    await page.getByRole('cell', { name: '7.5%' }).first().waitFor();
  } finally {
    await setReaderSetting('SHOW_FULL_LOCATION_IN_TABLES', false);
    await setReaderSetting('SHOW_FULL_CATEGORY_IN_TABLES', false);

    for (const pk of stockIds) {
      await api.delete(`stock/${pk}/`);
    }
    await api.patch(`part/${partId}/`, { data: { active: false } });
    await api.delete(`part/${partId}/`);
    await api.dispose();
  }
});
