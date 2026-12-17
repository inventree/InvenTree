/**
 * Tests for forms which operate on multiple selected table rows.
 *
 * Selected rows must not be silently dropped from the form:
 * - Rows which are already complete are displayed, and skipped if the quantity is zero
 * - Rows which cannot be processed are excluded, and the user is notified
 *
 * API responses are mocked, so that these tests do not depend on (or modify) the dataset.
 */
import { type Page, expect } from '@playwright/test';
import { test } from '../baseFixtures.ts';
import { navigate } from '../helpers.ts';
import { doCachedLogin } from '../login.ts';

const ORDER_ID = 991900;

const mockPart = (pk: number, name: string, extra: any = {}) => ({
  pk,
  name,
  full_name: name,
  description: `${name} description`,
  active: true,
  purchaseable: true,
  salable: true,
  virtual: false,
  trackable: false,
  ...extra
});

// Mock a paginated API list endpoint
async function mockList(page: Page, path: string, results: any[]) {
  await page.route(
    (url) => url.pathname === path,
    async (route) => {
      if (route.request().method() !== 'GET') {
        await route.continue();
        return;
      }

      const paginated = new URL(route.request().url()).searchParams.has(
        'limit'
      );

      await route.fulfill({
        json: paginated
          ? { count: results.length, next: null, previous: null, results }
          : results
      });
    }
  );
}

// Mock a 'detail' API endpoint
async function mockDetail(page: Page, path: string, data: any) {
  await page.route(
    (url) => url.pathname === path,
    (route) =>
      route.request().method() === 'GET'
        ? route.fulfill({ json: data })
        : route.continue()
  );
}

// Capture any data which is POSTed to the given endpoint
async function mockSubmit(page: Page, path: string): Promise<any[]> {
  const submissions: any[] = [];

  await page.route(
    (url) => url.pathname === path,
    async (route) => {
      if (route.request().method() === 'POST') {
        submissions.push(route.request().postDataJSON());
        await route.fulfill({ status: 201, json: {} });
      } else {
        await route.continue();
      }
    }
  );

  return submissions;
}

/**
 * Mock the secondary API endpoints which are queried by the order and build pages.
 *
 * The mocked orders do not exist on the server, so these requests would be rejected -
 * and a table which fails to load (after multiple retries) crashes the entire panel.
 */
async function mockSecondaryLists(page: Page) {
  for (const path of [
    '/api/order/po-extra-line/',
    '/api/order/so-extra-line/',
    '/api/order/ro-extra-line/',
    '/api/order/so/shipment/',
    '/api/build/'
  ]) {
    await mockList(page, path, []);
  }
}

const selectAll = (page: Page) =>
  page.getByRole('checkbox', { name: 'Select all records' }).first().check();

const formRow = (page: Page, name: string) =>
  page.getByRole('dialog').getByRole('row').filter({ hasText: name });

const quantityInput = (page: Page, name: string) =>
  formRow(page, name).getByLabel('number-field-quantity');

const removeRow = (page: Page, name: string) =>
  formRow(page, name).getByLabel('action-button-remove-this-row').click();

const submitForm = (page: Page) =>
  page.getByRole('dialog').getByRole('button', { name: 'Submit' }).click();

