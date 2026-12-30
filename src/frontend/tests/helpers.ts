import { type Locator, type Page, expect } from '@playwright/test';
import { createApi } from './api';

export const clickOnParamFilter = async (page: Page, name: string) => {
  const button = page.getByRole('button', {
    name: `Filter ${name}`,
    exact: true
  });
  await button.scrollIntoViewIfNeeded();
  await button.click();
};

/**
 * Open the filter drawer for the currently visible table
 * @param page - The page object
 */
export const openFilterDrawer = async (page: Page) => {
  await page.getByLabel('table-select-filters').click();
};

/**
 * Close the filter drawer for the currently visible table
 * @param page - The page object
 */
export const closeFilterDrawer = async (page: Page) => {
  await page.getByLabel('filter-drawer-close').click();
};

/**
 * Click the specified button (if it is visible)
 * @param page - The page object
 * @param name - The name of the button to click
 */
export const clickButtonIfVisible = async (
  page: Page,
  name: string,
  timeout = 500
) => {
  await page.waitForTimeout(timeout);

  if (await page.getByRole('button', { name }).isVisible()) {
    await page.getByRole('button', { name }).click();
  }
};

/**
 * Clear all filters from the currently visible table
 * @param page - The page object
 */
export const clearTableFilters = async (page: Page) => {
  await openFilterDrawer(page);
  await clickButtonIfVisible(page, 'Clear Filters', 250);
  await closeFilterDrawer(page);
  await page.waitForLoadState('networkidle');
};

export const setTableChoiceFilter = async (
  page: Page,
  filter: string,
  value: string
) => {
  await openFilterDrawer(page);

  await page.getByRole('button', { name: 'Add Filter' }).click();
  await page.getByPlaceholder('Select filter').fill(filter);
  await page.getByPlaceholder('Select filter').click();

  // Construct a regex to match the filter name exactly
  const filterRegex = new RegExp(`^${filter}$`, 'i');

  await page.getByRole('option', { name: filterRegex }).click();

  await page.getByPlaceholder('Select filter value').click();
  await page.getByRole('option', { name: value }).click();

  await page.waitForLoadState('networkidle');
  await closeFilterDrawer(page);
};

/**
 * Return the parent 'row' element for a given 'cell' element
 * @param cell - The cell element
 */
export const getRowFromCell = async (cell) => {
  return cell.locator('xpath=ancestor::tr').first();
};

/**
 * Return the item (label and value) with the given label in a details panel
 */
export const getDetailsItem = (page: Page, label: string) =>
  page
    .locator('dl > div')
    .filter({ has: page.locator('dt').getByText(label, { exact: true }) });

/**
 * Return the value(s) in a details panel which contain the given text
 */
export const getDetailsValue = (page: Page, value: string | RegExp) =>
  page.locator('dl dd').filter({ hasText: value });

export const clickOnRowMenu = async (cell) => {
  const row = await getRowFromCell(cell);

  await row.getByLabel(/row-action-menu-/i).click();
};

/**
 * Open the row menu for the given cell, and click on the specified menu item.
 *
 * If the table is refreshed while the menu is open, the row is re-rendered and
 * the menu is closed - so both steps are retried together.
 */
export const clickOnRowMenuItem = async (
  page: Page,
  cell: Locator,
  name: string
) => {
  await expect(async () => {
    // Close any menu which is still open from a previous attempt
    await page.keyboard.press('Escape');
    await clickOnRowMenu(cell);
    await page
      .getByRole('menuitem', { name: name, exact: true })
      .click({ timeout: 2500 });
  }).toPass({ timeout: 30000 });
};

interface NavigateOptions {
  waitUntil?: 'load' | 'domcontentloaded' | 'networkidle';
  baseUrl?: string;
}

/**
 * Navigate to the provided page, and wait for loading to complete
 * @param page
 * @param url
 */
