import type { Page } from '@playwright/test';
import { createApi } from './api';
import { expect, generateUUID, test } from './baseFixtures';
import { doCachedLogin } from './login';

// Part used for the notes tests (any part the allaccess user can edit)
const PART_ID = 82;

// A tiny (1x1) PNG image, used for upload tests
const PNG_IMAGE = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
  'base64'
);

/*
 * Create a set of notes against a part, via the API
 */
async function createNotes(titles: string[]): Promise<number[]> {
  const api = await createApi({});
  const ids: number[] = [];

  try {
    for (const title of titles) {
      const response = await api.post('note/', {
        data: {
          model_type: 'part',
          model_id: PART_ID,
          title,
          description: `Description for ${title}`,
          content: `<p>Content for ${title}</p>`
        }
      });
      expect(response.ok()).toBeTruthy();
      ids.push((await response.json()).pk);
    }
  } finally {
    await api.dispose();
  }

  return ids;
}

async function deleteNotes(ids: number[]) {
  const api = await createApi({});
  try {
    for (const id of ids) {
      await api.delete(`note/${id}/`);
    }
  } finally {
    await api.dispose();
  }
}

// Return the (tiptap) editor content area
const editorContent = (page: Page) =>
  page.locator('.tiptap.ProseMirror').first();

test('Notes - Edit and Save', async ({ browser }) => {
  const key = generateUUID().slice(0, 8);
  const titleA = `PW Note A ${key}`;
  const titleB = `PW Note B ${key}`;
  const ids = await createNotes([titleA, titleB]);

  try {
    // Navigate directly to the second note, via the URL parameter
    const slugB = titleB.toLowerCase().replace(/[^a-z0-9]/g, '-');
    const page = await doCachedLogin(browser, {
      url: `part/${PART_ID}/notes?note=${slugB}`
    });

    await page.getByText(`Content for ${titleB}`).waitFor();
    await page.getByText(`Description for ${titleB}`).waitFor();

    // Switch to the other note via the tab list
    await page.getByRole('tab', { name: titleA }).click();
    await page.getByText(`Content for ${titleA}`).waitFor();
    await expect(page).toHaveURL(/note=pw-note-a-/);

    // Enable editing
    await page.getByRole('button', { name: 'edit-note' }).click();
    await page.getByRole('button', { name: 'Bold' }).waitFor();

    // Note tabs are disabled while editing
    await expect(page.getByRole('tab', { name: titleB })).toBeDisabled();

    // Make a change, and then reset it
    const content = editorContent(page);
    await content.click();
    await page.keyboard.press('End');
    await page.keyboard.type(' - discarded text');
    await page.getByText('Unsaved Changes').waitFor();
    await page.getByRole('button', { name: 'reset-note' }).click();
    await expect(content).not.toContainText('discarded text');
    await page.getByRole('button', { name: 'finish-editing-note' }).waitFor();

    // Insert a table, and exercise the table controls
    await content.click();
    await page.keyboard.press('End');
    await page.getByRole('button', { name: 'Insert table' }).click();
    await expect(content.locator('table')).toHaveCount(1);
    await expect(content.locator('table tr')).toHaveCount(3);

    await page.getByRole('button', { name: 'Add row after' }).click();
    await expect(content.locator('table tr')).toHaveCount(4);
    await page.getByRole('button', { name: 'Add row before' }).click();
    await expect(content.locator('table tr')).toHaveCount(5);
    await page.getByRole('button', { name: 'Delete row' }).click();
    await expect(content.locator('table tr')).toHaveCount(4);

    const firstRowCells = content.locator('table tr').first().locator('th,td');
    await expect(firstRowCells).toHaveCount(3);
    await page.getByRole('button', { name: 'Add column after' }).click();
    await expect(firstRowCells).toHaveCount(4);
    await page.getByRole('button', { name: 'Add column before' }).click();
    await expect(firstRowCells).toHaveCount(5);
    await page.getByRole('button', { name: 'Delete column' }).click();
    await expect(firstRowCells).toHaveCount(4);

    await page.getByRole('button', { name: 'Toggle header row' }).click();
    await page.getByRole('button', { name: 'Delete table' }).click();
    await expect(content.locator('table')).toHaveCount(0);

    // Upload an image via the toolbar button
    const chooser = page.waitForEvent('filechooser');
    await page.getByRole('button', { name: 'Insert table' }).waitFor();
    await page
      .locator('.mantine-RichTextEditor-toolbar button:has(.tabler-icon-photo)')
      .click();
    await (await chooser).setFiles({
      name: 'note-image.png',
      mimeType: 'image/png',
      buffer: PNG_IMAGE
    });
    await content.locator('img').first().waitFor({ state: 'attached' });

    // Add some text and save via the button
    await content.focus();
    await page.keyboard.press('Control+End');
    await page.keyboard.type(`Saved text ${key}`);
    await page.getByRole('button', { name: 'save-note' }).click();
    await page.getByText('Note updated').waitFor();
    await page.getByRole('button', { name: 'finish-editing-note' }).waitFor();

    // Make another change, and save via the keyboard shortcut
    await content.focus();
    await page.keyboard.press('Control+End');
    await page.keyboard.type(' hotkey');
    await page.getByText('Unsaved Changes').waitFor();
    // Note: the hotkey is ignored within the (contenteditable) editor itself
    await page.getByText(`Description for ${titleA}`).click();
    await page.keyboard.press('Control+s');
    await page.getByRole('button', { name: 'finish-editing-note' }).waitFor();
    await page.getByRole('button', { name: 'finish-editing-note' }).click();

    // Reload the page - the content should have been saved
    await page.reload();
    await page.getByText(`Saved text ${key} hotkey`).waitFor();

    // Edit the note metadata via the action menu
    await page
      .getByRole('button', { name: 'action-menu-note-actions' })
      .click();
    await page
      .getByRole('menuitem', { name: 'action-menu-note-actions-edit' })
      .click();
    await page
      .getByRole('textbox', { name: 'text-field-description' })
      .fill(`Edited description ${key}`);
    await page.getByRole('button', { name: 'Submit' }).click();
    await page.getByText(`Edited description ${key}`).waitFor();

    // Finally, delete the note via the action menu
    await page
      .getByRole('button', { name: 'action-menu-note-actions' })
      .click();
    await page
      .getByRole('menuitem', { name: 'action-menu-note-actions-delete' })
      .click();
    await page.getByRole('button', { name: 'Delete', exact: true }).click();
    await expect(page.getByRole('tab', { name: titleA })).toHaveCount(0);
  } finally {
    await deleteNotes(ids);
  }
});

