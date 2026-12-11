/**
 * Additional build order tests, which operate on a dedicated build order
 * (and BOM) created via the API for each test.
 *
 * Covers the build line table, build output table, build forms,
 * build test results and the "order parts" wizard.
 */

import type { Page } from '@playwright/test';
import { createApi } from '../api';
import { expect, generateUUID, test } from '../baseFixtures';
import { getRowFromCell, loadTab, navigate } from '../helpers';
import { doCachedLogin } from '../login';

// Existing category / location used for the test parts
const CATEGORY = 23;
const LOCATION = 7;

interface BuildFixture {
  uid: string;
  build: number;
  reference: string;
  parts: Record<string, number>;
  names: Record<string, string>;
  outputs: number[];
  template: number;
}

/*
 * Create a dedicated assembly (with BOM), and a build order for it.
 *
 * - c1: component with units, rounding / attrition / setup quantity (stock allocated)
 * - c2: consumable component
 * - c3: purchaseable sub-assembly with a substitute part (which has stock)
 */
async function createBuildFixture(
  options: { outputs?: number; issue?: boolean } = {}
): Promise<BuildFixture> {
  const api = await createApi({});
  const uid = generateUUID().slice(0, 8);

  const parts: Record<string, number> = {};
  const names: Record<string, string> = {};

  const post = async (url: string, data: any) => {
    const response = await api.post(url, { data });
    expect(response.ok(), await response.text()).toBeTruthy();
    return await response.json();
  };

  try {
    const newPart = async (key: string, data: any) => {
      names[key] = `cov-${key}-${uid}`;
      const part = await post('part/', {
        name: names[key],
        description: `Coverage test part ${key}`,
        category: CATEGORY,
        ...data
      });
      parts[key] = part.pk;
    };

    // Note: the assembly is created first, so it can be deleted first (cascading the build order)
    await newPart('asm', {
      assembly: true,
      trackable: true,
      testable: true,
      component: false
    });
    await newPart('c1', { component: true, purchaseable: true, units: 'm' });
    await newPart('c2', { component: true });
    await newPart('c3', {
      component: true,
      assembly: true,
      purchaseable: true
    });
    await newPart('sub', { component: true });

    await post('bom/', {
      part: parts.asm,
      sub_part: parts.c1,
      quantity: 2,
      rounding_multiple: 5,
      attrition: 10,
      setup_quantity: 1
    });
    await post('bom/', {
      part: parts.asm,
      sub_part: parts.c2,
      quantity: 1,
      consumable: true
    });
    const bom3 = await post('bom/', {
      part: parts.asm,
      sub_part: parts.c3,
      quantity: 1
    });
    await post('bom/substitute/', { bom_item: bom3.pk, part: parts.sub });

    const c1Stock = await post('stock/', {
      part: parts.c1,
      quantity: 100,
      location: LOCATION
    });
    await post('stock/', { part: parts.sub, quantity: 2, location: LOCATION });

    const template = await post('part/test-template/', {
      part: parts.asm,
      test_name: `Coverage Test ${uid}`,
      description: 'Coverage test template',
      required: true
    });

    // Create the build order (retry, in case another test grabs the same reference)
    let build: any = null;

    for (let attempt = 0; attempt < 5 && !build; attempt++) {
      const options = await (await api.fetch('build/', { method: 'OPTIONS' }))
        .json()
        .then((data: any) => data.actions.POST.reference.default);

      const response = await api.post('build/', {
        data: {
          part: parts.asm,
          quantity: 5,
          title: `Coverage build ${uid}`,
          reference: options
        }
      });

      if (response.ok()) {
        build = await response.json();
      }
    }

    expect(build).toBeTruthy();

    if (options.issue ?? true) {
      await post(`build/${build.pk}/issue/`, {});

      // Allocate some stock against the c1 line
      const lines = await (
        await api.get('build/line/', { params: { build: build.pk } })
      ).json();
      const line = lines.find((l: any) => l.part == parts.c1);

      await post(`build/${build.pk}/allocate/`, {
        items: [
          {
            build_line: line.pk,
            stock_item: c1Stock[0].pk,
            quantity: 3
          }
        ]
      });
    }

    const outputs: number[] = [];

    for (let idx = 0; idx < (options.outputs ?? 0); idx++) {
      const response = await post(`build/${build.pk}/create-output/`, {
        quantity: idx + 1
      });
      outputs.push(...response.map((item: any) => item.pk));
    }

    return {
      uid,
      build: build.pk,
      reference: build.reference,
      parts,
      names,
      outputs,
      template: template.pk
    };
  } catch (error) {
    await deleteParts(Object.values(parts));
    throw error;
  } finally {
    await api.dispose();
  }
}

