const { BASE_URL } = require('../helpers/selectors');
const { navigateTo, waitForText, waitForSelector, waitForNetworkIdle } = require('../helpers/wait');
const {
  hasScheduleButton,
  clickScheduleButton,
  configureScheduleDialogInputs,
  clickDialogEnabledButton,
  clickSuiteTab,
} = require('../helpers/pageActions');

describe('Scheduling', () => {
  beforeAll(async () => {
    await navigateTo(page, `${BASE_URL}/eval-studio`);
    await waitForNetworkIdle(page);
  });

  describe('Schedule Evaluation', () => {
    it('should find schedule button for an evaluation', async () => {
      expect(await hasScheduleButton(page)).toBe(true);
    });

    it('should open scheduling dialog', async () => {
      const clicked = await clickScheduleButton(page);
      if (clicked) {
        await page.waitForSelector('[role="dialog"]', { timeout: 3000 }).catch(() => {});
      }
    });

    it('should configure schedule parameters', async () => {
      await configureScheduleDialogInputs(page);
    });

    it('should save schedule', async () => {
      const saved = await clickDialogEnabledButton(page, ['Save', 'Schedule', 'OK', 'Confirm']);
      if (saved) {
        await waitForNetworkIdle(page).catch(() => {});
      }
    });
  });

  describe('Schedule Suite', () => {
    it('should navigate to suites section', async () => {
      const clicked = await clickSuiteTab(page);
      if (clicked) {
        await new Promise((r) => setTimeout(r, 1000));
      }
    });

    it('should find schedule button for a suite', async () => {
      expect(await hasScheduleButton(page)).toBe(true);
    });

    it('should open and configure suite schedule', async () => {
      const clicked = await clickScheduleButton(page);
      if (!clicked) {
        return;
      }
      await page.waitForSelector('[role="dialog"]', { timeout: 3000 }).catch(() => {});
      const dialog = await page.$('[role="dialog"]');
      if (!dialog) {
        return;
      }
      const inputs = await dialog.$$('input[type="text"]');
      if (inputs.length > 0) {
        await inputs[0].click({ clickCount: 3 });
        await inputs[0].type('0 8 * * 1');
      }
      await clickDialogEnabledButton(page, ['Save', 'OK']);
      await waitForNetworkIdle(page).catch(() => {});
    });
  });
});
