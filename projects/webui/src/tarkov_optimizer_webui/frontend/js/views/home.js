(function (App) {
  'use strict';
  const U = App.ui,
    { e, state, link, card } = U;
  const routes = [
    [
      'loadouts',
      '枪械配装',
      '选择游戏物品，设置预算，比较方案。',
      '开始配装',
      'M3 6h18M3 12h18M3 18h18M8 3v6M16 9v6M10 15v6',
    ],
    ['market', '跳蚤分析', '查看物品行情、获取成本和手续费。', '查看行情', 'M3 3v18h18M6 15l5-6 4 3 6-8'],
    [
      'items',
      '物品查询',
      '按名称找物品，查看获取成本和出售收益。',
      '浏览物品',
      'M16 16l5 5M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0',
    ],
  ];
  function status(info) {
    const slot = document.getElementById('readiness');
    if (!slot || !info) return;
    const missing = !info.exists || !info.activeItemCount || !info.activeEconomyGenerations?.[state.mode];
    slot.innerHTML = missing
      ? `<div class="condition-box warn"><div>${!info.exists ? '先创建本地数据库。' : !info.activeItemCount ? '还没有物品目录。' : '当前模式暂无报价，切换模式或导入市场数据。'}</div>${link('data', { tab: info.exists ? 'refresh' : 'db' }, '去设置')}</div>`
      : '';
  }
  function render(root) {
    root.innerHTML = `<div id="readiness"></div><section class="welcome">
 <div class="eyebrow">TARKOV LAB <span></span> ${state.mode.toUpperCase()}</div>
 <h1>塔科夫配装与市场工作台</h1>
 <form id="quick-search">${U.picker('quick', '查找游戏物品', { placeholder: App.publicServer ? '输入名称或简称，查看物品目录' : '输入名称或简称，查看本地目录' })}<button class="btn btn-primary">搜索物品</button></form>
 <div class="welcome-meta">${App.publicServer ? '物品目录' : '本地目录'} · ${U.num(U.items.length)} 件物品<span>${App.publicServer ? 'Tarkov.dev 行情每 30 分钟更新，保留最近 30 天的记录' : '报价来自本地快照，切换模式不会联网'}</span></div></section>
 <div class="grid grid-3 gateways">${routes.map(([k, title, note, action, path]) => `<a href="#/${k}" class="card gateway"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg><h2>${title}</h2><p>${note}</p><strong>${action}　→</strong></a>`).join('')}</div>
 ${card(
   '最近保存',
   U.saved.length
     ? U.saved
         .slice(0, 5)
         .map(
           (r) =>
             `<a class="saved-row" href="${U.href('results', { resultId: r.id })}">${e(U.savedName(r))}<span>打开 →</span></a>`,
         )
         .join('') + link('results', {}, '查看全部')
     : U.empty('完成配装后点击「保存结果」，下次就能从这里继续。'),
   'data-local-only',
 )}`;
    status(App.store.getJob('home:db_status')?.result);
    U.bindPicker(root, 'quick', U.items, {
      free: true,
      change: (it) => {
        if (it) App.store.navigate('items', { itemId: it.id });
      },
    });
    root.querySelector('form').onsubmit = (ev) => {
      ev.preventDefault();
      App.store.navigate('items', { q: root.querySelector('[type=search]').value.trim() });
    };
  }
  App.views = { ...App.views, home: { title: '工作台', render, onEnter: render, status } };
})(window.TarkovApp);