// Delete the provided parts (and any associated stock items)
// Note: deleting the assembly also deletes the build order
async function deleteParts(parts: number[]) {
  const api = await createApi({});

  try {
    for (const part of parts) {
      const stock = await (
        await api.get('stock/', { params: { part: part } })
      ).json();

      for (const item of stock) {
        await api.delete(`stock/${item.pk}/`);
      }

      await api.patch(`part/${part}/`, { data: { active: false } });
      await api.delete(`part/${part}/`);
    }
  } finally {
    await api.dispose();
  }
}

async function deleteBuildFixture(fixture: BuildFixture) {
  await deleteParts(Object.values(fixture.parts));
}

// Toggle the visibility of the named table columns
async function toggleColumns(page: Page, columns: string[]) {
  await page.getByLabel('table-select-columns').click();

  for (const column of columns) {
    await page.getByRole('menuitem', { name: column, exact: true }).click();
  }

  await page.keyboard.press('Escape');
}

// Open the row action menu for the row containing the given text, and select an action
async function rowAction(page: Page, text: string, action: string) {
  const row = await getRowFromCell(
    page.getByRole('cell', { name: text }).first()
  );
  await row.getByLabel(/row-action-menu-/i).click();
  await page.getByRole('menuitem', { name: action, exact: true }).click();
}

async function cancelDialog(page: Page, title: string) {
  const dialog = page.getByRole('dialog').filter({ hasText: title });
  await dialog.waitFor();
  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(dialog).toHaveCount(0);
}

// Required parts table: extra columns, row actions and allocation sub-table
test('Build Coverage - Required Parts', async ({ browser }) => {
  const fixture = await createBuildFixture();
  const { names } = fixture;

  try {
    const page = await doCachedLogin(browser, {
      url: `manufacturing/build-order/${fixture.build}/line-items`
    });

    await loadTab(page, 'Required Parts');
    await page.getByRole('cell', { name: names.c1 }).first().waitFor();

    // Consumable line item
    const c2Row = await getRowFromCell(
      page.getByRole('cell', { name: names.c2 }).first()
    );
    await c2Row.getByText('Consumable item').first().waitFor();

    // Substitute stock is included in the "available" quantity
    const c3Row = await getRowFromCell(
      page.getByRole('cell', { name: names.c3 }).first()
    );
    await c3Row.getByText('2', { exact: true }).first().hover();
    await page.getByText('Includes substitute stock').first().waitFor();

    // Display additional columns
    await toggleColumns(page, ['Consumable', 'Unit Quantity']);
    const c1Row = await getRowFromCell(
      page.getByRole('cell', { name: names.c1 }).first()
    );
    await c1Row.getByText('[m]').first().waitFor();

    // Required quantity includes BOM information (rounding multiple)
    await expect(async () => {
      await page.mouse.move(0, 0);
      await c1Row.getByText('15', { exact: true }).first().hover();
      await page.getByText('Rounding Multiple: 5').waitFor({ timeout: 2000 });
    }).toPass();
    await toggleColumns(page, ['Consumable', 'Unit Quantity']);

    // Row action: deallocate stock from a single line
    await rowAction(page, names.c1, 'Deallocate Stock');
    await page
      .getByText('Deallocate stock from the selected line item')
      .waitFor();
    await cancelDialog(page, 'Deallocate Stock');

    // Row action: consume stock (and remove the row from the form)
    await rowAction(page, names.c1, 'Consume Stock');
    const consumeDialog = page
      .getByRole('dialog')
      .filter({ hasText: 'Consume Stock' });
    await consumeDialog.getByText(names.c1).first().waitFor();
    await consumeDialog
      .getByRole('button', { name: 'action-button-remove-this-row' })
      .click();
    await expect(consumeDialog.getByText(names.c1)).toHaveCount(0);
    await cancelDialog(page, 'Consume Stock');

    // Row action: order stock
    await rowAction(page, names.c1, 'Order Stock');
    const wizard = page.getByRole('dialog').filter({ hasText: 'Order Parts' });
    await wizard.getByText(names.c1).first().waitFor();
    await page.getByRole('banner').getByRole('button').click();
    await expect(wizard).toHaveCount(0);

    // Row action: build stock (create a child build order)
    await rowAction(page, names.c3, 'Build Stock');
    await page.getByRole('dialog').getByText(names.c3).first().waitFor();
    await cancelDialog(page, 'Create Build Order');

    // Row action: allocate stock (substitute stock, with source location)
    await rowAction(page, names.c3, 'Allocate Stock');
    const allocateDialog = page
      .getByRole('dialog')
      .filter({ hasText: 'Allocate Stock' });
    await allocateDialog.getByText(names.c3).first().waitFor();

    await allocateDialog.getByLabel('tree-field-field').fill('Electronics');
    await page.getByText('Electronics Lab', { exact: true }).last().click();

    await allocateDialog.getByLabel('related-field-stock_item').click();
    await page.getByRole('option', { name: new RegExp(names.sub) }).click();

    const quantity = allocateDialog.getByRole('textbox', {
      name: 'number-field-quantity'
    });
    await quantity.fill('1');
    await allocateDialog.getByRole('button', { name: 'Submit' }).click();
    await page.getByText('Stock items allocated').waitFor();
    await expect(allocateDialog).toHaveCount(0);

    // Table action: deallocate all stock (no rows selected)
    await page
      .getByRole('button', { name: 'action-button-deallocate-stock' })
      .click();
    await page
      .getByText('Deallocate all untracked stock for this build order')
      .waitFor();
    await cancelDialog(page, 'Deallocate Stock');

    // Table action: allocate stock against the selected rows
    await page.getByRole('checkbox', { name: 'Select all records' }).check();
    await page
      .getByRole('button', { name: 'action-button-allocate-stock' })
      .click();
    await allocateDialog.getByText(names.c1).first().waitFor();
    await allocateDialog
      .getByRole('button', { name: 'action-button-remove-this-row' })
      .first()
      .click();
    await cancelDialog(page, 'Allocate Stock');

    // Table action: auto-allocate stock against the selected rows
    await page
      .getByRole('button', { name: 'action-button-auto-allocate-stock' })
      .click();
    const autoDialog = page
      .getByRole('dialog')
      .filter({ hasText: 'Auto-allocating stock for 3 selected line item' });
    await autoDialog.waitFor();
    await autoDialog.getByRole('button', { name: 'Submit' }).click();
    await expect(autoDialog).toHaveCount(0);
    await page.getByRole('checkbox', { name: 'Select all records' }).uncheck();

    // Expand the allocated line, to show the allocation sub-table
    await page.getByRole('cell', { name: names.c1 }).first().click();
    const subRow = page
      .getByRole('row')
      .filter({
        has: page.getByRole('cell', { name: 'Electronics Lab', exact: true })
      })
      .last();

    await subRow.getByLabel(/row-action-menu-/).click();
    await page.getByRole('menuitem', { name: 'Edit' }).click();
    await cancelDialog(page, 'Edit Stock Allocation');

    await subRow.getByLabel(/row-action-menu-/).click();
    await page.getByRole('menuitem', { name: 'Remove' }).click();
    await page
      .getByText('Are you sure you want to remove this allocated stock')
      .waitFor();
    await cancelDialog(page, 'Remove Allocated Stock');
  } finally {
    await deleteBuildFixture(fixture);
  }
});

