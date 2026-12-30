import '@mantine/carousel/styles.css';
import '@mantine/charts/styles.css';
import '@mantine/core/styles.css';
import '@mantine/dates/styles.css';
import '@mantine/notifications/styles.css';
import '@mantine/spotlight/styles.css';
import 'mantine-contextmenu/styles.css';
import 'mantine-datatable/styles.css';
import 'react-grid-layout/css/styles.css';
import 'react-resizable/css/styles.css';

import type * as LinguiCore from '@lingui/core';
import type * as LinguiReact from '@lingui/react';
// Global types to be exported for use in plugins (see functions/pluginGlobalsSetup)
import type * as MantineCore from '@mantine/core';
import type * as MantineNotifications from '@mantine/notifications';
import { StrictMode } from 'react';
import type * as React from 'react';
import type * as ReactDOM from 'react-dom';
import * as ReactDOMClient from 'react-dom/client';

import './styles/overrides.css';

import { getBaseUrl } from '@lib/functions/Navigation';
import type { HostList } from '@lib/types/Server';
import MainView from './views/MainView';

// define settings
declare global {
  interface Window {
    INVENTREE_SETTINGS: {
      server_list: HostList;
      default_server: string;
      show_server_selector: boolean;
      base_url?: string;
      api_host?: string;
      sentry_dsn?: string;
      tracing_enabled?: boolean;
      environment?: string;
      mobile_mode?: 'default' | 'allow-ignore' | 'allow-always';
    };
    react: typeof React;
    React: typeof React;
    ReactDOM: typeof ReactDOM;
    ReactDOMClient: typeof ReactDOMClient;
    MantineCore: typeof MantineCore;
    MantineNotifications: typeof MantineNotifications;
    LinguiCore: typeof LinguiCore;
    LinguiReact: typeof LinguiReact;
  }
}

// Running in dev mode (i.e. vite)
export const IS_DEV = import.meta.env.DEV;
export const IS_DEMO = import.meta.env.VITE_DEMO === 'true';
export const IS_DEV_OR_DEMO = IS_DEV || IS_DEMO;

// Filter out any settings that are not defined
const loaded_vals = (window.INVENTREE_SETTINGS || {}) as any;

Object.keys(loaded_vals).forEach((key) => {
  if (loaded_vals[key] === undefined) {
    delete loaded_vals[key];

    // check for empty server list
  } else if (key === 'server_list' && loaded_vals[key].length === 0) {
    delete loaded_vals[key];
  }
});

window.INVENTREE_SETTINGS = {
  server_list: {
    ...(IS_DEV
      ? {
          'server-localhost': {
            host: 'http://localhost:8000',
            name: 'Localhost'
          }
        }
      : {}),
    ...(IS_DEV_OR_DEMO
      ? {
          'server-demo': {
            host: 'https://demo.inventree.org/',
            name: 'InvenTree Demo'
          }
        }
      : {}),
    'server-current': {
      host: `${window.location.origin}/`,
      name: 'Current Server'
    }
  },
  default_server: IS_DEV
    ? 'server-localhost'
    : IS_DEMO
      ? 'server-demo'
      : 'server-current',
  show_server_selector: IS_DEV_OR_DEMO,

  // Merge in settings that are already set via django's spa_view or for development
  ...loaded_vals
};

// Sentry SDK, once loaded (only if a DSN is configured)
let sentry: typeof import('@sentry/react') | undefined;

if (window.INVENTREE_SETTINGS.sentry_dsn) {
  console.log('Sentry enabled');
  // Loaded on demand to keep Sentry out of the initial bundle
  import('@sentry/react')
    .then((Sentry) => {
      Sentry.init({
        dsn: window.INVENTREE_SETTINGS.sentry_dsn,
        tracesSampleRate: 1.0,
        environment: window.INVENTREE_SETTINGS.environment || 'default'
      });
      sentry = Sentry;
    })
    .catch((err) => {
      console.error('Failed to load Sentry:', err);
    });
}

/**
 * Report a React rendering error to Sentry (if enabled).
 *
 * Installed as the React root's error handler, so errors caught by *any*
 * error boundary (including plugin-provided ones) are reported - rather than
 * each boundary needing to import the Sentry SDK itself.
 */
function reportReactError(
  error: unknown,
  errorInfo: { componentStack?: string },
  caught: boolean
) {
  // Supplying these handlers replaces React's own console logging
  console.error(error);

  sentry?.captureReactException(error, errorInfo, {
    mechanism: { handled: caught }
  });
}

// Redirect to base url if on /
if (window.location.pathname === '/') {
  window.location.replace(`/${getBaseUrl()}`);
}

ReactDOMClient.createRoot(document.getElementById('root') as HTMLElement, {
  onCaughtError: (error, errorInfo) => reportReactError(error, errorInfo, true),
  onUncaughtError: (error, errorInfo) =>
    reportReactError(error, errorInfo, false)
}).render(
  <StrictMode>
    <MainView />
  </StrictMode>
);
