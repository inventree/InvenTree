import type { APIRequestContext } from '@playwright/test';

import {
  formatCurrencyValue,
  formatDecimal,
  setFormattingLocaleResolver
} from '../lib/functions/Formatting';
import { createApi } from './api';
import { expect, generateUUID, test } from './baseFixtures';
import { loadTab, navigate, showCalendarView } from './helpers';
import { doLogin } from './login';

test('Regional locale - number and currency formatting', () => {
  setFormattingLocaleResolver(() => 'en-NL');
  try {
    expect(formatDecimal(1234.5)).toBe('1.234,5');
    expect(
      formatCurrencyValue(1234.5, { currency: 'EUR', digits: 2, minDigits: 2 })
    ).toBe(
      new Intl.NumberFormat('en-NL', {
        style: 'currency',
        currency: 'EUR'
      }).format(1234.5)
    );
    expect(formatDecimal(1234.5, { locale: 'en-US' })).toBe('1,234.5');
  } finally {
    setFormattingLocaleResolver(() => navigator.language || 'en-US');
  }
});

test('Regional locale - profile, dates and calendar', async ({ page }) => {
  const admin = await createApi({});
  const username = `locale-${generateUUID().slice(0, 12)}`;
  const password = `Locale-${generateUUID()}`;
  let userId: number | undefined;
  let api: APIRequestContext | undefined;

  try {
    const created = await admin.post('user/', {
      data: {
        username,
        first_name: 'Locale',
        last_name: 'Test',
        email: `${username}@example.org`,
        is_staff: true,
        is_superuser: true
      }
    });
    expect(created.status(), await created.text()).toBe(201);
    const user = await created.json();
    userId = user.pk;
    expect(user.is_staff).toBe(true);
    expect(user.is_superuser).toBe(true);
    const credentials = await admin.put(`user/${userId}/set-password/`, {
      data: { password, override_warning: true }
    });
    expect(credentials.ok()).toBeTruthy();
    api = await createApi({ username, password });

    expect(
      (
        await api.patch('user/me/profile/', {
          data: { language: 'en', regional_locale: 'en-NL' }
        })
      ).ok()
    ).toBeTruthy();

    // Keep shared demo settings unchanged while exercising locale-based week starts.
    await page.route('**/api/settings/global/**', async (route) => {
      const response = await route.fetch();
      const data = await response.json();
      if (Array.isArray(data)) {
        for (const setting of data) {
          if (setting.key === 'WEEK_STARTS_ON') setting.value = 'locale';
        }
      }
      await route.fulfill({ response, json: data });
    });

    await doLogin(page, { username, password });
    await navigate(page, 'manufacturing/build-order/22/');
    await page
      .getByLabel('action-menu-build-order-actions', { exact: true })
      .click();
    await page.getByLabel('action-menu-build-order-actions-edit').click();
    const startDate = page.getByLabel('date-field-start_date');
    await expect(startDate).toHaveValue('2025-01-01');
    await page.getByRole('button', { name: 'Cancel', exact: true }).click();

    expect(
      (
        await api.patch('settings/user/DATE_DISPLAY_FORMAT/', {
          data: { value: 'locale' }
        })
      ).ok()
    ).toBeTruthy();
    await page.reload({ waitUntil: 'networkidle' });
    await page
      .getByLabel('action-menu-build-order-actions', { exact: true })
      .click();
    await page.getByLabel('action-menu-build-order-actions-edit').click();
    const regionalDate = (day: number) =>
      new Intl.DateTimeFormat('en-NL', {
        year: 'numeric',
        month: '2-digit',
        day: '2-digit'
      }).format(new Date(2025, 0, day));
    await expect(startDate).toHaveValue(regionalDate(1));

    // Inspect the form's canonical payload without modifying a shared build order.
    const build = await (await admin.get('build/22/')).json();
    await page.route('**/api/build/22/', async (route) => {
      if (route.request().method() === 'PATCH') {
        await route.fulfill({
          json: { ...build, ...route.request().postDataJSON() }
        });
      } else {
        await route.continue();
      }
    });
    await startDate.fill(regionalDate(2));
    await startDate.press('Tab');
    const submitted = page.waitForRequest(
      (request) =>
        request.url().endsWith('/api/build/22/') && request.method() === 'PATCH'
    );
    await page.getByRole('button', { name: 'Submit', exact: true }).click();
    expect((await submitted).postDataJSON().start_date).toBe('2025-01-02');
    await expect(page.getByRole('dialog')).toBeHidden();

    await navigate(page, 'purchasing/index/');
    await loadTab(page, 'Purchase Orders');
    await showCalendarView(page);
    await expect(page.locator('.fc-col-header-cell').first()).toHaveText('Mon');

    await navigate(page, 'settings/user/');
    await loadTab(page, 'Account');
    const editProfile = page.getByRole('button', {
      name: 'action-button-edit-profile-information',
      exact: true
    });
    await editProfile.click();
    const profileDialog = page.getByRole('dialog', {
      name: 'Edit Profile Information',
      exact: true
    });
    const locale = profileDialog.getByPlaceholder('en-NL');
    await locale.fill('de_DE');
    await profileDialog
      .getByRole('button', { name: 'Submit', exact: true })
      .click();
    await expect(profileDialog).toBeHidden();
    await expect(
      page.getByRole('row', { name: 'Regional Locale de-DE' })
    ).toBeVisible();
    await page.reload({ waitUntil: 'networkidle' });
    await expect(
      page.getByRole('row', { name: 'Regional Locale de-DE' })
    ).toBeVisible();
    expect((await (await api.get('user/me/')).json()).profile.language).toBe(
      'en'
    );

    await editProfile.click();
    await locale.fill('');
    await profileDialog
      .getByRole('button', { name: 'Submit', exact: true })
      .click();
    await expect(profileDialog).toBeHidden();
    await expect(
      page.getByRole('row', { name: 'Regional Locale System default' })
    ).toBeVisible();
    const profile = await (await api.get('user/me/profile/')).json();
    const server = await (await api.get('')).json();
    expect(profile.regional_locale_info.code).toBe(
      server.default_regional_locale
    );
  } finally {
    try {
      if (userId !== undefined) {
        const deleted = await admin.delete(`user/${userId}/`);
        expect(deleted.status(), await deleted.text()).toBe(204);
      }
    } finally {
      await api?.dispose();
      await admin.dispose();
    }
  }
});