// Build output table: bulk complete / scrap / cancel, serialize and edit actions
test('Build Coverage - Build Outputs', async ({ browser }) => {
  const fixture = await createBuildFixture({ outputs: 3 });

  try {
    const page = await doCachedLogin(browser, {
      url: `manufacturing/build-order/${fixture.build}/incomplete-outputs`
    });

    await loadTab(page, 'Incomplete Outputs');
    const panel = page.getByRole('tabpanel', { name: 'Incomplete Outputs' });

    const outputRow = async (quantity: number) =>
      getRowFromCell(
        panel.getByRole('cell', { name: `${quantity}`, exact: true }).first()
      );

    await (await outputRow(1)).waitFor();

    // Serialize a single output
    await (await outputRow(1)).getByLabel(/row-action-menu-/i).click();
    await page.getByRole('menuitem', { name: 'Serialize' }).click();
    await page
      .getByRole('dialog')
      .getByLabel('text-field-serial_numbers')
      .waitFor();
    await cancelDialog(page, 'Serialize Build Output');

    // Edit a single output
    await (await outputRow(1)).getByLabel(/row-action-menu-/i).click();
    await page.getByRole('menuitem', { name: 'Edit' }).click();
    await cancelDialog(page, 'Edit Build Output');

    // Complete selected outputs (removing one row from the form first)
    await (await outputRow(1)).getByRole('checkbox').check();
    await (await outputRow(3)).getByRole('checkbox').check();
    await page
      .getByRole('button', { name: 'action-button-complete-selected-outputs' })
      .click();

    let dialog = page
      .getByRole('dialog')
      .filter({ hasText: 'Complete Build Outputs' });
    await dialog.getByText('Quantity to Complete').waitFor();
    await dialog
      .getByRole('button', { name: 'action-button-remove-this-row' })
      .first()
      .click();
    await expect(
      dialog.getByRole('button', { name: 'action-button-remove-this-row' })
    ).toHaveCount(1);

    await dialog.getByLabel('tree-field-location').fill('Electronics');
    await page.getByText('Electronics Lab', { exact: true }).last().click();
    await dialog.getByRole('button', { name: 'Submit' }).click();
    await page.getByText('Build outputs have been completed').waitFor();

    // Scrap the selected output
    await (await outputRow(1)).getByRole('checkbox').check();
    await page
      .getByRole('button', { name: 'action-button-scrap-selected-outputs' })
      .click();
    dialog = page.getByRole('dialog').filter({ hasText: 'Quantity to Scrap' });
    await dialog.getByLabel('tree-field-location').fill('Electronics');
    await page.getByText('Electronics Lab', { exact: true }).last().click();
    await dialog.getByLabel('text-field-notes').fill('Scrapped by test');
    await dialog.getByRole('button', { name: 'Submit' }).click();
    await page.getByText('Build outputs have been scrapped').waitFor();

    // Cancel the remaining output
    await (await outputRow(2)).getByRole('checkbox').check();
    await page
      .getByRole('button', { name: 'action-button-cancel-selected-outputs' })
      .click();
    dialog = page
      .getByRole('dialog')
      .filter({ hasText: 'Cancel Build Outputs' });
    await dialog.getByRole('button', { name: 'Submit' }).click();
    await page.getByText('Build outputs have been cancelled').waitFor();

    await panel.getByText('No records found').waitFor();
  } finally {
    await deleteBuildFixture(fixture);
  }
});

