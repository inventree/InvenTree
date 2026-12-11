/**
 * Tests for error handling in API forms.
 *
 * Server responses are simulated by intercepting the form submission,
 * to check that each type of error response is presented to the user.
 */

import type { Page, Route } from '@playwright/test';
import { createApi } from './api.js';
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

// Respond to the next POST request to the given URL with the given status and body
async function mockPost(page: Page, url: RegExp, status: number, body: any) {
  await page.unroute(url);
  await page.route(url, async (route) => {
    if (route.request().method() === 'POST') {
      await fulfillJson(route, status, body);
    } else {
      await route.fallback();
    }
  });
}

const LOCATION_LIST = /\/api\/stock\/location\/(\?.*)?$/;

test('Forms - Error Responses', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'stock/location/index/' });

  await page
    .getByRole('button', { name: 'action-button-add-stock-location' })
    .click();

  const dialog = page.getByRole('dialog');
  const name = dialog.getByRole('textbox', { name: 'text-field-name' });
  await name.fill('Mocked Location');

  const submit = async () => {
    await dialog.getByRole('button', { name: 'Submit' }).click();
  };

  // Field errors, non-field errors and ignored metadata in one response
  await mockPost(page, LOCATION_LIST, 400, {
    name: ['Name is not valid', 'Name is too short'],
    description: 'Description is not valid',
    non_field_errors: ['A general error'],
    detail: 'Some detail message',
    unknown_key: ['This key is not a form field'],
    parent: { nested: ['A nested error'] }
  });
  await submit();
  await dialog.getByText('Name is not valid, Name is too short').waitFor();
  await dialog.getByText('Description is not valid').waitFor();
  await dialog.getByText('A general error').waitFor();
  await dialog.getByText('Some detail message').waitFor();
  await dialog.getByText('A nested error').waitFor();
  await expect(dialog.getByText('This key is not a form field')).toHaveCount(0);

  // An array of error messages
  await mockPost(page, LOCATION_LIST, 400, ['First error', 42, 'Second error']);
  await submit();
  await dialog.getByText('First error').waitFor();
  await dialog.getByText('Second error').waitFor();

  // A plain string error
  await mockPost(page, LOCATION_LIST, 400, 'A plain string error');
  await submit();
  await dialog.getByText('A plain string error').waitFor();

  // No usable error information
  await mockPost(page, LOCATION_LIST, 400, 12345);
  await submit();
  await dialog
    .getByText('An unknown error occurred. Refer to the browser console')
    .waitFor();

  // Item locked by another process
  await mockPost(page, LOCATION_LIST, 409, {});
  await submit();
  await dialog
    .getByText('This item is being updated by another process')
    .waitFor();

  // Internal server error, with additional information
  await mockPost(page, LOCATION_LIST, 500, {
    error: 'Database exploded',
    detail: 'Please try again later'
  });
  await submit();
  await dialog.getByText('Database exploded').waitFor();
  await dialog.getByText('Please try again later').waitFor();
  await page.getByText('Server returned status 500').first().waitFor();

  // Unauthorized (no reauthentication handler for this form)
  await mockPost(page, LOCATION_LIST, 401, { detail: 'Not allowed' });
  await submit();
  await page.getByText('Server returned status 401').first().waitFor();

  // Unexpected error status
  await mockPost(page, LOCATION_LIST, 418, {});
  await submit();
  await page.getByText('Server returned status 418').first().waitFor();

  // Unexpected success status
  await mockPost(page, LOCATION_LIST, 202, {});
  await submit();
  await page.getByText('Server returned status 202').first().waitFor();

  // Network failure (no response)
  await page.unroute(LOCATION_LIST);
  await page.route(LOCATION_LIST, async (route) => {
    if (route.request().method() === 'POST') {
      await route.abort('timedout');
    } else {
      await route.fallback();
    }
  });
  await submit();
  await page.getByText('The request timed out').first().waitFor();

  await page.unrouteAll();
  await dialog.getByRole('button', { name: 'Cancel' }).click();
});

test('Forms - Table Field Errors', async ({ browser }) => {
  // Find a stock item which is in stock (and can be transferred)
  const api = await createApi({});
  const items = await (
    await api.get('stock/', { params: { in_stock: true, limit: 1 } })
  ).json();
  await api.dispose();

  const page = await doCachedLogin(browser, {
    url: `stock/item/${items.results[0].pk}/details`
  });

  // Open the "transfer stock" form, which contains a table field
  await page.waitForLoadState('networkidle');
  await page
    .getByRole('button', { name: 'action-menu-stock-operations' })
    .click();
  await page
    .getByRole('menuitem', {
      name: 'action-menu-stock-operations-transfer-stock'
    })
    .click();

  const dialog = page.getByRole('dialog');
  await dialog.getByRole('textbox', { name: 'tree-field-location' }).waitFor();

  const TRANSFER = /\/api\/stock\/transfer\//;

  // Per-row errors returned as an array
  await mockPost(page, TRANSFER, 400, {
    items: [{ quantity: ['Quantity is not valid'], pk: 'Item is not valid' }],
    location: ['Location is required']
  });
  await dialog.getByRole('button', { name: 'Submit' }).click();
  await dialog.getByText('Quantity is not valid').first().waitFor();
  await dialog.getByText('Item is not valid').first().waitFor();
  await dialog.getByText('Location is required').first().waitFor();

  // Per-row errors returned as an object (keyed by row), and row-level errors
  await mockPost(page, TRANSFER, 400, {
    items: {
      0: {
        quantity: 'Quantity too large',
        extra: { detail: 'Nested row error' }
      }
    },
    notes: 'Notes error'
  });
  await dialog.getByRole('button', { name: 'Submit' }).click();
  await dialog.getByText('Quantity too large').first().waitFor();
  await dialog.getByText('Nested row error').first().waitFor();

  await mockPost(page, TRANSFER, 400, { items: ['A row level error'] });
  await dialog.getByRole('button', { name: 'Submit' }).click();
  await dialog.getByText('A row level error').first().waitFor();

  await page.unrouteAll();
  await dialog.getByRole('button', { name: 'Cancel' }).click();
});

test('Forms - Keyboard Submission', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'stock/location/index/' });

  // Intercept submission, so that no data is created
  let submissions = 0;
  await page.route(LOCATION_LIST, async (route) => {
    if (route.request().method() === 'POST') {
      submissions += 1;
      await fulfillJson(route, 400, { name: [`Submission ${submissions}`] });
    } else {
      await route.fallback();
    }
  });

  await page
    .getByRole('button', { name: 'action-button-add-stock-location' })
    .click();
  const name = page.getByRole('textbox', { name: 'text-field-name' });
  await name.fill('Keyboard Location');

  // Pressing "Enter" in a field submits the form
  await name.press('Enter');
  await page.getByText('Submission 1').waitFor();

  // Ctrl+Enter also submits the form
  await name.press('Control+Enter');
  await page.getByText('Submission 2').waitFor();

  await page.unrouteAll();
  await page.getByRole('button', { name: 'Cancel' }).click();
});
