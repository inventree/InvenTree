import { createApi } from '../api';
import { expect, test } from '../baseFixtures';
import { getRowFromCell, loadTab, navigate } from '../helpers';
import { doCachedLogin } from '../login';

/*
 * Additional tests for the transfer order line item / allocation tables
 */

// Parts used for the line items
const VIRTUAL_PART = 11320; // Cloud Dashboard Subscription (virtual)
const NO_STOCK_PART = 86; // 1553WDBK (no stock)
const BUILD_PART = 100; // Blue Round Table (13 in stock, 50 in production)
const BUILD_STOCK_ITEM = 1228; // Blue Round Table stock item @ Factory

// Create a pending transfer order with a set of line items + one allocation
async function createTransferOrder(): Promise<number> {
  const api = await createApi({});

  try {
    const order = await api.post('order/transfer-order/', {
      data: {
        description: 'Playwright coverage order',
        take_from: 1,
        destination: 7
      }
    });
    expect(order.ok()).toBeTruthy();
    const orderId = (await order.json()).pk;

    const lines: Record<number, number> = {};

    for (const [part, quantity] of [
      [VIRTUAL_PART, 5],
      [NO_STOCK_PART, 5],
      [BUILD_PART, 20]
    ]) {
      const line = await api.post('order/transfer-order-line/', {
        data: { order: orderId, part, quantity }
      });
      expect(line.ok()).toBeTruthy();
      lines[part] = (await line.json()).pk;
    }

    const allocate = await api.post(
      `order/transfer-order/${orderId}/allocate/`,
      {
        data: {
          items: [
            {
              line_item: lines[BUILD_PART],
              stock_item: BUILD_STOCK_ITEM,
              quantity: 2
            }
          ]
        }
      }
    );
    expect(allocate.ok()).toBeTruthy();

    return orderId;
  } finally {
    await api.dispose();
  }
}

async function deleteTransferOrder(orderId: number) {
  const api = await createApi({});
  try {
    await api.delete(`order/transfer-order/${orderId}/`);
  } finally {
    await api.dispose();
  }
}

// Line item table: virtual parts, stock availability hovercards, table actions
// and the expanded allocation sub-table (edit / remove allocation)
test('Transfer Order - Line Item Table', async ({ browser }) => {
  const orderId = await createTransferOrder();

  try {
    const page = await doCachedLogin(browser, {
      url: `stock/transfer-order/${orderId}/line-items`
    });

    await loadTab(page, 'Line Items');

    // Virtual part line - stock / allocated / transferred columns
    const virtualRow = await getRowFromCell(
      page.getByRole('cell', { name: 'Cloud Dashboard Subscription' })
    );
    await expect(virtualRow.getByText('Virtual part')).toHaveCount(3);

    // Part with no stock available
    const noStockRow = await getRowFromCell(
      page.getByRole('cell', { name: '1553WDBK' })
    );
    await noStockRow.getByText('No stock available').waitFor();

    // Insufficient stock, with stock in production
    const buildRow = await getRowFromCell(
      page.getByRole('cell', { name: 'Blue Round Table' }).first()
    );
    await buildRow.getByText('13', { exact: true }).hover();
    await page.getByText('In production: 50').waitFor();

    // "Add line item" action
    await page
      .getByRole('button', { name: 'action-button-add-line-item' })
      .click();
    await page.getByLabel('related-field-part').waitFor();
    await page.getByRole('button', { name: 'Cancel' }).click();

    // Select all rows, and open the "order parts" wizard
    await page.getByRole('checkbox', { name: 'Select all records' }).check();
    await page
      .getByRole('button', { name: 'action-button-order-parts' })
      .click();
    const wizard = page.getByRole('dialog').filter({ hasText: 'Order Parts' });
    await wizard.getByText('1553WDBK').waitFor();
    await wizard.getByRole('banner').getByRole('button').click();
    await expect(wizard).toHaveCount(0);

    // "Allocate stock" action (with selected rows)
    await page
      .getByRole('button', { name: 'action-button-allocate-stock' })
      .click();
    const dialog = page
      .getByRole('dialog')
      .filter({ hasText: 'Allocate Stock' });
    await dialog.getByText('Blue Round Table').waitFor();

    // Clear the quantity input, then enter a partial decimal value
    const quantity = dialog.getByLabel('number-field-quantity').first();
    await quantity.fill('');
    await quantity.pressSequentially('1.');
    await expect(quantity).toHaveValue('1.');
    await page.getByRole('button', { name: 'Cancel' }).click();
    await page.getByRole('checkbox', { name: 'Select all records' }).uncheck();

    // Expand the allocated line, to show the allocation sub-table
    await page.getByRole('cell', { name: 'Blue Round Table' }).first().click();
    const subRow = await getRowFromCell(
      page.getByRole('cell', { name: 'Factory', exact: true }).first()
    );

    // Edit the allocation
    await subRow.getByLabel(/row-action-menu-/).click();
    await page.getByRole('menuitem', { name: 'Edit' }).click();
    await page.getByLabel('number-field-quantity').fill('3');
    await page.getByRole('button', { name: 'Submit' }).click();
    await page.getByText('Item Updated').waitFor();

    // The sub-table is refreshed
    await page.getByRole('cell', { name: '3', exact: true }).first().waitFor();

    // Remove the allocation
    await subRow.getByLabel(/row-action-menu-/).click();
    await page.getByRole('menuitem', { name: 'Remove' }).click();
    await page
      .getByText('Are you sure you want to remove this allocated stock')
      .waitFor();
    await page.getByRole('button', { name: 'Remove', exact: true }).click();
    await page.getByText('Item Deleted').waitFor();
  } finally {
    await deleteTransferOrder(orderId);
  }
});

// Allocated stock table: selecting allocations enables stock actions
test('Transfer Order - Allocation Table', async ({ browser }) => {
  const orderId = await createTransferOrder();

  try {
    const page = await doCachedLogin(browser);
    await navigate(page, `stock/transfer-order/${orderId}/allocations`);
    await loadTab(page, 'Allocated Stock');

    const cell = page.getByRole('cell', { name: 'Blue Round Table' }).first();
    const row = await getRowFromCell(cell);
    await row.getByRole('checkbox').check();

    // Stock operations are available for the selected allocation
    await page
      .getByRole('button', { name: 'action-menu-stock-actions' })
      .click();
    await page
      .getByRole('menuitem', { name: 'action-menu-stock-actions-transfer' })
      .click();
    await page.getByRole('dialog').getByText('Blue Round Table').waitFor();
    await page.getByRole('button', { name: 'Cancel' }).click();
  } finally {
    await deleteTransferOrder(orderId);
  }
});
