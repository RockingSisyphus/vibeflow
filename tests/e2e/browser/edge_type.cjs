/* Inspect the declared stroke on the rendered edge in the offline review. */
const assert = require("node:assert/strict");
const {createRequire} = require("node:module");
const {pathToFileURL} = require("node:url");
const [manifest, entry] = process.argv.slice(2);
const puppeteer = createRequire(manifest)("puppeteer");

(async () => {
  const browser = await puppeteer.launch({headless: true, args: ["--no-sandbox"],
    executablePath: process.env.PUPPETEER_EXECUTABLE_PATH});
  try {
    const page = await browser.newPage();
    await page.goto(pathToFileURL(entry).href);
    const edge = '.edge-line[data-from="produce"][data-to="consume"]';
    await page.waitForSelector(edge);
    const style = await page.$eval(edge, path => {
      const {stroke, strokeWidth, strokeDasharray} = getComputedStyle(path);
      return {stroke, strokeWidth, strokeDasharray, label: path.querySelector("title").textContent};
    });
    assert.deepEqual(style, {stroke: "rgb(180, 21, 114)", strokeWidth: "4px",
      strokeDasharray: "3px, 2px", label: "Threshold wire\nscaled → math.scaled [math.scaled]"});
    const id = await page.$eval(edge, path => path.dataset.edgeId);
    await page.click(`g[data-edge-id="${id}"] .edge-label-background`);
    const config = await page.$eval('#details', details => Object.fromEntries(
      [...details.querySelectorAll('dt')].filter(item=>['有效配置','原始配置'].includes(item.textContent))
        .map(item=>[item.textContent,item.nextElementSibling.textContent])));
    assert.deepEqual(JSON.parse(config.有效配置), {limit:7});
    assert.deepEqual(JSON.parse(config.原始配置), {limit:6,margin:1});
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error.stack);
  process.exitCode = 1;
});
