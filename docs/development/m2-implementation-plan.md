# M2 Catalog、Economy、Progression 实施计划

状态：实施中。M2-05 的 Catalog 搜索与全局 disable/enable 最小用例已接入 CLI；其余任务仍按本文推进。本文不是 M2 完成声明。

## 1. 目标与边界

M2 交付三个可复用数据域：

- **Catalog（目录）**：物品稳定 ID、名称、别名、类别、槽位和兼容关系；
- **Economy（经济）**：按 `pve`、`pvp`、`pvps` 隔离的报价、商人、易货、手续费证据和递归获得路线；
- **Progression（玩家进度）**：玩家等级、商人等级、任务状态和不可变资料版本。

“revision”是一次完整发布的 Catalog 版本；“generation”是某一游戏模式的一次 Economy 发布；“staging”是尚未对读者可见的临时数据。发布只切换一个 active 指针，读者因此只能看到旧版或完整新版，不能看到半成品。

M2 不实现配装求解、敏感性分析、三模式市场排名、WebUI、后台服务、自动刷新或旧 `output/` 导入。需求 2–4 在本阶段只作为数据合同消费者：M2 必须提供它们以后需要的稳定 ID、缺失值、模式隔离和确定性排序，不能提前复制其业务算法。

## 2. 不可违反的合同

1. 查询、`about`、`doctor`、`data reload`、`price route` 和 `price sell` 都不隐式联网；联网只发生在用户明确执行的 `data refresh ...`。
2. Catalog revision、三个 mode 的 Economy generation、Profile revision 分开标识。名称和 locale 不进入数值身份。
3. 缺失价格、缺失关系、循环、锁定和容量不足均不是零；不完整路线不能赢得最低完整成本。
4. 金额和数量使用受界整数；易货批次数为 `ceil(请求量 / 输出量)`，不能按小数批次摊薄。
5. 所有写命令按 maintenance → writer 顺序取锁，在短事务末尾原子发布；失败、取消或校验错误不移动 active 指针。
6. 每张表只有下文指定的唯一 writer。领域服务不能直接写别的领域表。
7. PVE、PVP、PVPS 的 staging、generation、缓存、资料和错误严格隔离；相同 item ID 只用于连接，不意味着可复用价格。
8. 旧资源导入继续遵守 R7-FR-004：同 ID 冲突、非整数、孤儿引用和路径逃逸整次阻塞，源文件永不修改或删除。

## 3. 真实旧资源的 4,067 个孤儿引用

M1 真实 dry-run 已确认缺失目标引用共 4,067 个：`allowedAmmo` 3,803、`allowedItems` 214、`conflictingItems` 49、`containsItems` 1。它们是来源数据缺口，不是“可忽略警告”。

M2 的处理规则如下：

- 保留 `catalog_orphan_reference` 阻塞结果，并输出按关系类型、来源 item、缺失目标 ID 排序的确定性摘要；摘要可截断显示，但 JSON 结果必须给出总数和可导出的完整诊断，不把缺失边写入数据库。
- 不增加 `--ignore-orphans`，不自动删除边，不生成占位 item，不从当前 active Catalog 偷补引用，也不在导入过程中联网补数。
- 真实旧目录在来源未修复时仍只能 dry-run，不能 `--apply`。这不阻塞独立的 `data refresh catalog` 从完整上游数据建立新 revision。
- 旧资源成功导入只有两条合法解锁路径：一是用户提供已补齐且重新 hash 的来源目录；二是先新增并批准“外部引用”版本化合同、决策记录和 fixture，再按新合同实施。后者是合同变更，不属于本计划默认实施。
- `config/optimizer_prices*.json` 和 `config/acquisition/**` 从 `deferred_to_m2` 进入实现前，必须先签署独立的版本化字段/优先级合同；其 item 引用仍必须存在于同次待发布 Catalog 或明确绑定的 active revision。否则整个相关导入阻塞。`output/**` 继续 ignored。

独立验收 oracle：对真实目录只读重跑，仍得到总数 4,067 和上述四类计数，数据库 hash、active revision 和源目录合并 hash 前后不变。任何数量变化都先作为来源变化调查，不能更新测试以迁就实现。

## 4. 依赖顺序

```text
字段清单与 fixture
    → schema migration
    → Catalog normalize/stage/publish
        → search + disable/enable
        → Economy normalize/stage/publish
            → Progression profiles
                → recursive routes + sell views
                    → M2 end-to-end acceptance
```

Catalog 是 Economy 的身份基础；Economy generation 必须绑定一个 Catalog revision。Progression 可以独立保存，但玩家口径的路线必须同时绑定 Profile revision。理论口径不把“没有资料”伪装成真实玩家状态，而应标 `availabilityBasis=theoretical`。

## 5. 原子任务

