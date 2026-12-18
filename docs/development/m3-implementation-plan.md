# M3 Loadout 全能力实施计划

状态：计划基线 1；尚未开始实现，也不是 M3 完成声明。

本文把[需求 2](../requirements/contracts/requirement-02-preset-incremental-build.md)、[需求 3](../requirements/contracts/requirement-03-multi-objective-sensitivity.md)、[需求 8](../requirements/contracts/requirement-08-loadout-core-and-head.md)及其详细设计转换为纯 CLI clean-room 实施任务。需求 1 的获得成本和出售证据是输入合同，不在 Loadout 内重新实现。

## 1. 目标与范围

M3 交付一个独立 Loadout 模块，覆盖：

- 从零武器配装优化；
- 游戏官方 `defaultPreset` 水合、基线验证、锁定和增量改装；
- 安装实例级树差异、采购清单、拆件回收和净改装预算；
- 完整树重验、重价、替代件和显式违规保存；
- 预算与后坐力权重敏感性；
- 独立的头部装备兼容组合；
- 不可变结果、父结果身份、JSON/human 同源投影和前台取消。

首版仍是短生命周期 CLI。旧设计中的 HTTP 路由、WebUI、后台 job、轮询 token、supersede、TTL 和浏览器验收不进入 M3；它们不是 CLI 业务缺口。M3 不读取 `projects/legacy/src`，不复制旧测试、fixture、对象布局或求解器代码。

## 2. 前置门禁

开始业务实现前必须确认：

1. M2 的 Catalog、Economy、Progression、递归获得路线、出售证据和 Profile revision 已完成并通过各自门禁；
2. Loadout 只消费公开、冻结的 Catalog/Economy/Profile DTO 或 repository 投影；不得查询 `evidence_json` 推断业务字段；
3. 当前 mode 的 Catalog revision、Economy generation、可选 Profile revision 和规则版本共同进入 ComputationContext；
4. 全局禁用项只有 `platform_settings` 是写入源，Loadout 只读取解析后的禁用 ID；
5. 金额、数量、属性系数和求解目标已有明确整数缩放及溢出上限；浮点显示值不能直接进入求解身份；
6. 下文 M3-00 的首批 golden 均已手算、登记 manifest 并通过设计验证器。

任何前置能力仍以手工 CLI 参数临时代替正式证据时，只能作为测试探针，不能宣称 M3 完成。

## 3. 不可违反的合同

1. `loadout` 命令不联网；数据不足时提示用户显式执行 `data refresh ...`。
2. 兼容、必选槽、冲突、全局禁用、玩家可用性、共享采购容量、属性门槛、预算和锁定都是硬约束。
3. 新增配件缺少完整获得路线时不能按 0 成本进入合法最优树。允许无价策略只能按需求 1 的 partial 语义工作。
4. 商人回收缺失时，出售利润视图保持 unavailable；只有 Loadout 的保守预算抵扣可以贡献 0，并必须带 `missing_recovery_quote` 警告。这不是把缺失价格改写为真实 0 报价。
5. `defaultPreset` 是唯一增量基线。自定义树、当前树、其他 API preset 和已保存结果不能静默替代。
6. 基线按安装实例和完整路径标识；最终武器树继续保持同一 item ID 最多一个。重复基线实例逐个拆除、回收，不得集合化丢失。
7. 增量模式严格最大化既有性能分数；只有主性能完全相同时，才能依次减少未定价采购、降低净成本并稳定结构。不得恢复最低成本或最少改动目标。
8. 普通从零优化不能注入需求 3 的默认预设联合拆解来源。联合拆解只属于敏感性及其选择、派生和重验路径。
9. 敏感性只有 OPTIMAL 且采购证明完整的点可证明精确分界。FEASIBLE、UNKNOWN、超时、取消或候选截断必须诚实标记 `partial` / `not_proven`。
10. CLI 人类输出与 JSON 使用同一不可变 application result；locale 和终端格式不进入树、方案或结果身份。

## 4. 目标分层与唯一 writer

```text
loadout CLI handlers
    → Loadout application services
        → pure tree / validation / optimization / sensitivity domains
            → Catalog, Economy, Progression read models
            → Loadout repositories and solver adapter
```

建议职责：