// Build test results (per output), and stock item test results
test('Build Coverage - Test Results', async ({ browser }) => {
  const fixture = await createBuildFixture({ outputs: 2 });
  const testName = `Coverage Test ${fixture.uid}`;

  try {
    const page = await doCachedLogin(browser, {
      url: `manufacturing/build-order/${fixture.build}/test-results`
    });

    await loadTab(page, 'Test Results');
    const panel = page.getByRole('tabpanel', { name: 'Test Results' });
    await panel.getByRole('columnheader', { name: testName }).waitFor();

    // Add a test result for a single output (row action)
    const row = await getRowFromCell(
      panel.getByRole('cell', { name: 'Quantity: 2' }).first()
    );
    await row.getByLabel(/row-action-menu-/i).click();
    await page.getByRole('menuitem', { name: 'Add Test Result' }).click();

    let dialog = page
      .getByRole('dialog')
      .filter({ hasText: 'Add Test Result' });
    await dialog.getByLabel('related-field-template').click();
    await page.getByRole('option', { name: new RegExp(testName) }).click();
    await dialog.getByLabel('text-field-notes').fill('Single result note');
    await dialog.getByRole('button', { name: 'Submit' }).click();
    await page.getByText('Test result added').waitFor();
    await expect(dialog).toHaveCount(0);
    await page.waitForLoadState('networkidle');

    // Add a (failing) test result for multiple outputs at once
    await expect(async () => {
      await panel
        .getByRole('checkbox', { name: 'Select all records' })
        .check({ timeout: 2500 });
    }).toPass();
    await panel
      .getByRole('button', { name: 'action-button-add-test-result' })
      .click();
    dialog = page.getByRole('dialog').filter({ hasText: 'Add Test Results' });
    await dialog.getByLabel('related-field-template').click();
    await page.getByRole('option', { name: new RegExp(testName) }).click();
    await dialog.getByRole('switch', { name: 'boolean-field-result' }).click();
    await dialog.getByLabel('text-field-notes').fill('Multiple result note');
    await dialog.getByRole('button', { name: 'Submit' }).click();
    await page.getByText('Test results added').waitFor();

    // Hover over a result, to show the extra information
    await panel.getByText('Fail').first().hover();
    await page.getByText('Notes: Multiple result note').first().waitFor();

    // Stock item test results for one of the outputs
    await navigate(page, `stock/item/${fixture.outputs[0]}/test-results`);
    await loadTab(page, 'Test Results');

    const testRow = await getRowFromCell(
      page.getByRole('cell', { name: testName }).first()
    );

    // "Add" action for the test template row
    await testRow.getByLabel(/row-action-menu-/i).click();
    await page.getByRole('menuitem', { name: 'Add', exact: true }).click();
    await cancelDialog(page, 'Add Test Result');

    // "Pass Test" action for a failed test
    await testRow.getByLabel(/row-action-menu-/i).click();
    await page.getByRole('menuitem', { name: 'Pass Test' }).click();
    await page.getByText('Test result has been recorded').waitFor();

    // Expand the row, to show the historical results
    await page.getByRole('cell', { name: testName }).first().click();
    await page.getByText('Multiple result note').first().waitFor();

    // Delete one of the historical results
    const historyRow = page
      .getByRole('row', { name: /Fail Multiple result note/ })
      .last();
    await historyRow.getByLabel(/row-action-menu-/i).click();
    await page.getByRole('menuitem', { name: 'Delete' }).click();
    dialog = page.getByRole('dialog').filter({ hasText: 'Delete Test Result' });
    await dialog.getByRole('button', { name: 'Delete' }).click();
    await page.getByText('Test result deleted').waitFor();
  } finally {
    await deleteBuildFixture(fixture);
  }
});

