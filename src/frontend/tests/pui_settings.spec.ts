import type { Page } from '@playwright/test';
import { createApi } from './api.js';
import { expect, generateUUID, test } from './baseFixtures.js';
import {
  adminuser,
  allaccessuser,
  readeruser,
  stevenuser
} from './defaults.js';
import {
  clearTableSearch,
  clickOnRowMenu,
  getRowFromCell,
  loadTab,
  navigate,
  submitForm,
  tableSearch
} from './helpers.js';
import { doCachedLogin } from './login.js';
import { setPluginState, setSettingState } from './settings.js';

/**
 * Adjust language and color settings
 *
 * TODO: Reimplement this - without logging out a cached user
 */
// test('Settings - Language / Color', async ({ browser }) => {
//   const page = await doCachedLogin(browser);

//   await page.getByRole('button', { name: 'Ally Access' }).click();
//   await page.getByRole('menuitem', { name: 'Logout' }).click();
//   await page.getByRole('button', { name: 'Send me an email' }).click();
//   await page.getByLabel('Language toggle').click();
//   await page.getByLabel('Select language').first().click();
//   await page.getByRole('option', { name: 'German' }).click();
//   await page.waitForTimeout(200);

//   await page.getByRole('button', { name: 'Benutzername und Passwort' }).click();
//   await page.getByPlaceholder('Ihr Benutzername').click();
//   await page.getByPlaceholder('Ihr Benutzername').fill('admin');
//   await page.getByPlaceholder('Ihr Benutzername').press('Tab');
//   await page.getByPlaceholder('Dein Passwort').fill('inventree');
//   await page.getByRole('button', { name: 'Anmelden' }).click();
//   await page.waitForTimeout(200);

//   await page.getByRole('tab', { name: 'Dashboard' }).click();
//   await page.waitForURL('**/web/home');
// });

test('Settings - User theme', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: allaccessuser
  });

  await page.waitForLoadState('networkidle');

  await page.getByRole('button', { name: 'Ally Access' }).click();
  await page.getByRole('menuitem', { name: 'User settings' }).click();

  // loader
  await page.getByRole('combobox', { name: 'Loader Type Selector' }).click();
  await page.getByRole('option', { name: 'Oval' }).click();
  await page.getByRole('combobox', { name: 'Loader Type Selector' }).click();
  await page.getByRole('option', { name: 'Bars' }).click();

  // dark / light mode
  await page
    .getByRole('row', { name: 'Color Mode' })
    .getByRole('button')
    .click();
  await page
    .getByRole('row', { name: 'Color Mode' })
    .getByRole('button')
    .click();

  // colors
  await testColorPicker(page, 'Color Picker White');
  await testColorPicker(page, 'Color Picker Black');

  await page.waitForTimeout(500);

  await page.getByLabel('Reset Black Color').click();
  await page.getByLabel('Reset White Color').click();

  // radius
  await page
    .locator('div')
    .filter({ hasText: /^xssmmdlgxl$/ })
    .nth(2)
    .click();

  // primary
  await page.getByLabel('#fab005').click();
  await page.getByLabel('#228be6').click();
});

test('Settings - User', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: allaccessuser,
    url: 'settings/user/'
  });

  await loadTab(page, 'Account');
  await page.getByText('Account Details').waitFor();
  await page.getByText('Profile Details').waitFor();

  // Language selection
  await page.getByRole('combobox', { name: 'Select language' }).click();
  await page.getByRole('option', { name: 'العربية' }).waitFor();
  await page.getByRole('option', { name: 'Deutsch' }).waitFor();
  await page.getByRole('option', { name: 'English' }).waitFor();
  await page.getByRole('option', { name: 'Español', exact: true }).waitFor();
  await page.getByRole('option', { name: '日本語' }).waitFor();

  await loadTab(page, 'Security');
  await page
    .getByRole('button', { name: 'Single Sign-On', exact: true })
    .waitFor();
  await page
    .getByRole('button', { name: 'Access Tokens', exact: true })
    .waitFor();

  await loadTab(page, 'Display Options');
  await page
    .getByText('The navbar position is fixed to the top of the screen')
    .waitFor();
  await page.getByText('Escape Key Closes Forms').waitFor();

  await loadTab(page, 'Search');
  await page.getByText('Whole Word Search').waitFor();
  await page.getByText('Hide Unavailable Stock Items').waitFor();

  // Toggle boolean setting (twice, to restore the original value)
  for (let ii = 0; ii < 2; ii++) {
    await page
      .getByLabel('setting-SEARCH_WHOLE-wrapper')
      .locator('span')
      .nth(1)
      .click();
  }

  await loadTab(page, 'Notifications');
  await page
    .getByRole('button', { name: 'InvenTree Email Notifications' })
    .waitFor();

  await loadTab(page, 'Reporting');
  await page.getByText('Default label printer').waitFor();

  await loadTab(page, 'Plugin Settings');
  await page
    .getByRole('button', { name: 'InvenTree Email Notifications' })
    .waitFor();
});

