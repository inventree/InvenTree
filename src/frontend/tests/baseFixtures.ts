import * as crypto from 'node:crypto';
import * as fs from 'node:fs';
import os from 'node:os';
import * as path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  type BrowserContext,
  type ConsoleMessage,
  test as baseTest
} from '@playwright/test';

const frontendDir = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  '..'
);
const istanbulCLIOutput = path.join(frontendDir, '.nyc_output');
const platform = os.platform();
let systemKeyVar: string;
if (platform === 'darwin') {
  systemKeyVar = 'Meta';
} else {
  systemKeyVar = 'Control';
}
/* Console error messages which are expected, and can be safely ignored */
const IGNORED_CONSOLE_TEXT: ((text: string) => boolean)[] = [
  (text) => text.startsWith('ERR: '),
  (text) => text.includes('downloadable font: download failed'),
  (text) =>
    text.includes(
      'Support for defaultProps will be removed from function components in a future major release'
    ),
  (text) =>
    text ===
    'Failed to load resource: the server responded with a status of 400 (Bad Request)',
  (text) => text.includes('/this/does/not/exist.js'),
  (text) => text.includes('Error removing trace ID:')
];

/* Console errors originating from these URLs are expected, and can be safely ignored */
const IGNORED_CONSOLE_URLS: ((url: string) => boolean)[] = [
  (url) => url.includes('/this/does/not/exist.js'),
  (url) => url.includes('/api/user/me/'),
  (url) => url.includes('/api/user/me/token/'),
  (url) => url.includes('/api/auth/v1/auth/login'),
  (url) => url.includes('/api/auth/v1/auth/session'),
  (url) => url.includes('/api/auth/v1/auth/2fa/authenticate'),
  (url) => url.includes('/api/auth/v1/auth/webauthn/authenticate'),
  (url) => url.includes('/api/auth/v1/auth/2fa/reauthenticate'),
  (url) => url.includes('/api/auth/v1/auth/provider/signup'),
  (url) => url.includes('/api/auth/v1/account/authenticators/totp'),
  (url) => url.includes('/api/auth/v1/account/authenticators/webauthn'),
  (url) => url.includes('/api/auth/v1/account/password/change'),
  (url) => url.includes('/api/barcode/'),
  (url) => url.includes('/favicon.ico'),
  (url) => url.startsWith('https://api.github.com/repos/inventree'),
  (url) => url.startsWith('https://github.com/inventree/demo-data'),
  (url) => url.includes('/api/news/'),
  (url) => url.includes('/api/notifications/'),
  (url) => url.startsWith('chrome://'),
  (url) => url === 'https://docs.inventree.org/en/versions.json',
  (url) => url.includes('99999')
];

const isIgnoredConsoleText = (text: string): boolean =>
  IGNORED_CONSOLE_TEXT.some((check) => check(text));

const isIgnoredConsoleUrl = (url: string): boolean =>
  IGNORED_CONSOLE_URLS.some((check) => check(url));

/*
 * Generate a human-readable description of a console message.
 *
 * Objects passed to console.error (e.g. Error instances) are reported by
 * Playwright as 'JSHandle@object' - so resolve each argument in the page.
 */
async function describeConsoleMessage(msg: ConsoleMessage): Promise<string> {
  const location = msg.location();
  const source = location.url
    ? ` (at ${location.url}:${location.lineNumber}:${location.columnNumber})`
    : '';

  let text = msg.text();

  try {
    const args = await Promise.all(
      msg.args().map((arg) =>
        arg.evaluate((value: any) => {
          if (value instanceof Error) {
            return `${value.name}: ${value.message}\n${value.stack ?? ''}`;
          }

          if (typeof value === 'object' && value !== null) {
            try {
              return JSON.stringify(value);
            } catch {
              return String(value);
            }
          }

          return String(value);
        })
      )
    );

    if (args.length > 0) {
      text = args.join(' ');
    }
  } catch {
    // The page may have been closed - fall back to the message text
  }

  // Limit the length of the description (e.g. large serialized objects)
  const MAX_LENGTH = 2000;
  if (text.length > MAX_LENGTH) {
    text = `${text.slice(0, MAX_LENGTH)}... [truncated]`;
  }

  return `${text}${source}`;
}

