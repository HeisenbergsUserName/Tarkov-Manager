(function (App) {
  'use strict';
  const U = App.ui,
    S = App.schema,
    { e, link, card, state } = U;
  const tabs = { list: '我的方案', reprice: '重新计价', substitute: '替换物品' };

  function actions(id, parent) {
    return `<nav class="saved-actions" aria-label="方案操作">
      ${link('results', { tab: 'reprice', resultId: id }, '重新计价', true)}
      ${link('results', { tab: 'substitute', resultId: id }, '替换物品')}
      ${parent ? link('results', { resultId: parent }, '查看来源记录') : ''}
    </nav>`;
  }

  function render(root) {
    const p = state.params;
    if (p.tab === 'reprice' || p.tab === 'substitute') {
      U.renderLoadoutCommand(root, p.tab, '已保存结果', U.tabs(tabs, p.tab));
      return;
    }
    root.innerHTML =
      U.title('已保存结果', '查看保存时的配装。重新计价或替换物品后可另存为新方案。') +
      `<div class="grid grid-workbench">
      ${card(
        '我的方案',
        `<form id="form-result-list" data-command="result/list" class="form-stack">
          ${S.input('filter', '查找记录', 'search', '按名称、日期或模式筛选', p.q || '')}
          <button class="btn btn-outline" type="submit">刷新记录</button>
        </form><div id="saved-list"></div>`,
      )}
      <div id="saved-detail"></div></div>`;
    const list = root.querySelector('#saved-list'),
      detail = root.querySelector('#saved-detail'),
      form = root.querySelector('#form-result-list'),
      input = form.querySelector('input');
    const selected = p.resultId || '';
    function refresh() {
      const query = input.value.trim().toLowerCase();
      const rows = U.saved.filter((r) =>
        [U.savedName(r), U.name(r.root), r.id].some((text) => text.toLowerCase().includes(query)),
      );
      list.innerHTML = rows.length
        ? `<div class="match-list">${rows.map((row) =>
            `<a class="match-row ${row.id === selected ? 'selected' : ''}"
              href="${e(U.href('results', { resultId: row.id, q: input.value }))}" data-open="${e(row.id)}">
              <strong>${e(U.name(row.root, true))}</strong>
              <small>${e(row.mode.toUpperCase())} · ${e(U.time(row.date))}${row.valid ? '' : ' · 无效'}</small></a>`,
          ).join('')}</div>`
        : U.empty(query ? '没有匹配的方案。' : '配装完成后点击「保存结果」，即可在这里查阅。') +
          `<div class="btn-row">${link('loadouts', {}, '去配装')}${link('results', { tab: 'reprice' }, '导入本地方案')}</div>`;
    }
    form.oninput = refresh;
    form.onsubmit = async (event) => {
      event.preventDefault();
      try {
        await U.load();
        if (root.contains(form)) refresh();
      } catch (err) {
        App.store.toast(U.error(err), 'err');
      }
    };
    function open(row) {
      detail.innerHTML = card(U.savedName(row), '<div id="saved-view"></div>');
      const area = detail.querySelector('#saved-view');
      App.api.runJob('result/show', { result_id: row.id }, {
        onUpdate(job) {
          if (!area.isConnected) return;
          area.innerHTML = U.status(job);
          if (!job.result) return;
          const { summary, result } = job.result;
          if (summary.module !== 'loadout' || summary.resultId !== row.id) {
            area.innerHTML = U.note('该记录不是可查看的配装方案。', 'warn');
            return;
          }
          area.dataset.jobId = job.id;
          area.dataset.jobStatus = job.status;
          area.innerHTML = `<div id="saved-display"></div>${actions(row.id, summary.parentResultId)}${U.buildDetails(job)}`;
          const body = area.querySelector('#saved-display');
          const draw = (labels) => {
            body.innerHTML = U.loadoutResult({ ...result.payload, context: result.context }, labels, true);
          };
          draw();
          U.bindBuildDetails(area, job, '');
          if (result.context.catalogRevision !== U.revision) {
            App.api.getCatalogItems(result.nodes.map((n) => n.itemId), result.context.catalogRevision, state.locale)
              .then((data) => draw(new Map(data.items.map((it) => [it.itemId, it.name]))))
              .catch(() => {});
          }
        },
      }).catch((err) => { if (area.isConnected) area.innerHTML = U.note(U.error(err), 'danger'); });
    }
    refresh();
    const row = U.saved.find((r) => r.id === selected);
    if (row) open(row);
    else detail.innerHTML = card('方案详情', U.empty(selected ? '未找到对应的配装方案。' : '选择左侧方案，查看属性、结构和详情。'));
  }

  App.views.results = {
    title: '已保存结果', render, onEnter: render,
    modeChanged: (root) => root.querySelector('#form-loadout-active')?.refreshMode?.(),
  };
})(window.TarkovApp);
