import type { Locator, Page } from '@playwright/test';
import { TOTP } from 'otpauth';
import { createApi } from './api.js';
import { expect, test } from './baseFixtures.js';
import {
  apiUrl,
  engineeruser,
  logoutUrl,
  mfauser,
  noaccessuser
} from './defaults.js';
import { navigate, openDetailAction, reauthenticate } from './helpers.js';
import { doLogin } from './login.js';

const stripQueryAndHash = (url: string): string => {
  try {
    const parsed = new URL(url);
    return `${parsed.origin}${parsed.pathname}`;
  } catch {
    return url.split('?')[0].split('#')[0];
  }
};

const isScriptOrStyle = (resourceType: string): boolean => {
  return resourceType === 'script' || resourceType === 'stylesheet';
};

const isCriticalBundle = (url: string): boolean => {
  if (!/\.(js|css)$/i.test(url)) {
    return false;
  }

  if (/\.map$/i.test(url)) {
    return false;
  }

  if (/(@vite\/client|hot-update)/i.test(url)) {
    return false;
  }

  return /\/(assets|static)\//i.test(url);
};

const loginAndMeasure = async (page: Page): Promise<number> => {
  await navigate(page, logoutUrl, { waitUntil: 'load' });
  await page.waitForURL('**/web/login');

  await page.getByLabel('login-username').fill(noaccessuser.username);
  await page.getByLabel('login-password').fill(noaccessuser.testcred);

  const start = Date.now();
  await page.getByRole('button', { name: 'Log In' }).click();

  await page.getByRole('tab', { name: 'Dashboard' }).waitFor();
  await page.getByRole('button', { name: 'navigation-menu' }).waitFor();
  await page.waitForURL(/\/web(\/home)?/);
  await page.waitForLoadState('networkidle');

  // Ensure dashboard has completely loaded
  await page.getByText('No Widgets Selected').waitFor();
  await page.getByRole('button', { name: 'Norman Nothington' }).waitFor();
  await page.waitForLoadState('networkidle');

  return Date.now() - start;
};

/**
 * Test various types of login failure
 */
test('Login - Failures', async ({ page }) => {
  const loginWithError = async ({
    msg,
    reload = true
  }: {
    msg?: string;
    reload?: boolean;
  }) => {
    await page.getByRole('button', { name: 'Log In' }).click();
    await page.getByText('Login failed', { exact: true }).waitFor();
    await page.getByText('Check your input and try again').first().waitFor();

    if (msg) {
      await page.getByText(msg).waitFor();
    }

    if (reload) {
      await page.reload();
    }
  };

  // Navigate to the 'login' page
  await navigate(page, logoutUrl);
  await expect(page).toHaveTitle(/^InvenTree.*$/);
  await page.waitForURL('**/web/login');

  // Attempt login with invalid credentials
  await page.getByLabel('login-username').fill('invalid user');
  await page.getByLabel('login-password').fill('invalid password');

  await loginWithError({
    msg: 'The username and/or password you specified are not correct'
  });

  // Attempt login with valid (but disabled) user
  await page.getByLabel('login-username').fill('ian');
  await page.getByLabel('login-password').fill('inactive');

  await loginWithError({});

  // Attempt login with no username
  await page.getByLabel('login-username').fill('');
  await page.getByLabel('login-password').fill('hunter2');

  await loginWithError({});

  // Attempt login with no password
  await page.getByLabel('login-username').fill('ian');
  await page.getByLabel('login-password').fill('');

  await loginWithError({});

  let tooManyAttempts = false;

  // Attempt login with incorrect password, multiple attempts
  for (let i = 0; i < 10; i++) {
    await page.getByLabel('login-username').fill('reader');
    await page.getByLabel('login-password').fill('readonlyx');
    await loginWithError({ reload: false });

    const text = await page.getByText('Too many failed login attempts', {
      exact: false
    });

    if (
      await expect(text)
        .toBeVisible({ timeout: 100 })
        .then(() => true)
        .catch(() => false)
    ) {
      tooManyAttempts = true;
      break;
    }

    await page.reload();
  }

  if (!tooManyAttempts) {
    await expect(tooManyAttempts).toEqual(true);
  }
});

