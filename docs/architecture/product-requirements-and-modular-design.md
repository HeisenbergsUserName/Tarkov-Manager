# 产品需求与模块化重构设计

> 文档状态：重构基线草案（implementation-blocking draft）
> 适用代码基线：`main@04b3a494373f301f087ef5efbc6614d70bb6bb53`
> 取证日期：2026-09-19
> 本文只定义目标需求、边界和迁移策略；不表示重构或两个新增模块已经实现。
> 当前实施优先级：以 [`cli-clean-room-design.md`](cli-clean-room-design.md) 和
> [`../decisions/selected-decisions.md`](../decisions/selected-decisions.md) 为准，首版仅实现纯 CLI；
> 本文中的 WebUI、HTTP 服务和桌面伴随进程内容均属于未来能力。

## 1. 文档目的

本文以当前已经完成的代码、测试和既有需求文档为事实基础，逆向整理整个产品的需求，并给出后续底层重构的唯一顶层模块设计。目标是：

1. 把现在分散、交叉和重复的功能重新归属到互不重叠的业务模块；
2. 让所有模块共同依赖同一份本地数据库、同一套快照身份和同一套价格/获得路线服务；
3. 保留现有计算口径和用户可见能力，不以“重构”为理由静默改变业务结果；
4. 将 RatScanner 的屏幕物品识别能力和 Cultist Circle 的仪式规划能力作为两个新的一级模块纳入目标架构；
5. 给后续实施提供可逐阶段验收、可回退、可比较新旧结果的迁移路线。

本文是产品与模块边界的总纲。现有 `docs/requirements/contracts/requirement-01..04` 及其详细设计仍是已实现计算行为的权威说明；当本文与既有精确计算口径冲突时，在完成正式变更评审前，以既有需求和测试为准。

## 2. 证据范围与可信度

### 2.1 当前项目

本次静态审阅覆盖：

- `projects/legacy/README.md`；
- `projects/legacy/docs/architecture.md`、`projects/legacy/docs/algorithm.md`、`projects/legacy/docs/api-data.md`；
- 需求 1–4 及其详细设计；
- `projects/legacy/src/tarkov_optimizer/` 的所有模块、HTTP 路由、CLI 主菜单和 WebUI 一级导航；
- 现有测试目录和模块规模；
- 当前 Git 基线与工作区状态。

本次没有启动 WebUI或刷新联网数据；目录拆分前已重新执行旧版完整测试、mypy 与 Ruff，运行基线见迁移记录。WebUI 行为仍以代码、文档和测试结构为证据，不代表本轮进行过前台浏览器验收。

### 2.2 外部产品

外部功能研究以以下公开来源为证据：