/* metaKey is the local action key (used for spotlight for example) */
export const systemKey = systemKeyVar;

export function generateUUID(): string {
  return crypto.randomBytes(16).toString('hex');
}

async function setupCoverageCollection(context: BrowserContext) {
  await context.addInitScript(() =>
    window.addEventListener('beforeunload', () =>
      (window as any).collectIstanbulCoverage?.(
        JSON.stringify((window as any).__coverage__)
      )
    )
  );
  await fs.promises.mkdir(istanbulCLIOutput, { recursive: true });
  try {
    await context.exposeFunction(
      'collectIstanbulCoverage',
      (coverageJSON: string) => {
        if (coverageJSON)
          fs.writeFileSync(
            path.join(
              istanbulCLIOutput,
              `playwright_coverage_${generateUUID()}.json`
            ),
            coverageJSON
          );
      }
    );
  } catch {
    // already exposed on this context (e.g. called twice for same context)
  }
}

async function collectCoverageFromContext(context: BrowserContext) {
  await Promise.allSettled(
    context.pages().map(async (page) => {
      try {
        await Promise.race([
          page.evaluate(() =>
            (window as any).collectIstanbulCoverage?.(
              JSON.stringify((window as any).__coverage__)
            )
          ),
          new Promise((_, reject) =>
            setTimeout(
              () => reject(new Error('Coverage collection timeout')),
              2000
            )
          )
        ]);
      } catch {
        // page may already be closed or script execution can be blocked during teardown
      }
    })
  );
}

type TestFixtures = {
  closeTestPages: BrowserContext[];
};

export const test = baseTest.extend<TestFixtures, {}>({
  // Wrap browser.newPage so contexts created via doCachedLogin also get coverage
  browser: [
    async ({ browser }, use) => {
      const origNewPage = browser.newPage.bind(browser);
      (browser as any).newPage = async (
        options?: Parameters<typeof browser.newPage>[0]
      ) => {
        const page = await origNewPage(options);
        await setupCoverageCollection(page.context());
        return page;
      };
      try {
        await use(browser);
      } finally {
        (browser as any).newPage = origNewPage;
        for (const context of browser.contexts()) {
          await collectCoverageFromContext(context);
        }
      }
    },
    { scope: 'worker' }
  ],
  // remove possibly leaky browser contexts after each test
  closeTestPages: [
    async ({ browser }, use) => {
      const contexts: BrowserContext[] = [];
      const newPage = browser.newPage.bind(browser);

      (browser as any).newPage = async (
        options?: Parameters<typeof browser.newPage>[0]
      ) => {
        const page = await newPage(options);

        if (!contexts.includes(page.context())) {
          contexts.push(page.context());
        }

        return page;
      };

      try {
        await use(contexts);
      } finally {
        (browser as any).newPage = newPage;
        for (const context of contexts) {
          await collectCoverageFromContext(context);
          await context.close().catch(() => {});
        }
      }
    },
    { auto: true }
  ],

  context: async ({ context }, use) => {
    await setupCoverageCollection(context);
    await use(context);
    await collectCoverageFromContext(context);
  },

  // Ensure no errors are thrown in the console
  page: async ({ page }, use) => {
    const errors: string[] = [];
    const pending: Promise<void>[] = [];

    page.on('console', (msg) => {
      if (msg.type() !== 'error') return;

      const text = msg.text();
      const url = msg.location().url;

      if (isIgnoredConsoleText(text) || isIgnoredConsoleUrl(url)) return;

      // Resolve the message arguments, so that errors logged as objects
      // (which are reported as 'JSHandle@object') can be filtered and reported
      pending.push(
        describeConsoleMessage(msg).then((description) => {
          if (!isIgnoredConsoleText(description)) {
            errors.push(description);
          }
        })
      );
    });

    await use(page);
    await Promise.all(pending);

    expect(errors, 'Unexpected errors logged to the browser console').toEqual(
      []
    );
  }
});

export const expect = test.expect;
