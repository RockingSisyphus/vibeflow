/* Inspect both expansions of the same Nodeset in the offline preview. */
const assert = require('node:assert/strict');
const {createRequire} = require('node:module');
const {pathToFileURL} = require('node:url');
const [manifest, entry] = process.argv.slice(2);
const puppeteer = createRequire(manifest)('puppeteer');

(async () => {
  const browser = await puppeteer.launch({
    headless: true, args: ['--no-sandbox'],
    executablePath: process.env.PUPPETEER_EXECUTABLE_PATH,
  });
  try {
    const page = await browser.newPage();
    await page.setViewport({width: 1500, height: 1000});
    await page.goto(pathToFileURL(entry).href);
    for (const [call, locked] of [['locked', true], ['unlocked', false]]) {
      const selector = `[data-call-path="${call}"]`;
      const child = `[data-call-path="${call}/choose"]`;
      await page.waitForSelector(selector);
      await page.click('#fit');
      await page.click(selector, {button: 'right'});
      await page.waitForSelector('#toggle:not([hidden])');
      await page.click('#toggle');
      await page.waitForSelector(child);
      await page.click('#fit');
      await page.click(child);
      const details = await page.$eval('#details', element => element.textContent);
      assert.ok(details.includes('choose'), details);
      assert.equal(details.includes('demo.scope'), locked, details);
    }
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error.stack);
  process.exitCode = 1;
});
