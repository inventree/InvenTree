import { request } from '@playwright/test';

import { createApi } from './api';
import { expect, test } from './baseFixtures';
import { adminuser } from './defaults';
import { clickOnRowMenuItem, tableSearch } from './helpers';
import { doCachedLogin } from './login';
import { setPluginState, setSettingState } from './settings';

const PLUGIN = 'webhook-sample';

/*
 * Enable webhooks and the sample plugin, and return the 'token' endpoint
 */
const getTokenEndpoint = async () => {
  await setSettingState({ setting: 'ENABLE_PLUGINS_WEBHOOK', value: true });
  await setPluginState({ plugin: PLUGIN, state: true });

  const api = await createApi({});

  let endpoint: any = null;

  // Endpoints are created once the plugin registry has reloaded
  await expect
    .poll(
      async () => {
        const response = await api.get('webhooks/endpoints/', {
          params: { plugin: PLUGIN, key: 'token' }
        });
        const data = await response.json();
        endpoint = data[0] ?? null;
        return endpoint?.declared ?? false;
      },
      { timeout: 30000 }
    )
    .toBe(true);

  return { api, endpoint };
};

test('Webhooks - Admin Center', async ({ browser }) => {
  const { api, endpoint } = await getTokenEndpoint();

  // Send a message which the sample plugin fails to process
  const secrets = await (
    await api.post(`webhooks/endpoints/${endpoint.pk}/reveal-secret/`)
  ).json();

  const sender = await request.newContext();
  const run = Date.now();

  const sent = await sender.post(endpoint.url, {
    data: { action: 'fail', run: run },
    headers: { Authorization: `Bearer ${secrets.secrets[0]}` }
  });

  expect(sent.status()).toBe(200);
  await sender.dispose();

  // Wait for the message to be processed (and fail)
  let message: any = null;

  await expect
    .poll(
      async () => {
        const response = await api.get('webhooks/messages/', {
          params: { endpoint: endpoint.pk, status: 'failed' }
        });

        for (const item of await response.json()) {
          const detail = await (
            await api.get(`webhooks/messages/${item.pk}/`)
          ).json();

          if (detail.body?.run === run) {
            message = detail;
            return true;
          }
        }

        return false;
      },
      { timeout: 30000 }
    )
    .toBe(true);

  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: 'settings/admin/webhooks'
  });

  // The endpoint is listed, with its URL
  await page.getByRole('button', { name: 'Webhook Endpoints' }).waitFor();
  await page.getByText(endpoint.url).first().waitFor();

  // Reveal the secret of the endpoint
  await clickOnRowMenuItem(
    page,
    page.getByRole('cell', { name: endpoint.url }),
    'Reveal Secret'
  );

  await expect(page.getByTestId('webhook-secrets')).toContainText(
    secrets.secrets[0]
  );
  await page.keyboard.press('Escape');

  // The failed message is listed, and can be replayed
  await page.getByRole('button', { name: 'Webhook Messages' }).click();

  const errorCell = page
    .getByRole('cell', { name: 'Processing failed on request' })
    .first();
  await errorCell.waitFor();

  // Open the message detail
  await errorCell.click();
  await page
    .getByRole('dialog')
    .getByText('Webhook Message', { exact: true })
    .waitFor();
  await page.keyboard.press('Escape');

  // Replay the newest failed message (messages are listed newest first)
  await clickOnRowMenuItem(page, errorCell, 'Replay');
  await page.getByText('Message queued').waitFor();

  await expect
    .poll(
      async () => {
        const response = await api.get(`webhooks/messages/${message.pk}/`);
        return (await response.json()).attempts;
      },
      { timeout: 30000 }
    )
    .toBeGreaterThan(message.attempts);

  // Settings are shown
  await page.getByRole('button', { name: 'Webhook Settings' }).click();
  await page.getByText('Enable webhook integration').first().waitFor();

  await api.dispose();
});

test('Webhooks - Plugin Detail', async ({ browser }) => {
  const { api, endpoint } = await getTokenEndpoint();
  await api.dispose();

  const page = await doCachedLogin(browser, {
    user: adminuser,
    url: 'settings/admin/plugin'
  });

  await tableSearch(page, 'webhook');
  await page.getByRole('cell', { name: 'WebhookSamplePlugin' }).click();

  await page.getByRole('button', { name: 'Webhooks' }).waitFor();
  await page.getByText(endpoint.url).first().waitFor();
});