- [RatScanner/RatScanner](https://github.com/RatScanner/RatScanner)，审阅提交 `0a8daaaea06c5794253770e9f0e3976a72bddd4d`；
- [RatScanner README](https://github.com/RatScanner/RatScanner#readme)；
- [Cultist Circle 网站](https://cultistcircle.com/)；
- [Wilsman/cultist-circle](https://github.com/Wilsman/cultist-circle)，审阅提交 `347f1d2106abb1ef3299009d2826f63eff6c1e00`。

外部代码仅用于确认用户可见功能、状态机和输入输出语义。后续实现不得复制源码、资源、识别模型或 UI。RatScanner 当前采用 Elastic License 2.0，更应采用独立领域模型、独立接口和独立测试用例的行为级借鉴；Cultist Circle 虽采用 MIT，本项目仍按用户要求不复刻代码。

### 2.3 事实、推断和待确认项

- “现状”表示可由当前仓库直接证明的事实；
- “目标”表示本文为解决重叠而作出的设计决策；
- “外部观察”表示外部产品当前公开行为，不代表游戏官方承诺；
- “待确认”表示在写业务代码前必须由数据验证或用户决策关闭的问题。

## 3. 产品定位

目标产品是一套本地优先的 Escape from Tarkov 决策工具，不是单一的“改枪计算器”。它应围绕一份可信、可追溯的本地数据快照，提供以下五个互不重叠的一级业务模块：

1. **数据中心（Data Hub）**：数据导入、快照、搜索、设置和健康状态；
2. **配装工作台（Loadout Workbench）**：武器/头部配装、增量改装和敏感性分析；
3. **市场情报（Market Intelligence）**：行情雷达和差价速查；
4. **物品识别（Item Scanner）**：屏幕识别、即时物品情报和覆盖层；
5. **仪式规划（Cultist Ritual Planner）**：祭品组合、阈值解释、仪式跟踪与结果统计。

数据同步、价格解析、任务/藏身处进度、作业调度、导出和本地化是共享平台能力，不再伪装成第六个业务模块，也不得由各业务模块自行实现一遍。

## 4. 当前功能清单（As-Is）

| 当前能力 | 当前主要入口 | 当前主要实现 | 目标归属 |
|---|---|---|---|
| 更新本地物品、翻译和关系数据 | CLI / Data 页 | `data_update.py`、`api_client.py` | 数据中心 |
| 搜索物品、查看基本数据 | CLI / Items 页 | `app_logic.py`、`item_access.py`、`web_service.py` | 数据中心 |
| 持久化禁用物品 | CLI / Items 页 | `disabled_items.py` | 数据中心的用户策略 |
| 从零武器配装优化 | CLI / Optimizer | `optimizer.py`、图与约束模块 | 配装工作台 |
| 递归比较跳蚤、商人、易货成本 | 多个功能调用 | `acquisition_*` | 共享经济引擎，不是独立页面 |
| 官方默认预设增量改装 | CLI / Optimizer | `preset_*`、`incremental_*` | 配装工作台 |
| 预算/后坐力权重敏感性 | CLI / Optimizer | `sensitivity_*` | 配装工作台 |
| 头盔、耳机、面罩及附件兼容 | Head 页 | `head_compatibility.py` | 配装工作台 |
| 单模式市场雷达、历史、手续费和详情 | Market Radar | `flea_market.py`、`flea_market_api.py` | 市场情报 |
| 商人/易货到跳蚤或商人回收的差价速查 | CLI / Price Gap | `price_gap_*` | 市场情报 |
| 结果预览和显式保存 | CLI / WebUI | `rendering.py`、`serialization.py`、多个专用导出器 | 各模块拥有结果；共享导出基础设施 |
| 模式、语言、generation、后台作业和服务生命周期 | 全局 | `WebState`、多个 job registry、缓存文件 | 共享平台 |

### 4.1 已确认的业务不变量

后续重构必须保留以下行为，除非另有一份明确批准的新需求：

- 游戏模式固定为 `pve`、`pvp`、`pvps`，数据和计算不得跨模式静默回退；
- 数值缺失不是 0；完整结果不得把未知成本当作免费；
- 联网刷新和大规模分析必须由用户明确触发；被动浏览不联网；
- 计算结果绑定生成它的 catalog revision、经济快照 generation、模式和规则版本；
- generation 变化后，旧结果只能查看，不能继续应用为当前精确结果；
- WebUI 和 CLI 调用同一应用服务和同一业务计算，不各自重算；
- 中文和英文展示来自同一稳定实体 ID，不以名称连接业务关系；
- 文件导出必须由用户显式触发；
- `offerCount` 只表示当前报价深度，不得称为成交量；
- 默认预设增量改装、敏感性和差价速查继续服从各自既有需求文档。

## 5. 当前结构问题（为什么需要重构）

### 5.1 持久化事实被拆成多套“局部数据库”

当前项目同时使用：

- `items/` 下的逐物品 JSON；
- `config/optimizer_prices*.json`；
- `config/acquisition/` 的按模式 generation 快照；
- `output/` 下的市场缓存、历史、导出和运行日志；
- 功能内部的内存缓存和作业结果。

这些文件分别保存物品、价格、标签、路线或身份信息。同一 item、game mode、时间戳和价格字段在不同功能中被重复裁剪、序列化和校验，造成数据新旧状态难以统一证明。

### 5.2 价格语义在多个模块重复表达

`item_access.py`、`optimizer_prices.py`、`budget.py`、`acquisition_pricing.py`、`flea_market.py`、`price_gap.py` 和增量回收逻辑都需要解释 `lastLowPrice`、`avg24hPrice`、商人报价、手续费或缺价。它们的具体目标不同，但底层“某个模式、某个 generation 下的价格证据”应只有一种表示。

### 5.3 协调层承担过多业务

`web_service.py` 超过 2,600 行，`WebState` 同时负责数据装载、偏好、快照、多个作业、市场、配装、增量回收、敏感性、结果重验和展示投影。它已经成为跨功能总线，而不是薄应用入口。

### 5.4 后台作业各自维护状态机

敏感性分析、差价速查和市场雷达分别拥有不同的启动、取消、过期、revision 和结果读取方式。用户看到的行为相似，但实现和错误合同不一致。

### 5.5 UI 页面边界不等于业务边界

当前 `Items`、`Optimizer`、`Head`、`Market Radar`、`Price Gap`、`Data` 是历史演进形成的页面。递归成本既出现在配装，也出现在市场详情；结果保存既出现在优化，也出现在市场比较。若继续按页面增加服务，两个新模块会进一步放大交叉。

### 5.6 CLI 与 WebUI 的覆盖面不完全一致

CLI 已覆盖数据、武器优化和差价速查，但头部兼容与单模式市场雷达等入口并不完全对称。目标应是“业务能力同源”，不是强制两端具有相同视觉交互；覆盖层等空间型交互允许只有 Windows 伴随进程，但 CLI 必须能配置、诊断并以文件或坐标输入调用同一识别服务。

## 6. 重构目标与非目标

### 6.1 长期目标与 CLI v1 落点

- 一个 SQLite 数据库作为所有结构化事实和用户状态的唯一事实源；
- 一个目录内只有一个迁移序列和一套 schema version；
- 每个业务用例只有一个所属模块；
- 业务模块之间不得直接导入彼此的内部实现；
- 共享端口提供 catalog、economy、progression 和 export；CLI v1 的长任务在前台运行，不建立 Job Service；
- CLI v1 是唯一入口；未来 WebUI 或 Windows 扫描伴随进程必须另行立项，并只能调用同一应用用例；
- 新旧实现可在同一输入快照上做结果对照；
- 每个阶段都可独立回退，不一次性替换全部旧代码。

### 6.2 非目标

- 本文不重做视觉设计；
- 本文不要求改为云服务或多用户系统；
- 本文不自动交易、购买、挂单、操作游戏或读取游戏进程内存；
- 本文不把 RatScanner/Cultist Circle 的源代码、资源或品牌并入仓库；
- 本文不承诺外部社区经验等同于官方游戏规则；
- 本文不在设计阶段删除现有 JSON、缓存或输出；
- 本文不改变需求 1–4 已确认的公式。

## 7. 目标分层与依赖规则

```text
              CLI commands
                  │
        Application use cases
                  │
  ┌───────────────┼────────────────────────────────────┐
  │               │              │          │          │
Data Hub     Loadout         Market      Scanner    Cultist
             Workbench     Intelligence             Planner
  │               │              │          │          │
  └───────────────┴──────────────┴──────────┴──────────┘
                  │
 Catalog │ Economy │ Progression │ Export │ Settings/Profile
                  │
        SQLite repositories + migrations
                  │
    tarkov.dev / optional external adapters
```

依赖规则：

1. 展示层只能调用 Application API，不得直接读数据库文件；
2. 一级业务模块只能依赖共享平台端口，不得调用另一个一级模块；
3. 共享平台不得依赖任何业务模块；
4. 数据库实体不直接泄露到 CLI；响应必须是版本化 DTO；
5. 上游 API、屏幕捕获、OCR、系统通知均是可替换适配器；
6. 领域计算是纯逻辑，不能在计算函数中联网、写文件或读取全局 UI 状态。

## 8. 五个用户功能模块与共享平台的唯一职责

### 8.1 数据中心（Data Hub）

拥有：

- 物品/商人/任务/藏身处/易货/历史数据的显式导入；
- catalog revision 与经济快照 generation 的发布、校验和健康状态；
- 中英文名称、类别和全文搜索；
- Catalog/Economy/Progression 数据的查看、健康检查和显式刷新入口；
- 数据来源、更新时间、覆盖率、错误和旧数据提示；
- 数据库备份、迁移和只读诊断。

不拥有：玩家资料、全局设置、配装选择、市场排名、屏幕识别或仪式组合。玩家资料与全局设置由共享 `Settings/Profile` 平台唯一写入；Data Hub 只提供管理入口。

### 8.2 配装工作台（Loadout Workbench）

拥有：

- 从零武器构建；
- 官方默认预设增量改装；
- 武器/头部装备的结构和冲突约束；
- 预算硬约束、采购批次、拆件回收；
- 预算/后坐力权重敏感性；
- 配装结果、替代件和显式保存。

不拥有：全市场选品、差价榜、屏幕识别、仪式阈值。

### 8.3 市场情报（Market Intelligence）

拥有：

- 单模式市场雷达与历史趋势；
- 商人/易货/跳蚤差价速查；
- 市场筛选、置信度、异常和解释性排名；
- 市场分析结果的显式导出。

不拥有：获得路线的底层算法。它只能调用共享 Economy 服务；也不拥有配装求解或仪式组合。

### 8.4 物品识别（Item Scanner）

拥有：

- Windows 屏幕区域捕获；
- 名称识别和图标识别；
- 识别候选、置信度和歧义处理；
- 游戏上方的只读、限时、可点击穿透覆盖层；
- 物品/任务的快捷搜索覆盖层；
- 识别配置、热键、DPI/分辨率校准和诊断。

不拥有：价格公式、任务进度算法、市场排名。识别成功后只查询共享服务生成即时情报。

### 8.5 仪式规划（Cultist Ritual Planner）

拥有：

- 1–5 件祭品的手动选择和成本/基础价值汇总；
- 以最低成本达到目标阈值的组合优化；
- 固定/自定义阈值、奖励档位和计时解释；
- 固定祭品、排除项、自有物品、手工价格覆盖；
- 仪式开始、倒计时、完成、奖励登记和历史洞察；
- 经证据标记的固定配方目录。

不拥有：一般市场套利排名、配装求解、图像识别。扫描模块可通过稳定 item id 把识别结果“发送到仪式规划”，但两个模块不直接调用内部代码。

## 9. 统一数据库设计

本节给出领域分组和长期数据概念。CLI v1 的精确表名前缀、唯一 writer、读取者和事务入口以 [`database-ownership.md`](database-ownership.md) 为准；两者冲突时以后者为准。

### 9.1 技术选择

目标存储为本地 SQLite，CLI v1 固定路径为 `projects/cli/var/tarkov_optimizer.db`，测试可通过显式 `--db` 指定隔离文件，启用：

- foreign keys；
- WAL；
- 有序、幂等 schema migration；
- 单写者事务和并发只读；
- FTS5 名称/短名/别名索引（运行环境支持时）；
- UTC 时间戳和整数 RUB，禁止浮点货币。

SQLite 是目标而不是当前事实。迁移阶段旧 JSON 继续只读存在，直至双读验证完成并获得单独清理授权。

### 9.2 一致性身份

单模式数值计算必须携带 `ComputationContext`：

```text
catalog_revision
game_mode
economy_generation
ruleset_versions
player_profile_revision (optional)
```

展示单独使用 `PresentationContext`，只包含 `locale`、格式和终端能力。它不得进入数值结果 ID 或数值内容 hash；仅在渲染/导出工件身份中记录。

- `catalog_revision` 标识物品和关系结构；
- `economy_generation` 标识同一模式的一次原子经济发布；
- `ruleset_versions` 至少包含手续费、仪式和识别模型版本；
- 三模式中的每个模式有自己的经济 generation 和可选 profile revision，单个模式缺失不会借用其他模式；
- 展示语言不改变数值结果 ID 或内容哈希；
- 任一身份不匹配时必须拒绝继续修改旧结果。

### 9.3 表域与所有权

#### 数据源与发布

| 表 | 核心字段 | 写入者 |
|---|---|---|
| `schema_migrations` | version, applied_at, checksum | migration runner |
| `ingestion_runs` | id, source, mode, started/finished, status, error | 数据中心 |
| `catalog_revisions` | id, content_hash, source_time, published_at | 数据中心 |
| `economy_generations` | id, mode, content_hash, source_time, published_at | 数据中心 |
| `resource_snapshots` | generation, resource_type, record_count, hash, status | 数据中心 |

一次刷新先写 staging 行，校验完整性后在单事务中发布 active generation。任何模块都不得读取半完成刷新。

#### 物品目录

| 表 | 说明 |
|---|---|
| `items` | 稳定 item id、尺寸、基础价、可上跳蚤、属性类型等稳定字段 |
| `item_texts` | item id + locale 的名称、短名、描述 |
| `item_aliases` | 搜索/OCR 别名及来源，不替代稳定 id |
| `categories` / `item_categories` | 类别和多对多关系 |
| `item_properties` | 稀疏或 JSON 属性；结构关系另行规范化 |
| `slots` / `slot_allowed_items` / `slot_allowed_categories` | 安装槽和允许关系 |
| `item_conflicts` | item/category 冲突 |
| `presets` / `preset_items` | 官方预设及父路径/槽位实例 |

#### 经济与获得路线输入

| 表 | 说明 |
|---|---|
| `market_quotes` | generation + item 的 last low、24h 统计、报价深度和时间 |
| `price_history_points` | mode + item + 时间桶的价格/深度样本 |
| `traders` / `trader_levels` | 商人身份与等级条件 |
| `trader_cash_offers` | 购买/回收方向、货币、RUB 归一值、限购和解锁 |
| `barter_offers` / `barter_inputs` / `barter_outputs` | 易货图 |

共享 Economy 服务负责把这些事实解释为路线；业务模块不得另建 `optimizer price`、`scanner price` 或 `cultist price` 表。

#### 任务、藏身处与玩家资料

| 表 | 说明 |
|---|---|
| `tasks` / `task_objectives` / `task_item_requirements` | 任务关系与物品需求 |
| `hideout_stations` / `hideout_levels` / `hideout_item_requirements` | 藏身处升级需求 |
| `player_profiles` | 本地资料标识；不存外部明文令牌 |
| `player_progress_snapshots` | 带来源和 revision 的任务/藏身处进度 |
| `player_trader_levels` | 计算时的商人等级 |

#### 用户设置和通用运行记录

| 表 | 说明 |
|---|---|
| `preferences` | 命名空间 + key + version + typed value |
| `item_policies` | 模块命名空间下的禁用、排除、收藏；全局禁用需显式标识 |
| `analysis_jobs` | 统一作业 id、模块、状态、进度、revision、取消标记 |
| `analysis_artifacts` | 结果摘要、输入身份和可选文件路径；大结果可外置并存 hash |
| `export_records` | 用户显式导出的格式、路径、hash 和时间 |

#### 识别专属

| 表 | 说明 |
|---|---|
| `recognition_models` | provider、版本、适用分辨率/语言和资源 hash |
| `recognition_templates` | item id、模板版本、尺寸/旋转元数据；不存外部项目资源 |
| `scanner_calibrations` | 显示器、分辨率、DPI、缩放和 ROI 参数 |
| `scan_events` | 默认仅存时间、方法、候选 id、置信度和耗时；原图默认不落盘 |

#### 仪式专属

| 表 | 说明 |
|---|---|
| `cultist_rule_sets` | 阈值、计时、概率、加成和来源证据版本 |
| `cultist_plans` / `cultist_plan_items` | 规划输入、固定项、方案和 generation |
| `cultist_rituals` / `cultist_sacrifices` | 实际开始/结束/状态及输入快照 |
| `cultist_rewards` | 实际奖励、数量和完成时估值证据 |
| `cultist_recipes` / `cultist_recipe_items` | 固定配方、适用模式、状态和证据时间 |

### 9.4 数据所有权规则

- 数据中心是上游事实的唯一写入者；
- Economy 服务只计算，不修改上游事实；
- 每个业务模块只写自己的 plan/result/history 表；
- 用户策略必须带 module namespace，避免“仪式排除武器”意外影响改枪；
- 全局禁用是显式的强策略，所有模块必须在结果中说明它造成的排除；
- 扫描事件和仪式历史属于用户数据，提供单独导出和删除入口；
- 删除/清理不是本重构的隐含权限。

## 10. 共享平台服务

### 10.1 Catalog Service

提供稳定 item id 查询、搜索、类别、图像引用、结构关系和本地化。不得返回“当前价格”；价格属于 Economy Snapshot。

### 10.2 Economy Service

统一提供：

- 指定 `ComputationContext` 的市场价格证据；
- 商人现金、跳蚤、易货和混合获得路线；
- 商人回收价；
- 手续费；
- 完整/部分、覆盖率、缺失原因和最优性；
- 批量采购的共享限额验证。

已有需求 1 的递归成本与利润图成为本服务的基础合同。市场、配装、扫描和仪式只能选择不同策略参数，不能复制公式。

### 10.3 Progression Service

统一计算任务、Kappa、藏身处剩余需求及商人/任务解锁。外部 TarkovTracker 等集成必须通过适配器注入，令牌存系统凭据库或只在进程内使用，不进入普通 SQLite 文本字段。

### 10.4 Future Job Service（不属于 CLI v1）

CLI v1 不创建本节对象、数据库表、token 或轮询接口。长命令在前台运行并发出结构化 phase；Ctrl+C 与 partial 规则见需求 7。只有未来服务化另行批准后，才采用下列状态机：

所有长任务使用同一状态机：

```text
queued -> running -> succeeded | partial | failed | cancelled | expired
```

共同字段包括 job id、module、operation、input identity、revision、progress、phase、events、result token、created/started/finished/expires。取消是协作式的；旧 revision 的完成回调不能覆盖新作业。

### 10.5 Export Service

共享原子写入、文件名安全、SHA-256、JSON schema version、Markdown 元数据和路径白名单。每个模块拥有自己的内容 renderer；共享层不理解业务字段。

## 11. 模块需求：数据中心

### DH-FR-001 显式刷新

用户分别触发 catalog 或指定模式的经济刷新。刷新前显示将请求的资源；刷新失败保留上一个 active generation。

### DH-FR-002 原子发布

只有必需资源全部通过 schema、引用完整性和数量合理性检查后才能发布。翻译失败可降级，但数值资源缺失不得伪装成功。

### DH-FR-003 数据健康

展示模式、active generation、来源时间、本地发布时间、记录数、缺失率和 stale 状态。健康状态不得只显示“已加载”。

### DH-FR-004 搜索与策略

按 id、中英文名、短名和别名搜索。全局禁用、模块排除和收藏分别保存，不能共用一个无命名空间的列表。

### DH-FR-005 备份与迁移

数据库 migration 前创建可恢复备份；失败时保持原数据库可打开。导入旧 JSON 时记录源路径、hash、导入器版本和异常行。

## 12. 模块需求：配装工作台

### LW-FR-001 现有完整配装

保留 CP-SAT 插槽、冲突、必选/排除、最终属性、预算和采购容量等硬约束，以及既有评分语义。

### LW-FR-002 官方默认预设增量改装

继续只接受当前模式 API 的 `defaultPreset`，保留基线实例树、锁定路径、采购减回收净成本及同 generation 重算规则。

### LW-FR-003 敏感性

预算轴和后坐力权重轴继续使用需求 3 的精确/部分边界语义、全局时限、取消和可回载方案。

### LW-FR-004 头部装备

头盔、附件、耳机、面罩、夜视/热成像兼容性并入同一配装模块，共享冲突和槽位规则，不再作为独立顶层业务域。

### LW-FR-005 价格依赖

配装模块只传递预算政策和玩家限制给 Economy 服务；不得保存自己的价格快照或重新解释缺价。

## 13. 模块需求：市场情报

### MI-FR-001 单模式雷达

保留显式抓取、市场深度、手续费、历史稳定性、异常清洗和解释性评分。每个指标必须指向同一 economy generation 或明确的历史窗口。

### MI-FR-003 差价速查

保留 schema v2 双出口口径：每个商人/易货报价独立评估跳蚤出售和最高商人回收，并保留跳蚤买入再卖商人的路径。

### MI-FR-004 无重复计算

市场详情中的获得路线、费用和回收必须来自 Economy 服务。市场模块只拥有筛选、排行、历史解释和展示投影。

## 14. 新模块需求：物品识别（RatScanner 行为级借鉴）

### 14.1 模块目标

CLI v1 的目标是：用户显式提供一张本地图片，Scanner 以英文文字 OCR 得到物品候选，再用 Catalog/Economy 返回终端情报。首版不读取屏幕坐标，不要求游戏运行，也不实现图标 provider。

未来若另行批准 desktop companion，才允许在窗口化或无边框模式中通过热键触发最小区域屏幕捕获，并在原位置附近显示情报。该长期方向不进入 M0–M7 完成率。

### 14.2 典型流程

CLI v1：

```text
用户执行 scan image <file>
  -> 校验并解码本地图片
  -> 使用英文文字 OCR provider
  -> 得到 0..N 个候选、置信度与几何位置
  -> 通过 item id/别名解析 Catalog
  -> 按 ComputationContext 查询 Economy 与 Progression
  -> 生成 ScannerInsight
  -> 返回 CLI/JSON 结果
```

Future desktop 才在解码前增加“热键 → 捕获最小屏幕区域”，并在结果后增加覆盖层；它不得改变识别 provider 的合同。

### SC-FR-001 Future desktop 外部、只读捕获（不属于 CLI v1）

- 仅使用操作系统屏幕捕获；
- 不读取进程内存、不注入 DLL、不修改游戏文件、不模拟购买或库存操作；
- 默认只捕获鼠标附近或已校准的检查窗口区域；
- 捕获失败、全屏独占、受保护画面或坐标越界必须明确报错。

产品只能陈述上述技术边界，不得宣传“绝对不会封禁”。第三方覆盖层是否被游戏或反作弊允许属于会随版本变化的外部政策，进入实现和发布验收时必须重新核对，并向用户展示非官方工具免责声明。

### SC-FR-002 名称识别

- 支持在检查窗口的名称/搜索标记附近触发；
- OCR/标记检测结果先规范化，再匹配 `item_aliases`；
- 返回识别语言、候选 id、分数和截取区域；
- 模组化武器只承诺识别基础物品，除非未来另有“整枪结构识别”需求。

### SC-FR-003 Future 图标识别 provider（不属于 CLI v1）

- 支持可配置热键 + 鼠标位置；
- 支持旋转图标和物品格尺寸；
- 同图标多物品不得静默选第一个，必须返回歧义候选；
- 武器图标识别、耐久度和剩余使用次数在 v1 不作可靠承诺。

### SC-FR-004 置信度与歧义

识别结果分为：

- `accepted`：唯一候选超过接受阈值且领先第二名达到 margin；
- `ambiguous`：存在多个合理候选，显示最多 N 个供用户选择；
- `not_found`：没有达到最低阈值；
- `unsupported`：当前分辨率、语言或识别资源不支持。

阈值属于 `recognition_models` 版本，不能硬编码在 UI。用户纠正只写本地反馈，不自动污染全局模板。

### SC-FR-005 即时物品情报

识别成功后可显示：

- 名称、图标、物品格尺寸；
- 当前模式价格证据及时间；
- 最佳商人回收价和商人；
- 每格价值；
- 任务/Kappa/藏身处剩余需求（有玩家资料时）；
- 数据 stale、缺失和模式标签。

这些数字完全来自共享服务。识别模块不自行下载价格，也不缓存第二份物品库。

### SC-FR-006 Future desktop 覆盖层（不属于 CLI v1）

- 默认覆盖层非激活、可点击穿透、置顶、限时消失；
- 定位使用虚拟桌面坐标并正确处理多显示器、负坐标和 DPI；
- 同时出现多个识别结果时按到期时间管理，不无限堆积；
- 覆盖层可配置显示字段、透明度和持续时间；
- 打开交互搜索层是单独热键，Esc 关闭并归还焦点；
- 后台运行不得主动切换前台窗口。

### SC-FR-007 Catalog 快捷搜索与 Future desktop 交互层

交互搜索层可搜索物品和任务，排序优先级为精确名、精确短名、前缀、分词包含、id。地图/任务区定位只有在数据和查看器可靠时才启用；未完成能力不得显示为可用入口。

### SC-FR-008 Future 外部进度适配器（不属于 CLI v1）

若用户显式配置外部进度服务：

- 仅请求用户授权的个人/团队范围；
- 令牌不写日志、不进入普通数据库备份；
- 429、401 和无权限分别处理；
- 外部服务失败不影响识别和价格显示；
- 未配置进度时显示静态任务/藏身处需求，不猜测“剩余数量”。

### SC-FR-009 本地图片诊断与 Future desktop 校准

CLI v1 只提供测试图片导入、候选和耗时诊断，原图默认不保存。显示器分辨率、DPI、游戏窗口模式和 ROI 校准仅属于 Future desktop；若以后实现，调试截图仍只能由用户显式开启并保存到明确目录及保留期限。

### SC-FR-010 CLI v1 与未来入口边界

- CLI v1 只对用户指定的本地图片执行识别、查看候选、记录纠正和导出脱敏诊断；
- Scanner 应用用例拥有识别编排；Catalog/Economy 查询在识别候选产生后执行，不改变候选分数；
- Windows 伴随进程、WebUI、屏幕捕获、坐标输入、全局热键、校准和覆盖层全部延期；
- 未来入口若获批准，不得另写一套识别算法或直接写 Scanner 之外的业务表。

### 14.3 ScannerInsight 合同（概念）

```json
{
  "schemaVersion": 1,
  "scanId": "uuid",
  "status": "accepted|ambiguous|not_found|unsupported",
  "method": "ocr_name",
  "input": {"contentHash": "sha256", "width": 1, "height": 1, "format": "png"},
  "candidates": [{"itemId": "...", "confidence": 0.0, "reason": "..."}],
  "selectedItemId": null,
  "dataContext": {"gameMode": "pve", "catalogRevision": "...", "economyGeneration": "..."},
  "insight": null,
  "timingsMs": {"decode": 0, "recognition": 0, "lookup": 0}
}
```

Future desktop 若增加坐标，必须另行版本化 DTO，并统一为带坐标空间标识的整数像素合同；CLI v1 的结果没有屏幕坐标。

### 14.4 明确不纳入 v1

- 自动连续录像式扫描；
- 读取游戏内存或网络包；
- 自动点击、搬动物品或交易；
- 从一个图标推断武器全部配件；
- 把原始截图默认长期存档；
- 复制 RatScanner 的识别模型、图标缓存或 UI 资源。

## 15. 新模块需求：仪式规划（Cultist Circle 行为级借鉴）

### 15.1 模块目标

用户在指定游戏模式和经济 generation 下，选择 1–5 件可重复祭品，查看基础价值、购买成本和奖励档位；也可让系统在固定项和排除条件下求出达到目标阈值的最低成本方案，并跟踪实际仪式结果。

### 15.2 外部观察与本项目处理

外部网站当前公开说明包括：最多 5 件、按基础价值总和决定档位、350,001 与 400,000 RUB 关键阈值、400,000 档存在 6h/14h 分支、Sacred Amulet 提供 15% 加成、按 PVP/PVE/Season 价格选品、固定物品、价格覆盖、类别排除、仪式跟踪和配方目录。

这些是规则来源，不是永久常量。游戏更新可能改变阈值、概率、武器基础价值或特殊配方，因此全部进入带来源和生效时间的 `cultist_rule_sets`。

### CR-FR-001 版本化规则集

初始候选规则表：

| 基础价值范围 | 计时 | 解释 |
|---|---:|---|
| 0–10,000 | 2h | 普通奖励 |
| 10,001–25,000 | 3h | 普通奖励 |
| 25,001–50,000 | 4h | 普通奖励 |
| 50,001–100,000 | 5h | 普通奖励 |
| 100,001–200,000 | 8h | 普通奖励 |
| 200,001–350,000 | 12h | 普通奖励 |
| 350,001–399,999 | 14h | 高价值奖励 |
| >= 400,000 | 6h 或 14h | 外部来源称 25% 为任务/藏身处需求分支；不得显示为保证 |

规则集必须保存来源 URL、证据日期、置信度和状态。若规则过期，规划仍可运行，但必须显示“规则可能已过时”。

### CR-FR-002 基础价值

- 首选同一 catalog revision 的 `basePrice`/官方等价字段；
- UI 必须把“基础价值”和“购买成本/回收价”分开；
- 不得用跳蚤价代替基础价值；
- 如果基础价值缺失，不得按 0 参与达到阈值；
- 武器基础价值计算仍有公开不确定性，v1 默认排除武器，用户手动启用时显示警告；
- 组合结果保存每件物品的基础价值证据和 catalog revision。

### CR-FR-003 加成物品

初始规则支持 Sacred Amulet 的 15% 总价值加成并记录消耗 1 次。加成是否按单件舍入、总和舍入，以及藏身处技能是否改变加成，必须由规则集明确；在该细节完成数据验证前，不得开始实现加成计算。无有效规则时只能关闭加成或要求手工输入，不能猜测。

### CR-FR-004 手动组合

- 活跃槽位为 1–5；
- 允许重复 item id；
- 每个槽位可固定，自动优化不得替换固定项；
- 显示基础价值、加成后价值、成本、超额、缺口、档位和可能计时；
- 用户可为本次计划覆盖价格，覆盖值只属于计划，不写回市场快照；
- 自有物品可按“沉没成本 0”或“机会成本”两种策略计算，结果必须标明策略。

### CR-FR-005 精确组合优化

给定候选集合、目标阈值、最多 5 件、固定项、重复上限和价格策略，求解目标按严格字典序：

1. 达到或超过目标阈值；
2. 最小总获得成本；
3. 最小阈值超额；
4. 最少需购买实例数；
5. 以 item id 和数量稳定打破平局。

不得像外部参考实现一样从若干低成本候选中随机返回一个方案。本项目要求相同输入、相同 generation、相同规则集得到相同结果。可提供“下一方案”，但它必须是有稳定排序的备选解。

### CR-FR-006 候选过滤

支持：

- 类别和具体物品排除；
- 玩家跳蚤等级与商人等级；
- 最低报价深度；
- 价格缺失排除；
- 默认排除武器及已知规则不可靠类别；
- 固定物品优先于普通模块排除，但不能绕过全局禁用而不告警。

筛选结果要返回各原因的排除数量，不能只显示“无方案”。

### CR-FR-007 成本策略

至少提供：

- `flea_last_low`；
- `flea_avg_24h`；
- `trader_cash`（玩家等级约束）；
- `minimum_complete_acquisition`（调用共享递归 Economy 服务）；
- `manual_override`；
- 自有物品的沉没成本/机会成本策略。

同一方案只能绑定一个明确策略和 generation。缺价不得按 0；partial 路线不得被称为最低成本精确解。

### CR-FR-008 模式隔离

PVE、PVP、PVPS 的价格、计划、仪式和历史分别保存。规则集可跨模式共享，也可声明只适用于特定模式。切换模式不得保留不兼容的价格覆盖或静默重价旧计划。

### CR-FR-009 仪式跟踪

用户可把当前计划转为实际仪式记录，并确认游戏显示的真实计时。记录包括：

- 模式、开始/预计结束/实际完成时间；
- 祭品和当时的基础价值/成本快照；
- 加成和规则版本；
- active/completed/cancelled；
- 奖励物品、数量及完成时估值；
- 备注。

默认每个模式最多一个 active 仪式；若游戏实际规则不同，需在实现前确认。提醒只使用本地系统通知并可关闭；应用未运行时能否提醒取决于后续选择的后台运行方式。

### CR-FR-010 历史洞察

只对用户实际登记且数值完整的记录计算：总投入、平均投入、奖励价值、净回报、ROI、盈利率、常见奖励，以及同一组合的使用次数/平均结果。缺失奖励价的记录保留在完成数中，但不进入价格汇总分母。

历史统计必须注明样本量，不能把个人小样本推断为游戏概率。

### CR-FR-011 固定配方

固定配方与阈值优化是同模块内两个不同用例：

- 每个配方保存祭品、已知奖励、适用模式、一次性/重复性说明、来源、最后验证时间和 `active|warning|retired`；
- 过期或社区报告失效的配方必须显著警告；
- 固定配方不得进入普通最低成本 DP/CP-SAT 候选；
- v1 只维护本地审阅后的配方目录，不实现匿名社区提交、投票或云端审核后台。

### CR-FR-012 分享、导入与导出

支持带 schema version 的本地 JSON/Markdown 导出和可选短码。导入必须重验 item id、模式、规则集、generation 和槽位数；旧价格只作为历史证据，不自动替换当前价格。

### 15.3 CultistPlan 合同（概念）

```json
{
  "schemaVersion": 1,
  "planId": "uuid",
  "dataContext": {
    "gameMode": "pve",
    "catalogRevision": "...",
    "economyGeneration": "...",
    "cultistRuleSet": "..."
  },
  "targetBaseValueRUB": 400000,
  "pricePolicy": "minimum_complete_acquisition",
  "ownedItemPolicy": "opportunity_cost",
  "bonus": {"type": "none", "percent": 0, "rounding": "ruleset"},
  "items": [{"itemId": "...", "quantity": 1, "pinned": false}],
  "totals": {
    "baseValueRUB": 0,
    "adjustedBaseValueRUB": 0,
    "acquisitionCostRUB": 0,
    "overageRUB": 0
  },
  "tier": {"id": "...", "possibleDurationsMinutes": [360, 840]},
  "optimality": "proven|not_proven"
}
```

## 16. 未来多入口蓝图（不属于 CLI v1）

本节只记录 M7 之后可能恢复的多入口产品形态，不能用作 CLI v1 的实施或验收范围。CLI v1 的唯一入口是终端命令；旧 WebUI 继续只存在于冻结的 `projects/legacy/` 中。

| 用例 | WebUI | CLI | Windows 伴随进程 |
|---|---|---|---|
| 数据刷新/健康 | 完整 | 完整 | 只读状态 |
| 物品搜索/策略 | 完整 | 完整 | 快捷查询 |
| 配装/敏感性 | 完整 | 完整 | 不提供 |
| 市场雷达/比较/差价 | 完整 | 数据与筛选完整，图表文本化 | 不提供 |
| 指定图片识别 | 上传/诊断 | 完整 | 完整 |
| 实时屏幕捕获/空间覆盖层 | 配置与状态 | 启停/诊断 | 唯一执行者 |
| 仪式规划/跟踪 | 完整 | 完整 | 可显示到期通知 |

“完整”指业务输入、计算和输出等价，不要求 CLI 绘制图表，也不要求 WebUI 拥有全局热键。

## 17. 未来 HTTP API 草案（不属于 CLI v1）

如果 M7 之后另行批准 WebUI/服务化，可重新评审下列版本化路径。新版 CLI 包不得预先实现这些路由，也不得为当前 `/api/*` 建兼容适配器：

- `/api/v2/system/*`：状态、能力、作业、心跳、关闭；
- `/api/v2/data/*`：刷新、generation、健康、迁移；
- `/api/v2/catalog/*`：搜索、物品、关系；
- `/api/v2/loadout/*`：武器、增量、头部、敏感性、结果；
- `/api/v2/market/*`：雷达、比较、差价；
- `/api/v2/scanner/*`：识别、候选、校准、诊断；
- `/api/v2/cultist/*`：规则、计划、优化、仪式、配方、统计。

未来每个响应应包含 `schemaVersion`、`capabilityVersion` 和相关上下文。能力协商继续失败关闭；新前端不得在旧后端上猜测字段。

## 18. 错误合同

所有入口共享稳定错误结构：

```json
{
  "error": {
    "code": "economy_generation_mismatch",
    "message": "本地化用户提示",
    "retryable": false,
    "details": {},
    "correlationId": "uuid"
  }
}
```

至少区分：输入无效、资源缺失、generation 不匹配、规则过期、权限不足、上游限流、作业冲突、用户取消、超时、部分结果、识别不支持和数据库迁移失败。

## 19. CLI v1 clean-room 实施路线

旧版 `projects/legacy/` 在全部阶段保持冻结。新版不得拆分旧 `WebState`、改写旧 `/api/*`、替换旧导航或通过适配器把旧源码接进新项目；需要比较时，只启动独立旧进程或读取已批准的冻结输出。

### M0：冻结需求、目录和金样本

- 完成新旧子项目物理分离、功能一致性矩阵、精确合同和 selected decisions；
- 记录旧版测试、静态检查、受管文件聚合 hash 与 CLI 黑盒入口 hash；
- 为关键数值、缺失语义和身份隔离建立独立手算 fixture；
- 独立审查关闭所有 Blocking。

退出条件：`docs/development/m0-acceptance.md` 的命令、hash、允许差异和审查关闭记录均可复查。

### M1：CLI、SQLite 与只读旧资源导入

- 在 `projects/cli/` 独立建立包、命令解析、错误/JSON 输出和固定运行路径；
- 建 migration runner、跨进程写锁、短事务与 schema 状态检查；
- 旧资源先 dry-run，只有显式 `--apply` 才写入；不删除或改写源文件；
- M1 只导入批准白名单中的 Catalog 与全局禁用项；其他文件报告为 ignored/deferred。

退出条件：无 legacy import；重复导入不增加业务行；并发写、损坏输入、迁移中断和路径越界安全失败。

### M2：共享 Catalog、Economy 与 Progression

- 在新包中独立实现物品关系、价格证据、递归路线、手续费、回收与玩家进度；
- 按模式原子发布 generation，不与旧模块在线连接；
- 通过手算 oracle 和批准的旧版黑盒结果比较。

退出条件：需求 1 与共享数据合同通过，模式/身份/缺失值无交叉。

### M3：配装工作台

- 独立实现从零优化、官方默认预设增量、拆件回收、替代件与全树重验、敏感性和头部兼容；
- 所有长计算在前台执行，Ctrl+C 取消；只对合同明确支持的操作返回 partial。

退出条件：需求 2、3 与配装补充合同的 golden 全部通过。

### M4：市场情报

- 独立实现单模式 Radar 和差价速查。
- 各模式使用独立行情，缺价不补零，不跨模式回退。

退出条件为需求 9 通过，包括参考价切换、历史统计和两种差价分析。

### M5：仪式规划 CLI

- 实现规则集、手动/最低成本组合、配方、导入/克隆、开始/取消/完成和冻结历史；
- 社区提交、云短码和未经证实的自动加成不在本阶段。

退出条件：需求 6 的手算用例、模式隔离、固定/重复项、缺价、取消和历史统计全部通过。

### M6：本地图片物品识别 CLI

- 只读取用户显式提供的本地图片；实现候选、歧义、纠正记录和隐私诊断导出；
- 不实现屏幕捕获、DPI 校准、全局热键、覆盖层或常驻进程。

退出条件：需求 5 的图片集、隐私、阈值版本、纠正隔离和无网络查询通过。

### M7：CLI v1 全量验收与打包

- parity matrix 每行有测试或批准差异；依赖扫描无 legacy 路径；
- 所有迁移、备份、恢复、失败和重放门禁通过；
- 产物只包含 CLI，不声明未来桌面/WebUI 能力。

退出条件：CLI v1 完成定义全部满足。旧存储和旧项目的移动/删除仍需另行明确授权。

## 20. 验收策略

### 20.1 CLI v1 架构与数据验收

- 一级模块无互相内部导入；同一用户用例只有一个 application command/query；
- 数据库只有一个 migration head；每张表只有一个 writer；
- 多个 CLI 进程并发时，跨进程写锁只允许一个迁移/写事务，超时返回稳定 `database_busy`；
- 每个 active economy generation 的必需资源完整，同一请求的价格、路线和标签可追溯；
- `PresentationContext.locale` 不改变数值结果 ID 或 hash；
- PVE/PVP/PVPS 无交叉；缺失、0、负数、NaN、非整数 RUB 和孤儿引用均有测试；
- 新项目源码、依赖、测试和运行时均不读取 legacy Python 包。

### 20.2 CLI v1 回归验收

- 需求 1–4 的新合同测试通过；旧版套件只用于证明冻结基线未损坏；
- 新旧实现对批准 fixture 的规范化语义一致，或差异有正式需求号；
- 人类输出和 `--format json` 使用同一 application result；
- 数据库中途失败、Ctrl+C、并发写、备份恢复和旧 generation 重放有恢复测试；
- 只在本机 Windows/Python 支持矩阵与已声明性能门槛上验收，不外推到未测环境。

### 20.3 物品识别 CLI 验收

- 自建英文名称文字图、缩放、轻微旋转、低对比、相似文字歧义、未识别、过期数据和用户纠正用例；
- 图标 provider 不属于 CLI v1；不得用仅有图标识别测试冒充 OCR-first 已完成；
- 原始图片默认不复制、不保存；诊断包默认仅含 hash、尺寸、候选和脱敏阶段信息；
- 关闭网络后仍可使用已发布 Catalog/Economy generation；
- 阈值未由版本化测试集签署前，结果只能是 `ambiguous` 或 `not_found`，不能标 `accepted`。

### 20.4 仪式规划 CLI 验收

独立手算至少覆盖：

1. 1 件物品精确达到阈值；
2. 5 件重复物品为最低成本；
3. 固定 2 件后补齐剩余 3 槽；
4. 最低成本相同但超额不同的稳定平局；
5. `lastLowPrice` 与 `avg24hPrice` 选择产生不同解；
6. 商人等级不足；
7. 低报价深度排除后无解；
8. 缺基础价值和缺成本分别报错；
9. 350,001 与 400,000 边界；
10. 加成的舍入边界；
11. PVE/PVP/PVPS 模式隔离；
12. 完成仪式后按跳蚤/商人估值的 ROI；
13. 缺奖励价不进入价格统计分母；
14. 过期/警告配方不伪装为有效保证。

## 21. 分阶段关闭的证据与参数

所有议题已有默认方向；以下参数在对应里程碑前按保守默认执行，不再允许实施者临时猜测：

1. **仪式加成公式**：可靠证据关闭前禁用自动加成，结果要求用户输入游戏显示的实际阈值；M5 前用 1 RUB 边界 fixture 签署公式版本。
2. **仪式 active 数量**：每个游戏模式最多一个 active；开始时使用游戏显示时长，UTC 保存。
3. **自有物品默认成本**：默认使用当前机会成本，沉没成本 0 只能由显式参数选择。
4. **识别语言**：M6 首版英文；中文名称仍可用于 Catalog 查询，但不承诺中文 OCR。
5. **识别资源**：仅使用自建 OCR/模板资源；阈值基准完成前不产生 `accepted`。
6. **桌面能力**：捕获、DPI、热键、覆盖层、通知和伴随进程全部属于 Future desktop，不阻塞 M0–M7。
7. **外部进度服务**：CLI v1 不接入。
8. **旧存储退役**：M7 只报告清单，本文不授权移动或删除。
9. **数据库备份**：每次 schema version 变化前备份，保留最近 3 份；恢复前再保存当前库。
10. **仪式规则来源**：CLI v1 使用版本化只读内置规则并允许用户复制成自建规则；不联网更新。

## 22. CLI v1 代码目录目标

目录名是建议，不是立即重命名指令：

```text
projects/cli/src/tarkov_optimizer_cli/
  platform/
    db/ catalog/ economy/ progression/ progress/ cancellation/ export/ settings/
  modules/
    data_hub/
    loadout/
    market/
    scanner/
    cultist/
  adapters/
    tarkov_dev/ image_files/
  presentation/
    cli/
```

每个业务模块内部可按 `domain/ application/ dto/` 划分；只有在模块足够复杂时再细分，避免为了目录形式制造空壳。

## 23. 两条独立完成定义

### 23.1 CLI v1 完成定义

- 五个一级模块的边界与本文一致；
- 所有结构化事实由同一 SQLite 数据库和 migration 管理；
- 现有需求 1–4 无未经批准的行为回归；
- 两个新增 CLI 模块通过各自验收，不依赖复制旧版或外部源码/资源；
- 新版只有 CLI presentation，不包含 HTTP、WebUI 或伴随进程；
- 新旧存储迁移、备份和恢复已经真实验证；
- 旧存储是否删除由单独授权决定；
- 文档、能力版本、测试和运行行为一致。

### 23.2 Future desktop/WebUI 完成定义

Future desktop/WebUI 是 CLI v1 之后的独立项目，必须重新立项与验收。届时才评估 HTTP/IPC、浏览器、DPI、多显示器、捕获、全局热键、覆盖层、通知和伴随进程；这些项目不进入 CLI v1 的完成率，也不能用 CLI v1 的发布暗示已支持。
