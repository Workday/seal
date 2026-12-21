/**
 * Puppeteer page actions for E2E tests.
 * Keeps test callbacks shallow for Sonar cognitive-complexity limits.
 */

async function pageHasTable(page) {
  return page.evaluate(() => !!document.querySelector('table'));
}

async function pageBodyIncludes(page, fragments) {
  return page.evaluate((parts) => {
    const text = document.body.innerText;
    return parts.some((p) => text.includes(p));
  }, fragments);
}

async function hasEnabledButton(page, matchers) {
  return page.evaluate((matchers) => {
    const buttons = [...document.querySelectorAll('button')];
    return buttons.some(
      (b) => !b.disabled && matchers.some((m) => b.textContent.includes(m)),
    );
  }, matchers);
}

async function clickEnabledButton(page, matchers) {
  return page.evaluate((matchers) => {
    const buttons = [...document.querySelectorAll('button')];
    const btn = buttons.find(
      (b) => !b.disabled && matchers.some((m) => b.textContent.includes(m)),
    );
    if (btn) {
      btn.click();
      return true;
    }
    return false;
  }, matchers);
}

async function clickDialogEnabledButton(page, matchers) {
  return page.evaluate((matchers) => {
    const dialog = document.querySelector('[role="dialog"]');
    const scope = dialog || document;
    const buttons = [...scope.querySelectorAll('button')];
    const btn = buttons.find(
      (b) => !b.disabled && matchers.some((m) => b.textContent.includes(m)),
    );
    if (btn) {
      btn.click();
      return true;
    }
    return false;
  }, matchers);
}

async function clickAddCollectionButton(page) {
  return page.evaluate(() => {
    const buttons = [...document.querySelectorAll('button')];
    const btn = buttons.find((b) => b.textContent.toUpperCase().includes('ADD COLLECTION'));
    if (btn) {
      btn.click();
      return true;
    }
    return false;
  });
}

async function buttonLabels(page) {
  return page.evaluate(() =>
    [...document.querySelectorAll('button')].map((b) => b.textContent.trim()),
  );
}

async function hasButtonLabelMatch(page, predicate) {
  const labels = await buttonLabels(page);
  return labels.some(predicate);
}

async function selectCollectionRadio(page, collectionName) {
  return page.evaluate((name) => {
    const rows = [...document.querySelectorAll('table tbody tr')];
    for (const row of rows) {
      if (row.textContent.includes(name)) {
        const radio = row.querySelector('input[type="radio"]');
        if (radio) {
          radio.click();
          return true;
        }
      }
    }
    const firstRadio = document.querySelector('table tbody tr input[type="radio"]');
    if (firstRadio) {
      firstRadio.click();
      return true;
    }
    return false;
  }, collectionName);
}

async function clickFirstMuiSelect(page) {
  const selects = await page.$$('[class*="MuiSelect-select"], select');
  if (selects.length === 0) {
    return false;
  }
  await selects[0].click();
  await page.waitForSelector('[role="listbox"], [role="option"]', { timeout: 3000 }).catch(() => {});
  const firstOption = await page.$('[role="option"]');
  if (firstOption) {
    await firstOption.click();
  }
  return true;
}

async function clickMuiSelectAtIndex(page, index) {
  const selects = await page.$$('[class*="MuiSelect-select"], select, [role="combobox"]');
  if (selects.length <= index) {
    return false;
  }
  await selects[index].click();
  await page.waitForSelector('[role="listbox"]', { timeout: 3000 }).catch(() => {});
  const firstOption = await page.$('[role="option"]');
  if (firstOption) {
    await firstOption.click();
  }
  return true;
}

async function hasScheduleButton(page) {
  return page.evaluate(() => {
    const buttons = [...document.querySelectorAll('button')];
    return buttons.some(
      (b) =>
        b.textContent.includes('Schedule')
        || b.textContent.includes('Cron')
        || b.querySelector('[data-testid="ScheduleIcon"]')
        || b.querySelector('[data-testid="AccessTimeIcon"]'),
    );
  });
}

async function clickScheduleButton(page) {
  return page.evaluate(() => {
    const buttons = [...document.querySelectorAll('button')];
    const btn = buttons.find(
      (b) =>
        (b.textContent.includes('Schedule')
          || b.querySelector('[data-testid="ScheduleIcon"]')
          || b.querySelector('[data-testid="AccessTimeIcon"]'))
        && !b.disabled,
    );
    if (btn) {
      btn.click();
      return true;
    }
    return false;
  });
}