test('Settings - Global', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: stevenuser,
    url: 'settings/system/'
  });

  // Ensure the "slack" notification plugin is enabled
  // This is to ensure it is visible in the "notification" settings tab
  await setPluginState({
    plugin: 'inventree-slack-notification',
    state: true
  });

  await loadTab(page, 'Server');

  // edit some settings here
  await page
    .getByRole('button', { name: 'edit-setting-INVENTREE_COMPANY_NAME' })
    .click();
  await page
    .getByRole('textbox', { name: 'text-field-value' })
    .fill('some data');
  await page.getByRole('button', { name: 'Cancel' }).click();

  // Toggle a boolean setting
  await page
    .getByLabel('setting-INVENTREE_ANNOUNCE_ID-wrapper')
    .locator('span')
    .nth(1)
    .click();
  await page
    .getByText('Setting INVENTREE_ANNOUNCE_ID updated successfully')
    .waitFor();
  await page
    .getByLabel('setting-INVENTREE_ANNOUNCE_ID-wrapper')
    .locator('span')
    .nth(1)
    .click();

  await loadTab(page, 'Authentication');
  await loadTab(page, 'Barcodes');
  await loadTab(page, 'Pricing');
  await loadTab(page, 'Parts');
  await loadTab(page, 'Stock', true);

  await loadTab(page, 'Notifications');
  await page
    .getByText(
      'The settings below are specific to each available notification method'
    )
    .waitFor();

  await page
    .getByRole('button', { name: 'InvenTree Slack Notifications' })
    .click();
  await page.getByText('Slack incoming webhook url').waitFor();
  await page
    .getByText('URL that is used to send messages to a slack channel')
    .waitFor();

  await loadTab(page, 'Plugins');
  await page
    .getByText('The settings below are specific to each available plugin')
    .waitFor();
  await page
    .getByRole('button', { name: 'InvenTree Barcodes Provides' })
    .waitFor();
  await page
    .getByRole('button', { name: 'InvenTree PDF label printer' })
    .waitFor();
  await page
    .getByRole('button', { name: 'InvenTree Slack Notifications' })
    .waitFor();
});

