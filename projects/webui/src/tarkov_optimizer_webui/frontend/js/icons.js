(function (App) {
  'use strict';
  const {esc} = App.format;
  const supported = App.publicServer && 'IntersectionObserver' in window;
  App.ui.iconSource = url => {
    const batch = supported && App.store.state.bootstrap?.iconVersion && url.startsWith('/api/icons/');
    return (batch ? 'data-webp' : 'src') + '="' + esc(url) + '"';
  };
  if (!supported) return;

  // Keep only public image bytes, never a selection or saved build. Object
  // URLs live for this document and are reused when a result is repainted.
  const urls = new Map(), waiting = new Map(), inFlight = new Set();
  const selector = 'img[data-webp]';
  let requests = 0;

  function apply(img, src) {
    if (!img.isConnected) return;
    visible.unobserve(img);
    img.loading = 'eager';
    img.src = src;
    img.removeAttribute('data-webp');
  }

  function finish(key, url) {
    inFlight.delete(key);
    for (const img of waiting.get(key) || []) apply(img, url || img.dataset.webp);
    waiting.delete(key);
  }

  async function request(keys) {
    const version = App.store.state.bootstrap.iconVersion;
    const path = '/api/icons/batch/' + version + '/' + keys.join(',');
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    try {
      const res = await fetch(path, {credentials:'omit',signal:controller.signal});
      if (!res.ok) throw Error('Icon batch unavailable');
      const bytes = await res.arrayBuffer(), view = new DataView(bytes);
      let pos = 0;
      const blobs = keys.map(() => {
        const length = view.getUint32(pos);
        pos += 4;
        if (!length || pos + length > bytes.byteLength) throw Error('Truncated WebP batch');
        const blob = new Blob([new Uint8Array(bytes,pos,length)], {type:'image/webp'});
        pos += length;
        return blob;
      });
      if (pos !== bytes.byteLength) throw Error('Unexpected icon data');
      keys.forEach((key,i) => {
        const url = URL.createObjectURL(blobs[i]);
        urls.set(key,url);
        finish(key,url);
      });
    } catch {
      // A tab left open across a release can still use the single-image route.
      keys.forEach(key => finish(key));
    } finally {
      clearTimeout(timeout);
      requests--;
      drain();
    }
  }

  function drain() {
    const keys = [...waiting.keys()].filter(key => !inFlight.has(key)).sort();
    while (requests < 4 && keys.length) {
      const group = keys.splice(0,10);
      group.forEach(key => inFlight.add(key));
      requests++;
      request(group);
    }
  }
  const visible = new IntersectionObserver(entries => {
    for (const entry of entries) {
      const img = entry.target;
      if (!img.isConnected || !img.dataset.webp) continue;
      const key = img.dataset.webp.slice('/api/icons/'.length, -5);
      if (!entry.isIntersecting) {
        const group = waiting.get(key);
        group?.delete(img);
        if (!group?.size) waiting.delete(key);
        continue;
      }
      if (urls.has(key)) {
        apply(img,urls.get(key));
      } else {
        if (!waiting.has(key)) waiting.set(key,new Set());
        waiting.get(key).add(img);
      }
    }
    drain();
  });

  function track(node, added) {
    if (node.nodeType !== 1) return;
    function register(img) {
      if (added) visible.observe(img);
      else {
        visible.unobserve(img);
        const key = img.dataset.webp.slice('/api/icons/'.length, -5);
        const group = waiting.get(key);
        group?.delete(img);
        if (!group?.size) waiting.delete(key);
      }
    }
    if (node.matches(selector)) register(node);
    if (node.childElementCount) node.querySelectorAll(selector).forEach(register);
  }
  new MutationObserver(changes => {
    for (const change of changes) {
      change.removedNodes.forEach(node => track(node,false));
      change.addedNodes.forEach(node => track(node,true));
    }
  }).observe(document.body,{childList:true,subtree:true});
})(window.TarkovApp);