async function clickSuiteTab(page) {
  return page.evaluate(() => {
    const tabs = [...document.querySelectorAll('[role="tab"], button')];
    const tab = tabs.find(
      (t) => t.textContent.includes('Suite') || t.textContent.includes('Suites'),
    );
    if (tab) {
      tab.click();
      return true;
    }
    return false;
  });
}

async function hasDeleteButton(page) {
  return page.evaluate(() => {
    const buttons = [...document.querySelectorAll('button')];
    return buttons.some(
      (b) =>
        b.textContent.includes('Delete')
        || b.querySelector('[data-testid="DeleteIcon"]')
        || b.querySelector('svg[data-testid="DeleteIcon"]'),
    );
  });
}

async function clickDeleteButton(page) {
  return page.evaluate(() => {
    const buttons = [...document.querySelectorAll('button')];
    const btn = buttons.find(
      (b) =>
        (b.textContent.includes('Delete')
          || b.querySelector('[data-testid="DeleteIcon"]')
          || b.querySelector('svg[data-testid="DeleteIcon"]'))
        && !b.disabled,
    );
    if (btn) {
      btn.click();
      return true;
    }
    return false;
  });
}

async function hasEvaluationList(page) {
  return page.evaluate(() =>
  !!(
    document.querySelector('table')
    || document.querySelector('[class*="MuiDataGrid"]')
    || document.querySelector('[class*="list"]')
    || document.querySelector('[role="grid"]')
  ),
  );
}

async function hasSuiteForm(page) {
  return page.evaluate(() =>
  !!(
    document.querySelector('[role="dialog"]')
    || document.querySelector('form')
    || document.body.innerText.includes('Suite Name')
    || document.body.innerText.includes('Create Suite')
  ),
  );
}

async function typeInDialogField(page, index, text) {
  const dialog = await page.$('[role="dialog"]');
  const container = dialog || page;
  const inputs = await container.$$('input[type="text"], textarea');
  if (inputs.length <= index) {
    return false;
  }
  await inputs[index].click({ clickCount: 3 });
  await inputs[index].type(text);
  return true;
}

async function configureScheduleDialogInputs(page) {
  const dialog = await page.$('[role="dialog"]');
  if (!dialog) {
    return false;
  }
  const inputs = await dialog.$$('input[type="text"], input[type="number"], select');
  for (const input of inputs) {
    const type = await input.evaluate((el) => el.type);
    await input.click({ clickCount: 3 });
    if (type === 'number') {
      await input.type('1');
    } else {
      await input.type('0 9 * * 1-5');
    }
  }
  return true;
}

async function clickViewButton(page) {
  return page.evaluate(() => {
    const buttons = [...document.querySelectorAll('button')];
    const btn = buttons.find((b) => b.textContent.includes('VIEW'));
    if (btn) {
      btn.click();
      return true;
    }
    return false;
  });
}

async function hasMuiSelectOrBodyText(page, fragments) {
  return page.evaluate((parts) => {
    if (document.querySelector('[class*="MuiSelect"]')) {
      return true;
    }
    const text = document.body.innerText;
    return parts.some((p) => text.includes(p));
  }, fragments);
}

async function getQnaGenerationStatus(page) {
  return page.evaluate(() => {
    const text = document.body.innerText;
    const buttons = [...document.querySelectorAll('button')];
    const isGenerating = buttons.some(
      (b) =>
        b.disabled
        && (b.textContent.includes('Generate') || b.textContent.includes('Generating')),
    );
    return {
      isGenerating,
      hasGroundTruth: window.location.pathname.includes('ground-truth'),
      hasSuccessText: text.includes('SUCCESS') || text.includes('success'),
      hasError: text.includes('Error') || text.includes('error'),
    };
  });
}

async function hasQuestionSetSelector(page) {
  return page.evaluate(() =>
    !!(
      document.querySelector('[class*="MuiSelect"]')
      || document.querySelector('select')
      || document.querySelector('[role="combobox"]')
      || document.body.innerText.includes('Question Set')
    ),
  );
}

async function hasDataGridOrTable(page) {
  return page.evaluate(() =>
    !!(
      document.querySelector('table')
      || document.querySelector('[class*="spreadsheet"]')
      || document.querySelector('[class*="MuiDataGrid"]')
      || document.querySelector('[role="grid"]')
    ),
  );
}

async function hasTreemapSection(page) {
  return page.evaluate(() =>
    !!(
      document.body.innerText.includes('TreeMap')
      || document.body.innerText.includes('Treemap')
      || document.body.innerText.includes('tree')
      || document.querySelector('svg')
      || document.querySelector('[class*="treemap"]')
    ),
  );
}

