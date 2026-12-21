module.exports = async function globalTeardown(globalConfig) {
  const puppeteerTeardown = require('jest-environment-puppeteer/teardown');
  await puppeteerTeardown(globalConfig);
  console.log('[E2E] Teardown complete.');
};
