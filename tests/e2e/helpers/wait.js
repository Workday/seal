/**
 * Wait utilities for Puppeteer E2E tests.
 */

/** Wait for network to be idle (no requests for `idleTime` ms) */
async function waitForNetworkIdle(page, idleTime = 500) {
  await page.waitForNetworkIdle({ idleTime });
}

/** Wait for an element matching selector to appear and return it */
async function waitForSelector(page, selector, timeout = 10_000) {
  return page.waitForSelector(selector, { visible: true, timeout });
}

/** Wait for text to appear anywhere on the page */
async function waitForText(page, text, timeout = 10_000) {
  await page.waitForFunction(
    (t) => document.body.innerText.includes(t),
    { timeout },
    text,
  );
}

/** Wait for text to disappear from the page */
async function waitForTextGone(page, text, timeout = 10_000) {
  await page.waitForFunction(
    (t) => !document.body.innerText.includes(t),
    { timeout },
    text,
  );
}

/** Click a button that contains specific text */
async function clickButtonWithText(page, text, timeout = 10_000) {
  await page.waitForFunction(
    (t) => {
      const buttons = [...document.querySelectorAll('button')];
      return buttons.some((b) => b.textContent.includes(t) && !b.disabled);
    },
    { timeout },
    text,
  );
  await page.evaluate((t) => {
    const buttons = [...document.querySelectorAll('button')];
    const btn = buttons.find((b) => b.textContent.includes(t) && !b.disabled);
    if (btn) btn.click();
  }, text);
}

/** Select an option from a MUI Select by its visible text */
async function selectMuiOption(page, selectSelector, optionText) {
  await page.click(selectSelector);
  await page.waitForSelector('[role="listbox"]', { visible: true });
  await page.evaluate((text) => {
    const options = [...document.querySelectorAll('[role="option"]')];
    const opt = options.find((o) => o.textContent.includes(text));
    if (opt) opt.click();
  }, optionText);
  // Wait for listbox to close
  await page.waitForFunction(
    () => !document.querySelector('[role="listbox"]'),
    { timeout: 5000 },
  ).catch(() => {}); // may already be closed
}

/** Type into a MUI TextField (clears first) */
async function typeIntoField(page, selector, text) {
  const el = await page.waitForSelector(selector, { visible: true });
  await el.click({ clickCount: 3 }); // select all
  await el.type(text);
}

/** Upload a file via a hidden input[type=file] */
async function uploadFile(page, inputSelector, filePath) {
  const input = await page.waitForSelector(inputSelector, { timeout: 5000 });
  await input.uploadFile(filePath);
}

/** Navigate and wait for the page to settle */
async function navigateTo(page, url) {
  await page.goto(url, { waitUntil: 'networkidle0', timeout: 30_000 });
}

/** Retry an async fn until it succeeds or times out */
async function retry(fn, { timeout = 30_000, interval = 1000 } = {}) {
  const start = Date.now();
  let lastError;
  while (Date.now() - start < timeout) {
    try {
      return await fn();
    } catch (err) {
      lastError = err;
      await new Promise((r) => setTimeout(r, interval));
    }
  }
  throw lastError;
}

module.exports = {
  waitForNetworkIdle,
  waitForSelector,
  waitForText,
  waitForTextGone,
  clickButtonWithText,
  selectMuiOption,
  typeIntoField,
  uploadFile,
  navigateTo,
  retry,
};
