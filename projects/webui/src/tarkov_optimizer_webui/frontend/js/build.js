(function (App) {
  'use strict';
  const U = App.ui,
    { e, stats, rub } = U;

  const partPolicies = {
    sights: { label: '瞄具', stat: 'sightingRange', metric: '瞄准距离', unit: 'm' },
    magazine: { label: '弹匣', stat: 'capacity', metric: '容量', unit: '发' },
  };
  const indexed = new WeakMap();
  function parts(rootId) {
    if (!rootId) return U.buildParts;
    const root = U.byId.get(rootId);
    if (!root?.buildRoot) return [];
    if (!indexed.has(root)) indexed.set(root, root.partIndexes.map((i) => U.items[i]));
    return indexed.get(root);
  }
  function candidates(rootId, policy) {
    if (!rootId) return [];
    if (policy === 'sights') return parts(rootId).filter((it) => it.isSight);
    return (U.byId.get(rootId)?.magazines || []).map((id) => U.byId.get(id));
  }
  function revealSelection(list) {
    const row = list.querySelector('input:checked')?.closest('label');
    if (!row || !list.clientHeight) return;
    const offset = row.getBoundingClientRect().top - list.getBoundingClientRect().top;
    if (offset < 0 || offset + row.offsetHeight > list.clientHeight)
      list.scrollTop += offset - (list.clientHeight - row.offsetHeight) / 2;
  }

  function openPartDialog(form, box, root, icon, select) {
    const key = box.dataset.partPolicy;
    const policy = partPolicies[key];
    openChoiceDialog(form, {
      ...policy, icon, original: box.dataset.selected, items: candidates(root?.id, key),
      caption: root?.short || root?.name,
      emptyText: root ? `该本体没有可选${policy.label}。` : '请先选择武器本体。',
      allowClear: true,
      apply(item) {
        if (box.dataset.root === (root?.id || '')) select(item);
      },
    });
  }

  function presetDialog(form, icon, apply) {
    openChoiceDialog(form, {
      label: '默认预设', metric: '名称', items: U.defaultPresets, icon, apply,
      original: form.querySelector('[data-field=preset_id]').value,
      emptyText: '当前目录没有可改装的枪械默认预设。',
    });
  }

  function openChoiceDialog(form, { label, stat, metric, unit, items, original, icon, apply, caption, emptyText, allowClear }) {
    const dialog = document.createElement('dialog');
    dialog.className = 'part-dialog';
    dialog.setAttribute('aria-labelledby', 'part-dialog-title');
    const byId = new Map(items.map((it) => [it.id, it]));
    const maximum = stat ? Math.max(1, ...items.map((it) => it.gameStats?.[stat] ?? 0)) : 1;
    const card = (it) => {
      const blocked = it.disabled || it.buildDisabled;
      const value = it.gameStats?.[stat];
      const weight = it.gameStats?.weight;
      const short = it.short && it.short !== it.name ? it.short : '';
      return `<label class="part-result${stat ? '' : ' preset-card'}" title="${e(it.name)}">
        ${icon(it.iconId || it.id, it.name, true)}
        ${blocked ? '<span class="part-disabled">已禁用</span>' : ''}
        <span class="part-description"><strong>${e(it.name)}</strong><small>${e(short)}</small></span>
        ${stat ? `<span class="part-value">
          <b>${value == null ? '—' : e(value) + ' ' + unit}</b>
          <span>${weight == null ? '—' : Math.round(weight * 1000) + ' g'}</span>
          <span class="part-bar" aria-hidden="true" style="--value:${(value ?? 0) / maximum * 100}%"></span>
        </span>` : ''}
        <input type="radio" name="part-draft" value="${e(it.id)}" ${it.id === original ? 'checked' : ''} ${blocked ? 'disabled' : ''}>
      </label>`;
    };
    dialog.innerHTML = `<header>
        <h2 id="part-dialog-title">${label}选择</h2>
        <span>${e(caption)}</span>
        <button type="button" data-dismiss aria-label="关闭">×</button>
      </header>
      <div class="part-search">
        <input class="form-control" type="search" autofocus autocomplete="off" aria-label="搜索${label}"
          placeholder="${stat ? '搜索中文名、英文名、简称或完整物品 ID' : '搜索预设名、本体名、简称或完整 ID'}">
        <button type="button" data-sort-parts></button>
        <span role="status"></span>
      </div>
      <div class="part-results" role="radiogroup" aria-label="${label}候选">
        ${items.map(card).join('')}
        <p hidden></p>
      </div>
      <footer>
        <span>当前选择</span><output></output>
        ${allowClear ? '<button type="button" class="btn btn-ghost" data-unlimited>设为不限制</button>' : ''}
        <button type="button" class="btn btn-outline" data-dismiss>取消</button>
        <button type="button" class="btn btn-primary" data-apply>完成</button>
      </footer>`;
    // Keep the draft radios and the search field outside the calculation form.
    form.after(dialog);
    const list = dialog.querySelector('.part-results');
    const columns = 4;
    list.style.setProperty('--columns', columns);
    list.style.setProperty('--rows', Math.min(3, Math.max(1, Math.ceil(items.length / columns))));
    const cards = [...list.querySelectorAll('label')].map((el, i) => ({ el, item: items[i] }));
    const sortButton = dialog.querySelector('[data-sort-parts]');
    const collator = new Intl.Collator(U.state.locale, { numeric: true });
    let ascending = true;
    function sortCards() {
      cards.sort(({ item: a }, { item: b }) => {
        if (!stat) return (ascending ? 1 : -1) * collator.compare(a.name, b.name);
        const x = a.gameStats?.[stat], y = b.gameStats?.[stat];
        if ((x == null) !== (y == null)) return x == null ? 1 : -1;
        return (ascending ? x - y : y - x) || collator.compare(a.name, b.name);
      });
      list.append(...cards.map(({ el }) => el));
      list.scrollTop = 0;
      sortButton.textContent = metric + (ascending ? ' ↑' : ' ↓');
      sortButton.title = ascending ? '切换为降序' : '切换为升序';
      sortButton.setAttribute('aria-label', metric + (ascending ? '升序，' : '降序，') + sortButton.title);
    }
    sortButton.onclick = () => {
      ascending = !ascending;
      sortCards();
    };
    const search = dialog.querySelector('input[type=search]');
    const empty = list.querySelector('p');
    const output = dialog.querySelector('output');
    const clear = dialog.querySelector('[data-unlimited]');
    let draft;
    function preview() {
      const id = draft ?? original;
      output.textContent = byId.get(id)?.name || (allowClear ? '不限制' : '未选择');
      output.title = output.textContent;
      if (clear) clear.disabled = !id;
    }
    function filter() {
      const q = search.value;
      const matches = new Set(U.byId.has(q) || byId.has(q)
        ? items.filter((it) => it.id === q || it.rootId === q)
        : U.match(items, q.trim()));
      cards.forEach(({ el, item }) => (el.hidden = !matches.has(item)));
      dialog.querySelector('[role=status]').textContent = `${matches.size} / ${items.length} 件`;
      empty.hidden = matches.size !== 0;
      empty.textContent = items.length ? '没有匹配项，换个关键词试试。' : emptyText;
      list.scrollTop = 0;
    }
    search.oninput = filter;
    list.onchange = (event) => {
      draft = event.target.value;
      preview();
    };
    if (clear) clear.onclick = () => {
      const selected = list.querySelector('input:checked');
      if (selected) selected.checked = false;
      draft = '';
      preview();
    };
    dialog.querySelectorAll('[data-dismiss]').forEach((button) => (button.onclick = () => dialog.close()));
    dialog.querySelector('[data-apply]').onclick = () => {
      const item = byId.get(draft);
      dialog.close();
      if (draft !== undefined && draft !== original &&
          ((!draft && allowClear) || (item && !item.disabled && !item.buildDisabled))) apply(item);
    };
    dialog.onclose = () => dialog.remove();
    sortCards();
    filter();
    preview();
    dialog.showModal();
    revealSelection(list);
  }

  function partOptions(form, box, icon) {
    const key = box.dataset.partPolicy;
    const { label, stat, unit } = partPolicies[key];
    const rootId = form.querySelector('[data-field=root_item_id]').value;
    const enabled = form.querySelector(`[name=${key}]:checked`)?.value === 'require';
    form.parentElement.querySelector('.part-dialog[open]')?.close();
    box.hidden = !enabled;
    const previous = box.dataset.root === rootId ? U.byId.get(box.dataset.selected) : null;
    box.dataset.root = rootId;
    box.dataset.selected = '';
    box.replaceChildren();
    if (!enabled) return;
    box.innerHTML = `<div class="part-heading">
      <button type="button" data-open-parts aria-haspopup="dialog" title="选择${label}">${label}选择
        <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">
          <path d="M9 2h5v5M14 2 9 7M7 14H2V9M2 14l5-5"/></svg>
      </button><span>：</span><output></output>
    </div>`;
    const output = box.querySelector('output');
    function select(item) {
      box.dataset.selected = item?.id || '';
      const amount = item?.gameStats?.[stat];
      output.textContent = item ? U.name(item.id, true) + (amount == null ? '' : ' · ' + amount + ' ' + unit) : '不限制';
      output.title = item?.name || '';
    }
    select(previous && !previous.disabled && !previous.buildDisabled ? previous : null);
    box.querySelector('[data-open-parts]').onclick = () =>
      openPartDialog(form, box, U.byId.get(rootId), icon, select);
  }

  function manage(root, icon) {
    const add = `<form class="form-stack" data-add-block>
      ${U.picker('block_item', '配件名称', { required: true })}
      <button type="submit" class="btn btn-block btn-primary" disabled>加入禁用名单</button></form>`;
    const panel = `<div class="blocked-filter">
      <input type="search" autocomplete="off" class="form-control" placeholder="在名单中搜索" aria-label="在禁用名单中搜索">
      <span class="caption" role="status"></span></div>
      <div class="blocked-items" data-build-list></div>`;
    root.insertAdjacentHTML(
      'beforeend',
      `<div class="grid grid-workbench build-management">
      ${U.card('添加配件', add)}${U.card('已禁用配件', panel)}</div>`,
    );
    const form = root.querySelector('[data-add-block]');
    const button = form.querySelector('button');
    const picker = U.bindPicker(
      form,
      'block_item',
      () => U.items.filter((it) => !it.buildDisabled && it.types.some((t) => t === 'mods' || t === 'mod')),
      {
        change: (row) => {
          button.disabled = !row;
        },
        empty: '当前没有可添加的配件。',
      },
    );
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      const key = form.querySelector('[data-field=block_item]').value;
      if (!key || button.disabled) return;
      button.disabled = true;
      const ok = await setDisabled(key, true);
      if (form.querySelector('[data-field=block_item]').value !== key) return;
      if (ok) picker.resetSelection();
      else button.disabled = false;
    };
    const box = root.querySelector('[data-build-list]');
    const query = root.querySelector('.blocked-filter input');
    const count = root.querySelector('.blocked-filter [role=status]');
    function paint() {
      const all = U.items.filter((x) => x.buildDisabled);
      const rows = U.match(all, query.value);
      count.textContent = (query.value.trim() ? rows.length + ' / ' : '') + all.length + ' 件';
      box.innerHTML = rows.length
        ? rows
            .map(
              (it) => `<div>
        <a href="${e(U.href('items', { itemId: it.id }))}" class="part-option">${icon(it.id, it.name)}<span>${e(it.name)}</span></a>
        <button type="button" class="btn btn-sm btn-outline" data-enable-build="${e(it.id)}" aria-label="启用物品 ${e(it.name)}">启用物品</button>
      </div>`,
            )
            .join('')
        : U.empty(all.length ? '没有匹配的配件。' : '暂无禁用配件。');
    }
    query.oninput = box.refresh = paint;
    paint();
  }

  async function setDisabled(id, disabled) {
    try {
      const result = await App.api.setBuildDisabled(id, disabled);
      if (result.revision < U.buildRevision) return false;
      U.buildRevision = result.revision;
      const blocked = new Set(result.disabledItemIds);
      for (const item of U.items) item.buildDisabled = blocked.has(item.id);
      document
        .querySelectorAll('[data-build-item]')
        .forEach((node) => node.classList.toggle('is-blocked', blocked.has(node.dataset.buildItem)));
      document.querySelector('[data-build-list]')?.refresh?.();
      document.querySelectorAll('[data-part-policy]').forEach((box) => box.refresh());
      App.store.toast((disabled ? '已禁用' : '已启用') + '，下次计算时生效。', 'ok');
      return true;
    } catch (error) {
      App.store.toast(U.error(error), 'err');
      return false;
    }
  }
  let menu;
  function close() {
    menu?.remove();
    menu = null;
  }
  document.addEventListener('contextmenu', (ev) => {
    close();
    const line = ev.target.closest('.part-line');
    const node = line?.closest('[data-result-item]');
    if (!node) return;
    const id = node.dataset.resultItem;
    const item = U.byId.get(id);
    if (!item) return;
    ev.preventDefault();
    menu = document.createElement('div');
    menu.className = 'build-menu';
    menu.setAttribute('role', 'group');
    menu.setAttribute('aria-label', item.name);
    function action(label, run, local = false) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = label;
      if (local) button.dataset.localOnly = '';
      if (!local || !App.publicServer) button.onclick = () => {
        close();
        run();
      };
      menu.append(button);
    }
    async function copy(text) {
      try {
        if (await App.format.copyText(text)) return App.store.toast('已复制', 'ok');
      } catch {
        // Clipboard permissions vary between browser contexts.
      }
      App.store.toast('复制失败，请检查剪贴板权限。', 'err');
    }
    action('打开详情', () => App.store.navigate('items', { itemId: id }));
    action('复制名称', () => copy(U.byId.get(id)?.name || item.name));
    action('复制id', () => copy(id));
    if (node.hasAttribute('data-build-item'))
      action(item.buildDisabled ? '启用物品' : '禁用物品', () => setDisabled(id, !item.buildDisabled), true);
    document.body.append(menu);
    const rect = line.getBoundingClientRect();
    menu.style.left = Math.max(6, Math.min(ev.clientX || rect.left, innerWidth - menu.offsetWidth - 10)) + 'px';
    menu.style.top = Math.max(6, Math.min(ev.clientY || rect.bottom, innerHeight - menu.offsetHeight - 10)) + 'px';
    menu.firstElementChild.focus({ preventScroll: true });
  });
  document.addEventListener(
    'pointerdown',
    (ev) => {
      if (!menu?.contains(ev.target)) close();
    },
    true,
  );
  document.addEventListener('focusin', (ev) => {
    if (!menu?.contains(ev.target)) close();
  });
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') close();
  });
  for (const event of ['scroll', 'resize', 'hashchange']) window.addEventListener(event, close, true);
  document.addEventListener('click', (ev) => {
    const button = ev.target.closest('[data-enable-build]');
    if (button) setDisabled(button.dataset.enableBuild, false);
    const switcher = ev.target.closest('[data-stats-view]');
    if (switcher) {
      const panel = switcher.closest('.build-attributes');
      panel
        .querySelectorAll('[data-stats-view]')
        .forEach((b) => b.setAttribute('aria-pressed', String(b === switcher)));
      panel.querySelector('[data-stats-more]').hidden = switcher.dataset.statsView !== 'full';
    }
  });

  function values(tree, revision) {
    const root = tree.rootItemId;
    const available = !revision || revision === U.revision;
    const base = available ? U.byId.get(root)?.gameStats : null;
    const attributes = tree.attributes || {};
    const scale = tree.attributeScale || 1000;
    const total = scale * 100;
    const modifier = total + (attributes.recoil ?? 0);
    const axis = (value) =>
      value == null ? '—' : (Math.round((Math.abs(value * modifier) * 10) / total) / 10).toFixed(1);
    return {
      root,
      base,
      h: axis(base?.recoilHorizontal),
      v: axis(base?.recoilVertical),
      ergo: attributes.ergonomics == null ? '—' : App.format.formatScaledAttr(attributes.ergonomics, scale),
    };
  }
  function attributes(tree, labels, revision) {
    const { root, base, h, v, ergo } = values(tree, revision);
    const parts = tree.items.map((x) => U.byId.get(x.itemId)?.gameStats);
    const complete = base && parts.length && parts.every(Boolean);
    const range = complete ? Math.max(...parts.map((p) => p.sightingRange ?? 0)) : null;
    // A display estimate calibrated against the local game's preset statistics.
    const impact = complete ? parts.reduce((n, p) => n + (p.centerOfImpact ?? 0), 0) : null;
    const weight =
      complete && parts.every((p) => p.weight != null) ? parts.reduce((n, p) => n + p.weight, 0) : null;
    return `<section class="build-attributes"><header><h3>${e(labels?.get(root) || U.name(root))}</h3>
      <div class="build-tools"><div class="build-switch" role="group" aria-label="属性显示"><button type="button" data-stats-view="short" aria-pressed="true">简要</button><button type="button" data-stats-view="full" aria-pressed="false">详细</button></div></div></header>
      ${stats([
        ['总支出', rub(tree.actualCostRUB)],
        ['水平后坐力', h],
        ['垂直后坐力', v],
        ['人机工效', ergo],
      ])}
      <div data-stats-more hidden>${stats([
        ['射速', base?.fireRate != null ? base.fireRate + ' 发/分' : '—'],
        ['精度（估算）', impact ? (impact * 34.4).toFixed(2) + ' MOA' : '—'],
        ['观测距离', range ? range + ' m' : '—'],
        ['总重量', weight != null ? weight.toFixed(3) + ' kg' : '—'],
        ['有效距离', base?.effectiveDistance != null ? base.effectiveDistance + ' m' : '—'],
        ['最大耐久', base?.maxDurability ?? '—'],
        ['物品数量', tree.items.length],
      ])}</div></section>`;
  }
  U.build = { parts, candidates, partPolicies, partOptions, presetDialog, manage, attributes, values };
})(window.TarkovApp);
