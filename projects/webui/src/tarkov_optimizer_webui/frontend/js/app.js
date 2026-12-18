(function (global) {
  'use strict';

  const App = (global.TarkovApp = global.TarkovApp || {});

  const VALID_ROUTES = ['home', 'items', 'loadouts', 'head', 'market'];
  if (!App.publicServer) VALID_ROUTES.push('results', 'data');
  let isBootstrapping = false;

  function updateSidebarNotch() {
    const sidebar = document.querySelector('.sidebar');
    const notch = document.getElementById('sidebar-notch');
    if (!sidebar || !notch) return;

    if (global.getComputedStyle(sidebar).position !== 'fixed') {
      notch.hidden = true;
      notch.removeAttribute('data-center-y');
      return;
    }

    const activeLink =
      sidebar.querySelector('#sidebar-nav li.active > a') ||
      sidebar.querySelector('#sidebar-nav a[aria-current="page"]');
    if (!activeLink) {
      notch.hidden = true;
      notch.removeAttribute('data-center-y');
      return;
    }

    const sbRect = sidebar.getBoundingClientRect();
    const linkRect = activeLink.getBoundingClientRect();
    const wrapper = sidebar.querySelector('.sidebar-wrapper');
    if (wrapper) {
      const wrapRect = wrapper.getBoundingClientRect();
      if (linkRect.bottom < wrapRect.top || linkRect.top > wrapRect.bottom) {
        notch.hidden = true;
        return;
      }
    }

    const centerY = Math.round(linkRect.top - sbRect.top + linkRect.height / 2);
    notch.hidden = false;
    notch.style.top = `${centerY}px`;
    notch.dataset.activeRoute = activeLink.dataset.route || '';
    notch.dataset.centerY = String(centerY);
  }

  function syncSidebarActiveRoute(route) {
    document.querySelectorAll('#sidebar-nav a[data-route]').forEach((a) => {
      const isMatch = a.dataset.route === route;
      if (a.parentElement) a.parentElement.classList.toggle('active', isMatch);
      if (isMatch) a.setAttribute('aria-current', 'page');
      else a.removeAttribute('aria-current');
    });
    updateSidebarNotch();
  }

  function updateChrome() {
    const state = App.store.state;
    const route = state.route;
    const view = App.views && App.views[route];

    const titleEl = document.getElementById('topbar-page-title');
    if (titleEl && view) {
      titleEl.textContent = view.title;
    }

    syncSidebarActiveRoute(route);

    document.querySelectorAll('#global-mode-switch [data-global-mode]').forEach((btn) => {
      const active = btn.dataset.globalMode === state.mode;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });

    const modeBadge = document.getElementById('sidebar-mode-badge');
    if (modeBadge) modeBadge.textContent = (state.mode || 'pve').toUpperCase();

    const dbJob = App.store.getJob('home:db_status');
    const dbRes = dbJob && dbJob.result ? dbJob.result : null;
    const dbText = document.getElementById('topbar-db-text');
    const dbDot = document.querySelector('#topbar-db-pill .edition-dot');
    const sideDot = document.getElementById('sidebar-health-dot');

    if (dbRes) {
      const ok = Boolean(dbRes.exists);
      const econ = dbRes.activeEconomyGenerations && dbRes.activeEconomyGenerations[state.mode];
      if (dbText) {
        dbText.textContent = !ok
          ? '数据库未初始化'
          : econ
            ? `行情就绪 · ${state.mode.toUpperCase()}`
            : `行情就绪 · ${state.mode.toUpperCase()} 暂无行情`;
      }
      [dbDot, sideDot].forEach((dot) => {
        if (!dot) return;
        dot.classList.remove('warn', 'err');
        if (!ok) dot.classList.add('err');
        else if (!econ) dot.classList.add('warn');
      });
    } else if (state.bootstrapError) {
      if (dbText) dbText.textContent = '未连接后端';
      [dbDot, sideDot].forEach((dot) => {
        if (dot) dot.classList.add('err');
      });
    }
  }

  function renderCurrentRoute(isNavigation) {
    const content = document.getElementById('app-content');
    if (!content) return;
    if (isBootstrapping || (!App.store.state.bootstrap && !App.store.state.bootstrapError)) {
      return;
    }

    const parsed =
      !isNavigation && App.store.state.route
        ? { route: App.store.state.route, params: App.store.state.params }
        : App.format.parseHash(global.location.hash);
    const route = VALID_ROUTES.includes(parsed.route) ? parsed.route : 'home';
    App.store.state.route = route;
    App.store.state.params = parsed.params;

    updateChrome();

    if (App.store.state.bootstrapError && !App.store.state.bootstrap) {
      content.innerHTML = `
        <div class="card">
          <div class="card-header">
            <h4 class="card-title">无法连接${App.publicServer ? '网页' : '本机'}服务</h4>
          </div>
          <div class="card-body">
            <div class="condition-box danger" role="alert">
              <div><strong>错误：</strong>${App.format.esc(App.store.state.bootstrapError)}</div>
            </div>
            <p class="muted-text" style="margin-top:12px;">${App.publicServer ? '请稍后重试。' : '请确认已启动 Tarkov Optimizer 本机 WebUI 服务，然后重试。'}</p>
            <button type="button" class="btn btn-primary btn-sm" id="btn-retry-bootstrap">重新连接</button>
          </div>
        </div>
      `;
      const retryBtn = content.querySelector('#btn-retry-bootstrap');
      if (retryBtn) retryBtn.addEventListener('click', init);
      return;
    }

    const view = App.views && App.views[route];
    if (view) {
      if (isNavigation && typeof view.onEnter === 'function') {
        view.onEnter(content);
      } else if (typeof view.render === 'function') {
        view.render(content);
      }
      if (App.ui.loadError)
        content.insertAdjacentHTML(
          'afterbegin',
          App.ui.note('本地目录读取失败，请前往数据与档案检查数据库。', 'warn'),
        );
    }
  }

  function bindGlobalControls() {
    if (App.store.launcherTab) {
      document.addEventListener('click', (event) => {
        if (
          event.defaultPrevented ||
          event.button !== 0 ||
          event.ctrlKey ||
          event.metaKey ||
          event.shiftKey ||
          event.altKey
        )
          return;
        const link = event.target.closest('a[href^="#/"]');
        if (!link || link.target || link.hasAttribute('download')) return;
        event.preventDefault();
        global.location.replace(link.hash);
      });
    }
    document.querySelectorAll('#global-mode-switch [data-global-mode]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const mode = btn.dataset.globalMode;
        App.store.setState({ mode }, 'mode');
        updateChrome();
        const view = App.views[App.store.state.route];
        if (view?.modeChanged) view.modeChanged(document.getElementById('app-content'));
        else renderCurrentRoute(false);
        App.store.toast(`已切换为 ${mode.toUpperCase()}`, 'ok');
      });
    });

    const localeSel = document.getElementById('global-locale-select');
    if (localeSel) {
      localeSel.addEventListener('change', async () => {
        App.store.setState({ locale: localeSel.value }, 'locale');
        await App.ui.load().catch(() => App.store.toast('无法加载物品目录', 'err'));
        renderCurrentRoute(false);
        App.store.toast(`物品语言已切换为 ${localeSel.value}`, 'ok');
      });
    }

    const copyBtn = document.getElementById('btn-copy-link');
    if (copyBtn) {
      copyBtn.addEventListener('click', async () => {
        try {
          const url = new URL(global.location.href);
          url.searchParams.delete('launcher');
          await App.format.copyText(url.href);
          App.store.toast('已复制当前页面链接', 'ok');
        } catch (err) {
          App.store.toast(`复制失败: ${err.message}`, 'err');
        }
      });
    }

    const shutdownBtn = document.getElementById('btn-shutdown-server');
    if (shutdownBtn && !App.publicServer) {
      shutdownBtn.addEventListener('click', async () => {
        if (!global.confirm('确定要结束本机 WebUI 服务吗？')) return;
        shutdownBtn.disabled = true;
        try {
          await App.api.shutdownServer();
        } catch (err) {
          App.store.toast(`停止服务失败: ${err.message}`, 'err');
          shutdownBtn.disabled = false;
          return;
        }
        global.close();
        // Browsers can refuse to close a manually opened tab with previous history.
        const stopped = document.createElement('main');
        stopped.className = 'content';
        stopped.setAttribute('role', 'status');
        stopped.textContent = '本机服务已停止，可以手动关闭此标签页。';
        document.body.replaceChildren(stopped);
      });
    }

    global.addEventListener('hashchange', () => {
      if (isBootstrapping) return;
      renderCurrentRoute(true);
      global.scrollTo(0, 0);
    });
    global.addEventListener('resize', updateSidebarNotch);
    const sbWrapper = document.querySelector('.sidebar-wrapper');
    if (sbWrapper) {
      sbWrapper.addEventListener('scroll', updateSidebarNotch, { passive: true });
    }
    App.store.subscribe((_state, topic) => {
      if (topic === 'route') renderCurrentRoute(true);
      else if (topic && topic.startsWith('job:')) updateChrome();
    });
  }

  async function init() {
    isBootstrapping = true;
    if (!global.location.hash) {
      if (global.history && typeof global.history.replaceState === 'function') {
        try {
          global.history.replaceState(null, '', '#/home');
        } catch (_) {
          global.location.hash = '#/home';
        }
      } else {
        global.location.hash = '#/home';
      }
    }
    const initialParsed = App.format.parseHash(global.location.hash);
    const initialRoute = VALID_ROUTES.includes(initialParsed.route) ? initialParsed.route : 'home';
    syncSidebarActiveRoute(initialRoute);

    try {
      const bs = await App.api.getBootstrap();
      App.store.setState(
        {
          bootstrap: bs,
          bootstrapError: null,
          mode: (bs && bs.defaultMode) || 'pve',
          locale:
            bs && Array.isArray(bs.locales) && bs.locales.includes('zh-CN')
              ? 'zh-CN'
              : (bs && bs.locales && bs.locales[0]) || 'zh-CN',
        },
        'bootstrap',
      );

      await App.ui.load().catch((err) => {
        App.ui.loadError = App.ui.error(err);
      });
      App.ui.refreshStatus();
      const localeSel = document.getElementById('global-locale-select');
      if (localeSel && bs && Array.isArray(bs.locales)) {
        localeSel.innerHTML = bs.locales
          .map(
            (l) =>
              `<option value="${App.format.esc(l)}"${l === App.store.state.locale ? ' selected' : ''}>${l === 'zh-CN' ? '中文' : 'English'}</option>`,
          )
          .join('');
      }
    } catch (err) {
      App.store.setState({ bootstrapError: err.message || 'Bootstrap 失败' }, 'bootstrap');
    } finally {
      isBootstrapping = false;
    }

    renderCurrentRoute(true);
    global.requestAnimationFrame(updateSidebarNotch);
  }

  document.addEventListener('DOMContentLoaded', () => {
    App.ui.refreshStatus = async () => {
      try {
        const result = await App.ui.read('db/status');
        App.store.setJob('home:db_status', { status: 'succeeded', result });
        if (App.store.state.route === 'home') App.views.home.status?.(result);
      } catch {
        document.getElementById('topbar-db-text').textContent = '数据待检查';
      }
    };
    bindGlobalControls();
    init();
  });
})(window);