export const navigate = async (
  page,
  url: string,
  options?: NavigateOptions
) => {
  if (!url.startsWith('http') && !url.includes('web')) {
    url = `/web/${url}`.replaceAll('//', '/');
  }

  const path: string = options?.baseUrl
    ? new URL(url, options.baseUrl).toString()
    : url;

  await page.goto(path, { waitUntil: options?.waitUntil ?? 'load' });
};

/**
 * Ctrl+click a link, and return the new tab which it opens (in the same browser context).
 *
 * A modified click occasionally fails to open a new tab in CI - so the
 * click is retried (with a short per-attempt timeout) rather than
 * waiting for the entire test timeout on a single attempt.
 */
export const openInNewTab = async (
  page: Page,
  link: Locator,
  url: string | RegExp
): Promise<Page> => {
  const context = page.context();
  let popup: Page | undefined;

  await expect(async () => {
    const popupPromise = context.waitForEvent('page', { timeout: 5000 });
    await link.click({ modifiers: ['ControlOrMeta'], timeout: 5000 });
    popup = await popupPromise;
  }).toPass({ timeout: 30000 });

  await popup!.waitForURL(url);
  return popup!;
};

/**
 * CLick on the 'tab' element with the provided name
 */
export const loadTab = async (page: Page, tabName: string, exact?: boolean) => {
  const tab = page
    .getByLabel(/panel-tabs-/)
    .getByRole('tab', { name: tabName, exact: exact ?? false });

  // If the tab is clicked while the page is still loading, the panel selection
  // may be reset - so retry until the tab is actually selected
  await expect(async () => {
    await tab.click({ timeout: 5000 });
    await expect(tab).toHaveAttribute('aria-selected', 'true', {
      timeout: 2500
    });
  }).toPass({ timeout: 30000 });

  await page.waitForLoadState('networkidle');
};

// Activate "table" view in certain contexts
export const activateTableView = async (page: Page) => {
  await page.getByLabel('segmented-icon-control-table').click();
  await page.waitForLoadState('networkidle');
};

// Activate "calendar" view in certain contexts
export const activateCalendarView = async (page: Page) => {
  await page.getByLabel('segmented-icon-control-calendar').click();
  await page.waitForLoadState('networkidle');
};

export const tableSearch = async (page: Page, query: string) => {
  await page.getByLabel('table-search-input').fill(query);
  // Wait for longer than the SearchInput debounce (500ms)
  await page.waitForTimeout(600);
  await page.waitForLoadState('networkidle');
};

export const clearTableSearch = async (page: Page) => {
  await page.getByLabel('table-search-input').clear();
  await page.waitForTimeout(600);
  await page.waitForLoadState('networkidle');
};

/**
 * Perform a 'global search' on the provided page, for the provided query text
 */
export const globalSearch = async (page: Page, query: string) => {
  await page.getByLabel('open-search').click();
  await page.getByLabel('global-search-input').clear();
  await page.getByPlaceholder('Enter search text').fill(query);
  await page.waitForTimeout(300);
};

export const deletePart = async (name: string) => {
  const api = await createApi({});
  const parts = await api
    .get('part/', {
      params: { search: name }
    })
    .then((res) => res.json());
  const existingPart = parts.find((p: any) => p.name === name);
  if (existingPart) {
    // Parts must be inactive (and unlocked) before they can be deleted.
    // Note: other tests may run concurrently against the same database
    const patch = await api.patch(`part/${existingPart.pk}/`, {
      data: { active: false, locked: false }
    });
    expect(patch.status(), await patch.text()).toBe(200);

    const res = await api.delete(`part/${existingPart.pk}/`);
    expect(res.status(), await res.text()).toBe(204);
  }
};

// Click on the column sorting toggle
export const toggleColumnSorting = async (page: Page, columnName: string) => {
  await page.getByRole('button', { name: columnName, exact: true }).click();
  await page.waitForTimeout(50);
  await page.waitForLoadState('networkidle');
};

