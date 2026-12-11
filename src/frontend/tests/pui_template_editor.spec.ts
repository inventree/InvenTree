import type { Page } from '@playwright/test';
import { expect, generateUUID, test } from './baseFixtures.js';
import { adminuser } from './defaults.js';
import { getRowFromCell, loadTab, navigate, tableSearch } from './helpers.js';
import { doCachedLogin } from './login.js';

// Close the (template editor) detail drawer
const closeDrawer = async (page: Page) => {
  await page.locator('.mantine-Drawer-close').click();
};

// Append text to the end of the CodeMirror editor
const appendCode = async (page: Page, text: string) => {
  const content = page.locator('.cm-content').first();
  await content.click();
  await page.keyboard.press('Control+End');
  await page.keyboard.type(text);
};

/*
 * Test the template editor, using a report snippet
 * (which has no preview area, so the template is saved directly)
 */
test('Template Editor - Snippets', async ({ browser }) => {
  const key = generateUUID().slice(0, 8);
  const filename = `pw_snippet_${key}.html`;

  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: 'settings/admin/'
  });

  await loadTab(page, 'Report Snippets');

  // Upload a new snippet
  await page.getByLabel('action-button-add-snippet').click();
  await page.locator('input[type="file"]').setInputFiles({
    name: filename,
    mimeType: 'text/html',
    buffer: Buffer.from('<div>Playwright snippet</div>\n')
  });
  await page
    .getByLabel('text-field-description')
    .fill(`Playwright snippet ${key}`);
  await page.getByRole('button', { name: 'Submit' }).click();

  // The editor drawer opens automatically for the new snippet
  await page.getByText('Edit Snippet').first().waitFor();
  await expect(page.locator('.cm-content')).toContainText('Playwright snippet');

  // Closing without changes does not ask for confirmation
  await closeDrawer(page);
  await expect(page.locator('.mantine-Drawer-content')).toHaveCount(0);

  // Re-open the drawer via the table row
  await tableSearch(page, key);
  await page.getByRole('cell', { name: `Playwright snippet ${key}` }).click();
  await expect(page.locator('.cm-content')).toContainText('Playwright snippet');

  // Type a template tag - the autocomplete shows tag documentation
  await appendCode(page, '{% qrc');
  await page.locator('.cm-tooltip-autocomplete').waitFor();
  await page.getByText('Generate a QR code image').first().waitFor();
  await page.keyboard.press('Escape');
  await page.keyboard.type('ode "data" %}');

  // Hover over a known tag to display the help tooltip
  await page.locator('.cm-content').getByText('qrcode').first().hover();
  await page.locator('.cm-tooltip-hover').waitFor();
  await page.mouse.move(0, 0);

  // Attempt to close the drawer: should be warned about unsaved changes
  await closeDrawer(page);
  const dialog = page.getByRole('dialog', { name: 'Unsaved Changes' });
  await dialog.getByText('The template has unsaved changes').waitFor();
  await dialog.getByRole('button', { name: 'Keep Editing' }).click();
  await expect(dialog).toHaveCount(0);

  // A failed save keeps the changes
  await page.route(/\/api\/report\/snippet\/\d+\//, async (route) => {
    if (route.request().method() === 'PATCH') {
      await route.fulfill({ status: 500, json: { detail: 'error' } });
    } else {
      await route.continue();
    }
  });
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await page.getByText('Could not save the template to the server.').waitFor();
  await page.unrouteAll();

  // Save the template file
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await page.getByText('Template file has been updated').waitFor();

  // Close the drawer - no confirmation required now
  await closeDrawer(page);
  await expect(page.locator('.mantine-Drawer-content')).toHaveCount(0);

  // Re-open, make a change, and discard it
  await page.getByRole('cell', { name: `Playwright snippet ${key}` }).click();
  await page.locator('.cm-content').getByText('qrcode').first().waitFor();
  await appendCode(page, '\n<p>discard me</p>');
  await closeDrawer(page);
  await page
    .getByRole('dialog', { name: 'Unsaved Changes' })
    .getByRole('button', { name: 'Discard Changes' })
    .click();
  await expect(page.locator('.mantine-Drawer-content')).toHaveCount(0);

  // Edit the snippet description via the row actions
  const cell = page.getByRole('cell', { name: `Playwright snippet ${key}` });
  let row = await getRowFromCell(cell);
  await row.getByLabel(/row-action-menu-/i).click();
  await page.getByRole('menuitem', { name: 'Edit' }).click();
  await page
    .getByLabel('text-field-description')
    .fill(`Playwright snippet ${key} edited`);
  await page.getByRole('button', { name: 'Submit' }).click();

  // Open via the "modify" row action
  const editedCell = page.getByRole('cell', {
    name: `Playwright snippet ${key} edited`
  });
  row = await getRowFromCell(editedCell);
  await row.getByLabel(/row-action-menu-/i).click();
  await page.getByRole('menuitem', { name: 'Modify' }).click();
  await page.locator('.cm-content').getByText('qrcode').first().waitFor();
  await closeDrawer(page);

  // Delete the snippet
  row = await getRowFromCell(editedCell);
  await row.getByLabel(/row-action-menu-/i).click();
  await page.getByRole('menuitem', { name: 'Delete' }).click();
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(editedCell).toHaveCount(0);

  // An invalid snippet ID shows an error
  await navigate(page, 'settings/admin/snippets/999999/');
  await page.getByText('Snippet not found').waitFor();
});

/*
 * Test the template editor close guard for a template with a preview area
 */
test('Template Editor - Unsaved Changes', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: 'settings/admin/labels'
  });

  await page.getByRole('cell', { name: 'Sample build line label' }).click();
  await page.getByRole('tab', { name: 'PDF Preview' }).waitFor();
  // Wait for the template code to be loaded into the editor
  await expect(page.locator('.cm-content').first()).toContainText('{%');

  // Modify the template
  await appendCode(page, '\n<!-- playwright -->');

  // Reload the preview (without saving the template)
  await page.getByLabel('split-button-preview-options-action').click();
  await page
    .getByLabel('split-button-preview-options-item-preview', { exact: true })
    .click();
  await page.getByText('The preview has been updated').waitFor();

  // Attempt to close - changes are still unsaved
  await closeDrawer(page);
  await page
    .getByRole('dialog', { name: 'Unsaved Changes' })
    .getByRole('button', { name: 'Discard Changes' })
    .click();
  await expect(page.locator('.mantine-Drawer-content')).toHaveCount(0);

  // Simulate a failure loading the template file
  await page.route(/\/media\/report\/label\/.*\.html/, (route) =>
    route.fulfill({ status: 404, body: 'not found' })
  );
  await page.getByRole('cell', { name: 'Sample build line label' }).click();
  await page
    .getByText('Could not load the template from the server.')
    .waitFor();
});
