/**
 * Tests for error handling in the authentication and MFA flows.
 *
 * Server errors (and re-authentication requests) are simulated by
 * intercepting the relevant API requests.
 */

import type { Page, Route } from '@playwright/test';
import { expect, test } from './baseFixtures.js';
import { loginUrl } from './defaults.js';
import { navigate } from './helpers.js';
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

// Response body indicating that (password) re-authentication is required
const REAUTH_REQUIRED = {
  status: 401,
  data: { flows: [{ id: 'reauthenticate' }] },
  meta: { is_authenticated: true }
};

// Intercept requests to the provided endpoint (for the given HTTP method)
async function mockEndpoint(
  page: Page,
  url: RegExp,
  method: string,
  status: number,
  body: any
) {
  await page.unroute(url);
  await page.route(url, async (route) => {
    if (route.request().method() === method) {
      await fulfillJson(route, status, body);
    } else {
      await route.fallback();
    }
  });
}

const AUTHENTICATORS = /\/api\/auth\/v1\/account\/authenticators\/?$/;
const TOTP = /\/api\/auth\/v1\/account\/authenticators\/totp/;
const WEBAUTHN = /\/api\/auth\/v1\/account\/authenticators\/webauthn/;
const RECOVERY = /\/api\/auth\/v1\/account\/authenticators\/recovery-codes/;

// Close the re-authentication modal (if it is displayed)
async function closeReauthModal(page: Page) {
  const dialog = page.getByRole('dialog', { name: 'Reauthenticate' });
  await dialog.waitFor();
  await dialog.locator('.mantine-Modal-close').click();
  await expect(dialog).toHaveCount(0);
}

test('MFA Settings - Error Handling', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  const now = Math.floor(Date.now() / 1000);

  // The user has all three MFA methods registered
  await mockEndpoint(page, AUTHENTICATORS, 'GET', 200, {
    status: 200,
    data: [
      { type: 'totp', last_used_at: now, created_at: now },
      {
        type: 'recovery_codes',
        last_used_at: null,
        created_at: now,
        total_code_count: 10,
        unused_code_count: 10
      },
      {
        type: 'webauthn',
        id: 99,
        name: 'Master Key',
        last_used_at: null,
        created_at: now
      }
    ]
  });

  await navigate(page, 'settings/user/security', { waitUntil: 'networkidle' });
  await page
    .getByRole('button', { name: 'Multi-Factor Authentication' })
    .click();
  await page.getByRole('button', { name: 'remove-totp' }).waitFor();

  // Remove TOTP: re-authentication is required
  await mockEndpoint(page, TOTP, 'DELETE', 401, REAUTH_REQUIRED);
  await page.getByRole('button', { name: 'remove-totp' }).click();
  let dialog = page.getByRole('dialog', { name: 'Remove TOTP Token' });
  await dialog.getByRole('button', { name: 'Remove' }).click();
  await closeReauthModal(page);

  // Remove TOTP: server error
  await mockEndpoint(page, TOTP, 'DELETE', 400, {
    status: 400,
    errors: [{ message: 'TOTP cannot be removed' }]
  });
  await dialog.getByRole('button', { name: 'Remove' }).click();
  await dialog.getByText('TOTP cannot be removed').waitFor();

  await dialog.getByRole('button', { name: 'Cancel' }).click();

  // Remove WebAuthn credential: re-authentication is required
  await mockEndpoint(page, WEBAUTHN, 'DELETE', 401, REAUTH_REQUIRED);
  await page.getByRole('button', { name: 'remove-webauthn' }).click();
  dialog = page.getByRole('dialog', { name: 'Remove WebAuthn Credential' });
  await dialog.getByRole('button', { name: 'Remove' }).click();
  await closeReauthModal(page);
  await dialog.getByRole('button', { name: 'Cancel' }).click();

  // Remove WebAuthn credential: success
  await mockEndpoint(page, WEBAUTHN, 'DELETE', 200, { status: 200 });
  await page.getByRole('button', { name: 'remove-webauthn' }).click();
  await dialog.getByRole('button', { name: 'Remove' }).click();
  await page.getByText('WebAuthn credential removed successfully.').waitFor();

  // View recovery codes: server error
  await mockEndpoint(page, RECOVERY, 'POST', 500, {
    status: 500,
    errors: [{ message: 'Recovery codes unavailable' }]
  });
  await page.getByRole('button', { name: 'view-recovery-codes' }).click();
  dialog = page.getByRole('dialog').filter({ hasText: 'Recovery Codes' });
  await dialog.getByText('Recovery codes unavailable').waitFor();
  await dialog.getByRole('button', { name: 'Close' }).click();

  // View recovery codes: no unused codes
  await mockEndpoint(page, RECOVERY, 'POST', 200, {
    status: 200,
    data: { unused_codes: [] }
  });
  await page.getByRole('button', { name: 'view-recovery-codes' }).click();
  await page.getByText('There are no available recovery codes').waitFor();
  await page.getByRole('dialog').getByRole('button', { name: 'Close' }).click();

  // View recovery codes: re-authentication is required
  await mockEndpoint(page, RECOVERY, 'POST', 401, REAUTH_REQUIRED);
  await page.getByRole('button', { name: 'view-recovery-codes' }).click();
  await closeReauthModal(page);
});

