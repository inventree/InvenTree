import { expect, test } from './baseFixtures';

import { adminuser } from './defaults.js';
import {
  clearTableFilters,
  clickOnRowMenu,
  loadTab,
  navigate,
  setTableChoiceFilter,
  tableSearch
} from './helpers.js';
import { doCachedLogin } from './login.js';
import { setPluginState, setSettingState } from './settings.js';

// Unit test for plugin settings
test('Plugins - Settings', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: adminuser
  });

  // Ensure that the SampleIntegration plugin is enabled
  await setPluginState({
    plugin: 'sample',
    state: true
  });

  // Navigate and select the plugin
  await navigate(page, 'settings/admin/plugin/');
  await clearTableFilters(page);
  await tableSearch(page, 'integration');
  await page.waitForTimeout(250);
  await page.waitForLoadState('networkidle');

  await page
    .getByRole('row', { name: 'SampleIntegrationPlugin' })
    .getByRole('paragraph')
    .click();
  await page.getByRole('button', { name: 'Plugin Information' }).click();
  await page
    .getByLabel('Plugin Detail -')
    .getByRole('button', { name: 'Plugin Settings' })
    .waitFor();

  // Edit numerical value
  await page.getByLabel('edit-setting-NUMERICAL_SETTING').click();
  const originalValue = await page
    .getByLabel('number-field-value')
    .inputValue();

  await page
    .getByLabel('number-field-value')
    .fill(originalValue == '999' ? '1000' : '999');
  await page.getByRole('button', { name: 'Submit' }).click();

  // Change it back
  await page.getByLabel('edit-setting-NUMERICAL_SETTING').click();
  await page.getByLabel('number-field-value').fill(originalValue);
  await page.getByRole('button', { name: 'Submit' }).click();

  // Protected settings should display an empty dialog, rather than the masked value
  await expect(page.getByLabel('edit-setting-PROTECTED_SETTING')).toHaveText(
    '***'
  );
  await page.getByLabel('edit-setting-PROTECTED_SETTING').click();
  await expect(page.getByLabel('text-field-value')).toHaveValue('');

  // An unmodified value cannot be submitted
  await expect(page.getByRole('button', { name: 'Submit' })).toBeDisabled();
  await page.getByLabel('text-field-value').fill('my-secret-value');
  await page.getByRole('button', { name: 'Submit' }).click();
  await page
    .getByText('Setting PROTECTED_SETTING updated successfully')
    .waitFor();

  // Select supplier
  await page.getByLabel('edit-setting-SELECT_COMPANY').click();
  await page.getByLabel('related-field-value').fill('mouser');
  await page.getByText('Mouser Electronics').click();
});

test('Plugins - User Settings', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  // Ensure that the SampleIntegration plugin is enabled
  await setPluginState({
    plugin: 'sample',
    state: true
  });

  // Navigate to user settings
  await navigate(page, 'settings/user/');
  await loadTab(page, 'Plugin Settings');

  // User settings for the "SampleIntegrationPlugin" should be visible
  await page.getByRole('button', { name: 'SampleIntegrationPlugin' }).click();

  await page.getByText('User Setting 1').waitFor();
  await page.getByText('User Setting 2').waitFor();
  await page.getByText('User Setting 3').waitFor();

  // Check for expected setting options
  // Note: the settings list may re-render (e.g. if the plugin registry reloads
  // due to concurrent tests), so retry until the edit modal is displayed
  const choiceField = page.getByLabel('choice-field-value');

  await expect(async () => {
    if (!(await choiceField.isVisible())) {
      await page
        .getByLabel('edit-setting-USER_SETTING_3')
        .click({ timeout: 5000 });
    }
    await expect(choiceField).toBeVisible({ timeout: 5000 });
  }).toPass({ timeout: 45000 });

  const val = await choiceField.inputValue();

  await page.getByLabel('choice-field-value').click();

  await page.getByRole('option', { name: 'Choice X' }).waitFor();
  await page.getByRole('option', { name: 'Choice Y' }).waitFor();
  await page.getByRole('option', { name: 'Choice Z' }).waitFor();

  // Change the value of USER_SETTING_3
  await page
    .getByRole('option', { name: val == 'Choice X' ? 'Choice Z' : 'Choice X' })
    .click();
  await page.getByRole('button', { name: 'Submit' }).click();

  await page.getByText('Setting USER_SETTING_3 updated successfully').waitFor();
});

