# SQLite table ownership and transaction map

状态：CLI v1 实施合同。数据库默认路径为 `projects/cli/var/tarkov_optimizer.db`。

这里的“writer”是唯一允许创建、修改或删除该组业务记录的应用用例，不是指某个常驻进程。CLI v1 没有主服务；所有写用例先取得数据库同目录的跨进程排他锁，再进入短事务。migration runner 是唯一可以改 schema 的特殊 writer。

## 命名与共同规则

- 表名必须带所属模块前缀；禁止无归属的 `items`、`settings`、`results` 等泛名。
- 外键只引用稳定 ID 或不可变 revision/generation；不得把本地化名称当连接键。
- active revision/generation 只在完整 staging 校验通过后的最后一个短事务中切换。
- SQLite 使用 foreign keys、WAL 和 `busy_timeout=5000`。读取者只能看到已发布版本。
- 所有打开 SQLite 的命令在连接生命周期持有共享 maintenance 锁；restore 必须取得独占 maintenance 锁。活动读者/写者使独占锁在 5 秒内不可用时，返回 `database_busy` 与退出码 5。
- migration、导入、刷新、资料修改、纠正记录和结果保存还共用同一个 writer 锁；锁顺序固定为 maintenance → writer。restore 在独占 maintenance 锁内执行，不与普通 writer 并行。
- 领域 writer 不得执行 schema DDL；外部工具、旧版和未来桌面组件不得直接写库。

## 逐表归属

| 表或表组 | 唯一 writer / 应用命令 | 允许读取者 | 事务与发布边界 |
|---|---|---|---|
| `platform_schema_migrations` | migration runner；`db migrate` | `db status`、`doctor` | 每个 migration 单独事务；失败不推进 head |
| `platform_import_runs`, `platform_import_files` | `data import-legacy --apply` | `data import-legacy`、`doctor` | 与对应 catalog revision 的发布记录同一最终事务 |
| `platform_settings` | settings service；`data disable/enable` 及未来显式设置命令 | 所有 application handlers | 单条设置更新一个事务；全局禁用项只有此处可写 |
| `platform_results`, `platform_artifacts` | ResultRepository facade；产生结果的显式 `--save`/`--save-key`/sensitivity save 选项；`result export` 只写文件 | 各领域查询、`result show/list/export` | 领域结果与统一索引同事务发布；结果不可变；重价/替换写新行并记录 parent id；没有接受任意 payload 的独立 `result save` |
| `catalog_revisions` | CatalogRevisionPublisher；`data import-legacy --apply` / `data refresh catalog` | 全部领域模块 | staging 完整后原子切换 active revision |
| `catalog_items`, `catalog_texts`, `catalog_aliases` | CatalogRevisionPublisher | Economy、Loadout、Market、Scanner、Ritual、CLI presentation | 绑定 revision；名称不进入数值身份 |
| `catalog_categories`, `catalog_slots`, `catalog_relationships` | CatalogRevisionPublisher | Loadout、Scanner、Economy | 缺引用时整次 revision 不发布 |
| `catalog_item_attributes`, `catalog_item_types` | CatalogRevisionPublisher | Loadout、Scanner、Economy | 绑定 revision；完整性 capability 与规范内容 hash 随 revision 发布 |
| `catalog_presets`, `catalog_preset_contents` | CatalogRevisionPublisher | Loadout | 绑定 revision；每个 base item 最多一个 default preset；数量、类型和 preset 身份进入规范 hash |
| `catalog_head_taxonomies`, `catalog_head_taxonomy_roles` | CatalogRevisionPublisher | Loadout head provider | 绑定 revision；taxonomy、角色全集、内容 hash 与 complete capability 一起发布；不完整或 hash/context 不一致时失败关闭 |
| `economy_generations` | EconomyGenerationPublisher；`data refresh economy` | Economy、Loadout、Market、Ritual | 每个 mode 独立 staging 和 active 指针 |
| `economy_quotes`, `economy_barters`, `economy_fees`, `economy_price_history` | EconomyGenerationPublisher；`data refresh economy` | Economy、Loadout、Market、Ritual | 原始证据绑定 mode + generation；消费者不能改写 |
| `economy_routes` | EconomyRouteCacheRepository；只由 Economy route application use case 调用 | Loadout、Market、Ritual | 只保存可重建的版本化派生结果；键包含完整 context 与策略；不能改变原始证据 |
| `profile_profiles`, `profile_revisions`, `profile_trader_levels`, `profile_task_states` | profile service；`profile set` | Economy、Loadout、Market、Ritual | 一次资料修改产生新 immutable revision；Data Hub 不能代写 |
| `loadout_plans`, `loadout_results`, `loadout_procurement_batches`, `loadout_result_nodes`, `loadout_result_seals`, `loadout_sensitivity_runs`, `loadout_sensitivity_points`, `loadout_sensitivity_seals` | Loadout repository/application handlers | Market、result service | 已发布结果不可改；领域结果与 `platform_results` 同事务发布；partial 必须带原因与 optimality |
| `loadout_delivery_receipts`, `loadout_delivery_exports` | Loadout delivery adapter | Loadout application handlers、result service | save/export effect fingerprint 与 receipt 同事务封存；同 idempotency key 只允许完全相同重放，失败不得留下假 receipt |
| `market_analyses`, `market_filter_presets`, `market_history_aggregates` | Market application handlers | result service、Market 查询 | 每次分析只绑定当前模式的一份 generation |
| `scanner_resource_versions`, `scanner_corrections`, `scanner_diagnostics` | Scanner resource/correction handlers | Scanner、doctor | 原始图片默认不入库；纠正绑定资源版本和 item id |
| `ritual_rulesets`, `ritual_recipes`, `ritual_plans`, `ritual_active`, `ritual_rewards` | Ritual application handlers | Ritual、result service | 每 mode 最多一个 active；历史保存开始时估值与完成时奖励证据 |

## 跨模块写入流程

跨模块用例不能让一个模块直接写另一个模块的表。例如 `scan image` 先由 Scanner 只读产生候选 item id，再由 Catalog/Economy 查询投影成情报；Scanner 只写自己的纠正或诊断元数据。仪式优化只读取 Economy 成本，不把仪式特有排名写入 Economy。

一个命令确需保存领域结果和通用 artifact 时，由 application handler 先得到完整领域结果，再在同一锁持有期内调用各自 repository；任一步失败则整体回滚。不得以数据库触发器隐藏跨模块业务规则。

当前 migration head 为 schema v16：v13 落地 preset/type，v14 落地签署 head taxonomy，v15 增加 save 幂等绑定，v16 封存 delivery receipt/effect 与不可变触发器。T23 未引入新的 schema 版本；v1～v15 每个受支持起点到 v16 的升级、下一 migration 失败回滚、重复初始化、备份/恢复与不可变约束均由当前测试套件覆盖。M3 已通过独立终审并 Complete，证据见 `docs/development/m3-acceptance.md`。

## M1 验收

1. schema 中每张表都能在本文件找到唯一 writer；
2. 两个进程同时运行写命令时，第二个等待后成功或稳定返回 `database_busy`；
3. 强制终止 migration/import 后，migration head 与 active revision 都保持旧值；
4. 只读命令在另一个进程 staging 时仍只看到旧 active revision；
5. restore 遇到活动读者时不替换文件并稳定返回 `database_busy`；
6. 源码静态检查中不存在绕过 repository 的跨模块 SQL。
