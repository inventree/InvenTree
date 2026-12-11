/**
 * Additional part tests, which operate on dedicated parts created via the API.
 *
 * Covers the BOM table, parametric data table, pricing overview,
 * supplier part table and the stock history (stocktake) panel.
 */

import type { Locator, Page } from '@playwright/test';
import { createApi } from '../api';
import { expect, generateUUID, test } from '../baseFixtures';
import { adminuser } from '../defaults';
import {
  deletePart,
  getRowFromCell,
  loadTab,
  navigate,
  showParametricView
} from '../helpers';
import { doCachedLogin } from '../login';
import { setPluginState, setSettingState } from '../settings';

// Existing category used for the test parts
const CATEGORY = 23;

// Part with multiple stocktake entries in the demo dataset
const STOCKTAKE_PART = 17;

type Api = Awaited<ReturnType<typeof createApi>>;

async function apiPost(api: Api, url: string, data: any) {
  const response = await api.post(url, { data });
  expect(response.ok(), await response.text()).toBeTruthy();
  return await response.json();
}

// Delete the provided parts (in order)
async function deleteParts(parts: number[]) {
  const api = await createApi({});

  try {
    for (const part of parts) {
      await api.patch(`part/${part}/`, { data: { active: false } });
      await api.delete(`part/${part}/`);
    }
  } finally {
    await api.dispose();
  }
}

// Toggle the visibility of the named table columns
async function toggleColumns(
  page: Page,
  columns: string[],
  scope: Page | Locator = page
) {
  await scope.getByLabel('table-select-columns').click();

  for (const column of columns) {
    await page.getByRole('menuitem', { name: column, exact: true }).click();
  }

  await page.keyboard.press('Escape');
}

// Respond to matching requests with a (simulated) 400 error
async function mockError(page: Page, url: RegExp, method: string) {
  await page.route(url, (route) => {
    if (route.request().method() !== method) {
      return route.fallback();
    }

    return route.fulfill({
      status: 400,
      contentType: 'application/json',
      headers: {
        'access-control-allow-origin': route.request().headers().origin ?? '*',
        'access-control-allow-credentials': 'true'
      },
      body: JSON.stringify({ detail: 'Simulated error' })
    });
  });
}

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

