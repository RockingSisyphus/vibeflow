/* Open the real review, inspect both groups and expand the managed call. */
const assert = require('node:assert/strict');
const {createRequire} = require('node:module');
const {join} = require('node:path');
const {pathToFileURL} = require('node:url');
const [manifest, entry, captures] = process.argv.slice(2);
const puppeteer = createRequire(manifest)('puppeteer');

(async () => {
  const browser = await puppeteer.launch({
    headless: true, args: ['--no-sandbox'],
    executablePath: process.env.PUPPETEER_EXECUTABLE_PATH,
  });
  try {
    const page = await browser.newPage();
    await page.setViewport({width: 1680, height: 1120});
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(pathToFileURL(entry).href);
    const card = path => `[data-call-path="${path}"]`;
    const route = to => `.edge-line[stroke="#006d77"][data-from="choose"][data-to="${to}"]`;
    const trunk = condition => `.edge-line[stroke="#623da2"][data-from="choose"][data-dispatch-when="${condition}"]`;
    const clickLabel = async (selector, labelClass) => {
      const id = await page.$eval(selector, element => element.dataset.edgeId);
      await page.click(`g[data-edge-id="${id}"] .${labelClass}`);
      await page.waitForFunction(edge => document.querySelector(`.edge-selected[data-edge-id="${edge}"]`), {}, id);
    };
    const readRelations = async to => {
      await clickLabel(route(to), 'edge-label-background');
      return page.$eval('#details', details => {
        const section = [...details.querySelectorAll('section')]
          .find(part => part.querySelector('h4')?.textContent === '同源调度边关系');
        return [...section.querySelectorAll('article')].map(row => [...row.querySelectorAll('dd')].map(item => item.textContent));
      });
    };
    const capture = async name => {
      if (captures) await page.screenshot({path: join(captures, name + '.png')});
    };
    for (const to of ['square', 'product', 'race', 'offset']) await page.waitForSelector(route(to));
    const conditions = ["group == 'expanded'", "group == 'managed'"];
    for (const condition of conditions) await page.waitForSelector(trunk(condition));
    assert.equal(await page.$$eval('.edge-label-background[stroke="#623da2"]', labels => labels.length), 2);
    await page.click('#fit');
    await capture('groups');
    await clickLabel(trunk(conditions[1]), 'edge-label-background');
    assert.deepEqual(await page.$$eval('.edge-selected[data-to]', lines => lines.map(line => line.dataset.to).sort()),
      ['offset', 'race']);
    assert.match(await page.$eval('#details', details => details.innerText), /共享出线的分支/);
    assert.deepEqual(await page.$$eval('#details section article strong', labels => labels.map(label => label.textContent).sort()),
      ['取常数 3', '并发择优']);
    await capture('selection');
    assert.deepEqual(await readRelations('square'), [
      ['product', "group == 'expanded'", '可同时触发'],
      ['race', "group == 'managed'", '互斥'],
      ['offset', "group == 'managed'", '互斥'],
    ]);
    assert.deepEqual(await readRelations('race'), [
      ['square', "group == 'expanded'", '互斥'],
      ['product', "group == 'expanded'", '互斥'],
      ['offset', "group == 'managed'", '可同时触发'],
    ]);
    for (const [path, child] of [['race', 'race/target'], ['race/target', 'race/target/fast']]) {
      await page.click('#fit');
      await page.click(card(path), {button: 'right'});
      await page.waitForSelector('#toggle:not([hidden])');
      await page.click('#toggle');
      await page.waitForSelector(card(child));
    }
    await page.waitForSelector(card('race') + ' > polygon.call-boundary');
    await page.waitForSelector('.edge-line[stroke="#006d77"][data-from="race/target/begin"][data-to="race/target/slow"]');
    const management = '.edge-line[data-edge-kind="vibeflow.edge.concurrent_manages"][data-from="race"]';
    await page.waitForSelector(management);
    assert.deepEqual(await page.$$eval(management, lines => lines.map(line => [
      line.dataset.to, getComputedStyle(line).strokeDasharray,
    ]).sort()), [['race/target/fast', '6px, 4px'], ['race/target/slow', '6px, 4px']]);
    await page.click('#fit');
    await capture('expanded');
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error.stack);
  process.exitCode = 1;
});
