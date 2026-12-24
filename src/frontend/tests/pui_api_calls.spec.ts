import { createApi } from './api';
import { expect, test } from './baseFixtures';
import { adminuser, readeruser } from './defaults';
import { clearTableFilters, tableSearch } from './helpers';
import { doCachedLogin } from './login';

const PLUGIN = 'inventreecurrencyexchange';

/*
 * Make an API call with the builtin currency exchange plugin, and return its record.
 * The call is recorded whatever its outcome (e.g. if there is no network access).
 */
const recordCurrencyCall = async () => {
  const api = await createApi({});

  const before = await (
    await api.get('admin/api-calls/summary/', { params: { plugin: PLUGIN } })
  ).json();

  await api.post('currency/refresh/', { timeout: 30000 });

  let record: any = null;

  await expect
    .poll(
      async () => {
        const response = await api.get('admin/api-calls/', {
          params: { plugin: PLUGIN, limit: 1, ordering: '-created' }
        });
        const data = await response.json();
        record = data.results?.[0] ?? null;

        const summary = await (
          await api.get('admin/api-calls/summary/', {
            params: { plugin: PLUGIN }
          })
        ).json();

        return summary.total > before.total;
      },
      { timeout: 30000 }
    )
    .toBe(true);

  return { api, record };
};

test('API Calls - Admin Center', async ({ browser }) => {
  const { record } = await recordCurrencyCall();

  expect(record.url).toContain('frankfurter');

  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: 'settings/admin/api-calls'
  });

  await page
    .getByRole('button', { name: 'API Calls', exact: true })
    .first()
    .waitFor();
  await page.getByRole('button', { name: 'API Call Settings' }).waitFor();

  await clearTableFilters(page);
  await tableSearch(page, 'frankfurter');

  // Open the detail view of the most recent call
  await page.getByRole('cell', { name: PLUGIN }).first().click();

  // Detail view opens in a drawer (named by its title)
  const drawer = page.getByRole('dialog', { name: 'API Call', exact: true });
  await drawer.waitFor();
  await drawer.getByText('Request Headers').waitFor();
  await drawer.getByText('Response Content').waitFor();
  await expect(drawer.getByText(/api\.frankfurter\.app/).first()).toBeVisible();

  await drawer.getByText('Content-Type').first().waitFor();
  await page.keyboard.press('Escape');
  await expect(drawer).toBeHidden();

  // Settings are available from the panel
  await page.getByRole('button', { name: 'API Call Settings' }).click();
  await page.getByText('Record API Calls').waitFor();
  await page.getByText('API Call Error Threshold').waitFor();
});

test('API Calls - Plugin Drawer', async ({ browser }) => {
  await recordCurrencyCall();

  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: 'settings/admin/plugin/'
  });

  await clearTableFilters(page);
  await tableSearch(page, 'currency');

  await page.getByText('InvenTreeCurrencyExchange').first().click();

  await page.getByRole('button', { name: 'Plugin Information' }).click();

  const drawer = page.getByLabel('Plugin Detail');
  await drawer.getByRole('button', { name: 'API Calls' }).click();

  // Summary of recent calls
  await drawer.getByText('Calls (24 hours)').waitFor();
  await drawer.getByText('Last Success').waitFor();

  // Calls of this plugin only (no plugin column)
  await drawer
    .getByRole('cell', { name: 'GET', exact: true })
    .first()
    .waitFor();
});

test('API Calls - Permissions', async () => {
  // A user without the admin role can not view recorded calls
  const api = await createApi({
    username: readeruser.username,
    password: readeruser.testcred
  });

  const response = await api.get('admin/api-calls/');
  expect(response.status()).toBe(403);
});