// BOM table: extra columns, virtual parts, validation, inherited BOM items
test('Part Coverage - BOM Table', async ({ browser }) => {
  const api = await createApi({});
  const uid = generateUUID().slice(0, 8);
  const parts: number[] = [];

  const newPart = async (name: string, data: any = {}) => {
    const part = await apiPost(api, 'part/', {
      name: `cov-${name}-${uid}`,
      description: 'Coverage test part',
      category: CATEGORY,
      ...data
    });
    parts.push(part.pk);
    return part.pk;
  };

  try {
    // Template assembly (and a variant which inherits the BOM)
    const template = await newPart('tpl', {
      assembly: true,
      is_template: true
    });
    const variant = await newPart('var', {
      assembly: true,
      variant_of: template
    });

    const c1 = await newPart('c1', { component: true, units: 'm' });
    const c2 = await newPart('c2', { component: true });
    const sub = await newPart('sub', { component: true });
    const virt = await newPart('virt', { component: true, virtual: true });

    await apiPost(api, 'bom/', {
      part: template,
      sub_part: c1,
      quantity: 2,
      attrition: 12.5,
      inherited: true
    });
    const bom2 = await apiPost(api, 'bom/', {
      part: template,
      sub_part: c2,
      quantity: 1,
      piece_count: 4
    });
    await apiPost(api, 'bom/substitute/', { bom_item: bom2.pk, part: sub });
    await apiPost(api, 'bom/', { part: template, sub_part: virt, quantity: 1 });

    const page = await doCachedLogin(browser, { url: `part/${template}/bom` });
    await loadTab(page, 'Bill of Materials');

    const name = (key: string) => `cov-${key}-${uid}`;
    await page
      .getByRole('cell', { name: name('c1') })
      .first()
      .waitFor();

    // Virtual part: no stock / can build information
    const virtRow = await getRowFromCell(
      page.getByRole('cell', { name: name('virt') }).first()
    );
    await virtRow.getByText('Virtual part').waitFor();

    // Display additional columns
    const columns = ['Attrition', 'Piece Count', 'Substitutes', 'Unit Price'];
    await toggleColumns(page, columns);

    const c1Row = await getRowFromCell(
      page.getByRole('cell', { name: name('c1') }).first()
    );
    await c1Row.getByText('12.5%', { exact: true }).waitFor();

    const c2Row = await getRowFromCell(
      page.getByRole('cell', { name: name('c2') }).first()
    );
    await c2Row.getByText('4', { exact: true }).first().waitFor();
    await c2Row.getByText('1', { exact: true }).last().hover();
    await page.getByText(name('sub')).first().waitFor();

    await toggleColumns(page, columns);

    // Enter "edit" mode
    await page.getByRole('button', { name: 'action-button-edit-bom' }).click();

    // Validate a single BOM line
    await rowAction(page, name('c1'), 'Validate BOM Line');
    await page.getByText('BOM item validated').waitFor();

    // Validation failure (simulated server error)
    await mockError(page, /\/api\/bom\/\d+\/validate\//, 'PATCH');
    await rowAction(page, name('c2'), 'Validate BOM Line');
    await page.getByText('Failed to validate BOM item').waitFor();
    await page.unrouteAll();

    // Delete action (cancelled)
    await rowAction(page, name('c2'), 'Delete');
    await cancelDialog(page, 'Delete BOM Item');

    // Select all rows (bulk delete filter)
    await page.getByRole('checkbox', { name: 'Select all records' }).check();
    await page
      .getByRole('button', { name: 'action-button-delete-selected-records' })
      .waitFor();
    await page.getByRole('checkbox', { name: 'Select all records' }).uncheck();

    // Inherited BOM item, viewed from the variant part
    await navigate(page, `part/${variant}/bom`);
    await loadTab(page, 'Bill of Materials');
    await page
      .getByRole('cell', { name: name('c1') })
      .first()
      .waitFor();
    await page.getByRole('button', { name: 'action-button-edit-bom' }).click();
    await rowAction(page, name('c1'), 'View BOM');
    await page.waitForURL(`**/part/${template}/bom**`);
  } finally {
    await deleteParts(parts);
    await api.dispose();
  }
});

// Parametric table: add / edit parameters directly from the table
test('Part Coverage - Parametric Table', async ({ browser }) => {
  const api = await createApi({});
  const uid = generateUUID().slice(0, 8);
  const parts: number[] = [];
  let category: number | null = null;
  let template: number | null = null;

  try {
    category = (
      await apiPost(api, 'part/category/', {
        name: `cov-cat-${uid}`,
        description: 'Coverage test category',
        parent: CATEGORY
      })
    ).pk;

    for (const key of ['p1', 'p2']) {
      const part = await apiPost(api, 'part/', {
        name: `cov-${key}-${uid}`,
        description: 'Coverage test part',
        category: category
      });
      parts.push(part.pk);
    }

    const templateName = `CovParam${uid}`;
    template = (
      await apiPost(api, 'parameter/template/', {
        name: templateName,
        description: 'Coverage test template'
      })
    ).pk;

    const page = await doCachedLogin(browser, {
      url: `part/category/${category}/parts`
    });
    await showParametricView(page);
    await page.getByRole('cell', { name: `cov-p1-${uid}` }).waitFor();

    // Add a parameter (with a new template) via the row action
    await rowAction(page, `cov-p1-${uid}`, 'Add Parameter');
    let dialog = page.getByRole('dialog').filter({ hasText: 'Add Parameter' });
    await dialog.getByLabel('related-field-template').fill(templateName);
    await page.getByRole('option', { name: new RegExp(templateName) }).click();
    await dialog.getByLabel('text-field-data').fill('alpha');
    await dialog.getByRole('button', { name: 'Submit' }).click();

    // The new template column is displayed
    const header = page
      .locator('table thead th')
      .filter({ hasText: templateName });
    await header.waitFor();
    await page.getByRole('cell', { name: 'alpha' }).waitFor();

    const columnIndex = await header.evaluate((element) =>
      Array.from(element.parentElement!.children).indexOf(element)
    );

    const cell = async (partName: string) =>
      (await getRowFromCell(page.getByRole('cell', { name: partName }).first()))
        .getByRole('cell')
        .nth(columnIndex);

    // Hover over the existing parameter
    await page.getByText('alpha', { exact: true }).hover();
    await page.getByText('Click to edit').waitFor();

    // Edit the existing parameter
    await (await cell(`cov-p1-${uid}`)).click();
    dialog = page.getByRole('dialog').filter({ hasText: 'Edit Parameter' });
    await expect(dialog.getByLabel('text-field-data')).toHaveValue('alpha');
    await dialog.getByLabel('text-field-data').fill('beta');
    await dialog.getByRole('button', { name: 'Submit' }).click();
    await page.getByRole('cell', { name: 'beta' }).waitFor();

    // Add a parameter by clicking on an empty cell
    await (await cell(`cov-p2-${uid}`)).click();
    dialog = page.getByRole('dialog').filter({ hasText: 'Add Parameter' });
    await dialog.getByText(templateName).waitFor();
    await page.waitForLoadState('networkidle');
    await dialog.getByLabel('text-field-data').fill('gamma');
    await expect(dialog.getByLabel('text-field-data')).toHaveValue('gamma');
    await dialog.getByRole('button', { name: 'Submit' }).click();
    await page.getByRole('cell', { name: 'gamma' }).waitFor();

    // Clicking on a non-parameter cell navigates to the part
    await page.getByRole('cell', { name: `cov-p2-${uid}` }).click();
    await page.waitForURL(`**/part/${parts[1]}/**`);
  } finally {
    await deleteParts(parts);
    if (template) await api.delete(`parameter/template/${template}/`);
    if (category) {
      await api.delete(`part/category/${category}/`, {
        data: { delete_parts: false, delete_child_categories: false }
      });
    }
    await api.dispose();
  }
});

// Pricing overview: edit pricing, navigate to a pricing panel, refresh pricing
test('Part Coverage - Pricing Overview', async ({ browser }) => {
  const api = await createApi({});
  const uid = generateUUID().slice(0, 8);
  const parts: number[] = [];

  try {
    const part = await apiPost(api, 'part/', {
      name: `cov-price-${uid}`,
      description: 'Coverage test part',
      category: CATEGORY,
      purchaseable: true
    });
    parts.push(part.pk);

    const page = await doCachedLogin(browser, {
      url: `part/${part.pk}/pricing`
    });
    await loadTab(page, 'Part Pricing');
    await page.getByText('Pricing Not Set').waitFor();

    // Edit pricing (set override values)
    await page
      .getByRole('button', { name: 'action-menu-pricing-actions' })
      .click();
    await page
      .getByRole('menuitem', { name: 'action-menu-pricing-actions-edit' })
      .click();
    const dialog = page.getByRole('dialog').filter({ hasText: 'Edit Pricing' });
    await dialog.getByLabel('number-field-override_min').fill('1.5');
    await dialog.getByLabel('number-field-override_max').fill('2.5');
    await dialog.getByRole('button', { name: 'Submit' }).click();
    await expect(dialog).toHaveCount(0);

    // Refresh pricing data
    await page
      .getByRole('button', { name: 'action-menu-pricing-actions' })
      .click();
    await page
      .getByRole('menuitem', { name: 'action-menu-pricing-actions-refresh' })
      .click();
    await page.getByText('Pricing data updated').waitFor();

    // Refresh failure (simulated server error)
    await mockError(page, /\/api\/pricing\/part\/\d+\//, 'PATCH');
    await page
      .getByRole('button', { name: 'action-menu-pricing-actions' })
      .click();
    await page
      .getByRole('menuitem', { name: 'action-menu-pricing-actions-refresh' })
      .click();
    await page.getByText('Failed to update pricing data').waitFor();
    await page.unrouteAll();

    // Navigate to the "override pricing" panel
    await page.getByText('Override Pricing', { exact: true }).first().click();
    await page.getByText('Last Updated').waitFor();
  } finally {
    await deleteParts(parts);
    await api.dispose();
  }
});

// Supplier part table: add / edit / duplicate / delete supplier parts
test('Part Coverage - Supplier Parts', async ({ browser }) => {
  const api = await createApi({});
  const uid = generateUUID().slice(0, 8);
  const parts: number[] = [];

  try {
    const part = await apiPost(api, 'part/', {
      name: `cov-sp-${uid}`,
      description: 'Coverage test part',
      category: CATEGORY,
      purchaseable: true,
      units: 'm'
    });
    parts.push(part.pk);

    const page = await doCachedLogin(browser, {
      url: `part/${part.pk}/suppliers`
    });
    await loadTab(page, 'Suppliers');
    const suppliers = page.getByRole('region', { name: 'Suppliers' });

    // Add a new supplier part
    await page
      .getByRole('button', { name: 'action-button-add-supplier-part' })
      .click();
    let dialog = page
      .getByRole('dialog')
      .filter({ hasText: 'Add Supplier Part' });
    await dialog.getByLabel('related-field-supplier').fill('Arrow');
    await page.getByRole('option', { name: /Arrow/ }).first().click();
    await dialog.getByLabel('text-field-SKU').fill(`SKU-A-${uid}`);
    await dialog.getByRole('button', { name: 'Submit' }).click();
    await page.getByRole('cell', { name: `SKU-A-${uid}` }).waitFor();

    // Pack quantity shows the base units
    await toggleColumns(page, ['Available'], suppliers);
    const row = await getRowFromCell(
      page.getByRole('cell', { name: `SKU-A-${uid}` })
    );
    await row.getByText('1', { exact: true }).first().hover();
    await page.getByText('Base units : m').waitFor();
    await toggleColumns(page, ['Available'], suppliers);

    // Edit the supplier part
    await rowAction(page, `SKU-A-${uid}`, 'Edit');
    dialog = page.getByRole('dialog').filter({ hasText: 'Edit Supplier Part' });
    await dialog.getByLabel('text-field-SKU').fill(`SKU-B-${uid}`);
    await dialog.getByRole('button', { name: 'Submit' }).click();
    await page.getByRole('cell', { name: `SKU-B-${uid}` }).waitFor();

    // Duplicate the supplier part
    await rowAction(page, `SKU-B-${uid}`, 'Duplicate');
    dialog = page.getByRole('dialog').filter({ hasText: 'Add Supplier Part' });
    await dialog.getByLabel('text-field-SKU').fill(`SKU-C-${uid}`);
    await dialog.getByRole('button', { name: 'Submit' }).click();
    await page.getByRole('cell', { name: `SKU-C-${uid}` }).waitFor();

    // Delete the duplicated supplier part
    await rowAction(page, `SKU-C-${uid}`, 'Delete');
    dialog = page
      .getByRole('dialog')
      .filter({ hasText: 'Delete Supplier Part' });
    await dialog.getByRole('button', { name: 'Delete' }).click();
    await expect(page.getByRole('cell', { name: `SKU-C-${uid}` })).toHaveCount(
      0
    );
  } finally {
    await deleteParts(parts);
    await api.dispose();
  }
});

// Stock history: chart tooltip and stocktake entry actions
test('Part Coverage - Stock History', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: `part/${STOCKTAKE_PART}/stocktake`
  });

  await loadTab(page, 'Stock History');

  // Hover over the chart, to display the tooltip
  const chart = page.locator('.recharts-surface').first();
  await chart.waitFor();
  const box = await chart.boundingBox();
  expect(box).toBeTruthy();

  for (const fraction of [0.3, 0.5, 0.7]) {
    await page.mouse.move(
      box!.x + box!.width * fraction,
      box!.y + box!.height * 0.5
    );
    await page.waitForTimeout(100);
  }

  await page.getByText('Quantity :').first().waitFor();

  // Generate a new entry (cancelled)
  await page
    .getByRole('button', { name: 'action-button-generate-stocktake-entry' })
    .click();
  await cancelDialog(page, 'Generate');

  // Edit / delete an existing entry (cancelled)
  const row = page.locator('table tbody tr').first();
  await row.getByLabel(/row-action-menu-/i).click();
  await page.getByRole('menuitem', { name: 'Edit' }).click();
  await cancelDialog(page, 'Edit');

  await row.getByLabel(/row-action-menu-/i).click();
  await page.getByRole('menuitem', { name: 'Delete' }).click();
  await cancelDialog(page, 'Delete');
});

