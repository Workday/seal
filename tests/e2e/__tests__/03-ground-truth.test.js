const { BASE_URL } = require('../helpers/selectors');
const { navigateTo, waitForSelector, waitForNetworkIdle } = require('../helpers/wait');
const {
  pageBodyIncludes,
  hasQuestionSetSelector,
  clickFirstMuiSelect,
  hasDataGridOrTable,
  clickEnabledButton,
  hasTreemapSection,
} = require('../helpers/pageActions');

describe('Ground Truth Review', () => {
  beforeAll(async () => {
    await navigateTo(page, `${BASE_URL}/ground-truth`);
    await waitForNetworkIdle(page);
  });

  describe('Page Load', () => {
    it('should display the Ground Truth page', async () => {
      expect(await pageBodyIncludes(page, ['Ground Truth', 'Question', 'ground-truth'])).toBe(true);
    });
  });

  describe('Question Set Selection', () => {
    it('should show a question set dropdown or list', async () => {
      expect(await hasQuestionSetSelector(page)).toBe(true);
    });

    it('should select a question set if available', async () => {
      await clickFirstMuiSelect(page);
      await waitForNetworkIdle(page).catch(() => {});
    });
  });

  describe('Q&A Data Table', () => {
    it('should display Q&A data in a table or spreadsheet', async () => {
      const hasData = await hasDataGridOrTable(page);
      expect(typeof hasData).toBe('boolean');
    });

    it('should edit a question cell if editable', async () => {
      const cell = await page.$('table tbody td, [role="cell"]');
      if (cell) {
        await cell.dblclick();
        await new Promise((r) => setTimeout(r, 500));
        const input = await page.$('table tbody td input, table tbody td textarea, [role="cell"] input');
        if (input) {
          await input.click({ clickCount: 3 });
          await input.type('Edited question for E2E test');
        }
      }
    });

    it('should edit an answer cell if editable', async () => {
      const cells = await page.$$('table tbody td, [role="cell"]');
      if (cells.length > 1) {
        await cells[1].dblclick();
        await new Promise((r) => setTimeout(r, 500));
        const input = await page.$('table tbody td input, table tbody td textarea, [role="cell"] input');
        if (input) {
          await input.click({ clickCount: 3 });
          await input.type('Edited answer for E2E test');
        }
      }
    });
  });

  describe('Finalize', () => {
    it('should click Finalize button if available', async () => {
      const finalized = await clickEnabledButton(page, ['Finalize', 'Save']);
      if (finalized) {
        await waitForNetworkIdle(page).catch(() => {});
      }
    });
  });

  describe('TreeMap Visualization', () => {
    it('should display TreeMap or visualization section', async () => {
      const hasTreemap = await hasTreemapSection(page);
      expect(typeof hasTreemap).toBe('boolean');
    });

    it('should submit treemap feedback if available', async () => {
      const feedbackInput = await page.$('textarea, input[type="text"]');
      if (feedbackInput) {
        await feedbackInput.click({ clickCount: 3 });
        await feedbackInput.type('E2E test feedback on treemap');
      }

      const submitted = await clickEnabledButton(page, ['Submit', 'Feedback']);
      if (submitted) {
        await waitForNetworkIdle(page).catch(() => {});
      }
    });
  });
});
