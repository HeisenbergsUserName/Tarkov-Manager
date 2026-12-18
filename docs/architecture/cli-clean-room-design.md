# Tarkov Optimizer 纯 CLI clean-room 重构设计

状态：实施基线草案 1.0
适用范围：`projects/cli/`
旧版证据：`projects/legacy/`（只读）

## 1. 目标

新版从已经确认的产品行为、数据合同和独立样例重新实现，不从旧版 Python 代码派生。首个可交付版本必须：

1. 只提供 CLI，不包含 HTTP、WebUI、浏览器静态资源、GUI、全局热键、覆盖层或常驻服务；
2. 完整覆盖旧版业务能力，而不是完整复刻旧版界面和进程结构；
3. 新增“仪式规划”和“本地图片物品识别”两个互不重叠的模块；
4. 所有业务模块共用同一个 SQLite 数据库，但每张表只有一个明确写入者；
5. PVE、PVP、PVPS、语言、价格批次和结果身份严格隔离；
6. 网络刷新、批量计算、导出和迁移写入都必须由用户显式执行。

## 2. 非目标

- 首版不移植旧 WebUI。原页面能力改为 CLI 子命令、表格输出及 JSON/Markdown 导出。
- 首版 Scanner 不直接捕获游戏画面，只读取用户提供的本地图片。实时捕获、热键和浮窗属于后续桌面组件。
- 首版不提供云同步、远程短码、账户系统或遥测。
- 不在重构时改变需求 1–4 的公式、缺失值语义、模式隔离或稳定排序合同。

## 3. 需求来源优先级

发生冲突时按以下顺序处理：

1. 用户已明确的范围：纯 CLI 首版、clean-room、新旧子项目隔离；
2. `docs/requirements/contracts/` 中需求 1–4 的正式行为合同；
3. `docs/decisions/selected-decisions.md` 中对合同未规定部分作出的方案选择；
4. `docs/requirements/designs/` 中的详细行为与验收规则；
5. 本文的模块边界与 CLI 约束；
6. `projects/legacy/` 的黑盒输出与冻结测试证据。

已选议题不能静默推翻需求 1–4 的既有合同。若确实需要改变旧行为，必须另建变更记录，说明用户可见影响、数据迁移和 golden 差异，而不能只修改实现。

旧源码结构、内部类名、旧 HTTP 路由和 WebState 行为不属于新版设计依据。

## 4. 目标分层

```text
CLI commands
    ↓ 只负责参数、提示、表格和退出码
Application use cases
    ↓ 每个用户动作一个明确命令或查询
Domain modules
    ↓ Catalog / Economy / Progression / Loadout / Market / Scanner / Ritual
Infrastructure
    ↓ SQLite / upstream adapters / image providers / export / clock / filesystem
```

依赖方向只能向下。领域模块不得导入 CLI、SQLite 实现或另一个领域模块的内部类型；跨模块只传稳定 ID、对应的 Computation/Presentation context 和版本化 DTO。

## 5. 模块所有权

| 模块 | 唯一负责 | 可以读取 | 不得负责 |
|---|---|---|---|
| Catalog | 物品身份、名称、类别、槽位、兼容关系、别名 | 上游物品资料 | 价格、玩家进度、具体方案 |
| Economy | 商人/跳蚤/易货报价、获得路线、出售净收入、手续费证据 | Catalog ID、玩家可用性查询 | 配装目标、市场排名、仪式规则 |
| Progression | 玩家等级、商人等级、任务解锁、资料版本 | Catalog 中的任务/商人 ID | 保存业务模块自己的方案 |
| Loadout | 从零配装、默认预设增量、拆件回收、敏感性、头部兼容 | Catalog、Economy、Progression | 市场排名和识别 |
| Market | 单模式雷达、差价速查、历史分析 | Catalog、Economy | 重新实现价格公式 |
| Scanner | 从图片得到候选物品 ID、置信度、识别诊断 | Catalog 别名/图像资源；结果阶段查询 Economy | 自己计算价格、模拟输入或操作游戏 |
| Ritual | 仪式规则、候选过滤、最低成本组合、配方、计时与统计 | Catalog、Economy、Progression | 自己抓取市场价格或识别图片 |
| Platform | 设置、三个 context、数据库迁移、前台进度、导出、日志 | 所有模块公开结果 | 拥有任何领域公式或持久 Job Service |

