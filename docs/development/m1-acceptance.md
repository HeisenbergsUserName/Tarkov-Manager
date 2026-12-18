# M1 acceptance — CLI platform, SQLite and legacy import

状态：Complete（2026-09-21，本机 Windows/Python 3.12 验收）。

## Scope

M1 只验收 `projects/cli/` 的纯 CLI 外壳、应用路径、SQLite schema/migration、两级跨进程锁、备份与整库恢复、旧资源 dry-run/apply 导入。它不表示 M2–M7 的 Catalog 查询、Economy、Progression、Loadout、Market、Ritual 或 Scanner 已实现。

## Reproducible checks

在 `projects/cli/` 执行：

```text
.venv\Scripts\ruff.exe check src tests
.venv\Scripts\ruff.exe format --check src tests
.venv\Scripts\mypy.exe src
.venv\Scripts\pytest.exe -q
python.exe -m uv --cache-dir .uv-cache lock --check
```

2026-09-21 06:22 的 fresh 结果：

- Ruff check：PASS；
- Ruff format：PASS（15 files already formatted）；
- mypy strict：PASS（9 source files）；
- pytest：66 passed、1 skipped，branch coverage 95.37%；
- uv lock：PASS（16 packages，lock 无需更新）；
- design verifier：`PASS: links, 100 decisions, readiness, golden hashes, embedded Markdown`。

唯一 skip 是当前 Windows 账户没有创建符号链接的权限；路径逃逸逻辑仍由非符号链接单元测试和静态路径检查覆盖，未把该环境能力写成正式支持。

## Contract evidence

- clean-room：AST/import/path/lockfile 静态门禁拒绝对 `projects/legacy/src` 的依赖；新版没有 HTTP、WebUI、GUI、热键、捕获或后台常驻代码。
- CLI：`about`、`doctor`、`db init/status/migrate/backup/restore`、`data import-legacy/reload` 具有统一 human/JSON 投影；非法参数与应用错误只写 stderr，退出码 0/2/3/4/5/10 稳定。
- database：migration 幂等；旧 schema 升级前创建备份并保留最近 3 份；过新或不匹配 schema 失败关闭。
- locking：Windows 使用原生共享/排他 byte-range lock；所有 SQLite 会话遵守 maintenance → writer 顺序；跨进程多 reader 可共存，restore 遇活动 reader/writer 返回 `database_busy`/5。
- backup/restore：SQLite backup API、manifest/header/hash/integrity/FK/schema 校验、WAL checkpoint、sidecar 清理、原子替换、恢复前快照与 post-switch 自动回滚均有独立测试。
- import：最小夹具覆盖 dry-run 零写、apply、重复 apply 零新增、同 id 冲突全回滚、整数/引用/禁用项/路径校验、失败重导不改变既有 active revision/settings/import run。
- source safety：导入只读明确给出的 `items/**/*.json` 与可选 `config/disabled_items.json`；价格/acquisition 只报告 deferred，`output/**` 只报告 ignored，不修改或删除来源。

## Real legacy-resource dry-run

对 `projects/legacy/` 的 2,843 个白名单文件进行了真实 dry-run：

- 用时 2.857 秒，低于 30 秒目标；
- 未创建数据库，未写来源；
- 来源合并 SHA-256 前后均为 `9f3dd94c9074ddbe18fcb0293ac47f4996ebeea9bc7d98220bb2acfe15fb3d34`；
- dry-run 按 R7-FR-004 的“孤儿引用零容忍”规则返回 `catalog_orphan_reference`；
- 独立盘点为 4,067 个缺失目标引用：`allowedAmmo` 3,803、`allowedItems` 214、`conflictingItems` 49、`containsItems` 1。

这是冻结旧资源自身不完整形成的迁移数据缺口，不以静默忽略方式绕过。M1 的导入器和阻塞报告已完成；若未来要求这份真实资源成功 apply，必须先补齐/修复来源，或新增一项明确批准的外部引用语义决策及对应 fixture。

## Acceptance verdict

M1 PASS。其里程碑退出条件（新旧包零依赖、migration 可重复、错误码稳定、旧资源可只读 dry-run 并对不合法数据 fail-closed）均有可重复证据。上述真实数据缺口进入 M2 Catalog 数据准备，不改变 M1 的阻塞式导入合同。
