# Agent handoff — 2026-09-28

更新时间：2026-09-28 13:21:52 +08:00
工作区：`.`
当前产品形态：Windows 本机、Python 3.12、纯 CLI、单一 SQLite 数据库
整体状态：M0～M2 已完成；M3 正在实施；M4～M7 尚未开始
当前 Goal 状态：`blocked`，原因是用户指定的 06:35 截止时间已经过去。此次工作只整理交接文档，不代表已经获得恢复开发的授权。

本文是交接快照，不取代需求与决策文件。若本文和当前代码、测试或正式合同冲突：

1. 用户最新明确指令优先；
2. `docs/requirements/` 与 `docs/decisions/selected-decisions.md` 决定目标行为；
3. 当前源码、数据库 migration 和实时测试决定“现在实际实现了什么”；
4. 旧进度报告和历史测试数字只能作为当时证据，不能证明当前状态。

后续多 Agent + Git worktree 的波次、文件所有权、任务书和启动 Prompt 已整理到 [`parallel/README.md`](parallel/README.md)。在当前未跟踪目录进入 Git 基线前，必须先完成其中的 T00，不能直接从旧 `HEAD` 建立功能 worktree。

## 1. 接手前必须遵守的边界

### 1.1 Clean-room 红线

- `projects/legacy/` 是冻结证据项目。禁止读取、复制、改写或移植 `projects/legacy/src/`、`projects/legacy/tests/` 的实现。
- 新 CLI 只能依据正式需求、已选决定、独立手算 golden、公开数据合同和自行编写的测试实现。
- `projects/cli/` 不得依赖、导入、链接或运行时回退到 legacy 源码。
- legacy 的 `items/`、`config/`、`output/` 只能作为显式迁移输入，不能成为新项目运行目录。
- 不得把旧 WebUI、HTTP route、WebState、后台 job/token、全局热键、屏幕捕获或覆盖层移入 CLI v1。
- RatScanner 与 Cultist Circle 只允许借鉴用户功能和运行逻辑，不得复制代码、模型、资源或内部对象结构。

完整规则见：

- [`AGENTS.md`](../../AGENTS.md)
- [`clean-room-policy.md`](clean-room-policy.md)
- [`cli-clean-room-design.md`](../architecture/cli-clean-room-design.md)

### 1.2 工作与验收边界

- 所有操作必须在后台执行，不抢占前台窗口，不模拟鼠标或键盘。
- 首版只以本机 Windows、Python 3.12 和用户本机环境验收；不得把未测试平台写成已支持。
- HTML 设计报告只按用户本机 2560×1440 环境验收，不需要同时做手机端或通用响应式验收。
- 从 `projects/cli/` 运行 CLI 项目的检查；从仓库根目录运行设计文档验证器。
- 不要删除、移动或重置现有文件。当前大量 Git 删除/新增是已执行的项目拆分，不是需要“清理”的垃圾。
- 在用户明确解除 06:35 截止限制并恢复 Goal 前，只能执行用户另外明确要求的范围。

## 2. 仓库结构与权威文件

```text
Tarkov/
├─ AGENTS.md
├─ Readme.md
├─ docs/
│  ├─ architecture/       产品、CLI 和数据库架构
│  ├─ decisions/          100 项议题、已选方案和 HTML 审阅报告
│  ├─ requirements/       需求 1～9 与详细设计
│  ├─ migration/          目录拆分与旧功能 parity 清单
│  └─ development/        里程碑计划、验收、golden、验证器和本交接文档
├─ projects/
│  ├─ legacy/             冻结旧项目，不得作为新实现来源
│  └─ cli/                clean-room 纯 CLI 新项目
└─ references/external/   外部行为研究资料；不进入产品依赖
```

目录拆分和资源归属见 [`repository-layout.md`](../migration/repository-layout.md)。旧项目的源码、测试、资源和运行数据在拆分时未删除；任何后续退役或删除仍需用户单独授权。

### 2.1 设计与需求入口

