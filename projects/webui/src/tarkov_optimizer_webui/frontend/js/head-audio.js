(function (App) {
  'use strict';
  const U = App.ui, { e } = U;
  const levels = new Map([['Low', '轻度'], ['Medium', '中度'], ['High', '重度']]);
  const names = ['低频', '中频', '高频'];
  const channels = ['自身动作', '环境底声', '自然环境', '机械环境'];
  let relative = false;
  const signed = (n) => {
    const value = +n.toFixed(3);
    return (value > 0 ? '+' : '') + value;
  };
  const color = (n) => n > 0 ? 'more' : n < 0 ? 'less' : '';
  const shift = (before, after) => before === after ? after :
    `<span class="audio-before">${before} →</span> ${after}`;
  const row = (title, value) => `<div class="audio-pair"><span>${e(title)}</span><b>${value}</b></div>`;
  const badge = (level) => `<span class="audio-grade" data-level="${level}">${levels.get(level)}</span>`;
  const boost = (p) => signed((p.api.distanceModifier - 1) * 100) + '%';
  const sign = (v) => v >= .5 ? 1 : v <= -.5 ? -1 : 0;

  function meter(value, limit) {
    const width = Math.min(50, Math.abs(value) * 50 / limit);
    return `<span class="audio-meter${value === 0 ? ' audio-flat' : ''}" aria-hidden="true">
      <i class="${color(value)}" style="left:${value < 0 ? 50-width : 50}%;width:${width}%"></i></span>`;
  }

  function tone(profile, base, i) {
    const x = profile.bands[i] - base.bands[i];
    const y = profile.bands[i + 3] - base.bands[i + 3];
    const extra = profile.extra;
    const points = [1, 2, 3].map((j) => ({
      hz: extra['EQBand' + j + 'Frequency'], gain: extra['EQBand' + j + 'Gain'],
    })).filter(({hz, gain}) => gain !== 1 && (i === 1 ? hz >= 300 && hz < 2500 : hz >= 2500))
      .sort((a, b) => Math.abs(Math.log(b.gain)) - Math.abs(Math.log(a.gain)));
    const point = points[0];
    if (sign(x) === sign(y)) {
      const direction = sign(x);
      const range = [Math.min(x,y), Math.max(x,y)].map(v => signed(+v.toFixed(1)));
      const detail = [...new Set(range)].join(' 至 ') + ' dB';
      return { direction, amount: direction ? (x + y) / 2 : 0,
        label: ['整体减弱', '接近中位', '整体增强'][direction + 1], detail };
    }
    if (i && point) {
      const direction = Math.sign(point.gain - 1);
      const hz = point.hz % 100 === 0 ? point.hz / 1000 + ' kHz' : point.hz + ' Hz';
      // Convert the local linear amplitude gain to dB for the same centred scale.
      return { direction, amount: 20 * Math.log10(point.gain), local: true, label: direction > 0 ? '局部提升' : '局部削弱',
        detail: hz + ' × ' + point.gain };
    }
    return { direction: 0, amount: null, label: '待确认', detail: '估算不一致' };
  }

  function toneDisplay(t) {
    const { direction, label, detail, local, amount } = t;
    const arrow = direction > 0 ? '↑' : direction < 0 ? '↓' : '';
    const hint = local ? '局部均衡增益 ' + signed(+amount.toFixed(2)) + ' dB' : '频段估算相对中位数的变化';
    return `<div class="tone-result ${color(direction)}" title="${hint}">${amount === null ? '' : meter(amount, 6)}
      <div><b><span aria-hidden="true">${arrow}</span> ${label}</b><small>${detail}</small></div></div>`;
  }

  U.headAudioPanel = (box) => {
    const db = U.headAudio;
    if (db?.status !== 'ok') {
      const reason = db?.status === 'stale' ? '音效库与当前物品目录版本不匹配。' :
        db?.status === 'invalid' ? '音效库校验失败。' : '本机没有可用的音效库。';
      box.innerHTML = '<div class="card-header"><h2 class="card-title">音效影响</h2></div>' +
        '<div class="card-body">' + U.note(reason, 'warn') + '</div>';
      return { update() {}, preview() {}, restore() {} };
    }
    const base = db.median;
    box.innerHTML = `<div class="card-header"><h2 class="card-title">音效影响</h2>
        <span class="audio-status"></span></div>
      <div class="audio-source"></div>
      <div class="audio-summary"></div>
      <div class="audio-model">
        <h3>耳机音色</h3><div class="audio-tones"></div>
        <div class="audio-channel-header"><h3>自身与环境声</h3>
          <div class="audio-switch" role="group" aria-label="自身与环境声显示模式">
            <button type="button" data-audio-mode="absolute">绝对值</button>
            <button type="button" data-audio-mode="relative">相对值</button>
          </div>
        </div>
        <div class="audio-channels"></div>
      </div>
      <details class="audio-details"><summary>详细</summary><div></div></details>`;
    const find = (s) => box.querySelector(s);
    let current, activePreview, displayed;
    function drawChannels() {
      box.querySelectorAll('[data-audio-mode]').forEach(btn => {
        btn.setAttribute('aria-pressed', String((btn.dataset.audioMode === 'relative') === relative));
      });
      const profile = displayed.profile;
      const value = (p, i) => p.channels[i] - (relative ? base.channels[i] : 0);
      find('.audio-channels').innerHTML = !profile ? '' : channels.map((label, i) => {
        const v = value(profile, i);
        const before = current.profile ? signed(value(current.profile, i)) : '—';
        return `<div class="audio-channel"><span>${label}</span>${meter(v, relative ? 13.5 : 16)}
          <b class="${color(v)}">${shift(before, signed(v))}</b></div>`;
      }).join('');
    }
    find('.audio-switch').onclick = (event) => {
      const btn = event.target.closest('[data-audio-mode]');
      if (!btn) return;
      relative = btn.dataset.audioMode === 'relative';
      drawChannels();
    };
    function collect(slots) {
      const phone = slots.find(s => db.phones[s.item.id]);
      const profile = phone && db.phones[phone.item.id];
      const armor = slots.filter(s => levels.has(db.levels[s.item.id]));
      return { phone, profile, armor };
    }
    function draw(plan, candidate) {
      displayed = plan;
      const { phone, profile, armor } = plan;
      const old = current.profile;
      const status = find('.audio-status');
      status.textContent = candidate ? '候选预览' : '当前装备';
      box.classList.toggle('audio-preview', !!candidate);
      const sources = [phone, ...armor].filter(Boolean).map(s => s.item);
      find('.audio-source').innerHTML = sources.length ? sources.map(item =>
        `<div class="audio-item${item === candidate ? ' audio-candidate' : ''}">
          ${item.icon ? `<img ${U.iconSource(item.icon)} alt="">` : ''}<span>${e(item.name)}</span></div>`
      ).join('') : '<span class="audio-muted">暂无音效影响</span>';
      const summary = (profile && profile.api.distanceModifier !== 1 ?
        row('耳机听距增幅', `<span class="audio-boost">${shift(old ? boost(old) : '—',boost(profile))}</span>`) : '') +
        armor.map(s => {
          const before = current.armor.find(other => other.key === s.key);
          const level = badge(db.levels[s.item.id]);
          return row(s.label + '削弱', before ? shift(badge(db.levels[before.item.id]), level) : level);
        }).join('');
      find('.audio-summary').hidden = !summary;
      find('.audio-summary').innerHTML = summary ? '<h3>听距与削弱</h3>' + summary : '';
      find('.audio-model').hidden = !profile;
      find('.audio-details').hidden = !sources.length;
      drawChannels();
      const tones = profile && names.map((_,i)=>tone(profile,base,i));
      find('.audio-tones').innerHTML = !profile ? '' : tones.map((t,i)=>{
        const before = old && tone(old,base,i);
        const changed = before?.label !== t.label || before?.detail !== t.detail;
        const from = changed && before ?
          `<div class="tone-previous">${before.label}<small>${before.detail}</small></div><span class="audio-before">→</span>` : '';
        return `<div class="audio-tone"><span>${names[i]}</span>${from}${toneDisplay(t)}</div>`;
      }).join('');
      find('.audio-details div').innerHTML =
        armor.map(s=>row(s.item.name,badge(db.levels[s.item.id]))).join('') +
        (profile ? row('耳机听距系数', e(profile.api.distanceModifier)) +
          row('压缩起效 / 释放', profile.api.compressorAttack+' / '+profile.api.compressorRelease) +
          row('压缩阈值 / 增益', profile.api.compressorThreshold+' / '+profile.api.compressorGain) +
          row('环境音量 / 原声音量',profile.api.ambientVolume+' / '+profile.api.dryVolume) +
          row('失真',profile.api.distortion) +
          '<h4>补充混音</h4>' +
          channels.map((label,i)=>row(label,profile.channels[i])).join('') +
          row('降水音量',profile.extra.PrecipitationVolume) +
          row('高通频率 / 共振',profile.extra.HighpassFreq+' / '+profile.extra.HighpassResonance) +
          '<h4>频段估算 · dB</h4>' +
          names.map((name,i)=>row(name+' '+['80–300','300–2500','2500–10000'][i]+' Hz',
            (profile.bands[i]-base.bands[i]).toFixed(2))).join('')
          : '');
    }
    return {
      update(slots) {
        current = collect(slots);
        activePreview = false;
        draw(current);
      },
      preview(slots, candidate) {
        activePreview = true;
        draw(collect(slots), candidate);
      },
      restore() {
        if (activePreview) draw(current);
        activePreview = false;
      },
    };
  };
})(window.TarkovApp);
