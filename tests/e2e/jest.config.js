module.exports = {
  preset: 'jest-puppeteer',
  testMatch: ['<rootDir>/__tests__/**/*.test.js'],
  testTimeout: 120_000,
  globalSetup: './setup.js',
  globalTeardown: './teardown.js',
};
