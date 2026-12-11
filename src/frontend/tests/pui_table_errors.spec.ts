/**
 * Tests for table behaviour with unexpected server responses,
 * and for the row context menu.
 */

import type { Route } from '@playwright/test';
import { expect, test } from './baseFixtures.js';
import { doCachedLogin } from './login.js';

// Fulfill a (cross-origin) API request with a JSON response
async function fulfillJson(route: Route, status: number, body: any) {
  const origin = route.request().headers()['origin'] ?? '*';
  await route.fulfill({
    status,
    contentType: 'application/json',
    headers: {
      'access-control-allow-origin': origin,
      'access-control-allow-credentials': 'true'
    },
    body: JSON.stringify(body)
  });
}

// Matches requests for the stock location list (but not detail views)
const LOCATION_LIST = /\/api\/stock\/location\/\?/;

test('Tables - Invalid Data', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  // The server returns data which is not a list
  await page.route(LOCATION_LIST, async (route) => {
    if (route.request().method() === 'GET') {
      await fulfillJson(route, 200, { count: 1, results: { pk: 1 } });
    } else {
      await route.fallback();
    }
  });

  await page.goto('/web/stock/location/index/sublocations');
  await page.getByText('Server returned incorrect data type').waitFor();
  await page.unrouteAll();
});

test('Tables - Load Error', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  // The server returns an error for every request
  await page.route(LOCATION_LIST, async (route) => {
    if (route.request().method() === 'GET') {
      await fulfillJson(route, 400, { detail: 'Table data unavailable' });
    } else {
      await route.fallback();
    }
  });

  await page.goto('/web/stock/location/index/sublocations');

  // The request is retried several times before the error is shown
  await page
    .getByText('Error loading table data')
    .first()
    .waitFor({ timeout: 20000 });
  await page.unrouteAll();
});

test('Tables - Context Menu', async ({ browser }) => {
  const page = await doCachedLogin(browser, {
    url: 'stock/location/index/sublocations'
  });

  const cell = page.getByRole('cell', { name: 'Factory', exact: true }).first();
  await cell.waitFor();

  // Open the context menu for a row, and navigate to the item
  // (retry, as the table may re-render and dismiss the menu while loading)
  const viewItem = page.getByRole('menuitem', { name: 'View Stock Location' });
  await expect(async () => {
    await cell.click({ button: 'right' });
    await expect(viewItem).toBeVisible({ timeout: 2000 });
  }).toPass({ timeout: 20000 });
  await viewItem.click();
  await expect(page).toHaveURL(/\/stock\/location\/\d+\//);
  await page.getByText('Factory', { exact: true }).first().waitFor();
});

test('Tables - Link Column', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  // Inject a variety of "link" values into the sales order list
  const links = [
    'https://example.com/order',
    'javascript:alert(1)',
    'not a valid url',
    '   '
  ];

  await page.route(/\/api\/order\/so\/\?/, async (route) => {
    if (route.request().method() !== 'GET') {
      return route.fallback();
    }
    const response = await route.fetch();
    const data = await response.json();
    data.results.forEach((record: any, idx: number) => {
      if (idx < links.length) {
        record.link = links[idx];
      }
    });
    await route.fulfill({ response, json: data });
  });

  await page.goto('/web/sales/index/salesorders');
  await page.getByLabel('table-select-columns').click();
  await page
    .locator('.mantine-Menu-dropdown')
    .getByText(/^link$/i)
    .click();
  await page.keyboard.press('Escape');

  // Only the valid (http/https) link is rendered as a link
  const anchor = page.locator('a[href="https://example.com/order"]');
  await anchor.waitFor();
  await expect(page.locator('a[href^="javascript:"]')).toHaveCount(0);

  // Unsafe or invalid values are rendered as plain text
  await page.getByRole('cell', { name: 'javascript:alert(1)' }).waitFor();
  await page.getByRole('cell', { name: 'not a valid url' }).waitFor();

  // Clicking the link opens it in a new window
  const popupPromise = page.waitForEvent('popup');
  await anchor.click();
  const popup = await popupPromise;
  expect(popup.url()).toContain('example.com/order');
  await popup.close();

  // Restore the column selection
  await page.getByLabel('table-select-columns').click();
  await page
    .locator('.mantine-Menu-dropdown')
    .getByText(/^link$/i)
    .click();
  await page.keyboard.press('Escape');
  await page.unrouteAll();
});
