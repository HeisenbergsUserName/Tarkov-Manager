(function (App) {
  'use strict';
  const U = App.ui, { e } = U;
  const positions = { ears: '耳机', face: '面部', eyes: '眼部', head: '头部' };
  const equipped = new Map();
  let revision, active = 'head', query = '';

  function compare(item, slot, other) {
    const a = item.head, b = other.item.head, reasons = [];
    const has = (it, role) => it.roles.includes(role);
    const both = (role) => has(item, role) && has(other.item, role);
    const vision = (it) => has(it, 'night_vision') || has(it, 'thermal');
    if (item.id === other.item.id) reasons.push('重复装备');
    if (a.blockedItems.includes(other.item.id) || b.blockedItems.includes(item.id)) reasons.push('物品互斥');
    if (a.blockedCategories.some((c) => b.categories.includes(c)) ||
        b.blockedCategories.some((c) => a.categories.includes(c))) reasons.push('类别互斥');
    if (a.blockedSlots.includes(other.slotId) || b.blockedSlots.includes(slot.slotId)) reasons.push('槽位冲突');
    if (both('eye_coverage')) reasons.push('同时覆盖眼部');
    if (both('headset')) reasons.push('只能佩戴一副耳机');
    if ((has(item, 'headset_blocking') && has(other.item, 'headset')) ||
        (has(other.item, 'headset_blocking') && has(item, 'headset'))) reasons.push('阻挡耳机');
    if (vision(item) && vision(other.item)) reasons.push('只能安装一台观测设备');
    return reasons;
  }

  function slotsFor(roots) {
    const slots = [];
    function visit(key, label, rows, parent, slotId) {
      const item = rows.find((r) => r.id === equipped.get(key) && !r.disabled);
      const slot = { key, label, rows, item, parent, slotId, children: [] };
      if (parent) parent.children.push(slot);
      slots.push(slot);
      item?.head.slots.forEach((child, i) => {
        const path = key + '/' + encodeURIComponent(child.id);
        const title = (i + 1) + ' · ' + child.label;
        visit(path, title, child.ids.map((id) => U.byId.get(id)), slot, child.id);
      });
    }
    for (const [key, label] of Object.entries(positions)) visit(key, label, roots[key]);
    return slots;
  }

  // A replacement removes exactly one branch. Siblings and ancestors still constrain it.
  const inBranch = (key, root) => key === root || key.startsWith(root + '/');
  function candidates(slot, worn) {
    const kept = worn.filter((other) => !inBranch(other.key, slot.key));
    return slot.rows.map((item) => {
      const problems = item.disabled ? [{ label: '此物品已停用，可在物品查询中恢复。' }] : [];
      for (const other of kept) {
        const reasons = compare(item, slot, other);
        if (reasons.length) problems.push({ key: other.key, label: other.label + ' · ' + other.item.name, reasons });
      }
      const layers = slot.parent ? null : U.headProtection?.items?.[item.id];
      const highestGrade = layers?.reduce((best, layer) => Math.max(best, layer.grade), 0) ?? 0;
      return { item, problems, highestGrade };
    });
  }

  function icon(item, key) {
    if (item) return `<span class="node-icon">${e([...item.name].slice(0, 2).join(''))}${
      item.icon ? `<img ${U.iconSource(item.icon)} loading="lazy" decoding="async" alt="">` : ''
    }</span>`;
    if (positions[key]) return '<span class="head-placeholder" aria-hidden="true"></span>';
    return '<span class="head-add" aria-hidden="true">+</span>';
  }

  function render(root, entering = false) {
    if (revision !== U.revision) {
      revision = U.revision;
      equipped.clear();
      active = 'head';
      query = '';
    }
    const roots = {};
    for (const key of Object.keys(positions)) roots[key] = U.items.filter((row) => row.head?.position === key);
    const requested = U.state.params.itemId || U.state.params.helmetId;
    if (entering && requested) {
      const item = U.byId.get(requested);
      if (item?.head?.position) {
        active = item.head.position;
        query = '';
        const target = slotsFor(roots);
        const row = candidates(target.find((s) => s.key === active), target.filter((s) => s.item))
          .find((r) => r.item === item);
        if (row.problems.length) {
          query = item.id;
          App.store.toast('带入的装备不可用，请查看候选原因。', 'warn');
        } else replace(active, item.id);
      } else App.store.toast('当前目录中没有对应的穿戴位置。', 'warn');
    }
    root.innerHTML = U.title('头部兼容', '选择左侧槽位，再点击候选装备。悬停灰色候选可查看冲突。') +
      `<div class="head-workbench">
        <section class="card head-kit">
          <div class="card-header"><h2 class="card-title">当前装备</h2>
            <button class="btn btn-ghost btn-sm" data-head-clear>全部卸下</button></div>
          <div class="head-roots">
            <div class="head-peers"></div>
            <div class="head-origin"></div>
          </div>
          <div class="head-extensions" id="head-extensions"></div>
        </section>
        <section class="card head-catalog">
          <div class="card-header"><div><h2 class="card-title" id="head-current"></h2>
            <div class="caption" id="head-context"></div></div>
            <input type="search" class="form-control" id="head-search" aria-label="搜索槽位候选"
              placeholder="搜索名称、简称或完整 ID" autocomplete="off" value="${e(query)}">
          </div>
          <div class="head-tally" role="status"></div>
          <div class="head-scroll" aria-labelledby="head-current" role="region"></div>
        </section>
        <aside class="head-effects" aria-label="装配影响"></aside>
        <div class="head-tip" id="head-tip" role="tooltip" hidden></div>
      </div>`;
    const find = (selector) => root.querySelector(selector);
    const panel = find('.head-workbench'), list = find('.head-scroll'), input = find('#head-search');
    const tip = find('.head-tip'), clear = find('[data-head-clear]');
    const effects = U.headEffects(find('.head-effects'));
    let slot, choices, worn;
    function replace(key, id) {
      if (id && equipped.get(key) === id) return;
      for (const path of equipped.keys()) if (inBranch(path, key)) equipped.delete(path);
      if (id) equipped.set(key, id);
    }

    function draw() {
      const slots = slotsFor(roots);
      worn = slots.filter((s) => s.item);
      effects.update(worn);
      for (const key of equipped.keys()) if (!worn.some((s) => s.key === key)) equipped.delete(key);
      slot = slots.find((s) => s.key === active) || slots.find((s) => s.key === 'head');
      active = slot.key;
      clear.disabled = !worn.length;
      const descendants = worn.filter((s) => s.key !== active && inBranch(s.key, active)).length;
      function button(s) {
        const { key, item, label } = s;
        const count = candidates(s, worn).filter((r) => !r.problems.length).length;
        const origin = key === 'head';
        const extra = origin && s.children.length ? `<small>${s.children.length} 个扩展槽</small>` : '';
        return `<div class="head-cell">
          <button class="head-slot" data-head-slot="${e(key)}" aria-pressed="${key === active}"
            ${origin ? 'aria-controls="head-extensions"' : ''}>
            <span class="head-slot-title">${e(label)}${extra}</span>${icon(item, key)}
            <span class="head-slot-value">${item ? e(item.name) : '未装备'}</span>
            <span class="head-count">${count} 可用</span>
          </button>
          ${item ? `<button class="head-remove" data-remove-slot="${e(key)}" title="卸下装备及下级附件"
              aria-label="卸下${e(item.name)}">×</button>` : ''}
        </div>`;
      }
      function branches(parent) {
        if (!parent.children.length) return '';
        return `<ul aria-label="${e(parent.item.name)}的扩展槽位">${parent.children.map((child) =>
          `<li${inBranch(active, child.key) ? ' class="on-path"' : ''}>${button(child)}${branches(child)}</li>`
        ).join('')}</ul>`;
      }
      const helmet = slots.find((s) => s.key === 'head');
      find('.head-peers').innerHTML = slots.filter((s) => !s.parent && s !== helmet).map(button).join('');
      find('.head-origin').innerHTML = button(helmet);
      find('.head-extensions').innerHTML = branches(helmet) ||
        `<p class="caption">${helmet.item ? '当前头部装备没有扩展槽位。' : '装上头盔后，可在下方逐层加装附件。'}</p>`;
      find('#head-current').textContent = slot.label + '候选';
      find('#head-context').textContent = (slot.parent ? '安装到 ' + slot.parent.item.name : '直接穿戴') +
        (descendants ? ' · 更换或卸下将同时移除 ' + descendants + ' 件下级附件' : '');
      choices = candidates(slot, worn);
      showList();
    }

    let jumpFrame = null;
    function stopJump() {
      if (jumpFrame !== null) cancelAnimationFrame(jumpFrame);
      jumpFrame = null;
    }
    for (const type of ['wheel', 'pointerdown', 'keydown']) {
      list.addEventListener(type, stopJump, { passive: true });
    }

    function showList() {
      stopJump();
      clearPreview();
      const needle = query.trim();
      const matches = new Set(U.byId.has(needle) ? [U.byId.get(needle)] : U.match(slot.rows, needle));
      const shown = choices.filter((c) => matches.has(c.item)).sort((a, b) =>
        b.highestGrade - a.highestGrade ||
        Number(b.item === slot.item) - Number(a.item === slot.item) ||
        a.item.name.localeCompare(b.item.name, U.state.locale) || a.item.id.localeCompare(b.item.id));
      const legal = shown.filter((c) => !c.problems.length), blocked = shown.filter((c) => c.problems.length);
      const tally = find('.head-tally');
      tally.innerHTML = `<strong>${legal.length} 可用</strong><span>${blocked.length} 不可用</span>
        <span>${needle ? '匹配 ' + shown.length + ' / ' : '共 '}${choices.length} 件</span>`;
      function tiles(rows) {
        return rows.map(({ item, problems }) => {
          const selected = slot.item === item;
          const grade = !problems.length && U.headGrade(item.id);
          const info = problems.length ? (item.disabled ? '已停用' : '冲突 · ' + problems.length) :
            selected ? '已装备' : item.head.slots.length ? item.head.slots.length + ' 个扩展槽' : '';
          return `<button class="head-option" data-head-id="${e(item.id)}" aria-disabled="${!!problems.length}"
            aria-pressed="${selected}" ${problems.length ? 'aria-describedby="head-tip"' : ''}>
            ${icon(item)}<span>${e(item.name)}${grade ? `<small class="head-grade">防护 ${grade} 级</small>` : ''}${info ? `<small>${info}</small>` : ''}</span></button>`;
        }).join('');
      }
      list.innerHTML = shown.length ? `<div class="head-grid">${tiles(legal)}
        ${blocked.length ? '<h3>不可用</h3>' + tiles(blocked) : ''}</div>` :
        U.empty(choices.length ? '没有匹配的候选，请更换搜索词。' : '当前目录没有此槽位的候选。');
      list.scrollTop = 0;
      const group = list.querySelector('.head-grid h3');
      const [available, unavailable] = tally.children;
      if (legal.length) bindJump(available);
      if (group) bindJump(unavailable, group);
    }
    function bindJump(el, group) {
      function jump() {
        stopJump();
        const top = group ? group.getBoundingClientRect().top - group.parentElement.getBoundingClientRect().top : 0;
        const start = list.scrollTop;
        const target = Math.max(0, Math.min(top, list.scrollHeight - list.clientHeight));
        const distance = target - start;
        if (Math.abs(distance) < 1) return;
        const duration = Math.min(650, 280 + 6 * Math.sqrt(Math.abs(distance)));
        let started;
        function step(now) {
          jumpFrame = null;
          if (!list.isConnected) return;
          started ??= now;
          const t = Math.min(1, (now - started) / duration);
          // Sine ease-in-out: zero speed at both ends, peak speed halfway.
          list.scrollTop = start + distance * (1 - Math.cos(Math.PI * t)) / 2;
          if (t < 1) jumpFrame = requestAnimationFrame(step);
        }
        jumpFrame = requestAnimationFrame(step);
      }
      el.setAttribute('role', 'button');
      el.tabIndex = 0;
      el.onclick = jump;
      el.onkeydown = (ev) => {
        if (ev.key === 'Enter' || ev.key === ' ') {
          ev.preventDefault();
          jump();
        }
      };
    }
    let preview;
    function clearPreview() {
      if (!preview) return;
      effects.restore();
      tip.hidden = true;
      preview.classList.remove('is-previewed');
      preview = null;
      panel.querySelectorAll('.head-slot.is-conflict').forEach((el) => el.classList.remove('is-conflict'));
    }
    function explain(event) {
      const option = event.target.closest('.head-option');
      if (option === preview) return;
      clearPreview();
      if (!option) return;
      const row = choices.find((r) => r.item.id === option.dataset.headId);
      if (!row.problems.length) {
        if (row.item === slot.item) return;
        preview = option;
        const retained = worn.filter((s) => !inBranch(s.key, slot.key));
        effects.preview([...retained, { ...slot, item: row.item }], row.item);
        return;
      }
      const keys = new Set(row.problems.filter((p) => p.key).map((p) => p.key));
      preview = option;
      preview.classList.add('is-previewed');
      panel.querySelectorAll('.head-slot').forEach((el) => {
        if (keys.has(el.dataset.headSlot)) el.classList.add('is-conflict');
      });
      tip.innerHTML = `<strong>${e(row.item.name)}</strong>` +
        (keys.size ? `<b>与 ${keys.size} 件已装备物品冲突</b>` : '') +
        row.problems.map((p) => `<div>${e(p.label)}${p.reasons ? `<span>（${e(p.reasons.join('、'))}）</span>` : ''}</div>`).join('');
      tip.hidden = false;
      const box = option.getBoundingClientRect();
      tip.style.left = Math.min(box.left, innerWidth - tip.offsetWidth - 16) + 'px';
      tip.style.top = (box.bottom + tip.offsetHeight + 18 < innerHeight ?
        box.bottom + 8 : Math.max(8, box.top - tip.offsetHeight - 8)) + 'px';
    }
    list.onmouseover = explain;
    list.onmouseout = (event) => {
      if (preview && !preview.contains(event.relatedTarget)) clearPreview();
    };
    list.addEventListener('focusin', explain);
    list.onmouseleave = list.onscroll = clearPreview;
    list.addEventListener('focusout', clearPreview);
    panel.onkeydown = (ev) => {
      if (ev.key === 'Escape') clearPreview();
    };
    input.oninput = () => {
      query = input.value;
      showList();
    };
    panel.onclick = (event) => {
      const btn = event.target.closest('button');
      if (!btn || btn.disabled || btn.getAttribute('aria-disabled') === 'true') return;
      const { headSlot, removeSlot, headId } = btn.dataset;
      if (btn === clear) {
        equipped.clear();
        active = 'head';
      } else if (removeSlot) {
        replace(removeSlot);
        if (inBranch(active, removeSlot)) active = removeSlot;
      } else if (headSlot) active = headSlot;
      else if (headId) {
        if (slot.item?.id === headId) return;
        replace(active, headId);
      } else return;
      input.value = query = '';
      draw();
      const current = find('.head-slot[aria-pressed=true]');
      if (!event.detail) current.focus({ preventScroll: true });
      current.scrollIntoView({ block: 'nearest' });
    };
    draw();
  }
  App.views.head = { title: '头部兼容', render, onEnter: (root) => render(root, true) };
})(window.TarkovApp);
