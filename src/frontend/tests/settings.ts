import { type Page, type Route, expect } from 'playwright/test';

import { createApi } from './api';
import type { UserType } from './defaults';

/*
 * Set the value of a setting in the database
 *
 * Note: For 'user' settings, the setting is applied to the user
 * whose credentials are used for the API request (default = admin).
 * Pass the 'user' argument to modify the setting for a different user.
 */
export const setSettingState = async ({
  setting,
  value,
  type = 'global',
  plugin,
  user
}: {
  setting: string;
  value: any;
  type?: 'global' | 'user' | 'plugin';
  plugin?: string;
  user?: UserType;
}) => {
  const api = await createApi({
    username: user?.username,
    password: user?.testcred
  });
  const url =
    type === 'global'
      ? `settings/global/${setting}/`
      : type === 'user'
        ? `settings/user/${setting}/`
        : `plugins/${plugin}/settings/${setting}/`;
  const response = await api.patch(url, {
    data: {
      value: value
    }
  });

  expect(response.status()).toBe(200);
};

/*
 * Return whether a plugin is currently active
 */
export const getPluginState = async (plugin: string): Promise<boolean> => {
  const api = await createApi({});
  const response = await api.get(`plugins/${plugin}/`);

  expect(response.status()).toBe(200);
  return !!(await response.json()).active;
};

/*
 * Return the current value of a plugin setting
 */
export const getPluginSettingValue = async (
  plugin: string,
  setting: string
): Promise<any> => {
  const api = await createApi({});
  const response = await api.get(`plugins/${plugin}/settings/${setting}/`);

  expect(response.status()).toBe(200);
  return (await response.json()).value;
};

export const setPluginState = async ({
  plugin,
  state
}: {
  plugin: string;
  state: boolean;
}) => {
  const api = await createApi({});
  const response = await api.patch(`plugins/${plugin}/activate/`, {
    data: {
      active: state
    }
  });

  expect(response.status()).toBe(200);
};

/*
 * Override the value of a global setting for a single page, client-side only.
 *
 * Intercepts the global settings list request made by the frontend, so that
 * the database is not modified. This avoids interfering with tests running
 * concurrently in other workers, which share the same server.
 *
 * Takes effect on the next page load. Returns a function to remove the override.
 */
export const overrideGlobalSetting = async (
  page: Page,
  setting: string,
  value: any
): Promise<() => Promise<void>> => {
  const matcher = (url: URL) => url.pathname.endsWith('/api/settings/global/');

  const handler = async (route: Route) => {
    const response = await route.fetch();
    const settings: { key: string; value: unknown }[] = await response.json();

    await route.fulfill({
      response: response,
      json: settings.map((s) => (s.key == setting ? { ...s, value: value } : s))
    });
  };

  await page.route(matcher, handler);

  return async () => {
    await page.unroute(matcher, handler);
  };
};
