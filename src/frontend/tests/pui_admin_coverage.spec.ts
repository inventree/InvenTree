/**
 * Additional tests for the "Admin Center" panels.
 *
 * Where the demo dataset does not contain suitable records (e.g. error
 * reports, emails, plugin configurations), the API responses are mocked.
 */

import type { Page, Route } from '@playwright/test';
import { createApi } from './api';
import { expect, generateUUID, test } from './baseFixtures';
import { adminuser } from './defaults';
import { clickOnRowMenu, navigate, tableSearch } from './helpers';
import { doCachedLogin } from './login';

// Fulfill a (cross-origin) API request with a JSON response
async function fulfillJson(route: Route, status: number, body?: any) {
  const origin = route.request().headers()['origin'] ?? '*';
  await route.fulfill({
    status,
    contentType: 'application/json',
    headers: {
      'access-control-allow-origin': origin,
      'access-control-allow-credentials': 'true'
    },
    body: body === undefined ? '' : JSON.stringify(body)
  });
}

/*
 * Mock a simple list / detail API endpoint, backed by the provided records.
 * - GET <endpoint>          => paginated list
 * - GET <endpoint><pk>/     => single record
 * - DELETE <endpoint><pk>/  => 204 (record removed from the list)
 */
async function mockListEndpoint(
  page: Page,
  endpoint: string,
  records: any[],
  pkField = 'pk'
) {
  const data = [...records];
  const pattern = new RegExp(`/api/${endpoint}([^/?]+/)?(\\?.*)?$`);

  await page.route(pattern, async (route) => {
    const request = route.request();
    const match = pattern.exec(request.url());
    const pk = match?.[1]?.replace('/', '');
    const method = request.method();

    if (!pk) {
      if (method === 'GET') {
        return fulfillJson(route, 200, {
          count: data.length,
          next: null,
          previous: null,
          results: data
        });
      }
      return route.fallback();
    }

    const idx = data.findIndex((r) => String(r[pkField]) === pk);

    // Requests for other (non-mocked) records are passed to the server
    if (idx < 0) {
      return route.fallback();
    }

    if (method === 'OPTIONS') {
      return fulfillJson(route, 200, {
        actions: { DELETE: {}, PUT: {}, POST: {} }
      });
    }

    if (method === 'GET') {
      return fulfillJson(route, 200, data[idx]);
    }

    if (method === 'DELETE') {
      data.splice(idx, 1);
      return fulfillJson(route, 204);
    }

    return route.fallback();
  });
}

// Dismiss any visible notifications (which may cover row action menus)
// Notifications may arrive late (e.g. a follow-up message), so keep closing
// them until none remain
const closeNotifications = async (page: Page) => {
  await expect(async () => {
    const buttons = await page
      .locator('.mantine-Notification-closeButton')
      .all();
    for (const button of buttons) {
      await button.click({ force: true, timeout: 1000 }).catch(() => {});
    }
    await expect(page.locator('.mantine-Notification-root')).toHaveCount(0, {
      timeout: 2000
    });
  }).toPass({ timeout: 20000 });
};

// Close the (currently open) detail drawer
const closeDrawer = async (page: Page) => {
  await page
    .getByRole('dialog')
    .getByRole('banner')
    .getByRole('button')
    .click();
  await expect(page.getByRole('dialog')).toHaveCount(0);
};

// Expand an accordion item (if it is not already expanded)
const openAccordion = async (page: Page, name: string) => {
  const control = page
    .locator('.mantine-Accordion-control', {
      has: page.getByText(name, { exact: true })
    })
    .first();
  await control.waitFor();
  if ((await control.getAttribute('aria-expanded')) !== 'true') {
    await control.click();
  }
};