| 组件 | 唯一职责 | 禁止行为 |
|---|---|---|
| `LoadoutCatalogProjection` | 把一个 Catalog revision 投影成不可变槽位、冲突、类别和属性事实 | 读取价格或写库 |
| `LoadoutEconomyProjection` | 取得正式路线、容量、回收和手续费证据 | 重写 Economy 公式或跨 mode 回退 |
| tree domain | 安装路径、实例树、属性汇总、差异和工作步骤 | SQL、CLI 输出、求解器状态 |
| solver domain/adapter | 建模、整数安全、严格目标、停止信号和证明状态 | 联网、保存结果、展示本地化名称 |
| application services | 固定 context，编排求解、重验、替代、重价和敏感性 | 隐式刷新、直接拼接领域 SQL |
| `LoadoutResultRepository` | `loadout_plans/results/sensitivity` 的唯一 writer | 改写 Catalog/Economy/Profile 数据 |
| `ResultRepository` | 通用不可变结果索引与显式保存/导出协作 | 重新计算 Loadout 业务公式 |

领域层只能交换稳定 ID、安装边、冻结 route/batch/recovery DTO 和 context identity。

## 5. 核心身份与结果模型

### 5.1 安装实例

安装实例最少包含：

```text
instanceId = hash(root item id + ordered parent path + slot id + child item id + occurrence)
path = root / parent-slot:child / ...
```

路径使用稳定 ID，不使用名称。基线允许同 item ID 多实例，`occurrence` 只在同一路径来源确有重复时确定性编号。最终树以安装边排序并验证 item ID 唯一性。

### 5.2 方案身份

`solutionId` 由规范化安装边结构签名产生，不包含：locale、标签、预算点角色、求解顺序、墙钟时间或价格。`resultId` 另外绑定完整 ComputationContext、规则版本、请求、solutionId、采购批次账本和 recovery quote-set identity。

重价或重算创建新 `resultId` 并保存 `parentResultId`；旧结果保持只读。相同结构在不同预算点复用 solution，但每个点仍保留自己的状态、成本、证明和角色。

### 5.3 唯一采购批次账本

所有总价只从点级 `procurementBatches` 汇总。树节点只引用 `procurementBatchId` 和所获实例，不携带可被重复相加的整批价格。独立路线批次与官方预设拆解批次使用同一版本化账本接口；来源种类不同但合计规则一致。

## 6. 任务依赖图

```text
M3-00 fixtures / field contract
  ├─ M3-01 schema + repository
  ├─ M3-02 tree identity + properties
  ├─ M3-03 Catalog projection + validation
  └─ M3-04 Economy/Profile projection
       ↓
M3-05 default preset hydration ── M3-06 from-zero solver
       ↓                              ↓
M3-07 diff + locks             M3-08 full-tree revalidation
       └──────────────┬───────────────┘
                      ↓
              M3-09 incremental solver
                      ↓
              M3-10 joint preset procurement

M3-08 → M3-11 substitute / M3-12 head / M3-13 reprice-save
M3-06,09,10 → M3-14 budget sensitivity → M3-15 weight sensitivity
M3-14,15 → M3-16 deadline-cancel-partial → M3-17 CLI
all → M3-18 end-to-end acceptance
```

## 7. 原子任务

