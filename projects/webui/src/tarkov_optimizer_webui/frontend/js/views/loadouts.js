(function (App) {
  'use strict';
  const U = App.ui,
    S = App.schema,
    { e, rub, state, link, table, card, stats, note } = U;
  // Stable in-game categories shared by the three build forms.
  const categoryOptions = [
    ['silencer', '消音器', '550aa4cd4bdc2dd8348b456c'],
    ['sights', U.build.partPolicies.sights.label, 'loadout:optic'],
    ['magazine', U.build.partPolicies.magazine.label, '5448bc234bdc2d3c308b4569'],
  ];
  function categoryControls() {
    const choices = [
      ['auto', '自动'],
      ['require', '安装'],
      ['exclude', '不安装'],
    ];
    return `<div class="build-policies">${categoryOptions
      .map(
        ([key, label, category]) =>
          `<fieldset class="build-policy" data-policy-category="${category}">
        <legend>${label}</legend>
        <div class="policy-choices">${choices
          .map(
            ([value, text]) =>
              `<label><input type="radio" name="${key}" value="${value}" ${value === (U.buildPolicies?.values[key] ?? 'auto') ? 'checked' : ''}>
          <span>${text}</span></label>`,
          )
          .join('')}</div>
      </fieldset>${U.build.partPolicies[key]
        ? `<div data-part-policy="${key}" role="group" aria-label="${label}选择" hidden></div>`
        : ''}`,
      )
      .join('')}</div>`;
  }
  const tabs = {
    optimize: '从零配装',
    preset: '预设改装',
    sensitivity: '参数分析',
    blocked: '配件禁用名单',
  };
  const hints = {
    optimize: '选本体，按当前模式计算整套方案。',
    preset: '从默认预设开始，预算只限制改装的净支出。',
    substitute: '选择已保存的方案和位置，先比较再决定是否替换。',
    reprice: '保留原方案的结构，按顶部选中的模式重新计算价格。',
    sensitivity: App.publicServer
      ? '从零开始，比较不同权重下的配装方案。权重分析不受预算和可购性限制，价格仅供参考。'
      : '比较预算或偏好变化对结果的影响。分析多组条件需要更长时间。',
  };
  const actions = {
    optimize: '计算配装',
    preset: '计算改装',
    substitute: '比较替换方案',
    reprice: '重新计价',
    sensitivity: '开始分析',
  };
  const scale = (value, unit = 1000) => App.format.formatScaledAttr(value, unit);
  U.builds = () => U.saved.map((row) => ({ id: row.id, name: U.savedName(row) }));
  function icon(id, title, lazy = false) {
    const src = U.byId.get(id)?.icon;
    const image = src ? `<img ${U.iconSource(src)} alt="" width="48" height="48" decoding="async"${lazy ? ' loading="lazy"' : ''}>` : '';
    return `<span class="node-icon"><span aria-hidden="true">${e([...title].slice(0, 2).join(''))}</span>${image}</span>`;
  }
  function itemTree(tree, storage, labels) {
    // The immutable instance key, not the item type, determines parentage and billing.
    const nodes = storage.nodes || [],
      byId = new Map(),
      roots = [];
    for (const node of nodes) {
      if (!node.instanceId || byId.has(node.instanceId)) return note('连接信息不完整，无法展开结构。', 'warn');
      byId.set(node.instanceId, { ...node, children: [] });
    }
    for (const node of byId.values()) {
      if (node.parentInstanceId == null) roots.push(node);
      else byId.get(node.parentInstanceId)?.children.push(node);
    }
    if (roots.length !== 1 || nodes.length !== tree.items.length) return note('记录缺少完整的连接信息。', 'warn');
    const batches = new Map((storage.procurementBatches || []).map((b) => [b.batchId, b]));
    const billed = new Set(),
      seen = new Set();
    function branch(n) {
      if (seen.has(n.instanceId)) return '';
      seen.add(n.instanceId);
      const root = n.parentInstanceId == null;
      const item = U.byId.get(n.itemId);
      const title = labels?.get(n.itemId) || item?.name || '未收录物品';
      const batch = batches.get(n.procurementBatchId);
      let cost = storage.performanceOnly ? '—' : root ? '已拥有' : '沿用';
      if (n.procurementBatchId) {
        cost = billed.has(n.procurementBatchId) ? '合并计价' : batch ? rub(batch.grossCostRUB) : '缺价';
        billed.add(n.procurementBatchId);
      }
      const children = n.children.length;
      const row = `<span class="node-toggle" aria-hidden="true">${children ? '⌄' : '·'}</span>
        ${icon(n.itemId, title)}
        <span class="node-title">${e(title)}</span>
        ${children ? `<span class="node-count">${children} 个下级</span>` : ''}
        <span class="node-price">${cost}</span>`;
      return `<li class="part-node ${root ? 'tree-origin' : item?.buildDisabled ? 'is-blocked' : ''}" data-instance="${e(n.instanceId)}" data-result-item="${e(n.itemId)}" ${!root ? `data-build-item="${e(n.itemId)}"` : ''}>
        ${children ? `<details open><summary class="part-line">${row}</summary><ul>${n.children.map(branch).join('')}</ul></details>` : `<div class="part-line" tabindex="0">${row}</div>`}
        </li>`;
    }
    const content = branch(roots[0]);
    if (seen.size !== nodes.length) return note('连接信息不完整，请重新计算。', 'warn');
    return `<section class="assembly" aria-label="配装连接关系"><header>
    <h3>配装结构</h3><span>本次支出</span>
    ${nodes.length > 1 ? '<button type="button" class="tree-action" data-fold>收起分支</button>' : ''}
    </header><ul class="part-tree">${content}</ul></section>`;
  }
  document.addEventListener('click', (ev) => {
    const button = ev.target.closest('[data-fold]');
    if (!button) return;
    const scope = button.closest('.assembly');
    const groups = [...scope.querySelectorAll('details')];
    const parts = groups.length > 1 ? groups.slice(1) : groups;
    const collapse = parts.some((group) => group.open);
    for (const group of parts) group.open = !collapse;
    if (!collapse) groups[0].open = true;
    button.textContent = collapse ? '展开全部' : '收起分支';
  });
  document.addEventListener(
    'error',
    (ev) => {
      if (ev.target.matches?.('.node-icon img')) ev.target.remove();
    },
    true,
  );
  function treeView(d, labels, revision) {
    const tree = d.tree;
    return (
      U.build.attributes(tree, labels, revision) +
      (d.incrementalCosts
        ? stats([
            ['新增购买', rub(d.incrementalCosts.purchaseRUB)],
            ['拆出回收', rub(d.incrementalCosts.removedRecoveryNetRUB)],
            ['净支出', rub(d.incrementalCosts.netUpgradeRUB)],
          ])
        : '') +
      itemTree(tree, d.storage || tree.display || {}, labels)
    );
  }
  function pointAxes(tree, revision) {
    if (!tree) return '—';
    const { h, v } = U.build.values(tree, revision);
    return h + ' / ' + v;
  }
  function renderResult(res, labels, readonly = false) {
    const d = res.domain || res,
      p = d.proof || {},
      status = p.status || res.status;
    const codes = [...(res.diagnostics || []).map((r) => r.code || ''), ...(res.incompleteReasons || [])];
    let body = '';
    if (d.feasible === false || status === 'INFEASIBLE') {
      body += note('没有符合条件的方案。请检查预算、必选项和排除项。', 'warn');
    } else if (status === 'FEASIBLE' || status === 'UNKNOWN' || res.partial || status?.startsWith('partial')) {
      const gaps = new Set(codes.filter((c) => c.startsWith('procurement_price_incomplete:'))).size;
      const sources = codes.some((c) => /^procurement_(routes_incomplete|choice_missing|missing):/.test(c));
      const unpaid = d.solution?.unpricedBatchCount ?? d.tree?.unpricedBatchCount;
      const reasons = [];
      if (unpaid > 0) {
        reasons.push(`本方案有 ${unpaid} 个采购批次缺价。已知支出 ${rub(d.tree?.knownActualCostRUB)}，总价未知。`);
        if (res.request?.operation?.constraints?.budgetMaxRUB != null)
          reasons.push('预算仅限制已知支出，实际总价可能超出预算。');
      }
      else if (unpaid === 0 && p.procurementComplete === false) reasons.push('本方案所选批次均有报价。');
      if (gaps) reasons.push(`候选范围内有 ${gaps} 件物品的部分报价缺失。`);
      if (p.candidateComplete === false) reasons.push('候选范围不完整。');
      if (sources || (p.procurementComplete === false && !gaps) || codes.includes('root_procurement_incomplete'))
        reasons.push('部分候选的获取来源尚未核实完整。');
      if (
        codes.includes('price_gaps_may_reduce_cost') &&
        p.bestBoundMicro != null &&
        p.bestBoundMicro === d.solution?.scoreMicro
      )
        reasons.push('最高评分已验证，但同分方案仍可能更便宜。');
      else if (codes.includes('price_gaps_may_raise_score')) reasons.push('缺价可能影响最高评分。');
      else if (codes.includes('price_gap_check_inconclusive')) reasons.push('尚未完成缺价影响核验。');
      if (codes.some((c) => /cutoff|deadline|time_limit/.test(c)) || status === 'partial_timeout')
        reasons.push('已达到计算时限。');
      if (status === 'FEASIBLE') reasons.push('已找到可行方案，尚未证明全局最优。');
      else if (status === 'UNKNOWN') reasons.push('尚未确定是否有可行方案。');
      else reasons.push('计算未完成，仅展示已验证的结果。');
      body += note(reasons.join(''), 'warn');
    }
    if (d.tree) body += treeView(d, labels, res.context?.catalogRevision);
    if (d.substituteCandidates) {
      body += table(
        ['候选物品', '整套检查', '操作'],
        d.substituteCandidates.map((row) => [
          `<span class="part-option">${icon(row.candidateItemId, U.name(row.candidateItemId))}${e(U.name(row.candidateItemId))}</span>`,
          row.selectable ? '可替换' : row.structuralCompatible ? '未通过整套检查' : '不兼容',
          row.selectable && !readonly
            ? `<button type="button" class="btn btn-sm btn-primary" data-replace="${e(row.candidateItemId)}">应用替换</button>`
            : '—',
        ]),
        '当前条件没有可用替换项。',
      );
    }
    if (d.points) {
      const unique = new Map();
      for (const pt of d.points) {
        const doc = pt.pointPayload;
        if (doc?.tree && doc.storage?.nodes && !unique.has(pt.solutionId)) unique.set(pt.solutionId, doc);
      }
      const ids = Array.from(unique.keys());
      if (ids.length) {
        const diagrams = Array.from(unique.values()).map(
          (doc, i) =>
            `<div data-solution="${i}" ${i ? 'hidden' : ''}>${treeView(doc, labels, res.context?.catalogRevision)}</div>`,
        );
        body += `<div class="point-trees"><label>查看方案结构<select class="form-control" data-structure-select>${ids.map((id, i) => `<option value="${i}">方案 ${i + 1} · ${e(App.format.formatRubText(unique.get(id).tree.actualCostRUB))}</option>`).join('')}</select></label>${diagrams.join('')}</div>`;
      }
      body += table(
        ['分析条件', '方案', '结果', d.recoilWeightSensitivity?.performanceOnly ? '支出 / 参考价' : '支出', '人机工效', '后坐力（水平 / 垂直）', '保存'],
        d.points.map((pt) => [
          pt.axis === 'budget'
            ? rub(pt.requestedValue)
            : '刻度 ' +
              e(pt.slider ?? pt.requestedValue) +
              (pt.actualWeight != null ? ' · 权重 ' + Number(pt.actualWeight).toFixed(3) : ''),
          unique.has(pt.solutionId) ? '方案 ' + (ids.indexOf(pt.solutionId) + 1) : '—',
          pt.proven ? '已证明' : pt.approved ? '已核对' : '未通过',
          pt.costRUB == null ? '—' : rub(pt.costRUB),
          scale(pt.ergonomicsMilli),
          pointAxes(pt.pointPayload?.tree, res.context?.catalogRevision),
          pt.selectable && !readonly
            ? `<button type="button" data-point="${e(pt.axis + ':' + pt.pointIndex)}" class="btn btn-sm btn-outline">保存此点</button>`
            : '—',
        ]),
      );
    }
    return body;
  }
  document.addEventListener('change', (event) => {
    if (!event.target.matches('[data-structure-select]')) return;
    event.target
      .closest('.point-trees')
      .querySelectorAll('[data-solution]')
      .forEach((el) => (el.hidden = el.dataset.solution !== event.target.value));
  });
  U.loadoutResult = renderResult;
  U.bindLoadoutActions = (slot, job, selection = '') => {
    if (!slot.querySelector('.build-details')) return;
    if (!job.variants?.pending) U.bindBuildDetails(slot, job, selection);
    const saved = (job.savedOutputs ??= new Map());
    const d = job.result.domain;
    const unpriced = d.tree && (!d.storage || d.tree.actualCostRUB == null);
    const saveBar = document.createElement('div');
    saveBar.className = 'loadout-actions';
    saveBar.innerHTML = `<span data-saved-link></span>
      <button type="button" class="btn btn-primary btn-sm" data-output="save"
        ${unpriced ? 'disabled title="缺少完整报价，仅可导出"' : ''}>保存结果</button>`;
    const saveLink = () => {
      const id = saved.get(selection);
      if (id) saveBar.querySelector('[data-saved-link]').innerHTML = link('results', { resultId: id }, '查看记录');
    };
    saveLink();
    // A sweep has individual save buttons on its verified points.
    if (d.tree) slot.querySelector('.build-tools')?.prepend(saveBar);
    if (App.publicServer) return;
    for (const button of slot.querySelectorAll('[data-output=save],[data-point]')) {
      const point = button.dataset.point;
      const key = point || selection;
      if (saved.has(key)) {
        button.disabled = true;
        button.textContent = '已保存';
      }
      button.onclick = async () => {
        if (button.disabled || job.variants?.pending) return;
        const storage = d.storage;
        const over = d.manualTree && storage?.budgetMaxRUB != null && storage.actualCostRUB > storage.budgetMaxRUB;
        if (over && !confirm('此手动方案超出预算，保存后将标为无效。继续保存？')) return;
        if (job.result.partial && !confirm('仅保存已核验的部分分析结果，继续吗？')) return;
        button.disabled = true;
        const label = button.textContent;
        button.textContent = '保存中…';
        try {
          const response = await App.api.loadoutOutput(job.id, {
            action: 'save', selection, point, savePartial: !!job.result.partial, allowViolation: !!over,
          });
          saved.set(key, response.persistence.resultId);
          if (!point) saveLink();
          App.store.toast('已加入保存记录', 'ok');
          try {
            await U.load();
          } catch {
            App.store.toast('已保存，刷新页面后可查看记录。', 'warn');
          }
        } catch (err) {
          App.store.toast(U.error(err), 'error');
        } finally {
          button.disabled = saved.has(key);
          button.textContent = button.disabled ? '已保存' : label;
        }
      };
    }
  };
  const stageDescriptions = {
    validate: [0, '核对配装条件'],
    snapshot: [0, App.publicServer ? '读取目录和市场报价' : '读取本地目录和市场报价'],
    prepare: [0, App.publicServer ? '准备数据' : '准备本地数据'],
    model: [1, '整理可选物品与冲突条件'],
    'solver.model': [1, '构建计算模型'],
    solve: [2, '正在比较候选方案'],
    'solver.search': [2, '搜索可行方案'],
    'solver.seed': [2, '生成初始方案'],
    'solver.score': [2, '比较方案评分，验证是否存在更优结果'],
    'solver.missing': [2, '核对未计价批次'],
    'solver.cost': [2, '在同等条件下比较总支出'],
    'solver.price_check': [3, '验证缺失报价是否可能改变结果'],
    'solver.proof': [3, '检查求解证据'],
    canonical_result: [3, '整理物品连接关系'],
    revalidate: [3, '复验方案与价格'],
    deliver: [4, '准备输出结果'],
    package: [4, '汇总结果'],
    complete: [4, '读取结果'],
  };
  function startClock(label, startedAt) {
    const tick = () => {
      const elapsed = Math.max(0, performance.now() - startedAt) / 1000;
      label.textContent = '已用 ' + elapsed.toFixed(1) + ' 秒';
    };
    tick();
    const timer = setInterval(() => {
      if (!label.isConnected) clearInterval(timer);
      else tick();
    }, 100);
  }
  function showProgress(slot, job) {
    const id = job.id || 'pending';
    if (slot.querySelector('.solve-progress')?.dataset.run !== id) {
      slot.innerHTML = `<div class="solve-progress" data-run="${e(id)}">
        <div class="solve-top"><strong role="status" aria-live="polite"></strong><span class="solve-time"></span></div>
        <div class="solve-activity" aria-hidden="true"></div>
        <ol>${['准备数据', '建立模型', '比较方案', '核对结果', '输出'].map((s, i) => `<li><b>${i + 1}</b>${s}</li>`).join('')}</ol>
        <div class="solve-bottom"><span class="solve-detail"></span>
          ${job.id ? `<button type="button" class="btn btn-sm btn-outline" data-stop="${e(job.id)}">取消计算</button>` : ''}
        </div></div>`;
      startClock(slot.querySelector('.solve-time'), job.startedAt);
    }
    const progress = job.progress || [],
      p = progress.at(-1);
    const [step, title] =
      job.status === 'queued'
        ? [0, '等待计算']
        : stageDescriptions[p?.message] || stageDescriptions[p?.phaseCode] || [0, '正在启动计算'];
    const heading = slot.querySelector('[role=status]');
    if (heading.textContent !== title) heading.textContent = title;
    const scan = progress.findLast((t) => t.message?.startsWith('sensitivity.') && t.totalUnits > 0);
    slot.querySelector('.solve-detail').textContent = scan
      ? '已完成 ' + scan.completedUnits + ' 个分析点'
      : '阶段 ' + (step + 1) + ' / 5 · ' + (job.submitted?.mode || state.mode).toUpperCase();
    slot.querySelectorAll('li').forEach((el, i) => {
      el.classList.toggle('is-past', i < step);
      el.classList.toggle('is-current', i === step);
      el.querySelector('b').textContent = i < step ? '✓' : String(i + 1);
    });
  }
  function budgetControl(id) {
    return `<div class="form-group">
      <label for="${id}-budget">预算上限（₽）</label>
      <div class="budget-control">
        <input id="${id}-budget" class="form-control" type="text" inputmode="numeric" autocomplete="off"
          data-field="budget_max_rub" placeholder="无上限" aria-describedby="${id}-budget-hint">
        <div class="budget-steps">
          <button type="button" data-step="1" aria-label="预算增加 10,000 ₽" title="增加 10,000 ₽"></button>
          <button type="button" data-step="-1" aria-label="预算减少 10,000 ₽" title="减少 10,000 ₽"></button>
        </div>
      </div>
      <span class="field-hint" id="${id}-budget-hint">每次调整 10,000 ₽。留空或输入 0 表示无上限。</span>
    </div>`;
  }
  function bindBudget(form) {
    const box = form.querySelector('.budget-control');
    const input = box.querySelector('input');
    const formatter = new Intl.NumberFormat('en-US');
    function format() {
      const raw = input.value.normalize('NFKC');
      const digits = raw.replaceAll(',', '').trim();
      const valid = !raw.trim() || (/^\d+$/.test(digits) && Number.isSafeInteger(Number(digits)));
      input.setCustomValidity(valid ? '' : '请输入有效的非负整数预算。');
      if (!valid) return;
      const right = raw.slice(input.selectionStart).replace(/\D/g, '').length;
      const display = Number(digits) > 0 ? formatter.format(Number(digits)) : '';
      if (input.value === display) return;
      input.value = display;
      // Keep the same number of digits to the right of the caret as separators move.
      let cursor = display.length;
      for (let n = 0; cursor > 0 && n < right; ) {
        if (display[--cursor] !== ',') n++;
      }
      input.setSelectionRange(cursor, cursor);
    }
    input.addEventListener('beforeinput', (event) => {
      const at = input.selectionStart;
      if (at !== input.selectionEnd) return;
      if (event.inputType === 'deleteContentBackward' && input.value[at - 1] === ',')
        input.setSelectionRange(at - 1, at - 1);
      if (event.inputType === 'deleteContentForward' && input.value[at] === ',')
        input.setSelectionRange(at + 1, at + 1);
    });
    input.addEventListener('input', (event) => {
      if (!event.isComposing) format();
    });
    input.addEventListener('compositionend', format);
    function step(direction) {
      format();
      if (!input.reportValidity() || (!input.value && direction < 0)) return;
      const next = Math.max(0, Number(input.value.replaceAll(',', '')) + direction * 10000);
      if (!Number.isSafeInteger(next)) return;
      input.value = String(next);
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
    }
    box.querySelectorAll('[data-step]').forEach((button) => {
      button.onclick = () => step(Number(button.dataset.step));
    });
    input.onkeydown = (event) => {
      if (event.isComposing || !['ArrowUp', 'ArrowDown'].includes(event.key)) return;
      event.preventDefault();
      step(event.key === 'ArrowUp' ? 1 : -1);
    };
  }
  function weightControl() {
    const ticks = Array.from({ length: 21 }, (_, i) => {
      const value = i - 10;
      const label = value > 0 ? '+' + value : String(value).replace('-', '−');
      return value % 5 === 0 ? `<span class="major"><b>${label}</b></span>` : '<span></span>';
    }).join('');
    return `<div class="form-group weight-group">
      <div class="weight-directions">
        <span id="weight-left">人机工效倾向</span>
        <output for="weight-slider" id="weight-value"></output>
        <span id="weight-right">低后坐力倾向</span>
      </div>
      <div class="weight-control">
        <input class="weight-slider" id="weight-slider" type="range" data-field="recoil_weight_milli"
         min="-10" max="10" step="0.1" value="0" aria-label="配装倾向" aria-describedby="weight-left weight-right">
        <div class="weight-rail" aria-hidden="true"><span class="weight-knob"></span></div>
        <div id="weight-scale" aria-hidden="true">${ticks}</div>
      </div>
    </div>`;
  }
  function bindWeight(form) {
    const slider = form.querySelector('#weight-slider');
    function update() {
      const position = Number(slider.value);
      slider.parentElement.style.setProperty('--position', (position + 10) * 5 + '%');
      slider.setAttribute('aria-valuetext', '刻度 ' + position);
      form.querySelector('#weight-value').textContent = position > 0 ? '+' + position : String(position);
    }
    slider.oninput = slider.onchange = update;
    update();
  }
  function render(root) {
    const params = state.params,
      tab = Object.hasOwn(tabs, params.tab) && !(App.publicServer && params.tab === 'blocked') ? params.tab : 'optimize';
    if (tab === 'blocked') {
      root.innerHTML = U.title('枪械配装', '配件禁用名单保存在本机，PVE、PVP 和 PVPS 共用。') + U.tabs(tabs, tab);
      U.bindTabs(root, () => ({ rootItemId: params.rootItemId, resultId: params.resultId }));
      U.build.manage(root, icon);
      return;
    }
    renderCommand(root, tab, '枪械配装', U.tabs(tabs, tab));
  }
  function renderCommand(root, tab, title, navigation = '') {
    const params = state.params, cmd = 'loadout/' + tab;
    const standard = ['optimize', 'preset', 'sensitivity'].includes(tab),
      needsSource = ['substitute', 'reprice'].includes(tab);
    const id = { optimize: 'opt', preset: 'preset', sensitivity: 'sens' }[tab];
    let controls = '',
      exclude = [];
    if (standard) {
      controls = tab === 'preset'
        ? `<div class="form-group">
            <label for="preset-root">默认预设 *</label>
            <button id="preset-root" class="form-control preset-trigger" type="button" aria-haspopup="dialog">
              <span></span>
              <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
                <path d="M9 2h5v5M14 2 9 7M7 14H2V9M2 14l5-5"/></svg>
            </button>
            <input type="hidden" data-field="root_item_id">
            <input type="hidden" data-field="preset_id">
            <div id="preset-box" role="status"></div>
          </div>`
        : U.picker('root_item_id', '武器本体', { id: id + '-root', required: true });
      exclude = [
        'root_item_id',
        'budget_max_rub',
        'axis',
        'build_mode',
        'recoil_weight_milli',
        'current_log_position',
        'allow_sights',
      ];
      if (tab === 'sensitivity')
        controls += S.control(cmd, 'build_mode') + S.control(cmd, 'axis', App.publicServer ? 'weight' : 'budget') + '<div id="preset-box"></div>';
      controls += budgetControl(id);
      controls += weightControl();
      controls += categoryControls();
    } else {
      exclude = ['source_result_id', 'manual_tree_file', 'target_path', 'candidate_item_ids'];
      controls = U.picker('source_result_id', '已保存配装', {
        required: tab === 'substitute',
        placeholder: '按物品名或保存日期查找',
      });
      if (!U.builds().length)
        controls +=
          U.note('还没有保存配装。计算完成后点击「保存结果」，即可在这里选择。') +
          link('loadouts', { tab: 'optimize' }, '去配装');
      if (tab === 'reprice') controls += U.detail('也可以导入本地方案', S.control(cmd, 'manual_tree_file'));
      else
        controls +=
          U.picker('target_path', '替换哪个物品', { placeholder: '先选择配装，再选其中一项', required: true }) +
          S.control(cmd, 'candidate_item_ids');
    }
    root.innerHTML =
      U.title(title, hints[tab]) +
      navigation +
      `<div class="grid grid-workbench">${card('设置条件', `<form id="form-loadout-active" class="form-stack" data-command="${cmd}">${controls}${S.advanced(cmd, exclude)}${S.submit(actions[tab])}</form>`)}
 ${card('计算结果', '<div id="loadouts-result-slot"></div>')}</div>`;
    const form = root.querySelector('form'),
      slot = root.querySelector('#loadouts-result-slot');
    const key = () => cmd + ':' + state.mode + (needsSource ? ':' + (field('source_result_id')?.value || '') : '');
    let paths = [],
      ticket = 0;
    const field = (k) => form.querySelector('[data-field="' + k + '"]');
    const reset = (k) => form.querySelector('[data-picker="' + k + '"]')?.resetSelection?.();
    const incremental = () => tab === 'preset' || (!App.publicServer && field('build_mode')?.value === 'incremental');
    function syncRecoveryFields() {
      const hidden = !incremental() || field('axis')?.value === 'weight';
      const limit = field('flea_resale_item_limit');
      if (limit) limit.closest('.form-group').hidden = hidden;
      const fees = form.querySelector('[data-fee-levels]');
      if (fees) fees.hidden = hidden;
    }
    async function presets() {
      form.querySelectorAll('[data-part-policy]').forEach((box) => box.refresh());
      form.querySelectorAll('[data-picker]').forEach((box) => box.reconcile?.());
      const seq = ++ticket,
        box = form.querySelector('#preset-box');
      if (!box) return;
      const item = field('root_item_id').value;
      form.slotRows = [];
      for (const k of ['locked_paths', 'locked_path', 'locked_subtree_paths', 'locked_subtree_path']) {
        reset(k);
        const group = form.querySelector('[data-picker="' + k + '"]');
        if (group) group.hidden = !incremental();
      }
      syncRecoveryFields();
      box.innerHTML = '';
      if (!incremental() || !item) return;
      try {
        if (tab === 'sensitivity') {
          box.innerHTML = U.empty('正在读取默认预设…');
          const list = await App.api.getPresets(item, state.locale);
          if (seq !== ticket) return;
          const def = list.presets.find((v) => v.isDefault);
          if (!def) {
            box.innerHTML = note('该物品没有默认预设。请换一个物品或使用从零配装。', 'warn');
            return;
          }
          box.innerHTML = S.select(
            'preset_id',
            '默认预设',
            [[def.id, def.name && def.name !== def.id ? def.name : U.name(item) + ' · 默认预设']],
            def.id,
          );
        }
        const response = await fetch(
          '/api/catalog/preset-slots?' + new URLSearchParams({ root: item, mode: state.mode }),
        );
        const data = await response.json();
        if (seq !== ticket) return;
        if (!response.ok) throw new Error(data.error?.message);
        form.slotRows = data.slots.map((n) => ({ id: n.path, name: U.name(n.item) }));
      } catch (err) {
        if (seq === ticket) box.innerHTML = note(U.error(err), 'warn');
      }
    }
    S.bind(form);
    if (standard) {
      bindBudget(form);
      bindWeight(form);
      for (const box of form.querySelectorAll('[data-part-policy]')) {
        box.refresh = () => U.build.partOptions(form, box, icon);
        form.querySelectorAll(`input[name=${box.dataset.partPolicy}]`).forEach((el) => (el.onchange = box.refresh));
      }
    }
    function paint(job) {
      if (!slot.isConnected) return;
      if (App.publicServer && job?.status === 'queued') {
        slot.innerHTML = U.empty('等待计算');
        return;
      }
      if (job && ['queued', 'running'].includes(job.status)) {
        const newTask = !slot.querySelector('.solve-progress');
        showProgress(slot, job);
        if (newTask && slot.getBoundingClientRect().top < 65) slot.scrollIntoView({ block: 'center' });
        return;
      }
      slot.innerHTML = job && job.status !== 'rejected'
        ? U.status(job) + (job.result ? renderResult(job.result) + U.buildDetails(job) : '')
        : U.empty(hints[tab]);
      if (job?.id) {
        slot.dataset.jobId = job.id;
        slot.dataset.jobStatus = job.status;
        if (
          ['optimize', 'preset'].includes(tab) &&
          job.status === 'succeeded' &&
          job.result?.domain?.solution &&
          job.result.domain.storage &&
          slot.querySelector('.assembly')
        )
          U.bindAlternatives(slot, job, renderResult, icon);
        else if (job.result) U.bindLoadoutActions(slot, job);
      }
      slot.querySelectorAll('[data-replace]').forEach((b) => {
        b.onclick = () => execute({ ...job.submitted, apply_candidate_id: b.dataset.replace });
      });
    }
    slot.receiveJob = (id, job) => {
      if (key() === id) paint(job);
    };
    function modeChanged() {
      const profile = field('profile_id');
      if (profile) profile.closest('.form-group').outerHTML = S.control(cmd, 'profile_id');
      presets();
      paint(App.store.getJob(key()));
    }
    form.refreshMode = modeChanged;
    if (tab === 'preset') {
      const trigger = form.querySelector('#preset-root');
      function selectPreset(preset) {
        field('root_item_id').value = preset?.rootId || '';
        field('preset_id').value = preset?.id || '';
        trigger.querySelector('span').textContent = preset?.name || '点击选择默认预设';
        trigger.classList.toggle('is-empty', !preset);
        form.querySelector('.form-error').textContent = '';
        presets();
      }
      trigger.onclick = () => U.build.presetDialog(form, icon, selectPreset);
      selectPreset(U.defaultPresets.find((p) => p.rootId === params.rootItemId));
      if (params.rootItemId && !field('preset_id').value)
        form.querySelector('#preset-box').innerHTML = note('该本体没有可用的默认预设，请重新选择。', 'warn');
    } else if (standard) {
      U.bindPicker(
        form,
        'root_item_id',
        () => U.items.filter((it) => it.buildRoot && !it.disabled),
        { initial: params.rootItemId, exactItemId: true, change: presets, empty: '当前目录没有可配装的物品，请先导入目录。' },
      );
      if (tab === 'sensitivity' && App.publicServer) {
        for (const key of ['build_mode', 'axis', 'budget_max_rub']) {
          const input = field(key);
          input.disabled = true;
          const group = input.closest('.form-group');
          group.hidden = group.inert = true;
        }
      } else if (tab === 'sensitivity') {
        field('build_mode').onchange = presets;
        const axis = field('axis');
        const scope = document.createElement('span');
        scope.className = 'field-hint';
        scope.id = 'weight-axis-help';
        scope.textContent = '权重轴只比较性能，不受预算和可购性限制。价格仅供参考。';
        axis.after(scope);
        const syncAxis = () => {
          scope.hidden = axis.value === 'budget';
          if (scope.hidden) axis.removeAttribute('aria-describedby');
          else axis.setAttribute('aria-describedby', scope.id);
          for (const key of ['budget_max_rub', 'budget_boundary_count']) {
            const input = field(key);
            if (!input) continue;
            input.closest('.form-group').hidden = input.disabled = axis.value === 'weight';
            if (input.disabled) input.setCustomValidity('');
          }
          syncRecoveryFields();
        };
        axis.onchange = syncAxis;
        syncAxis();
      }
      if (!field('root_item_id').value) presets();
    }
    if (needsSource) {
      U.bindPicker(form, 'target_path', () => paths, { empty: '请先选择配装，等待明细加载。' });
      U.bindPicker(form, 'source_result_id', U.builds, {
        initial: params.resultId,
        empty: '请先保存一套配装。',
        change: async (row) => {
          const seq = ++ticket;
          paths = [];
          reset('target_path');
          paint(App.store.getJob(key()));
          if (!row || tab !== 'substitute') return;
          try {
            const data = await U.read('result/show', { result_id: row.id });
            if (seq !== ticket) return;
            const nodes = data.result.nodes;
            paths = nodes
              .filter((n) => n.parentInstanceId)
              .map((n) => ({
                id: n.pathKey,
                name: U.name(n.itemId),
                short: '上级 · ' + U.name(nodes.find((p) => p.instanceId === n.parentInstanceId)?.itemId, true),
              }));
            if (params.targetPath)
              form.querySelector('[data-picker=target_path]').use(paths.find((x) => x.id === params.targetPath));
          } catch (err) {
            form.querySelector('.form-error').textContent = U.error(err);
          }
        },
      });
    }
    U.bindTabs(root, () => ({
      rootItemId: field('root_item_id')?.value,
      resultId: field('source_result_id')?.value,
    }));
    function execute(args) {
      const k = key();
      return U.run(
        k,
        cmd,
        args,
        (job) => {
          job.submitted ??= args;
          document.getElementById('loadouts-result-slot')?.receiveJob?.(k, job);
        },
      );
    }
    S.submitForm(form, async (args) => {
      if (tab === 'preset' && !U.defaultPresets.some((p) =>
        p.id === args.preset_id && p.rootId === args.root_item_id))
        throw Error('请选择可用的默认预设。');
      if (incremental() && !args.preset_id) throw Error('请先选择有默认预设的物品。');
      if (
        tab === 'reprice' &&
        Boolean(args.source_result_id) ===
          Boolean(args.manual_tree_file || form.querySelector('[type=file]').files.length)
      )
        throw Error('请选择一条已保存的配装，或提供一份本地文件，二选一。');
      await S.uploads(form, args);
      return execute(args);
    });
    paint(App.store.getJob(key()));
  }
  U.renderLoadoutCommand = renderCommand;
  const modeChanged = (root) => root.querySelector('#form-loadout-active')?.refreshMode?.();
  App.views.loadouts = { title: '枪械配装', render, onEnter: render, modeChanged };
})(window.TarkovApp);