// Sales orders and transfer orders share the same allocation behaviour
for (const order of [
  {
    name: 'Sales Order',
    url: `sales/sales-order/${ORDER_ID}/line-items`,
    api: '/api/order/so/',
    lines: '/api/order/so-line/',
    status: 15
  },
  {
    name: 'Transfer Order',
    url: `stock/transfer-order/${ORDER_ID}/line-items`,
    api: '/api/order/transfer-order/',
    lines: '/api/order/transfer-order-line/',
    status: 20
  }
]) {
  test(`Selected Items - Allocate ${order.name}`, async ({ browser }) => {
    const page = await doCachedLogin(browser);

    const line = (
      pk: number,
      name: string,
      allocated: number,
      extra: any = {}
    ) => ({
      pk,
      order: ORDER_ID,
      part: pk,
      part_detail: mockPart(pk, name, extra),
      quantity: 10,
      allocated,
      shipped: 0,
      transferred: 0,
      available_stock: 100,
      available_variant_stock: 0
    });

    await mockSecondaryLists(page);
    await mockDetail(page, `${order.api}${ORDER_ID}/`, {
      pk: ORDER_ID,
      reference: 'MOCK-ORDER',
      description: 'Mock order',
      status: order.status,
      line_items: 3,
      completed_lines: 0
    });
    await mockList(page, order.lines, [
      line(991901, 'Mock Full Part', 10),
      line(991902, 'Mock Partial Part', 4),
      line(991903, 'Mock Virtual Part', 0, { virtual: true })
    ]);
    // A single stock item is available, which is automatically selected
    await mockList(page, '/api/stock/', [
      { pk: 991910, part: 991901, quantity: 50, allocated: 0, status: 10 }
    ]);
    await mockDetail(page, '/api/stock/991910/', {
      pk: 991910,
      part: 991901,
      quantity: 50,
      allocated: 0,
      status: 10
    });
    const submissions = await mockSubmit(
      page,
      `${order.api}${ORDER_ID}/allocate/`
    );

    await navigate(page, order.url);
    await page.getByText('Mock Partial Part', { exact: true }).waitFor();
    await selectAll(page);
    await page
      .getByRole('button', { name: 'action-button-allocate-stock' })
      .click();

    const dialog = page.getByRole('dialog');

    // Fully allocated lines are displayed, and marked as such
    await dialog.getByText('Fully Allocated Lines').waitFor();
    await formRow(page, 'Mock Full Part')
      .getByText('Fully allocated')
      .waitFor();
    await expect(quantityInput(page, 'Mock Full Part')).toHaveValue('0');
    await expect(quantityInput(page, 'Mock Partial Part')).toHaveValue('6');

    // Virtual parts cannot be allocated
    await dialog.getByText('Virtual parts (1)').waitFor();
    await expect(formRow(page, 'Mock Virtual Part')).toHaveCount(0);

    // Only the partially allocated line is submitted
    await submitForm(page);
    await page.getByText('Stock items allocated').waitFor();

    expect(submissions[0].items).toHaveLength(1);
    expect(submissions[0].items[0].line_item).toBe(991902);
    expect(submissions[0].items[0].quantity).toBe(6);
  });
}

test('Selected Items - Receive Purchase Order', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  const line = (pk: number, name: string, received: number) => ({
    pk,
    order: ORDER_ID,
    part: pk,
    part_detail: mockPart(pk, name),
    supplier_part_detail: { pk, part: pk, SKU: `SKU-${pk}` },
    quantity: 10,
    received,
    destination: null
  });

  await mockSecondaryLists(page);
  await mockDetail(page, `/api/order/po/${ORDER_ID}/`, {
    pk: ORDER_ID,
    reference: 'MOCK-ORDER',
    description: 'Mock order',
    status: 20,
    line_items: 2,
    completed_lines: 1
  });
  await mockList(page, '/api/order/po-line/', [
    line(991921, 'Mock Received Part', 10),
    line(991922, 'Mock Partial Part', 4)
  ]);
  await page.route('**/api/generate/batch-code/', (route) =>
    route.fulfill({ status: 201, json: { batch_code: 'MOCK-BATCH' } })
  );
  const submissions = await mockSubmit(
    page,
    `/api/order/po/${ORDER_ID}/receive/`
  );

  const openForm = async () => {
    await selectAll(page);
    await page.getByLabel('action-button-receive-items').click();
    await page.getByText('Fully Received Lines').waitFor();
  };

  await navigate(page, `purchasing/purchase-order/${ORDER_ID}/line-items`);
  await page.getByText('Mock Partial Part', { exact: true }).waitFor();
  await openForm();

  await formRow(page, 'Mock Received Part')
    .getByText('Fully received')
    .waitFor();
  await expect(quantityInput(page, 'Mock Received Part')).toHaveValue('0');
  await expect(quantityInput(page, 'Mock Partial Part')).toHaveValue('6');

  await submitForm(page);
  await page.getByText('Items received').waitFor();

  expect(submissions[0].items).toHaveLength(1);
  expect(submissions[0].items[0].line_item).toBe(991922);

  // Receive additional stock against the line which is already received
  await openForm();
  await quantityInput(page, 'Mock Received Part').fill('3');
  await quantityInput(page, 'Mock Partial Part').fill('0');
  await submitForm(page);
  await expect.poll(() => submissions.length).toBe(2);

  expect(submissions[1].items).toHaveLength(1);
  expect(submissions[1].items[0].line_item).toBe(991921);
  expect(submissions[1].items[0].quantity).toBe(3);
});