test('MFA Settings - Registration Errors', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  // No MFA methods registered
  await mockEndpoint(page, AUTHENTICATORS, 'GET', 200, {
    status: 200,
    data: []
  });

  await navigate(page, 'settings/user/security', { waitUntil: 'networkidle' });
  await page
    .getByRole('button', { name: 'Multi-Factor Authentication' })
    .click();
  await page
    .getByText('No multi-factor tokens configured for this account')
    .waitFor();

  // TOTP registration: a token is already registered
  await mockEndpoint(page, TOTP, 'GET', 200, { status: 200, data: {} });
  await page.getByRole('button', { name: 'add-factor-totp' }).click();
  await page
    .getByText('A TOTP token is already registered for this account.')
    .waitFor();

  // TOTP registration: server error
  await mockEndpoint(page, TOTP, 'GET', 500, {
    status: 500,
    errors: [{ message: 'TOTP is broken' }]
  });
  await page.getByRole('button', { name: 'add-factor-totp' }).click();
  await page.getByText('Error Fetching TOTP Registration').waitFor();
  await page
    .getByRole('dialog', { name: 'Register TOTP Token' })
    .locator('.mantine-Modal-close')
    .click();

  // Errors without a message are described by their status code
  for (const [status, message] of [
    [400, '400 - Bad request'],
    [401, '401 - Unauthorized'],
    [403, '403 - Forbidden'],
    [405, '405 - Method not allowed'],
    [409, '409 - Conflict'],
    [500, '500 - Internal server error'],
    [418, '418 - Unknown error']
  ] as const) {
    await mockEndpoint(page, TOTP, 'GET', status, {});
    await page.getByRole('button', { name: 'add-factor-totp' }).click();
    await page.getByText(message).first().waitFor();
    await page
      .getByRole('dialog', { name: 'Register TOTP Token' })
      .locator('.mantine-Modal-close')
      .click();
  }

  // TOTP registration: submitting a code requires re-authentication
  await mockEndpoint(page, TOTP, 'GET', 404, {
    status: 404,
    meta: {
      secret: 'MOCKSECRET234567',
      totp_url: 'otpauth://totp/InvenTree?secret=MOCKSECRET234567'
    }
  });
  await page.route(TOTP, async (route) => {
    if (route.request().method() === 'POST') {
      await fulfillJson(route, 401, REAUTH_REQUIRED);
    } else {
      await route.fallback();
    }
  });
  await page.getByRole('button', { name: 'add-factor-totp' }).click();
  const totpDialog = page.getByRole('dialog', { name: 'Register TOTP Token' });
  await totpDialog.getByText('MOCKSECRET234567').first().waitFor();
  await totpDialog.getByRole('textbox').last().fill('123456');
  await totpDialog.getByRole('button', { name: 'Submit' }).click();
  await closeReauthModal(page);
  await totpDialog.locator('.mantine-Modal-close').click();

  // WebAuthn registration: server error
  await mockEndpoint(page, WEBAUTHN, 'GET', 500, {
    status: 500,
    errors: [{ message: 'WebAuthn is broken' }]
  });
  await page.getByRole('button', { name: 'add-factor-webauthn' }).click();
  await page.getByText('WebAuthn is broken').waitFor();

  // WebAuthn registration: re-authentication is required
  await mockEndpoint(page, WEBAUTHN, 'GET', 401, REAUTH_REQUIRED);
  await page.getByRole('button', { name: 'add-factor-webauthn' }).click();
  await closeReauthModal(page);
});