// Ensure the sample supplier plugin is active and configured.
// Note: the plugin is left enabled afterwards (consistent with 'Parts - Import supplier part'),
// as disabling it could interfere with other tests running concurrently
const enableSampleSupplier = async (api: any) => {
  const plugin = await (await api.get('plugins/samplesupplier/')).json();

  if (!plugin.active) {
    await setPluginState({ plugin: 'samplesupplier', state: true });
  }

  await setSettingState({
    setting: 'SUPPLIER',
    value: 3,
    type: 'plugin',
    plugin: 'samplesupplier'
  });
};

// Import parts from a supplier plugin into a category
// (parameter editing, parameter errors, skip, edit part)
test('Part Coverage - Import Supplier Part', async ({ browser }) => {
  const api = await createApi({});

  // Imported part names (from the sample supplier plugin)
  const importedName = 'BOLT-Brass-M2-25';
  const templateName = 'BOLT-M2-25';

  const cleanupImported = async () => {
    await deletePart(importedName);
    await deletePart(templateName);
  };

  try {
    await enableSampleSupplier(api);
    await cleanupImported();

    const page = await doCachedLogin(browser, {
      url: `part/category/${CATEGORY}/parts`
    });

    await page.getByRole('button', { name: 'action-menu-add-parts' }).click();
    await page
      .getByRole('menuitem', {
        name: 'action-menu-add-parts-import-from-supplier'
      })
      .click();

    const wizard = page
      .getByRole('dialog')
      .filter({ hasText: 'Import Supplier Part' });

    // De-select and re-select the supplier
    for (let idx = 0; idx < 2; idx++) {
      await wizard.getByRole('combobox', { name: 'Supplier' }).click();
      await page.getByRole('option', { name: 'Sample Fasteners' }).click();
    }
    await expect(
      wizard.getByRole('combobox', { name: 'Supplier' })
    ).toHaveValue('Sample Fasteners');

    await wizard
      .getByRole('textbox', { name: 'textbox-search-for-part' })
      .fill('M2x25mm Brass');

    // Note: the plugin registry may take a moment to reload
    await expect(async () => {
      await wizard
        .getByRole('textbox', { name: 'textbox-search-for-part' })
        .press('Enter');
      await wizard
        .getByRole('button', {
          name: `action-button-import-part-${importedName}`
        })
        .waitFor({ timeout: 2500 });
    }).toPass({ timeout: 30000 });
    await wizard
      .getByRole('button', {
        name: `action-button-import-part-${importedName}`
      })
      .click();

    await wizard.getByLabel('tree-field-field').fill('Category 0');
    await page
      .getByRole('option')
      .filter({ hasText: 'Part category, level 1' })
      .first()
      .click();
    await expect(
      wizard.getByRole('button', { name: 'action-button-import-part-now' })
    ).toBeEnabled();
    await wizard
      .getByRole('button', { name: 'action-button-import-part-now' })
      .click();
    await page.getByText('Part imported successfully!').waitFor();

    // Parameters step
    await wizard.getByText('Thread').first().waitFor();

    // Toggle the first parameter on / off
    const checkbox = wizard.getByRole('checkbox').first();
    await checkbox.click();
    await checkbox.click();

    // Add a new parameter (without a template)
    await wizard.locator('button:has(svg.tabler-icon-plus)').last().click();
    await wizard.getByRole('textbox').last().fill('invalid');

    // Attempt to create parameters - error for the new parameter row
    await wizard
      .getByRole('button', { name: 'action-button-import-create-parameters' })
      .dispatchEvent('click');
    await page
      .getByText('Failed to create parameters, please fix the errors')
      .waitFor();

    // Select a template for the new parameter
    await wizard
      .getByRole('combobox', { name: 'related-field-field' })
      .last()
      .fill('Length');
    await page
      .getByRole('option', { name: /Length/ })
      .first()
      .click();

    // Skip the parameters step
    await wizard.getByRole('button', { name: 'Skip' }).dispatchEvent('click');
    await wizard
      .getByRole('button', { name: 'action-button-import-stock-next' })
      .dispatchEvent('click');

    // Edit the imported part (cancelled)
    await wizard.locator('button:has(svg.tabler-icon-edit)').first().click();
    await cancelDialog(page, 'Edit Part');

    await wizard
      .getByRole('button', { name: 'action-button-import-close' })
      .dispatchEvent('click');
  } finally {
    await cleanupImported();
    await api.dispose();
  }
});