// Changing another field must not restore removed rows, or discard row edits
test('Selected Items - Removed Rows (Purchase Order)', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  const pks = [991971, 991972, 991973, 991974];

  await mockSecondaryLists(page);
  await mockDetail(page, `/api/order/po/${ORDER_ID}/`, {
    pk: ORDER_ID,
    reference: 'MOCK-ORDER',
    description: 'Mock order',
    status: 20,
    line_items: pks.length,
    completed_lines: 0
  });
  await mockList(
    page,
    '/api/order/po-line/',
    pks.map((pk) => ({
      pk,
      order: ORDER_ID,
      part: pk,
      part_detail: mockPart(pk, `Mock Part ${pk}`),
      supplier_part_detail: { pk, part: pk, SKU: `SKU-${pk}` },
      quantity: 10,
      received: 0,
      destination: null
    }))
  );
  await page.route('**/api/generate/batch-code/', (route) =>
    route.fulfill({ status: 201, json: { batch_code: 'MOCK-BATCH' } })
  );
  const submissions = await mockSubmit(
    page,
    `/api/order/po/${ORDER_ID}/receive/`
  );

  await navigate(page, `purchasing/purchase-order/${ORDER_ID}/line-items`);
  await page.getByText('Mock Part 991971', { exact: true }).waitFor();
  await selectAll(page);
  await page.getByLabel('action-button-receive-items').click();

  const rows = page.getByRole('dialog').getByLabel('number-field-quantity');
  await expect(rows).toHaveCount(4);

  await removeRow(page, 'Mock Part 991971');
  await removeRow(page, 'Mock Part 991973');
  await expect(rows).toHaveCount(2);
  await quantityInput(page, 'Mock Part 991972').fill('3');

  // Accept the suggested batch code
  await page.getByLabel('field-batch_code-accept-placeholder').click();
  await expect(page.getByLabel('text-field-batch_code')).toHaveValue(
    'MOCK-BATCH'
  );

  await expect(rows).toHaveCount(2);
  await expect(quantityInput(page, 'Mock Part 991972')).toHaveValue('3');

  // Manually adjust the batch code
  await page.getByLabel('text-field-batch_code').fill('MY-BATCH');
  await expect(rows).toHaveCount(2);

  await submitForm(page);
  await page.getByText('Items received').waitFor();

  expect(submissions[0].batch_code).toBe('MY-BATCH');
  expect(
    submissions[0].items.map((item: any) => [item.line_item, item.quantity])
  ).toEqual([
    [991972, 3],
    [991974, 10]
  ]);
});

test('Selected Items - Removed Rows (Sales Order)', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  const pks = [991981, 991982, 991983];

  await mockSecondaryLists(page);
  await mockDetail(page, `/api/order/so/${ORDER_ID}/`, {
    pk: ORDER_ID,
    reference: 'MOCK-ORDER',
    description: 'Mock order',
    status: 15,
    line_items: pks.length,
    completed_lines: 0
  });
  await mockList(
    page,
    '/api/order/so-line/',
    pks.map((pk) => ({
      pk,
      order: ORDER_ID,
      part: pk,
      part_detail: mockPart(pk, `Mock Part ${pk}`),
      quantity: 10,
      allocated: 0,
      shipped: 0,
      available_stock: 100,
      available_variant_stock: 0
    }))
  );
  await mockList(page, '/api/stock/', []);

  await navigate(page, `sales/sales-order/${ORDER_ID}/line-items`);
  await page.getByText('Mock Part 991981', { exact: true }).waitFor();
  await selectAll(page);
  await page
    .getByRole('button', { name: 'action-button-allocate-stock' })
    .click();

  const dialog = page.getByRole('dialog');
  const rows = dialog.getByLabel('number-field-quantity');
  await expect(rows).toHaveCount(3);

  await removeRow(page, 'Mock Part 991981');
  await expect(rows).toHaveCount(2);
  await quantityInput(page, 'Mock Part 991982').fill('3');

  // Change the source location
  await dialog.getByLabel('tree-field-source_location').fill('production');
  await page.getByText('Electronics production facility').click();
  await expect(dialog.getByLabel('tree-field-source_location')).not.toHaveValue(
    ''
  );

  await expect(rows).toHaveCount(2);
  await expect(quantityInput(page, 'Mock Part 991982')).toHaveValue('3');
});