| 文件 | 用途 |
|---|---|
| [`product-requirements-and-modular-design.md`](../architecture/product-requirements-and-modular-design.md) | 产品总需求、As-Is 问题、五个功能模块、统一数据库、M0～M7 路线和完成定义 |
| [`product-requirements-and-modular-design-report.html`](../architecture/product-requirements-and-modular-design-report.html) | 方便用户审阅的 HTML 设计报告 |
| [`cli-clean-room-design.md`](../architecture/cli-clean-room-design.md) | CLI v1 分层、命令面、SQLite 边界、导入规则和发布门禁 |
| [`database-ownership.md`](../architecture/database-ownership.md) | 数据表的唯一 writer、读取者和事务边界 |
| [`selected-decisions.md`](../decisions/selected-decisions.md) | 100 项议题的默认已选方案，是实现合同 |
| [`modular-refactor-decision-agenda-report.html`](../decisions/modular-refactor-decision-agenda-report.html) | 面向用户、带说明和批注框的议题报告 |
| [`decision-readiness.md`](../decisions/decision-readiness.md) | 决策关闭状态和剩余参数空白 |
| [`legacy-feature-parity.md`](../migration/legacy-feature-parity.md) | 旧业务能力到新 CLI 的逐项映射；M7 完成前不得漏项 |
| [`contracts/README.md`](../requirements/contracts/README.md) | 需求合同索引与共享规则 |
| `requirement-01`～`requirement-09` | 递归经济、增量预设、敏感性、三模式市场、Scanner、Ritual、CLI 平台、Loadout、Market 补充合同 |

### 2.2 需求与里程碑对应关系

| 里程碑 | 主要合同 | 功能范围 |
|---|---|---|
| M0 | 全部设计输入 | 需求冻结、目录拆分、decisions、golden 基线、clean-room 门禁 |
| M1 | R7 | CLI 外壳、路径、SQLite、锁、备份恢复、旧资源导入 |
| M2 | R1 + R7 | Catalog、三模式 Economy、Profile/Progression、递归获得成本和出售收益 |
| M3 | R2 + R3 + R8 | Loadout、defaultPreset 增量、敏感性、替代、重价、头部兼容、结果生命周期 |
| M4 | R4 + R9 | Market Radar、三模式比较、差价速查 |
| M5 | R6 | Cultist Ritual Planner CLI |
| M6 | R5 | 本地图片物品识别 CLI |
| M7 | 全部 | parity 收口、全量回归、打包和 legacy 退役评估 |

## 3. 总体模块化设计

所有用户模块共同依赖一个 SQLite 数据库和稳定的 `DataContext`/`ComputationContext`，但各自拥有互不重叠的业务表和唯一 writer。

```text
CLI adapters
  → application use cases
    → domain services / solver ports
      → read-only Catalog / Economy / Profile projections
      → module-owned repositories
        → one SQLite database
```

### 3.1 共享平台

职责：CLI 进程边界、错误码、路径、锁、migration、备份恢复、统一结果索引和显式文件导出。

主要源码：

- `cli.py`、`errors.py`、`paths.py`
- `locking.py`、`database.py`、`migrations.py`
- `result_repository.py`、`result_service.py`、`result_export.py`

关键规则：

- stdout 只写成功结果；stderr 写错误；稳定退出码为 0/2/3/4/5/10。
- 普通查询不联网、不隐式写库。
- 所有写命令遵循 maintenance lock → writer lock → 短事务。
- 保存结果不可变；重价或派生必须产生新结果并记录 `parentResultId`。
- 导出必须显式指定文件，原子完成且不静默覆盖已有文件。

### 3.2 Data Hub / Catalog / Economy / Profile

职责：发布和读取稳定物品事实、关系、三模式经济证据、获得路线及玩家进度；不负责 Loadout、Market、Scanner 或 Ritual 的特有排名。

主要源码：

- Catalog：`catalog.py`、`catalog_publisher.py`、`settings.py`
- Economy：`economy.py`、`economy_repository.py`、`economy_publisher.py`、`economy_evidence.py`、`economy_cache.py`、`economy_sell.py`、`acquisition_pricing.py`
- Profile：`profiles.py`
- 迁移输入：`importer.py`、`legacy_economy_import.py`

