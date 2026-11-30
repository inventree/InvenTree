import { expect } from 'playwright/test';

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