test('Selected Items - Stock Actions', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  const stockItem = (pk: number, name: string, extra: any = {}) => ({
    pk,
    part: pk,
    part_detail: mockPart(pk, name, extra.part),
    quantity: 10,
    allocated: 0,
    serial: null,
    in_stock: true,
    status: 10,
    ...extra
  });

  await mockList(page, '/api/stock/', [
    stockItem(991931, 'Mock Bulk Part'),
    stockItem(991932, 'Mock Serial Part', { serial: '123', quantity: 1 }),
    stockItem(991933, 'Mock Empty Part', { quantity: 0 }),
    stockItem(991934, 'Mock Internal Part', {
      part_detail: mockPart(991934, 'Mock Internal Part', {
        salable: false,
        purchaseable: false
      })
    }),
    stockItem(991935, 'Mock Customer Part', { in_stock: false })
  ]);

  const dialog = page.getByRole('dialog');

  const openAction = async (action: string) => {
    await page.getByLabel('action-menu-stock-actions').click();
    await page.getByLabel(`action-menu-stock-actions-${action}`).click();
    await dialog.getByText('Excluded Items').waitFor();
    await formRow(page, 'Mock Bulk Part')
      .first()
      .waitFor({
        state: action === 'return-stock' ? 'detached' : 'visible'
      });
  };

  const closeForm = async () => {
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await dialog.waitFor({ state: 'detached' });
  };

  // The 'return stock' action is available for stock assigned to a customer
  await mockDetail(page, `/api/company/${ORDER_ID}/`, {
    pk: ORDER_ID,
    name: 'Mock Customer',
    is_customer: true,
    active: true
  });
  await navigate(page, `sales/customer/${ORDER_ID}/assigned-stock`);
  await page.getByText('Mock Bulk Part', { exact: true }).first().waitFor();
  await selectAll(page);

  await openAction('add-stock');
  await dialog.getByText('Serialized stock items (1)').waitFor();
  await expect(formRow(page, 'Mock Serial Part')).toHaveCount(0);
  await closeForm();

  await openAction('remove-stock');
  await dialog.getByText('Serialized stock items (1)').waitFor();
  await dialog
    .getByText('Stock items with no remaining quantity (1)')
    .waitFor();
  await closeForm();

  await openAction('merge-stock');
  await dialog.getByText('Serialized stock items (1)').waitFor();
  await closeForm();

  await openAction('assign-stock');
  await dialog.getByText('Parts which are not salable (1)').waitFor();
  await closeForm();

  // Items which are already in stock cannot be returned
  await openAction('return-stock');
  await dialog.getByText('Items which are already in stock (4)').waitFor();
  await formRow(page, 'Mock Customer Part').waitFor();
  await expect(dialog.getByText('Loading...')).toHaveCount(0);
  await closeForm();

  // Order parts wizard
  await page.getByRole('button', { name: 'action-button-order-items' }).click();
  await page.getByText('Parts which are not purchaseable (1)').waitFor();
});

test('Selected Items - Receive Return Order', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  const line = (pk: number, name: string, received_date: string | null) => ({
    pk,
    order: ORDER_ID,
    item: pk,
    item_detail: { pk, part: pk, quantity: 1, serial: null, status: 10 },
    part_detail: mockPart(pk, name),
    quantity: 1,
    outcome: 10,
    received_date
  });

  await mockSecondaryLists(page);
  await mockDetail(page, `/api/order/ro/${ORDER_ID}/`, {
    pk: ORDER_ID,
    reference: 'MOCK-ORDER',
    description: 'Mock order',
    status: 20,
    line_items: 2,
    completed_lines: 1
  });
  await mockList(page, '/api/order/ro-line/', [
    line(991941, 'Mock Received Part', '2026-01-01'),
    line(991942, 'Mock Pending Part', null)
  ]);

  await navigate(page, `sales/return-order/${ORDER_ID}/line-items`);
  await page.getByText('Mock Pending Part', { exact: true }).waitFor();
  await selectAll(page);
  await page.getByLabel('action-button-receive-selected-items').click();

  await page
    .getByRole('dialog')
    .getByText('Items which have already been received (1)')
    .waitFor();
  await formRow(page, 'Mock Pending Part').waitFor();
  await expect(formRow(page, 'Mock Received Part')).toHaveCount(0);
});