必须保持：PVE/PVP/PVPS 隔离；缺价不补 0；locale 不进入数值身份；全局禁用项只有 `platform_settings` 是权威写入源；发布失败不能移动 active 指针。

### 3.3 Loadout Workbench

职责：武器配装、官方默认预设增量改装、采购/回收、敏感性、替代件、固定树重验和独立头部兼容。头部装备与武器配装属于同一模块但不是同一求解聚合。

当前源码已经按领域职责拆开：

| 区域 | 文件 |
|---|---|
| Catalog/Economy 快照投影 | `loadout_catalog_repository.py`、`loadout_economy.py`、`loadout_snapshot.py` |
| 树、身份和验证 | `loadout_tree.py`、`loadout_validation.py` |
| defaultPreset | `loadout_preset.py`、`loadout_preset_repository.py` |
| 小图求解 oracle | `loadout_solver.py`、`loadout_incremental_solver.py` |
| 增量成本与工作步骤 | `loadout_incremental.py`、`loadout_operations.py` |
| 采购和完整重验 | `loadout_procurement.py`、`loadout_revalidation.py` |
| 替代、头部与执行控制 | `loadout_substitute.py`、`loadout_head.py`、`loadout_execution.py` |
| 敏感性 | `loadout_sensitivity.py`、`loadout_sensitivity_runner.py` |
| 生命周期和持久化 | `loadout_lifecycle.py`、`loadout_repository.py` |

当前缺少的是把这些领域能力串成正式 CLI 用例的 application orchestration，以及适合真实 Catalog 的 production solver adapter。

### 3.4 尚未开始的独立用户模块

- Market Intelligence（M4）：只读取 Catalog/Economy/Loadout，不重复实现获得成本或配装求解。
- Cultist Ritual Planner（M5）：只读取 Catalog/Economy，自有版本化规则、计划、活动和历史表。
- Item Scanner（M6）：CLI v1 只处理用户明确给出的本地图片；默认不保存原图；实时捕获、热键和覆盖层属于未来桌面组件。

## 4. 当前实际可用的 CLI 命令

以下列表来自当前 `projects/cli/src/tarkov_optimizer_cli/cli.py`，比 `projects/cli/README.md` 中的旧列表更新：

```text
tarkov about
tarkov doctor

tarkov db init
tarkov db migrate
tarkov db status
tarkov db backup [--output FILE]
tarkov db restore BACKUP [--apply]

tarkov data import-legacy DIRECTORY [--apply]
tarkov data search QUERY [--locale LOCALE] [--limit N]
tarkov data disable ITEM_ID
tarkov data enable ITEM_ID
tarkov data refresh catalog --input FILE
tarkov data refresh economy --mode pve|pvp|pvps --input FILE
tarkov data reload

tarkov profile list
tarkov profile show PROFILE_ID --mode pve|pvp|pvps
tarkov profile set PROFILE_ID ...

tarkov price route ITEM_ID --mode pve|pvp|pvps ...
tarkov price sell ITEM_ID --mode pve|pvp|pvps ...

tarkov result list [--module MODULE] [--limit N]
tarkov result show RESULT_ID
tarkov result export RESULT_ID --export-format json|markdown --output FILE
```

全局参数：

```text
--format human|json
--db FILE
```

注意：

- `result export --export-format` 是文件格式；全局 `--format` 是终端输出格式，两者不能混为一谈。
- `result list/show/export` 已接通不可变 Loadout/敏感性结果的读取与导出，但当前还没有 production `loadout` 命令产生这些结果。
- `result save` 尚未实现；不能为了补命令而制造跨进程“当前结果”状态。
- `loadout optimize/preset/reprice/substitute/sensitivity/head` 全部尚未注册到 CLI。
- `market`、`ritual`、`scan` 尚无 CLI 入口。

## 5. 已完成的里程碑

### 5.1 M0 — Complete

已完成：目录和资源拆分、需求/决策冻结、clean-room 规则、独立 golden、旧版黑盒基线、设计验证器与独立审查。