| ID | 可独立交付的任务 | 依赖 | 唯一 writer / 写入 | 命令与输出 | 独立 oracle |
|---|---|---|---|---|---|
| M2-00 | 签署 Catalog/Economy 上游字段清单、整数范围、必需资源集合及最小双语 fixture | M1 | 无，只新增测试证据 | 无用户命令 | [`m2-data-field-baseline.md`](m2-data-field-baseline.md)；golden `m2-catalog-economy-minimal`、`m2-route-boundaries`、`m2-publication-atomicity`、`m2-ingestion-validation`、`m2-route-selection`；商人/易货/Profile 详细 DTO 仍待补齐 |
| M2-01 | 新增可重复 migration；先备份，建立 M2 表、索引、外键和 active 唯一约束 | M2-00 | migration runner → schema | `db migrate/status` | 连跑两次版本只前进一次；中断不推进 head；`foreign_key_check` 为空 |
| M2-02 | Catalog DTO 与 normalizer：稳定 ID、至少一个展示名、别名多映射、类别/槽位/关系、确定性内容 hash | M2-00 | 无，纯函数 | 无 | 输入顺序/locale 改变不改 numeric content identity；同 ID 不同内容失败 |
| M2-03 | Catalog staging 校验：引用闭包、整数、重复、路径与必需资源；生成完整诊断 | M2-02 | 无，staging 尚非业务写入 | `data import-legacy` dry-run | 两合法 item 通过；一个孤儿使整批失败；错误排序与文件遍历顺序无关 |
| M2-04 | Catalog 原子发布器与显式上游刷新；相同内容刷新仍产生新的 revision identity | M2-01～03 | `CatalogRevisionPublisher` → `catalog_revisions/items/texts/aliases/categories/slots/relationships` | `data refresh catalog`；稳定 phase code：fetch、normalize、validate、publish | 发布前注入失败时 active/hash 不变；成功后旧 reader 只见旧版，新 reader 只见完整新版 |
| M2-05 | 搜索与全局禁用策略；FTS5 缺失时确定性降级并由 doctor 报告 backend | M2-04 | settings service → `platform_settings`；搜索只读 | `data search`、`data disable/enable`、`doctor` | 中英文名/别名命中相同 ID；歧义返回多项；禁用不可被消费者绕过；降级排序稳定 |
| M2-06 | Economy DTO/索引：quotes、traders、barters、tasks、fee evidence；明确 mode、source UTC 和 Catalog revision | M2-04 | 无，纯函数 | 无 | 同 ID 三个 mode 可有三个不同价格；跨 mode 引用或无 Catalog item 的报价失败 |
| M2-07 | 每 mode 独立 staging、校验和原子发布；Catalog 与 Economy 可来自同一 ingestion run，但分别发布 | M2-06 | `EconomyGenerationPublisher` → `economy_generations/quotes/barters/fees/price_history` | `data refresh economy --mode <pve|pvp|pvps>` | 一个 mode 失败不移动其 active，也不影响另外两个；相同内容重刷 generation 仍变化 |
| M2-08 | Profile DTO、命令和不可变 revision：等级、商人等级、未完成任务、跳蚤权限；按 mode 隔离 | M2-01 | profile service → `profile_profiles/revisions/trader_levels/task_states` | `profile list/show/set --mode ...` | 一次 set 产生新 revision；旧 revision 可读且不被改写；空资料明确为 unknown/theoretical |
| M2-09 | 路线标准化与完整性：跳蚤、商人现金、易货、循环、深度、缺价和稳定备选排序 | M2-04、06～08 | 无，领域纯计算 | `price route ITEM --quantity N --mode ...` | 现金/跳蚤取较低完整值；两层易货手算一致；循环有界；缺价不以 0 胜出 |
| M2-10 | 容量前沿与 mixed/trader/flea 策略；同一次请求共享 `buyLimit`，截断只能标 `not_proven` | M2-09 | 无，领域纯计算 | `price route` 的 source policy/availability 参数 | 两分支争用同一限额时总消费不超限；数量 10,000 有界；截断不声称不可行或最优 |
| M2-11 | 获得路线应用服务与有界内存缓存；key 含 schema、mode、Catalog revision、Economy generation、Profile revision、item、数量和策略 | M2-09～10 | 默认不持久化；若保留 `economy_routes`，仅 `EconomyRouteCacheRepository` 可写可重建记录 | human/JSON 来自同一结果并回显完整 ComputationContext | locale 改变只改展示；任一 identity 改变即 cache miss；旧冻结结果金额不变 |
| M2-12 | 出售净收入/利润视图，复用正式手续费公式和最高合法商人 RUB 回收，不预测成交量 | M2-11 | 无，领域纯计算 | `price sell ITEM --mode ...` | 对签署的小整数 fixture 独立手算 fee、net、profit、rate；缺 acquisition cost 时 profit 为 missing 而非 0 |
| M2-13 | M2 旧 price/acquisition 配置导入合同和实现；默认 dry-run、hash 幂等、全批回滚 | M2-04、07，且字段合同已批准 | 对应 Catalog/Economy publisher；`platform_import_*` 与业务发布同一最终事务 | `data import-legacy [--apply]`，报告 imported/deferred/ignored/blocked | 重复 apply 行数不变；冲突或孤儿零写入；真实 4,067 孤儿样本继续阻塞 |
| M2-14 | 端到端 CLI、并发、取消、脱敏与无隐式网络验收 | M2-04～13 | 无新增 writer | 上述全部命令、`data reload`、`doctor` | stdout/stderr/退出码合同；writer 竞争等待或 code 5；Ctrl+C 不发布；错误无绝对路径/堆栈 |