test('Selected Items - Build Order', async ({ browser }) => {
  const page = await doCachedLogin(browser);
  const dialog = page.getByRole('dialog');

  const line = (pk: number, name: string, extra: any = {}) => ({
    pk,
    build: ORDER_ID,
    bom_item: pk,
    part: pk,
    part_detail: mockPart(pk, name, extra),
    bom_item_detail: { pk, sub_part: pk, quantity: 1 },
    quantity: 10,
    allocated: 0,
    consumed: 0,
    available_stock: 100,
    trackable: false,
    allocations: [],
    ...extra
  });

  const item = (pk: number, name: string, trackable: boolean) => ({
    pk,
    build: ORDER_ID,
    quantity: 1,
    part_detail: mockPart(pk, name, { trackable }),
    stock_item: pk,
    stock_item_detail: { pk, part: pk, quantity: 1, status: 10 }
  });

  await mockSecondaryLists(page);
  await mockDetail(page, `/api/build/${ORDER_ID}/`, {
    pk: ORDER_ID,
    reference: 'MOCK-BUILD',
    title: 'Mock build',
    part: 991950,
    part_detail: mockPart(991950, 'Mock Assembly', { assembly: true }),
    quantity: 10,
    completed: 0,
    status: 20
  });
  await mockList(page, '/api/stock/', []);
  await mockList(page, '/api/build/line/', [
    line(991951, 'Mock Standard Part'),
    line(991952, 'Mock Tracked Part', { trackable: true }),
    line(991953, 'Mock Consumable Part', { consumable: true })
  ]);
  await mockList(page, '/api/build/item/', [
    item(991961, 'Mock Untracked Item', false),
    item(991962, 'Mock Tracked Item', true)
  ]);

  const closeForm = async () => {
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await dialog.waitFor({ state: 'detached' });
  };

  await navigate(page, `manufacturing/build-order/${ORDER_ID}/line-items`);
  await page.getByText('Mock Standard Part', { exact: true }).waitFor();
  await selectAll(page);

  // Allocate stock
  await page
    .getByRole('button', { name: 'action-button-allocate-stock' })
    .click();
  await dialog.getByText('Consumable items (1)').waitFor();
  await dialog.getByText(/^Tracked parts, .* \(1\)$/).waitFor();
  await formRow(page, 'Mock Standard Part').waitFor();
  await expect(formRow(page, 'Mock Tracked Part')).toHaveCount(0);
  await expect(formRow(page, 'Mock Consumable Part')).toHaveCount(0);
  await closeForm();

  // Consume stock against selected lines
  await page
    .getByRole('button', { name: 'action-button-consume-stock' })
    .click();
  await dialog.getByText(/^Tracked parts, .* \(1\)$/).waitFor();
  await expect(formRow(page, 'Mock Tracked Part')).toHaveCount(0);
  await closeForm();

  // Consume selected stock allocations
  await navigate(page, `manufacturing/build-order/${ORDER_ID}/allocated-stock`);
  await page.getByText('Mock Untracked Item', { exact: true }).waitFor();
  await selectAll(page);
  await page
    .getByRole('button', { name: 'action-button-consume-stock' })
    .click();
  await dialog.getByText(/^Tracked parts, .* \(1\)$/).waitFor();
  await formRow(page, 'Mock Untracked Item').waitFor();
  await expect(formRow(page, 'Mock Tracked Item')).toHaveCount(0);
});

test('Selected Items - Assign to Shipment', async ({ browser }) => {
  const page = await doCachedLogin(browser);
  const dialog = page.getByRole('dialog');

  const allocation = (
    pk: number,
    name: string,
    shipment_date: string | null
  ) => ({
    pk,
    order: ORDER_ID,
    item: pk,
    item_detail: { pk, part: pk, quantity: 1, status: 10 },
    part: pk,
    part_detail: mockPart(pk, name),
    quantity: 1,
    shipment: pk,
    shipment_detail: { pk, reference: `${pk}`, shipment_date }
  });

  await mockDetail(page, `/api/order/so/${ORDER_ID}/`, {
    pk: ORDER_ID,
    reference: 'MOCK-ORDER',
    description: 'Mock order',
    status: 15
  });
  await mockList(page, '/api/order/so-allocation/', [
    allocation(991971, 'Mock Pending Part', null),
    allocation(991972, 'Mock Shipped Part', '2026-01-01')
  ]);

  await navigate(page, `sales/sales-order/${ORDER_ID}/allocations`);
  await page.getByText('Mock Pending Part', { exact: true }).waitFor();
  await selectAll(page);
  await page.getByLabel('action-button-assign-to-shipment').click();
  await dialog.getByText('Items which have already been shipped (1)').waitFor();
});