// Check that page load times do not exceed thresholds for cold/warm/hot login scenarios
test('Login - Cold vs Warm vs Hot Load', async ({ page }) => {
  // Ensure a fresh state for the cold login measurement.
  await page.context().clearCookies();
  await navigate(page, logoutUrl, { waitUntil: 'load' });
  await page.waitForURL('**/web/login');
  await page.evaluate(() => {
    localStorage.clear();
    sessionStorage.clear();
  });

  // Page load threshold values
  // Note: Vite server in dev mode is significantly slower than production build
  const COLD_MS_THRESHOLD: number = 5000;
  const WARM_MS_THRESHOLD: number = 4000;
  const HOT_MS_THRESHOLD: number = 3500;

  const coldMs = await loginAndMeasure(page);

  // Take the best of multiple "warm" samples, to reduce noise from shared CI runners
  // (a single slow sample is not indicative of a real performance regression)
  const warmSamples: number[] = [];

  for (let ii = 0; ii < 3; ii++) {
    warmSamples.push(await loginAndMeasure(page));
  }

  const warmMs = Math.min(...warmSamples);

  console.log('Cold MS:', coldMs, 'Warm MS:', warmMs, warmSamples);
  expect(coldMs).toBeLessThan(COLD_MS_THRESHOLD);
  expect(warmMs).toBeLessThan(WARM_MS_THRESHOLD);

  // Perform a "hot" reload of the dashboard page, which should be faster than the warm login.
  const start = Date.now();
  await page.reload();
  // Ensure dashboard has completely loaded
  await page.getByText('No Widgets Selected').waitFor();
  await page.getByRole('button', { name: 'Norman Nothington' }).waitFor();
  await page.waitForLoadState('networkidle');

  const hotMs = Date.now() - start;

  console.log('Hot MS:', hotMs);
  expect(hotMs).toBeLessThan(HOT_MS_THRESHOLD);
});

// Check for JS/CSS request failures and duplicate critical bundles during login boot
test('Login - JS/CSS Boot Checks', async ({ page }) => {
  const failedResources: string[] = [];
  const criticalResourceCounts = new Map<string, number>();

  page.on('requestfailed', (request) => {
    if (!isScriptOrStyle(request.resourceType())) {
      return;
    }

    failedResources.push(
      `${request.resourceType()} ${request.url()} (${request.failure()?.errorText ?? 'request failed'})`
    );
  });

  page.on('requestfinished', async (request) => {
    if (!isScriptOrStyle(request.resourceType())) {
      return;
    }

    const response = await request.response();

    if (!response) {
      return;
    }

    const status = response.status();

    if (status >= 400) {
      failedResources.push(
        `${request.resourceType()} ${request.url()} (HTTP ${status})`
      );
    }

    const normalizedUrl = stripQueryAndHash(request.url());

    if (isCriticalBundle(normalizedUrl)) {
      const count = criticalResourceCounts.get(normalizedUrl) ?? 0;
      criticalResourceCounts.set(normalizedUrl, count + 1);
    }
  });

  await loginAndMeasure(page);

  const duplicateCriticalBundles = [...criticalResourceCounts.entries()]
    .filter(([, count]) => count > 1)
    .map(([url, count]) => `${url} x${count}`);

  expect(
    failedResources,
    `JS/CSS failures during login boot:\n${failedResources.join('\n')}`
  ).toEqual([]);
  expect(
    duplicateCriticalBundles,
    `Duplicate critical bundles during login boot:\n${duplicateCriticalBundles.join('\n')}`
  ).toEqual([]);
});

// Check page redirect after login
test('Login - Redirect on Login', async ({ page }) => {
  await navigate(page, logoutUrl, { waitUntil: 'load' });
  await page.waitForURL('**/web/login');

  await navigate(page, 'settings/user/account', { waitUntil: 'load' });
  await page.waitForURL('**/web/login');

  await page.getByLabel('login-username').fill(engineeruser.username);
  await page.getByLabel('login-password').fill(engineeruser.testcred);
  await page.getByRole('button', { name: 'Log In' }).click();

  await page.waitForURL('**/web/settings/user/account');
  await page.getByRole('button', { name: 'action-menu-account' }).waitFor();
  await page.getByRole('button', { name: 'Robert Shuruncle' }).waitFor();
});

