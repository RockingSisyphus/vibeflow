/* Inspect a shared outlet that contains mutually exclusive routes. */
const assert = require("node:assert/strict");
const {createRequire} = require("node:module");
const {pathToFileURL} = require("node:url");
const [manifest, entry] = process.argv.slice(2);
const puppeteer = createRequire(manifest)("puppeteer");

(async () => {
  const browser = await puppeteer.launch({headless:true, args:["--no-sandbox"],
    executablePath:process.env.PUPPETEER_EXECUTABLE_PATH});
  try {
    const page = await browser.newPage();
    await page.goto(pathToFileURL(entry).href);
    const trunk = '.edge-line[stroke="#d14d00"][data-from="choose"]';
    await page.waitForSelector(trunk);
    await page.click('#fit');
    const group = await page.$eval(trunk, path => path.dataset.edgeId);
    await page.click(`g[data-edge-id="${group}"] .edge-label-background`);
    const details = await page.$eval('#details', pane => pane.textContent);
    assert.match(details, /共享出线的分支/);
    assert.doesNotMatch(details, /同时触发的分支/);
    for (const value of ['expanded', 'managed']) assert.ok(details.includes(`group == "${value}"`));

    for (const target of ['square','product','race','offset']) {
      const branch = await page.$eval(`.edge-line[data-from="choose"][data-to="${target}"]`, path => path.dataset.edgeId);
      const label = await page.$eval(`g[data-edge-id="${branch}"] text`, text => text.parentNode.textContent);
      assert.match(label, /说明保留在分支上/);
    }
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error);process.exitCode=1;});