| ID | 可独立交付任务 | 依赖 | 写入者 | 独立验收 oracle |
|---|---|---|---|---|
| M3-00 | 签署字段清单、整数缩放、请求/结果 schema 和首批 golden | M2 合同 | 无 | manifest hash；所有期望由手算给出 |
| M3-01 | 可重复 migration：`loadout_plans`、不可变 `loadout_results`、`loadout_sensitivity` 与必要 child tables/index/FK | M3-00 | migration runner | vN→vN+1 只执行一次；中断不推进；restore/foreign key 通过 |
| M3-02 | frozen 安装实例、树、规范化边、solution/result identity、属性整数汇总 | M3-00 | 无 | 输入/插入/locale 顺序变化不改 identity；路径不同即不同实例 |
| M3-03 | Catalog revision 投影与完整树校验：allowed/excluded、required、item/category/slot conflict、全局禁用、最终 item 唯一 | M3-02 | 无 | 手写小图正常/孤儿/跨槽冲突/必选槽/父级替换后代均有稳定诊断 |
| M3-04 | Economy/Profile 只读投影：获得路线、共享容量、最高合法回收、手续费、玩家可用性 | M3-00 | 无 | mode/generation/profile 不匹配失败关闭；缺价不补零；回收 0 贡献带原因 |
| M3-05 | 仅 `defaultPreset` 的扁平多重集水合、合法树稳定重建、直接整套获得路线投影 | M3-02～04 | 无 | 多解重建稳定；重复实例保留；弹匣/枪膛空；无整套路线不伪装逐件路线 |
| M3-06 | 从零求解模型：可达图、全部硬约束、完整成本、共享容量、现有权重分数和严格平局 | M3-02～04 | 无 | R8 小图得到唯一手算最优；预算正好可行、少 1 RUB 无解；跨分支限额不超用 |
| M3-07 | 基线/最终树差异、祖先触发原因、锁定路径/子树和确定性拆装步骤 | M3-03、05 | 无 | kept/removed/added/replaced/moved 不重叠；先拆后代、再父件、最后安装 |
| M3-08 | 固定结构全树重验服务：结构、路线、容量、预算、属性和 context freshness | M3-03、04、06 | 无 | 保存、打开、重价、替代前使用同一 validator；过期结果只读且不能冒充当前有效 |
| M3-09 | 增量模型：实例复用、新增采购、商人默认回收、可选跳蚤名额、净预算、锁定和严格性能目标 | M3-05、07、08 | 无 | 手算 incremental purchase/recovery/net；负净成本保留；重复基线实例逐个处理 |
| M3-10 | 敏感性专用官方预设联合拆解来源、双实例池、唯一批次账本和联合容量 | M3-05、06、09 | 无 | 一个预设一次购买供给两节点，剩余只回收一次；套利净成本截断 0；普通 optimize 不见此来源 |
| M3-11 | 替代件枚举、完整树应用模拟与逐候选拒绝原因 | M3-08 | 无 | 局部属性更好但整树冲突的候选必须被拒绝并定位原因 |
| M3-12 | 独立头部装备组合：头盔、附件递归闭包、面罩/眼部/耳机冲突 | M3-03、04 | 无 | 头部 golden 的合法链唯一；拒绝原因完整；不进入武器树 |
| M3-13 | 重价、显式违规保存、不可变结果和父结果协调 | M3-01、08、11 | `LoadoutResultRepository` + 通用 Result facade | 普通优化不出超预算；仅手改完整树加 flag 可存 `valid=false`；旧结果不改写 |
| M3-14 | 预算轴、full/incremental 参考、solution 去重、逐点证明和经济投影 | M3-06、09、10 | 无；显式保存时才写 | 默认 7 点精确；自定义 floor/ceil；重复结构保留行、复用 solution |
| M3-15 | 固定 101 格逻辑域的对数权重轴、实际权重映射、最早累计 5 人机分界和单调性检查 | M3-14 | 无 | 小模型与 101 格穷举 oracle 的分界完全一致；未证明点不能成为分界 |
| M3-16 | 单一绝对 deadline、前台 phase、停止令牌、Ctrl+C 和 partial 规则 | M3-14、15 | 无 | 准备/求解/封装共享 deadline；取消停止当前 solver；只保留已验证点 |
| M3-17 | `loadout optimize/preset/reprice/substitute/sensitivity/head` CLI，human/JSON 同源 | M3-11～16 | M3-13 的显式保存路径 | stdout/stderr/退出码、无隐式网络、参数严格解析、进度和取消合同 |
| M3-18 | M3 全链路、并发、性能、clean-room、parity 和打包前验收 | 全部 | 无新增 writer | golden、静态门禁、覆盖率、真实本机 CLI 时限和 parity 行全部有证据 |

## 8. 首批必须签署的 golden fixture

以下 fixture 在相应实现之前建立，不从旧 fixture 转写：

### `m3-loadout-core-small-graph.json`

- 一把根枪、两个槽、四个候选；
- 一个跨槽 item conflict；
- 一个只有安装子附件后才合法的候选；
- 两个分支共享一条 `buyLimit=1` 路线；
- 手算唯一合法最优树、属性和完整成本；
- 同一请求分别给出预算刚好与少 1 RUB 的 expected。

覆盖 R8-FR-001、R8-FR-002、R8-FR-003。

### `m3-default-preset-hydration.json`

- API 式扁平多重集、稳定 parent/slot 关系和至少一个多解安装顺序；
- 同 item ID 两个基线实例位于不同路径；
- 弹匣/枪膛中的弹药输入，但 expected 树按空处理；
- 签署唯一规范化树、instance IDs、无效引用诊断和直接整套路线 unavailable 语义。

覆盖 R2-FR-001、R2-FR-002。

### `m3-incremental-net-budget.json`