// Test base plugin functionality
test('Plugins - Functionality', async ({ browser }) => {
  // Navigate and select the plugin
  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: 'settings/admin/plugin/'
  });

  // Filter plugins first
  await clearTableFilters(page);
  await setTableChoiceFilter(page, 'Sample', 'Yes');
  await setTableChoiceFilter(page, 'Builtin', 'No');

  // Activate the plugin
  const cell = await page.getByText('Sample API Caller', { exact: true });
  await clickOnRowMenu(cell);

  // Activate the plugin (unless already activated)
  if ((await page.getByRole('menuitem', { name: 'Deactivate' }).count()) == 0) {
    await page.getByRole('menuitem', { name: 'Activate' }).click();
    await page.getByRole('button', { name: 'Submit' }).click();
    await page.getByText('The plugin was activated').waitFor();
    await page.waitForTimeout(250);
  }

  // Deactivate the plugin again
  await clickOnRowMenu(cell);
  await page.getByRole('menuitem', { name: 'Deactivate' }).click();
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('The plugin was deactivated').waitFor();

  // Check for custom "mandatory" plugin
  await clearTableFilters(page);
  await setTableChoiceFilter(page, 'Mandatory', 'Yes');
  await setTableChoiceFilter(page, 'Sample', 'Yes');
  await setTableChoiceFilter(page, 'Builtin', 'No');

  await page.getByText('1 - 1 / 1').waitFor();
  await page
    .getByRole('cell', { name: 'SampleLocatePlugin' })
    .first()
    .waitFor();
});

test('Plugins - Panels', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: adminuser
  });

  // Ensure that UI plugins are enabled
  await setSettingState({
    setting: 'ENABLE_PLUGINS_INTERFACE',
    value: true
  });

  // Ensure that the SampleUI plugin is enabled
  await setPluginState({
    plugin: 'sampleui',
    state: true
  });

  // Navigate to the "part" page
  await navigate(page, 'part/69/');

  // Ensure basic part tab is available
  await loadTab(page, 'Part Details', true);

  // Allow time for the plugin panels to load (they are loaded asynchronously)
  await page.waitForLoadState('networkidle');

  // Check out each of the plugin panels
  await loadTab(page, 'Broken Panel');
  await page.getByText('Error Loading Plugin Content').waitFor();
  await loadTab(page, 'Dynamic Panel');
  await page.getByText('Instance ID: 69');
  await page
    .getByText('This panel has been dynamically rendered by the plugin system')
    .waitFor();

  await loadTab(page, 'Part Panel');
  await page.getByText('This content has been rendered by a custom plugin');

  // Launch an API form from the plugin, via the plugin context
  await page.getByRole('button', { name: 'Edit Part' }).click();
  await page.getByText('Edit Part from Plugin').waitFor();
  await page.getByRole('textbox', { name: 'text-field-name' }).waitFor();
  await expect(
    page.getByRole('textbox', { name: 'text-field-description' })
  ).not.toHaveValue('');
  await page.getByRole('button', { name: 'Cancel' }).click();
  await expect(page.getByText('Edit Part from Plugin')).toBeHidden();

  // Plugin panel which renders part data in the standard details layout
  await loadTab(page, 'Plugin Part Details');
  await page.getByText('Plugin Part Details').last().waitFor();
  await page.getByRole('cell', { name: 'In Stock' }).waitFor();
  await page.getByRole('cell', { name: 'Category' }).waitFor();

  // Disable the plugin, and ensure it is no longer visible
  await setPluginState({
    plugin: 'sampleui',
    state: false
  });
});

/**
 * Unit test for custom admin integration for plugins
 */