test('Settings - Admin', async ({ browser }) => {
  // Note here we login with admin access
  const page = await doCachedLogin(browser, {
    user: adminuser
  });

  // User settings
  await page.getByRole('button', { name: 'admin' }).click();
  await page.getByRole('menuitem', { name: 'User settings' }).click();
  await loadTab(page, 'Security');

  await loadTab(page, 'Display Options');
  await page.getByText('Date Format').waitFor();
  await loadTab(page, 'Search');
  await page.getByText('Regex Search').waitFor();
  await loadTab(page, 'Notifications');
  await loadTab(page, 'Reporting');
  await page.getByText('Default label printer').waitFor();

  // System Settings
  await page.locator('label').filter({ hasText: 'System Settings' }).click();
  await page.getByText('Base URL', { exact: true }).waitFor();
  await loadTab(page, 'Authentication');
  await loadTab(page, 'Barcodes');
  await loadTab(page, 'Notifications');
  await loadTab(page, 'Pricing');
  await loadTab(page, 'Reporting');
  await loadTab(page, 'Parts');
  await loadTab(page, 'Stock');
  await loadTab(page, 'Manufacturing');
  await loadTab(page, 'Purchasing');
  await loadTab(page, 'Sales');

  // Admin Center
  await page.getByRole('button', { name: 'admin' }).click();
  await page.getByRole('menuitem', { name: 'Admin Center' }).click();
  await loadTab(page, 'Background Tasks');
  await loadTab(page, 'Error Reports');
  await loadTab(page, 'Currencies');
  await loadTab(page, 'Project Codes');
  await loadTab(page, 'Custom Units');
  await loadTab(page, 'Parameters', true);
  await loadTab(page, 'Category Parameters');
  await loadTab(page, 'Label Templates');
  await loadTab(page, 'Report Templates');

  // Check the "report snippets" panel
  await loadTab(page, 'Report Snippets');
  await page
    .getByText(
      'Snippets are reusable pieces of HTML content that can be inserted into reports and labels.'
    )
    .waitFor();

  // Launch the dialog to upload a new snippet
  await page.getByLabel('action-button-add-snippet').click();
  await page.getByText('Add Snippet', { exact: true }).waitFor();
  await page.locator('input[type="file"]').waitFor({ state: 'attached' });
  await page.getByLabel('text-field-description').waitFor();
  await page.getByRole('button', { name: 'Cancel' }).click();

  // Check the "report assets" panel
  await loadTab(page, 'Report Assets');
  await page
    .getByText(
      'Assets are files (such as images) which can be used when rendering reports and labels.'
    )
    .waitFor();

  // Launch the dialog to upload a new asset
  await page.getByLabel('action-button-add-asset').click();
  await page.getByText('Add Asset', { exact: true }).waitFor();
  await page.locator('input[type="file"]').waitFor({ state: 'attached' });
  await page.getByLabel('text-field-description').waitFor();
  await page.getByRole('button', { name: 'Cancel' }).click();

  await loadTab(page, 'Plugins');

  // Adjust some "location type" items
  await loadTab(page, 'Location Types');

  // Edit first item ('Room')
  const roomCell = await page.getByRole('cell', { name: 'Room', exact: true });
  const roomRow = await getRowFromCell(roomCell);

  await roomRow.getByLabel(/row-action-menu-/i).click();

  await page.getByRole('menuitem', { name: 'Edit' }).click();
  await expect(page.getByLabel('text-field-name', { exact: true })).toHaveValue(
    'Room'
  );

  // Toggle the "description" field
  const oldDescription = await page
    .getByLabel('text-field-description', { exact: true })
    .inputValue();

  const newDescription = `${oldDescription} (edited)`;

  await page
    .getByLabel('text-field-description', { exact: true })
    .fill(newDescription);
  await page.waitForTimeout(500);
  await page.getByRole('button', { name: 'Submit' }).click();

  // Edit second item - 'Box (Large)'
  const boxCell = await page.getByRole('cell', {
    name: 'Box (Large)',
    exact: true
  });
  const boxRow = await getRowFromCell(boxCell);

  await boxRow.getByLabel(/row-action-menu-/i).click();

  await page.getByRole('menuitem', { name: 'Edit' }).click();
  await expect(page.getByLabel('text-field-name', { exact: true })).toHaveValue(
    'Box (Large)'
  );
  await expect(
    page.getByLabel('text-field-description', { exact: true })
  ).toHaveValue('Large cardboard box');
  await page.getByRole('button', { name: 'Cancel' }).click();

  // Edit first item again (revert values)
  await roomRow.getByLabel(/row-action-menu-/i).click();
  await page.getByRole('menuitem', { name: 'Edit' }).click();
  await page.getByLabel('text-field-name', { exact: true }).fill('Room');
  await page.waitForTimeout(500);
  await page
    .getByLabel('text-field-description', { exact: true })
    .fill(newDescription.replaceAll(' (edited)', ''));
  await page.waitForTimeout(500);
  await page.getByRole('button', { name: 'Submit' }).click();
});

test('Settings - Admin - System Status', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: 'settings/admin/home'
  });

  // Messages are loaded from the server (/api/system/messages/ endpoint)
  await page.getByText('System Status').waitFor();
  await page.getByLabel('admin-message-classifier-selector').waitFor();
  const messages = page.getByLabel('admin-message-list').getByRole('alert');

  await messages.filter({ hasText: 'Basic Authentication' }).waitFor();

  const classifiers = ['error', 'warning', 'info', 'success'];

  // Each classifier chip displays its message count as a badge
  for (const c of classifiers) {
    await expect(page.getByLabel(`admin-message-count-${c}`)).toHaveText(
      /^\d+$/
    );
  }
  // Toggle a classifier chip (the native checkbox input is visually hidden)
  const toggle = async (c: string, checked: boolean) => {
    const chip = page.getByLabel(`admin-message-classifier-${c}`);
    await chip.dispatchEvent('click');
    if (checked) await expect(chip).toBeChecked();
    else await expect(chip).not.toBeChecked();
  };

  const count = async (c: string) =>
    Number(await page.getByLabel(`admin-message-count-${c}`).textContent());

  // Success messages are hidden by default
  await expect(
    page.getByLabel('admin-message-classifier-success')
  ).not.toBeChecked();
  await expect(messages.filter({ hasText: 'No issues detected' })).toHaveCount(
    0
  );

  const actionable = await messages.count();
  const successCount = await count('success');
  const total = actionable + successCount;
  expect(total).toBeGreaterThanOrEqual(7);

  // Show success messages
  await toggle('success', true);
  await expect(messages).toHaveCount(total);

  // Hide all classifiers
  for (const c of classifiers) {
    await toggle(c, false);
  }
  await page.getByText('No messages to display').waitFor();
  await expect(messages).toHaveCount(0);

  // Restore the default selection
  for (const c of ['error', 'warning', 'info']) {
    await toggle(c, true);
  }
  await expect(messages).toHaveCount(actionable);
});

