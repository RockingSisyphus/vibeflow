/* Read the labels and styles from actual offline reviews. */
const {createRequire} = require('node:module');
const {pathToFileURL} = require('node:url');
const assert = require('node:assert/strict');
const [manifest, ...entries] = process.argv.slice(2);
const puppeteer = createRequire(manifest)('puppeteer');

(async () => {
  const browser = await puppeteer.launch({
    headless: true, args: ['--no-sandbox'],
    executablePath: process.env.PUPPETEER_EXECUTABLE_PATH,
  });
  try {
    const page = await browser.newPage();
    await page.setViewport({width: 1500, height: 1000});
    const expectations = [
      ['conditional', '互斥分流'],
      ['parallel', '并发分发'],
      ['possible', '可能同时触发'],
      ['conditional', '条件：choice == true'],
    ];
    for (const [index, [kind, label]] of expectations.entries()) {
      await page.goto(pathToFileURL(entries[index]).href);
      const edge = '.edge-line[data-from="choose"][data-to="side"]';
      await page.waitForSelector(edge);
      const id = await page.$eval(edge, (element, kind) => {
        if (!element.classList.contains('edge-' + kind)) return null;
        return element.dataset.edgeId;
      }, kind);
      assert.ok(id, 'expected ' + kind + ' styling on the route');
      const text = await page.$eval(`g[data-edge-id="${id}"]`, element => element.textContent);
      assert.ok(text.includes(label), text);
      const conditionStroke = await page.$eval(`g[data-edge-id="${id}"] rect`,
        element => getComputedStyle(element).stroke);
      assert.equal(conditionStroke, 'rgb(98, 61, 162)');
      const data = '.edge-line[data-from="end"][data-to="choose"]';
      const dataId = await page.$eval(data, element => {
        return getComputedStyle(element).strokeDasharray === '7px, 5px' ? element.dataset.edgeId : null;
      });
      assert.ok(dataId, 'the conditional data edge keeps its dashed line');
      const dataConditionStroke = await page.$eval(`g[data-edge-id="${dataId}"] rect`,
        element => getComputedStyle(element).stroke);
      assert.equal(dataConditionStroke, conditionStroke);
    }
    await page.goto(pathToFileURL(entries[expectations.length]).href);
    await page.waitForSelector('#entry option[value="main"]');
    await page.select('#entry', 'main');
    await page.waitForSelector('[data-call-path="other_start"]', {hidden: true});
    const side = '.edge-line.edge-parallel[data-from="choose"][data-to="side"]';
    await page.waitForSelector(side);
    const sideId = await page.$eval(side, element => element.dataset.edgeId);
    await page.click('#fit');
    await page.click(`g[data-edge-id="${sideId}"] .edge-label-background`);
    await page.waitForFunction(() => document.querySelector('#details')?.innerText.includes('同源调度边关系'));
    const relations = await page.$eval('#details', details => {
      const section = [...details.querySelectorAll('section')].find(part => part.querySelector('h4').textContent === '同源调度边关系');
      return [...section.querySelectorAll('article')].map(row => [...row.querySelectorAll('dd')].map(item => item.textContent));
    });
    assert.deepEqual(relations, [
      ['end', 'choice == false', '互斥'],
      ['notify', '无条件', '可同时触发'],
    ]);
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error.stack);
  process.exitCode = 1;
});
