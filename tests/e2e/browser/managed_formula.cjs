/* Read the conditional routes and expand the two managed groups in a real review. */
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
    await page.setViewport({width: 1560, height: 1160, deviceScaleFactor: captures ? 2 : 1});
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(pathToFileURL(entry).href);

    const card = path => `[data-call-path="${path}"]`;
    const line = (from, to, kind) => `.edge-line.edge-${kind}[data-from="${from}"][data-to="${to}"]`;
    const capture = async name => {
      if (captures) await page.screenshot({path: join(captures, name + '.png')});
    };
    const checkShape = async (path, expanded = false) => {
      const shell = expanded ? ' > polygon.call-boundary' : ' > .node-card > polygon.card-outline';
      const outline = await page.waitForSelector(card(path) + shell, {visible: true});
      assert.equal(await outline.evaluate(element => element.points.numberOfItems), 8);
      return outline;
    };
    const expand = async (path, child) => {
      await page.waitForSelector(card(path) + ' > .node-card > .expandable-outline');
      await page.click('#fit');
      await page.click(card(path), {button: 'right'});
      await page.waitForSelector('#toggle:not([hidden])');
      await page.click('#toggle');
      await page.waitForSelector(card(child));
    };

    const recovery = line('check', 'recover', 'conditional');
    await page.waitForSelector(recovery);
    await checkShape('formula');
    await page.click(card('formula'));
    await page.waitForSelector('#scene > polygon.selection-outline', {visible: true});
    if (captures) {
      await page.click('#actual');
      await page.type('#search', 'formula');
      await page.keyboard.press('Enter');
      const path = card('formula') + ' > .node-card > polygon.expandable-outline';
      await page.waitForFunction(selector => {
        const box = document.querySelector(selector)?.getBoundingClientRect();
        const viewport = document.querySelector('#viewport').getBoundingClientRect();
        return box && Math.abs(box.x + box.width / 2 - viewport.x - viewport.width / 2) < 3;
      }, {}, path);
      const frame = await page.$(path);
      const bounds = await frame.boundingBox();
      const margin = 12;
      await page.screenshot({path: join(captures, 'card.png'), clip: {
        x: bounds.x - margin, y: bounds.y - margin,
        width: bounds.width + 2 * margin, height: bounds.height + 2 * margin,
      }});
    }
    await page.waitForSelector(line('check', 'double', 'conditional'));
    const edgeId = await page.$eval(recovery, element => element.dataset.edgeId);
    await page.click('#fit');
    await page.click(`g[data-edge-id="${edgeId}"] .edge-label-background`);
    await page.waitForFunction(() => document.querySelector('#details').innerText.includes('同源调度边关系'));
    const relation = await page.$eval('#details', details => [...details.querySelectorAll('section')]
      .find(section => section.querySelector('h4')?.textContent === '同源调度边关系').textContent);
    assert.match(relation, /double.*method != 'recovery'.*互斥/);
    await capture('overview');

    await expand('formula', 'formula/target');
    await checkShape('formula', true);
    assert.equal(await page.$(card('formula/target/fast')), null);
    await expand('formula/target', 'formula/target/fast');
    assert.ok(await page.$(card('formula/target') + ' > rect.call-boundary'));
    await page.waitForSelector(line('formula/target/begin', 'formula/target/slow', 'parallel'));
    await page.click('#fit');
    await capture('outer');

    const slow = 'formula/target/slow';
    const terms = slow + '/terms';
    await expand(slow, terms);
    await checkShape(terms);
    await expand(terms, terms + '/target');
    await checkShape(terms, true);
    await expand(terms + '/target', terms + '/target/backup');
    const group = terms + '/target';
    for (const task of ['fast', 'slow', 'backup']) {
      await page.waitForSelector(line(group + '/begin', group + '/' + task, 'parallel'));
      await page.waitForSelector(line(group + '/' + task, group + '/done', 'parallel'));
    }
    if (captures) {
      await page.setViewport({width: 1760, height: 2040});
      await page.click('#fit');
      await capture('nested');
    }
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error.stack);
  process.exitCode = 1;
});