test('Settings - Admin - Alerts View All', async ({ browser }) => {
  const page = await doCachedLogin(browser, { user: adminuser });

  // Navbar alerts dropdown links through to the admin center
  await page.getByLabel('open-alerts').click();

  const viewAll = page.getByLabel('alerts-view-all');
  await expect(viewAll).toHaveAttribute('href', /\/settings\/admin\/home$/);
  await viewAll.click();

  await page.waitForURL('**/settings/admin/home**');
  await page.getByLabel('admin-message-classifier-selector').waitFor();
});

test('Settings - Admin - Background Tasks', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: 'settings/admin/background'
  });

  // Background worker should be running, and idle
  await page.getByText('Background worker running').waitFor();
  await page.getByText(/Failed Tasks\d+/).waitFor();
  await page.getByText(/Pending Tasks\d+/).waitFor();

  // Expand the "scheduled tasks" view
  await page.getByRole('button', { name: 'Scheduled Tasks' }).click();

  // Check for some expected values
  await page
    .getByRole('cell', { name: 'InvenTree.tasks.delete_successful_tasks' })
    .waitFor();
  await page
    .getByRole('cell', { name: 'InvenTree.tasks.check_for_migrations' })
    .waitFor();
});

test('Settings - Admin - Barcode History', async ({ browser }) => {
  // Ensure that the "save scans" setting is enabled; done before first load of test to reduce flakiness
  await setSettingState({
    setting: 'BARCODE_STORE_RESULTS',
    value: true
  });

  // Login with admin credentials
  const page = await doCachedLogin(browser, {
    user: adminuser
  });

  // Scan some barcodes (via API calls)
  const barcodes = ['ABC1234', 'XYZ5678', 'QRS9012'];
  const api = await createApi({});

  for (let i = 0; i < barcodes.length; i++) {
    const barcode = barcodes[i];

    let attempts = 5;

    while (attempts > 0) {
      let result = false;

      await api
        .post('barcode/', {
          data: {
            barcode: barcode
          },
          timeout: 5000
        })
        .then((response) => {
          result = response.status() === 200;
        });

      if (result) {
        break;
      } else {
        attempts -= 1;
      }
    }
  }

  await page.getByRole('button', { name: 'admin' }).click();
  await page.getByRole('menuitem', { name: 'Admin Center' }).click();
  await loadTab(page, 'Barcode Scans');

  await page.waitForTimeout(500);

  const checkBarcode = async (barcode: string) => {
    await clearTableSearch(page);
    await tableSearch(page, barcode);
    await page.waitForLoadState('networkidle');
    await page.getByText(barcode).first().waitFor();
  };

  for (const barcode of barcodes) {
    await checkBarcode(barcode);
  }
});

