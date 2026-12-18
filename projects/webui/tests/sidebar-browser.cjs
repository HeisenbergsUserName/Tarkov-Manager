/* Visual regression for the selected sidebar notch in the running local WebUI. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('../.test-runs/browser-tools/node_modules/playwright-core');

const workspaces = ['home', 'items', 'loadouts', 'head', 'market', 'results', 'data'];
const run = path.resolve(__dirname, '../.test-runs/sidebar-notch');
const rounds = [];

async function observe(page, workspace, label) {
  const selected = page.locator(`#sidebar-nav a[data-route="${workspace}"][aria-current="page"]`);
  await selected.waitFor();
  const geometry = await selected.evaluate((link) => {
    const side = document.querySelector('.sidebar').getBoundingClientRect();
    const nav = link.parentElement.parentElement.getBoundingClientRect();
    const row = link.getBoundingClientRect();
    return { edge: side.right, start: nav.top - 4, end: nav.bottom + 4, center: row.top + row.height / 2 };
  });
  const capture = await page.screenshot({ animations: 'disabled' });
  const pixels = await page.evaluate(
    async ({ png, geometry }) => {
      const image = new Image();
      image.src = 'data:image/png;base64,' + png;
      await image.decode();
      // This column lies inside the sidebar edge and outside the selected-row background.
      const x = Math.round(geometry.edge - 10);
      const canvas = document.createElement('canvas');
      canvas.width = 1;
      canvas.height = image.height;
      const context = canvas.getContext('2d', { willReadFrequently: true });
      context.drawImage(image, x, 0, 1, image.height, 0, 0, 1, image.height);
      const sample = context.getImageData(0, 0, 1, image.height).data;
      const rgb = (y) => Array.from(sample.subarray(y * 4, y * 4 + 3));
      const base = rgb(Math.round(geometry.start / 2));
      const runs = [];
      let began = null;
      const stop = Math.ceil(geometry.end);
      for (let y = Math.max(0, Math.floor(geometry.start)); y <= stop; y++) {
        const different =
          y < stop && rgb(y).reduce((sum, value, index) => sum + Math.abs(value - base[index]), 0) > 9;
        if (different && began === null) began = y;
        if (!different && began !== null) {
          if (y - began >= 5) runs.push({ center: (began + y - 1) / 2, length: y - began });
          began = null;
        }
      }
      return runs.sort((a, b) => b.length - a.length);
    },
    { png: capture.toString('base64'), geometry },
  );
  const notch = pixels[0]?.center ?? null;
  const pass = pixels.length === 1 && notch !== null && Math.abs(notch - geometry.center) <= 3;
  rounds.push({ label, workspace, selectedY: geometry.center, notchY: notch, pixels, pass });
  if (['home', 'loadouts', 'data'].includes(label)) fs.writeFileSync(path.join(run, `${label}.png`), capture);
  console.log(`${label}: selected=${geometry.center}, notch=${notch}, ${pass ? 'PASS' : 'FAIL'}`);
}

async function main() {
  fs.mkdirSync(run, { recursive: true });
  const url = process.env.WEBUI_URL || 'http://127.0.0.1:8766/';
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    headless: true,
  });
  try {
    const page = await browser.newPage({ viewport: { width: 2560, height: 1440 }, deviceScaleFactor: 1 });
    await page.goto(url + '#/home', { waitUntil: 'networkidle' });
    for (const workspace of workspaces) {
      if (workspace !== 'home') {
        await page.locator(`#sidebar-nav a[data-route="${workspace}"]`).evaluate((link) => link.click());
      }
      await observe(page, workspace, workspace);
    }
    await page.goBack();
    await observe(page, 'results', 'history-back');
    await page.goForward();
    await observe(page, 'data', 'history-forward');
    await page.goto(url + '#/market', { waitUntil: 'networkidle' });
    await page.reload({ waitUntil: 'networkidle' });
    await observe(page, 'market', 'deep-link-reload');
  } finally {
    await browser.close();
    fs.writeFileSync(path.join(run, 'evidence.json'), JSON.stringify(rounds, null, 2));
  }
  assert.equal(rounds.length, workspaces.length + 3);
  assert(
    rounds.every((round) => round.pass),
    'The rendered notch must follow the selected sidebar row',
  );
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
