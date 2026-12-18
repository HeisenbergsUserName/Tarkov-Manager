(function (global) {
  'use strict';

  const App = (global.TarkovApp = global.TarkovApp || {});

  function getCsrf() {
    return (App.store && App.store.state.bootstrap && App.store.state.bootstrap.csrfToken) || '';
  }

  async function parseResponse(res) {
    const text = await res.text();
    let data = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (_) {
        data = { rawText: text };
      }
    }
    if (!res.ok) {
      const errObj = (data && data.error) || {};
      const err = new Error(errObj.message || `HTTP ${res.status} ${res.statusText}`);
      err.code = errObj.code || `HTTP_${res.status}`;
      err.details = errObj.details || data;
      err.status = res.status;
      throw err;
    }
    return data;
  }

  async function requestJson(url, options) {
    const opts = Object.assign({ credentials: 'same-origin' }, options || {});
    const headers = Object.assign({}, opts.headers || {});
    if (opts.method && opts.method.toUpperCase() !== 'GET') {
      const csrf = getCsrf();
      if (csrf) headers['X-CSRF-Token'] = csrf;
    }
    opts.headers = headers;
    const res = await fetch(url, opts);
    return parseResponse(res);
  }

  async function getBootstrap() {
    return requestJson('/api/bootstrap', { method: 'GET' });
  }

  async function startJob(command, args, locale) {
    return requestJson('/api/jobs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        command,
        args: args || {},
        locale: locale || (App.store && App.store.state.locale) || 'zh-CN',
      }),
    });
  }

  async function getJob(jobId) {
    return requestJson(`/api/jobs/${encodeURIComponent(jobId)}`, { method: 'GET' });
  }

  async function cancelJob(jobId) {
    return requestJson(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    });
  }

  async function runJob(command, args, opts) {
    const options = opts || {};
    const onUpdate = typeof options.onUpdate === 'function' ? options.onUpdate : () => {};
    const pollMs = options.pollMs || 250;
    const job = await startJob(command, args, options.locale);
    onUpdate(job);

    const terminal = new Set(['succeeded', 'failed', 'cancelled']);
    let current = job;
    while (current && !terminal.has(current.status)) {
      await new Promise((r) => setTimeout(r, pollMs));
      current = await getJob(current.id);
      onUpdate(current);
    }
    return current;
  }

  async function uploadFile(file, extraQuery) {
    const name = encodeURIComponent(file.name || 'upload.bin');
    let url = `/api/uploads?name=${name}`;
    if (extraQuery && extraQuery.manifestFor) {
      url += `&manifestFor=${encodeURIComponent(extraQuery.manifestFor)}`;
    }
    const buf = await file.arrayBuffer();
    return requestJson(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/octet-stream' },
      body: buf,
    });
  }

  function getCatalogRoots(locale) {
    return requestJson('/api/catalog/roots?' + new URLSearchParams({ locale }));
  }

  async function getPresets(rootItemId, locale) {
    const q = new URLSearchParams({
      root: rootItemId || '',
      locale: locale || (App.store && App.store.state.locale) || 'zh-CN',
    });
    return requestJson(`/api/catalog/presets?${q.toString()}`, { method: 'GET' });
  }

  async function getCatalogItems(ids, revision, locale) {
    const list = Array.from(new Set((ids || []).map((id) => String(id || '').trim()).filter(Boolean)));
    if (!list.length) return { catalogRevision: revision || null, items: [] };
    const loc = locale || (App.store && App.store.state.locale) || 'zh-CN';
    const allItems = [];
    let resolvedRev = revision || null;

    for (let i = 0; i < list.length; i += 64) {
      const chunk = list.slice(i, i + 64);
      const q = new URLSearchParams();
      chunk.forEach((id) => q.append('id', id));
      q.set('locale', loc);
      if (revision) q.set('revision', revision);
      const res = await requestJson(`/api/catalog/items?${q.toString()}`, { method: 'GET' });
      if (res && res.catalogRevision && !resolvedRev) resolvedRev = res.catalogRevision;
      if (res && Array.isArray(res.items)) allItems.push(...res.items);
    }

    return { catalogRevision: resolvedRev, items: allItems };
  }

  async function shutdownServer() {
    return requestJson('/api/shutdown', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    });
  }

  App.api = {
    async loadoutOutput(id, options) {
      const response = await fetch('/api/jobs/' + encodeURIComponent(id) + '/output', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': getCsrf() },
        body: JSON.stringify(options),
      });
      if (!response.ok || options.action === 'save' || options.target) return parseResponse(response);
      return response.text();
    },
    equivalents: (id, selection) =>
      requestJson('/api/jobs/' + encodeURIComponent(id) + '/equivalents', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ selection }),
      }),
    setBuildDisabled: (itemId, disabled) =>
      requestJson('/api/loadout/item-state', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ itemId, disabled }),
      }),
    getBootstrap,
    startJob,
    getJob,
    cancelJob,
    runJob,
    uploadFile,
    getCatalogRoots,
    getPresets,
    getCatalogItems,
    shutdownServer,
  };
})(window);