test('Settings - Admin - Parameter', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: adminuser
  });
  await page.getByRole('button', { name: 'admin' }).click();
  await page.getByRole('menuitem', { name: 'Admin Center' }).click();

  // Allow time for the table to load
  await loadTab(page, 'Selection Lists');

  // Check for expected entry
  await tableSearch(page, 'Animals');
  await page.getByRole('cell', { name: 'Animals', exact: true }).waitFor();
  await page.getByText('Various animals and descriptions thereof').waitFor();

  await page.waitForLoadState('networkidle');
  await page.waitForTimeout(250);

  // Use unique names, so that data left over from a previous (failed) run
  // cannot interfere with this test
  const suffix = generateUUID().slice(0, 8);
  const listName = `some list ${suffix}`;
  const templateName = `my custom parameter ${suffix}`;

  try {
    // Add selection list
    await page.getByLabel('action-button-add-selection-').waitFor();
    await page.getByLabel('action-button-add-selection-').click();
    await page.getByLabel('text-field-name').fill(listName);
    await page.getByLabel('text-field-description').fill('Listdescription');
    await submitForm(page);

    // Select the new list to edit entries
    await tableSearch(page, suffix);
    await page.getByRole('cell', { name: listName, exact: true }).click();
    await page
      .getByRole('button', { name: 'Selection List Entries' })
      .waitFor();
    await page.getByRole('button', { name: 'Selection List Details' }).click();

    // Add an entry to the selection list
    await page.getByRole('button', { name: 'action-button-add-entry' }).click();
    await page.getByRole('textbox', { name: 'text-field-value' }).fill('HW');
    await page
      .getByRole('textbox', { name: 'text-field-label' })
      .fill('Hardwood');
    await page
      .getByRole('textbox', { name: 'text-field-description' })
      .fill('Hardwood materials');
    await submitForm(page);

    await page.getByRole('cell', { name: 'HW' }).waitFor();

    // Next, navigate to the "Parameters" tab
    await navigate(page, 'settings/admin/parameters/');
    await loadTab(page, 'Parameters', true);

    // Wait for the parameter template table to load
    await page
      .getByRole('button', { name: 'action-button-add-parameter-' })
      .waitFor();
    await page.waitForLoadState('networkidle');

    // Create a new parameter template, linked to the new selection list
    await page
      .getByRole('button', { name: 'action-button-add-parameter-' })
      .click();
    await page
      .getByRole('textbox', { name: 'text-field-name' })
      .fill(templateName);
    await page
      .getByRole('combobox', { name: 'related-field-selectionlist' })
      .fill(suffix);
    await page
      .getByRole('option', { name: new RegExp(listName) })
      .first()
      .click();
    await submitForm(page);

    // Confirm that the template is now listed in the table
    await tableSearch(page, suffix);
    await page.getByRole('cell', { name: templateName, exact: true }).waitFor();

    // Fill parameter
    await navigate(page, 'part/104/parameters/');
    await page.getByLabel('Parameters').getByText('Parameters').waitFor();
    await page.waitForLoadState('networkidle');
    await page
      .getByRole('button', { name: 'action-menu-add-parameters' })
      .click();

    await page
      .getByRole('menuitem', {
        name: 'action-menu-add-parameters-create-parameter'
      })
      .click();

    await page.getByRole('banner').getByText('Add Parameter').first().waitFor();

    // Select the new template
    const templateField = page.getByRole('combobox', {
      name: 'related-field-template'
    });
    await templateField.waitFor();
    await templateField.click();
    await templateField.fill(suffix);
    await page
      .getByRole('option', { name: new RegExp(templateName) })
      .first()
      .click();

    // Finally, select value from the SelectionList data
    await page
      .getByRole('combobox', { name: 'related-field-data' })
      .fill('wood');
    await page
      .getByRole('option', { name: 'Hardwood Hardwood materials' })
      .click();
    await submitForm(page);

    // Check for the expected value
    await page.getByRole('cell', { name: 'HW', exact: true }).waitFor();
  } finally {
    // Remove the created template (and any parameters which use it) and list
    const api = await createApi({});

    const templates = await api.get('parameter/template/', {
      params: { search: suffix }
    });

    if (templates.ok()) {
      const data = await templates.json();
      for (const template of data.results ?? data) {
        if (template.name === templateName) {
          await api.delete(`parameter/template/${template.pk}/`);
        }
      }
    }

    const lists = await api.get('selection/', {
      params: { search: suffix }
    });

    if (lists.ok()) {
      const data = await lists.json();
      for (const list of data.results ?? data) {
        if (list.name === listName) {
          await api.delete(`selection/${list.pk}/`);
        }
      }
    }

    await api.dispose();
  }
});

test('Settings - Admin - Test Templates', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: adminuser
  });
  await page.getByRole('button', { name: 'admin' }).click();
  await page.getByRole('menuitem', { name: 'Admin Center' }).click();

  await loadTab(page, 'Test Templates');
  await page
    .getByRole('textbox', { name: 'table-search-input' })
    .fill('Firmware');
  await page.getByText('Programmed with firmware - add version').waitFor();
  await page.getByText('Firmware checksum').waitFor();
});