- 已拥有基线、kept/replaced/removed/added 各至少一项；
- 新增完整获得成本、两个合法商人回收价、一个回收缺失实例；
- 手算 `incrementalPurchaseRUB`、保守 0 回收警告、`removedRecoveryNetRUB` 和 `netUpgradeRUB`；
- 给出净预算刚好/少 1 RUB、锁定子树可行/冲突两例；
- 证明默认预设初始价值不进入增量成本。

覆盖 R2-FR-003～007。

### `m3-flea-recovery-allocation.json`

- 至少四个拆下实例：两个正 advantage、一个负 advantage、一个 `noFlea` 或 high 置信度不足；
- `fleaResaleItemLimit=1/2/4`；
- 手算 gross、fee、net、相对最高 trader 的 advantage；
- 相同 advantage 使用净回收、安装路径和 item ID 稳定排序；
- 不为用满名额选择负 advantage，失败项回退 trader 且不占名额。

覆盖 R2-FR-004。

### `m3-joint-preset-procurement.json`

- 一个可完整购买官方预设同时提供两个最终目标实例；
- 一件未保留非弹药按最高合法 trader 回收，一件弹药完全忽略；
- 与两个独立路线购买作手算对照；
- 预设只购买一次、批次总价只计一次、两个节点引用同一个 batch；
- 另含回收大于购买价，expected 净成本为 0 并带异常警告；
- full 与 incremental 双实例池 expected 分开。

覆盖 R3-FR-004、R3-FR-005。

### `m3-budget-sensitivity.json`

- 无用户预算得到 `150000..450000` 七点；
- 选择一个不能整除的 B 和 `c`，独立给出 65% floor、150% ceil 及 `c+1` 点；
- 至少两个预算点共享结构但行不删除；
- 一个 INFEASIBLE 点、full 两个参考、incremental 基线参考与无预算性能参考；
- 每点签署 solutionId 引用、主目标、best bound、成本和证明状态。

覆盖 R3-FR-002。

### `m3-weight-sensitivity.json`

- 固定 `s=-5.0..5.0`、步长 0.1 和权重公式；
- 手算起点、当前点、终点的实际权重；
- 合成三种结构使人机累计下降首次达到 5 的最早格可由 101 格穷举验证；
- 一个 FEASIBLE/UNKNOWN 缺口和一个单调性冲突 case；
- expected 区分 logical 101 格、实际求解数、proven boundary 和 continuity anchor。

覆盖 R3-FR-003、R3-FR-007、R3-FR-008。

### `m3-head-and-substitute.json`

- 武器替代件局部更优但导致另一槽冲突；
- 头盔—面罩—附件递归链与耳机/眼部覆盖冲突；
- 每个候选签署 accepted/rejected、原因码、冲突路径和稳定排序。

覆盖 R8-FR-002、R8-FR-005。

### `m3-result-lifecycle.json`

- 保存时 context 未变、generation 改变、固定结构重价和父结果关系；
- 普通超预算优化必须无解；手工完整树未加 flag 拒绝；加 flag 后保存 invalid、超额和 violation code；
- 取消普通优化零结果；敏感性取消保留已证明点且 `partial/not_proven`。

覆盖 R8-FR-003、R8-FR-004、R8-FR-006。

## 9. 求解与数值门禁

- 所有属性与权重在进入求解器前转换成已签署比例的整数；响应再投影为显示值。
- 目标采用阶段化严格词典序，或在证明数学等价且不会超过 CP-SAT int64 / IEEE-754 精确整数范围时合并；越界必须返回结构化验证错误。
- 从零模式默认权重为 3、预算无上限；敏感性没有请求时不能改变单次求解可行域。
- 每个 solver run 保存状态、主目标、best bound、elapsed、allStagesOptimal 和 procurementProofComplete。
- solver seed、worker 数、候选排序和最终稳定键写入 rules version；不能用并发完成顺序决定结果。
- 路线、预设候选或非支配前沿被截断时，方案仍可作为明确的未证明结果，但不得标记全局最优或精确敏感性分界。

## 10. CLI 与取消语义

CLI v1 使用同步前台命令，不实现旧任务 API：