// Error reports: detail drawer (with traceback) and row delete action
test('Admin Coverage - Error Reports', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: 'settings/admin/home'
  });

  await mockListEndpoint(page, 'error-report/', [
    {
      pk: 99901,
      when: '2026-01-01 10:00',
      path: '/api/pw/broken/',
      info: 'PW mocked error',
      data: 'Traceback (most recent call last):\nPWLineOne\nPWLineTwo'
    },
    {
      pk: 99902,
      when: '2026-01-02 11:00',
      path: '/api/pw/other/',
      info: 'PW second error',
      data: 'Single line'
    }
  ]);

  await navigate(page, 'settings/admin/errors');

  // Open the detail drawer for an error
  await page.getByRole('cell', { name: 'PW mocked error' }).click();
  await expect(page).toHaveURL(/errors\/99901/);
  await page.getByText('Error Details').waitFor();
  await page.getByText('PWLineOne').waitFor();
  await page.getByText('PWLineTwo').waitFor();
  await page.getByRole('rowheader', { name: 'Traceback' }).waitFor();
  await page.keyboard.press('Escape');

  // Delete the other error report via the row actions
  const cell = page.getByRole('cell', { name: 'PW second error' });
  await clickOnRowMenu(cell);
  await page.getByRole('menuitem', { name: 'Delete' }).click();
  await page.getByText('Are you sure you want to delete this error report?');
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  await page.getByText('Error report deleted').waitFor();
  await expect(cell).toHaveCount(0);
});

// Email messages: status badges, error hover card, direction, delete action
test('Admin Coverage - Email Messages', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: 'settings/admin/home'
  });

  const statuses = ['A', 'S', 'F', 'D', 'R', 'C', 'X'];
  await mockListEndpoint(
    page,
    'admin/email/',
    statuses.map((status, idx) => ({
      pk: `pw-email-${idx}`,
      subject: `PW subject ${status}`,
      to: 'someone@example.org',
      sender: 'inventree@example.org',
      status,
      error_message: status === 'F' ? 'PW delivery failure' : '',
      direction: idx % 2 ? 'incoming' : 'outgoing',
      timestamp: '2026-01-01T10:00:00'
    }))
  );

  await navigate(page, 'settings/admin/email');

  for (const badge of [
    'Announced',
    'Sent',
    'Failed',
    'Delivered',
    'Read',
    'Confirmed'
  ]) {
    await page.getByText(badge, { exact: true }).first().waitFor();
  }
  await page.getByRole('cell', { name: 'Incoming' }).first().waitFor();
  await page.getByRole('cell', { name: 'Outgoing' }).first().waitFor();

  // Hover over the error indicator for the failed email
  const failedRow = page.getByRole('row', { name: /PW subject F/ });
  await failedRow.locator('.mantine-ActionIcon-root').first().hover();
  await page.getByText('PW delivery failure').waitFor();

  // Delete an email
  const cell = page.getByRole('cell', { name: 'PW subject X' });
  await clickOnRowMenu(cell);
  await page.getByRole('menuitem', { name: 'Delete' }).click();
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  await page.getByText('Email deleted successfully').waitFor();
  await expect(cell).toHaveCount(0);

  // Send a test email (the real endpoint)
  await page.getByLabel('action-button-send-test-email').click();
  await page.getByLabel('text-field-email').fill('playwright@example.org');
  await page.getByRole('button', { name: 'Submit' }).click();
  await page.getByText('Email sent successfully').waitFor();
});

