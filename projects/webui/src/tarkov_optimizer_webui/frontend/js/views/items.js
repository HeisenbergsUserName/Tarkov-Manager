(function (App) {
  'use strict';
  const U = App.ui,
    S = App.schema,
    { e, state, link, card, table, rub } = U;
  const reasons = {
    no_flea: '禁止跳蚤交易',
    flea_prohibited: '禁止跳蚤交易',
    flea_disabled: '档案未开启跳蚤',
    flea_level_locked: '等级不足',
    globally_disabled: '已停用',
    upstream_price_missing: '暂无报价',
    depth_limit_reached: '已达到易货递归上限',
    task_locked: '任务未完成',
    trader_level_locked: '商人等级不足',
    route_unavailable: '暂无来源',
    capacity_insufficient: '限购数量不足',
  };
  const routeTypes = {
    flea: '跳蚤市场',
    trader: '商人',
    trader_cash: '商人',
    barter: '易货',
    mixed: '组合获取',
    unavailable: '暂无来源',
  };
  U.routeName = (k) => routeTypes[k] || '其他';
  U.barterQuote = (route) => {
    const batches = route.batchCount ?? route.transactionCount;
    const materials = route.inputs.map((input) => {
      const id = input.itemId ?? input.outputItemId;
      const name = U.name(id);
      const count = input.quantity ?? input.requestedCount;
      const price = input.expectedUnitPriceRUB;
      const label = price == null ? '预期单价暂无直接报价' : '预期单价 ' + U.num(price) + ' ₽';
      return `<span class="barter-part"><a class="barter-link" href="${e(U.href('items', { itemId: id }))}"
        aria-label="${e(name + '，' + label)}" data-unit-price="${e(label)}">${e(name)}</a>
        <b>× ${U.num(count)}</b></span>`;
    });
    const estimate = route.estimateComplete
      ? `<span class="mk-estimate">[预估成本${U.num(route.acquisitionCostRUB)}]</span>` : '';
    return `<span class="barter-quote">${batches > 1 ? `<small>${U.num(batches)} 批合计</small>` : ''}
      ${materials.join('<span class="barter-plus">+</span>')} ${estimate}</span>`;
  };

  // Keep the price outside scrolling tables so it cannot be clipped by a cell.
  const tip = document.createElement('div');
  tip.className = 'barter-tip';
  tip.setAttribute('role', 'tooltip');
  tip.hidden = true;
  document.body.append(tip);
  let timer;
  function hidePrice() {
    clearTimeout(timer);
    tip.hidden = true;
  }
  function showPrice(event) {
    const link = event.target.closest?.('.barter-link');
    if (!link) return;
    hidePrice();
    timer = setTimeout(() => {
      if (!link.isConnected || !link.getClientRects().length) return;
      const rect = link.getBoundingClientRect();
      tip.textContent = link.dataset.unitPrice;
      tip.hidden = false;
      const x = rect.left + (rect.width - tip.offsetWidth) / 2;
      const y = rect.top - tip.offsetHeight - 8;
      tip.style.left = Math.max(8, Math.min(x, innerWidth - tip.offsetWidth - 8)) + 'px';
      tip.style.top = (y >= 8 ? y : rect.bottom + 8) + 'px';
    }, event.type === 'focusin' ? 0 : 250);
  }
  for (const type of ['pointerover', 'focusin']) document.addEventListener(type, showPrice);
  for (const type of ['pointerout', 'focusout']) {
    document.addEventListener(type, (event) => {
      if (event.target.closest?.('.barter-link')) hidePrice();
    });
  }
  document.addEventListener('scroll', hidePrice, true);
  window.addEventListener('hashchange', hidePrice);
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') hidePrice();
  });

  function routeQuote(route) {
    if (route.routeType === 'barter') return U.barterQuote(route);
    if (route.routeType === 'mixed' && route.inputs.some((part) => part.routeType === 'barter')) {
      return route.inputs.map(routeQuote).join(' + ');
    }
    return rub(route.costRUB);
  }
  function price(data) {
    if (data.flea) {
      const fields = [
        ['跳蚤市场', data.flea],
        ['商人', data.trader],
      ];
      return (
        U.stats([
          ['获取成本', rub(data.flea.acquisition_cost_rub ?? data.trader.acquisition_cost_rub)],
          ['跳蚤售价（单件）', rub(data.flea.fee?.require_all && data.flea.gross_rub != null
            ? data.flea.gross_rub / data.flea.fee.count : data.flea.fee?.sell_price_rub)],
          ['跳蚤手续费', rub(data.flea.fee_rub)],
        ]) +
        table(
          ['出售方式', '收入', '扣费后', '利润'],
          fields.map(([name, v]) => [name, rub(v.gross_rub), rub(v === data.flea ? v.net_rub : v.gross_rub), rub(v.profit_rub)]),
        ) +
        (data.flea.fee_rub == null
          ? U.note(data.flea.fee?.sell_price_rub == null
            ? (data.salePriceBasis === 'robust_history' ? '历史报价不足或物品禁售，无法计算跳蚤手续费。' : '缺少最近最低价或物品禁售，无法计算跳蚤手续费。')
            : '缺少有效的基础价值，无法计算跳蚤手续费。', 'warn')
          : U.note('跳蚤手续费按' + (data.salePriceBasis === 'robust_history' ? '稳健历史价' : '最近最低价') + '计算，减免 ' + U.num(Number(data.flea.fee.discount_rate) * 100) + '%。利润已减去获取成本。'))
      );
    }
    const b = data.best;
    const rows = [b, ...(data.alternatives || [])].filter(Boolean);
    const why = [...new Set((b?.missingReasons || []).map((r) => reasons[r] || '当前条件下无法计价'))];
    return (
      (b?.complete && b.available
        ? U.stats([
            [b.routeType === 'barter' ? '易货报价' : '最低总成本', routeQuote(b)],
            ['数量', U.num(b.requestedCount)],
            ['来源', U.routeName(b.routeType)],
          ])
        : U.note(why.join('、') || '当前条件下暂无可计价来源。', 'warn')) +
      table(
        ['来源', '获取报价', '批次数', '额外获得'],
        rows
          .filter((x) => x.available)
          .map((x) => [U.routeName(x.routeType), routeQuote(x), x.transactionCount, x.surplusCount]),
        '没有可用记录',
      ) +
      (data.sourceFetchedAt ? `<p class="caption">数据时间 · ${U.time(data.sourceFetchedAt)}</p>` : '')
    );
  }
  function render(root) {
    const params = state.params,
      initial = U.byId.get(params.selected || params.itemId);
    root.innerHTML =
      U.title('物品查询', '搜索物品，选择一条结果后查看详情、获取成本和出售收益。') +
      `<div class="grid grid-workbench">${card(
        '搜索目录',
        `<form id="form-item-search" class="form-stack" data-command="data/search">
 ${S.input('query', '物品名称', 'search', '中文、英文或简称', params.q || '')}
 <div class="form-row-2">${S.select('scope', '范围', [
   ['all', '全部物品'],
   ['gun', '可配装'],
   ['helmet', '头部装备'],
   ['disabled', '已停用'],
 ])}${S.control('data/search', 'limit')}</div>
 ${S.submit('搜索')}</form><div id="item-matches"></div>`,
      )}
 <div id="item-detail">${U.empty('选择左侧物品，详情会在这里显示。')}</div></div>`;
    const form = root.querySelector('#form-item-search'),
      slot = root.querySelector('#item-matches'),
      detail = root.querySelector('#item-detail'),
      query = form.querySelector('[type=search]');
    let selected = initial?.id,
      tab = params.tab === 'sell' ? 'sell' : 'route',
      version = 0;
    const scoped = () =>
      U.items.filter(
        (it) =>
          ({
            gun: it.buildRoot,
            helmet: !!it.head,
            disabled: it.disabled,
            all: true,
          })[form.querySelector('select').value],
      );
    function matches(list) {
      const count = Math.max(1, Math.min(100, Number(form.querySelector('[data-field=limit]').value) || 20));
      slot.innerHTML =
        `<p class="caption">显示 ${Math.min(list.length, count)} 件</p>` +
        (list.length
          ? `<div class="match-list">${list
              .slice(0, count)
              .map(
                (it) =>
                  `<button type="button" data-item="${e(it.id)}" class="match-row ${it.id === selected ? 'selected' : ''}"><span>${e(it.name)}</span><small>${it.disabled ? '已停用' : e(it.short)}</small></button>`,
              )
              .join('')}</div>`
          : U.empty('没有找到相关物品。试试简称，或改为全部物品。'));
      slot.querySelectorAll('[data-item]').forEach(
        (b) =>
          (b.onclick = () => {
            select(b.dataset.item);
            slot.querySelectorAll('[data-item]').forEach((el) => el.classList.toggle('selected', el === b));
          }),
      );
    }
    function filter() {
      version++;
      matches(U.match(scoped(), query.value));
    }
    query.oninput = filter;
    form.onchange = filter;
    S.submitForm(form, async (args) => {
      if (!args.query) {
        filter();
        return;
      }
      const id = ++version;
      delete args.scope;
      const data = await U.read('data/search', args);
      if (id !== version) return;
      const ids = new Set(data.results.map((x) => x.itemId));
      const found = scoped().filter((it) => ids.has(it.id));
      matches(found.length ? found : U.match(scoped(), query.value));
    });
    function select(id) {
      const it = U.byId.get(id);
      if (!it) return;
      selected = id;
      state.params.selected = id;
      state.params.tab = tab;
      state.params.q = query.value;
      const cmd = 'price/' + tab;
      const links = [link('market', { q: it.short || it.name }, '查看行情')];
      if (it.buildRoot)
        links.unshift(
          link('loadouts', { tab: 'optimize', rootItemId: id }, '带入配装', true),
          link('loadouts', { tab: 'preset', rootItemId: id }, '从预设开始'),
        );
      if (it.head?.position)
        links.push(link('head', { [it.head.position === 'head' ? 'helmetId' : 'itemId']: id }, '带入头部兼容'));
      detail.innerHTML = card(
        it.name,
        `<div class="btn-row">${links.join('')}<button class="btn btn-ghost btn-sm" id="toggle-item">${it.disabled ? '恢复使用' : '停用物品'}</button></div>
  <p class="caption">${e(it.short)} ${it.disabled ? '· 已停用，恢复后可参与计算' : ''}</p><div class="description"></div>
  <div class="subtabs">${['route', 'sell'].map((t) => `<button class="subtab-btn ${tab === t ? 'active' : ''}" data-price="${t}">${t === 'sell' ? '出售收益' : '获取成本'}</button>`).join('')}</div>
  <form class="form-stack" id="form-price-${tab}" data-command="${cmd}">
  <div class="form-row-2">${S.control(cmd, 'quantity')}${S.control(cmd, 'price_mode')}</div>
  ${S.advanced(cmd, ['item_id', 'quantity', 'price_mode', 'availability'])}
  ${S.submit(tab === 'sell' ? '计算出售收益' : '查询获取成本')}</form><div class="price-output"></div>`,
      );
      const pf = detail.querySelector('form'),
        output = detail.querySelector('.price-output'),
        description = detail.querySelector('.description');
      App.api
        .getCatalogItems([id], null, state.locale)
        .then((r) => {
          const desc = r.items?.[0]?.description;
          if (desc) description.innerHTML = U.detail('物品介绍', e(desc));
        })
        .catch(() => {});
      detail.querySelectorAll('[data-price]').forEach(
        (b) =>
          (b.onclick = () => {
            tab = b.dataset.price;
            select(id);
          }),
      );
      if (!App.publicServer) detail.querySelector('#toggle-item').onclick = async () => {
        if (!confirm((it.disabled ? '恢复' : '停用') + '「' + it.name + '」？此设置影响全部模式。')) return;
        try {
          await U.read(it.disabled ? 'data/enable' : 'data/disable', { item_id: id });
          await U.load();
          select(id);
          filter();
        } catch (err) {
          App.store.toast(U.error(err), 'err');
        }
      };
      S.bind(pf);
      S.submitForm(pf, (args) =>
        U.run('item:' + id + cmd + state.mode, cmd, { ...args, item_id: id }, (job) => {
          if (job.id) {
            output.dataset.jobId = job.id;
            output.dataset.jobStatus = job.status;
          }
          output.innerHTML = U.status(job) + (job.result ? price(job.result) + U.tech(job.result) : '');
        }),
      );
      if (!it.disabled) pf.requestSubmit();
    }
    filter();
    if (initial) select(initial.id);
    else if (params.q) form.requestSubmit();
  }
  App.views.items = { title: '物品查询', render, onEnter: render };
})(window.TarkovApp);