// "Order Parts" wizard (from the build line table): requirements error,
// removing rows, and creating a new supplier part / purchase order
test('Build Coverage - Order Parts Wizard', async ({ browser }) => {
  const fixture = await createBuildFixture({ issue: false });
  const { names, parts } = fixture;
  const orders: number[] = [];

  try {
    const page = await doCachedLogin(browser, {
      url: `manufacturing/build-order/${fixture.build}/line-items`
    });

    // Simulate an error fetching the requirements for the c3 part
    await page.route(
      new RegExp(`/api/part/${parts.c3}/requirements/`),
      (route) =>
        route.fulfill({
          status: 400,
          contentType: 'application/json',
          headers: {
            'access-control-allow-origin':
              route.request().headers().origin ?? '*',
            'access-control-allow-credentials': 'true'
          },
          body: JSON.stringify({ detail: 'Simulated error' })
        })
    );

    await loadTab(page, 'Required Parts');
    await page.getByRole('cell', { name: names.c1 }).first().waitFor();

    await page.getByRole('checkbox', { name: 'Select all records' }).check();
    await page
      .getByRole('button', { name: 'action-button-order-parts' })
      .click();

    const wizard = page.getByRole('dialog').filter({ hasText: 'Order Parts' });
    await wizard.getByText(names.c1).first().waitFor();
    await wizard.getByText(names.c3).first().waitFor();

    // Requirements could not be fetched for c3 (error icon displayed)
    await expect(
      wizard
        .getByRole('row')
        .filter({ hasText: names.c3 })
        .locator('svg.tabler-icon-exclamation-circle')
    ).toHaveCount(1, { timeout: 30000 });

    // Remove the c3 row from the wizard
    const c3Row = await getRowFromCell(
      wizard.getByRole('cell', { name: names.c3 }).first()
    );
    await c3Row
      .getByRole('button', { name: 'action-button-remove-this-row' })
      .click();
    await expect(wizard.getByText(names.c3)).toHaveCount(0);

    // Create a new supplier part for c1
    const c1Row = wizard.getByRole('row').filter({ hasText: names.c1 });
    await c1Row
      .getByRole('button', { name: 'action-button-new-supplier-part' })
      .click();
    let dialog = page
      .getByRole('dialog')
      .filter({ hasText: 'New Supplier Part' });
    await dialog.getByLabel('related-field-supplier').fill('Arrow');
    await page.getByRole('option', { name: /Arrow/ }).first().click();
    await dialog.getByLabel('text-field-SKU').fill(`SKU-${fixture.uid}`);
    await dialog.getByRole('button', { name: 'Submit' }).click();
    await page.getByText('Supplier part created').waitFor();

    // Create a new purchase order for the selected supplier part
    await c1Row
      .getByRole('button', { name: 'action-button-new-purchase-order' })
      .click();
    dialog = page.getByRole('dialog').filter({ hasText: 'New Purchase Order' });
    await dialog
      .getByLabel('text-field-description')
      .fill(`Coverage order ${fixture.uid}`);

    const responsePromise = page.waitForResponse(
      (response) =>
        response.url().includes('/api/order/po/') &&
        response.request().method() === 'POST'
    );
    await dialog.getByRole('button', { name: 'Submit' }).click();
    const response = await responsePromise;
    orders.push((await response.json()).pk);
    await page.getByText('Purchase order created').waitFor();

    // The add-to-order button is now enabled
    await c1Row.getByLabel('number-field-quantity').fill('10');
    await expect(
      c1Row.getByRole('button', {
        name: 'action-button-add-to-selected-purchase-order'
      })
    ).toBeEnabled();
  } finally {
    const api = await createApi({});
    for (const order of orders) {
      await api.delete(`order/po/${order}/`);
    }
    await api.dispose();
    await deleteBuildFixture(fixture);
  }
});
