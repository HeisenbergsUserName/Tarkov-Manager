(function (App) {
  'use strict';
  const U = App.ui,
    S = App.schema,
    { e, card, link, state, note } = U;
  const tabs = { profiles: '玩家档案', refresh: '更新数据', db: '本地数据库', restore: '恢复与导入' };
  const descriptions = {
    profiles: '按游戏模式记录等级、商人进度和市场权限。在计算时按名称选择档案。',
    refresh: '首次使用先导入物品目录，再为各模式分别导入报价。不会自动联网。',
    db: '查看本机数据、检查运行环境或创建备份。',
    restore: '先检查文件和影响范围，确认后再应用更改。',
  };
  const names = {
    'db/status': '查看数据状态',
    'db/init': '创建本地数据库',
    'db/migrate': '更新数据库结构',
    'db/backup': '创建备份',
    'db/restore': '恢复备份',
    'data/import-legacy': '导入本机数据目录',
    'data/refresh/catalog': '更新物品目录',
    'data/refresh/economy': '更新当前模式的报价',
    'data/reload': '重读本地数据',
    'profile/set': '保存档案',
    'profile/show': '查看档案',
    'profile/list': '读取档案列表',
    doctor: '检查运行环境',
    about: '查看应用信息',
  };
  function render(root) {
    const tab = Object.hasOwn(tabs, state.params.tab) ? state.params.tab : 'profiles';
    const mode = state.mode;
    const simple = (cmd, body = '', button = names[cmd]) =>
      `<form class="form-stack data-form" data-command="${cmd}">${body}${S.submit(button)}</form>`;
    const upload = (cmd) =>
      simple(
        cmd,
        S.select('method', '数据来源', [
          ['file', '本地文件'],
          ['web', '通过网址更新'],
        ]) +
          `<div data-method="file">${S.control(cmd, 'input_file')}</div><div data-method="web" hidden>${S.control(cmd, 'source_url')}</div>`,
      );
    let left = '';
    if (tab === 'db') {
      left =
        ['db/status', 'db/init', 'db/migrate', 'data/reload', 'doctor', 'about']
          .map((cmd) => simple(cmd))
          .join('') +
        U.detail('备份数据库', simple('db/backup', S.input('output', '备份位置', 'text', '留空保存到默认目录')));
    } else if (tab === 'restore') {
      left =
        U.detail(
          '从备份恢复',
          simple(
            'db/restore',
            S.manualFile('backup', '备份文件') +
              S.group(
                'manifest',
                '备份校验文件（选择文件上传时需要）',
                '<input class="form-control" id="field-manifest" type="file" data-manifest accept=".json">',
              ),
            '预览恢复',
          ),
          true,
        ) +
        U.detail(
          '从本机旧资料目录导入',
          simple(
            'data/import-legacy',
            S.input('source', '数据所在文件夹', 'text', '粘贴本机文件夹路径', '', 'required'),
            '预览导入',
          ),
        );
    } else if (tab === 'refresh') {
      left =
        U.detail('第一步 · 物品目录', upload('data/refresh/catalog'), true) +
        U.detail('第二步 · ' + mode.toUpperCase() + ' 市场报价', upload('data/refresh/economy'), true);
    } else {
      const setup = 'profile/set',
        pool = U.profiles.filter((p) => p.mode === mode && p.active);
      left = simple(
        setup,
        S.select('active', '选择档案', [
          ['', '新建档案'],
          ...pool.map((p) => [p.id, p.name + ' · ' + p.level + ' 级']),
        ]) +
          S.input('name', '档案名称', 'text', '例如 主角色', '', 'required') +
          S.input('level', '玩家等级', 'number', '填写当前等级', '', 'min="1" required') +
          S.control(setup, 'flea_access') +
          S.input('edition', '游戏版本', 'text', '选填，例如 Standard') +
          S.control(setup, 'trader') +
          S.control(setup, 'incomplete_task'),
      );
    }
    root.innerHTML =
      U.title('数据与档案', descriptions[tab]) +
      U.tabs(tabs, tab) +
      `<div class="grid grid-workbench">${card(tabs[tab] + ' · ' + mode.toUpperCase(), `<div class="form-stack">${left}</div>`)}
 ${card(tab === 'profiles' ? '本机档案' : '操作结果', '<div id="data-output"></div>')}</div>`;
    U.bindTabs(root);
    const slot = root.querySelector('#data-output');
    let seq = 0;
    async function overview() {
      const ticket = ++seq;
      try {
        if (tab === 'profiles') {
          const data = await U.read('profile/list');
          if (ticket !== seq) return;
          slot.innerHTML = U.table(
            ['档案', '模式', '操作'],
            data.profiles
              .filter((p) => p.mode)
              .map((p) => [
                e(p.displayName),
                e(p.mode.toUpperCase()),
                p.mode === mode
                  ? `<button type="button" class="btn btn-sm btn-outline" data-edit="${e(p.profileId)}">查看与编辑</button>`
                  : '切换到该模式后编辑',
              ]),
            '还没有档案。填写名称和等级即可创建，也可以不设档案直接计算。',
          );
          slot.querySelectorAll('[data-edit]').forEach((b) => (b.onclick = () => loadProfile(b.dataset.edit)));
        } else {
          const data = await U.read('db/status');
          if (ticket !== seq) return;
          slot.innerHTML = summary(data, 'db/status') + U.tech(data);
        }
      } catch (err) {
        if (ticket === seq)
          slot.innerHTML = note(U.error(err), 'warn') + link('data', { tab: 'db' }, '查看本地数据库');
      }
    }
    function summary(r, cmd) {
      if (cmd === 'db/status')
        return r.exists
          ? U.stats([
              ['物品', U.num(r.activeItemCount)],
              ['档案', U.num(r.activeProfileRevisionCount)],
              ['数据库版本', e(r.schemaVersion)],
            ]) +
              U.table(
                ['游戏模式', '市场数据'],
                ['pve', 'pvp', 'pvps'].map((m) => [
                  m.toUpperCase(),
                  r.activeEconomyGenerations?.[m] ? '已就绪' : '未导入',
                ]),
              ) +
              (r.activeItemCount ? link('items', {}, '查询物品') : link('data', { tab: 'refresh' }, '导入目录'))
          : note('本地数据库尚未创建。请先点击「创建本地数据库」。', 'warn');
      if (cmd === 'profile/set' || cmd === 'profile/show')
        return (
          U.stats([
            ['档案名称', e(r.displayName)],
            ['等级', U.num(r.playerLevel)],
            ['跳蚤市场', r.fleaAccess ? '已解锁' : '未解锁'],
          ]) + link('loadouts', {}, '去配装')
        );
      if (cmd === 'about')
        return note(
          '本机版 · ' + (r.version || r.applicationVersion || 'Tarkov Optimizer') + ' · 默认使用离线数据',
        );
      if (cmd === 'doctor') return note(r.ok === false ? '发现异常，请展开技术详情检查。' : '环境检查已完成。');
      if (cmd === 'db/backup')
        return note('备份已创建。请将数据库文件及其校验文件保存在一起。' + (r.output || r.backup || r.path || ''));
      if (r.status === 'dry_run' || r.wouldWrite !== undefined)
        return note('检查完成，尚未写入。请核对文件和下方详情，再决定是否应用。', 'warn');
      return note(names[cmd] + '已完成。') + link('data', { tab: 'db' }, '查看数据状态');
    }
    const setup = root.querySelector('form[data-command="profile/set"]');
    const at = (k) => setup.querySelector('[data-field="' + k + '"]');
    async function loadProfile(id) {
      if (!id) {
        render(root);
        return;
      }
      const ticket = ++seq;
      at('active').value = id;
      setup.querySelector('[type=submit]').disabled = true;
      try {
        const item = await U.read('profile/show', { profile_id: id, mode });
        if (ticket !== seq) return;
        at('name').value = item.displayName;
        at('level').value = item.playerLevel;
        at('edition').value = item.edition || '';
        at('flea_access').checked = item.fleaAccess;
        setup
          .querySelectorAll('[data-pair]')
          .forEach((el) => (el.value = item.traderLevels?.[el.dataset.key] ?? ''));
        const pick = setup.querySelector('[data-picker=incomplete_task]');
        pick.resetSelection();
        for (const task of item.incompleteTaskIds || []) {
          const row = U.tasks.find((t) => t.id === task && t.mode === mode);
          pick.use({
            id: task,
            name: row ? row.items.map((x) => U.name(x, true)).join('、') : '已记录的解锁条件',
          });
        }
        slot.innerHTML = summary(item, 'profile/show') + U.tech(item);
      } catch (err) {
        slot.innerHTML = note(U.error(err), 'danger');
        at('active').value = '';
      } finally {
        if (ticket === seq) setup.querySelector('[type=submit]').disabled = false;
      }
    }
    if (setup) at('active').onchange = () => loadProfile(at('active').value);
    for (const form of root.querySelectorAll('form')) {
      const cmd = form.dataset.command;
      // Scope repeated labels to the correct form when two imports share a field.
      if (tab === 'refresh')
        for (const label of form.querySelectorAll('label[for]')) {
          const input = form.querySelector('#' + CSS.escape(label.htmlFor));
          if (input) {
            input.id = cmd.replaceAll('/', '-') + '-' + input.id;
            label.htmlFor = input.id;
          }
        }
      S.bind(form);
      const method = form.querySelector('[data-field=method]');
      if (method)
        method.onchange = () =>
          form.querySelectorAll('[data-method]').forEach((el) => {
            el.hidden = el.dataset.method !== method.value;
            el.querySelectorAll('input').forEach((i) => (i.disabled = el.hidden));
          });
      let preview = false,
        revision = 0;
      const invalidate = () => {
        preview = false;
        form.querySelector('[data-apply]')?.remove();
      };
      form.addEventListener('input', () => {
        revision++;
        invalidate();
      });
      const execute = async (args, apply = false) => {
        const previewable = ['db/restore', 'data/import-legacy'].includes(cmd);
        if (cmd === 'profile/set') {
          args.profile_id = at('active').value || crypto.randomUUID();
          if (at('active').value && !confirm('保存对当前档案的修改？')) return;
        }
        if (cmd === 'db/restore' && !args.backup && !form.querySelector('[data-upload]').files.length)
          throw Error('请选择备份文件。');
        if (
          method &&
          !args.source_url &&
          !args.input_file &&
          !(method.value === 'file' && form.querySelector('[data-upload]').files.length)
        )
          throw Error('请选择文件或填写网址。');
        if (method && !confirm((args.source_url ? '将联网下载并' : '将从本机文件') + '更新数据，确定继续？'))
          return;
        if (apply) {
          if (!preview || !confirm('已预览。确认将这些更改写入当前数据库？')) return;
          args.apply = true;
        }
        const version = revision;
        invalidate();
        await S.uploads(form, args);
        const ticket = ++seq;
        const job = await U.run('data:' + cmd, cmd, args, (job) => {
          if (!slot.isConnected || ticket !== seq) return;
          slot.innerHTML =
            U.status(job) +
            (job.result ? (apply ? note('更改已写入。') : summary(job.result, cmd)) + U.tech(job.result) : '');
        });
        if (!job?.result) return;
        if (previewable && !apply) {
          if (version !== revision) return;
          preview = true;
          const b = document.createElement('button');
          b.type = 'button';
          b.className = 'btn btn-outline';
          b.dataset.apply = '';
          b.textContent = '确认并应用';
          b.onclick = () => execute(S.collect(form), true).catch((err) => App.store.toast(U.error(err), 'err'));
          form.appendChild(b);
        } else if (!['doctor', 'about', 'db/status', 'db/backup'].includes(cmd)) {
          await U.load();
          U.refreshStatus();
          if (cmd === 'profile/set' && slot.isConnected) {
            render(root);
            App.store.toast('档案已保存', 'ok');
          }
        }
      };
      S.submitForm(form, (args) => execute(args));
    }
    overview();
  }
  App.views.data = { title: '数据与档案', render, onEnter: render };
})(window.TarkovApp);
