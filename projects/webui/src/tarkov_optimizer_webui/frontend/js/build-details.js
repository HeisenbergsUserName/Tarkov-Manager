(function (App) {
  'use strict';
  const U = App.ui;
  function group(label, key, values, selected) {
    const buttons = values.map(([value, title]) =>
      `<button type="button" data-${key}="${value}" aria-pressed="${selected === value}">${title}</button>`,
    );
    return `<div class="build-switch" role="group" aria-label="${label}">${buttons.join('')}</div>`;
  }
  U.buildDetails = (job) => {
    const saved = job.result.summary?.module === 'loadout';
    const { tree, points } = (saved ? job.result.result.payload.domain : job.result.domain) || {};
    if (job.status !== 'succeeded' || (!tree && !points?.some((p) => p.approved && p.pointPayload)))
      return U.tech(job.result);
    const state = (job.detailView ??= { open: false, format: 'markdown', level: 'short' });
    return `<details class="schema-drawer build-details" ${state.open ? 'open' : ''}>
      <summary>详情</summary>
      <div class="build-detail-tools">
        ${group('详情格式', 'format', [['json', 'Json'], ['markdown', 'Markdown']], state.format)}
        ${group('详情内容', 'level', [['short', '简要'], ['full', '详细']], state.level)}
        <button type="button" class="btn btn-outline" data-detail-export disabled>导出</button>
        ${saved ? '<button type="button" class="btn btn-outline" data-detail-path aria-expanded="false" disabled>另存为</button>' : ''}
        <button type="button" class="btn btn-outline" data-detail-copy disabled>复制</button>
      </div>
      ${saved ? `<form class="detail-save-as" hidden>
        <input class="form-control" aria-label="另存到指定路径" type="text" required autocomplete="off">
        <button type="submit" class="btn btn-primary">保存到本机</button>
        <span role="status" class="field-hint"></span>
      </form>` : ''}
      <pre class="json-viewer" tabindex="0" aria-label="当前方案详情"></pre>
    </details>`;
  };

  U.bindBuildDetails = (slot, job, selection) => {
    const box = slot.querySelector('.build-details');
    if (!box) return;
    const state = job.detailView;
    const pre = box.querySelector('pre');
    const download = box.querySelector('[data-detail-export]');
    const copy = box.querySelector('[data-detail-copy]');
    const pathToggle = box.querySelector('[data-detail-path]');
    const saveAs = box.querySelector('.detail-save-as');
    const fileName = () => {
      const id = job.result.summary?.resultId || job.id;
      return `配装结果-${id.slice(0, 8)}-${state.level === 'short' ? '简要' : '详细'}.${state.format === 'json' ? 'json' : 'md'}`;
    };
    // Each render belongs to exactly one selection. Late replies never update another tree.
    const cache = new Map();
    let version = 0;
    async function refresh() {
      const ticket = ++version;
      const key = state.format + ':' + state.level;
      download.disabled = copy.disabled = true;
      if (saveAs) {
        pathToggle.disabled = true;
        saveAs.querySelector('button').disabled = true;
        saveAs.querySelector('input').placeholder = '完整文件路径（含文件名），例如 D:\\' + fileName();
        saveAs.querySelector('[role=status]').textContent = '';
      }
      pre.setAttribute('aria-busy', 'true');
      pre.textContent = '正在读取当前方案…';
      try {
        if (!cache.has(key))
          cache.set(key, App.api.loadoutOutput(job.id, {
            action: state.format, brief: state.level === 'short', selection,
          }));
        const text = await cache.get(key);
        if (!box.isConnected || ticket !== version || job.variants?.pending) return;
        pre.textContent = text;
        pre.scrollTop = pre.scrollLeft = 0;
        copy.disabled = false;
        download.disabled = App.publicServer;
        if (saveAs) pathToggle.disabled = saveAs.querySelector('button').disabled = false;
      } catch (err) {
        cache.delete(key);
        if (box.isConnected && ticket === version) pre.textContent = U.error(err);
      } finally {
        if (ticket === version) pre.setAttribute('aria-busy', 'false');
      }
    }
    box.ontoggle = () => {
      if (!box.isConnected) return;
      state.open = box.open;
      if (box.open && !job.variants?.pending) refresh();
    };
    for (const button of box.querySelectorAll('[data-format],[data-level]')) {
      button.onclick = () => {
        const key = button.hasAttribute('data-format') ? 'format' : 'level';
        state[key] = button.dataset[key];
        button.parentElement.querySelectorAll('button').forEach((b) => b.setAttribute('aria-pressed', String(b === button)));
        refresh();
      };
    }
    if (!App.publicServer) download.onclick = () => {
      if (download.disabled || job.variants?.pending) return;
      const json = state.format === 'json';
      const type = json ? 'application/json' : 'text/markdown';
      const url = URL.createObjectURL(new Blob([pre.textContent], { type: type + ';charset=utf-8' }));
      const a = document.createElement('a');
      a.href = url;
      a.download = fileName();
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    };
    if (saveAs) {
      pathToggle.onclick = () => {
        saveAs.hidden = !saveAs.hidden;
        pathToggle.setAttribute('aria-expanded', String(!saveAs.hidden));
        if (!saveAs.hidden) saveAs.querySelector('input').focus();
      };
      saveAs.onsubmit = async (event) => {
        event.preventDefault();
        const button = saveAs.querySelector('button');
        if (button.disabled) return;
        const ticket = version;
        const status = saveAs.querySelector('[role=status]');
        const target = saveAs.querySelector('input').value.trim();
        const action = state.format, brief = state.level === 'short';
        if (!target.toLowerCase().endsWith(action === 'json' ? '.json' : '.md')) {
          status.textContent = action === 'json' ? '请选择 .json 文件。' : '请选择 .md 文件。';
          return;
        }
        button.disabled = true;
        status.textContent = '正在另存…';
        try {
          const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(pre.textContent));
          if (!box.isConnected || ticket !== version) return;
          const sha256 = Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('');
          await App.api.loadoutOutput(job.id, { action, brief, target, sha256 });
          if (ticket === version) status.textContent = '已保存到 ' + target;
        } catch (err) {
          if (ticket === version) status.textContent = U.error(err);
        } finally {
          if (ticket === version) button.disabled = false;
        }
      };
    }
    copy.onclick = async () => {
      if (copy.disabled || job.variants?.pending) return;
      try {
        if (!(await App.format.copyText(pre.textContent))) throw Error();
        App.store.toast('已复制当前详情', 'ok');
      } catch {
        App.store.toast('复制失败，请选中详情文本后复制。', 'err');
      }
    };
  };
})(window.TarkovApp);