## 6. CLI 命令面

命令名称描述用户动作，不暴露旧版页面或内部函数：

```text
tarkov about
tarkov doctor
tarkov db init|status|migrate|backup|restore
tarkov data import-legacy|search|disable|enable|reload
tarkov data refresh catalog
tarkov data refresh economy --mode <pve|pvp|pvps>
tarkov profile show|set|list
tarkov price route|sell
tarkov loadout optimize|preset|reprice|substitute|sensitivity|head
tarkov market radar|price-gap
tarkov scan image
tarkov scan correction add|list
tarkov scan diagnostics export
tarkov ritual optimize|recipe|import|clone|start|cancel|complete|history
tarkov result show|list|save|export
```

单模式数值命令必须回显 `ComputationContext`：模式、Catalog revision、该模式的 Economy generation、Profile revision、规则版本、命令参数和结果 ID。语言与终端格式属于 `PresentationContext`，不进入数值结果 ID。纯搜索与健康检查只携带必要身份。

CLI v1 不提供持久 Job Service、轮询 token 或 TTL。长命令在前台执行，以结构化 phase 事件报告进度；Ctrl+C 将当前操作标为 `cancelled`。只有合同声明 `supports_partial=true` 的敏感性/批量分析可以返回明确标注的 partial，其余操作取消后不发布业务结果。Future service 才重新评估 job supersede、token 与 TTL。

## 7. SQLite 数据边界

数据库默认位于 `projects/cli/var/tarkov_optimizer.db`，可通过显式 CLI 参数为便携测试指定路径；正式用户配置首版不开放任意路径。

建议表组：

- `platform_*`：schema 版本、迁移记录、设置、导入记录、结果索引；
- `catalog_*`：items、names、aliases、categories、slots、relationships、revisions；
- `economy_*`：generations、quotes、barters、fees、route evidence、price history；
- `progression_*`：profiles、trader levels、task states、profile revisions；
- `loadout_*`：plans、immutable results、sensitivity summaries；
- `market_*`：saved analyses、filter presets、history aggregates；
- `scanner_*`：resource versions、calibrations、user corrections、diagnostics metadata；
- `ritual_*`：rulesets、recipes、plans、active rituals、reward records。

每次 CLI 启动都是短生命周期进程，因此并发由数据库同目录的两级跨进程锁实现，而不是假设存在主服务：

- 任何会打开 SQLite 连接的命令，先为整个连接生命周期取得共享 `maintenance` 锁；`db restore` 取得独占 `maintenance` 锁，因此可以确认其他 CLI 的读写连接都已关闭；
- 共享/独占 maintenance 锁默认等待 5 秒；活动读者或写者未退出时，restore 稳定返回 `database_busy`、退出码 5，不强制结束其他进程；
- 普通写命令在共享 maintenance 锁内再取得同一个排他 `writer` 锁，锁顺序固定为 maintenance → writer，避免死锁；

- migration、导入发布、刷新发布、资料修改、结果保存和恢复在进入写事务前必须取得同一排他锁；
- 锁文件记录 PID、启动时间和随机 nonce；只有确认 PID 已不存在且数据库无活动事务时才按恢复流程处理陈旧锁；
- 默认等待 5 秒，超时返回 `database_busy` 与退出码 5，不偷取仍存活进程的锁；
- 取得锁后仍使用 SQLite `busy_timeout=5000`、WAL 与短事务；崩溃依赖 SQLite 回滚，临时文件不成为 active 指针；
- 只读命令不取写锁，但只能读取已发布 revision/generation；
- Ctrl+C 在事务提交前回滚，在原子发布完成后不得把已成功数据标成取消。

