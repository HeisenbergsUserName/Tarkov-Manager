/* Uses only a local temporary database prepared by check_command_matrix.py --browser. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('../.test-runs/browser-tools/node_modules/playwright-core');
const url = process.env.WEBUI_URL,
  dir = process.env.TEST_FOLDER;
assert(dir && /^http:\/\/127\.0\.0\.1:\d+\/$/.test(url), 'Run check_command_matrix.py --browser');
const shots = path.resolve(__dirname, '../.test-runs/ui-preview');
fs.mkdirSync(shots, { recursive: true });
async function main() {
  const browser = await chromium.launch({
    executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
    headless: true,
  });
  try {
    const page = await browser.newPage({ viewport: { width: 2560, height: 1440 }, locale: 'zh-CN' });
    page.setDefaultTimeout(9500);
    const errors = [],
      requests = [];
    page.on('pageerror', (err) => errors.push(err.message));
    page.on('request', (req) => {
      if (req.url().startsWith('http') && !req.url().startsWith(url)) errors.push('external request');
      if (req.method() === 'POST' && req.url() === url + 'api/jobs') requests.push(req.postDataJSON().command);
    });
    const el = (s) => page.locator(s).first();
    const activate = (s) => el(s).evaluate((node) => node.click());
    const set = (s, v) =>
      el(s).evaluate((node, value) => {
        node.focus();
        node.value = value;
        node.dispatchEvent(new Event('input', { bubbles: true }));
        node.dispatchEvent(new Event('change', { bubbles: true }));
      }, v);
    const pick = async (k, q = '') => {
      const group = '[data-picker="' + k + '"]';
      await set(group + ' input[type=search]', q);
      await el(group + ' [role=option]').waitFor();
      await activate(group + ' [role=option]');
    };
    const route = async (hash, selector) => {
      await page.evaluate((value) => {
        location.hash = '#/' + value;
      }, hash);
      await el(selector).waitFor({ state: 'attached' });
    };
    async function submit(cmd, selector = 'form[data-command="' + cmd + '"]') {
      const posted = page.waitForResponse(
        (r) =>
          r.url() === url + 'api/jobs' &&
          r.request().method() === 'POST' &&
          r.request().postDataJSON().command === cmd,
      );
      await el(selector).evaluate((f) => f.requestSubmit());
      const response = await posted,
        body = await response.json();
      assert.equal(response.status(), 202, JSON.stringify(body.error));
      const end = Date.now() + 60000;
      while (Date.now() < end) {
        const job = await (await fetch(url + 'api/jobs/' + body.id)).json();
        if (job.status === 'failed') throw Error(cmd + ' ' + job.error.code);
        if (job.status === 'succeeded') {
          await page.waitForTimeout(350);
          return job.result;
        }
        await page.waitForTimeout(150);
      }
      throw Error('timeout ' + cmd);
    }
    await page.goto(url, { waitUntil: 'networkidle' });
    assert.equal(await page.locator('#sidebar-nav [data-route]').count(), 7);
    assert.equal(Object.keys((await (await fetch(url + 'api/bootstrap')).json()).commands).length, 30);
    for (const [view, tabs] of Object.entries({
      home: [],
      loadouts: ['optimize', 'preset', 'sensitivity', 'blocked'],
      head: [],
      items: [],
      market: [],
      results: ['list', 'substitute', 'reprice'],
      data: ['profiles', 'refresh', 'db', 'restore'],
    })) {
      await activate('#sidebar-nav [data-route=' + view + ']');
      await el('#sidebar-nav [aria-current=page][data-route=' + view + ']').waitFor();
      for (const tab of tabs.length ? tabs : [null]) {
        if (view === 'results') {
          await route('results?tab=' + tab, tab === 'list' ? '#form-result-list' : 'form[data-command="loadout/' + tab + '"]');
        } else if (tab) {
          await activate('[data-tab="' + tab + '"]');
          await el('[data-tab="' + tab + '"][aria-pressed=true]').waitFor();
        }
        const problems = await page.evaluate(() => {
          const main = document.getElementById('app-content');
          const labels = [...main.querySelectorAll('label,summary,button,option,h1,h2')].map((e) =>
            e.textContent.trim(),
          );
          return [
            ...labels.filter((x) => /\b[a-z]+_[a-z_]+\b|\b(?:ID|Schema)\b|[a-f0-9]{24}/i.test(x)),
            ...[...main.querySelectorAll('input:not([type=hidden]),select')]
              .filter((e) => !e.labels?.length && !e.getAttribute('aria-label'))
              .map((e) => 'unlabelled ' + e.outerHTML.slice(0, 80)),
            ...(document.documentElement.scrollWidth > innerWidth ? ['overflow'] : []),
          ];
        });
        if (problems.length) errors.push(view + '/' + tab + ' ' + problems.join(',').slice(0, 350));
      }
    }
    console.log('seven workspaces and fields', errors);
    await route('items', '#form-item-search');
    await set('#field-query', 'no_such_item_99999');
    const border = (element) => {
      const s = getComputedStyle(element);
      return [s.borderTopStyle, s.borderTopWidth, s.borderColor, s.borderRadius];
    };
    const emptyBorder = await el('#item-matches .quiet').evaluate(border);
    await set('#field-query', 'a');
    assert.deepEqual(await el('#item-matches .match-list').evaluate(border), emptyBorder);
    assert.equal(emptyBorder[0], 'dashed');
    assert(await el('#item-matches .match-list').evaluate((x) => x.scrollHeight > x.clientHeight));
    await set('#field-query', 'Makarov');
    await submit('data/search');
    await activate('#item-matches [data-item]');
    await el('.price-output .facts,.price-output .condition-box').waitFor({ timeout: 20000 });
    await activate('[data-price=sell]');
    await el('.price-output .facts').waitFor({ timeout: 20000 });
    console.log('search and both price views passed');
    await route('loadouts?tab=optimize', '#opt-root');
    await pick('root_item_id', 'PM');
    await activate('#form-loadout-active > details.schema-drawer > summary');
    await pick('required_item_ids', 'PM');
    await activate('[data-picker=required_item_ids] [data-remove]');
    await pick('excluded_category_ids');
    await activate('[data-picker=excluded_category_ids] [data-remove]');
    await set('#opt-budget', '75000');
    await activate('[data-field=root_owned]');
    const pending = submit('loadout/optimize');
    await el('.solve-progress').waitFor();
    assert.equal(await page.locator('.solve-progress li').count(), 5);
    await el('.solve-progress [data-stop]').waitFor();
    const opt = await pending;
    assert(!opt.persistence.saved);
    await el('[data-output=save]:enabled').waitFor();
    await activate('[data-output=save]');
    await el('[data-saved-link] a').waitFor();
    await el('#loadouts-result-slot .part-tree').waitFor();
    const nodes = opt.domain.storage.nodes;
    const links = await page
      .locator('.part-node')
      .evaluateAll((rows) =>
        rows.map((n) => [n.dataset.instance, n.parentElement.closest('.part-node')?.dataset.instance || null]),
      );
    assert.deepEqual(links.sort(), nodes.map((n) => [n.instanceId, n.parentInstanceId]).sort());
    await page.waitForFunction(
      (n) =>
        document.querySelectorAll('.part-node img').length === n &&
        [...document.querySelectorAll('.part-node img')].every((img) => img.complete && img.naturalWidth > 0),
      nodes.length,
    );
    if (nodes.length > 1) {
      await activate('[data-fold]');
      assert((await page.locator('.part-node details:not([open])').count()) > 0);
      await activate('[data-fold]');
      assert.equal(await page.locator('.part-node details:not([open])').count(), 0);
    }
    await page.screenshot({ path: path.join(shots, 'computed.png') });
    await activate('[data-loadout-tab=preset]');
    await el('#preset-root:not(.is-empty)').waitFor();
    await submit('loadout/preset');
    console.log('name selection, multi-picker, save and preset passed');
    await activate('[data-loadout-tab=sensitivity]');
    await el('#sens-root').waitFor();
    await set('#sens-budget', '80000');
    await activate('form[data-command="loadout/sensitivity"] > details > summary');
    await set('[data-field=budget_boundary_count]', '1');
    const sweep = await submit('loadout/sensitivity');
    assert(sweep.domain.approvedPointCount > 0);
    if (sweep.domain.points.some((pt) => pt.pointPayload?.tree))
      await el('#loadouts-result-slot .point-trees .part-tree').waitFor();
    await activate('#sidebar-nav [data-route=head]');
    await el('[data-head-slot=head]').waitFor();
    assert.equal(await page.locator('.head-roots [data-head-slot]').count(), 4);
    await el('.head-option[aria-disabled=false]').first().evaluate((node) => node.click());
    await el('[data-remove-slot=head]').waitFor();
    console.log('sensitivity and head checks passed');
    await route('results', '#form-result-list');
    await activate('[data-open]');
    await el('#saved-display .part-tree').waitFor();
    await el('#saved-view .build-details').evaluate((f) => (f.open = true));
    await activate('#saved-view [data-format=json]');
    await activate('#saved-view [data-level=full]');
    await el('[data-detail-path]:enabled').waitFor();
    await activate('[data-detail-path]');
    const target = path.join(dir, 'ui-output.json');
    await set('.detail-save-as input', target);
    await el('.detail-save-as').evaluate((f) => f.requestSubmit());
    await page.waitForFunction(() => document.querySelector('.detail-save-as [role=status]')?.textContent.includes('已保存到'));
    assert(fs.existsSync(target));
    await activate('#saved-view a[href*="tab=reprice"]');
    await el('form[data-command="loadout/reprice"]').waitFor();
    await submit('loadout/reprice');
    await activate('[data-tab=substitute]');
    await el('form[data-command="loadout/substitute"]').waitFor();
    await page.waitForFunction(() => document.querySelector('[data-field=source_result_id]')?.value);
    await page.waitForTimeout(850);
    await pick('target_path');
    await submit('loadout/substitute');
    console.log('results, export, reprice and substitution passed');
    await route('market', 'form[data-command="market/radar"]');
    await el('#market-output[data-job-status=succeeded]').waitFor({ timeout: 60000 });
    const basis = page.locator('form[data-command="market/radar"] #field-basis');
    assert.equal(await basis.count(), 1);
    assert.equal(await basis.evaluate((field) => field.closest('details').querySelector('summary').textContent), '进阶选项');
    assert.equal(await basis.evaluate((field) => field.labels[0].textContent), '参考价计算方式');
    assert.equal(await basis.inputValue(), 'last_low');
    assert.deepEqual(await basis.locator('option').allTextContents(), ['最近最低价', '稳健历史价', '获取成本']);
    assert.deepEqual(await page.locator('#field-sale_price_basis option').allTextContents(), ['最近最低价', '稳健历史价']);
    await set('#pick-query', 'Makarov');
    for (const method of ['quote_resale', 'flea_to_trader']) {
      await set('#field-view', method);
      const response = await submit('market/radar');
      assert.equal(response.request.gap.view, method);
      assert(response.result.rows.length > 0 && Array.isArray(response.result.rows[0].routes));
      await el('#market-output table').waitFor();
      await page.screenshot({ path: path.join(shots, method + '.png') });
    }
    console.log('combined market passed');
    await route('data?tab=profiles', 'form[data-command="profile/set"]');
    await set('#field-name', '本机测试');
    await set('#field-level', '24');
    const profile = await submit('profile/set');
    assert.equal(profile.displayName, '本机测试');
    const savedProfile = page.locator('#data-output tr').filter({ hasText: '本机测试' }).getByRole('button');
    await savedProfile.waitFor();
    await savedProfile.evaluate((node) => node.click());
    await el('#data-output .facts').waitFor();
    assert.equal(await el('#field-level').inputValue(), '24');
    console.log('profiles passed');
    assert.deepEqual(errors, []);
    console.log('PASS', new Set(requests).size, 'different commands via visible flows');
  } catch (error) {
    console.error(error);
    throw error;
  } finally {
    await browser.close();
  }
}
main().catch(() => {
  process.exitCode = 1;
});