// Test that login session persists across page reload
test('Login - Session Persistence', async ({ page }) => {
  await doLogin(page, {
    user: engineeruser
  });

  await page.getByText('Use the menu to add widgets').waitFor();
  await page.reload();
  await page.getByRole('button', { name: 'navigation-menu' }).waitFor();

  // Once we logout, the user session has been invalidated
  await navigate(page, logoutUrl, { waitUntil: 'load' });
  await page.waitForURL('**/web/login');

  await page.goBack();
  await page.waitForURL('**/web/login');
  await page.getByLabel('login-username').waitFor();
});

// Test login session with forced network errors
test('Login - Network Errors & Retry', async ({ page }) => {
  await navigate(page, logoutUrl, { waitUntil: 'load' });
  await page.waitForURL('**/web/login');

  await page.getByLabel('login-username').fill(engineeruser.username);
  await page.getByLabel('login-password').fill(engineeruser.testcred);

  const loginEndpoint = /auth\/login/;

  await page.route(loginEndpoint, (route) => {
    route.fulfill({
      status: 500,
      contentType: 'application/json',
      body: JSON.stringify({ detail: 'Simulated server failure' })
    });
  });

  const loginButton = page.getByRole('button', { name: 'Log In' });
  await loginButton.click();

  await page.getByText('Login failed (500)').waitFor();
  await page.getByText('Simulated server failure').waitFor();
  await expect(loginButton).toBeEnabled();

  await page.unroute(loginEndpoint);
  await loginButton.click();
  await page.getByRole('button', { name: 'navigation-menu' }).waitFor();

  await navigate(page, logoutUrl, { waitUntil: 'load' });
  await page.waitForURL('**/web/login');
  await page.getByLabel('login-username').fill(noaccessuser.username);
  await page.getByLabel('login-password').fill(noaccessuser.testcred);

  await page.route(loginEndpoint, (route) => {
    route.abort('internetdisconnected');
  });

  await loginButton.click();
  await page.getByText('Login failed').first().waitFor();
  await page.getByText('No response from server.').waitFor();
  await expect(loginButton).toBeEnabled();
  await page.getByLabel('login-username').waitFor();

  await page.unroute(loginEndpoint);
  await loginButton.click();
  await page.getByRole('button', { name: 'navigation-menu' }).waitFor();
});

// Check for exposed tokens or cookies after login, and ensure session cookie is secure
test('Login - Security Regression Checks', async ({ page }) => {
  await doLogin(page, {
    user: noaccessuser
  });

  const url = page.url();

  expect(url).not.toMatch(/[?&](token|access_token|refresh_token|jwt|auth)=/i);

  const storageData = await page.evaluate(() => {
    return {
      localStorageEntries: Object.entries(localStorage),
      sessionStorageEntries: Object.entries(sessionStorage)
    };
  });

  const suspiciousStorageEntries = [
    ...storageData.localStorageEntries,
    ...storageData.sessionStorageEntries
  ].filter(([key, value]) => {
    const combined = `${key} ${value}`;

    return (
      /(access_token|refresh_token|jwt|bearer)/i.test(combined) ||
      /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(value)
    );
  });

  expect(suspiciousStorageEntries).toEqual([]);

  const cookies = await page.context().cookies();
  const sessionCookie = cookies.find((cookie) => cookie.name === 'sessionid');

  expect(sessionCookie).toBeDefined();
  expect(sessionCookie?.httpOnly).toBeTruthy();
  expect(['Lax', 'None', 'Strict']).toContain(sessionCookie?.sameSite ?? 'Lax');
});

// Check keyboard navigation of the login screen
test('Login - Keyboard Focus', async ({ page }) => {
  await navigate(page, logoutUrl, { waitUntil: 'load' });
  await page.waitForURL('**/web/login');

  const username = page.getByLabel('login-username');
  const password = page.getByLabel('login-password');

  await expect(username).toBeVisible();
  await expect(password).toBeVisible();

  await username.focus();
  await page.keyboard.type(noaccessuser.username);
  await page.keyboard.press('Tab');
  await expect(password).toBeFocused();
  await page.keyboard.type(noaccessuser.testcred);
  await page.keyboard.press('Enter');

  await page.getByRole('button', { name: 'navigation-menu' }).waitFor();

  await navigate(page, logoutUrl, { waitUntil: 'load' });
  await page.waitForURL('**/web/login');
  await page.getByRole('button', { name: 'Log In' }).click();
  await expect(page.getByLabel('login-username')).toBeFocused();
});

