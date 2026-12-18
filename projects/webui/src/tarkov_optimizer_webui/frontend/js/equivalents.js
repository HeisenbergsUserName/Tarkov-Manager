(function (App) {
  'use strict';
  const U = App.ui,
    { e, rub } = U;
  let openPanel = null;
  function close() {
    if (!openPanel) return;
    const { drawer, line } = openPanel;
    line.setAttribute('aria-expanded', 'false');
    drawer.remove();
    openPanel = null;
  }
  document.addEventListener(
    'click',
    (ev) => {
      if (openPanel && !openPanel.drawer.contains(ev.target) && !openPanel.line.contains(ev.target)) close();
    },
    true,
  );
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape' && openPanel) {
      const { line } = openPanel;
      close();
      line.focus({ preventScroll: true });
    }
  });
  window.addEventListener('hashchange', close);
  function show(line, panel, data, choose, icon) {
    const again = openPanel?.line === line;
    close();
    if (again) return;
    const drawer = document.createElement('aside');
    drawer.className = 'variant-drawer';
    drawer.setAttribute('aria-label', '同属性替换');
    line.setAttribute('aria-expanded', 'true');
    openPanel = { drawer, line };
    const current = panel.options.find((o) => o.key === data.key);
    const label = data.view.incrementalCosts ? '整套净支出' : '整套支出';
    drawer.innerHTML = `<header><h3>同属性替换</h3>
      <button type="button" class="variant-close" aria-label="关闭替换方案">×</button></header>
      <div class="variant-caption"><span>${panel.limited ? '已核验 ' + panel.options.length + ' 件，未列全' : panel.options.length + ' 件物品'}</span><span>按${label}从低到高</span></div>
      ${panel.group ? '<p class="variant-hint">更换后自动选用总价最低的下级组合。可在左侧逐项调整。</p>' : ''}
      <div class="variant-list">${panel.options
        .map((o, i) => {
          const delta = o.cost - current.cost,
            selected = o.key === data.key;
          return `<button type="button" class="variant-option" data-choice="${i}" aria-pressed="${selected}">
          <span class="variant-price"><strong>${rub(o.cost)}</strong>
          ${i === 0 ? '<b>最低价</b>' : ''}
          <small>${selected ? '当前方案' : delta === 0 ? '同价' : (delta > 0 ? '+' : '−') + rub(Math.abs(delta))}</small></span>
          <span class="variant-item">${icon(o.itemId, U.name(o.itemId))}<span>${e(U.name(o.itemId))}</span></span>
        </button>`;
        })
        .join('')}</div>`;
    line.closest('.assembly').append(drawer);
    const rect = line.closest('.card').getBoundingClientRect();
    drawer.style.left = Math.min(rect.right + 14, innerWidth - drawer.offsetWidth - 14) + 'px';
    drawer.style.top =
      Math.max(74, Math.min(line.getBoundingClientRect().top - 10, innerHeight - drawer.offsetHeight - 18)) + 'px';
    drawer.querySelector('.variant-close').onclick = close;
    drawer.querySelectorAll('[data-choice]').forEach(
      (btn) =>
        (btn.onclick = () => {
          if (!btn.isConnected || stateBusy()) return;
          const option = panel.options[Number(btn.dataset.choice)];
          close();
          if (option !== current) choose(option.key);
        }),
    );
  }

  // A mode change can detach the busy tree while the same page still has an
  // outstanding search. Never use visibility of a spinner as the lock.
  const active = new Set();
  const stateBusy = () =>
    active.size > 0 || U.isLoadoutRunning?.() ||
    Object.entries(App.store.state.jobsByKey || {}).some(
      ([key, job]) => key.startsWith('loadout/') && ['running', 'queued'].includes(job?.status),
    );
  function mark(slot, data, choose, icon) {
    const panels = new Map(data.panels.map((p) => [p.anchor, p]));
    for (const node of slot.querySelectorAll('[data-build-item]')) {
      const panel = panels.get(node.dataset.buildItem);
      if (!panel) continue;
      node.classList.toggle('variant-group', panel.group);
      const line = node.querySelector('.part-line');
      line.classList.add('has-variants');
      line.setAttribute('aria-expanded', 'false');
      const tag = document.createElement('span');
      tag.className = 'variant-tag';
      tag.textContent = '同属性 · ' + panel.options.length;
      line.querySelector('.node-title').append(tag);
      line.onclick = (ev) => {
        if (ev.target.closest('.node-toggle') && line.matches('summary')) {
          close();
          return;
        }
        ev.preventDefault();
        if (line.isConnected && !stateBusy()) show(line, panel, data, choose, icon);
      };
      if (!line.matches('summary'))
        line.onkeydown = (ev) => {
          if (['Enter', ' '].includes(ev.key)) {
            ev.preventDefault();
            if (line.isConnected && !stateBusy()) show(line, panel, data, choose, icon);
          }
        };
    }
  }

  U.bindAlternatives = function (slot, job, render, icon) {
    if (openPanel && !openPanel.line.isConnected) close();
    const state = (job.variants ??= {});
    const result = job.result;
    const owner = (slot.variantOwner = {});
    const current = () => slot.variantOwner === owner && slot.isConnected &&
      slot.dataset.jobId === job.id && slot.querySelector('.assembly');
    function paint() {
      if (!current()) return;
      close();
      const data = state.preview || state.data;
      const changed = data && data.key !== data.original;
      const preview = { domain: data?.view, context: result.context };
      const unproven =
        changed && result.status === 'FEASIBLE'
          ? U.note('原方案尚未证明全局最优，替换价格仅比较已核验的候选。', 'warn')
          : '';
      const replacement = changed
        ? `<div class="variant-reset"><span>${state.pending ? '替换预览' : result.persistence?.resultId ? '当前为替换预览，已保存方案保持不变。' : '已应用同属性替换'}</span>
        <button type="button" class="btn btn-sm btn-outline" data-original ${state.pending ? 'disabled' : ''}>恢复原方案</button></div>`
        : '';
      const keepFull = slot.querySelector('[data-stats-view=full]')?.getAttribute('aria-pressed') === 'true';
      const collapsed = new Set(
        [...slot.querySelectorAll('[data-build-item] > details:not([open])')].map(
          (x) => x.parentElement.dataset.buildItem,
        ),
      );
      const selection = changed ? data.key : '';
      const detailsOpen = slot.querySelector('.build-details')?.open;
      slot.innerHTML =
        replacement + unproven + render(changed ? preview : result) + U.buildDetails(job);
      const details = slot.querySelector('.build-details');
      if (details && detailsOpen != null) details.open = detailsOpen;
      U.bindLoadoutActions(slot, job, selection);
      if (keepFull) {
        slot.querySelector('[data-stats-more]').hidden = false;
        for (const button of slot.querySelectorAll('[data-stats-view]'))
          button.setAttribute('aria-pressed', String(button.dataset.statsView === 'full'));
      }
      for (const group of slot.querySelectorAll('[data-build-item] > details'))
        if (collapsed.has(group.parentElement.dataset.buildItem)) group.open = false;
      if (state.pending) {
        const area = slot.querySelector('.assembly');
        area.querySelector('.part-tree').setAttribute('aria-busy', 'true');
        const msg = document.createElement('span');
        msg.className = 'variant-loading';
        msg.setAttribute('role', 'status');
        msg.textContent = state.preview ? '正在核对替换方案…' : '正在查找同属性方案…';
        area.querySelector('header h3').append(msg);
        slot.querySelectorAll('[data-output],.build-details button').forEach((b) => (b.disabled = true));
        if (details) {
          details.querySelector('pre').textContent = '正在核对当前方案…';
          details.ontoggle = () => {
            if (!details.isConnected) return;
            if (job.detailView) job.detailView.open = details.open;
            else job.open = details.open;
          };
        }
        return;
      }
      const original = slot.querySelector('[data-original]');
      if (original)
        original.onclick = () => {
          if (!stateBusy()) choose(data.original);
        };
      if (state.error || data?.limited) {
        const area = slot.querySelector('.assembly');
        area.insertAdjacentHTML(
          'beforebegin',
          U.note(state.error || '同属性检索达到时限，仅显示已核验的选项。', 'warn'),
        );
      }
      if (data?.panels.length) mark(slot, data, choose, icon);
    }
    function choose(selection) {
      if (!current() || state.pending || (selection && stateBusy())) return;
      if (selection) {
        const { original, views } = state.data;
        const view = selection === original ? result.domain : views?.[selection];
        if (!view?.tree || !view.storage) {
          App.store.toast('候选方案已失效，请重新计算。', 'err');
          return;
        }
        state.preview = { key: selection, original, view };
      }
      state.error = null;
      active.add(state);
      state.pending = Promise.resolve()
        .then(() => App.api.equivalents(job.id, selection))
        .then((data) => {
          if (selection && (data.key !== selection || data.original !== state.data.original ||
              !data.view?.tree || !data.view.storage || !Array.isArray(data.panels)))
            throw Error('返回的替换方案与选择不一致。');
          state.data = data;
        })
        .catch((err) => {
          if (['capacity_full', 'queue_cancelled'].includes(err.code)) return;
          state.error = err.status === 404 ? '计算记录已过期，请重新计算后再替换。' : U.error(err);
        })
        .finally(() => {
          active.delete(state);
          state.preview = null;
          state.pending = null;
          paint();
        });
      paint();
    }
    if (state.pending) {
      paint();
      state.pending.then(paint);
    } else if (state.data || state.error) {
      paint();
    } else {
      choose('');
    }
  };
})(window.TarkovApp);
