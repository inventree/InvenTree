import type { Page } from '@playwright/test';
import { expect, test } from './baseFixtures';
import { doCachedLogin } from './login';

/*
 * Tests for scanning barcodes with a camera.
 *
 * Chromium provides a fake camera device (a synthetic test pattern),
 * and the camera permission prompt is accepted automatically.
 */
test.use({
  launchOptions: {
    args: [
      '--use-fake-ui-for-media-stream',
      '--use-fake-device-for-media-stream'
    ]
  },
  permissions: ['camera']
});

test.skip(
  ({ browserName }) => browserName !== 'chromium',
  'Fake camera devices are only supported in Chromium'
);

/*
 * Install a fake (native) BarcodeDetector API in the page.
 * The detector "finds" the provided barcode once window.__scanReady is set.
 * The camera track also reports torch (flashlight) support.
 */
async function installFakeBarcodeDetector(page: Page, barcode: string) {
  await page.addInitScript((value: string) => {
    let calls = 0;

    class FakeBarcodeDetector {
      static async getSupportedFormats() {
        return ['qr_code', 'code_128'];
      }

      async detect(_source: any) {
        calls += 1;

        // Simulate a decode failure, then no result, then a match
        if (calls === 1) throw new Error('decode failure');
        if (calls < 4 || !(window as any).__scanReady) return [];
        return [{ rawValue: value }, { rawValue: value }];
      }
    }

    (window as any).BarcodeDetector = FakeBarcodeDetector;

    // Report torch support for the (fake) camera track
    const proto = MediaStreamTrack.prototype as any;
    const getCapabilities = proto.getCapabilities;
    proto.getCapabilities = function () {
      return { ...(getCapabilities?.call(this) ?? {}), torch: true };
    };

    // Torch can be turned on, but turning it off again fails
    let torch = false;
    proto.applyConstraints = async (constraints: any) => {
      if (constraints?.advanced?.[0]?.torch !== undefined) {
        if (torch) throw new Error('torch not supported');
        torch = true;
      }
    };
  }, barcode);
}

// Open the global barcode scanning dialog, and select camera input
async function openCameraScanner(page: Page) {
  await page.getByRole('button', { name: 'barcode-scan-button-any' }).click();
  await page.getByLabel('barcode-input-camera').click();
  await page.getByText('Start scanning by selecting a camera').waitFor();
}

test('Barcode Camera - Native Scanning', async ({ browser }) => {
  const page = await doCachedLogin(browser);

  await installFakeBarcodeDetector(page, 'INV-BO0010');
  await page.reload();
  await page.getByRole('tab', { name: 'Dashboard' }).waitFor();

  await openCameraScanner(page);

  // A (fake) camera is selected automatically
  const startButton = page.getByRole('button', { name: 'Start scanning' });
  await expect(startButton).toBeEnabled();

  await startButton.click();
  await page.locator('video').waitFor();

  // Torch control is available for the native scanner
  const torchOn = page.getByRole('button', { name: 'Turn on flashlight' });
  await torchOn.click();
  const torchOff = page.getByRole('button', { name: 'Turn off flashlight' });
  await torchOff.click();
  await page
    .getByText('Flashlight control is not supported on this device')
    .waitFor();

  // The (fake) detector now reports the barcode
  await page.evaluate(() => {
    (window as any).__scanReady = true;
  });
  await page.getByText('Build Order: BO0010').waitFor();
});

test('Barcode Camera - Native Start / Stop', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'scan/' });

  // A detector which never finds anything
  await installFakeBarcodeDetector(page, '');

  // Report two cameras (both backed by the same fake device)
  await page.addInitScript(() => {
    const enumerate = navigator.mediaDevices.enumerateDevices.bind(
      navigator.mediaDevices
    );
    navigator.mediaDevices.enumerateDevices = async () => {
      const devices = await enumerate();
      const video = devices.filter((d) => d.kind === 'videoinput');
      if (video.length !== 1) return devices;
      const fake = (id: string, label: string) =>
        ({
          deviceId: id,
          groupId: video[0].groupId,
          kind: 'videoinput',
          label,
          toJSON: () => ({})
        }) as MediaDeviceInfo;
      return [
        fake('front-camera-id', 'Front Camera'),
        fake('back-camera-id', 'Back Camera')
      ];
    };
    localStorage.removeItem('camId');
  });
  await page.reload();

  await page.getByLabel('barcode-input-camera').click();
  await page.getByText('Start scanning by selecting a camera').waitFor();

  // The "back" camera is preferred
  await expect(page.locator('input[value="Back Camera"]')).toBeVisible();

  await page.getByRole('button', { name: 'Start scanning' }).click();
  await page.locator('video').waitFor();
  await page.waitForTimeout(500);

  // Switch camera while scanning - scanning restarts with the new camera
  await page.locator('input[value="Back Camera"]').click();
  await page.getByRole('option', { name: 'Front Camera' }).click();
  await expect(page.locator('input[value="Front Camera"]')).toBeVisible();
  await page.getByRole('button', { name: 'Stop scanning' }).waitFor();

  // Hiding the page pauses scanning, and showing it again resumes
  const setVisibility = async (state: 'hidden' | 'visible') =>
    page.evaluate((value) => {
      Object.defineProperty(document, 'visibilityState', {
        configurable: true,
        get: () => value
      });
      document.dispatchEvent(new Event('visibilitychange'));
    }, state);

  await setVisibility('hidden');
  await page.getByRole('button', { name: 'Start scanning' }).waitFor();
  await setVisibility('visible');
  await page.getByRole('button', { name: 'Stop scanning' }).waitFor();

  await page.getByRole('button', { name: 'Stop scanning' }).click();
  await page.getByText('Start scanning by selecting a camera').waitFor();

  // Camera access is denied: an error is shown
  await page.evaluate(() => {
    navigator.mediaDevices.getUserMedia = async () => {
      throw new Error('Permission denied by playwright');
    };
  });
  await page.getByRole('button', { name: 'Start scanning' }).click();
  await page.getByText('Error while scanning').waitFor();
  await page.getByText(/Permission denied by playwright/).waitFor();
});

test('Barcode Camera - Legacy Scanning', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'scan/' });

  // Ensure the native detector is *not* available
  await page.addInitScript(() => {
    delete (window as any).BarcodeDetector;
  });
  await page.reload();

  await page.getByLabel('barcode-input-camera').click();
  await page.getByText('Start scanning by selecting a camera').waitFor();

  // Start scanning with the software (html5-qrcode) scanner
  await page.getByRole('button', { name: 'Start scanning' }).click();
  await page.locator('#reader video').waitFor();
  await page.waitForTimeout(1000);

  // Stop scanning
  await page.getByRole('button', { name: 'Stop scanning' }).click();
  await page.getByText('Start scanning by selecting a camera').waitFor();

  // Start again, and then navigate away (hiding the page stops scanning)
  await page.getByRole('button', { name: 'Start scanning' }).click();
  await page.locator('#reader video').waitFor();
  await page.getByRole('button', { name: 'Stop scanning' }).click();
});