test('Login - Change Password', async ({ page }) => {
  await doLogin(page, {
    user: noaccessuser
  });

  // Navigate to the 'change password' page
  await navigate(page, 'settings/user/account', { waitUntil: 'networkidle' });

  await page.waitForTimeout(1000);
  await openDetailAction(page, 'account', 'change-password');

  // First attempt with some errors
  await page.getByLabel('password', { exact: true }).fill('youshallnotpass');
  await page.getByLabel('input-password-1').fill('12345');
  await page.getByLabel('input-password-2').fill('54321');
  await page.getByRole('button', { name: 'Confirm' }).click();
  await page.getByText('The two password fields didn’t match').waitFor();

  await page.getByLabel('input-password-2').clear();
  await page.getByLabel('input-password-2').fill('12345');
  await page.getByRole('button', { name: 'Confirm' }).click();

  await page.getByText('This password is too short').waitFor();
  await page.getByText('This password is entirely numeric').waitFor();

  await page.waitForTimeout(250);

  await page.getByLabel('password', { exact: true }).clear();
  await page.getByLabel('input-password-1').clear();
  await page.getByLabel('input-password-2').clear();

  await page.getByLabel('password', { exact: true }).fill('youshallnotpass');
  await page.getByLabel('input-password-1').fill('youshallnotpass');
  await page.getByLabel('input-password-2').fill('youshallnotpass');

  await page.getByRole('button', { name: 'Confirm' }).click();

  await page.getByText('Password Changed').waitFor();
  await page.getByText('The password was set successfully').waitFor();
});

/**
 * Wait (if required) until there is enough time left in the current TOTP period.
 *
 * The server does not allow any clock tolerance (MFA_TOTP_TOLERANCE = 0),
 * so a code generated near the end of a period may have expired by the time
 * the server validates it (especially on a slow CI runner).
 *
 * @param minRemaining - Minimum number of seconds which must remain in the period
 */
async function waitForFreshTotpPeriod(
  page: Page,
  minRemaining = 10,
  period = 30
) {
  const remaining = period - (Math.floor(Date.now() / 1000) % period);

  if (remaining < minRemaining) {
    await page.waitForTimeout((remaining + 1) * 1000);
  }
}

// Tests for assigning MFA tokens to users
test('Login - MFA - TOTP', async ({ page }) => {
  await doLogin(page, {
    user: noaccessuser
  });

  await navigate(page, 'settings/user/security', { waitUntil: 'networkidle' });

  // Expand the MFA section
  await page
    .getByRole('button', {
      name: 'Multi-Factor Authentication',
      exact: true
    })
    .click();
  await page.getByRole('button', { name: 'add-factor-totp' }).click();

  await expect(
    page.getByRole('img', { name: 'QR Code' }).locator('path')
  ).toHaveCount(1);

  // Ensure the user starts without any codes
  await page
    .getByText(
      'No multi-factor authentication methods are registered for this account'
    )
    .waitFor();

  // Try to submit with an empty code
  await page.getByRole('textbox', { name: 'text-input-otp-code' }).fill('');
  await page.getByRole('button', { name: 'Submit', exact: true }).click();

  await page.getByText('This field is required.').waitFor();

  // Try to submit with an invalid secret
  await page
    .getByRole('textbox', { name: 'text-input-otp-code' })
    .fill('ABCDEF');
  await page.getByRole('button', { name: 'Submit', exact: true }).click();

  await page.getByText('Incorrect code.').waitFor();

  // Submit a valid code
  const secret = await page
    .getByLabel('otp-secret', { exact: true })
    .innerText();

  // Construct a TOTP code based on the secret
  const totp = new TOTP({
    secret: secret,
    digits: 6,
    period: 30
  });

  // Avoid generating a code which expires before the server validates it
  await waitForFreshTotpPeriod(page);
  const token = totp.generate();

  await page.getByRole('textbox', { name: 'text-input-otp-code' }).fill(token);
  await page.getByRole('button', { name: 'Submit', exact: true }).click();

  // re-authentication; needs a new login
  const submitButton = page.getByRole('button', {
    name: 'Submit',
    exact: true
  });
  if (await reauthenticate(page, noaccessuser.testcred ?? '', 5000)) {
    await submitButton.click();
  }

  await page.getByText('Authenticator app registered successfully').waitFor();

  // View recovery codes
  await page.getByRole('button', { name: 'view-recovery-codes' }).click();
  await reauthenticate(page, noaccessuser.testcred ?? '');
  await page.getByText('Each recovery code can be used once').waitFor();
  await page.getByRole('button', { name: 'Close' }).click();

  // Remove TOTP token
  await page.getByRole('button', { name: 'remove-totp' }).click();
  await page.getByRole('button', { name: 'Remove', exact: true }).click();
  await reauthenticate(page, noaccessuser.testcred ?? '');

  await page.getByText('TOTP token removed successfully').waitFor();

  // And, once again there should be no configured tokens
  await page
    .getByText(
      'No multi-factor authentication methods are registered for this account'
    )
    .waitFor();
});

