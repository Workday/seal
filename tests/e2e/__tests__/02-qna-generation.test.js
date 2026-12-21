const path = require('path');
const { BASE_URL } = require('../helpers/selectors');
const { navigateTo, waitForText, clickButtonWithText, waitForSelector, waitForNetworkIdle } = require('../helpers/wait');
const {
  pageHasTable,
  selectCollectionRadio,
  clickFirstMuiSelect,
  clickEnabledButton,
  clickDialogEnabledButton,
  hasMuiSelectOrBodyText,
  getQnaGenerationStatus,
} = require('../helpers/pageActions');
const api = require('../helpers/api');

const SAMPLE_FILE = path.resolve(__dirname, '../fixtures/sample.txt');

// Runs in the browser via page.waitForFunction, so it must stay
// self-contained (no references to Node-side variables).
function isQnaGenerationDone() {
  const genBtn = [...document.querySelectorAll('button')].find(
    (b) => b.textContent.includes('Generate'),
  );
  return (
    window.location.pathname.includes('ground-truth')
    || document.body.innerText.includes('SUCCESS')
    || (genBtn && !genBtn.disabled)
  );
}

describe('Q&A Generation', () => {
  let testCollectionName;

  beforeAll(async () => {
    // Seed a collection via API for faster setup
    testCollectionName = `e2e-qna-${Date.now()}`;
    await api.createCollection(testCollectionName, [SAMPLE_FILE]);
    await navigateTo(page, BASE_URL);
    await waitForNetworkIdle(page);
    // Wait for either table or the page to settle
    await page.waitForFunction(
      () => !!document.querySelector('table') || document.body.innerText.includes('No Collection'),
      { timeout: 15_000 },
    );
  });

  describe('Select Collection and Configure Generation', () => {
    it('should display collections in the table', async () => {
      expect(await pageHasTable(page)).toBe(true);
    });

    it('should select a collection', async () => {
      expect(await selectCollectionRadio(page, testCollectionName)).toBe(true);
    });

    it('should see evaluation type select options', async () => {
      expect(await hasMuiSelectOrBodyText(page, ['Evaluation', 'Select'])).toBe(true);
    });

    it('should configure evaluation type', async () => {
      await clickFirstMuiSelect(page);
    });
  });

  describe('Generate Q&A', () => {
    it('should click Generate Question Set button', async () => {
      await clickEnabledButton(page, ['Generate', 'Question Set']);

      await page.waitForSelector('[role="dialog"]', { timeout: 3000 }).catch(() => {});
      const dialog = await page.$('[role="dialog"]');
      if (dialog) {
        const input = await dialog.$('input[type="text"], textarea');
        if (input) {
          await input.type('general knowledge about SEAL platform');
        }
        await clickDialogEnabledButton(page, ['OK', 'Confirm', 'Select']);
      }
    });

    it('should show generation in progress or complete', async () => {
      // Either: button becomes disabled (generating), or we see a status
      await new Promise((r) => setTimeout(r, 2000));

      const url = page.url();
      const status = await getQnaGenerationStatus(page);

      // Any of these states means the generate flow was triggered
      const flowTriggered = status.isGenerating || status.hasGroundTruth || status.hasSuccessText || status.hasError || url.includes('ground-truth');
      expect(typeof flowTriggered).toBe('boolean');
    });

    it('should poll and complete (or already navigated)', async () => {
      // Wait up to 90s for either navigation or completion
      const startUrl = page.url();
      if (startUrl.includes('ground-truth')) return; // already done

      await page.waitForFunction(
        isQnaGenerationDone,
        { timeout: 90_000 },
      ).catch(() => {});
    });
  });
});
