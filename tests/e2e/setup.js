const http = require('http');

/** Wait until the FastAPI server responds on :8004 */
function waitForServer(url, timeoutMs = 30_000) {
  const start = Date.now();
  return new Promise((resolve, reject) => {
    const check = () => {
      http
        .get(url, (res) => {
          if (res.statusCode < 500) return resolve();
          if (Date.now() - start > timeoutMs) return reject(new Error(`Server not ready after ${timeoutMs}ms`));
          setTimeout(check, 500);
        })
        .on('error', () => {
          if (Date.now() - start > timeoutMs) return reject(new Error(`Server not ready after ${timeoutMs}ms`));
          setTimeout(check, 500);
        });
    };
    check();
  });
}

module.exports = async function globalSetup(globalConfig) {
  // Run jest-puppeteer's globalSetup
  const puppeteerSetup = require('jest-environment-puppeteer/setup');
  await puppeteerSetup(globalConfig);

  // Verify the dev server is reachable
  console.log('[E2E] Waiting for server at http://localhost:8004 ...');
  await waitForServer('http://localhost:8004/get_collection');
  console.log('[E2E] Server is ready.');
};
