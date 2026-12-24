import { type FullConfig, chromium, request } from '@playwright/test';

import fs from 'node:fs';
import path from 'node:path';
import { createApi } from '../tests/api';
import {
  adminuser,
  allaccessuser,
  apiUrl,
  readeruser,
  stevenuser
} from '../tests/defaults';
import { doCachedLogin } from '../tests/login';

async function enableSampleUI() {
  const api = await createApi({});

  try {
    const setting = await api.patch(
      'settings/global/ENABLE_PLUGINS_INTERFACE/',
      {
        data: { value: true }
      }
    );

    if (!setting.ok()) {
      throw new Error(
        `Failed to enable ENABLE_PLUGINS_INTERFACE: ${setting.status()}`
      );
    }

    const plugin = await api.patch('plugins/sampleui/activate/', {
      data: { active: true }
    });

    if (!plugin.ok()) {
      throw new Error(`Failed to activate sampleui plugin: ${plugin.status()}`);
    }
  } finally {
    await api.dispose();
  }
}

async function globalSetup(config: FullConfig) {
  const authDir = path.resolve('./playwright/auth');

  if (fs.existsSync(authDir)) {
    // Clear out the cached authentication states
    fs.rm(path.resolve('./playwright/auth'), { recursive: true }, (err) => {
      if (err) {
        console.error('Failed to clear out cached authentication states:', err);
      } else {
        console.log('Removed cached authentication states');
      }
    });
  }

  const baseUrl = config.projects[0].use?.baseURL || 'http://localhost:5173';
  const apiContext = await request.newContext();

  let tries = 100;
  let success = false;

  // Wait for the web server to actually be started
  while (tries--) {
    // Perform GET request to the API URL
    const response = await apiContext
      .get(apiUrl, { timeout: 5000 })
      .catch(() => {});

    if (!!response && response?.ok() && response?.status() === 200) {
      success = true;
      break;
    }
    console.log(`... waiting for API to be available at ${apiUrl}`);
  }

  if (!success) {
    throw new Error(`Failed to connect to API at ${apiUrl} after 100 attempts`);
  }

  // Enable the plugin interface, and the SampleUI plugin, once for the whole run.
  // Tests run concurrently against a shared server, so individual tests must
  // not toggle this plugin (doing so breaks tests running in other workers).
  await enableSampleUI();

  // Perform login for each user (each in a separate browser instance)
  await doCachedLogin(await chromium.launch(), {
    user: adminuser,
    baseUrl: baseUrl
  });

  await doCachedLogin(await chromium.launch(), {
    user: allaccessuser,
    baseUrl: baseUrl
  });

  await doCachedLogin(await chromium.launch(), {
    user: readeruser,
    baseUrl: baseUrl
  });

  await doCachedLogin(await chromium.launch(), {
    user: stevenuser,
    baseUrl: baseUrl
  });
}

export default globalSetup;