证据：[`m0-acceptance.md`](m0-acceptance.md)。冻结 legacy 在移动后通过过 434 项历史测试；这只证明移动完整性，不是新 CLI 的验收结果。

### 5.2 M1 — Complete

已完成：

- CLI 进程边界、人类/JSON 输出和稳定错误码；
- 应用路径和独立 `projects/cli/var/`；
- SQLite migration、WAL、foreign keys、busy timeout；
- Windows 跨进程 maintenance/writer 两级锁；
- 迁移前备份、manifest/hash/integrity/FK 校验、WAL-safe 整库恢复和失败回滚；
- legacy 资源显式 dry-run/apply、hash 幂等、来源只读和事务回滚。

历史验收：66 passed、1 个环境 skip、branch coverage 95.37%。证据见 [`m1-acceptance.md`](m1-acceptance.md)。

真实 legacy dry-run 的重要结论：2,843 个白名单文件未被修改，但因 4,067 个孤儿引用正确地 fail closed。不要增加 ignore-orphan、占位物品、静默删边或隐式联网修复来绕过此问题。

### 5.3 M2 — Complete

已完成：

- Catalog revision 的签署输入、严格规范化、关系闭包和原子发布；
- 搜索、FTS 不可用时稳定降级、全局 disable/enable；
- PVE/PVP/PVPS 独立 Economy generation；
- 跳蚤、现金商人、易货、批次、循环、缺价、共享容量和玩家可用性；
- `smart/composite/avg24h/last_low` 价格策略；
- fee、history、trader sell evidence 和出售收益；
- mode 隔离且不可变的 Profile revision；
- 旧 Economy 输入的版本化只读 preflight 与原子导入边界。

历史验收：425 passed、0 skipped、branch coverage 95.89%，独立复审 Approve。证据见 [`m2-acceptance.md`](m2-acceptance.md)。

真实旧 Economy 资源仍因 Catalog 引用不完整而保持阻塞；这是正确的 fail-closed 行为。

## 6. M3 已经实现的内容

M3 仍是 `In progress`，但领域基础已经较多。当前 SQLite `SCHEMA_VERSION = 13`。

### 6.1 数据库与不可变结果

- `loadout_plans`、`loadout_results`、采购批次、实例节点、敏感性 run/point。
- 结果 seal、不可变触发器、父结果/plan/profile/mode/context 范围保护。
- `platform_results` 统一索引由 `ResultRepository` 作为唯一 writer；领域结果与索引同事务发布。
- `LoadoutResultRepository.result_identity()` 与 `sensitivity_identity()` 公开规范身份，避免 application 层复制私有 hash 算法。
- `ResultQueryService` 对索引和领域结果执行路由、schema、父结果及身份一致性检查。
- JSON/Markdown 导出从同一个冻结 `ResultView` 产生，写临时文件、fsync、原子创建目标且不覆盖。

### 6.2 树、验证和经济投影

- 稳定安装路径、实例 ID、solution ID、属性整数缩放和溢出保护。
- allowed/excluded、required slot、item/category/slot conflicts、全局禁用和最终 item 唯一性。
- `FrozenLoadoutSnapshotGateway` 在同一 `ComputationContext` 中绑定 active Catalog、Economy、证据和 Loadout 投影，并按 HEAD/OPTIMIZATION capability 失败关闭。
- Loadout Economy projection 不允许调用方自行拼接 mode/catalog/generation/profile 证据。
- 独立固定树重验覆盖结构、路线、容量、预算、属性和 context freshness。

### 6.3 defaultPreset 与增量改装

- 只接受官方 `default_preset`，稳定水合多重安装实例，弹药不进入初始安装树。
- 基线验证、path/subtree 锁定、kept/removed/added/replaced/moved 差异和确定性拆装步骤。
- 新增采购、最高合法回收、缺失回收保守 0 警告、跳蚤名额和净增量成本。
- 普通增量求解和敏感性专用官方预设联合采购保持分离。
- schema v13 新增：
  - `catalog_revisions.presets_complete`；
  - `catalog_item_types`；
  - `catalog_presets`；
  - `catalog_preset_contents`；
  - 每个 base item 最多一个 default preset 的唯一索引。