test('Settings - Admin - Unauthorized', async ({ browser }) => {
  // Try to access "admin" page with a non-staff user
  const page = await doCachedLogin(browser, {
    user: allaccessuser,
    url: 'settings/admin/'
  });

  await page.waitForURL('**/settings/admin/**');

  // Should get a permission denied message
  await page.getByText('Permission Denied').waitFor();
  await page
    .getByRole('button', { name: 'Return to the index page' })
    .waitFor();

  // Try to access user settings page (should be accessible)
  await navigate(page, 'settings/user/');
  await page.waitForURL('**/settings/user/**');

  await loadTab(page, 'Display Options');
  await loadTab(page, 'Account');

  // Try to access global settings page
  await navigate(page, 'settings/system/');
  await page.waitForURL('**/settings/system/**');

  await page.getByText('Permission Denied').waitFor();
  await page
    .getByRole('button', { name: 'Return to the index page' })
    .waitFor();
});

// Test for user auth configuration
test('Settings - Auth - Email', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: allaccessuser,
    url: 'settings/user/'
  });

  await loadTab(page, 'Security');

  await page.getByText('Currently no email addresses are registered').waitFor();
  await page.getByLabel('email-address-input').fill('test-email@domain.org');
  await page.getByLabel('email-address-submit').click();

  await page.getByText('Unverified', { exact: true }).waitFor();
  await page.getByLabel('test-email@domain.').click();
  await page.getByRole('button', { name: 'Make Primary' }).click();
  await page.getByText('Primary', { exact: true }).waitFor();
  await page.getByRole('button', { name: 'Remove' }).click();

  await page.getByText('Currently no email addresses are registered').waitFor();
});

async function testColorPicker(page: Page, ref: string) {
  const element = page.getByLabel(ref);
  await element.click();
  const box = (await element.boundingBox())!;
  await page.mouse.click(box.x + box.width / 2, box.y + box.height + 25);
  await page.getByText('Color Mode').click();
}

test('Settings - Auth - Tokens', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: allaccessuser,
    url: 'settings/user/'
  });

  const tokenName = `testtoken-${Date.now()}`;

  await page.getByRole('tab', { name: 'Security' }).click();
  await page
    .getByRole('button', { name: 'Access Tokens', exact: true })
    .click();
  await page
    .getByRole('button', { name: 'action-button-generate-token' })
    .click();
  await page.getByRole('textbox', { name: 'text-field-name' }).fill(tokenName);
  await page.getByRole('button', { name: 'Submit', exact: true }).click();
  await page.getByText('Tokens are only shown once').waitFor();
  await page
    .getByTestId('generated-api-token')
    .locator('.mantine-CloseButton-root')
    .click();
  await page.getByRole('cell', { name: tokenName }).waitFor();
});

// Regression test for https://github.com/inventree/InvenTree/issues/13299
// A non-staff user (without API token model permissions) must be able to mint their own tokens
test('Settings - Auth - Tokens - Non-staff user', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: readeruser,
    url: 'settings/user/'
  });

  const tokenName = `reader-token-${Date.now()}`;

  await page.getByRole('tab', { name: 'Security' }).click();
  await page
    .getByRole('button', { name: 'Access Tokens', exact: true })
    .click();
  await page
    .getByRole('button', { name: 'action-button-generate-token' })
    .click();
  await page.getByRole('textbox', { name: 'text-field-name' }).fill(tokenName);
  await page.getByRole('button', { name: 'Submit', exact: true }).click();
  await page.getByText('Tokens are only shown once').waitFor();

  // The generated token is displayed to the user
  await expect(
    page.getByTestId('generated-api-token').getByText(/^inv-/)
  ).toBeVisible();

  await page
    .getByTestId('generated-api-token')
    .locator('.mantine-CloseButton-root')
    .click();

  await page.getByText('Token generated').waitFor();

  const tokenCell = page.getByRole('cell', { name: tokenName });
  await tokenCell.waitFor();

  // The user can also revoke the newly minted token
  const revocationReason = `revoked-${tokenName}`;

  await clickOnRowMenu(tokenCell);
  await page.getByRole('menuitem', { name: 'Revoke' }).click();

  const revokeDialog = page.getByRole('dialog', { name: 'Revoke Token' });
  await revokeDialog
    .getByRole('textbox', { name: 'Revocation Reason' })
    .fill(revocationReason);
  await revokeDialog.getByRole('button', { name: 'Revoke' }).click();
  await revokeDialog.waitFor({ state: 'hidden' });

  await page.getByText('The token has been successfully revoked').waitFor();

  // The table refreshes to show the token as revoked
  const tokenRow = await getRowFromCell(tokenCell);
  await tokenRow.getByRole('cell', { name: revocationReason }).waitFor();

  // A revoked token cannot be revoked again (no row actions are available)
  await expect(tokenRow.getByLabel(/row-action-menu-/i)).toHaveCount(0);
});