async function hasCollectionRowsOrText(page) {
  return page.evaluate(() => {
    const rows = document.querySelectorAll('table tbody tr');
    return rows.length > 0 || document.body.innerText.includes('Collection');
  });
}

async function hasTargetSystems(page) {
  return page.evaluate(() => {
    const text = document.body.innerText;
    return (
      text.includes('WEX')
      || text.includes('Aisera')
      || text.includes('PnP')
      || text.includes('CX')
      || text.includes('Target')
      || !!document.querySelector('[class*="MuiSelect"]')
      || !!document.querySelector('select')
    );
  });
}

async function hasConfigInputs(page) {
  return page.evaluate(() =>
    document.querySelectorAll('input[type="text"], input[type="url"], textarea').length > 0,
  );
}

async function hasTestConnectionButton(page) {
  return hasEnabledButton(page, ['Test', 'Connect']);
}

async function hasReportSelectors(page) {
  return page.evaluate(() =>
    !!(
      document.querySelector('[class*="MuiSelect"]')
      || document.querySelector('select')
      || document.querySelector('[role="combobox"]')
      || document.querySelector('input[type="text"]')
    ),
  );
}

async function hasReportResults(page) {
  return page.evaluate(() =>
    !!(
      document.querySelector('table')
      || document.querySelector('svg')
      || document.querySelector('[class*="chart"]')
      || document.querySelector('[class*="report"]')
    ),
  );
}

async function hasSuiteList(page) {
  return page.evaluate(() => {
    const text = document.body.innerText;
    return (
      text.includes('Suite')
      || !!document.querySelector('table')
      || !!document.querySelector('[class*="list"]')
    );
  });
}

async function clickRunSuiteButton(page) {
  return clickEnabledButton(page, ['Run']);
}

async function clickGenerateReportButton(page) {
  return clickEnabledButton(page, ['Generate', 'Report']);
}

async function hasNavBar(page) {
  return page.evaluate(() =>
    !!(
      document.querySelector('nav')
      || document.querySelector('[class*="shadow-lg"]')
      || document.querySelector('[class*="MuiAppBar"]')
      || document.querySelector('[class*="MuiDrawer"]')
      || document.querySelector('header')
    ),
  );
}

async function getNavButtonFlags(page) {
  return page.evaluate(() => {
    const navTexts = [...document.querySelectorAll('button')].map((b) => b.textContent.trim());
    return {
      hasDataStore: navTexts.some((t) => t.includes('Data Store')),
      hasGroundTruth: navTexts.some((t) => t.includes('Ground Truth')),
      hasEvalStudio: navTexts.some((t) => t.includes('Eval Studio')),
      hasReport: navTexts.some((t) => t.includes('Report')),
    };
  });
}

async function clickNavButton(page, label, { exact = false } = {}) {
  return page.evaluate(
    ({ label, exact }) => {
      const buttons = [...document.querySelectorAll('button')];
      const btn = buttons.find((b) => {
        const text = b.textContent.trim();
        return exact ? text === label : text.includes(label);
      });
      if (btn) {
        btn.click();
        return true;
      }
      return false;
    },
    { label, exact },
  );
}

async function pageReadyState(page) {
  return page.evaluate(() => document.readyState);
}

async function hasBodyContent(page) {
  return page.evaluate(() => document.body.innerText.length > 0);
}

module.exports = {
  pageHasTable,
  pageBodyIncludes,
  hasEnabledButton,
  clickEnabledButton,
  clickDialogEnabledButton,
  clickAddCollectionButton,
  hasButtonLabelMatch,
  selectCollectionRadio,
  clickFirstMuiSelect,
  clickMuiSelectAtIndex,
  hasScheduleButton,
  clickScheduleButton,
  clickSuiteTab,
  hasDeleteButton,
  clickDeleteButton,
  hasEvaluationList,
  hasSuiteForm,
  typeInDialogField,
  configureScheduleDialogInputs,
  hasMuiSelectOrBodyText,
  getQnaGenerationStatus,
  hasQuestionSetSelector,
  hasDataGridOrTable,
  hasTreemapSection,
  hasCollectionRowsOrText,
  hasTargetSystems,
  hasConfigInputs,
  hasTestConnectionButton,
  hasReportSelectors,
  hasReportResults,
  hasSuiteList,
  clickRunSuiteButton,
  clickGenerateReportButton,
  hasNavBar,
  getNavButtonFlags,
  clickNavButton,
  pageReadyState,
  hasBodyContent,
  clickViewButton,
};
