(function (App) {
  'use strict';
  const U = App.ui, { e } = U;
  const zoneNames = {
    ParietalHead: '头顶', BackHead: '后脑', Ears: '耳部', NeckBack: '后颈',
    Eyes: '眼部', HeadCommon: '脸部', Jaw: '下颚', NeckFront: '喉咙',
  };
  const materials = {
    Aramid: '芳纶', ArmoredSteel: '装甲钢', UHMWPE: '超高分子量聚乙烯', Glass: '玻璃',
    Combined: '复合材料', Aluminium: '铝', Titan: '钛', Ceramic: '陶瓷',
  };
  const percent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 4 });
  // Paths and pointer anchors use the original 1254 px PNG coordinate system.
  const modelScale = 0.37;
  const zones = {
    ParietalHead: ['M230 542L654 472L726 328L786 282L1010 230L1010 100L230 100Z',609,285],
    BackHead: ['M654 472L726 328L786 282L1010 230L1010 637L878 529L775 548L654 472Z',841,416],
    Ears: ['M775 548L696 631L701 711L745 784L798 786L1010 795L1010 637L878 529L775 548Z',815,665],
    NeckBack: ['M798 786L1010 795L1010 1140L601 1140L697 915Q760 887 782 831L798 786Z',777,940],
    Eyes: ['M230 542L654 472L627 605L569 636L230 679Z',437,568],
    HeadCommon: ['M230 679L569 636L627 605L654 472L775 548L696 631L701 711L745 784L496 865L230 899Z',508,736],
    Jaw: ['M230 899L496 865L745 784L798 786L782 831Q760 887 697 915Q546 972 460 1002L230 1070Z',480,912],
    NeckFront: ['M230 1070L460 1002Q546 972 697 915L601 1140L230 1140Z',568,1046],
  };
  const keys = Object.keys(zones);
  const maxGrade = layers => layers[0]?.grade || 0;

  U.headGrade = id => {
    const layers = U.headProtection?.items?.[id];
    if (!layers?.length) return '';
    const grades = layers.map(layer => layer.grade);
    const low = Math.min(...grades), high = Math.max(...grades);
    return low === high ? String(high) : low + '–' + high;
  };

  function figure() {
    const pieces = keys.map(key => `<path data-zone="${key}" d="${zones[key][0]}"/>`).join('');
    // Badge centre and optional first horizontal run, in viewBox units.
    const badges = {
      ParietalHead: [516,48,86], BackHead: [516,144], Ears: [516,240], NeckBack: [516,336],
      Eyes: [84,162,4], HeadCommon: [84,232,10], Jaw: [84,302,15], NeckFront: [84,378],
    };
    const labels = keys.map(key => {
      const [, ax, ay] = zones[key];
      const [x, y, entry] = badges[key];
      const tx = 300 + (ax - 627) * modelScale, ty = 208 + (ay - 625) * modelScale;
      const direction = Math.sign(tx - x), start = x + direction * 73;
      const elbow = start + direction * (entry ?? Math.abs(tx - start) * .28);
      const end = elbow + direction * Math.abs(ty - y);
      return `<g role="button" tabindex="0" class="zone-label" data-zone="${key}">
        <path d="M${start} ${y} H${elbow} L${end} ${ty} H${tx}" fill="none"/>
        <circle cx="${tx}" cy="${ty}" r="6"/>
        <g transform="translate(${x} ${y})"><rect x="-73" y="-26" width="146" height="52" rx="10"/>
          <text x="-60" y="9">${zoneNames[key]}</text>
          <text class="zone-grade" x="60" y="10" text-anchor="end"></text>
          <text class="zone-change" x="0" y="21" text-anchor="middle"></text>
        </g></g>`;
    }).join('');
    return `<svg class="head-figure" viewBox="0 0 600 416" role="group" aria-label="头部防护分区">
      <defs>
        <image id="head-profile" href="head-art/protection-profile.png" width="1254" height="1254"/>
        <mask id="head-alpha" mask-type="alpha" maskUnits="userSpaceOnUse" x="0" y="0" width="1254" height="1254">
          <use href="#head-profile"/>
        </mask>
        <!-- Alpha masks affect paint only. Clip hit targets to the silhouette as well. -->
        <clipPath id="head-clip"><path d="M341 370Q323 349 357 300C445 198 554 137 701 167C891 200 981 398 963 550
          C956 632 918 685 895 763C881 798 861 781 850 829Q826 912 855 1026
          C849 1078 557 1112 485 1061Q477 1001 454 1001C354 1016 332 974 332 899
          Q301 823 313 762Q273 735 293 694L318 641L311 600Q270 569 303 523Q314 486 341 370Z"/></clipPath>
      </defs>
      <g transform="translate(300 208) scale(${modelScale}) translate(-627 -625)" aria-hidden="true">
        <use href="#head-profile" pointer-events="none"/>
        <g mask="url(#head-alpha)" clip-path="url(#head-clip)">
          <g class="zone-fills">${pieces}</g>
          <g class="zone-edges" fill="none" stroke-linejoin="round" pointer-events="none">${pieces}</g>
        </g>
      </g>${labels}</svg>`;
  }

  function collect(worn, items) {
    const areas = Object.fromEntries(keys.map(k => [k, []])), cards = [];
    for (const {item} of worn) {
      const groups = new Map();
      for (const layer of items[item.id] || []) {
        const {grade, material, blunt, xyz} = layer;
        const signature = JSON.stringify([grade, material, blunt, xyz]);
        if (!groups.has(signature)) groups.set(signature, {...layer, zones: []});
        const group = groups.get(signature);
        for (const key of layer.zones) {
          group.zones.push(key);
          areas[key].push(layer);
        }
      }
      if (groups.size) cards.push({item, groups: [...groups.values()]});
    }
    for (const layers of Object.values(areas)) layers.sort((a,b) => b.grade - a.grade);
    return { areas, cards };
  }

  function stats(group, multiple, zone) {
    const {grade, material, blunt, xyz, zones} = group;
    const regions = zones.map(key => key === zone ?
      `<em>${zoneNames[key]}</em>` : zoneNames[key]).join('、');
    const level = multiple ? `<span data-grade="${grade}">${grade} 级</span>` : '';
    return `<div class="armor-stats">
      <div>材料<b>${e(materials[material] || material)}</b></div>
      <div>钝伤传递<b class="armor-blunt">${blunt == null ? '—' : percent.format(blunt)}</b></div>
      <div class="armor-regions">防护区域${level}<b>${regions || '未标注部位，未计入图中'}</b></div>
      <div class="armor-xyz">跳弹 X/Y/Z<b>${xyz ? xyz.join(' / ') : '—'}</b></div>
    </div>`;
  }

  function itemCard({item, groups, match}, zone) {
    const ordered = match ? [match, ...groups.filter(g=>g!==match)] : groups;
    const grade = match?.grade ?? Math.max(...groups.map(g=>g.grade));
    return `<div class="armor-layer${match ? ' matched' : ''}" data-armor-id="${item.id}">
      <div class="armor-item">${item.icon ? `<img ${U.iconSource(item.icon)} alt="">` : ''}
        <strong>${e(item.name)}</strong>
        <b data-grade="${grade}">${match ? grade : U.headGrade(item.id)} 级</b></div>
      ${ordered.map(group=>stats(group,groups.length>1,zone)).join('')}
    </div>`;
  }

  function protectionPanel(panel) {
    const data = U.headProtection;
    if (data?.status !== 'ok') {
      const message = data?.status === 'stale' ? '防护数据与当前物品目录版本不匹配。' :
        data?.status === 'invalid' ? '防护数据校验失败。' : '本机没有可用的防护数据。';
      panel.innerHTML = '<div class="card-body">' + U.note(message, 'warn') + '</div>';
      return {update() {}, preview() {}, restore() {}};
    }
    const find = selector => panel.querySelector(selector);
    panel.innerHTML = `<div class="armor-heading">
        <h2 class="card-title">防护等级</h2>
        <span class="armor-candidate" hidden></span><span class="armor-coverage"></span></div>
      ${figure()}
      <div class="armor-key">${Array.from({length:7},(_,n)=>
        `<span data-grade="${n}"><i></i>${n ? n + ' 级' : '未覆盖'}</span>`).join('')}</div>
      <div class="armor-layers"></div>`;
    const list = find('.armor-layers');
    const nodes = panel.querySelectorAll('[data-zone]');
    let current, view, selected = null;
    function select(zone) {
      selected = zone;
      for (const node of nodes) {
        const active = node.dataset.zone === zone;
        node.classList.toggle('selected', active);
        if (node.hasAttribute('role')) node.setAttribute('aria-pressed', String(active));
      }
      const ranked = view.cards.map(card => ({
        ...card, match: card.groups.find(group=>group.zones.includes(zone)),
      }));
      ranked.sort((a,b) => (b.match?.grade ?? 0) - (a.match?.grade ?? 0));
      list.innerHTML = ranked.map(card=>itemCard(card,zone)).join('') || U.empty('暂无防护装备');
      list.scrollTop = 0;
    }
    for (const node of panel.querySelectorAll('.zone-fills path,.zone-label')) {
      const key = node.dataset.zone;
      node.onpointerenter = () => nodes.forEach(el=>el.classList.toggle('over',el.dataset.zone===key));
      node.onpointerleave = () => nodes.forEach(el=>el.classList.remove('over'));
      const toggle = () => select(selected === key ? null : key);
      node.onclick = toggle;
      node.onkeydown = ev => {
        if (ev.key === 'Enter' || ev.key === ' ') {
          ev.preventDefault();
          toggle();
        }
      };
    }
    function display(state, candidate) {
      view = state;
      const count = keys.filter(key=>view.areas[key].length).length;
      find('.armor-coverage').innerHTML = `覆盖 <strong>${count}</strong> / 8 部位`;
      const title = find('.armor-candidate');
      title.hidden = !candidate;
      title.textContent = candidate ? '预览 · ' + candidate.name : '';
      title.title = title.textContent;
      for (const node of nodes) {
        const key = node.dataset.zone, layers = state.areas[key];
        const n = maxGrade(layers), before = maxGrade(current.areas[key]);
        node.dataset.grade = String(n);
        node.classList.toggle('changed', n !== before);
        if (!node.classList.contains('zone-label')) continue;
        node.querySelector('.zone-grade').textContent = n ? n + '级' : '—';
        const mark = n !== before ? (before || '—') + ' → ' + (n || '—') :
          layers.length>1 ? layers.map(l=>l.grade+'级').join(' · ') : '';
        node.querySelector('.zone-change').textContent = mark;
        node.setAttribute('aria-label',zoneNames[key]+(n?' '+n+' 级':' 未覆盖')+' '+mark);
      }
      select(selected);
    }
    let savedScroll = 0;
    return {
      update(worn) {
        current = collect(worn,data.items);
        if (!current.cards.length) selected = null;
        display(current);
      },
      preview(worn,item) {
        if (view === current) savedScroll = list.scrollTop;
        display(collect(worn,data.items),item);
      },
      restore() {
        if (view === current) return;
        display(current);
        list.scrollTop = savedScroll;
      },
    };
  }

  U.headEffects = shell => {
    shell.innerHTML = `<div class="effects-tabs" role="tablist" aria-label="装配影响">
        <button type="button" role="tab" id="audio-tab" aria-controls="audio-view">音效影响</button>
        <button type="button" role="tab" id="protection-tab" aria-controls="protection-view">防护等级</button></div>
      <section class="card head-audio" role="tabpanel" id="audio-view" aria-labelledby="audio-tab"></section>
      <section class="card head-protection" role="tabpanel" id="protection-view" aria-labelledby="protection-tab"></section>`;
    const tabs = [...shell.querySelectorAll('[role=tab]')];
    const panels = [...shell.querySelectorAll('[role=tabpanel]')];
    function show(index) {
      panels.forEach((panel,i) => {
        panel.hidden = i !== index;
        tabs[i].tabIndex = i === index ? 0 : -1;
        tabs[i].setAttribute('aria-selected',String(i===index));
      });
    }
    tabs.forEach((tab,i) => {
      tab.onclick = () => show(i);
      tab.onkeydown = ev => {
        if (!['ArrowLeft','ArrowRight','Home','End'].includes(ev.key)) return;
        ev.preventDefault();
        const next = ev.key==='Home'?0:ev.key==='End'?1:1-i;
        show(next);
        tabs[next].focus();
      };
    });
    show(0);
    const effects = [U.headAudioPanel(panels[0]), protectionPanel(panels[1])];
    return {
      update(worn) {
        shell.classList.remove('trying');
        effects.forEach(effect=>effect.update(worn));
      },
      preview(worn,item) {
        shell.classList.add('trying');
        effects.forEach(effect=>effect.preview(worn,item));
      },
      restore() {
        shell.classList.remove('trying');
        effects.forEach(effect=>effect.restore());
      },
    };
  };
})(window.TarkovApp);
