(function (App) {
  'use strict';
  const U = App.ui, S = App.schema, { e, state, num } = U;
  const cmd = 'market/radar';
  const basis = { last_low: '最近最低价', robust_history: '稳健历史价', acquisition_cost: '获取成本' };
  const sizes = { small: '小', medium: '中', large: '大' };
  let size = 'medium';
  try {
    const saved = App.publicServer ? null : localStorage.getItem('market.size');
    if (Object.hasOwn(sizes, saved)) size = saved;
  } catch {}
  const money = (v, blocked = false) => v == null ? (blocked ? '禁售' : '—') : num(v);
  function channels(routes) {
    const counts = { flea: 0, trader_cash: 0, barter: 0 };
    for (const route of routes) counts[route.routeType]++;
    return [counts.flea && '跳蚤', counts.trader_cash && '直购 × ' + counts.trader_cash,
      counts.barter && '易货 × ' + counts.barter].filter(Boolean).join('，');
  }
  function channel(q, mode) {
    if (q.routeType === 'flea') return '跳蚤直购';
    const name = U.traders.find((trader) => trader.id === q.traderId)?.name || '其他商人';
    const kind = q.routeType === 'barter' ? '易货' : '直购';
    const level = q.requiredTraderLevel == null ? '' : ' LL' + q.requiredTraderLevel;
    const task = q.taskUnlockId && U.tasks.find((t) => t.mode === mode && t.id === q.taskUnlockId);
    const unlock = q.taskUnlockId ? ' [完成' + (task?.name || '任务 ' + q.taskUnlockId) + ']' : '';
    return e(kind + ' · ' + name + level + unlock);
  }
  function product(r) {
    const it = U.byId.get(r.itemId);
    const title = r.names?.[state.locale] || r.names?.en || it?.name || r.itemId;
    const icon = size === 'small' ? '' : `<span class="mk-icon">${it?.icon
      ? `<img loading="lazy" decoding="async" ${U.iconSource(it.icon)} alt="">`
      : '<svg viewBox="0 0 24 24" width="68%" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5"/></svg>'}</span>`;
    return `<a class="mk-item" href="${e(U.href('items', { itemId: r.itemId }))}" title="${e(title)}">${icon}<span>${e(title)}</span></a>`;
  }
  function routeDetails(r) {
    const rows = r.routes.map((q) => [channel(q, r.mode),
      q.routeType === 'barter' ? U.barterQuote(q) : money(q.acquisitionCostRUB)]);
    return U.table(['获取渠道', '获取报价'], rows);
  }
  function display(slot, response) {
    const { result: d, request } = response;
    const rows = d.rows, gap = request.gap, resale = gap.view === 'quote_resale';
    const extraReference = request.basis !== 'last_low';
    const extraSale = resale && gap.salePriceBasis !== 'last_low';
    const count = 40, pages = Math.ceil(rows.length / count);
    let page = 0;
    const open = new Set();
    const labels = [d.mode.toUpperCase(), U.time(d.sourceUTC), '参考价 · ' + basis[request.basis],
      resale ? '售价 · ' + basis[gap.salePriceBasis] : '跳蚤买入 → 商人回收'];
    if (resale) labels.push('手续费减免 ' + num(Number(gap.feeDiscountRate) * 100) + '%');
    const missingHistory = (request.basis === 'robust_history' || (resale && gap.salePriceBasis === 'robust_history'))
      && rows.length && !rows.some((r) => r.history?.basisUsable);
    slot.innerHTML = `<div class="mk-info"><strong>${num(rows.length)} 件物品</strong>
      ${labels.map((label) => `<span>${e(label)}</span>`).join('')}<span>金额单位 ₽</span>
      <div class="mk-pages"></div></div>
      ${missingHistory ? U.note('所选时段的历史报价不足，稳健历史价留空。', 'warn') : ''}
      <div class="mk-list"></div>` + U.tech(response);
    const list = slot.querySelector('.mk-list'), pager = slot.querySelector('.mk-pages');
    function draw() {
      pager.innerHTML = pages > 1 ? `<button type="button" data-step="-1" aria-label="上一页" ${page ? '' : 'disabled'}>‹</button>
        <span>${page + 1} / ${pages}</span><button type="button" data-step="1" aria-label="下一页" ${page + 1 === pages ? 'disabled' : ''}>›</button>` : '';
      if (!rows.length) {
        list.innerHTML = U.empty('没有符合条件的物品，请更换关键词或减少筛选条件。');
        return;
      }
      const columns = ['物品', ...(extraReference ? ['参考价'] : []), '最近最低价', '挂单', '商人回收价',
        '获取渠道', ...(extraSale ? ['跳蚤售价'] : []), '建议卖给'];
      const html = rows.slice(page * count, (page + 1) * count).map((r, i) => {
        const n = r.routes.length, id = 'mk-more-' + i;
        const toggle = n ? `<button type="button" class="mk-route" data-row="${i}" aria-expanded="${open.has(r.itemId)}"
          aria-controls="${id}" title="查看全部 ${n} 条报价">${channels(r.routes)} <span aria-hidden="true">⌄</span></button>` : '—';
        const cells = [product(r), ...(extraReference ? [money(r.priceRUB)] : []),
          money(r.lastLowPriceRUB, r.noFlea), num(r.offerCount), money(r.bestTraderSalePriceRUB),
          toggle, ...(extraSale ? [money(r.salePriceRUB, r.noFlea)] : []),
          r.recommendedExit ? U.routeName(r.recommendedExit) : '—'];
        return `<tr class="mk-data">${cells.map((cell) => '<td>' + cell + '</td>').join('')}</tr>` +
          (n ? `<tr id="${id}" class="mk-more" ${open.has(r.itemId) ? '' : 'hidden'}><td colspan="${columns.length}">${routeDetails(r)}</td></tr>` : '');
      }).join('');
      list.innerHTML = `<table class="mk-table"><thead><tr>${columns.map((c) => '<th scope="col">' + c + '</th>').join('')}</tr></thead><tbody>${html}</tbody></table>`;
    }
    pager.onclick = (event) => {
      const b = event.target.closest('[data-step]');
      if (!b || b.disabled) return;
      page += Number(b.dataset.step);
      draw();
      list.scrollTop = 0;
    };
    list.onclick = (event) => {
      const b = event.target.closest('[data-row]');
      if (!b) return;
      const id = rows[page * count + Number(b.dataset.row)].itemId;
      if (open.has(id)) open.delete(id); else open.add(id);
      b.setAttribute('aria-expanded', String(open.has(id)));
      list.querySelector('#' + b.getAttribute('aria-controls')).hidden = !open.has(id);
    };
    draw();
    return draw;
  }

  function render(root) {
    const key = cmd + ':' + state.mode;
    const main = ['category_ids', 'view', 'quantity', 'sort_by'];
    const scale = Object.entries(sizes).map(([value, text], i) =>
      `<button type="button" data-scale="${value}" aria-pressed="${size === value}"><svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">${Array.from({length: 4-i}, (_, j) => `<rect x="1" y="${1+j*(4+i*1.5)}" width="14" height="${1.8+i*1.6}" rx=".8"/>`).join('')}</svg>${text}</button>`).join('');
    root.innerHTML = `<section class="mk-work" data-size="${size}">
      <div class="mk-title"><h1>跳蚤分析</h1>
        <div class="mk-density" role="group" aria-label="显示模式">${scale}</div></div>
      <form class="mk-form card" data-command="${cmd}">
        <div class="mk-controls">
          ${U.picker('query', '物品关键词', { placeholder: '搜索名称或简称，留空显示全部' })}
          ${main.map((k) => S.control(cmd, k)).join('')}
          <button class="btn btn-primary" type="submit">查询行情 →</button>
        </div>
        ${S.advanced(cmd, ['query', ...main])}
        <div class="form-error" role="alert"></div>
      </form>
      <section id="market-output" class="card" aria-label="行情与差价"></section></section>`;
    const form = root.querySelector('.mk-form'), slot = root.querySelector('#market-output');
    const query = form.querySelector('#pick-query');
    S.bind(form);
    U.bindPicker(form, 'query', U.items, { free: true, exactItemId: true });
    query.value = state.params.q || '';
    const view = form.querySelector('#field-view');
    function syncView() {
      const resale = view.value === 'quote_resale';
      form.querySelector('#field-sale_price_basis').closest('.form-group').hidden = !resale;
      form.querySelector('[data-fee-levels]').hidden = !resale;
    }
    view.onchange = syncView;
    syncView();
    let redraw;
    root.querySelector('.mk-density').onclick = (event) => {
      const button = event.target.closest('[data-scale]');
      if (!button) return;
      size = button.dataset.scale;
      try { if (!App.publicServer) localStorage.setItem('market.size', size); } catch {}
      root.querySelector('.mk-work').dataset.size = size;
      root.querySelectorAll('[data-scale]').forEach((b) => b.setAttribute('aria-pressed', String(b === button)));
      const list = slot.querySelector('.mk-list');
      const position = list && list.scrollHeight > list.clientHeight ? list.scrollTop / (list.scrollHeight - list.clientHeight) : 0;
      redraw?.();
      if (list) list.scrollTop = position * (list.scrollHeight - list.clientHeight);
    };
    function paint(job) {
      if (!slot.isConnected) return;
      slot.dataset.jobId = job.id || '';
      slot.dataset.jobStatus = job.status;
      slot.innerHTML = U.status(job);
      redraw = job.result ? display(slot, job.result) : null;
    }
    S.submitForm(form, async (args) => {
      args.query = form.querySelector('[data-field=query]').value || query.value.trim();
      state.params.q = query.value;
      return U.run(key, cmd, args, paint);
    });
    const pending = App.store.getJob(key);
    if (pending && ['queued', 'running'].includes(pending.status)) {
      paint(pending);
      const unsubscribe = App.store.subscribe((_, topic) => {
        if (!slot.isConnected) return unsubscribe();
        if (topic !== 'job:' + key) return;
        const job = App.store.getJob(key);
        paint(job);
        if (!['queued','running'].includes(job.status)) unsubscribe();
      });
    } else form.requestSubmit();
  }
  App.views.market = { title: '跳蚤分析', render, onEnter: render };
})(window.TarkovApp);