恢复不直接把备份文件裸覆盖到一个正在使用 WAL 的主库。独占 maintenance 锁内先 checkpoint 当前库并关闭连接，再从已校验备份通过 SQLite backup API 建立独立临时库；清除已经确认无连接的旧 `-wal/-shm` sidecar 后才原子替换主库。替换后重新启用 WAL 并校验；失败时以恢复前备份执行同样流程自动换回。

逐表 writer、可读者与事务入口见 [`database-ownership.md`](database-ownership.md)。外部工具和未来伴随组件不能直接写库。

## 8. 旧资源导入

`tarkov data import-legacy` 只读取用户明确给出的旧版目录：

1. 扫描白名单：`items/**/*.json`（Catalog，必选）与 `config/disabled_items.json`（全局策略，可选）；
2. 计算文件 hash，建立只读 staging 清单；
3. 按数据域校验必需字段、引用和模式；
4. 输出 dry-run 报告；
5. 用户再次执行 `--apply` 后写入新数据库；
6. 相同 hash 重复导入不新增业务记录；
7. 同一 item id 内容完全相同时去重；内容、稳定身份或整数数值不一致时零容忍阻塞，不按文件时间猜测；
8. `config/optimizer_prices*.json` 与 `config/acquisition/**` 在 M1 报告为 `deferred_to_m2`，`output/**` 一律默认 `ignored`；
9. 任何冲突均进入报告，不修改或删除旧文件。

M1 不导入任何 `output/` 文件。用户保存结果只有在相应业务模块完成并发布版本化导入 schema 后，才能通过单独显式命令作为历史记录导入。

## 9. 结果与错误合同

- 人类输出写 stdout；结构化结果使用 `--format json`；警告和错误写 stderr。
- 成功退出码为 0；参数/验证错误为 2；数据不可用为 3；外部服务失败为 4；并发/资源冲突为 5；内部错误为 10。
- 缺失价格、缺失关系或过期数据不得变成 0。
- 保存结果不可原地改写；重价或重算创建带父结果 ID 的新版本。
- 排序必须有稳定最终键，语言和数据库插入顺序不得改变数值选择。

## 10. clean-room 实施方法

1. 在开始每个功能前，从需求文档写出输入、输出、不变量、失败状态和手算样例。
2. 先写面向行为的测试，再写新实现；测试不得导入旧包。
3. 需要比对旧版时，只通过旧 CLI、已保存 JSON 或独立 golden manifest 观察结果。
4. 新包的依赖声明、导入图和 CI 检查必须拒绝 `projects/legacy` 路径。
5. 评审时使用功能一致性矩阵，不用文件名或行数相似度证明完成。

## 11. 实施里程碑

| 里程碑 | 交付 | 退出条件 |
|---|---|---|
| M0 | 目录拆分、决策冻结、设计和独立审查 | 无阻塞审查问题；旧版仍可原地运行测试 |
| M1 | CLI 外壳、路径、SQLite、迁移框架、旧资源 dry-run 导入 | 新旧包零依赖；迁移可重复；错误码稳定 |
| M2 | Catalog、Economy、Progression | 手算路线与模式隔离合同通过 |
| M3 | Loadout 全能力 | 需求 1–3 的 golden 与独立测试通过 |
| M4 | Market 全能力 | 单模式行情和差价速查合同通过 |
| M5 | Ritual CLI | 规则证据、最低成本和历史冻结合同通过 |
| M6 | Scanner 图片 CLI | 无截图落盘默认、候选阈值和诊断合同通过 |
| M7 | 全量验收与打包 | parity matrix 无未解释缺口；旧版退役另行授权 |

## 12. 发布门禁

- Ruff、mypy、pytest 全部通过，分支覆盖率目标不低于 95%；
- 金额公式有手算 oracle，迁移有重复执行和中断恢复测试；
- CLI 人类输出和 JSON 输出使用同一应用结果，不重复计算；
- 中英文仅影响展示，稳定 ID、数值和排序不变；
- 网络、导出、迁移写入均有显式动作；
- 任何新模块可关闭，且不影响已经完成的需求 1–4；
- 新项目依赖树和源码扫描中不出现 legacy 包或路径。
