# 需求7：CLI 平台、共享数据和旧资源导入

## Status and scope

- `legacy_status`：旧版具备部分 CLI、数据刷新、设置、结果与 WebUI 协调能力。
- `cli_status`：Implemented（M1；验收证据见 [`m1-acceptance.md`](../../development/m1-acceptance.md)）。
- 本合同只描述纯 CLI、SQLite、Catalog 导入与显式刷新，不保留 HTTP、WebState、后台 token 或自动写输出。

## Command and output contract

### R7-FR-001 process and output

`tarkov about`、`doctor`、`db *` 和 `data *` 都是短生命周期前台命令。人类结果写 stdout，警告/错误写 stderr，`--format json` 使用同一 application result。全局 `--mode pve|pvp|pvps` 为需要 mode 的命令提供默认值，命令局部值与其冲突时失败；全局 `--locale en|zh-CN` 选择人类标签和错误文案。退出码固定为：0 成功、2 参数/校验、3 数据不可用、4 外部服务、5 并发/资源冲突、10 内部错误。

### R7-FR-002 contexts

数值计算使用 `ComputationContext(mode, catalog_revision, economy_generation, profile_revision, rules_version, parameters)`；locale 与终端格式只属于 `PresentationContext`。改变 locale 不得改变稳定 ID、数值、排序或结果 hash。

### R7-FR-003 database lifecycle

`db init/status/migrate` 遵守 [`database-ownership.md`](../../architecture/database-ownership.md)。schema 变化前备份并保留最近 3 份。migration 重复执行无变化，中断不推进 head，数据库过新时失败关闭。

所有打开 SQLite 的 CLI 进程在连接生命周期持有共享 maintenance lock。普通写命令在其内部再取得 writer lock；固定顺序是 maintenance → writer。`db restore` 必须在打开/替换主库前取得独占 maintenance lock，确保所有遵守协议的读写连接均已关闭；5 秒内仍有活动 reader/writer 时返回 `database_busy` 与退出码 5，不终止对方，也不触碰主库或 sidecar。

`db backup [--output <file>]` 必须取得共享 maintenance lock 和 writer lock，用 SQLite backup API 生成单文件 `.sqlite3` 快照到同目录临时文件；运行 `PRAGMA integrity_check` 和 `PRAGMA foreign_key_check` 后计算 SHA-256，最后原子改名。伴随的 JSON manifest 保存 schema version、application version、UTC、数据库 SHA-256 和源数据库稳定标识；目标存在时不覆盖。

`db restore <backup.sqlite3> --apply` 默认先 dry-run，并严格执行：

1. 取得独占 maintenance lock；这一步同时排除活动 reader 和 writer；
2. 核对 manifest SHA-256、SQLite header、`integrity_check=ok` 与空的 `foreign_key_check`；
3. 通过 SQLite backup API 生成当前库的恢复前快照并校验；该快照不得因保留上限立即删除；
4. 只接受 `minimum_supported_schema <= backup_schema <= current_schema`；用 SQLite backup API 把源备份复制到同目录独立临时数据库，低于 current 时只在该临时库迁移，高于 current 时失败关闭；
5. 对临时库执行完整校验；随后对当前库执行 `PRAGMA wal_checkpoint(TRUNCATE)`，关闭 restore 自身全部 SQLite 连接，并确认独占 maintenance lock 仍持有；
6. 在所有连接已关闭且 checkpoint 成功后，删除当前主库对应的旧 `-wal`/`-shm` sidecar；任何 sidecar 无法处理时停止，主库不变；
7. 用 `os.replace` 等同文件系统原子替换主库，确认不存在来自旧主库的 sidecar，再打开新库、设置 WAL、运行 integrity/foreign-key/schema 检查；
8. 原子替换前任何失败都保留当前数据库不变；替换后校验失败则关闭连接、清除失败库 sidecar，并用恢复前快照经过同样的临时复制/校验/原子替换流程自动换回。失败库改名保留用于脱敏诊断，不与主库共用 sidecar。

CLI v1 只支持整库恢复，不支持按域覆盖。源备份、当前数据库与失败副本都不会被隐式删除。

### R7-FR-004 legacy import

`data import-legacy <directory>` 默认 dry-run；只有 `--apply` 写库。M1 白名单只有 `items/**/*.json` 和可选 `config/disabled_items.json`。文件 hash 相同重复导入不新增业务行；相同 item id 内容冲突、非整数数值、孤儿引用或路径逃逸整次阻塞。价格/acquisition 配置标 `deferred_to_m2`，`output/**` 标 `ignored`，源文件永不修改或删除。

### R7-FR-005 refresh and reload

`data refresh catalog` 与 `data refresh economy --mode ...` 是不同的显式命令；每次必须二选一提供本地 `--input` 或无凭据的 HTTPS `--source-url`。只有后者显式联网，并拒绝 HTTP、重定向、超限响应与非 UTF-8 JSON；打开 CLI、查询和本地输入均不联网。两种输入复用相同的 normalize/validate/atomic publish 边界，每个 mode 分开 staging、校验和发布。`data reload` 只让当前进程重新打开已发布 revision/generation，不联网、不创建新 generation。

### R7-FR-006 settings, export and progress

禁用项只有 `platform_settings` 一个写入源。GunBuild 在计算完成后使用 `loadout save`、`loadout export` 处理带摘要的计算结果，保存前复验冻结上下文、完整结构、采购路线、价格与容量。导出可独立执行。市场分析保留生产命令的显式保存选项。不存在通用 `result save`。`result export --export-format json|markdown` 仍用于导出已保存结果。目标存在时不覆盖。长命令输出稳定 phase code；Ctrl+C 回滚未提交事务且不留下部分导出文件。只有声明 `supports_partial=true` 的敏感性或批量分析可发布 partial；其余取消不保存业务结果。

## Independent acceptance oracle

手工建立最小目录：两个合法 item、一个中英文名称、一个禁用项、一个重复 hash、一个同 id 冲突、一个孤儿关系和一个 `../` 路径尝试。断言 dry-run 零写入、apply 行数、重复 apply 行数不变、冲突全回滚、locale hash 不变、两个并发 writer 中一个等待或返回 `database_busy`。

恢复测试至少覆盖：

1. 当前库存在已提交但未 checkpoint 的 WAL 内容，恢复后只能看到备份内容且无旧 sidecar 污染；
2. 另一个 CLI 持有只读连接时 restore 在 5 秒后返回 `database_busy`，主库 hash 不变；
3. 在 checkpoint/原子替换前模拟中断，当前库与其已提交 WAL 数据仍完整；
4. 原子替换后故意让启动校验失败，自动换回恢复前快照，最终 integrity/foreign-key/schema 检查通过。
