/* Expand both kinds of link through the offline viewer's normal controls. */
const assert = require('node:assert/strict');
const {createRequire} = require('node:module');
const {pathToFileURL} = require('node:url');
const [manifest, entry, mode] = process.argv.slice(2);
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
    await page.waitForSelector('[data-call-path="start"]');
    for (const [outer, inner, definition] of [
      ['retry', 'target', 'demo.body'],
      ['single', 'body', 'demo.step'],
    ]) {
      const card = `[data-call-path="${outer}"]`;
      const child = `[data-call-path="${outer}/${inner}"]`;
      const outline = `${card} > .node-card > .expandable-outline`;
      await page.waitForSelector(outline, {visible: true});
      const frame = await page.$eval(outline, element => element.getBoundingClientRect().width);
      const shell = await page.$eval(`${card} > .node-card > .card-outline`,
        element => element.getBoundingClientRect().width);
      assert.ok(frame > shell);
      await page.click('#fit');
      await page.click(card, {button: 'right'});
      await page.waitForSelector('#toggle:not([hidden])');
      await page.click('#toggle');
      await page.waitForSelector(child);
      await page.waitForSelector(`${card} > .expandable-outline`, {visible: true});
      if (outer === 'retry') {
        assert.equal(await page.$('[data-call-path="retry/target/step"]'), null);
        assert.equal(Boolean(await page.$(`${child} .expandable-outline`)), mode !== "collapsed");
        assert.doesNotMatch(await page.$eval('#details', e => e.textContent), /Runs a search step/);
      } else {
        assert.equal(await page.$(`${child} .expandable-outline`), null);
      }
      await page.click('#fit');
      await page.click(child);
      assert.match(await page.$eval('#details', e => e.textContent), new RegExp(definition));
      if (outer === 'retry') {
        await page.click(child, {button: 'right'});
        await page.waitForSelector('#toggle:not([hidden])');
        assert.equal(await page.$eval('#toggle', element => element.disabled), mode === "collapsed");
        if (mode === "collapsed") {
          assert.match(await page.$eval('#details', element => element.textContent), /已配置折叠/);
        } else {
          await page.click('#toggle');
          await page.waitForSelector('[data-call-path="retry/target/step"]');
        }
      }
    }
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error.stack);
  process.exitCode = 1;
});