## 6. Schema writer 清单

| 表组 | 唯一 writer | 发布边界 |
|---|---|---|
| `catalog_revisions`, `catalog_*` | `CatalogRevisionPublisher` | 完整 staging 校验后，在一个短事务中插入发布记录并切 active |
| `economy_generations`, `economy_quotes/barters/fees/price_history` | `EconomyGenerationPublisher` | 每个 mode 单独事务、单独 active；绑定 Catalog revision |
| `economy_routes`（若启用） | `EconomyRouteCacheRepository` | 只保存可重建缓存；不能修改原始 quote/barter 证据 |
| `profile_profiles/revisions/trader_levels/task_states` | profile service | 每次 `profile set` 产生不可变 revision，再切该 profile/mode 的 active |
| `platform_settings` | settings service | `data disable/enable` 单条短事务；其他模块只读 |
| `platform_import_runs/files` | legacy import application handler | 与其 Catalog/Economy 发布同一最终事务；dry-run 零写入 |

任何 repository 之外的领域 SQL 都是发布阻塞问题。Migration runner 只负责 DDL，不拥有业务数据。

## 7. 必须签署的独立 oracle

1. **批次取整**：易货每批输出 2 件、需要 3 个输入，每个输入完整成本 10,000 RUB；请求 3 件需要 2 批，成本为 60,000 RUB，而不是 45,000。
2. **完整路线选择**：跳蚤 62,000、商人 65,000，mixed 选择 62,000 并保留商人备选；若跳蚤缺价则选商人，不创建 0 价路线。
3. **递归缺失与循环**：任一必需叶缺价使父易货 `complete=false`；A→B→A 有界终止且不参与最低完整成本。
4. **共享容量**：两个父分支共同需要限购 1 的同一输入时，联合计划最多消费 1；不能各自得到 1。
5. **模式隔离**：同 item 在 PVE/PVP/PVPS 分别为 100/200/300；任何单模式查询及 cache 都只能得到所选 mode 的值。
6. **资料隔离**：PVE 商人等级 3 与 PVP 等级 1 产生不同可用路线；理论口径可显示锁定路线，但玩家口径不能使用它。
7. **身份稳定**：同一数值数据改变 locale，结果 ID/hash 不变；相同内容显式刷新后 generation identity 改变。
8. **发布原子性**：在 validate、事务提交前和 active 切换前分别注入失败；旧 active 内容和 hash 均保持不变。
9. **旧资源阻塞**：真实旧目录仍报告 4,067 个孤儿且零写入；不得用 fixture 过滤或 expected-failure 隐藏。

## 8. 每个任务的完成门禁

每个原子任务必须同时满足：行为测试先有独立 expected；正常、缺失、边界、重复、乱序、Unicode、取消/失败路径均覆盖；Ruff、格式、mypy、pytest 通过；分支覆盖率不低于项目门槛；没有 legacy import/path 或 HTTP/GUI 依赖；相关 diff 无绝对路径、调试输出、skip/xfail 或放宽断言。写任务还必须有失败注入、重复执行和事务前后状态证据。

## 9. M2 总退出条件

M2 只有在以下条件全部满足后才可标完成：

- `data refresh catalog` 和三个 mode 的 `data refresh economy` 只能显式联网，并能原子发布、重复刷新及失败回滚；
- Catalog 引用闭包完整，Economy/Profile 三模式隔离，所有 active 身份可由 `doctor/status/reload` 观察；
- `profile show/set/list`、`data search/disable/enable`、`price route/sell` 的 human/JSON、stderr 和退出码满足 R7；
- 需求 1 的递归成本、循环、缺失值、玩家可用性、共享容量、稳定排序和利润 oracle 全部通过；
- 需求 2–4 所需字段可由公开 DTO 提供，但没有提前实现或复制后续里程碑算法；
- 并发 writer、读取旧 active、Ctrl+C 回滚、无隐式网络、错误脱敏和 clean-room 静态门禁通过；
- 真实旧资源的 4,067 个孤儿仍被明确阻塞，或已有单独批准的合同变更及对应 fixture；绝不能以静默放宽 R7-FR-004 换取绿色测试；
- `docs/development/implementation-status.md` 只在证据齐全后记录实际命令、测试数、覆盖率和已知限制。