- 请求文件或参数完成校验后，一次固定全部 context identity；
- phase code 至少区分 `prepare_catalog`、`prepare_economy`、`hydrate_baseline`、`build_model`、`solve`、`validate`、`publish_result`；
- 普通 optimize/preset/substitute/head 收到 Ctrl+C 后停止当前 solver，回滚未提交保存，零业务结果；
- sensitivity 可以返回取消或 deadline 前已经独立验证的点，必须 `partial=true`、`optimality=not_proven`、列出未完成轴和原因；
- partial 默认只输出，不保存；用户另行显式确认后才允许保存 partial；
- phase、百分比和摘要写 stderr 或稳定 progress stream，最终 human/JSON 结果写 stdout，不能污染机器 JSON。

## 11. 数据库与事务门禁

- migration 是唯一 DDL writer；Loadout repository 不执行 DDL。
- 计算和 staging 不持有长 SQLite 写事务；只读连接取得冻结 revision/generation 后尽快释放。
- 结果完整计算、重验和序列化完成后，才按 maintenance → writer 顺序进入短事务写不可变结果。
- 取消、失败、generation 变化或重验失败时不写 `loadout_*` / `platform_results`。
- 保存领域结果与通用 result 索引必须处于同一锁持有期和事务；任一步失败整体回滚。
- sensitivity points/solutions/batches 可规范化分表，但发布边界是整份分析；partial 也必须是内部自洽的冻结集合。

## 12. 每个任务的完成门禁

每个 M3 原子任务必须同时满足：

1. 先有独立手算 expected，再写实现；
2. normal、missing、边界、重复、乱序、Unicode、mode/context mismatch、失败/取消路径均按适用性覆盖；
3. Ruff、格式、mypy、pytest 和项目分支覆盖率门槛通过；
4. 不存在 legacy import/path、HTTP、GUI、浏览器资产、后台服务或隐式网络；
5. 稳定排序有最终 ID/tree key，不依赖 locale、SQL 插入顺序、线程完成顺序；
6. 写任务具有失败注入、重复执行、并发 writer 和事务前后状态证据；
7. 相关公开命令的 human/JSON、stdout/stderr、退出码和路径脱敏通过；
8. 只在证据齐全后更新实施状态，不用意图或局部绿色测试标记完成。

## 13. M3 总退出条件

M3 只有在以下条件全部满足后才能标为完成：

- `loadout optimize/preset/reprice/substitute/sensitivity/head` 全部可在纯 CLI、无网络状态下消费已发布数据；
- 需求 2、3、8 的每条正式功能合同均有 golden、自动化测试或明确的 CLI 产品形态变更证据；
- 从零与增量模型的兼容、冲突、属性、预算、玩家可用性和共享容量均由固定结构重验再次验证；
- 默认预设只来自当前 mode 的正式关系，重复实例、锁定、差异、拆装、采购和回收没有集合化或双计；
- 普通单次优化不注入联合预设拆解来源；敏感性路径的唯一批次账本在 solve、select、reprice、save 和派生结果中金额一致且只计一次；
- 默认预算七点、自定义 `c+1`、log 101 格逻辑域、最早 5 人机分界与小模型穷举 oracle 一致；
- 全局 deadline 包含准备/求解/封装；普通取消零发布，敏感性 partial 只含已验证点；
- 替代件完整树重验、显式违规保存和独立头部兼容 oracle 通过；
- PVE/PVP/PVPS 的 Catalog、Economy、Profile、回收、采购、缓存和结果身份没有跨模式复用；
- 不可变结果及 parentResultId、重价、旧结果只读和显式导出路径通过；
- parity matrix 中所有 M3 行已有实际测试名和证据，HTTP/WebUI 项仅按批准的 CLI 产品变化排除；
- `pytest`、`mypy src`、`ruff check .`、设计验证器与 clean-room 静态扫描全部通过，分支覆盖率不低于项目门槛；
- 在用户指定的本机环境完成代表性小图和至少一个实际 Catalog 图的时间/内存验收，不宣称跨设备性能；
- `docs/development/implementation-status.md` 记录真实命令、测试数、覆盖率、已知限制和未完成项。

## 14. 明确延期到 Future service / desktop 的内容

- HTTP start/status/cancel/select；
- 跨请求 job ID、轮询、supersede、CAS 终态、TTL 和 LRU job cache；
- WebUI、SVG 图表、浏览器可访问性和移动端；
- GUI、覆盖层、热键、截图和常驻后台；
- 自动读取玩家库存、自定义预设基线、其他 API preset 基线和最少改动目标。

这些延期不能被报告为已实现，也不阻塞纯 CLI M3，只要对应业务计算、前台取消和结构化结果已经通过上述门禁。