// Display the 'table' view
export const showTableView = async (page: Page) => {
  await page
    .getByRole('button', { name: 'segmented-icon-control-table' })
    .click();
  await page.waitForLoadState('networkidle');
};

// Display the 'parameteric' view
export const showParametricView = async (page: Page) => {
  await page
    .getByRole('button', { name: 'segmented-icon-control-parametric' })
    .click();
  await page.waitForLoadState('networkidle');
};

// Display the 'calendar' view
export const showCalendarView = async (page: Page) => {
  await page
    .getByRole('button', { name: 'segmented-icon-control-calendar' })
    .click();
  await page.waitForLoadState('networkidle');
};

// Check for an expected number of columns in the visible table
export const expectTableColumnCount = async (page: Page, count: number) => {
  const columns = page.locator('table thead tr th');
  await expect(columns).toHaveCount(count);
};

// Open an "action" associated with the detail view of a page
export const openDetailAction = async (
  page: Page,
  menuName: string,
  actionName: string
) => {
  // Ensure idle state first
  await page.waitForLoadState('networkidle');

  // Click on the "actions" menu
  await page.getByRole('button', { name: `action-menu-${menuName}` }).click();

  // Click on the specified action
  await page
    .getByRole('menuitem', {
      name: `action-menu-${menuName}-actions-${actionName}`
    })
    .click();
};

/**
 * Trigger a data output (export / print) process, and wait for it to complete.
 *
 * On completion, the generated output is opened in a new window. The browser
 * either downloads it (CSV, XLSX, etc) or displays it (e.g. PDF). This helper
 * waits until the browser has handled the output, and closes any popup window.
 *
 * Note: Firefox hands a download which starts in a popup back to the opener
 * page (the popup is closed, and may never be reported as a 'popup' event).
 * If the test navigates before the download has started, the navigation is
 * aborted with "Download is starting" - so we must wait for the download here.
 */
export const waitForDataOutput = async (
  page: Page,
  trigger: () => Promise<unknown>,
  timeout = 15000
) => {
  const popups: Page[] = [];
  let outputHandled: () => void = () => {};
  const handled = new Promise<void>((resolve) => {
    outputHandled = resolve;
  });

  const onPopup = (popup: Page) => {
    popups.push(popup);

    popup.on('download', outputHandled);
    popup.on('close', outputHandled);
    popup.on('load', () => {
      // A document (e.g. PDF) has been loaded into the popup
      if (!popup.url().startsWith('about:')) {
        outputHandled();
      }
    });
  };

  page.on('popup', onPopup);
  page.on('download', outputHandled);

  try {
    await page.bringToFront();
    await trigger();
    await page.getByText('Process completed successfully').first().waitFor();

    // Wait for the browser to handle the generated output
    await Promise.race([handled, page.waitForTimeout(timeout)]);
  } finally {
    page.off('popup', onPopup);
    page.off('download', outputHandled);

    for (const popup of popups) {
      await popup.close().catch(() => {});
    }

    await page.bringToFront();
  }
};

/**
 * Handle a re-authentication (password) prompt, if one is displayed.
 */
// Handle a re-authentication prompt (if displayed)
export const reauthenticate = async (
  page: Page,
  password: string,
  time = 3000
) => {
  const dialog = page.getByRole('dialog', { name: 'Reauthenticate' });
  const visible = await dialog
    .waitFor({ timeout: time })
    .then(() => true)
    .catch(() => false);

  if (visible) {
    await dialog.locator('input[type="password"]').fill(password);
    await dialog.getByRole('button', { name: 'Submit', exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });
  }

  return visible;
};

/**
 * Return a locator for the "Form Error" alert displayed in a form dialog.
 */
export const getFormErrorAlert = (page: Page) =>
  page.getByRole('alert', { name: 'Form Error' });

/**
 * Collect the error messages currently displayed in a form dialog
 * (the non-field error alert, and any field-level errors).
 */