// Import a supplier part into an existing part (from the supplier part table),
// including an import error
test('Part Coverage - Import Supplier Part (Existing Part)', async ({
  browser
}) => {
  const api = await createApi({});
  const uid = generateUUID().slice(0, 8);
  const parts: number[] = [];

  try {
    await enableSampleSupplier(api);

    const part = await apiPost(api, 'part/', {
      name: `cov-import-${uid}`,
      description: 'Coverage test part',
      category: CATEGORY,
      purchaseable: true
    });
    parts.push(part.pk);

    const page = await doCachedLogin(browser, {
      url: `part/${part.pk}/suppliers`
    });
    await loadTab(page, 'Suppliers');
    await page
      .getByRole('button', { name: 'action-button-import-supplier-part' })
      .click();

    const wizard = page
      .getByRole('dialog')
      .filter({ hasText: 'Import Supplier Part' });
    const importButton = wizard.getByRole('button', {
      name: 'action-button-import-part-BOLT-Aluminium-M4-15'
    });

    await wizard
      .getByRole('textbox', { name: 'textbox-search-for-part' })
      .fill('M4x15mm Aluminium');

    // Note: the plugin registry may take a moment to reload
    await expect(async () => {
      await wizard
        .getByRole('textbox', { name: 'textbox-search-for-part' })
        .press('Enter');
      await importButton.waitFor({ timeout: 2500 });
    }).toPass({ timeout: 30000 });
    await importButton.click();

    // Simulate an import error
    const importUrl = '**/api/supplier/import/**';
    await page.route(importUrl, (route) =>
      route.fulfill({
        status: 400,
        contentType: 'application/json',
        headers: {
          'access-control-allow-origin':
            route.request().headers().origin ?? '*',
          'access-control-allow-credentials': 'true'
        },
        body: JSON.stringify({ detail: 'Simulated import error' })
      })
    );

    await wizard.getByRole('button', { name: 'Import', exact: true }).click();
    await page
      .getByText('Failed to import part: Simulated import error')
      .waitFor();

    // Import for real
    await page.unroute(importUrl);
    await wizard.getByRole('button', { name: 'Import', exact: true }).click();
    await page.getByText('Part imported successfully!').first().waitFor();
    await wizard
      .getByRole('button', { name: 'action-button-import-stock-next' })
      .dispatchEvent('click');
    await wizard
      .getByRole('button', { name: 'action-button-import-close' })
      .dispatchEvent('click');

    // The imported supplier part is now linked to the existing part
    await page.reload();
    await loadTab(page, 'Suppliers');
    await page
      .getByRole('cell', { name: 'BOLT-Aluminium-M4-15', exact: true })
      .waitFor();
  } finally {
    await deleteParts(parts);
    await api.dispose();
  }
});