test('Plugins - Custom Admin', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: adminuser
  });

  // Ensure that the SampleUI plugin is enabled, and open the plugin drawer.
  // Note: other tests (running concurrently) may toggle this plugin,
  // which reloads the plugin registry - so retry if required
  await expect(async () => {
    await setPluginState({
      plugin: 'sampleui',
      state: true
    });

    await navigate(page, 'settings/admin/plugin/');
    await page.getByText('SampleUI').first().click({ timeout: 10000 });
  }).toPass({ timeout: 60000 });

  // Ensure that the custom admin elements are visible
  await page.getByRole('button', { name: 'Plugin Information' }).click();
  await page
    .getByLabel('Plugin Detail')
    .getByRole('button', { name: 'Plugin Settings' })
    .click();
  await page.getByRole('button', { name: 'Plugin Configuration' }).click();

  // Check for expected custom elements
  await page
    .getByRole('heading', { name: 'Custom Plugin Configuration Content' })
    .waitFor();
  await page.getByText('apple: banana').waitFor();
  await page.getByText('foo: bar').waitFor();
  await page.getByText('hello: world').waitFor();
});

test('Plugins - Table Actions', async ({ browser }) => {
  const page = await doCachedLogin(browser, { user: adminuser });

  await setSettingState({ setting: 'ENABLE_PLUGINS_INTERFACE', value: true });
  await setPluginState({ plugin: 'sampleui', state: true });

  const stockItemsResponse = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return (
      response.request().method() === 'GET' &&
      url.pathname === '/api/stock/' &&
      url.searchParams.has('limit')
    );
  });
  await navigate(page, 'stock/location/index/');
  await loadTab(page, 'Stock Items');
  // Selection checkbox labels identify row positions, not stock item IDs.
  const {
    results: [firstStockItem, secondStockItem]
  } = await (await stockItemsResponse).json();

  const table = page.getByLabel('Stock Items');
  const action = table.getByLabel('action-button-sample-stock-table-action');
  await expect(action).toBeDisabled();
  await expect(table.getByLabel('action-menu-printing-actions')).toBeVisible();

  await table.getByLabel('Select record 1', { exact: true }).click();
  await expect(action).toBeEnabled();

  const firstDialog = page.waitForEvent('dialog');
  await Promise.all([
    action.click(),
    firstDialog.then(async (dialog) => {
      expect(dialog.message()).toBe(
        `Selected stock item IDs: ${firstStockItem.pk}`
      );
      await dialog.accept();
    })
  ]);

  await table.getByLabel('Select record 2', { exact: true }).click();
  const secondDialog = page.waitForEvent('dialog');
  await Promise.all([
    action.click(),
    secondDialog.then(async (dialog) => {
      expect(dialog.message()).toBe(
        `Selected stock item IDs: ${firstStockItem.pk}, ${secondStockItem.pk}`
      );
      await dialog.accept();
    })
  ]);

  await setPluginState({ plugin: 'sampleui', state: false });
});

test('Plugins - Routes', async ({ browser }) => {
  const page = await doCachedLogin(browser, { user: adminuser });

  await setSettingState({ setting: 'ENABLE_PLUGINS_INTERFACE', value: true });
  await setPluginState({ plugin: 'sampleui', state: true });

  // Basic route, without parameters
  await navigate(page, 'plugin/sampleui/test/');
  await page.getByText('Sample Plugin Route').waitFor();

  // Route with a parameter, which is passed to the plugin via the context
  await navigate(page, 'plugin/sampleui/test/abc123/');
  await page.getByText('Sample Plugin Route').waitFor();
  await page.getByText('Arg 1: abc123.').waitFor();

  // Unknown plugin route
  await navigate(page, 'plugin/sampleui/does-not-exist/');
  await expect(page.getByText('Sample Plugin Route')).toHaveCount(0);

  await setPluginState({ plugin: 'sampleui', state: false });
});