- Catalog 输入新增签署的 `presetsComplete`、`presets` 和 item `types`；数量、type 和 preset 身份进入规范 hash。
- `LoadoutPresetRepository` 只读取关系表，不解释 `raw_json`，并绑定 Catalog revision/context identity。

schema v13/defaultPreset 子任务的开发 Agent 报告过 93 项聚焦测试、50 项相邻回归、62 项最终 publisher/repository 回归及静态检查通过；本次完整 802 项测试也包含这些路径。但该切片的独立只读审查在截止时间到达时被中断，因此还缺独立审查结论。

### 6.4 求解、采购、敏感性和生命周期领域

- `solve_from_zero`：已投影小图的穷举最优 oracle。
- `solve_incremental`：有界增量 oracle；明确限制 16 slots、128 candidates、100,000 个完整 assignment。
- 唯一采购批次账本、默认预设联合拆解、共享容量和批次只计一次。
- Budget sensitivity、固定 101 格对数权重、证明状态、solution 去重和 proven boundary。
- 单一 absolute deadline、stop token、进度 phase 和只保存已验证 partial candidate 的执行原语。
- 替代件完整树模拟、重价/派生/违规保存策略、不可变旧结果。
- 独立头部组合领域能够处理递归附件链、面罩/眼部/耳机冲突和同槽唯一占用。

这些求解器目前是独立 golden/小图 oracle，不是 production solver：从零求解是穷举；增量求解有硬上限；两者都没有完整 production adapter 所需的真实图裁剪、FEASIBLE/best-bound、统一 deadline/cancel/progress 接口和全部联合路线模型。

### 6.5 Golden 与此前独立审查

- `validate_m3_golden.py` 当前 PASS：9 个 M3 golden fixtures 及 manifest hash 全部独立重算。
- 第四轮 M3 高风险领域只读审查此前结论为 Approve，无 P0/P1/P2；覆盖 sensitivity profile/mode、头部同槽唯一、schema v12 结果索引与 Loadout attribute capability。
- 该 Approve 早于最新 schema v13 preset、result export 和 head taxonomy provider，因此不能替代这些新增部分的独立审查。

## 7. M3 尚未完成的内容

### 7.1 Production application orchestration

还没有一个正式的 `LoadoutApplicationService` 把以下流程串成单一、可取消、可发布的用例：

```text
解析并校验请求
→ 冻结 Catalog/Economy/Profile/settings 上下文
→ 构造真实可达模型
→ production solver
→ 生成树和采购批次账本
→ 独立完整重验
→ 组装一个不可变 application result
→ 用户显式保存或导出
```

CLI handler 不应直接调用领域函数或直接执行 SQL。

### 7.2 Production solver adapter

需要新增正式 solver port/adapter，至少支持：

- full、incremental 和 sensitivity point；
- 全部结构、冲突、容量、预算、属性和锁定硬约束；
- 单一绝对 deadline、stop token 和 progress sink；
- `OPTIMAL/FEASIBLE/INFEASIBLE/UNKNOWN/CANCELLED`；
- best bound、all-stages-optimal、candidate/procurement completeness；
- 与现有小图 oracle 独立对拍。

不能把当前穷举函数直接包装成“生产求解器”。是否引入 CP-SAT 或其他依赖，应先依据已选决定、性能基准和锁文件更新纪律明确，而不是临时添加依赖。

### 7.3 Loadout CLI 纵切片

仍需实现并验收：

1. `loadout head`；
2. `loadout optimize`；
3. `loadout preset`；
4. `loadout reprice`；
5. `loadout substitute`；
6. `loadout sensitivity`；
7. 显式保存、human/JSON 同源投影、stderr progress、Ctrl+C 和退出码合同。

建议顺序仍是：先用不依赖 solver 的 `loadout head` 验证 CLI spine，再做 optimize/preset，随后生命周期，最后 sensitivity。

### 7.4 Head taxonomy 当前状态

`head_taxonomy_provider.py` 和对应测试由被中断的子 Agent 写入。当前状态：