/**
 * Submit a TOTP code for the demo MFA user.
 *
 * Codes are single-use per period (server side), and the same user may be
 * authenticating from another browser project concurrently.
 * So, if a code is rejected, wait for the next period and try again.
 *
 * @param codeInput - The input field for the TOTP code
 * @param submitButton - The button which submits the code
 * @param successLocator - Visible once the code has been accepted
 */
async function submitTotpCode(
  page: Page,
  codeInput: Locator,
  submitButton: Locator,
  successLocator: Locator
) {
  const totp = new TOTP({
    secret: mfauser.totpSecret,
    digits: 6,
    period: 30
  });

  let lastToken = '';

  for (let attempt = 0; attempt < 3; attempt++) {
    while (totp.generate() == lastToken) {
      await page.waitForTimeout(1000);
    }

    lastToken = totp.generate();

    await codeInput.fill(lastToken);
    await submitButton.click();

    const accepted = await successLocator
      .waitFor({ timeout: 5000 })
      .then(() => true)
      .catch(() => false);

    if (accepted) {
      return;
    }
  }

  throw new Error('TOTP code was not accepted');
}

/**
 * Log in as the demo MFA user (password + TOTP)
 */
async function doMfaLogin(page: Page) {
  await page.context().clearCookies();
  await navigate(page, logoutUrl, { waitUntil: 'load' });
  await page.waitForURL('**/web/login');

  await page.getByLabel('login-username').fill(mfauser.username);
  await page.getByLabel('login-password').fill(mfauser.testcred);
  await page.getByRole('button', { name: 'Log In' }).click();

  await page.waitForURL('**/web/mfa');

  await submitTotpCode(
    page,
    page.getByRole('textbox', { name: 'Authentication Code' }),
    page.getByRole('button', { name: 'Log in' }),
    page.getByRole('button', { name: 'navigation-menu' })
  );
}

// Test login for a user with a pre-configured TOTP authenticator
test('Login - MFA - TOTP Login', async ({ page }) => {
  await page.context().clearCookies();
  await navigate(page, logoutUrl, { waitUntil: 'load' });
  await page.waitForURL('**/web/login');

  await page.getByLabel('login-username').fill(mfauser.username);
  await page.getByLabel('login-password').fill(mfauser.testcred);
  await page.getByRole('button', { name: 'Log In' }).click();

  // User should be redirected to the MFA page
  await page.waitForURL('**/web/mfa');
  await page.getByText('Multi-Factor Authentication').waitFor();

  const codeInput = page.getByRole('textbox', { name: 'Authentication Code' });
  await codeInput.waitFor();

  // Enter an incorrect code
  await codeInput.fill('ABCDEF');
  await page.getByRole('button', { name: 'Log in' }).click();
  await page.getByText('Incorrect code.').waitFor();

  // We should still be on the MFA page
  await expect(page).toHaveURL(/\/web\/mfa/);

  await submitTotpCode(
    page,
    codeInput,
    page.getByRole('button', { name: 'Log in' }),
    page.getByRole('button', { name: 'navigation-menu' })
  );

  await page.getByRole('tab', { name: 'Dashboard' }).waitFor();
  await page.getByRole('button', { name: 'navigation-menu' }).waitFor();
  await page.waitForURL(/\/web(\/home)?/);
});

