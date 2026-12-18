(function (App) {
  'use strict';
  const { esc: e, formatRub: rub, formatNumber: num, formatTime: time, buildHash: href } = App.format;
  const state = App.store.state;
  const ui = (App.ui = { e, rub, num, time, href, state });
  ui.applyBuildPolicies = (policies) => {
    if (policies?.values && policies.revision >= (ui.buildPolicies?.revision ?? 0))
      ui.buildPolicies = policies;
  };
  let epoch = 0;
  ui.load = async function () {
    const stamp = ++epoch;
    const response = await fetch('/api/choices?locale=' + encodeURIComponent(state.locale));
    const data = await response.json();
    if (stamp !== epoch) return;
    if (!response.ok) throw new Error(data.error?.message || '本地数据无法读取');
    ui.applyBuildPolicies(data.buildPolicies);
    // A save refresh can finish after a more recent context-menu edit.
    if (data.revision === ui.revision && (data.buildRevision ?? 0) < ui.buildRevision) {
      for (const item of data.items || []) item.buildDisabled = !!ui.byId.get(item.id)?.buildDisabled;
    } else ui.buildRevision = data.buildRevision ?? 0;
    ui.items = data.items || [];
    ui.headAudio = data.headAudio;
    ui.headProtection = data.headProtection;
    ui.buildParts = ui.items.filter((it) => it.buildEligible);
    ui.byId = new Map(ui.items.map((it) => [it.id, it]));
    ui.defaultPresets = (data.defaultPresets || []).map(({ id, rootId }) => {
      const preset = ui.byId.get(id), root = ui.byId.get(rootId);
      return {
        id, rootId,
        name: preset?.name || (root ? root.name + ' · 默认预设' : id),
        short: preset?.short || root?.short,
        labels: [...(preset?.labels || []), ...(root?.labels || [])],
        iconId: preset?.icon ? id : rootId,
      };
    });
    ui.categories = data.categories || [];
    ui.profiles = data.profiles || [];
    ui.traders = data.traders || [];
    ui.tasks = data.tasks || [];
    ui.saved = data.saved || [];
    ui.revision = data.revision;
    ui.loadError = '';
  };
  Object.assign(ui, {
    items: [],
    buildParts: [],
    defaultPresets: [],
    byId: new Map(),
    categories: [],
    profiles: [],
    traders: [],
    tasks: [],
    saved: [],
  });
  ui.name = (id, short = false) => {
    const it = ui.byId.get(id);
    return it ? (short && it.short) || it.name : '未收录物品';
  };
  ui.savedName = (row) =>
    [
      ui.name(row.root, true),
      row.mode?.toUpperCase(),
      time(row.date),
    ]
      .filter(Boolean)
      .join(' · ');
  ui.title = (title, hint) => `<div class="page-heading"><div><h1>${e(title)}</h1><p>${e(hint)}</p></div></div>`;
  ui.card = (title, body, attrs = '') =>
    `<section class="card" ${attrs}><div class="card-header"><h2 class="card-title">${e(title)}</h2></div><div class="card-body">${body}</div></section>`;
  ui.note = (msg, kind = '') => `<div class="condition-box ${kind}" role="status"><div>${e(msg)}</div></div>`;
  ui.empty = (msg) => `<div class="quiet" role="status">${e(msg)}</div>`;
  ui.link = (route, params, label, accent = false) =>
    `<a class="btn btn-sm ${accent ? 'btn-primary' : 'btn-outline'}" href="${e(href(route, params))}">${e(label)}</a>`;
  ui.tabs = (entries, active) =>
    `<nav class="subtabs" aria-label="功能选择">${Object.entries(entries)
      .map(
        ([id, name]) =>
          `<button type="button" class="subtab-btn ${active === id ? 'active' : ''}" data-tab="${id}" ${state.route === 'loadouts' ? 'data-loadout-tab="' + id + '"' : ''} aria-pressed="${active === id}">${e(name)}</button>`,
      )
      .join('')}</nav>`;
  ui.bindTabs = (root, params = () => ({})) =>
    root.querySelectorAll('[data-tab]').forEach(
      (btn) =>
        (btn.onclick = () => {
          if (btn.getAttribute('aria-pressed') === 'true' || (App.publicServer && btn.dataset.tab === 'blocked')) return;
          App.store.navigate(state.route, { ...params(), tab: btn.dataset.tab });
        }),
    );
  ui.stats = (rows) =>
    `<div class="facts">${rows.map(([k, v]) => `<div><small>${e(k)}</small><strong>${v}</strong></div>`).join('')}</div>`;
  ui.table = (heads, rows, empty = '暂无记录') =>
    rows.length
      ? `<div class="table-responsive"><table class="table"><thead><tr>${heads.map((v) => `<th scope="col">${e(v)}</th>`).join('')}</tr></thead><tbody>${rows.map((row) => `<tr>${row.map((x) => `<td>${x ?? '—'}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`
      : ui.empty(empty);
  ui.detail = (summary, body, open = false) =>
    `<details class="schema-drawer" ${open ? 'open' : ''}><summary>${e(summary)}</summary><div class="form-stack">${body}</div></details>`;
  const details = new Map();
  let detailId = 0;
  ui.tech = (data) => {
    const key = 'detail-' + ++detailId;
    details.set(key, data);
    if (details.size > 20) details.delete(details.keys().next().value);
    return (
      '<details class="schema-drawer" data-detail="' +
      key +
      '"><summary>技术详情</summary><div class="form-stack"><button type="button" class="btn btn-sm btn-outline" data-copy>复制详情</button><pre class="json-viewer"></pre></div></details>'
    );
  };
  document.addEventListener(
    'toggle',
    (ev) => {
      const box = ev.target;
      if (!box.open || !box.dataset?.detail) return;
      const pre = box.querySelector('pre');
      if (!pre.textContent)
        pre.textContent = JSON.stringify(details.get(box.dataset.detail), null, 2) || '请重新运行后查看。';
    },
    true,
  );
  const messages = {
    loadout_sensitivity_incomplete_prices:
      '无法完整核实采购来源，请检查市场数据和采购条件。',
    loadout_filter_out_of_scope: '含有超出枪械配装范围的物品或类别，请重新选择。',
    loadout_sensitivity_partial_requires_approved_point:
      '未得到可验证的分析点。请先只分析预算，或检查市场数据是否完整。',
    loadout_solver_unknown: '暂时无法判断是否有解。请检查数据完整性，或尝试放宽预算和筛选条件。',
    loadout_deadline_exceeded: '达到计算时限。可在进阶选项中延长时间，或减少比较范围。',
    loadout_preset_infeasible: '没有满足当前预算与锁定条件的改装方案。',
    profile_required: '请先选择玩家档案，或改用不限进度的价格。',
    database_missing: '尚未初始化。请到「数据与档案」创建本地数据库。',
    database_not_initialized: '请先到「数据与档案」初始化数据库。',
    catalog_missing: '还没有物品目录，请先在「数据与档案」导入目录。',
    economy_generation_missing: '此模式还没有市场数据。请切换到有数据的模式或导入该模式的报价。',
    loadout_infeasible: '当前条件下没有可行方案。请检查预算或相互冲突的条件。',
    result_not_found: '未找到这条保存记录，请重新选择。',
    default_preset_missing: '目录中没有这个物品的默认预设。',
    loadout_joint_preset_instance_limit: '这个预设超过了参数分析的规模上限，可先使用普通配装。',
  };
  ui.error = (err) => {
    if (messages[err?.code]) return messages[err.code];
    const msg = err?.message || '';
    if (/[\u4e00-\u9fff]/.test(msg) && !/[a-z]+_[a-z]|--[a-z]|[a-f0-9]{20}/.test(msg)) return msg;
    return '操作未完成。请检查输入、所选模式和本地数据，具体原因可在技术详情查看。';
  };
  const phases = {
    validate: '检查条件',
    snapshot: '读取数据',
    model: '整理候选',
    solve: '计算方案',
    canonical_result: '整理结果',
    revalidate: '核对结果',
    deliver: '准备结果',
    complete: '完成',
  };
  ui.status = (job) => {
    if (!job || job.status === 'rejected') return '';
    if (job.status === 'cancelled') return ui.note('任务已取消，可以修改条件后重新运行。');
    if (job.status === 'failed') {
      const code = job.error?.code;
      const incomplete = [
        'loadout_deadline_exceeded',
        'loadout_solver_unknown',
        'loadout_infeasible',
        'loadout_preset_infeasible',
        'loadout_sensitivity_partial_requires_approved_point',
        'loadout_sensitivity_incomplete_prices',
      ].includes(code);
      const limit = job.submitted?.time_limit_seconds;
      const message =
        code === 'loadout_deadline_exceeded' && limit
          ? `已达到 ${limit} 秒计算时限，未能返回经过验证的方案。请在进阶选项中延长计算时限后重试。`
          : ui.error(job.error);
      return ui.note(message, incomplete ? 'warn' : 'danger') + ui.tech(job.error);
    }
    if (job.status === 'succeeded') return '';
    const p = job.progress?.at(-1),
      step = phases[p?.phaseCode] || '处理中';
    return `<div class="busy" role="status"><span>${job.status === 'queued' ? '等待执行' : step} ${p?.totalUnits > 0 ? e(p.percent) + '%' : ''}</span><button type="button" class="btn btn-sm btn-outline" data-stop="${e(job.id)}">取消任务</button></div>`;
  };
  ui.run = async (key, cmd, args, paint, done) => {
    const prior = App.store.getJob(key);
    if (prior && ['queued', 'running'].includes(prior.status)) {
      paint(prior);
      App.store.toast('上一项任务还在运行，请等待或先取消。');
      return;
    }
    const startedAt = performance.now();
    let warned = false;
    const update = (job) => {
      if (job.status === 'rejected' && prior?.status === 'succeeded') {
        App.store.setJob(key, prior);
        paint(prior);
        return;
      }
      if (job.buildPolicies?.failed && !warned) {
        warned = true;
        App.store.toast('未能保存配装偏好，本次计算不受影响。', 'warn');
      }
      ui.applyBuildPolicies(job.buildPolicies);
      job.startedAt = job.computeStart ?? startedAt;
      App.store.setJob(key, job);
      paint(job);
    };
    if (!App.publicServer) update({ status: 'queued' });
    try {
      const job = await App.api.runJob(cmd, args, { locale: state.locale, onUpdate: update });
      if (job.status === 'succeeded' && done) {
        try {
          await done(job.result);
        } catch {
          App.store.toast('操作已完成，刷新页面后可查看最新记录。');
        }
      }
      return job;
    } catch (err) {
      update({ status: 'failed', error: { message: err.message, code: err.code } });
    }
  };
  ui.read = async (cmd, args = {}) => {
    const job = await App.api.runJob(cmd, args, { locale: state.locale });
    if (job.status !== 'succeeded') throw Object.assign(new Error(ui.error(job.error)), { code: job.error?.code });
    return job.result;
  };
  ui.normal = (s) =>
    String(s || '')
      .normalize('NFKC')
      .toLowerCase()
      .replace(/[^\p{L}\p{N}]/gu, '');
  ui.match = (rows, q) => {
    const needle = ui.normal(q);
    if (!needle) return rows;
    const ranked = [[], [], []];
    for (const it of rows) {
      const values =
        it.tokens || (it.tokens = [it.name, it.short, ...(it.labels || [])].filter(Boolean).map(ui.normal));
      let rank = values.some((n) => n === needle)
        ? 0
        : values.some((n) => n.startsWith(needle))
          ? 1
          : values.some((n) => n.includes(needle))
            ? 2
            : -1;
      if (rank >= 0) ranked[rank].push(it);
    }
    return ranked.flat();
  };
  ui.picker = (key, label, opts = {}) => {
    const id = opts.id || 'pick-' + key;
    return `<div class="form-group root-picker" data-picker="${key}">
 <label for="${id}">${e(label)}${opts.required ? ' *' : ''}</label>
 <div class="chips"></div>
 <input type="search" class="form-control" id="${id}" role="combobox" aria-autocomplete="list" aria-controls="${id}-options" aria-expanded="false" autocomplete="off" placeholder="${e(opts.placeholder || '输入中文名、英文名或简称')}" ${opts.required ? 'required' : ''}>
 <input type="hidden" name="${key}" data-field="${key}">
 <div class="root-options" id="${id}-options" role="listbox" aria-label="${e(label)}" hidden></div>
 <span class="root-status" role="status"></span></div>`;
  };
  ui.bindPicker = (
    root,
    key,
    source,
    {
      initial = '',
      multi = false,
      exactItemId = false,
      free = false,
      change = () => {},
      empty = '暂时没有可选项',
      onQuery = null,
    } = {},
  ) => {
    const box = root.querySelector('[data-picker="' + key + '"]');
    if (!box) return;
    const field = box.querySelector('[type=hidden]'),
      input = box.querySelector('[role=combobox]'),
      list = box.querySelector('[role=listbox]'),
      status = box.querySelector('.root-status'),
      chips = box.querySelector('.chips');
    const rows = () => (typeof source === 'function' ? source() : source);
    if (exactItemId) input.placeholder = '输入中文名、英文名、简称或完整物品 ID';
    let chosen = [],
      shown = [],
      pos = -1;
    function close() {
      list.hidden = true;
      pos = -1;
      input.setAttribute('aria-expanded', 'false');
      input.removeAttribute('aria-activedescendant');
    }
    function sync(notify = true) {
      field.value = multi ? JSON.stringify(chosen.map((x) => x.id)) : chosen[0]?.id || '';
      if (!multi) input.value = chosen[0]?.name || '';
      else {
        input.value = '';
        chips.innerHTML = chosen
          .map(
            (x, i) =>
              `<button type="button" data-remove="${i}" aria-label="移除 ${e(x.name)}">${e(x.short || x.name)} ×</button>`,
          )
          .join('');
      }
      input.setCustomValidity('');
      input.title = multi ? '' : input.value;
      status.textContent = '';
      close();
      if (notify) change(multi ? chosen : chosen[0]);
    }
    function choose(item) {
      if (!item) return;
      if (multi && chosen.some((x) => x.id === item.id)) return;
      chosen = multi ? [...chosen, item] : [item];
      sync();
    }
    function suggest() {
      close();
      const all = rows();
      // IDs are opaque. Match the original text before name normalization,
      // and only within this picker's already filtered candidates.
      const matches = exactItemId && ui.byId.has(input.value)
        ? all.filter((item) => item.id === input.value)
        : ui.match(all, input.value.trim());
      shown = matches
        .filter((x) => !multi || !chosen.some((y) => y.id === x.id))
        .slice(0, 60);
      status.textContent = !all.length ? empty : !shown.length ? '没有匹配项，换个关键词试试。' : '';
      if (!shown.length) {
        list.replaceChildren();
        return;
      }
      list.innerHTML = shown
        .map(
          (it, i) =>
            `<div role="option" aria-selected="false" id="${list.id}-${i}" data-index="${i}"><strong>${e(it.short || it.name)}${it.disabled ? ' · 已停用' : ''}</strong>${it.short && it.name !== it.short ? `<span>${e(it.name)}</span>` : ''}</div>`,
        )
        .join('');
      list.hidden = false;
      list.scrollTop = 0;
      input.setAttribute('aria-expanded', 'true');
    }
    input.onfocus = () => {
      if (chosen.length && !multi) input.select();
      else if (!free || input.value) suggest();
    };
    input.oninput = (event) => {
      if (!multi) {
        chosen = [];
        field.value = '';
        change(null);
      }
      input.setCustomValidity(input.value && !free ? '请从列表中选择一项，或清空搜索文字。' : '');
      if (!event.isComposing) suggest();
      else close();
      if (onQuery) onQuery(input.value);
    };
    input.oncompositionend = suggest;
    input.onblur = () => {
      close();
      if (free) status.textContent = '';
    };
    input.onkeydown = (event) => {
      if (event.isComposing) return;
      if (event.key === 'Escape' && !list.hidden) {
        event.preventDefault();
        close();
      }
      if (['ArrowDown', 'ArrowUp'].includes(event.key)) {
        if (list.hidden) suggest();
        if (list.hidden) return;
        event.preventDefault();
        if (pos >= 0) list.children[pos].setAttribute('aria-selected', 'false');
        pos = event.key === 'ArrowDown' ? (pos + 1) % shown.length : pos <= 0 ? shown.length - 1 : pos - 1;
        const el = list.children[pos];
        el.setAttribute('aria-selected', 'true');
        el.scrollIntoView({ block: 'nearest' });
        input.setAttribute('aria-activedescendant', el.id);
      }
      if (event.key === 'Enter' && !list.hidden && (!free || pos >= 0)) {
        event.preventDefault();
        choose(shown[Math.max(pos, 0)]);
      }
    };
    list.onmousedown = (ev) => ev.preventDefault();
    list.onclick = (ev) => {
      const opt = ev.target.closest('[data-index]');
      if (opt) choose(shown[+opt.dataset.index]);
    };
    chips.onclick = (ev) => {
      const b = ev.target.closest('[data-remove]');
      if (b) {
        chosen.splice(+b.dataset.remove, 1);
        sync();
      }
    };
    box.resetSelection = () => {
      chosen = [];
      sync(false);
    };
    if (multi && exactItemId) {
      box.reconcile = () => {
        if (!chosen.length) return;
        const allowed = new Set(rows().map((it) => it.id));
        const removed = chosen.filter((it) => !allowed.has(it.id));
        if (!removed.length) return;
        chosen = chosen.filter((it) => allowed.has(it.id));
        sync(false);
        status.textContent = '已移除不可用的物品：' + removed.map((it) => it.short || it.name).join('、');
      };
    }
    box.use = (item) => choose(item);
    if (multi) field.value = '[]';
    if (initial) {
      const it = rows().find((x) => x.id === initial);
      if (it) choose(it);
      else status.textContent = '带入的选择已不可用，请重新选择。';
    }
    return box;
  };
  document.addEventListener('click', async (event) => {
    const b = event.target.closest('[data-copy],[data-stop]');
    if (!b) return;
    try {
      if (b.hasAttribute('data-copy')) {
        await App.format.copyText(b.parentElement.querySelector('pre').textContent);
        App.store.toast('已复制技术详情', 'ok');
      } else if (b.dataset.stop) {
        await App.api.cancelJob(b.dataset.stop);
        b.disabled = true;
        b.textContent = '取消中';
      }
    } catch (err) {
      App.store.toast(ui.error(err), 'err');
    }
  });
})(window.TarkovApp);