// Barcode scan history: detail drawer (context + response) and delete
test('Admin Coverage - Barcode Scan Detail', async ({ browser }) => {
  const barcode = `PW-SCAN-${generateUUID().slice(0, 8)}`;
  const api = await createApi({});

  // Scan a barcode with additional context data (stored in history)
  await api.post('barcode/', {
    data: { barcode, pw_context: 'context-value' }
  });

  try {
    const page = await doCachedLogin(browser, {
      user: adminuser,
      url: 'settings/admin/barcode-history'
    });

    await tableSearch(page, barcode);
    const cell = page.getByRole('cell', { name: barcode });
    await cell.click();

    // Detail drawer
    await page.getByText('Barcode Scan Details').waitFor();
    const drawer = page.getByRole('dialog');
    await drawer.getByText('Context', { exact: true }).waitFor();
    await drawer.getByText('pw_context').waitFor();
    await drawer.getByText('context-value').waitFor();
    await drawer.getByText('Response', { exact: true }).waitFor();
    await page.keyboard.press('Escape');

    // Delete the scan result
    await clickOnRowMenu(cell);
    await page.getByRole('menuitem', { name: 'Delete' }).click();
    await page.getByRole('button', { name: 'Delete', exact: true }).click();
    await expect(cell).toHaveCount(0);
  } finally {
    // Remove any leftover scan history entries
    const response = await api.get('barcode/history/', {
      params: { search: barcode }
    });
    const data = await response.json();
    for (const item of data.results ?? data) {
      await api.delete(`barcode/history/${item.pk}/`);
    }
    await api.dispose();
  }
});

// Identity management: SCIM errors, SAML application, OAuth applications
test('Admin Coverage - Identity Management', async ({ browser }) => {
  const suffix = generateUUID().slice(0, 8);
  const samlName = `pw-saml-${suffix}`;
  const oauthName = `pw-oauth-${suffix}`;
  const api = await createApi({});

  try {
    const page = await doCachedLogin(browser, {
      user: adminuser,
      url: 'settings/admin/identity'
    });

    // SCIM: simulate an enabled config, and server errors for each action
    await page.route(/\/api\/admin\/scim\/(\?.*)?$/, (route) =>
      fulfillJson(route, 200, {
        enabled: true,
        has_secret: true,
        secret_generated: '2026-01-01',
        last_used: null,
        base_url: 'http://localhost:8000/scim/v2/'
      })
    );
    await page.route(/\/api\/admin\/scim\/(generate|disable)\//, (route) =>
      fulfillJson(route, 400, { non_field_errors: ['PW mocked SCIM error'] })
    );
    await page.reload();

    await page.getByRole('button', { name: 'Rotate Secret' }).click();
    await page.getByText('Error generating SCIM secret').waitFor();
    await page.getByRole('button', { name: 'Disable SCIM' }).click();
    await page.getByText('Error disabling SCIM').waitFor();

    // SSO: create a SAML application, which displays the service URLs
    await openAccordion(page, 'Single Sign-On (SSO)');
    await page.getByRole('button', { name: 'Add SAML App' }).click();
    await page.getByLabel('text-field-name', { exact: true }).fill(samlName);
    await page.getByLabel('text-field-provider_id').fill(`urn:${samlName}`);
    await page.getByLabel('text-field-client_id').fill(`${samlName}-org`);
    await page
      .getByLabel(/text-field-.*entity_id/)
      .first()
      .fill('https://idp.example.org/');

    // Without IdP metadata, the server error (against 'settings') is displayed
    await page.getByRole('button', { name: 'Submit' }).click();
    await page.getByText('Provide an IdP metadata URL').waitFor();

    await page
      .getByLabel('text-field-idp.metadata_url')
      .fill('https://idp.example.org/metadata/');
    await page.getByRole('button', { name: 'Submit' }).click();
    await page.getByText('SAML Service URLs').waitFor();
    await page.getByText(`/accounts/saml/${samlName}-org/acs/`).waitFor();
    await page.keyboard.press('Escape');
    await expect(page.getByText('SAML Service URLs')).toHaveCount(0);

    // Delete the SAML application
    await closeNotifications(page);
    const samlCell = page.getByRole('cell', { name: samlName, exact: true });
    await clickOnRowMenu(samlCell);
    await page.getByRole('menuitem', { name: 'Delete' }).click();
    await page.getByRole('button', { name: 'Delete', exact: true }).click();
    await expect(samlCell).toHaveCount(0);

    // OAuth2: create an application, which displays the credentials
    await openAccordion(page, 'oAuth2 Provider');
    await page.getByLabel('action-button-add-oauth-application').click();
    await page.getByLabel('text-field-name', { exact: true }).fill(oauthName);
    await page.getByRole('button', { name: 'Submit' }).click();
    await page.getByText('OAuth application created').waitFor();
    await page.keyboard.press('Escape');

    // The builtin application is displayed with its redirect URIs
    await page
      .getByRole('cell', { name: 'InvenTree default client' })
      .waitFor();
    await page
      .getByRole('cell', { name: 'Yes', exact: true })
      .first()
      .waitFor();

    // Regenerate the client secret
    await closeNotifications(page);
    const oauthCell = page.getByRole('cell', { name: oauthName, exact: true });
    await oauthCell.waitFor();
    await clickOnRowMenu(oauthCell);
    await page.getByRole('menuitem', { name: 'Regenerate Secret' }).click();
    await page.getByText('OAuth application secret regenerated').waitFor();
    await page.getByText('OAuth secret rotated').waitFor();
    await page.keyboard.press('Escape');

    // Regenerating the secret fails
    await page.route(/\/api\/admin\/oauth2\/\d+\/regenerate\//, (route) =>
      fulfillJson(route, 400, { non_field_errors: ['PW mocked error'] })
    );
    await closeNotifications(page);
    await clickOnRowMenu(oauthCell);
    await page.getByRole('menuitem', { name: 'Regenerate Secret' }).click();
    await page.getByText('Error regenerating OAuth client secret').waitFor();

    // Delete the OAuth application
    await closeNotifications(page);
    await clickOnRowMenu(oauthCell);
    await page.getByRole('menuitem', { name: 'Delete' }).click();
    await page.getByRole('button', { name: 'Delete', exact: true }).click();
    await expect(oauthCell).toHaveCount(0);

    // Link to the system authentication settings
    await openAccordion(page, 'Single Sign-On (SSO)');
    await page.getByText('system settings', { exact: true }).click();
    await expect(page).toHaveURL(/settings\/system\/authentication/);
  } finally {
    // Cleanup any leftover applications
    const sso = await (await api.get('admin/sso/')).json();
    for (const app of sso.results ?? sso) {
      if (app.name === samlName) await api.delete(`admin/sso/${app.id}/`);
    }
    const oauth = await (await api.get('admin/oauth2/')).json();
    for (const app of oauth.results ?? oauth) {
      if (app.name === oauthName) await api.delete(`admin/oauth2/${app.id}/`);
    }
    await api.dispose();
  }
});