- 5 个聚焦测试通过；
- source mypy 通过；
- Ruff lint 通过；
- Ruff format 尚未通过；
- 当前正式 schema/publisher **没有** `catalog_head_taxonomies` 和 `catalog_head_taxonomy_roles`；provider 会以 `head_taxonomy_contract_missing` 正确失败关闭；
- 测试通过手工建立这两张关系表验证 provider，不表示 production Catalog 已具备 taxonomy 数据。

下一位 Agent 必须先判断：

1. 正式扩展 schema/publisher，签署 role→category facts、version、complete flag 和内容 hash；或
2. 保留 provider port 为 fail-closed 占位，直到独立字段合同批准。

不得从类别名称猜测 helmet/headset/eye coverage 等角色，也不得把测试中临时表误称为已发布能力。

### 7.5 M3 验收缺口

- 真实 Catalog 图上的本机性能和时限验收；
- schema v13 preset 独立审查；
- head taxonomy 正式数据合同和独立审查；
- Loadout 六个 CLI 命令的端到端测试；
- result save 与 Loadout command 的真实发布流程；
- parity matrix 对应 M3 行逐项变成实际测试名；
- 当前静态门禁修复并全绿；
- M3 acceptance 文档和最终独立终审。

## 8. 尚未开始的后续里程碑

### M4 — Market Intelligence

目标命令：`market radar`、`market compare`、`market price-gap`。必须复用已发布 Economy 和不可变 Loadout 结果，PVE/PVP/PVPS 缺失不得补零；当前无源码、migration 或 CLI handler。

### M5 — Cultist Ritual Planner

目标包含 optimize、recipe、start/complete/cancel/history、导入和跨模式显式 clone。规则必须版本化且来源可审阅；当前无源码、migration 或 CLI handler。

### M6 — Item Scanner

CLI v1 只接受本地图片文件，OCR-first，返回候选/歧义和脱敏诊断；默认不保存图片。实时截图、全局热键和 overlay 延期。当前无源码、资源 pipeline 或 CLI handler。

### M7 — 全量收口

需要：全合同回归、性能、本机安装/打包、所有 parity 行闭环、隐私和 clean-room 静态门禁、数据迁移报告，以及 legacy 退役评估。M7 只允许生成退役清单；移动/删除 legacy 仍需用户单独授权。

## 9. SQLite schema v13 与数据所有权

当前 migration head 为 13。主要表组：

| 所有者 | 表组 |
|---|---|
| Platform/migration | `platform_schema_migrations` |
| Legacy import | `platform_import_runs`、`platform_import_files` |
| Settings | `platform_settings` |
| Result facade | `platform_results`、`platform_artifacts` |
| Catalog | `catalog_revisions/items/texts/aliases/categories/slots/relationships/item_attributes/item_types/presets/preset_contents` |
| Economy | `economy_generations/quotes/barters/barter_inputs/fees/price_history/trader_sell_offers/routes` |
| Profile | `profile_profiles/revisions/trader_levels/task_states` |
| Loadout | `loadout_plans/results/procurement_batches/result_nodes/result_seals/sensitivity_runs/sensitivity_points/sensitivity_seals` |

已知文档差异：[`database-ownership.md`](../architecture/database-ownership.md) 还没有逐项列出 schema v13 的 `catalog_item_types`、`catalog_presets`、`catalog_preset_contents`，应在 v13 审查通过后补齐；不要先改文档掩盖尚未完成的审查。

唯一 writer 规则必须保持：

- migration runner 才能改 schema；
- Catalog publisher 才能发布 Catalog 关系事实；
- Economy publisher 才能发布原始 Economy evidence；
- Profile service 才能建立 profile revision；
- Loadout repository 才能写 Loadout 领域结果；
- ResultRepository 才能写统一结果索引；
- result export 只写用户明确指定的新文件，不写数据库业务结果。

## 10. 2026-09-28 当前工作树实时验证

### 10.1 已通过

在 `projects/cli/` 使用现有 `.venv`：

