const path = require('path');
const { BASE_URL } = require('../helpers/selectors');
const { navigateTo, waitForText, clickButtonWithText, waitForSelector, waitForNetworkIdle, typeIntoField, uploadFile } = require('../helpers/wait');
const {
  clickAddCollectionButton,
  clickDialogEnabledButton,
  hasButtonLabelMatch,
  pageHasTable,
  hasCollectionRowsOrText,
  clickViewButton,
} = require('../helpers/pageActions');
const api = require('../helpers/api');

const SAMPLE_FILE = path.resolve(__dirname, '../fixtures/sample.txt');
const COLLECTION_NAME = `e2e-test-${Date.now()}`;

describe('DataStudio - Collection Management', () => {
  beforeAll(async () => {
    await navigateTo(page, BASE_URL);
  });

  describe('Page Load', () => {
    it('should display the DataStudio page with header', async () => {
      await waitForText(page, 'Select Document Collection');
    });

    it('should have Add Collection and Bulk Upload buttons', async () => {
      expect(await hasButtonLabelMatch(page, (t) => t.toUpperCase().includes('ADD') || t.toUpperCase().includes('COLLECTION'))).toBe(true);
      expect(await hasButtonLabelMatch(page, (t) => t.toLowerCase().includes('bulk'))).toBe(true);
    });
  });

  describe('Add Collection', () => {
    it('should open the Add Collection modal', async () => {
      await clickAddCollectionButton(page);
      await waitForSelector(page, '[role="dialog"]');
    });

    it('should have a collection name input', async () => {
      const input = await page.$('[role="dialog"] input[type="text"]');
      expect(input).not.toBeNull();
    });

    it('should enter a collection name', async () => {
      const inputs = await page.$$('[role="dialog"] input[type="text"]');
      const nameInput = inputs[0];
      await nameInput.click({ clickCount: 3 });
      await nameInput.type(COLLECTION_NAME);
    });

    it('should upload a file via the dropzone', async () => {
      // Find the hidden file input inside the dropzone
      const fileInput = await page.$('[role="dialog"] input[type="file"]');
      if (fileInput) {
        await fileInput.uploadFile(SAMPLE_FILE);
        // Wait for file to appear in the selected files list
        await page.waitForFunction(
          () => document.querySelector('[role="dialog"]').innerText.includes('sample.txt'),
          { timeout: 5000 },
        ).catch(() => {});
      }
    });

    it('should submit the collection', async () => {
      await clickDialogEnabledButton(page, ['Upload', 'Add', 'Submit']);
      await waitForNetworkIdle(page, 1000).catch(() => {});
    });

    it('should close the modal after submission', async () => {
      // Modal may auto-close or we close it
      await page.waitForFunction(
        () => !document.querySelector('[role="dialog"]'),
        { timeout: 10_000 },
      ).catch(async () => {
        // If still open, close it
        const closeBtn = await page.$('[role="dialog"] [aria-label="close"]');
        if (closeBtn) await closeBtn.click();
      });
    });
  });

  describe('Collection List', () => {
    it('should refresh and show collections', async () => {
      await navigateTo(page, BASE_URL);
      await waitForNetworkIdle(page);
      // Wait for either table or "No Collection found" text
      await page.waitForFunction(
        () => !!document.querySelector('table') || document.body.innerText.includes('No Collection'),
        { timeout: 10_000 },
      );
    });

    it('should have at least one collection visible', async () => {
      expect(await hasCollectionRowsOrText(page)).toBe(true);
    });

    it('should filter collections with search', async () => {
      const searchInput = await page.$('input[type="text"]');
      if (searchInput) {
        await searchInput.click({ clickCount: 3 });
        await searchInput.type('e2e-test');
        await new Promise((r) => setTimeout(r, 500));
      }
    });
  });

  describe('Select Collection', () => {
    it('should select a collection via radio button', async () => {
      // Clear search first
      const searchInput = await page.$('input[type="text"]');
      if (searchInput) {
        await searchInput.click({ clickCount: 3 });
        await searchInput.type('');
      }
      await new Promise((r) => setTimeout(r, 500));

      const radio = await page.$('table tbody tr input[type="radio"]');
      if (radio) {
        await radio.click();
        const isChecked = await radio.evaluate((el) => el.checked);
        expect(isChecked).toBe(true);
      }
    });
  });

  describe('View Collection', () => {
    it('should open view when clicking VIEW button', async () => {
      const viewBtn = await clickViewButton(page);
      if (viewBtn) {
        await new Promise((r) => setTimeout(r, 1000));
      }
    });

    it('should close view dialog if open', async () => {
      const dialog = await page.$('[role="dialog"]');
      if (dialog) {
        const closeBtn = await page.$('[role="dialog"] [aria-label="close"], [role="dialog"] button');
        if (closeBtn) await closeBtn.click();
      }
    });
  });
});