// Groups: row actions (edit drawer, profile link, delete) and missing group
test('Admin Coverage - Group Actions', async ({ browser }) => {
  const name = `pw-grp-${generateUUID().slice(0, 8)}`;
  const api = await createApi({});
  const group = await (
    await api.post('user/group/', { data: { name } })
  ).json();

  try {
    const page = await doCachedLogin(browser, {
      user: adminuser,
      url: 'settings/admin/user'
    });

    await openAccordion(page, 'Groups');
    const groups = page.getByRole('region', { name: 'Groups' });
    await groups.getByLabel('table-search-input').fill(name);
    const cell = groups.getByRole('cell', { name, exact: true });

    // Edit (opens the drawer) and rename the group
    await clickOnRowMenu(cell);
    await page.getByRole('menuitem', { name: 'Edit' }).click();
    await expect(page).toHaveURL(new RegExp(`group-${group.pk}`));
    await page.getByText('Group Details').waitFor();
    await page.getByLabel('text-field-name', { exact: true }).fill(`${name}x`);
    const patched = page.waitForResponse(
      (r) =>
        ['PATCH', 'PUT'].includes(r.request().method()) &&
        r.url().includes(`user/group/${group.pk}/`)
    );
    await page.getByRole('button', { name: 'Update' }).click();
    expect((await patched).ok()).toBeTruthy();
    await page.keyboard.press('Escape');

    const renamed = groups.getByRole('cell', { name: `${name}x`, exact: true });
    await groups.getByLabel('table-search-input').fill(`${name}x`);

    // Open the group profile page
    await clickOnRowMenu(renamed);
    await page.getByRole('menuitem', { name: 'Open Profile' }).click();
    await expect(page).toHaveURL(new RegExp(`group/${group.pk}`));

    // Delete the group
    await navigate(page, 'settings/admin/user');
    await openAccordion(page, 'Groups');
    await groups.getByLabel('table-search-input').fill(`${name}x`);
    await clickOnRowMenu(renamed);
    await page.getByRole('menuitem', { name: 'Delete' }).click();
    await page.getByRole('button', { name: 'Delete', exact: true }).click();
    await expect(renamed).toHaveCount(0);

    // A group which does not exist
    await navigate(page, 'settings/admin/user/group-99999/');
    await openAccordion(page, 'Groups');
    await page.getByText('Group with id 99999 not found').waitFor();
  } finally {
    await api.delete(`user/group/${group.pk}/`);
    await api.dispose();
  }
});

