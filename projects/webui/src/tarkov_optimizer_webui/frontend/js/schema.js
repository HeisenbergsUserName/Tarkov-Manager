(function (App) {
  'use strict';
  const U = App.ui,
    { e, state } = U;
  const buildForms = new Set(['loadout/optimize', 'loadout/preset', 'loadout/sensitivity']);
  const ironCategory = '55818ac54bdc2d5b648b456e';
  const names = {
    profile_id: '玩家档案',
    profile_revision_id: '历史档案',
    required_item_ids: '必须包含',
    required_item: '必须包含',
    require_item: '必须包含',
    excluded_item_ids: '排除物品',
    excluded_item: '排除物品',
    exclude_item: '排除物品',
    required_category_ids: '必选类别',
    required_category: '必选类别',
    require_category: '必选类别',
    excluded_category_ids: '排除类别',
    excluded_category: '排除类别',
    exclude_category: '排除类别',
    candidate_item_ids: '只比较这些物品',
    category_ids: '筛选类别',
    locked_paths: '锁定位置',
    locked_path: '锁定位置',
    locked_subtree_paths: '锁定位置和下级',
    locked_subtree_path: '锁定位置和下级',
    quantity: '数量',
    source_policy: '获取来源',
    price_mode: '跳蚤参考价',
    max_depth: '易货递归上限',
    base_price: '自定义基础价值（₽）',
    sale_price_basis: '跳蚤售价参考',
    offer_price_mode: '上架计价方式',
    intelligence_center_level: '情报中心',
    hideout_management_level: '藏身处管理等级',
    unpriced_policy: '允许缺价项参与',
    root_owned: '已拥有本体',
    budget_max_rub: '预算上限（₽）',
    time_limit_seconds: '计算时限（秒）',
    flea_resale_item_limit: '最多回售件数',
    flea_price_basis: '跳蚤采购计价',
    build_mode: '起点',
    axis: '分析内容',
    budget_boundary_count: '预算分界数量',
    basis: '参考价计算方式',
    history_days: '历史范围',
    analysis_end_utc: '统计截止时间（本地）',
    availability: '进度条件',
    min_price_rub: '最低价格（₽）',
    min_offer_count: '最少挂单数',
    min_confidence: '最低可信度',
    flea_state: '跳蚤交易状态',
    sort_by: '排序依据',
    availability_basis: '进度条件',
    view: '分析方法',
    query: '物品名称或关键词',
    limit: '最多显示',
    export_format: '导出格式',
    output: '保存到本机',
    export_json: '同时导出数据文件',
    export_markdown: '同时导出阅读版',
    manual_tree_file: '本地配装文件',
    source: '旧数据文件夹',
    source_url: '在线数据地址',
    input_file: '本机数据文件',
    backup: '备份文件',
    level: '玩家等级',
    name: '档案名称',
    edition: '游戏版本',
    flea_access: '已解锁跳蚤市场',
    incomplete_task: '尚未完成的解锁任务',
  };
  const options = {
    mixed: '所有来源',
    trader: '仅商人',
    flea: '仅跳蚤',
    smart: '智能参考',
    composite: '综合参考',
    avg24h: '24 小时均价',
    last_low: '最近最低价',
    robust_24h_mean: '稳健均价',
    latest_market: '最新市价',
    per_item: '每件价格',
    whole_stack: '整组价格',
    full: '从零开始',
    incremental: '在默认预设上修改（实验性）',
    both: '预算和权重（实验性）',
    budget: '只分析预算（实验性）',
    weight: '只分析权重',
    robust_history: '稳健历史价',
    acquisition_cost: '获取成本',
    any: '不限',
    very_low: '很低',
    low: '低',
    medium: '中等',
    high: '高',
    very_high: '很高',
    unavailable: '暂无评估',
    available: '可交易',
    no_flea: '禁止交易',
    missing: '缺少报价',
    price: '参考价',
    offer_count: '挂单数',
    confidence: '可信度',
    item_id: '目录顺序',
    player: '按玩家进度',
    theoretical: '不限制进度',
    quote_resale: '商人购入或易货转售',
    flea_to_trader: '跳蚤买入卖给商人',
    json: '数据文件（JSON）',
    markdown: '阅读版（Markdown）',
    pve: 'PVE',
    pvp: 'PVP',
    pvps: 'PVPS',
  };
  const help = {
    max_depth: '0 禁用易货，目标物品的首次兑换计为 1 层。',
    budget_max_rub: '留空或输入 0 表示无上限。',
    time_limit_seconds: '0.1 到 100 秒。',
    profile_id: '不选时使用默认进度条件。',
    candidate_item_ids: '留空自动列出可替换物品。',
    incomplete_task: '本地目录缺少任务标题，按关联商人和受影响的物品选择。',
    source_url: '仅在你确认后联网读取。',
    query: '可输入中英文名或简称。',
    analysis_end_utc: '留空以当前时间为准。',
  };
  const omitted = new Set([
    'mode',
    'locale',
    'profile_revision_id',
    'flea_sell_price',
    'hideout_management_level',
    'rules_version',
    'objective_version',
    'fee_formula_version',
    'apply_candidate_id',
    'preset_id',
    'apply',
  ]);
  const group = (k, label, control, hint = '') =>
    `<div class="form-group"><label for="field-${k}">${e(label)}</label>${control}${hint ? `<span class="field-hint">${e(hint)}</span>` : ''}</div>`;
  function select(k, label, choices, val = '', hint = '', required = false) {
    return group(
      k,
      label,
      `<select id="field-${k}" class="form-control" data-field="${k}" ${required ? 'required' : ''}>${choices.map(([id, title]) => `<option value="${e(id)}" ${String(id) === String(val) ? 'selected' : ''}>${e(title)}</option>`).join('')}</select>`,
      hint,
    );
  }
  function input(k, label, type = 'text', placeholder = '', value = '', attrs = '', hint = '') {
    return group(
      k,
      label,
      `<input id="field-${k}" class="form-control" data-field="${k}" type="${type}" placeholder="${e(placeholder)}" value="${e(value)}" ${attrs}>`,
      hint,
    );
  }
  const toggle = (k, label, checked = false) =>
    `<label class="switch-line"><input type="checkbox" data-field="${k}" ${checked ? 'checked' : ''}><span>${e(label)}</span></label>`;
  const manualFile = (k, label) =>
    group(
      k,
      label,
      `<input id="field-${k}" class="form-control" type="file" data-upload="${k}"><input type="text" class="form-control" data-field="${k}" aria-label="或使用本机路径" placeholder="或粘贴本机文件路径">`,
    );
  const schema = (cmd) => state.bootstrap.commands[cmd].fields;
  const spec = (cmd, k) => schema(cmd).find((f) => f.name === k);
  const many = (k) =>
    /^(required_|excluded_|require_|exclude_|locked_|candidate_item_ids|category_ids|incomplete_task)/.test(
      k,
    );
  function control(cmd, k, val) {
    const f = spec(cmd, k);
    if (!f) return '';
    const label = cmd === 'price/sell' && k === 'price_mode' ? '跳蚤采购计价' : names[k] || '',
      hint = buildForms.has(cmd) && k === 'time_limit_seconds' ? '' : help[k] || '';
    if (k === 'intelligence_center_level') {
      const skill = spec(cmd, 'hideout_management_level');
      const centers = f.choices.map((level) => [level, level ? level + '级情报中心' : '无情报中心']);
      const levels = skill.choices.map((level) => [level, level + '级']);
      return `<div class="fee-levels" data-fee-levels>
        ${select(k, label, centers, val ?? f.default)}
        ${select(skill.name, names[skill.name], levels, skill.default)}
        <output class="field-hint" for="field-intelligence_center_level field-hideout_management_level"></output>
      </div>`;
    }
    if (k === 'unpriced_policy') {
      const labels = { off: '关闭', unlimited: '仅无限预算', on: '开启' };
      return `<fieldset class="build-policy unpriced-policy">
        <legend>${e(label)}</legend>
        <div class="policy-choices">${f.choices.map((value) =>
          `<label><input type="radio" name="${k}" data-field="${k}" value="${value}" ${value === f.default ? 'checked' : ''}>
            <span>${labels[value]}</span></label>`
        ).join('')}</div>
      </fieldset>`;
    }
    if (k === 'profile_id') {
      const choices = U.profiles
        .filter((p) => p.mode === state.mode)
        .map((p) => [
          p.active ? 'p:' + p.id : 'r:' + p.revision,
          p.name + ' · ' + p.level + ' 级' + (p.active ? '' : ' · ' + U.time(p.date)),
        ]);
      return select(
        k,
        label,
        [['', '不指定档案'], ...choices],
        val,
        choices.length ? hint : buildForms.has(cmd) ? '' : '可在「数据与档案」新建。',
      );
    }
    if (many(k))
      return U.picker(k, label, {
        placeholder: k.includes('category')
          ? '搜索类别名称'
          : k.startsWith('locked')
            ? '从预设中选择'
            : k === 'incomplete_task'
              ? '搜索关联物品'
              : '搜索后选择，可多选',
      });
    if (/^(min|max)_attribute$/.test(k)) {
      if (k === 'max_attribute') return '';
      return [
        ['ergonomics', '人机工效'],
        ['recoilHorizontal', '水平后坐力'],
        ['recoilVertical', '垂直后坐力'],
      ]
        .map(
          ([attr, title]) =>
            `<div class="form-row-2">${['min', 'max'].map((side) => input(side + '_attribute-' + attr, title + (side === 'min' ? '下限' : '上限'), 'number', '不限', '', attr === 'ergonomics' ? 'step="0.001"' : 'min="0" step="0.1"')).join('')}</div>`,
        )
        .join('');
    }
    if (k === 'trader' || k === 'trader_sell') {
      return U.detail(
        k === 'trader' ? '各商人等级' : '自定义商人收购单价',
        U.traders.length
          ? U.traders
              .map((t, i) =>
                group(
                  'trade' + i,
                  t.name,
                  `<input type="number" class="form-control" id="field-trade${i}" data-pair="${k}" data-key="${e(t.id)}" min="1" placeholder="${k === 'trader' ? '未指定' : '使用当前报价'}">`,
                ),
              )
              .join('')
          : U.empty('请先导入市场数据。'),
      );
    }
    if (f.upload) return manualFile(k, label);
    if (f.type === 'boolean')
      return toggle(k, label, val ?? f.default) + (hint ? '<span class="field-hint">' + e(hint) + '</span>' : '');
    if (k === 'query') return input(k, label, 'search', '搜索物品', val || '');
    if (f.choices) {
      let opts = f.choices.map((x) => [x, k === 'history_days' ? x + ' 天' : options[x] || x]);
      if (f.default == null && !f.required) opts.unshift(['', '不限']);
      return select(k, label, opts, val ?? f.default ?? opts[0][0], hint, f.required);
    }
    if (k === 'analysis_end_utc') return input(k, label, 'datetime-local', '', '', '', hint);
    const numeric = ['integer', 'number'].includes(f.type) || ['level', 'quantity'].includes(k);
    const value = val ?? { quantity: 1, limit: 20 }[k] ?? f.default ?? '';
    const range = {
      time_limit_seconds: 'min="0.1" max="100" step="0.1"',
      quantity: 'min="1"',
      level: 'min="1"',
      limit: 'min="1"',
      budget_boundary_count: 'min="1" max="20"',
    }[k];
    const placeholder =
      k === 'budget_max_rub'
        ? '无上限'
        : k.startsWith('export_') || k === 'output'
          ? '本机完整文件路径'
          : k === 'source'
            ? '选择数据所在目录的路径'
            : k === 'source_url'
              ? 'https://…'
              : '选填';
    return input(
      k,
      label,
      numeric ? 'number' : k === 'source_url' ? 'url' : 'text',
      placeholder,
      value,
      (range ?? (numeric ? 'min="0"' : '')) + (f.required ? ' required' : ''),
      hint,
    );
  }
  function advanced(cmd, exclude = []) {
    const fields = schema(cmd).filter((f) => !exclude.includes(f.name) && !omitted.has(f.name));
    const parts = fields.map((f) => control(cmd, f.name));
    if (buildForms.has(cmd)) {
      const owned = fields.findIndex((f) => f.name === 'root_owned');
      parts.splice(owned + 1, 0, toggle('allow_iron_sights', '允许安装机械瞄具', true));
    }
    const content = parts.join('');
    return content ? U.detail('进阶选项', content) : '';
  }
  function buildFilterRows(form, key) {
    const cmd = form.dataset.command;
    if (!buildForms.has(cmd) ||
        !/^(require|exclude)d?_(item|category)(_ids)?$/.test(key)) return null;
    if (key.includes('category')) {
      const reserved = new Set(
        [...form.querySelectorAll('[data-policy-category]')].map((el) => el.dataset.policyCategory),
      );
      return U.categories
        .filter((row) => row.buildEligible && !reserved.has(row.id))
        .map((row) => ({ id: row.id, name: row.name, short: row.buildShort }));
    }
    const required = key.startsWith('require');
    const parts = U.build.parts(form.querySelector('[data-field=root_item_id]').value);
    return parts.filter((it) => !it.buildPolicyPart && (!required || (!it.disabled && !it.buildDisabled)));
  }
  function bind(form) {
    const cmd = form.dataset.command;
    const levels = form.querySelector('[data-fee-levels]');
    if (levels) {
      const center = levels.querySelector('[data-field=intelligence_center_level]');
      const skill = levels.querySelector('[data-field=hideout_management_level]');
      const output = levels.querySelector('output');
      const sync = () => {
        const off = center.value === '0';
        skill.disabled = off;
        skill.closest('.form-group').hidden = off;
        const percent = state.bootstrap.feeDiscountPercent[center.value][off ? 0 : skill.value];
        output.textContent = '跳蚤手续费减免 ' + percent + '%';
      };
      center.addEventListener('change', sync);
      skill.addEventListener('change', sync);
      sync();
    }
    for (const f of schema(cmd)) {
      const k = f.name;
      if (!many(k)) continue;
      const source = () =>
        buildFilterRows(form, k) ??
        (k.includes('category')
          ? U.categories
          : k.startsWith('locked')
            ? form.slotRows || []
            : k === 'incomplete_task'
              ? U.tasks
                  .filter((t) => t.mode === state.mode)
                  .map((t, i) => ({
                    id: t.id,
                    name:
                      t.source + ' · 条件 ' + (i + 1) + ' · ' + t.items.map((id) => U.name(id, true)).join('、'),
                  }))
              : cmd.startsWith('loadout/') && /^(require|candidate)/.test(k)
                ? U.items.filter((it) => !it.disabled && !it.buildDisabled)
                : U.items);
      U.bindPicker(form, k, source, {
        multi: true,
        exactItemId: cmd.startsWith('loadout/') && /^(require|exclude)d?_item(_ids)?$/.test(k),
        empty: k.startsWith('locked') ? '请先选择带有默认预设的物品。' : '当前没有可选项。',
      });
    }
    for (const el of form.querySelectorAll('[data-upload]')) {
      const path = form.querySelector('[data-field="' + el.dataset.upload + '"]');
      if (path) {
        path.oninput = () => {
          el.value = '';
        };
        el.onchange = () => {
          path.value = '';
        };
      }
    }
  }
  function weightAt(position) {
    return Math.round(3000 * Math.pow(10 / 3, position / 10));
  }
  // Both displayed axes share one integer modifier. Round inward to respect unrounded limits.
  function collectAxes(form, params) {
    const base = U.byId.get(params.root_item_id)?.gameStats;
    let lo = -Infinity,
      hi = Infinity;
    for (const axis of ['recoilHorizontal', 'recoilVertical']) {
      for (const side of ['min', 'max']) {
        const raw = form.querySelector(`[data-field="${side}_attribute-${axis}"]`)?.value;
        if (!raw) continue;
        if (!(base?.[axis] > 0)) throw Error('当前目录缺少本体的后坐力数据，无法设置该限制。');
        const numerator = Math.round(Number(raw) * 10) * 10000;
        if (!Number.isSafeInteger(numerator) || numerator < 0) throw Error('请填写有效的后坐力范围。');
        const scaled = numerator / base[axis];
        if (side === 'min') lo = Math.max(lo, Math.ceil(scaled) - 100000);
        else hi = Math.min(hi, Math.floor(scaled) - 100000);
      }
    }
    if (lo > hi) throw Error('水平与垂直后坐力的上下限无法同时满足，请调整范围。');
    if (Number.isFinite(lo)) (params.min_attribute ??= []).push('recoil=' + lo);
    if (Number.isFinite(hi)) (params.max_attribute ??= []).push('recoil=' + hi);
  }
  function collect(form) {
    const cmd = form.dataset.command,
      fields = schema(cmd),
      params = {};
    if (spec(cmd, 'mode')) params.mode = state.mode;
    for (const el of form.querySelectorAll('[data-field]')) {
      const k = el.dataset.field,
        f = fields.find((x) => x.name === k);
      if (f?.private || el.disabled || el.closest('[hidden]') || (el.type === 'radio' && !el.checked)) continue;
      const raw = el.value.trim();
      if (!raw) continue;
      if (k.includes('_attribute-')) {
        const [side, attr] = k.split('-');
        if (attr === 'ergonomics') (params[side] ??= []).push(attr + '=' + Math.round(Number(raw) * 1000));
        continue;
      }
      if (!f) continue;
      if (k === 'budget_max_rub') {
        const amount = Number(raw.replaceAll(',', ''));
        if (!Number.isSafeInteger(amount) || amount < 0) throw Error('请输入有效的非负整数预算。');
        if (amount > 0) params[k] = amount;
        continue;
      }
      if (el.type === 'checkbox') {
        if (el.checked || f.required) params[k] = el.checked;
        continue;
      }
      if (k === 'profile_id' && raw.startsWith('r:')) {
        params.profile_revision_id = raw.slice(2);
        continue;
      }
      if (k === 'profile_id' && raw.startsWith('p:')) {
        params.profile_id = raw.slice(2);
        continue;
      }
      if (f.multiple) {
        const list = JSON.parse(raw);
        if (!Array.isArray(list)) throw Error('请从候选列表中重新选择。');
        if (list.length) {
          const rows = buildFilterRows(form, k);
          if (rows) {
            const allowed = new Set(rows.map((row) => row.id));
            if (new Set(list).size !== list.length || list.some((id) => !allowed.has(id)))
              throw Error(names[k] + '含有不可用的选项，请重新选择。');
          }
          params[k] = list;
        }
        continue;
      }
      if (k === 'analysis_end_utc') {
        params[k] = new Date(raw).toISOString().replace('.000Z', 'Z');
        continue;
      }
      if (k === 'recoil_weight_milli') {
        params[k] = weightAt(Number(raw));
        if (cmd === 'loadout/sensitivity') params.current_log_position = raw;
        continue;
      }
      if (k === 'current_log_position') {
        params[k] = raw;
        continue;
      }
      params[k] = ['integer', 'number'].includes(f.type) ? Number(raw) : raw;
    }
    for (const el of form.querySelectorAll('[data-pair]'))
      if (el.value) (params[el.dataset.pair] ??= []).push(el.dataset.key + '=' + el.value);
    if (form.querySelector('[data-policy-category]')) {
      collectAxes(form, params);
      // Replace the CLI's broad default with two independent category constraints.
      params.allow_sights = true;
    }
    for (const policy of form.querySelectorAll('[data-policy-category]')) {
      const choice = policy.querySelector('input:checked')?.value;
      if (!choice || choice === 'auto') continue;
      const field = schema(cmd).find((f) => f.name.startsWith(choice) && f.name.includes('categor'));
      if (!field) throw Error('当前页面无法提交类别条件，请刷新后重试。');
      params[field.name] = [...new Set([...(params[field.name] || []), policy.dataset.policyCategory])];
    }
    const iron = form.querySelector('[data-field=allow_iron_sights]');
    if (iron && !iron.checked && U.categories.some((it) => it.id === ironCategory && it.buildEligible)) {
      const required = fields.find((f) => /^required?_category/.test(f.name));
      const items = fields.find((f) => /^required?_item/.test(f.name));
      if (params[required.name]?.includes(ironCategory) || params[items.name]?.some((id) => U.byId.get(id)?.isIronSight))
        throw Error('若要必选机械瞄具，请先勾选「允许安装机械瞄具」。');
      const excluded = fields.find((f) => /^excluded?_category/.test(f.name));
      params[excluded.name] = [...new Set([...(params[excluded.name] || []), ironCategory])];
    }
    for (const box of form.querySelectorAll('[data-part-policy]')) {
      const key = box.dataset.partPolicy;
      const selected = box.dataset.selected;
      if (!selected || form.querySelector(`[name=${key}]:checked`)?.value !== 'require') continue;
      const item = U.build.candidates(params.root_item_id, key).find((it) => it.id === selected);
      if (!item || item.disabled || item.buildDisabled)
        throw Error('请重新选择可用的' + U.build.partPolicies[key].label + '。');
      const field = fields.find((f) => /^required?_item/.test(f.name));
      if (!field) throw Error('当前页面无法提交物品条件，请刷新后重试。');
      params[field.name] = [...new Set([...(params[field.name] || []), selected])];
    }
    if (cmd.startsWith('loadout/')) {
      const must = fields.find((f) => /^required?_item/.test(f.name));
      const excluded = fields.find((f) => /^excluded?_item/.test(f.name));
      for (const key of (must && params[must.name]) || []) {
        if (U.byId.get(key)?.buildDisabled)
          throw Error(U.name(key) + ' 已在配装禁用名单中，请先启用或移除必选条件。');
        if (excluded && params[excluded.name]?.includes(key))
          throw Error(U.name(key) + ' 同时被选中和排除，请调整条件。');
      }
    }
    if (cmd.startsWith('price/'))
      params.availability = params.profile_id || params.profile_revision_id ? 'player' : 'theoretical';
    return params;
  }
  async function uploads(form, args) {
    for (const el of form.querySelectorAll('[data-upload]')) {
      if (!el.files.length || el.disabled || el.closest('[hidden]')) continue;
      const up = await App.api.uploadFile(el.files[0]);
      args[el.dataset.upload] = { uploadId: up.uploadId };
      if (el.dataset.upload === 'backup') {
        const manifest = form.querySelector('[data-manifest]')?.files[0];
        if (manifest) await App.api.uploadFile(manifest, { manifestFor: up.uploadId });
      }
    }
  }
  const submit = (label) =>
    `<button class="btn btn-primary btn-block" type="submit">${e(label)} →</button><div class="form-error" role="alert"></div>`;
  function submitForm(form, handler) {
    form.onsubmit = async (event) => {
      event.preventDefault();
      const b = form.querySelector('[type=submit]'),
        alert = form.querySelector('.form-error');
      if (b.disabled) return;
      b.disabled = true;
      alert.textContent = '';
      try {
        await handler(collect(form));
      } catch (err) {
        if (!['capacity_full', 'queue_cancelled'].includes(err.code)) alert.textContent = U.error(err);
      } finally {
        b.disabled = false;
      }
    };
  }
  App.schema = {
    weightAt,
    control,
    select,
    input,
    group,
    toggle,
    manualFile,
    advanced,
    bind,
    collect,
    submit,
    submitForm,
    uploads,
    spec,
  };
})(window.TarkovApp);
