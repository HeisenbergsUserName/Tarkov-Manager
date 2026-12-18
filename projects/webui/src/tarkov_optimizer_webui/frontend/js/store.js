(function (global) {
  'use strict';

  const App = (global.TarkovApp = global.TarkovApp || {});

  const listeners = new Set();

  const state = {
    bootstrap: null,
    bootstrapError: null,
    route: 'home',
    params: {},
    mode: 'pve',
    locale: 'zh-CN',
    dbStatus: null,
    doctor: null,
    about: null,
    recentResults: null,
    jobsByKey: {},
    catalogItems: {},
    context: {
      selectedItem: null,
      lastResultId: '',
    },
  };

  function catalogCacheKey(itemId, revision, locale) {
    return `${locale || state.locale || 'zh-CN'}::${revision || 'latest'}::${itemId}`;
  }

  function getCachedCatalogItem(itemId, revision, locale) {
    if (!itemId) return null;
    const key = catalogCacheKey(itemId, revision, locale);
    if (Object.prototype.hasOwnProperty.call(state.catalogItems, key)) {
      return state.catalogItems[key];
    }
    return undefined;
  }

  const inflightCatalog = new Set();

  async function resolveCatalogItems(ids, revision, onResolved) {
    const loc = state.locale || 'zh-CN';
    const rev = revision || '';
    const needed = [];
    Array.from(new Set((ids || []).map((x) => String(x || '').trim()).filter(Boolean))).forEach((id) => {
      const k = catalogCacheKey(id, rev, loc);
      if (!Object.prototype.hasOwnProperty.call(state.catalogItems, k) && !inflightCatalog.has(k)) {
        needed.push(id);
        inflightCatalog.add(k);
      }
    });
    if (!needed.length) return;
    try {
      const res = await App.api.getCatalogItems(needed, rev, loc);
      const returnedMap = new Map();
      (res && Array.isArray(res.items) ? res.items : []).forEach((it) => {
        if (it && it.itemId) returnedMap.set(it.itemId, it);
      });
      needed.forEach((id) => {
        const k = catalogCacheKey(id, rev, loc);
        state.catalogItems[k] = returnedMap.get(id) || null;
        inflightCatalog.delete(k);
      });
      if (typeof onResolved === 'function') onResolved();
    } catch (_) {
      needed.forEach((id) => {
        const k = catalogCacheKey(id, rev, loc);
        state.catalogItems[k] = null;
        inflightCatalog.delete(k);
      });
    }
  }

  function subscribe(fn) {
    listeners.add(fn);
    return () => listeners.delete(fn);
  }

  function notify(topic) {
    listeners.forEach((fn) => {
      try {
        fn(state, topic);
      } catch (e) {
        console.error(e);
      }
    });
  }

  function setState(patch, topic) {
    Object.assign(state, patch);
    notify(topic || 'state');
  }

  function setJob(key, job) {
    state.jobsByKey[key] = job;
    notify(`job:${key}`);
  }

  function getJob(key) {
    return state.jobsByKey[key] || null;
  }

  function updateContext(patch) {
    Object.assign(state.context, patch);
    notify('context');
  }

  // Keep a dedicated launcher tab on one history entry so the browser can close it.
  const launcherTab = new URLSearchParams(global.location.search).get('launcher') === '1';

  function navigate(route, params) {
    const hash = App.format.buildHash(route, params);
    if (global.location.hash === hash) {
      const parsed = App.format.parseHash(hash);
      state.route = parsed.route;
      state.params = parsed.params;
      notify('route');
    } else if (launcherTab) {
      global.location.replace(hash);
    } else {
      global.location.hash = hash;
    }
  }

  function toast(message, kind) {
    const region = document.getElementById('toast-region');
    if (!region) return;
    const el = document.createElement('div');
    el.className = `toast ${kind || ''}`;
    el.textContent = message;
    region.appendChild(el);
    setTimeout(() => {
      if (el.parentNode) el.parentNode.removeChild(el);
    }, 3600);
  }

  App.store = {
    state,
    subscribe,
    notify,
    setState,
    setJob,
    getJob,
    updateContext,
    launcherTab,
    navigate,
    toast,
    getCachedCatalogItem,
    resolveCatalogItems,
  };
})(window);