// Plugins: row actions for various plugin states, reload and install actions
test('Admin Coverage - Plugin Actions', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: 'settings/admin/home'
  });

  const plugin = (key: string, name: string, extra: any) => ({
    pk: key,
    key,
    name,
    package_name: null,
    active: false,
    meta: { description: `${name} description`, version: '1.0' },
    mixins: {},
    is_builtin: false,
    is_sample: false,
    is_installed: true,
    is_package: false,
    is_mandatory: false,
    ...extra
  });

  // Note: plugin keys contain '99999' so that requests for the
  // (non-existent) plugins are ignored by the console error check
  await mockListEndpoint(
    page,
    'plugins/',
    [
      plugin('pw-99999-missing', 'PW Missing Plugin', { is_installed: false }),
      plugin('pw-99999-active', 'PW Active Package', {
        active: true,
        is_package: true,
        package_name: 'inventree-pw-active'
      }),
      plugin('pw-99999-inactive', 'PW Inactive Package', {
        is_package: true,
        package_name: 'inventree-pw-inactive'
      })
    ],
    'key'
  );

  await page.route(/\/api\/plugins\/reload\//, (route) =>
    fulfillJson(route, 200, {})
  );

  await navigate(page, 'settings/admin/plugin');
  await page.getByText('PW Missing Plugin').waitFor();

  // Reload plugins (mocked)
  await page.getByLabel('action-button-reload-plugins').click();
  await page.getByText('Plugins reloaded').waitFor();

  // Install plugin form
  await page.getByLabel('action-button-install-plugin').click();
  await page.getByLabel('text-field-packagename').waitFor();
  await page.getByRole('button', { name: 'Cancel' }).click();

  // Update an active plugin package
  await clickOnRowMenu(page.getByRole('cell', { name: 'PW Active Package' }));
  await page.getByRole('menuitem', { name: 'Update' }).click();
  await expect(page.getByLabel('text-field-packagename')).toHaveValue(
    'inventree-pw-active'
  );
  await page.getByRole('button', { name: 'Cancel' }).click();

  // Uninstall an inactive plugin package
  await clickOnRowMenu(page.getByRole('cell', { name: 'PW Inactive Package' }));
  await page.getByRole('menuitem', { name: 'Uninstall' }).click();
  await page.getByRole('dialog', { name: 'Uninstall Plugin' }).waitFor();
  await page.keyboard.press('Escape');

  // Delete a plugin configuration (plugin not installed)
  const missing = page.getByRole('cell', { name: 'PW Missing Plugin' });
  await clickOnRowMenu(missing);
  await page.getByRole('menuitem', { name: 'Delete' }).click();
  await page.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(missing).toHaveCount(0);
});