```text
.venv\Scripts\pytest.exe -q --basetemp .test-runs/handoff-20260928 -p no:cacheprovider
802 passed in 415.14s
branch coverage 95.09%（门槛 95%）

.venv\Scripts\ruff.exe check src tests
PASS

.venv\Scripts\mypy.exe --no-incremental --strict src
PASS：45 source files

.venv\Scripts\pytest.exe -q --no-cov tests/test_head_taxonomy_provider.py ...
5 passed

.venv\Scripts\pytest.exe -q --no-cov tests/test_result_export.py tests/test_result_repository.py tests/test_result_service.py tests/test_cli.py ...
53 passed
```

从仓库根目录：

```text
projects\cli\.venv\Scripts\python.exe docs\development\validate_design_artifacts.py
PASS: links, 100 decisions, readiness, golden hashes, embedded Markdown

projects\cli\.venv\Scripts\python.exe docs\development\validate_m3_golden.py
PASS: 9 M3 golden fixtures and manifest hashes independently recomputed
```

当前静态搜索：

- `projects/cli/src` 和 `projects/cli/tests` 没有 `projects/legacy/src` 字符串引用；
- 网络/UI 框架搜索只命中 `loadout_preset.py` 的标准库 `urllib.parse.quote/unquote`，不是联网客户端。

### 10.2 尚未通过

完整格式门禁：

```text
.venv\Scripts\ruff.exe format --check src tests
FAIL：head_taxonomy_provider.py 仍需格式化两处
```

完整 source + tests mypy：

```text
.venv\Scripts\mypy.exe --no-incremental --strict src tests
FAIL：7 errors in 3 test files
```

具体位置：

- `tests/test_loadout_sensitivity_runner.py:433`：unused `type: ignore`；
- `tests/test_loadout_revalidation.py:441`：typed context 调用未标注 callable；
- `tests/test_loadout_revalidation.py:508`：`dataclasses.replace` 的 union 类型未收窄；
- `tests/test_loadout_revalidation.py:579`：tuple 推断过窄；
- `tests/test_loadout_preset_repository.py:116-117`：错误/多余的 `type: ignore`，对象类型未收窄。

当前环境中 `uv` 和 `.venv\Scripts\uv.exe` 都不可用，因此本次没有重跑 `uv lock --check` 或 `uv sync --frozen`。不要把历史 M2 的 lock PASS 当成本次 schema v13 变更后的实时证据；项目当前仍没有 runtime dependency。

## 11. 当前文档漂移与工作树风险

### 11.1 已知过期文档

- [`implementation-status.md`](implementation-status.md) 仍写 M3 schema v12、749 tests；当前代码已是 schema v13，实时完整测试为 802 passed，但静态门禁还未全绿，所以暂不应直接把它改成 M3 Complete。
- [`m3-progress-2026-09-28.md`](m3-progress-2026-09-28.md) 仍把 `result list/show/save/export` 全部列为未完成；实际 list/show/export 已存在，save 和 production producer 仍未完成。
- `projects/cli/README.md` 的“当前已实现命令”缺少 `data refresh`、`profile`、`price` 和 `result` 命令。
- `database-ownership.md` 缺 schema v13 preset/type 表。

修复静态门禁并完成新增切片审查后，再以同一批验证证据同步以上文档。

### 11.2 Git 状态

仓库根部当前显示：

```text
M  Readme.md
?? AGENTS.md
?? docs/
?? projects/cli/
```

同时还有大量原根目录 legacy 文件的删除和移动状态。它们属于此前项目分离工作。禁止使用 `git reset --hard`、`git checkout --`、批量删除或“清理未跟踪文件”。先理解完整 move manifest 和用户已有改动，再决定任何 Git 操作。

若 Git 报 `.audit*-pytest-tmp` 权限警告，不要递归删除；这些目录不是当前交接任务的处理范围。

## 12. 子 Agent 状态