/*
 * Regression test: a deep link visited while logged out must survive the MFA
 * step of a password login, and not fall back to the home page.
 */
test('Login - MFA - Redirect on Login', async ({ page }) => {
  await page.context().clearCookies();
  await navigate(page, logoutUrl, { waitUntil: 'load' });
  await page.waitForURL('**/web/login');

  // Query parameters are part of the redirect target, and must be kept too
  await navigate(page, 'settings/user/account?mfa-redirect=1', {
    waitUntil: 'load'
  });
  await page.waitForURL('**/web/login');

  await page.getByLabel('login-username').fill(mfauser.username);
  await page.getByLabel('login-password').fill(mfauser.testcred);
  await page.getByRole('button', { name: 'Log In' }).click();

  await page.waitForURL('**/web/mfa');

  await submitTotpCode(
    page,
    page.getByRole('textbox', { name: 'Authentication Code' }),
    page.getByRole('button', { name: 'Log in' }),
    page.getByRole('button', { name: 'navigation-menu' })
  );

  await page.waitForURL(/\/web\/settings\/user\/account\?mfa-redirect=1$/);
  await page.getByRole('button', { name: 'action-menu-account' }).waitFor();
});

/*
 * Logging in via URL parameters must hand an MFA user to the MFA page,
 * and a failed attempt must return to the login form.
 */
test('Login - MFA - URL Parameter Login', async ({ page }) => {
  await page.context().clearCookies();
  await navigate(page, logoutUrl, { waitUntil: 'load' });
  await page.waitForURL('**/web/login');

  const params = new URLSearchParams({
    login: mfauser.username,
    password: mfauser.testcred
  });
  await navigate(page, `login?${params}`, { waitUntil: 'load' });
  await page.waitForURL('**/web/mfa');

  const codeInput = page.getByRole('textbox', { name: 'Authentication Code' });
  await codeInput.waitFor();

  // Stays on the MFA page, rather than being bounced elsewhere
  await page.waitForLoadState('networkidle');
  await expect(page).toHaveURL(/\/web\/mfa/);

  await submitTotpCode(
    page,
    codeInput,
    page.getByRole('button', { name: 'Log in' }),
    page.getByRole('button', { name: 'navigation-menu' })
  );
  await page.waitForURL(/\/web(\/home)?$/);

  // A failed attempt shows the login form again
  await page.context().clearCookies();
  await navigate(page, logoutUrl, { waitUntil: 'load' });
  await page.waitForURL('**/web/login');

  const badParams = new URLSearchParams({
    login: mfauser.username,
    password: 'not-the-password'
  });
  await navigate(page, `login?${badParams}`, { waitUntil: 'load' });
  await page.getByLabel('login-username').waitFor();
  await expect(page).toHaveURL(/\/web\/login/);
});

/*
 * Regression test: the default login pages provided by django-admin and DRF
 * only check the password, so they must not be able to log in an MFA user.
 *
 * Requests are sent directly to the backend server, sharing the browser session.
 */