// Report templates: create (with file upload), modify, edit, delete
test('Admin Coverage - Template Actions', async ({ browser }) => {
  const name = `pw-report-${generateUUID().slice(0, 8)}`;
  const api = await createApi({});

  try {
    const page = await doCachedLogin(browser, {
      user: adminuser,
      url: 'settings/admin/reports/99999/'
    });

    // Template which does not exist
    await page.getByText('Template not found').waitFor();
    await navigate(page, 'settings/admin/reports');

    // Create a new template
    await page.getByLabel('action-button-add-template').click();
    await page.locator('input[type="file"]').setInputFiles({
      name: `${name}.html`,
      mimeType: 'text/html',
      buffer: Buffer.from('<p>{{ part.name }}</p>')
    });
    await page.getByLabel('text-field-name', { exact: true }).fill(name);
    await page.getByLabel('text-field-description').fill('PW template');
    await page.getByLabel('choice-field-model_type').click();
    await page.getByRole('option', { name: 'Part', exact: true }).click();
    await page.getByRole('button', { name: 'Submit' }).click();

    // The editor drawer is opened for the new template
    await page.getByRole('heading', { name }).waitFor();
    await closeDrawer(page);

    await tableSearch(page, name);
    const cell = page.getByRole('cell', { name, exact: true });

    // Modify the template file (opens the drawer)
    await clickOnRowMenu(cell);
    await page.getByRole('menuitem', { name: 'Modify' }).click();
    await page.getByRole('heading', { name }).waitFor();
    await closeDrawer(page);

    // Edit the template details
    await clickOnRowMenu(cell);
    await page.getByRole('menuitem', { name: 'Edit' }).click();
    await page.getByLabel('text-field-description').fill('PW edited');
    await page.getByRole('button', { name: 'Submit' }).click();
    await page.getByRole('cell', { name: 'PW edited' }).waitFor();

    // Delete the template
    await clickOnRowMenu(cell);
    await page.getByRole('menuitem', { name: 'Delete' }).click();
    await page.getByRole('button', { name: 'Delete', exact: true }).click();
    await expect(cell).toHaveCount(0);
  } finally {
    const response = await api.get('report/template/', {
      params: { search: name }
    });
    const data = await response.json();
    for (const item of data.results ?? data) {
      await api.delete(`report/template/${item.pk}/`);
    }
    await api.dispose();
  }
});

// Selection lists: entry edit / delete actions, detail form, locked lists
test('Admin Coverage - Selection List Drawer', async ({ browser }) => {
  const name = `pw-list-${generateUUID().slice(0, 8)}`;
  const api = await createApi({});

  const list = await (
    await api.post('selection/', { data: { name, description: 'PW list' } })
  ).json();

  for (const value of ['alpha', 'beta']) {
    await api.post(`selection/${list.pk}/entry/`, {
      data: { list: list.pk, value, label: `PW ${value}` }
    });
  }

  try {
    const page = await doCachedLogin(browser, {
      user: adminuser,
      url: `settings/admin/selection-lists/${list.pk}/`
    });

    await page.getByText('Selection List Details').waitFor();
    const alpha = page.getByRole('cell', { name: 'PW alpha', exact: true });

    // Edit an entry
    await clickOnRowMenu(alpha);
    await page.getByRole('menuitem', { name: 'Edit' }).click();
    await page.getByLabel('text-field-label').fill('PW alpha edited');
    await page.getByRole('button', { name: 'Submit' }).click();
    await page.getByRole('cell', { name: 'PW alpha edited' }).waitFor();

    // Delete an entry
    const beta = page.getByRole('cell', { name: 'PW beta', exact: true });
    await clickOnRowMenu(beta);
    await page.getByRole('menuitem', { name: 'Delete' }).click();
    await page.getByRole('button', { name: 'Delete', exact: true }).click();
    await expect(beta).toHaveCount(0);

    // Edit the list details
    await page.getByLabel('text-field-description').fill('PW list edited');
    const patched = page.waitForResponse(
      (r) =>
        ['PATCH', 'PUT'].includes(r.request().method()) &&
        r.url().endsWith(`selection/${list.pk}/`)
    );
    await page.getByRole('button', { name: 'Update' }).click();
    expect((await patched).ok()).toBeTruthy();

    // Lock the list: no more actions are available
    await api.patch(`selection/${list.pk}/`, { data: { locked: true } });
    await page.reload();
    await page
      .getByText('This selection list is locked and cannot be edited.')
      .waitFor();
    await page.getByRole('cell', { name: 'PW alpha edited' }).waitFor();
    await expect(page.getByLabel('action-button-add-entry')).toHaveCount(0);
  } finally {
    await api.patch(`selection/${list.pk}/`, { data: { locked: false } });
    await api.delete(`selection/${list.pk}/`);
    await api.dispose();
  }
});