| 子任务 | 状态 | 可依赖结论 |
|---|---|---|
| M3 default preset data | Completed | schema v13、publisher、repository 和聚焦测试已写入；完整 pytest 通过；独立审查仍需补做 |
| M3 head taxonomy provider | Interrupted after writing files | provider 与 5 tests 存在并通过，但格式门禁失败，正式 schema 没有 taxonomy 表，不能称为 production 能力 |
| M3 preset audit | Interrupted | 没有最终审查报告，不能推断为 Approve |
| M3 result query | Completed earlier | `ResultQueryService` 和 8 个聚焦测试已合入；本次结果相关 53 tests 通过 |
| M3 CLI gap map | Completed earlier | 确认现有 exhaustive solver 只能作为 oracle，production application/solver/preset/head adapters 是主要缺口 |
| M3 high-risk audit v4 | Completed before latest slices | 当时结论 Approve；不覆盖 schema v13、result export、head taxonomy provider |

## 13. 推荐的接手顺序

### 第一步：恢复权限和稳定当前工作树

1. 先确认用户明确解除 06:35 截止限制并要求恢复实现；
2. 只格式化 `head_taxonomy_provider.py`，修复 7 个测试 mypy 问题；
3. 重跑 Ruff、format、mypy source+tests、完整 pytest、design validator、M3 golden；
4. 若 `uv` 恢复可用，再执行 lock check；不要为了获得 uv 临时修改依赖。

### 第二步：关闭新增切片的审查缺口

1. 独立审查 schema v13 preset/type publisher、migration 和 repository；
2. 决定并签署 head taxonomy 的最小数据合同；
3. 若批准正式实现，新增 migration/publisher capability/hash/immutability；否则保留 fail-closed port，暂不注册 `loadout head`；
4. 补充 `database-ownership.md`、M3 progress、implementation status 和 CLI README。

### 第三步：M3 production 纵切片

1. 定义 typed `LoadoutApplicationService` request/result 和 solver port；
2. 完成真实 reachable graph projector 与 production solver adapter；
3. `loadout head`；
4. `loadout optimize`；
5. `loadout preset`；
6. `loadout reprice/substitute` 和显式保存；
7. `loadout sensitivity`；
8. 每条路径统一做 snapshot → solve → full revalidation → immutable result → optional save/export。

### 第四步：M3 完整验收

- 真实 Catalog 本机性能；
- deadline/Ctrl+C/partial；
- stdout/stderr/退出码；
- PVE/PVP/PVPS 和 profile scope；
- missing-value、不可变结果和父结果；
- parity matrix；
- 独立终审；
- 新建 `m3-acceptance.md` 后才能把 M3 改为 Complete。

### 第五步：M4 → M5 → M6 → M7

不要因为这些模块可以单独写原型，就越过 M3/M4 的共享数据和 result contract。生产实现必须遵守里程碑依赖；离线原型只能用于验证算法或字段合同，不能冒充已集成功能。

## 14. 常用验证命令

在 `projects/cli/`：

```powershell
.\.venv\Scripts\ruff.exe check src tests
.\.venv\Scripts\ruff.exe format --check src tests
.\.venv\Scripts\mypy.exe --no-incremental --strict src tests
.\.venv\Scripts\pytest.exe -q --basetemp .test-runs\handoff-rerun -p no:cacheprovider
```

在仓库根目录：

```powershell
.\projects\cli\.venv\Scripts\python.exe docs\development\validate_design_artifacts.py
.\projects\cli\.venv\Scripts\python.exe docs\development\validate_m3_golden.py
rg -n -F "projects/legacy/src" projects/cli/src projects/cli/tests
```

执行完整 pytest 时使用新的 `--basetemp`，避免已有审查临时目录的权限状态干扰；不要删除未知临时目录来掩盖问题。

## 15. 交接结论

项目不是“只有设计文档”的空壳：M0～M2 已有正式验收，M3 的领域层、schema、不可变结果、预设、采购、敏感性和头部计算基础也已经大量落地。当前真正的分水岭是把这些已测试的领域能力接成 production application/solver/CLI，同时保持 clean-room、单一数据库、唯一 writer、三模式隔离和 fail-closed 语义。

下一位 Agent 不应从头重写，也不应直接把现有小图 oracle 暴露为生产命令。先恢复静态门禁并关闭 schema v13/head taxonomy 的审查缺口，再按纵切片完成 M3，是风险最低且最符合既定设计的接手方式。
