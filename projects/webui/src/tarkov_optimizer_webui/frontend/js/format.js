(function (global) {
  'use strict';

  const App = (global.TarkovApp = global.TarkovApp || {});

  function esc(val) {
    if (val === null || val === undefined) return '';
    return String(val)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function formatNumber(val) {
    if (val === null || val === undefined || val === '') return '—';
    const num = Number(val);
    if (!Number.isFinite(num)) return esc(val);
    return num.toLocaleString('zh-CN');
  }

  function formatRub(val) {
    if (val === null || val === undefined || val === '') {
      return '<span class="missing-price">缺失价格</span>';
    }
    const num = Number(val);
    if (!Number.isFinite(num)) return esc(val);
    return `${Math.round(num).toLocaleString('zh-CN')} ₽`;
  }

  function formatRubText(val) {
    if (val === null || val === undefined || val === '') return '缺失价格';
    const num = Number(val);
    if (!Number.isFinite(num)) return String(val);
    return `${Math.round(num).toLocaleString('zh-CN')} ₽`;
  }

  function formatScaledAttr(val, scale) {
    if (val === null || val === undefined || val === '') return '—';
    const num = Number(val);
    if (!Number.isFinite(num)) return esc(val);
    const s = Number(scale);
    if (Number.isFinite(s) && s > 1) {
      const scaled = num / s;
      return Number.isInteger(scaled) ? String(scaled) : scaled.toFixed(2).replace(/\.?0+$/, '');
    }
    return String(num);
  }

  function formatMode(mode) {
    return mode ? String(mode).toUpperCase() : '—';
  }

  function formatTime(iso) {
    if (!iso) return '—';
    try {
      const d = new Date(iso);
      if (Number.isNaN(d.getTime())) return esc(iso);
      return d.toLocaleString('zh-CN', { hour12: false });
    } catch (_) {
      return esc(iso);
    }
  }

  function jobStatusInfo(status) {
    const map = {
      queued: { label: '排队中', cls: 'sand' },
      running: { label: '执行中', cls: 'aqua' },
      succeeded: { label: '已完成', cls: 'mint' },
      failed: { label: '失败', cls: 'danger' },
      cancelled: { label: '已取消', cls: 'sand' },
    };
    return map[status] || { label: status || '未知', cls: '' };
  }

  function domainStatusInfo(status) {
    const s = String(status || '').toLowerCase();
    if (s === 'optimal') return { label: '最优解 (Optimal)', cls: 'mint' };
    if (s === 'feasible') return { label: '可行解 (Feasible)', cls: 'aqua' };
    if (s === 'infeasible') return { label: '无解 (Infeasible)', cls: 'danger' };
    if (s === 'missing_price' || s === 'missing-price' || s === 'missing') {
      return { label: '缺价 (Missing Price)', cls: 'sand' };
    }
    if (s === 'partial') return { label: '部分结果', cls: 'sand' };
    return { label: status || '未知', cls: '' };
  }

  function parseHash(hashStr) {
    const raw = (hashStr || global.location.hash || '#/home').replace(/^#/, '');
    const [pathPart, queryPart] = raw.split('?');
    const route = (pathPart || '/home').replace(/^\/+/, '').toLowerCase() || 'home';
    const params = {};
    if (queryPart) {
      const usp = new URLSearchParams(queryPart);
      for (const [k, v] of usp.entries()) {
        params[k] = v;
      }
    }
    return { route, params };
  }

  function buildHash(route, params) {
    const cleanRoute = String(route || 'home').replace(/^#?\/?/, '');
    const usp = new URLSearchParams();
    if (params && typeof params === 'object') {
      Object.entries(params).forEach(([k, v]) => {
        if (v !== undefined && v !== null && v !== '') {
          usp.set(k, String(v));
        }
      });
    }
    const q = usp.toString();
    return `#/${cleanRoute}${q ? '?' + q : ''}`;
  }

  async function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(ta);
    return ok;
  }

  App.format = {
    esc,
    formatNumber,
    formatRub,
    formatRubText,
    formatScaledAttr,
    formatMode,
    formatTime,
    jobStatusInfo,
    domainStatusInfo,
    parseHash,
    buildHash,
    copyText,
  };
})(window);
