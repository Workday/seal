module.exports = {
  launch: {
    headless: process.env.HEADLESS !== 'false',
    args: ['--no-sandbox', '--disable-setuid-sandbox', '--window-size=1440,900'],
    defaultViewport: { width: 1440, height: 900 },
    slowMo: process.env.SLOWMO ? parseInt(process.env.SLOWMO) : 0,
  },
  server: undefined, // we start the server separately
};