export const getFormErrors = async (page: Page): Promise<string[]> => {
  const dialog = page
    .getByRole('dialog')
    .filter({ has: getFormErrorAlert(page) });

  const alertText = await getFormErrorAlert(page)
    .allInnerTexts()
    .catch(() => []);

  const fieldErrors = await dialog
    .locator('.mantine-InputWrapper-error')
    .allInnerTexts()
    .catch(() => []);

  return [...alertText, ...fieldErrors]
    .map((text) => text.replace(/\s+/g, ' ').trim())
    .filter((text) => !!text);
};

/**
 * Wait for a form submission to complete successfully.
 *
 * Waits for *either* the provided success indicator *or* the form error alert.
 * If the form reports an error, fail immediately (rather than waiting for the
 * test to time out), and include the reported errors in the failure message.
 */
export const waitForFormSuccess = async (
  page: Page,
  success: Locator | string,
  options?: { timeout?: number }
) => {
  const successLocator =
    typeof success === 'string' ? page.getByText(success) : success;
  const formError = getFormErrorAlert(page);

  await expect(successLocator.or(formError).first()).toBeVisible({
    timeout: options?.timeout ?? 30000
  });

  if (await formError.first().isVisible()) {
    const errors = await getFormErrors(page);
    throw new Error(
      `Form submission failed with errors:\n - ${errors.join('\n - ')}`
    );
  }
};

/**
 * Submit the currently open form, and wait for it to complete successfully.
 *
 * - Waits for the form dialog to close (or for the form to report an error)
 * - Fails fast (with the reported errors) if the form returns an error
 * - Then waits for the success indicator (e.g. the 'Item Created' notification)
 *
 * Note: Not suitable for forms which remain open after submission.
 */
export const submitForm = async (
  page: Page,
  success: Locator | string = 'Item Created',
  options?: { button?: string; timeout?: number }
) => {
  const timeout = options?.timeout ?? 30000;
  const button = page.getByRole('button', {
    name: options?.button ?? 'Submit',
    exact: true
  });
  const dialog = page.getByRole('dialog').filter({ has: button });
  const formError = getFormErrorAlert(page);

  await button.click();

  // Wait for the dialog to close, or for the form to report an error.
  // Note: A previous success notification may still be visible, so it cannot
  // be used (on its own) to determine that *this* submission succeeded.
  await expect
    .poll(
      async () => {
        if (await formError.first().isVisible()) return 'error';
        if ((await dialog.count()) === 0) return 'closed';
        return 'pending';
      },
      { timeout, message: 'Form was not closed after submission' }
    )
    .not.toBe('pending');

  if (await formError.first().isVisible()) {
    const errors = await getFormErrors(page);
    throw new Error(
      `Form submission failed with errors:\n - ${errors.join('\n - ')}`
    );
  }

  const successLocator =
    typeof success === 'string' ? page.getByText(success) : success;
  await successLocator.first().waitFor({ timeout });
};

/**
 * Select an option in a tree field (e.g. a stock location or part category).
 *
 * The tree field search is debounced, and the dropdown is re-rendered when the
 * search results arrive - so a click on an option may be lost. Retry until the
 * field actually holds the selected value.
 *
 * @param fieldName - The name of the form field (e.g. 'location')
 * @param search - The text to search for
 * @param option - The (exact) name of the option to select
 * @param expected - The expected field value after selection (defaults to a path ending in the option name)
 */
export const selectTreeFieldOption = async (
  page: Page,
  fieldName: string,
  search: string,
  option: string,
  expected?: string | RegExp
) => {
  const field = page.getByRole('textbox', { name: `tree-field-${fieldName}` });
  const escaped = option.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const expectedValue = expected ?? new RegExp(`(^|/)${escaped}$`);

  await expect(async () => {
    await field.fill(search);

    await page
      .getByRole('option')
      .filter({ has: page.getByText(option, { exact: true }) })
      .first()
      .click({ timeout: 5000 });

    await expect(field).toHaveValue(expectedValue, { timeout: 2500 });
  }).toPass({ timeout: 30000 });
};
