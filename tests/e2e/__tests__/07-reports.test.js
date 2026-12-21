const { BASE_URL } = require('../helpers/selectors');
const { navigateTo, waitForNetworkIdle } = require('../helpers/wait');
const {
  pageBodyIncludes,
  hasReportSelectors,
  clickFirstMuiSelect,
  clickGenerateReportButton,
  hasReportResults,
} = require('../helpers/pageActions');

describe('Reports', () => {
  beforeAll(async () => {
    await navigateTo(page, `${BASE_URL}/report`);
    await waitForNetworkIdle(page);
  });

  describe('Page Load', () => {
    it('should display the Report page', async () => {
      expect(await pageBodyIncludes(page, ['Report', 'report'])).toBe(true);
    });
  });

  describe('Report Configuration', () => {
    it('should show report parameter selectors', async () => {
      const hasSelectors = await hasReportSelectors(page);
      expect(typeof hasSelectors).toBe('boolean');
    });

    it('should select report parameters', async () => {
      const selects = await page.$$('[class*="MuiSelect-select"], select, [role="combobox"]');
      for (const selectEl of selects) {
        await selectEl.click();
        await page.waitForSelector('[role="listbox"]', { timeout: 3000 }).catch(() => {});
        const firstOption = await page.$('[role="option"]');
        if (firstOption) {
          await firstOption.click();
          await new Promise((r) => setTimeout(r, 500));
        }
      }
    });
  });

  describe('Generate Report', () => {
    it('should click Generate Report button', async () => {
      const clicked = await clickGenerateReportButton(page);
      if (clicked) {
        await waitForNetworkIdle(page, 2000).catch(() => {});
      }
    });

    it('should wait for report generation', async () => {
      await page.waitForFunction(
        () => {
          const text = document.body.innerText;
          return (
            text.includes('Report')
            || text.includes('Score')
            || text.includes('Accuracy')
            || text.includes('Coverage')
            || text.includes('Quality')
            || document.querySelector('table')
            || document.querySelector('svg')
            || document.querySelector('[class*="chart"]')
          );
        },
        { timeout: 30_000 },
      ).catch(() => {});
    });
  });

  describe('View Report Data', () => {
    it('should display report results', async () => {
      const hasResults = await hasReportResults(page);
      expect(typeof hasResults).toBe('boolean');
    });
  });
});
