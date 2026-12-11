import type { Page } from '@playwright/test';
import { expect, test } from '../baseFixtures';
import { doCachedLogin } from '../login';

/*
 * Tests for the image controls on a detail page
 */

// Dispatch a synthetic "paste" event, with the provided clipboard items
async function paste(page: Page, items: { type: string; data: string }[]) {
  await page.evaluate((clipboard) => {
    const dataTransfer = new DataTransfer();

    for (const item of clipboard) {
      if (item.type.startsWith('image/')) {
        dataTransfer.items.add(
          new File([item.data], 'pasted', { type: item.type })
        );
      } else {
        dataTransfer.items.add(item.data, item.type);
      }
    }

    const event = new ClipboardEvent('paste', {
      bubbles: true,
      cancelable: true
    });
    Object.defineProperty(event, 'clipboardData', { value: dataTransfer });
    (document.activeElement ?? document.body).dispatchEvent(event);
  }, items);
}

test('Images - Upload Dialog', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'part/113/details' });

  const image = page
    .getByRole('tabpanel', { name: 'Part Details' })
    .locator('img')
    .first();

  await image.hover();
  await page.getByLabel('action-button-upload-new-image').first().click();
  await page.getByText('Upload Image', { exact: true }).waitFor();

  const submit = page.getByRole('button', { name: 'Submit' });

  // Pasting non-image data (or nothing at all) is ignored
  await paste(page, [{ type: 'text/plain', data: 'just some text' }]);
  await page.evaluate(() => {
    document.body.dispatchEvent(
      new ClipboardEvent('paste', { bubbles: true, cancelable: true })
    );
  });
  await expect(submit).toBeDisabled();

  // Paste an image, and then clear it again
  await paste(page, [{ type: 'image/png', data: 'not really a png' }]);
  await page.getByText('clipboard-image.png').waitFor();
  await expect(submit).toBeEnabled();
  await page.getByRole('button', { name: 'Clear' }).click();
  await expect(submit).toBeDisabled();

  // Paste an image again, and simulate a server error on upload
  await paste(page, [{ type: 'image/png', data: 'not really a png' }]);
  await page.route(/\/api\/part\/113\//, async (route) => {
    if (route.request().method() === 'PATCH') {
      await route.fulfill({
        status: 400,
        contentType: 'application/json',
        headers: {
          'access-control-allow-origin':
            route.request().headers()['origin'] ?? '*',
          'access-control-allow-credentials': 'true'
        },
        body: JSON.stringify({ image: ['Upload a valid image'] })
      });
    } else {
      await route.fallback();
    }
  });
  await submit.click();
  await page.getByText('Upload Error').waitFor();
  await page.getByText('Upload a valid image').first().waitFor();
  await page.unrouteAll();

  await page.locator('.mantine-Modal-close').click();
});

test('Images - Expand', async ({ browser }) => {
  // Part with an image
  const page = await doCachedLogin(browser, { url: 'part/82/details' });

  const image = page
    .getByRole('tabpanel', { name: 'Part Details' })
    .locator('img')
    .first();
  await image.waitFor();

  // Clicking on the image displays it in a modal
  await image.hover();
  await page.locator('.mantine-Overlay-root').first().click();
  await page.locator('.mantine-Modal-content img').first().waitFor();
  await page.keyboard.press('Escape');
});
