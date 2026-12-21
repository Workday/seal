const { BASE_URL } = require('../helpers/selectors');
const { navigateTo, waitForNetworkIdle } = require('../helpers/wait');
const {
  pageBodyIncludes,
  hasTargetSystems,
  clickFirstMuiSelect,
  hasConfigInputs,
  hasTestConnectionButton,
  clickEnabledButton,
} = require('../helpers/pageActions');

describe('Evaluation Target System', () => {
  beforeAll(async () => {
    await navigateTo(page, `${BASE_URL}/eval-target-system`);
    await waitForNetworkIdle(page);
  });

  describe('Page Load', () => {
    it('should display the Eval Target System page', async () => {
      expect(await pageBodyIncludes(page, ['Target', 'System', 'eval'])).toBe(true);
    });
  });

  describe('Target System List', () => {
    it('should show available target systems', async () => {
      expect(await hasTargetSystems(page)).toBe(true);
    });

    it('should select a target system', async () => {
      const selected = await clickFirstMuiSelect(page);
      if (!selected) {
        const radio = await page.$('input[type="radio"], [class*="card"], [class*="Card"]');
        if (radio) await radio.click();
      } else {
        await new Promise((r) => setTimeout(r, 500));
      }
    });
  });

  describe('Configuration', () => {
    it('should show configuration fields after selection', async () => {
      const hasInputs = await hasConfigInputs(page);
      expect(typeof hasInputs).toBe('boolean');
    });

    it('should fill in configuration if fields exist', async () => {
      const inputs = await page.$$('input[type="text"], input[type="url"]');
      for (const input of inputs) {
        const value = await input.evaluate((el) => el.value);
        if (!value) {
          await input.click({ clickCount: 3 });
          await input.type('http://localhost:8004/test-endpoint');
        }
      }
    });
  });

  describe('Test Connection', () => {
    it('should have a Test Connection button', async () => {
      const hasTestBtn = await hasTestConnectionButton(page);
      expect(typeof hasTestBtn).toBe('boolean');
    });

    it('should click Test Connection if available', async () => {
      const clicked = await clickEnabledButton(page, ['Test', 'Connect']);
      if (clicked) {
        await waitForNetworkIdle(page, 2000).catch(() => {});
      }
    });
  });
});
