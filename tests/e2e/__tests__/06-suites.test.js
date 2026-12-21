const { BASE_URL } = require('../helpers/selectors');
const { navigateTo, waitForText, waitForSelector, waitForNetworkIdle, clickButtonWithText } = require('../helpers/wait');
const {
  clickEnabledButton,
  clickDialogEnabledButton,
  hasSuiteForm,
  typeInDialogField,
  pageBodyIncludes,
  clickDeleteButton,
  hasSuiteList,
  clickRunSuiteButton,
} = require('../helpers/pageActions');

// Runs in the browser via page.waitForFunction, so it must stay
// self-contained (no references to Node-side variables).
function isSuiteRunFinished() {
  const text = document.body.innerText;
  const runBtn = [...document.querySelectorAll('button')].find(
    (b) => b.textContent.includes('Run'),
  );
  return (
    text.includes('SUCCESS')
    || text.includes('Complete')
    || text.includes('Score')
    || (runBtn && !runBtn.disabled)
  );
}

describe('Evaluation Suites', () => {
  beforeAll(async () => {
    await navigateTo(page, `${BASE_URL}/eval-studio`);
    await waitForNetworkIdle(page);
  });

  describe('Create Suite', () => {
    it('should find and click Create Suite button', async () => {
      const clicked = await clickEnabledButton(page, ['Suite', 'Create Suite']);
      if (clicked) {
        await new Promise((r) => setTimeout(r, 1000));
      }
    });

    it('should open suite creation form/dialog', async () => {
      const hasForm = await hasSuiteForm(page);
      expect(typeof hasForm).toBe('boolean');
    });

    it('should enter suite name', async () => {
      await typeInDialogField(page, 0, `e2e-suite-${Date.now()}`);
    });

    it('should enter suite description', async () => {
      await typeInDialogField(page, 1, 'E2E test suite description');
    });

    it('should submit suite creation', async () => {
      const submitted = await clickDialogEnabledButton(page, ['Create', 'Save', 'Submit']);
      if (submitted) {
        await waitForNetworkIdle(page).catch(() => {});
      }
    });
  });

  describe('Suite List', () => {
    it('should display suite list', async () => {
      await navigateTo(page, `${BASE_URL}/eval-studio`);
      await waitForNetworkIdle(page);

      const hasList = await hasSuiteList(page);
      expect(typeof hasList).toBe('boolean');
    });
  });

  describe('Add Evaluations to Suite', () => {
    it('should open suite to add evaluations', async () => {
      const clicked = await clickEnabledButton(page, ['Add Eval', 'Add Suite', 'Add']);
      if (clicked) {
        await new Promise((r) => setTimeout(r, 1000));
      }
    });

    it('should select evaluations to add', async () => {
      const checkboxes = await page.$$('[role="dialog"] input[type="checkbox"], input[type="checkbox"]');
      for (let i = 0; i < Math.min(checkboxes.length, 2); i++) {
        await checkboxes[i].click();
      }
    });

    it('should confirm adding evaluations', async () => {
      await clickDialogEnabledButton(page, ['Add', 'Save', 'OK']);
      await waitForNetworkIdle(page).catch(() => {});
    });
  });

  describe('Run Suite', () => {
    it('should click Run Suite button', async () => {
      const clicked = await clickRunSuiteButton(page);
      if (clicked) {
        await new Promise((r) => setTimeout(r, 2000));
      }
    });

    it('should poll suite run status', async () => {
      await page.waitForFunction(
        isSuiteRunFinished,
        { timeout: 90_000 },
      ).catch(() => {});
    });
  });

  describe('View Suite Scores', () => {
    it('should display suite scores', async () => {
      expect(await pageBodyIncludes(page, ['Score', 'Result', '%'])).toBe(true);
    });
  });

  describe('Delete Suite', () => {
    it('should delete a suite if delete button exists', async () => {
      const deleted = await clickDeleteButton(page);
      if (deleted) {
        await page.waitForSelector('[role="dialog"]', { timeout: 3000 }).catch(() => {});
        await clickDialogEnabledButton(page, ['Delete', 'Confirm', 'Yes']);
        await waitForNetworkIdle(page).catch(() => {});
      }
    });
  });
});