test('Login - MFA - Default Login Pages', async ({ page }) => {
  const credentials = {
    username: mfauser.username,
    password: mfauser.testcred
  };

  // The admin URL is configurable, and only reported to staff users
  const api = await createApi({});
  const adminUrl = (await (await api.get('')).json()).django_admin;
  await api.dispose();
  expect(adminUrl).toBeTruthy();

  // The login pages are only reachable with an existing session
  await doLogin(page, { user: noaccessuser });

  const currentUser = async () => {
    const response = await page.request.get(new URL('user/me/', apiUrl).href);
    expect(response.status()).toBe(200);
    return (await response.json()).username;
  };

  expect(await currentUser()).toBe(noaccessuser.username);

  for (const path of ['/auth/login/', `/${adminUrl}/login/`]) {
    const url = new URL(path, apiUrl).href;

    // A valid CSRF token is required, or the login is rejected regardless
    const cookies = await page.context().cookies(apiUrl);
    const csrf = cookies.find((cookie) => cookie.name === 'csrftoken')?.value;
    expect(csrf).toBeTruthy();

    const login = await page.request.post(url, {
      form: credentials,
      headers: { 'X-CSRFToken': csrf ?? '' },
      maxRedirects: 0
    });

    // The session must not have been switched to the MFA user
    expect(await currentUser(), path).toBe(noaccessuser.username);

    // The credentials must not be processed at all
    // Note: The admin login form rejects non-staff users with a 200 response
    expect(login.status(), path).toBe(302);

    // The password-only login form is not available
    const form = await page.request.get(url, { maxRedirects: 0 });
    expect(form.status(), path).toBe(302);
    expect(form.headers().location, path).toBe('/web');
  }

  // The same credentials are valid, but the regular login requires MFA
  await navigate(page, logoutUrl, { waitUntil: 'load' });
  await page.waitForURL('**/web/login');
  await page.getByLabel('login-username').fill(credentials.username);
  await page.getByLabel('login-password').fill(credentials.password);
  await page.getByRole('button', { name: 'Log In' }).click();
  await page.waitForURL('**/web/mfa');

  const codeInput = page.getByRole('textbox', { name: 'Authentication Code' });
  await codeInput.waitFor();

  // The password alone does not log the user in
  const pending = await page.request.get(new URL('user/me/', apiUrl).href);
  expect(pending.status()).toBe(401);

  // The login is only completed once the MFA code is provided
  await submitTotpCode(
    page,
    codeInput,
    page.getByRole('button', { name: 'Log in' }),
    page.getByRole('button', { name: 'navigation-menu' })
  );

  expect(await currentUser()).toBe(mfauser.username);
});

/*
 * Regression test: MFA users must re-authenticate to generate an API token,
 * once their session is older than the reauthentication timeout.
 *
 * The server-side timeout (5 minutes) is too long to wait for here,
 * so the first token request is answered with the "reauthentication_required"
 * response which the server returns for an aged session.
 * The reauthentication itself, and the final token request, hit the real server.
 * The server-side check is covered by the backend unit tests.
 */
test('Login - MFA - Token Reauthentication', async ({ page }) => {
  await doMfaLogin(page);

  // Intercept the first token request only
  let intercepted = 0;

  await page.route('**/api/user/me/token/**', async (route) => {
    const request = route.request();

    if (request.method() !== 'GET' || intercepted > 0) {
      return route.fallback();
    }

    intercepted += 1;

    await route.fulfill({
      status: 401,
      contentType: 'application/json',
      headers: {
        'access-control-allow-origin': request.headers()['origin'] ?? '*',
        'access-control-allow-credentials': 'true'
      },
      body: JSON.stringify({
        id: 'reauthentication_required',
        detail: 'Reauthentication is required to generate a token',
        data: {
          flows: [
            { id: 'reauthenticate' },
            { id: 'mfa_reauthenticate', types: ['totp', 'recovery_codes'] }
          ]
        }
      })
    });
  });

  await navigate(page, 'settings/user/security', { waitUntil: 'networkidle' });
  await page
    .getByRole('button', { name: 'Access Tokens', exact: true })
    .click();
  await page
    .getByRole('button', { name: 'action-button-generate-token' })
    .click();

  const tokenForm = page.getByRole('dialog', { name: 'Generate Token' });
  const tokenName = `mfa-reauth-${Date.now()}`;

  await tokenForm
    .getByRole('textbox', { name: 'text-field-name' })
    .fill(tokenName);
  await tokenForm.getByRole('button', { name: 'Submit', exact: true }).click();

  // The form reports the error, and the TOTP reauthentication modal opens
  await tokenForm
    .getByText('Reauthentication is required to generate a token')
    .waitFor();

  const reauthModal = page.getByRole('dialog', { name: 'Reauthenticate' });
  await reauthModal
    .getByText('Reauthentication is required to continue')
    .waitFor();

  await submitTotpCode(
    page,
    reauthModal.getByRole('textbox', { name: 'Authentication Code' }),
    reauthModal.getByRole('button', { name: 'Submit', exact: true }),
    page.getByText('You have been reauthenticated successfully')
  );

  await reauthModal.waitFor({ state: 'hidden' });

  // The token form is still open - submit it again
  await tokenForm.getByRole('button', { name: 'Submit', exact: true }).click();

  await page.getByText('Tokens are only shown once').waitFor();
  expect(intercepted).toBe(1);

  // Close the token display, and check the new token is listed
  await page
    .getByTestId('generated-api-token')
    .locator('.mantine-CloseButton-root')
    .click();
  await page.getByRole('cell', { name: tokenName }).waitFor();
});