test('Login - Error Responses', async ({ page }) => {
  const LOGIN = /\/api\/auth\/v1\/auth\/login/;

  await navigate(page, loginUrl);
  await page.getByRole('textbox', { name: 'login-username' }).fill('nobody');
  await page.getByRole('textbox', { name: 'login-password' }).fill('nothing');

  const attempt = async (status: number, body: any, message: string) => {
    await mockEndpoint(page, LOGIN, 'POST', status, body);
    await page.getByRole('button', { name: 'Log in' }).click();
    await page.getByText(message).first().waitFor();
  };

  // Conflicting session
  await attempt(
    409,
    { status: 409 },
    'There was a conflicting session for this browser'
  );
  await page.waitForURL('**/login');
  await page.getByRole('textbox', { name: 'login-username' }).fill('nobody');
  await page.getByRole('textbox', { name: 'login-password' }).fill('nothing');

  // Error messages provided in different formats
  await attempt(
    400,
    { message: 'Message format error' },
    'Message format error'
  );
  await attempt(400, { error: 'Error format error' }, 'Error format error');
  await attempt(400, { detail: 'Detail format error' }, 'Detail format error');

  await page.unrouteAll();
});

test('Login - Email Login', async ({ page }) => {
  const SIMPLE_LOGIN = /\/api\/email\/generate\//;

  await navigate(page, loginUrl);
  await page.getByText('Send me an email').click();
  await page.getByPlaceholder('email@example.org').fill('someone@example.org');

  // Successful request
  await mockEndpoint(page, SIMPLE_LOGIN, 'POST', 200, { status: 'ok' });
  await page.getByRole('button', { name: 'Send Email' }).click();
  await page.getByText('Mail delivery successful').waitFor();

  // Failed request
  await mockEndpoint(page, SIMPLE_LOGIN, 'POST', 400, { status: 'error' });
  await page.getByRole('button', { name: 'Send Email' }).click();
  await page.getByText('Mail delivery failed').waitFor();

  await page.getByText('Use username and password').click();
  await page.getByRole('textbox', { name: 'login-username' }).waitFor();
});

test('Auth - Password Reset Errors', async ({ page }) => {
  const RESET = /\/api\/auth\/v1\/auth\/password\/reset/;

  // Reset fails with an error
  await mockEndpoint(page, RESET, 'POST', 400, {
    status: 400,
    errors: [{ message: 'Reset key expired' }]
  });
  await navigate(page, 'set-password?key=mock-key');
  await page.getByRole('textbox', { name: 'Password' }).fill('a-new-Passw0rd!');
  await page.getByRole('button', { name: 'Send Password' }).click();
  await page.getByText('Reset failed').waitFor();
  await page.getByText('Reset key expired').waitFor();

  // A 401 response indicates the password was set (but the user is not logged in)
  await mockEndpoint(page, RESET, 'POST', 401, { status: 401 });
  await page.getByRole('button', { name: 'Send Password' }).click();
  await page.getByText('Password set').waitFor();
  await page.waitForURL('**/login');

  // Request a password reset: server error
  await mockEndpoint(
    page,
    /\/api\/auth\/v1\/auth\/password\/request/,
    'POST',
    400,
    { status: 400 }
  );
  await navigate(page, 'reset-password');
  await page.getByPlaceholder('email@example.org').fill('nobody@example.org');
  await page.getByRole('button', { name: 'Send Email' }).click();
  await page.getByText('Reset failed').waitFor();
});