// Account security: email actions, SSO provider links, session information
test('Admin Coverage - Account Security', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: 'settings/user/security'
  });

  // Mocked email addresses: re-send works, removal fails
  await page.route(/\/api\/auth\/v1\/account\/email/, (route) => {
    switch (route.request().method()) {
      case 'GET':
        return fulfillJson(route, 200, {
          status: 200,
          data: [
            {
              email: 'pw-security@example.org',
              primary: false,
              verified: false
            }
          ]
        });
      case 'PUT':
        return fulfillJson(route, 200, { status: 200 });
      default:
        return fulfillJson(route, 400, {
          status: 400,
          errors: [{ message: 'PW mocked email error' }]
        });
    }
  });

  // Mocked SSO provider links
  await page.route(/\/api\/auth\/v1\/account\/providers/, (route) => {
    if (route.request().method() === 'DELETE') {
      return fulfillJson(route, 200, { status: 200, data: [] });
    }
    return fulfillJson(route, 200, {
      status: 200,
      data: [
        {
          uid: 'pw-uid',
          display: 'pw-display',
          provider: { id: 'mock', name: 'Mock SSO' }
        }
      ]
    });
  });

  // Enable SSO (client side only)
  await page.route(/\/api\/$/, async (route) => {
    const response = await route.fetch();
    const json = await response.json();
    json.settings = { ...json.settings, sso_enabled: true };
    await route.fulfill({ response, json });
  });

  await page.reload();

  // Email actions
  await page.getByText('pw-security@example.org').click();
  await page.getByRole('button', { name: 'Re-send Verification' }).click();
  await page.getByRole('button', { name: 'Remove', exact: true }).click();
  // The error message returned by the server is displayed
  await page.getByText('PW mocked email error').waitFor();
  await closeNotifications(page);

  // Adding an email address which the server rejects
  await page.getByLabel('email-address-input').fill('pw-rejected@example.org');
  await page.getByLabel('email-address-submit').click();
  await page.getByText('PW mocked email error').waitFor();

  // Remove the SSO provider link
  await openAccordion(page, 'Single Sign On');
  await page.getByText('Mock SSO: pw-display').click();
  const removeRequest = page.waitForRequest(
    (req) =>
      req.method() === 'DELETE' && req.url().includes('account/providers')
  );
  await page.getByRole('button', { name: 'Remove Provider Link' }).click();
  await removeRequest;

  // Refresh the session information
  await openAccordion(page, 'Session Information');
  await page.getByLabel('refresh-auth-context').click();
  await page.getByRole('cell', { name: 'password' }).first().waitFor();

  // Removing the provider link fails (error is ignored)
  await page.route(/\/api\/auth\/v1\/account\/providers/, (route) =>
    route.request().method() === 'DELETE'
      ? fulfillJson(route, 400, { status: 400, errors: [] })
      : route.fallback()
  );
  await page.getByText('Mock SSO: pw-display').click();
  const failedRequest = page.waitForResponse(
    (r) =>
      r.request().method() === 'DELETE' && r.url().includes('account/providers')
  );
  await page.getByRole('button', { name: 'Remove Provider Link' }).click();
  expect((await failedRequest).status()).toBe(400);

  // Loading the provider list fails: no linked providers are displayed
  await page.route(/\/api\/auth\/v1\/account\/providers/, (route) =>
    fulfillJson(route, 400, { status: 400, errors: [] })
  );
  await page.reload();
  await openAccordion(page, 'Single Sign On');
  await page
    .getByText('There are no providers connected to this account.')
    .waitFor();
});
