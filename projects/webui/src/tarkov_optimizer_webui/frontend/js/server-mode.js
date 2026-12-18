(function (App) {
  'use strict';
  App.publicServer = document.documentElement.dataset.runtime === 'server';
  if (!App.publicServer) return;

  // No desktop writes, uploads, shutdown or job registry on this host.
  // The HTTP service separately validates every operation before allocating a worker.
  const local = '[data-local-only],[href^="#/data"],[href^="#/results"],[data-loadout-tab="blocked"],' +
    '#btn-shutdown-server,#toggle-item,[data-enable-build],[data-output="save"],[data-point],' +
    '[data-detail-export],[data-detail-path],.detail-save-as,[data-upload],[data-field="profile_id"],' +
    '[data-field="export_json"],[data-field="export_markdown"],[data-field="profile_revision_id"]';
  function disable(el) {
    el.hidden = true;
    el.inert = true;
    el.tabIndex = -1;
    el.setAttribute('aria-disabled', 'true');
    if ('disabled' in el) el.disabled = true;
    el.closest('.form-group, .loadout-actions, .sidebar-foot-actions, #sidebar-nav li')?.setAttribute('hidden', '');
  }
  function secure(root) {
    if (root.nodeType !== 1) return;
    if (root.matches(local)) disable(root);
    if (root.childElementCount) root.querySelectorAll(local).forEach(disable);
  }
  secure(document.body);
  new MutationObserver(changes => {
    for (const change of changes) {
      if (change.type === 'attributes') {
        if (!change.target.disabled && change.target.matches(local)) disable(change.target);
      } else change.addedNodes.forEach(secure);
    }
  }).observe(document.body, {subtree:true,childList:true,attributes:true,attributeFilter:['disabled']});
  for (const type of ['click','submit','keydown']) {
    document.addEventListener(type, ev => {
      if (ev.target.closest?.(local)) {
        ev.preventDefault();
        ev.stopImmediatePropagation();
      }
    }, true);
  }
  document.querySelector('#sidebar-health-text').textContent = '在线服务';
  const note = document.createElement('p');
  note.className = 'server-notice';
  note.textContent = '页面不保存个人档案或方案。独立流量工具记录 IP、请求类型、时间、状态和耗时，明细最多保留 30 天。';
  document.querySelector('.sidebar-foot-row').before(note);

  const active = new Map();
  const results = new Map();
  let counter = 0;
  function denied() { throw new Error('此操作仅在本机版提供。'); }
  function showCapacityDialog() {
    if (document.querySelector('.capacity-dialog:not(.queue-dialog)[open]')) return;
    const dialog = document.createElement('dialog');
    dialog.className = 'capacity-dialog';
    dialog.setAttribute('role', 'alertdialog');
    dialog.setAttribute('aria-labelledby', 'capacity-message');
    dialog.innerHTML = `<form method="dialog">
      <button class="capacity-close" type="submit" aria-label="关闭">×</button>
      <p id="capacity-message">当前服务器负载已满，请稍后再试</p>
      <button class="btn btn-primary" type="submit" autofocus>确认</button>
    </form>`;
    dialog.onclose = () => dialog.remove();
    document.body.append(dialog);
    dialog.showModal();
  }
  function waitDialog(cancel) {
    const dialog = document.createElement('dialog');
    dialog.className = 'capacity-dialog queue-dialog';
    dialog.setAttribute('aria-label', '等待计算');
    dialog.innerHTML = `<form method="dialog">
      <button class="capacity-close" type="submit" aria-label="关闭">×</button>
      <p>当前服务器并发已满，计算预计将在<span role="timer"></span>秒后开始</p>
      <button class="btn btn-primary" type="submit" autofocus>取消</button>
    </form>`;
    const timer = dialog.querySelector('[role=timer]');
    let deadline, interval;
    function tick() {
      const left = (deadline - performance.now()) / 1000;
      timer.textContent = Math.max(0.1, left).toFixed(1);
    }
    function close() {
      clearInterval(interval);
      dialog.close();
      dialog.remove();
    }
    function dismiss(event) {
      event.preventDefault();
      close();
      cancel();
    }
    dialog.oncancel = dismiss;
    dialog.querySelector('form').onsubmit = dismiss;
    document.body.append(dialog);
    dialog.showModal();
    interval = setInterval(tick, 100);
    return {close, set(seconds) { deadline = performance.now() + 1000 * seconds; tick(); }};
  }
  async function stream(path, data, signal, progress, queue) {
    const res = await fetch(path, {
      method:'POST', credentials:'omit', cache:'no-store', signal,
      headers:{'Content-Type':'application/json','X-Requested-With':'XMLHttpRequest'}, body:JSON.stringify(data)
    });
    if (!res.ok) {
      const failure = await res.json().catch(() => null);
      const full = res.status === 503 && failure?.error?.code === 'capacity_full';
      if (full) showCapacityDialog();
      throw Object.assign(new Error(failure?.error?.message || '服务暂时无法响应，请稍后重试。'), {
        status: res.status, code: full ? 'capacity_full' : undefined,
      });
    }
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let pending = '', final;
    for (;;) {
      const {value,done} = await reader.read();
      if (done) break;
      pending += value;
      const lines = pending.split('\n');
      pending = lines.pop();
      for (const line of lines) {
        if (!line) continue;
        const message = JSON.parse(line);
        if (message.queue) {
          if (message.queue.state === 'cancelled')
            throw Object.assign(new Error('已取消排队'), {code:'queue_cancelled'});
          queue(message.queue);
        } else if (message.progress) progress?.(message.progress);
        else final = message;
      }
    }
    if (!final || pending) throw Error('计算已中断，请重试。');
    return final;
  }
  // Some connections deliver the NDJSON body in one batch. Only ask for
  // the latest phase after a quiet interval. Neither path simulates progress.
  async function runStream(path, body, abort, notify, transition) {
    const signal = abort.signal;
    const progressId = Array.from(crypto.getRandomValues(new Uint8Array(16)),
      byte => byte.toString(16).padStart(2, '0')).join('');
    let last = performance.now(), sequence = 0, done = false, timer;
    let dialog, running = false, cancelling = false, lastWait = -1;
    const control = (url) => fetch(url, {
      method:'POST', signal, credentials:'omit', cache:'no-store',
      headers:{'Content-Type':'application/json','X-Requested-With':'XMLHttpRequest'},
      body:JSON.stringify({progressId}),
    });
    async function cancel() {
      cancelling = true;
      try {
        const res = await control('/api/queue/cancel');
        if (!res.ok) throw Error('cancel failed');
        // If the slot was already awarded, the original stream continues.
        if ((await res.json()).cancelled) abort.abort('queue_cancelled');
      } catch {
        if (!done && !running) abort.abort('queue_cancelled');
      }
    }
    const queue = state => {
      if (done || running || signal.aborted) return;
      if (state.state === 'running') {
        running = true;
        if (dialog) {
          dialog.close();
          dialog = null;
          transition?.('running', state.elapsed);
        }
      } else if (state.state === 'waiting' && !cancelling && state.waited > lastWait) {
        lastWait = state.waited;
        last = performance.now();
        if (!dialog) {
          transition?.('queued', 0);
          dialog = waitDialog(cancel);
        }
        dialog.set(state.eta);
      }
    };
    const accept = step => {
      if (done || signal.aborted || !step || step.sequence <= sequence) return;
      sequence = step.sequence;
      last = performance.now();
      notify?.(step);
    };
    const check = async () => {
      if (done || signal.aborted) return;
      try {
        if (performance.now() - last >= 1000) {
          const res = await control('/api/progress');
          if (res.ok) {
            const status = await res.json();
            if (status.queue) queue(status.queue);
            accept(status.progress);
          }
        }
      } catch {
        // A failed status lookup does not invalidate the computation.
      }
      if (!done && !signal.aborted) timer = setTimeout(check, 1000);
    };
    timer = setTimeout(check, 1050);
    try {
      return await stream(path, {...body,progressId}, signal, accept, queue);
    } finally {
      done = true;
      clearTimeout(timer);
      dialog?.close();
    }
  }
  const api = App.api;
  Object.assign(api, {
    startJob:denied, getJob:denied, shutdownServer:denied, uploadFile:denied, setBuildDisabled:denied,
    async cancelJob(id) { active.get(id)?.abort(); },
    async runJob(command, args, options={}) {
      const spec = App.store.state.bootstrap?.commands?.[command];
      if (!spec || Object.keys(args).some(k => !spec.fields.some(f => f.name === k && !f.private))) denied();
      const id = 'run-' + ++counter;
      const job = {id,command,status:'running',progress:[]};
      const update = () => options.onUpdate?.(job);
      const abort = new AbortController();
      active.set(id,abort);
      update();
      try {
        const body = {args,locale:options.locale || App.store.state.locale};
        const reply = command === 'db/status'
          ? {result:await (await fetch('/api/status',{cache:'no-store'})).json()}
          : await runStream('/api/run/' + command,body,abort, step => {
              if (job.progress.length >= 64) job.progress.shift();
              job.progress.push(step);
              update();
          }, (status, elapsed) => {
            job.status = status;
            if (status === 'running') job.computeStart = performance.now() - elapsed * 1000;
            update();
            });
        if (reply.error) {
          job.status = 'failed';
          job.error = reply.error;
        } else {
          job.status = 'succeeded';
          job.result = reply.result;
          if (reply.seed || reply.markdown) {
            results.set(id,{seed:reply.seed,markdown:reply.markdown,doc:reply.result,choices:{}});
            if (results.size>12) results.delete(results.keys().next().value);
          }
        }
      } catch (err) {
        const code = abort.signal.reason === 'queue_cancelled' ? 'queue_cancelled' : err.code;
        job.status = ['capacity_full','queue_cancelled'].includes(code) ? 'rejected' :
          abort.signal.aborted ? 'cancelled' : 'failed';
        job.error = {code:code || job.status, message:abort.signal.aborted ? '操作已取消。' : err.message};
      } finally {
        active.delete(id);
        abort.abort();
      }
      update();
      return job;
    },
    async equivalents(id,selection) {
      const entry = results.get(id);
      if (!entry?.seed) return {limited:true,panels:[]};
      const body = {seed:entry.seed};
      if (selection && selection !== entry.current?.original) {
        body.choice = entry.choices[selection];
        if (!body.choice) throw Error('候选方案已过期，请重新计算。');
      }
      const controller = new AbortController();
      let reply;
      try {
        reply = await runStream(body.choice ? '/api/variants/select' : '/api/variants',body,controller);
      } catch (err) {
        if (controller.signal.reason === 'queue_cancelled') throw Object.assign(new Error('已取消排队'), {code:'queue_cancelled'});
        throw err;
      } finally {
        controller.abort();
      }
      if (reply.error) throw Error(reply.error.message);
      entry.current = reply.variants;
      entry.choices = reply.previews;
      entry.selectedMarkdown = reply.markdown;
      return entry.current;
    },
    async loadoutOutput(id,{action,brief,selection,target}) {
      if (target != null || !['markdown','json'].includes(action)) denied();
      const entry = results.get(id);
      if (!entry || (selection && selection !== entry.current?.key)) throw Error('本页结果已过期，请重新计算。');
      if (action==='markdown') {
        const text = (selection ? entry.selectedMarkdown : entry.markdown)?.[brief ? 'short' : 'full'];
        if (!text) throw Error('当前没有可显示的详情。');
        return text;
      }
      const doc = selection ? {...entry.doc, status:'FEASIBLE',domain:entry.current.view} : entry.doc;
      if (!brief) return JSON.stringify(doc,null,2);
      const domain = doc.domain;
      const summary = domain.tree ? {tree:domain.tree, storage:{nodes:domain.storage?.nodes}} :
        {points:domain.points.map(({axis,pointIndex,status,requestedValue,solutionId,pointPayload}) =>
          ({axis,pointIndex,status,requestedValue,solutionId,pointPayload:{tree:pointPayload?.tree}}))};
      return JSON.stringify({domain:summary},null,2);
    },
  });
})(window.TarkovApp);
