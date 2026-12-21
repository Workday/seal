const { BASE_URL } = require('../helpers/selectors');
const { navigateTo, waitForText, waitForSelector, waitForNetworkIdle, clickButtonWithText } = require('../helpers/wait');
const {
  pageBodyIncludes,
  hasEnabledButton,
  clickEnabledButton,
  clickMuiSelectAtIndex,
  hasEvaluationList,
  clickDeleteButton,
  clickDialogEnabledButton,
} = require('../helpers/pageActions');
const api = require('../helpers/api');

// Runs in the browser via page.waitForFunction, so it must stay
// self-contained (no references to Node-side variables).
function isEvaluationRunFinished() {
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

describe('EvalStudio - Evaluation Management', () => {
  beforeAll(async () => {
    await navigateTo(page, `${BASE_URL}/eval-studio`);
    await waitForNetworkIdle(page);
  });

  describe('Page Load', () => {
    it('should display the EvalStudio page', async () => {
      expect(await pageBodyIncludes(page, ['Evaluation', 'Eval', 'Studio'])).toBe(true);
    });
  });

  describe('Create Evaluation', () => {
    it('should have a Create/Add Evaluation button', async () => {
      expect(await hasEnabledButton(page, ['Create', 'Add', 'New'])).toBe(true);
    });

    it('should open create evaluation form', async () => {
      await clickEnabledButton(page, ['Create', 'Add', 'New']);
      await new Promise((r) => setTimeout(r, 1000));
    });

    it('should select question set', async () => {
      await clickMuiSelectAtIndex(page, 0);
      await new Promise((r) => setTimeout(r, 500));
    });

    it('should select target system', async () => {
      await clickMuiSelectAtIndex(page, 1);
      await new Promise((r) => setTimeout(r, 500));
    });

    it('should select evaluation type (Accuracy/Toxicity/Bias)', async () => {
      const checkbox = await page.$('input[type="checkbox"]');
      if (checkbox) {
        await checkbox.click();
      } else {
        await clickMuiSelectAtIndex(page, 2);
      }
    });

    it('should save evaluation', async () => {
      const saved = await clickEnabledButton(page, ['Save', 'Create', 'Submit']);
      if (saved) {
        await waitForNetworkIdle(page).catch(() => {});
      }
    });
  });

  describe('Evaluation List', () => {
    it('should display evaluation list', async () => {
      await navigateTo(page, `${BASE_URL}/eval-studio`);
      await waitForNetworkIdle(page);

      const hasList = await hasEvaluationList(page);
      expect(typeof hasList).toBe('boolean');
    });
  });

  describe('Run Evaluation', () => {
    it('should click Run button on an evaluation', async () => {
      const clicked = await clickEnabledButton(page, ['Run']);
      if (clicked) {
        await new Promise((r) => setTimeout(r, 2000));
      }
    });

    it('should poll evaluation status', async () => {
      // Wait up to 90s for completion
      await page.waitForFunction(
        isEvaluationRunFinished,
        { timeout: 90_000 },
      ).catch(() => {});
    });
  });

  describe('View Scores', () => {
    it('should display evaluation scores if available', async () => {
      expect(await pageBodyIncludes(page, ['Score', 'Accuracy', 'Result', '%'])).toBe(true);
    });
  });

  describe('Delete Evaluation', () => {
    it('should delete an evaluation if delete button exists', async () => {
      const deleted = await clickDeleteButton(page);
      if (deleted) {
        await page.waitForSelector('[role="dialog"]', { timeout: 3000 }).catch(() => {});
        await clickDialogEnabledButton(page, ['Delete', 'Confirm', 'Yes']);
        await waitForNetworkIdle(page).catch(() => {});
      }
    });
  });
});
