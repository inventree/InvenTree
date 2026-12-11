import { expect, test } from '../baseFixtures';
import { doCachedLogin } from '../login';

/*
 * Tests for the scan history on the "barcode scan" page
 */
test('Barcode Scanning - History', async ({ browser }) => {
  const page = await doCachedLogin(browser, { url: 'scan/' });

  const scan = async (barcode: string) => {
    await page.getByLabel('barcode-input-scanner').click();
    await page.getByLabel('barcode-scan-keyboard-input').fill(barcode);
    await page.getByRole('button', { name: 'Scan', exact: true }).click();
  };

  // Scan an item
  await scan('{"stocklocation": 4}');
  const row = page.getByRole('row', { name: /stocklocation/ });
  await row.first().waitFor();
  const count = await row.count();

  // Scanning the same item again is reported as a duplicate
  await scan('{"stocklocation": 4}');
  await page.getByText('Item already scanned').waitFor();
  await expect(row).toHaveCount(count);

  // Delete the scanned item(s) from the history
  for (let i = 0; i < count; i++) {
    await row.nth(i).getByLabel('Select record').check();
  }
  await page.getByLabel('action-button-delete-selected-records').click();
  await expect(row).toHaveCount(0);
});