test('Notes - Error Handling', async ({ browser }) => {
  const key = generateUUID().slice(0, 8);
  const title = `PW Note Err ${key}`;
  const ids = await createNotes([title]);

  try {
    const page = await doCachedLogin(browser, {
      url: `part/${PART_ID}/notes`
    });

    await page.getByRole('tab', { name: title }).click();
    await page.getByText(`Content for ${title}`).waitFor();

    // Simulate server errors for note save and image upload
    await page.route(/\/api\/note\/\d+\//, async (route) => {
      if (route.request().method() === 'PATCH') {
        await route.fulfill({ status: 500, json: { detail: 'Server error' } });
      } else {
        await route.continue();
      }
    });
    await page.route(/\/api\/note\/image\//, (route) =>
      route.fulfill({ status: 400, json: { image: ['Invalid image'] } })
    );

    await page.getByRole('button', { name: 'edit-note' }).click();

    const content = editorContent(page);
    await content.click();
    await page.keyboard.press('End');
    await page.keyboard.type(' unsaved');
    await page.getByRole('button', { name: 'save-note' }).click();
    await page.getByText(/Failed to update note/).waitFor();
    await page.getByText('Unsaved Changes').waitFor();

    const chooser = page.waitForEvent('filechooser');
    await page
      .locator('.mantine-RichTextEditor-toolbar button:has(.tabler-icon-photo)')
      .click();
    await (await chooser).setFiles({
      name: 'note-image.png',
      mimeType: 'image/png',
      buffer: PNG_IMAGE
    });
    await page.getByText('Failed to upload image').waitFor();

    // Discard the changes
    await page.getByRole('button', { name: 'reset-note' }).click();
    await page.getByRole('button', { name: 'finish-editing-note' }).click();
  } finally {
    await deleteNotes(ids);
  }
});