/**
 * Regression test: a user with an unverified email address who is forced to set up MFA
 * must be offered a way to verify their email (instead of a broken QR code page).
 *
 * Ref: https://github.com/inventree/InvenTree/issues/13238
 */
test('Login - MFA - Setup with unverified email', async ({ page }) => {
  await doLogin(page, { user: noaccessuser });

  const totpEndpoint = /auth\/v1\/account\/authenticators\/totp/;
  const emailEndpoint = /auth\/v1\/account\/email/;
  const unverified = `${noaccessuser.username}@example.org`;
  const verificationRequests: string[] = [];

  // Simulate allauth refusing MFA registration due to an unverified email
  await page.route(totpEndpoint, (route) =>
    route.fulfill({
      status: 409,
      contentType: 'application/json',
      body: JSON.stringify({
        status: 409,
        errors: [
          {
            code: 'unverified_email',
            message:
              'You cannot add an authenticator until you have verified your email address.'
          }
        ]
      })
    })
  );

  await page.route(emailEndpoint, (route) => {
    const request = route.request();

    if (request.method() === 'PUT') {
      verificationRequests.push(request.postDataJSON()?.email);
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ status: 200 })
      });
    }

    return route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        status: 200,
        data: [
          { email: 'verified@example.org', verified: true, primary: false },
          { email: unverified, verified: false, primary: true }
        ]
      })
    });
  });

  await navigate(page, 'mfa-setup');

  // The user is told why MFA setup is blocked, rather than shown an empty QR code
  await page.getByLabel('mfa-unverified-email').waitFor();
  await page.getByText('Email verification required').waitFor();
  await expect(page.getByLabel('otp-secret-container')).toHaveCount(0);

  // Request a verification email - only unverified addresses are sent one
  await page.getByRole('button', { name: 'mfa-send-verification' }).click();
  await page.getByText('Verification email sent').waitFor();
  expect(verificationRequests).toEqual([unverified]);

  // Once the email is verified, retrying shows the TOTP registration form
  await page.unroute(totpEndpoint);
  await page.route(totpEndpoint, (route) =>
    route.fulfill({
      status: 404,
      contentType: 'application/json',
      body: JSON.stringify({
        status: 404,
        meta: {
          secret: 'MOCKSECRET234567',
          totp_url: 'otpauth://totp/InvenTree?secret=MOCKSECRET234567'
        }
      })
    })
  );

  await page.getByRole('button', { name: 'mfa-retry-setup' }).click();
  await expect(page.getByLabel('otp-secret', { exact: true })).toHaveText(
    'MOCKSECRET234567'
  );
  await expect(page.getByLabel('mfa-unverified-email')).toHaveCount(0);
});

/**
 * Regression test: a user who already has TOTP registered, but whose session was not
 * verified with it, must not be shown an empty QR code on the MFA setup page.
 *
 * Ref: https://github.com/inventree/InvenTree/issues/13480
 */
test('Login - MFA - Setup when already registered', async ({ page }) => {
  await doLogin(page, { user: noaccessuser });

  // Simulate allauth reporting an existing TOTP authenticator
  await page.route(/auth\/v1\/account\/authenticators\/totp/, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        status: 200,
        data: { type: 'totp', created_at: 1700000000, last_used_at: null }
      })
    })
  );

  await navigate(page, 'mfa-setup');

  await page.getByLabel('mfa-already-registered').waitFor();
  await page
    .getByText('Multi-factor authentication is already set up')
    .waitFor();
  await expect(page.getByLabel('otp-secret-container')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Add TOTP' })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Log off' })).toBeVisible();
});