test('Plugins - Table Actions Disabled', async ({ browser }) => {
  const page = await doCachedLogin(browser, { user: adminuser });

  await setSettingState({ setting: 'ENABLE_PLUGINS_INTERFACE', value: true });
  await setPluginState({ plugin: 'sampleui', state: true });

  try {
    await navigate(page, 'stock/location/index/');
    await loadTab(page, 'Stock Items');
    const stockUrl = page.url();
    const action = page
      .getByLabel('Stock Items')
      .getByLabel('action-button-sample-stock-table-action');
    await expect(action).toBeVisible();

    // Stay in the SPA so the table-action query remains cached.
    await page.getByRole('button', { name: 'navigation-menu' }).click();
    await page.getByRole('link', { name: 'Admin Center', exact: true }).click();
    await loadTab(page, 'Plugins', true);
    await page
      .getByRole('button', { name: 'Plugin Settings', exact: true })
      .click();

    const toggle = page.getByRole('switch', {
      name: 'toggle-setting-ENABLE_PLUGINS_INTERFACE'
    });
    await page
      .getByLabel('setting-ENABLE_PLUGINS_INTERFACE-wrapper')
      .locator('span')
      .nth(1)
      .click();
    await expect(toggle).not.toBeChecked();

    await page.getByRole('tab', { name: 'Stock', exact: true }).click();
    await loadTab(page, 'Stock Items');
    await expect(page).toHaveURL(stockUrl);
    await expect(action).toHaveCount(0);
  } finally {
    await setSettingState({ setting: 'ENABLE_PLUGINS_INTERFACE', value: true });
    await setPluginState({ plugin: 'sampleui', state: false });
  }
});

test('Plugins - Locate Item', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: adminuser
  });

  // Ensure that the sample location plugin is enabled
  await setPluginState({
    plugin: 'samplelocate',
    state: true
  });

  // Navigate to the "stock item" page
  await navigate(page, 'stock/item/287/');
  await page.waitForLoadState('networkidle');

  // "Locate" this item
  await page.getByLabel('action-button-locate-item').click();
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Item location requested').waitFor();

  // Show the location
  await page.getByLabel('breadcrumb-1-factory').click();

  await page.getByLabel('action-button-locate-item').click();
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Item location requested').waitFor();
});

/**
 * Perform a full run through of validating a UI plugin:
 *
 * - Activate the plugin
 * - Check that a custom panel is added
 * - Check that expected translated text is added
 * - Check that expected UI elements can be operated
 *
 * Note: This tests assumes that:
 *
 * - The inventree-plugin-creator tool has been installed
 * - The default plugin has been created, build and installed
 */
test('Plugins - Creator', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: adminuser
  });

  // Enable the plugin, and wait for its static files to be served.
  // The plugin is toggled off -> on each attempt, because the static file copy
  // can be lost if activation races a concurrent registry reload (triggered by
  // other tests toggling plugins in parallel). Re-activating an already active
  // plugin is a no-op, so without the toggle a retry could never recover.
  await expect(async () => {
    await setPluginState({
      plugin: 'my-custom-plugin',
      state: false
    });

    await setPluginState({
      plugin: 'my-custom-plugin',
      state: true
    });

    await expect
      .poll(
        async () =>
          (
            await page.request.get('/static/plugins/my-custom-plugin/Panel.js')
          ).status(),
        { timeout: 5000 }
      )
      .toBe(200);
  }).toPass({ timeout: 60000 });

  await expect(async () => {
    await navigate(page, 'part/106/details/');
    await loadTab(page, 'My Custom Plugin');

    // Check for correctly translated code
    await page
      .getByText('Translated text, provided by custom code!')
      .waitFor({ timeout: 2500 });
  }).toPass({ timeout: 60000 });

  // Check for incrementing counter value
  for (let i = 0; i < 5; i++) {
    await page.getByText(`Counter: ${i}`).waitFor();
    await page.getByRole('button', { name: 'Increment Counter' }).click();
  }

  // Edit part form
  await page.getByRole('button', { name: 'Edit Part' }).click();
  await page
    .getByText('This is a custom form launched from within a plugin!')
    .waitFor();
  await page
    .getByRole('textbox', { name: 'text-field-name' })
    .fill('New part name');
  await page.getByRole('button', { name: 'Cancel' }).click();

  // View a custom table
  await page.getByRole('button', { name: 'Custom Table Example' }).click();
  await tableSearch(page, 'red');
  await page.waitForLoadState('networkidle');
  await page.getByRole('cell', { name: 'Red Square Table' }).first().waitFor();
});
// Ensure that the sample full run plugin is enabled
