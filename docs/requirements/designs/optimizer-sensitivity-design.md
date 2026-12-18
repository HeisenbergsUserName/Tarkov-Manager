# 需求3详细设计：成本与后坐力权重敏感性分析

## 1. 文档状态

> 本机正式版的权重轴已按[需求 3 当前合同](../contracts/requirement-03-multi-objective-sensitivity.md)更新为 −10 到 +10、步长 0.1、共 201 格，点编号从 0 到 200。以下 2026-08-27 设计和实测中的旧范围、编号及点数仅保留为历史记录。

- 设计状态：独立审阅通过，已实现；2026-08-27完成真实性能修订并重新验收
- 审阅记录：2026-08-27，经三轮最小上下文独立审阅；两轮FAIL中的全部高严重度问题已闭环，第三轮PASS
- 对应需求：`../contracts/requirement-03-multi-objective-sensitivity.md`
- 实现范围：默认预设联合拆解获得路线、CP-SAT采购模型、预算敏感性、对数权重敏感性、全局时限与
  取消、Web API、CLI、WebUI、中英文文案、序列化、测试、验收、清理和Git提交
- 设计基线日期：2026-08-27；性能修订同步日期：2026-08-27
- 上游模式：应用 `pve` / `pvp` / `pvps` 分别映射 JSON API `pve` / `regular` / `pvp-season`

本文是需求3的实现级设计。此前需求3中的通用多目标、帕累托前沿和目标预设已经被用户后续澄清
取代；实现与验收以同步后的需求文档和本文为准。

## 2. 已确认产品决定

1. 不实现独立帕累托模式，不实现极限控枪、高人机、平衡、预算优先等目标预设。
2. 不把水平后坐力、重量、精度、初速、响度或其他第二阶段属性作为目标。
3. 不实现最低增量支出、最少改动或改动数量目标；保留“性能完全相同时净成本更低”的平局规则。
4. 只提供预算敏感性和后坐力权重敏感性，用户据此判断性能变化。
5. 预算敏感性固定当前有效后坐力权重，每个预算点仍严格最大化现有加权性能。
6. 未填写预算时范围为150,000至450,000 RUB；填写B时范围为 `floor(0.65B)` 至
   `ceil(1.50B)`。
7. 预算分界粒度 `c` 默认6、高级允许1至20，返回 `c+1` 个等距预算点。
8. 权重敏感性固定当前预算，始终沿用现有log滑块 `-5.0..5.0`、步长0.1；WebUI显示滑块值，CLI
   同时显示滑块值和实际权重两位小数。
9. 权重敏感性以最后一个已输出方案为基准，最终人机绝对累计变化达到5时输出最早分界滑块位置；
   起点、终点和当前log位置始终输出。
10. 敏感性同时支持完整模式和官方默认预设增量模式。
11. 完整模式显示最便宜可行和无预算性能参考；增量模式只显示当前基线和无净预算性能参考，不显示
    最低净改装成本参考。
12. 没有独立获得路线的物品可以通过购买当前模式的官方默认预设、联合保留多个目标物品并出售其余
    非弹药物品获得完整成本。
13. 新购预设剩余物品只按最高合法商人RUB回收；净成本最低为0；不得与增量基线拆件回收双计。
14. 单次敏感性任务默认总墙钟时限100秒，高级允许0.1至100秒，包含准备、求解和封装；超时或取消
    返回诚实的部分结果。
15. CLI和WebUI都必须覆盖完整功能。
16. JSON保存完整分析和去重方案；Markdown保存当前方案详情及紧凑比较；手动同属性替代生成派生
    方案，不改写原分析。

## 3. 当前实现基础与差距

### 3.1 可直接复用

- `optimizer.py` 已用同一CP-SAT模型表达可达配件、父槽位边、必选槽位、冲突、必选/禁用物品、
  最终属性约束和普通/递归采购预算。
- `acquisition_service.py` 能为物品生成完整或部分的跳蚤、商人现金和递归易货路线，包含共享容量。
- `preset_hydration.py` 能把官方默认预设扁平多重集稳定重建为实例树并过滤弹药。
- `incremental_build.py` 已有基线实例复用、拆件回收、净改装预算和锁定路径模型。
- `web_service.py` 已有generation确认、增量回收准备任务、预览/保存和固定结构重算。
- `alternatives.py`、`serialization.py` 和现有WebUI可复用方案树、同属性替代、预览和保存流程。

### 3.2 实现前差距（均已闭环）

- 联合采购模型已表达一次预设购买同时提供多个选中物品并只回收一次剩余物品。
- 单点模型构造与敏感性意图已解耦；内部长tuple暂时保留，见8.1节。
- Web API已有敏感性start/status/cancel后台任务、进度和不可逆终态。
- 结果已有规范结构 `solutionId`、跨点去重和诚实partial状态。
- CLI/WebUI已有预算粒度、双轴表格/图形、候选选择和运行中进度。
- `incrementalStrategy` 旧字段由服务端显式拒绝。
- 需求2需求文档已同步为Implemented，并记录schema 1到2刷新升级路径。

## 4. 术语和数值权威

### 4.1 性能分数

单个非枪械物品继续使用：

```text
item_score = ergonomics - recoil_weight × recoil_percentage_points
recoil_percentage_points = 100 × recoilModifier
```

枪械本体score为0。敏感性每个点必须调用与单次优化相同的 `build_scores()` 和 `score_scale`，不建立
另一套近似评分器。这样预算点或log滑块点与用户在相同设置下单独点击优化的结果一致。

### 4.2 完整模式成本

完整模式的敏感性成本为最终树配件的完整获得成本，沿用 `budget_include_root=false`，枪械本体视为
已拥有。敏感性不允许部分路线；任一必需采购没有完整路线时，该结构不可行。

### 4.3 增量模式成本

增量模式的敏感性成本为：

```text
net_upgrade_rub = incremental_purchase_rub - removed_recovery_net_rub
```

允许负数。预算硬约束继续是 `net_upgrade_rub <= budget_point`。性能严格最优后，现有未定价数量、
净成本平局顺序保留，但不再增加垂直后坐力、人机、改动数量或规范结构等用户不可见优先级；敏感性
不提供最低净成本作为独立目标或参考方案。

### 4.4 求解证明

- `OPTIMAL`：该次点求解的当前阶段已证明最优；只有所需全部词典序阶段都OPTIMAL，并且独立物品
  路线前沿和默认预设拆解候选集都已证明完整，结果才可作为已验证分界。
- `FEASIBLE`：存在合法方案，但性能或平局最优性未证明；可以作为诊断候选，不可声称是精确分界。
- `INFEASIBLE`：该预算/权重与硬约束组合无解。
- `UNKNOWN`：时限或取消前没有可用证明。

CP-SAT在被截断的采购候选集上返回OPTIMAL，只能证明“当前已知路线内最优”。任一item quote的
`truncated=true`、预设候选发现达到内部安全上限或候选构建中断时，点级
`procurementProofComplete=false`，整点降级为unvalidated并使对应轴为partial。

## 5. 模块设计

新增文件：

```text
src/tarkov_optimizer/
├── preset_breakdown.py       # 官方默认预设拆解候选、实例回收和联合采购模型
├── sensitivity_models.py     # 请求、预算点、分界、任务、求解运行和结果类型
├── sensitivity_solver.py     # 双轴协调、deadline、去重、参考方案和解释
└── sensitivity_jobs.py       # 本地后台任务、取消令牌、活动solver注册和TTL清理
```

修改边界：

```text
acquisition_models.py    扩展冻结报价书以携带预设拆解候选，不改变已有quote(item)语义
acquisition_snapshot.py  从schema v2数据构建全部官方默认预设索引
optimizer.py             以BuildModelArtifacts替代长tuple，接受采购来源模型和停止注册器
incremental_build.py     复用联合采购来源，保持基线回收实例独立
web_service.py           请求验证、任务编排、结果选择/派生和capability
webui.py                 新任务路由
cli.py                   双轴交互和候选选择
serialization.py         敏感性JSON/Markdown
web_assets/*             控件、表格、SVG图形、进度、选择和中英文文案
```

`optimizer.py`仍是单点CP-SAT的权威，`sensitivity_solver.py`只负责生成点、调用单点求解、判断可用性、
去重和解释，不复制兼容或预算约束。

第一版联合预设拆解来源由 `SolveIntent` 显式注入，仅允许
`sensitivity_performance`、`minimum_full_cost` 和敏感性固定结构重验使用。`legacy_performance` 不构建
预设拆解候选或变量，普通 `/api/optimize`、CLI Optimize和WebUI Optimize的可行域、成本投影与响应
保持原样。

## 6. 数据模型

### 6.1 请求模型

```python
@dataclass(frozen=True)
class BudgetSensitivitySpec:
    enabled: bool = True
    boundary_count: int = 6

@dataclass(frozen=True)
class RecoilWeightSensitivitySpec:
    enabled: bool = True
    log_min_tenths: int = -50
    log_max_tenths: int = 50
    log_step_tenths: int = 1
    ergonomics_boundary_milli: int = 5_000
    current_log_tenths: int = 0

@dataclass(frozen=True)
class SensitivitySpec:
    budget: BudgetSensitivitySpec
    recoil_weight: RecoilWeightSensitivitySpec
    time_limit_seconds: float = 100
```

log滑块位置内部统一存十分位整数，避免 `-4.9 + 0.1` 的浮点漂移。最终人机比较使用现有属性的
千分位定点整数：`round(ergonomics * 1000)`。

### 6.2 单点引用

```text
SensitivityPoint
  axis: budget | recoil_weight | reference
  inputValue: budget RUB或log十分位
  effectiveWeight: float
  solverRunIds[]
  status / validated / reason
  elapsedMs
  primaryObjective / primaryObjectiveValue / primaryBestBound
  allStagesOptimal / procurementProofComplete
  solutionId | null
  weightedScore / changedFromPrevious / structureDiffSummary
  roleLabels[]
```

点级聚合字段是API权威。`solverRunIds[]` 只用于展开各词典序阶段证据；客户端不需要自行从多条run
推断整点是否已经证明。

### 6.3 去重方案

`solutionId = sha256(canonical_structure_json).hexdigest()[:20]`。规范结构只包含：

```text
root item id
按(parent path, slot id, child item id)排序的安装边
```

不包含名称、语言、价格、预算、权重、求解状态或生成顺序。同一结构在不同点可能有不同采购/回收
路线，因此 `solutions[solutionId]` 保存结构和静态属性，点级 `economicsByPoint` 保存该点冻结的采购、
回收和成本投影。选择某一点时由 `(solutionId, pointId)` 恢复完整当前结果，不能只凭solutionId拿错
经济上下文。

### 6.4 点级采购批次账本

`economicsByPoint[pointId]` 是该点总价的唯一权威，至少包含：

```text
procurementModelVersion: joint_v1
procurementBatches: {batchId: ProcurementBatch}
nodeAssignments: {canonicalNodePath: NodeAcquisitionAssignment}
knownCostRUB / netUpgradeRUB / recoveryTotals / capacityUsage
```

批次类型：

```text
independent_item
default_preset_breakdown
owned_baseline_reuse
```

稳定ID和引用：

```text
batchId = hash(point identity + source type + source id + route signature)
NodeAcquisitionAssignment
  acquisitionBatchId
  keptInstanceId | null
  displayRole
```

一个 `default_preset_breakdown` 批次无论供给多少树节点，只在 `procurementBatches` 出现一次，且总成本
只对唯一batchId求和。被该批次提供的树节点只保存 `acquisitionBatchId` 和 `keptInstanceId`；节点的
`budget_price_rub` 设为null、`budget_price_source=shared_preset_batch`，不得复制整批购买成本或净成本。

独立item路线也转换为单item批次，使所有敏感性结果只有一套汇总方式。`owned_baseline_reuse` 成本为0，
但基线移除/回收仍由点级incremental economics单独汇总。

当 `procurementModelVersion=joint_v1` 时，以下旧函数禁止作为总价权威：

```text
calculate_tree_costs()
旧逐item procurement_cost_payload()
按tree node budget_price_rub求和
```

增量点级字段和确定性公式：

```text
newProcurementGrossRUB = Σ independent purchase cost + Σ preset batch purchase cost
newPresetLeftoverRecoveryRUB = Σ (preset purchase cost - floored preset batch net cost)
newProcurementNetRUB = Σ unique independent/breakdown batch net cost
baselineRemovedRecoveryNetRUB = 需求2已拥有基线拆件的商人/跳蚤净回收
netUpgradeRUB = newProcurementNetRUB - baselineRemovedRecoveryNetRUB
```

`newPresetLeftoverRecoveryRUB` 与 `baselineRemovedRecoveryNetRUB` 必须分别命名和保存；前者已经包含在
唯一batch的net cost中，不能在 `netUpgradeRUB` 再减一次。预设回收超过购买价时应用0下限，因此
`newPresetLeftoverRecoveryRUB` 是实际采用且最多等于购买价的回收抵扣。

select API从 `(pointId, solutionId)` 的冻结批次账本生成result；preview/save直接保留并验证该账本；固定
结构重验和手动派生调用联合采购模型重新生成完整账本。任何缺少batch引用、重复batchId或账本总价与
模型值不一致的结果都返回409，不能回退逐item计价。

### 6.5 求解记录

每次CP-SAT调用记录：

```text
runId / axis / input / objectiveStage / status
startedOffsetMs / elapsedMs / allocatedSeconds
objectiveValue / bestBound / conflicts / branches / wallTime
optimalityProven / cancelled
```

记录不包含求解器日志全文，避免响应和持久化膨胀。

## 7. 官方默认预设联合拆解获得路线

### 7.1 候选发现

从当前模式acquisition snapshot的全部item中建立：

```text
target_item_id -> [PresetBreakdownCandidate]
```

候选只接受：

- `properties.default == true` 的官方默认预设，或被某枪 `properties.defaultPreset` 明确引用的预设；
- `containsItems` 可解析；
- preset自身至少有一条需求1完整获得路线；
- 保留目标为当前根枪可达的非弹药物品；
- snapshot、模式和generation与当前优化请求一致。

预设树无需为了成本来源再次重建父槽位关系；联合拆解只需要稳定的物品实例多重集。每个实例使用
`(preset_id, item_id, ordinal)` 稳定标识。弹药实例在索引阶段移除并计数供诊断。

第一版不设置“最多N个预设候选”的数量截断，必须枚举当前snapshot中的全部官方默认预设。若deadline
在索引或报价构建完成前到达，或任一preset自身的需求1路线frontier被截断，返回
`presetCandidateSetComplete=false`；所有依赖该候选集的点即使CP-SAT为OPTIMAL也不得validated。

### 7.2 回收报价

每个未保留实例的回收值为当前模式 `sellToTrader` / 标准化 `sellFor` 中最高正 `priceRUB`。与需求2
一致，不按玩家等级、忠诚等级或任务过滤，因为卖出报价不是购买解锁路线。无合法报价为0并记录
`missing_trader_recovery`。

### 7.3 CP-SAT变量

对每个预设 `p` 的完整获得路线 `r`：

```text
z[p,r] ∈ {0,1}        是否按路线r购买一批预设p
k[p,r,j] ∈ {0,1}      是否保留该批中的实例j用于最终树
c[p,r] >= 0           该批经剩余物品回收后的净成本
```

约束：

```text
k[p,r,j] <= z[p,r]
sum_r z[p,r] <= 1                                  # 同一预设最多一批
z[p,r] <= sum_j k[p,r,j]                           # 禁止纯套利购买
```

最终树同item id最多一个，因此相同item实例中最多一个 `k` 可被保留。预设内重复实例的其余副本正常
进入回收。物品供给平衡必须按模式和身份分别建模，不能用一条通用公式：

```text
# full，非根物品
Σ regular_route[item] + Σ matching_preset_keep[item] == x[item]

# full，根枪
不建立regular_route或preset_keep供给式；x[root]仍由结构模型固定为1

# incremental，item存在于已拥有基线
Σ reuse[baseline_instance_of_item] == x[item]
Σ regular_route[item] == 0
Σ matching_preset_keep[item] == 0

# incremental，item不在已拥有基线且不是根枪
Σ regular_route[item] + Σ matching_preset_keep[item] == x[item]
```

因此基线物品不会被再次购买，非基线物品可以由独立路线或一个新购预设实例提供，完整模式根枪也
不会被错误加入采购成本。对不属于当前根枪可达集的预设实例，`k`固定为0并作为剩余物品回收。

批次线性表达式：

```text
raw_net[p,r] = purchase_cost[p,r] * z[p,r]
               - Σ recovery[j] * (z[p,r] - k[p,r,j])
AddMaxEquality(c[p,r], [0, raw_net[p,r]])
```

预算已知成本表达式使用 `Σ c[p,r]` 加独立采购路线成本。路线容量对 `z[p,r]` 计一次，继承预设购买
路线的所有 `capacity_usage`。如果两批不同预设共享同一商人限购或易货容量，仍在全局容量表达式中
共同约束。

### 7.4 完整模式根枪

完整模式预算继续排除根枪。预设拆解来源只为非根选中物品分配 `k`；新购预设中的根枪和未使用
配件全部视为剩余实例并按规则回收。这样不会把用户已经拥有的根枪重新计入预算，也不会免费获得
预设配件。

### 7.5 增量模式双实例池

增量模型区分：

```text
owned_baseline_instance   需求2已经拥有，可保留或拆下并回收
purchased_preset_instance 需求3新购买，只能保留为新增物品或作为该批剩余物品回收
```

两类实例使用不同变量和汇总字段。基线实例的 `reuse/flea` 变量不得绑定到预设 `k`；预设剩余物品只
使用商人回收，不消耗基线的跳蚤回收名额。最终选中某个已经存在于基线的item id时，继续强制复用
基线实例，不允许先卖掉再从预设买回相同item。实现必须遵守7.3节的分模式供给平衡式，不能同时
为该item建立regular或preset keep来源。

### 7.6 响应解释

每个采用的预设拆解批次返回：

```text
procurementBatchId / presetId / acquisitionRoute / purchaseCostRUB
keptInstances[] / recoveredInstances[]
traderRecoveryRUB / rawNetRUB / netCostRUB
costFlooredAtZero / warnings[] / capacityUsage[]
```

批次账本中的route type明确为 `default_preset_breakdown`。结果树节点不复制该route和批次成本，只保存
6.4节的batch/instance引用；UI从唯一批次账本展开路线，并在所有由该批供给的节点上链接到同一个
批次详情。

## 8. 单点求解器重构

### 8.1 单点模型产物

原设计建议把 `build_model()` 的长tuple替换为内部dataclass：

```text
model / solver / x / y / localIds / slots
conflicts / diagnostics
scoreExpression / knownCostExpression / unknownExpression
procurementArtifacts / incrementalArtifacts / canonicalVariables
```

实现为控制变更范围保留了内部tuple返回，并通过局部解包取得上述表达式和变量；这不改变
`optimize_build()`公共调用和旧单次响应。未来可做纯内部dataclass重构，但不属于当前需求验收项。

### 8.2 SolveIntent

单点求解新增内部意图：

```text
legacy_performance       现有单次行为
sensitivity_performance  性能 -> 对应净成本
minimum_full_cost        完整模式参考：成本 -> 性能
```

敏感性所有成本必须完整，因此 `sensitivity_performance` 和 `minimum_full_cost` 强制
`allow_unpriced_items=false`，无论页面普通单次开关为何值。请求和响应明确回显该有效策略。

箭头表示严格词典序。性能同分时，完整模式降低完整获得成本，增量模式降低净改装成本；至此结束
用户可见平局规则。实现先根据所有线性变量domain计算性能和成本表达式的保守上下界；若合成目标的
完整值域落在IEEE-754精确整数范围 `[-(2^53-1), 2^53-1]` 内，则使用数学等价的单次整数目标：

```text
performance: maximize score × (cost_range + 1) - cost
minimum cost: minimize cost × (score_range + 1) - score
```

任一主目标改善1个整数单位都严格大于次目标完整值域，因此不改变词典序。范围不安全时自动退回
逐阶段OPTIMAL证明。任一必需证明只达到FEASIBLE时，点为 `validated=false`，不得用于精确分界。

`legacy_performance` 保持现有行为，包括普通递归采购允许的未定价阶段和增量模式既有的严格性能、
未定价数量、净成本平局，避免需求3静默改变单次优化。

增量模式不提供 `minimum_incremental_cost` 意图。

### 8.3 停止接口

每创建一个 `CpSolver`，必须通过任务令牌的原子包装器调用，不能直接 `Solve()`：

```text
token.run_solver(solver, solve_callable)
  lock
    if cancelled: return CANCELLED_WITHOUT_START
    active_solver = solver
    active_generation += 1
  unlock
  if cancelled Event became set before native call: skip Solve
  else call Solve
  finally under lock: unregister only when generation still matches

token.cancel(reason)
  lock
    set cancelled Event and immutable first cancel reason
    snapshot active_solver
  unlock
  if solver exists: solver.StopSearch()
```

注册solver与观察已取消状态在同一锁内完成，消除“先检查、后注册”的丢失取消窗口。若取消发生在
native Solve入口附近，结果提交仍必须通过11.4节的job epoch和终态CAS；即使底层StopSearch未能在
入口前抢占，旧worker也不能发布complete或覆盖cancelled。阶段之间、构建大模型循环和每个敏感性点
之前检查令牌与deadline。取消后不启动新的词典序阶段。

### 8.4 求解提示

相邻预算点或log点可把上一个合法方案的x/y/采购选择作为 `AddHint`，但每次必须创建新的CpModel或
从不可变预处理重新构建，不能复用已经添加旧目标/边界的可变模型。提示不改变正确性；提示失效时
忽略并记录，不得放宽约束。

## 9. 预算敏感性算法

### 9.1 点生成

全部计算使用整数，避免浮点百分比：

```python
if B is None:
    lower, upper = 150_000, 450_000
else:
    lower = B * 65 // 100
    upper = (B * 150 + 99) // 100

points = [lower + (i * (upper - lower)) // c for i in range(c)] + [upper]
```

若跨度小于 `c` 导致重复整数预算，不删除点；相同预算可以共享一次求解结果，但每个索引仍返回。

#### 9.1.1 CP-SAT整数安全

普通单次接口为兼容性仍保留现有 `MAX_BUDGET_RUB`，但敏感性start在派生 `150%` 上界前使用保守的
`CP_SAT_SAFE_INT_MAX = 2^62 - 1`：

```text
B <= floor(CP_SAT_SAFE_INT_MAX × 2 / 3)
upper <= CP_SAT_SAFE_INT_MAX
```

预算点生成使用Python无界整数，完成后逐点验证非负且不超过safe max。模型构建还要对每条路线成本、
每个回收系数、每个预设 `raw_net` 的最小/最大界以及完整cost/net表达式的系数绝对和做预检；任何
可能越过 `[-CP_SAT_SAFE_INT_MAX, CP_SAT_SAFE_INT_MAX]` 的表达式以
`sensitivity_cost_expression_overflow` 拒绝，不能截断、饱和或交给OR-Tools产生未定义行为。

### 9.2 完整模式顺序

在deadline内按以下优先级：

1. 当前用户预算点（若恰好位于或最接近扫描点）；
2. 无预算性能参考；
3. 最便宜可行参考；
4. 从低到高的其余预算点。

每个预算点调用 `sensitivity_performance`，预算表达式是真实硬约束。最便宜可行参考调用
`minimum_full_cost`，不使用二分猜测价格。两个参考意图都显式以
`replace(options, budget_max_rub=None, allow_unpriced_items=False)` 构建，不继承用户预算或扫描范围；
响应分别回显 `effectiveBudgetMaxRUB=null`。扫描点仍使用自己的真实预算硬约束。

### 9.3 增量模式顺序

1. 当前预算点；
2. 当前官方默认预设基线参考（只重算属性和身份，见9.3.1）；
3. 无净预算性能参考；
4. 从低到高的其余净预算点。

不运行最小净成本求解。每个点使用同一冻结quote set，但采购、基线拆除和回收变量独立求解。

#### 9.3.1 基线参考的可选择性

官方默认预设基线是比较数据，不自动视为合法最终候选。它返回
`referenceOnly=true`、`selectable=false`，可以查看原始基线树、属性和诊断，但不能通过select API进入
当前优化结果或保存为已满足约束的方案。原因包括基线允许重复item实例，并且可能违反本次禁用、
排除、消音器/瞄具/弹匣、属性范围或锁定组合。

如果未来需要可选择基线，必须另行把它规范化为最终树并通过全部结构、硬约束、定价和预算验证；
本需求第一版不做该转换。无净预算性能参考和所有已验证敏感点仍可选择。

### 9.4 重复结构

每个预算行保留：

```text
budgetMaxRUB / status / solutionId / actualCostRUB / unchangedFromPrevious
```

`unchangedFromPrevious=true` 只比较相邻行规范结构，不因为成本路线或显示名称变化误判结构变化。

## 10. 对数权重敏感性算法

### 10.1 有限离散轴

第一版的逻辑域仍是精确的101个滑块格：

```text
log_index = -50..50
slider = log_index / 10
weight = logarithmic_recoil_weight(slider)
```

每个实际探测格都使用现有 `build_scores()` 构造该权重的整数目标。实现不使用连续直线交点；它利用
正后坐力权重增加时加权和最优解的人机不增加这一单调性，对离散格做自适应二分搜索。所有输出
分界仍来自真实CP-SAT OPTIMAL点，而不是插值结果。

### 10.2 求解顺序与覆盖

求解顺序为：

1. 当前log格；
2. -5.0和5.0端点；
3. 把 `[-5.0,current]` 与 `[current,5.0]` 分成两个单调段；
4. 对每段从起点人机减去分界粒度，二分定位首个达到阈值的离散格；该格成为新锚点并重复，直到段尾。

典型枪械只需实际求解约24至29个格即可证明101格域中的所有主要分界。缓存每个已探测索引，避免
重复求解。任一探测点未证明时以最长6秒重试一次；仍未证明则立即停止该轴并返回partial，不跨过
缺口推断分界。响应返回：

```text
searchMethod = adaptive_monotone_boundary_v1
gridPointCount = 101
evaluatedPointCount = 实际求解的不同格数
scanCompleted = 101（仅完整证明时）
boundariesProven = true | false
```

### 10.3 五点人机累计分界

在当前格两侧各自按log格递增的单调段中：

1. `-5.0`、`5.0` 和当前log格始终作为锚点；
2. 保存最后输出锚点的人机；
3. 若段尾人机尚未下降到 `anchor - delta`，直接证明段内没有新分界并输出段尾；
4. 否则二分查找最早满足 `ergonomics <= anchor - delta` 的格，实际求解并验证该格后输出；
5. 把该格设为新锚点，继续到段尾；
6. 当前log格与已有格重复时只合并角色，不复制方案。

自适应搜索无需物化不足5点的中间结构。相邻主要分界解释使用两个真实求解点的属性和经济投影；
`scan` 只保存实际探测点，客户端不得把它解释为101行全扫描。

### 10.4 单调性安全检查

自适应算法依赖加权和优化的单调性：在其他约束不变且后坐力权重增加时，最优解最终人机不应增加。
缓存每个探测点后按滑块排序检查人机；若观察到增加，加入
`sensitivity_weight_monotonicity_violation`，停止并返回partial，绝不把未验证区间标记为已证明。

### 10.5 显示

WebUI主要值：`slider.toFixed(1)`，例如 `-1.7`。详情和CLI：

```text
Log position -1.7 -> actual recoil weight 2.25
```

实际权重只格式化为两位小数，响应仍保存未格式化float用于重算和证据。

## 11. 全局时间预算与任务调度

### 11.1 Deadline

HTTP start handler进入后的第一条业务语句捕获提交时间，早于请求解析、旧任务替换、任务注册和线程
调度：

```text
submitted_monotonic = monotonic()
deadline = submitted_monotonic + parsed_time_limit_seconds
```

绝对deadline随job传入worker，worker不得按启动时间重建。过期数据确认必须由请求预先携带，不在任务
内等待人工输入。请求解析、旧任务取消、排队/调度、默认预设解析、回收quote准备、联合拆解索引、
全部求解、过滤、响应封装和终态发布都计入同一deadline。start处理耗尽deadline时直接发布
`partial_timeout`或返回相应超时状态，不再启动worker。

### 11.2 时间切片与并行预算点

每次求解前根据：

```text
remaining_time
pending_call_hint
```

计算本次上限。当前实现规则：

- 预算点最多同时运行2个；每个CP-SAT实例使用 `floor(workers / concurrency)` 个worker，避免无界
  线程超额；输出行仍按预算从低到高稳定排序；
- 预算点单次上限6秒；普通权重探测单次上限4秒；未证明权重点在全局deadline允许时以6秒上限重试一次；
- 实际切片还受 `remaining_time / pending_call_hint` 限制，不会为局部点越过全局deadline；
- 剩余时间不足0.1秒时不启动新solver。

预算轴先完成并验证全部预算点和参考，再执行权重锚点及自适应搜索。`c=20`、更深可达图或复杂增量
模型仍可能产生partial，这是允许状态，不是失败。

### 11.3 状态

```text
queued -> preparing -> solving -> complete
                               -> partial_timeout
                               -> cancelled
                               -> failed
```

`partial_timeout`和`cancelled`可以携带合法solutions。内部异常为failed，不能把未验证候选并入结果。

### 11.4 新请求替换

本地应用按单用户处理。每个 `WebState` 同时只允许一个活动敏感性任务：

- 新start请求先以 `superseded_by_new_request` 取消旧任务；
- 旧任务记录保留15分钟供已打开页面读取；
- 最多保留16个已完成/取消任务，LRU清理；
- 普通单次 `/api/optimize` 不自动取消敏感性任务，避免无关入口产生隐式副作用；UI在用户明确开始
  单次优化前提示并取消当前敏感性任务。

#### 11.4.1 原子任务注册表

`SensitivityJobRegistry` 使用一把注册表锁保护：

```text
jobs[job_id]
active_job_id
active_epoch                  # 每次start单调递增
job.state / terminal_status
job.cancel_token
job.result_snapshot
```

start在同一临界区内：递增epoch、把旧活动job转换为superseded/cancel-requested、注册新job并设置
`active_job_id`。锁外调用旧token的StopSearch，避免在注册表锁内进入第三方代码。

worker每次发布进度或终态都携带 `(job_id, epoch)`，并在锁内执行CAS式转换：

```text
if stored epoch mismatches: discard publication
if job already terminal: discard publication
if completing but token cancelled: publish cancelled/partial, never complete
else transition once to requested state
```

`complete`、`partial_timeout`、`cancelled`、`failed`都是不可逆终态，任何终态不能覆盖另一终态。status
在锁内复制不可变/深拷贝的公开快照后再返回，不能把worker仍在修改的dict直接交给HTTP线程。

#### 11.4.2 竞态测试点

测试用barrier分别暂停：取消前注册、solver注册后、native Solve前、Solve进行中、结果封装前和终态CAS
前。每个位置同时触发cancel或新start，证明：不丢取消、不出现旧任务complete覆盖、不返回撕裂快照、
不让旧epoch成为active job，并且活动solver最终收到StopSearch或其结果被丢弃。

## 12. API设计

### 12.1 Capability

```json
{
  "optimizerSensitivity": 1,
  "presetBreakdownAcquisition": 1
}
```

两个能力都达到v1才启用敏感性按钮。`presetBreakdownAcquisition`只表示敏感性联合采购能力；第一版
普通单次优化无论新旧服务都不注入
该路线。这样capability不会暗示或触发legacy行为变化。

### 12.2 Start

`POST /api/optimizer/sensitivity/start`：

- handler入口立即捕获 `submittedMonotonic`，解析时限后构造绝对deadline并传入注册表和worker；
- 复用当前优化请求解析和全部身份验证；
- `analysis.budget.enabled` 与 `analysis.recoilWeight.enabled` 至少一个为true；
- `boundaryCount`严格整数1..20；
- `timeLimitSeconds`允许小数，范围 0.1..100；
- 校验用户预算派生上界和全部采购/回收表达式的CP-SAT int64安全范围；
- log轴固定字段必须精确匹配v1契约；
- 拒绝 `incrementalStrategy`；
- 完成过期generation确认后创建任务，返回202和job摘要。

### 12.3 Status

`GET /api/optimizer/sensitivity/status?jobId=...` 返回当前阶段、完成数、总数估计、已验证锚点摘要、
elapsed和最终/部分结果。轮询响应不返回尚未完成的大型树；complete/partial后才返回完整去重solutions。

### 12.4 Cancel

`POST /api/optimizer/sensitivity/cancel` 请求 `{jobId}`。重复取消幂等。已complete任务返回原状态；未知或
过期job返回410。取消只作用于指定任务。

### 12.5 结果选择

新增 `POST /api/optimizer/sensitivity/select`：请求jobId、pointId、solutionId。服务端验证引用属于该
冻结任务，把该点唯一 `procurementBatches`、`nodeAssignments` 和增量经济投影合成为现有result
schema并返回 `result_response()`。树节点只获得batch引用；top-level总价来自唯一批次账本。这样前端
不自行拼装采购和增量字段，也不会把同一预设批次按多个节点重复计价。

### 12.6 派生预览和保存

现有 `/api/result/preview`、`/api/result/save` 增加可选：

```text
sensitivityContext.jobId
sensitivityContext.pointId
derivedFromSolutionId
```

服务端按冻结generation重新验证联合采购容量和batch引用完整性；generation变化时沿用现有409要求
重新优化。preview/save检测 `procurementModelVersion=joint_v1` 后禁止调用逐节点
`calculate_tree_costs()`，直接验证并保留点级账本。保存完整分析时由服务端从任务缓存取得，拒绝前端
上传任意伪造solutions或procurementBatches集合。

## 13. CLI设计

在现有完整/增量选项和成本准备后提示：

```text
Run sensitivity analysis? [y/N]
Axes [both/budget/weight]: both
Budget boundary count c [6] (1-20):
Total time limit seconds [100] (0.1-100):
```

运行期间在同一行持续输出当前阶段、已完成/总逻辑点和百分比，不输出完整树。完成后换行并显示：

```text
Budget sensitivity
Index | Budget cap | Status | Ergonomics | Vertical recoil | Actual cost | Changed

Recoil-weight sensitivity
Index | Log position | Actual weight | Weighted score | Ergonomics | Vertical recoil | Cost | Changed
```

增量表明确把成本列命名为 `Net upgrade RUB`。用户选择序号后加载该点结果，继续现有终端渲染和文件
写出；`referenceOnly` 基线行只允许查看，不提供选择序号。Ctrl+C调用取消令牌，输出已完成摘要；
只有用户再次确认才允许保存partial分析，且文件标题必须含Partial。

`Changed` 显示相对前一个主要分界是否改变结构；改变时下一行输出紧凑摘要，例如
`+2 / -1 / replace 1`，分别表示新增、移除和同槽替换数量。它只用于解释，不作为最少改动目标。

## 14. WebUI设计

### 14.1 入口与控件

在Optimizer控制面板的运行按钮附近增加次要按钮“分析敏感性”。普通“Optimize”保持默认主操作。
高级设置包含：

- 预算分界粒度，数字输入1..20，默认6；旁边实时显示“将计算7个预算点”；
- 总计算时限0.1..100秒，默认100；
- 两个轴的启用复选框，默认都启用；至少保留一个；
- 固定说明：权重轴使用log滑块-5.0至5.0、人机累计5点分界。
- 任务启动后显示原生 `<progress>`、当前阶段与已完成/总逻辑点；元素带可访问名称，文本状态使用
  `aria-live=polite`。

能力缺失、快照缺失、增量预设未准备或恢复quote未准备时按钮失败关闭并给出具体下一步。

### 14.2 结果布局

2560×1440下采用：

```text
左侧：现有控制面板
右侧上：任务状态、进度、取消
右侧中：预算敏感性表格 + 图形
右侧下：权重敏感性分界表 + 图形
最右/下方现有详情：选择点后的方案树、差异、采购和保存
```

不引入第三方图表依赖。使用原生SVG绘制：

- 预算图横轴预算，纵轴可切换人机/垂直后坐力，点颜色按实际成本分档；
- 权重图横轴log滑块位置，纵轴同样切换属性；
- SVG点和表格行双向联动、可键盘聚焦、具有文本aria-label；
- 图形只做趋势补充，表格显示未格式化权威值经统一格式化后的精确数值。

### 14.3 选择与状态

点击表格行或SVG点调用select API，然后复用现有结果树。角色标签：

```text
当前预算 / 最便宜可行 / 基线参考 / 无预算性能 / 权重起点 / 当前权重 / 权重终点
```

相同结构的连续预算行保留并显示“方案未变化”。INFEASIBLE行可选择查看诊断，不能进入树预览或保存。
FEASIBLE未证明点使用警告样式，不标为精确分界。`referenceOnly/selectable=false` 的增量基线行可展开
原始基线属性和诊断，但不调用select API、不进入当前结果且不能保存为满足约束的优化方案。

预算和权重表格的每个合法点都显示 `weightedScore`、`changedFromPrevious`；结构改变时可展开
`added/removed/replaced` 紧凑摘要。SVG的aria-label同样包含加权分数和是否改变结构，保证图形与表格
信息一致。这里的结构差异只作解释，不生成change-count优化目标。

### 14.4 中英文

所有新文本进入现有 `i18n.js` 目录，不在JS流程中散落中文硬编码。术语固定：

```text
成本敏感性 / Budget sensitivity
后坐力权重敏感性 / Recoil-weight sensitivity
预算分界粒度 / Budget boundary count
对数滑块位置 / Log slider position
净改装成本 / Net upgrade cost
部分结果 / Partial result
```

## 15. 保存、替代和冻结身份

### 15.1 JSON

保存：

- schema version和capability版本；
- 完整请求、模式、locale、generation、基线/回收身份；
- 双轴points/boundaries/references；
- 去重solutions和点级经济投影；
- solverRuns、partial、incompleteReasons；
- 当前选择和可选derived方案。

### 15.2 Markdown

保存当前选择的完整树、属性、预算/权重、采购路线、增量差异，以及两张紧凑比较表。partial时在标题
和首段显式标记未完成轴与原因。

### 15.3 同属性替代

用户选择同属性替代后：

1. 克隆当前点结果，不改变任务缓存；
2. 重算最终属性；
3. 替代列表不沿用旧逐item价格排序；未应用前成本显示“应用后联合重算”，仅以重量、名称和item id
   做稳定的非价格排序，避免展示错误的局部成本；
4. 用户应用替代后，重新联合选择独立/预设拆解采购来源并验证共享容量，生成全新的唯一批次账本；
5. 增量模式重新计算差异、基线回收和净预算；
6. 设置 `derivedFromSolutionId`、`derivedFromPointId` 和约束违规状态；
7. 允许像现有行为一样保存超预算手动派生结果，但必须显著标明违规，不得称为原敏感性最优点。

## 16. 错误码

```text
sensitivity_capability_required
sensitivity_invalid_analysis
sensitivity_invalid_boundary_count
sensitivity_invalid_time_limit
sensitivity_fixed_log_contract_mismatch
sensitivity_snapshot_required
sensitivity_incremental_preset_required
sensitivity_recovery_quote_required
sensitivity_job_expired
sensitivity_job_cancelled
sensitivity_point_not_found
sensitivity_solution_mismatch
preset_breakdown_route_incomplete
preset_breakdown_capacity_infeasible
sensitivity_budget_overflow
sensitivity_cost_expression_overflow
snapshot_generation_changed
incremental_strategy_removed
```

输入错误400、快照/身份变化409、过期任务410、过期数据需确认428、已接受任务202、内部异常500。

## 17. 测试设计

### 17.1 纯函数和数据模型

- 默认预算范围生成7点；
- B为奇数和极小值时65%下取整、150%上取整；
- B接近int64边界时派生上界被显式拒绝，预算点不发生溢出；
- c=1、6、20及越界；
- 跨度小于c时重复预算保留；
- log十分位到slider和实际weight映射与当前函数一致；
- solutionId忽略语言/价格/标签但区分安装边；
- 人机累计5点、方向反转、段断裂和起点/终点/当前点角色。

### 17.2 联合拆解单元测试

- 无独立路线item通过可购买默认预设成为完整成本；
- 一个预设同时提供两个选中物品，只购买一批且剩余回收一次；
- 两个独立购买错误地更贵的对照样例；
- 重复item实例只保留一个，其余回收；
- 弹药不保留、不回收；
- 无商人回收按0但路线仍完整；
- 回收超过购买价净成本截断0并警告；
- 预设不完整路线不参与；
- 多个预设选择最低联合组合；
- 共享商人/易货容量独立手算；
- 禁止购买纯套利预设；
- 完整模式根枪排除和重复根枪回收正确。
- full非根、full根、incremental基线item和incremental非基线item四类供给平衡式分别成立；
- 路线/预设候选截断使采购证明不完整并降级point validation。
- 一个批次供给两个节点时，solve/select/preview/save/derived五条路径的批次ID一致且总成本始终只计一次；
- `/api/incremental/recalculate` 固定结构重算是第六条批次路径，必须生成/验证同一唯一账本且只计一次；
- tree节点只引用batch/instance，旧逐节点求和函数对joint_v1结果失败关闭。

### 17.3 增量联合模型

- 已拥有基线与新购预设实例无双计；
- 选中基线item继续复用，不卖出再买回；
- 预设剩余只走商人，不消耗基线跳蚤名额；
- 每个预算点独立改变拆除/采购/回收；
- 净成本负数保持，不因预设批次0下限被错误截断；
- 锁定、排除和重复基线实例继续正确；
- 不存在change-count目标；
- 性能相同才允许净成本平局；严格更高性能不得因更贵而丢失。
- 性能和成本都相同时不增加其他产品优先级；任一合法同分结构均可接受。

### 17.4 敏感性求解器

- 每个预算点真实施加硬预算并独立重算属性/成本；
- 相同结构跨预算点去重但行保留；
- 完整模式两个参考，增量模式两个不同参考；
- 完整模式两个参考都清除用户预算；用户预算低于最便宜可行成本时参考仍可求得；
- 增量基线参考为referenceOnly且selectable=false，不能进入select/save候选；
- 增量模式不存在最小净成本求解记录；
- 自适应搜索在合成小模型上与101格穷举oracle得到完全相同的最早5点人机分界，且实际调用少于30次；
- FEASIBLE/UNKNOWN探测点使 `boundariesProven=false` 并停止该轴；
- 单调性冲突返回partial和明确warning；
- 当前log格规范化与角色合并；
- direct/linear单次输入不改变敏感性log轴；
- 完整和增量固定预算语义分别正确。
- point和CLI/WebUI投影包含weightedScore、changedFromPrevious和结构差异摘要。

### 17.5 Deadline和取消

- fake clock证明所有子求解共享一个deadline；
- start handler解析/排队时间计入同一绝对deadline，worker不能重置起点；
- 到期不启动新solver；
- active solver收到StopSearch；
- 新任务取消旧任务；
- barrier覆盖注册前、注册后、Solve前、Solve中、封装前和终态CAS前的cancel/supersede竞态；
- complete/partial/cancelled/failed终态不可互相覆盖，status返回不可变快照；
- 取消/超时保留合法已完成点并标partial；
- failed不混入未验证候选；
- 任务TTL和LRU清理；
- 100秒上限包含准备与封装但不包含任务创建前的人类过期确认。

### 17.6 API和契约

- capability存在和缺失时前端失败关闭；
- start/status/cancel/select完整流程；
- boundaryCount和timeLimit严格解析；
- 预算派生和模型成本表达式越界返回结构化400错误；
- 固定log字段变更被拒绝；
- full/incremental身份、quote set和generation错误；
- `incrementalStrategy` 显式返回 `incremental_strategy_removed`；
- 点/solution伪造被拒绝；
- point直接聚合elapsed、primary best bound、allStagesOptimal和procurementProofComplete；
- preview/save从服务端任务缓存取得完整分析；
- legacy `/api/optimize` 不构建预设拆解变量；同一fixture在需求3前后结构、可行性和旧响应一致；
- 对抗fixture中某item只有预设拆解来源、没有独立路线：敏感性可选择该item，legacy单次仍保持原有
  不可行或原结构，证明来源严格隔离；
- 敏感性select/preview/save缺失或伪造batch账本时失败关闭，不回退逐item计价；
- 旧 `/api/optimize` 响应回归不变。

### 17.7 CLI

- 默认both、c=6、100秒，并验证运行中阶段/点数/百分比进度；
- 单轴选择和输入重试；
- 完整/增量表头成本语义；
- log位置与实际权重两位小数；
- 选择合法点保存；
- 权重表显示weighted score、Changed和紧凑结构差异；
- Ctrl+C取消和partial保存确认。

### 17.8 WebUI真实浏览器

用全新启动的WebUI进程和 `2560×1440`：

1. capability存在时按钮可用，缺失时失败关闭；
2. 完整模式默认c=6生成7个预算点并显示重复方案；
3. log轴显示-5.0..5.0分界，详情实际权重正确；
4. 表格与SVG双向选择、键盘操作和aria-label可用；
5. 增量模式准备预设/回收后运行，成本列明确为净改装成本；
6. 取消和新请求替换停止任务，页面展示部分结果；
7. 选择点复用树、替代、预览和保存；
8. 同一预设批次供给两个节点时，页面批次详情只显示一次总价，保存后仍只计一次；
9. 同属性替代应用前显示“应用后联合重算”，应用后生成新批次账本；
10. 中英文切换保持结构、点选择和任务结果；
11. 浏览器控制台无未处理异常，后端日志无旧进程混用；
12. 保存JSON/Markdown内容与页面选择一致。

## 18. 实施顺序

1. 先为旧单点求解响应、增量严格目标和采购成本建立回归基线。
2. 引入敏感性dataclass、预算点、log映射、结构ID和纯函数测试。
3. 重构 `BuildModelArtifacts`，证明旧完整/增量单次求解等价。
4. 实现预设拆解索引、联合采购变量、唯一批次账本和完整模式敏感性测试；证明legacy不注入新来源。
5. 把联合采购接入增量模型，完成双实例池和容量测试。
6. 实现单点SolveIntent、solver注册、deadline和取消令牌。
7. 实现预算轴、参考方案、去重和点级经济投影。
8. 实现101格逻辑域上的自适应单调二分搜索、5点人机分界和partial验证语义。
9. 实现任务缓存、start/status/cancel/select API和capability；补拒绝旧增量策略。
10. 实现CLI完整/增量双轴交互和保存。
11. 实现WebUI控件、原生SVG、表格、选择、派生、中英文文案。
12. 更新README、English README、ReadmeForAi、architecture、algorithm和需求状态。
13. 运行focused tests、全套pytest、mypy、ruff和JavaScript语法检查。
14. 使用全新服务进程完成2560×1440真实浏览器验收和旧capability失败关闭测试。
15. 审查Git diff和项目树，清理pytest/cache/log/临时fixture/截图及确认无用文件，保留用户无关改动。
16. 选择性暂存需求3文件，审查staged diff，创建单一需求3提交并确认没有遗漏的需求3未提交变更。

## 19. 验收门槛

只有以下全部满足才可声明完成：

- 同步后的需求3所有Acceptance Matrix场景都有自动化或真实路径证据；
- 旧完整/增量单次优化兼容，性能严格目标没有退化；
- 联合拆解成本可独立手算，容量、重复实例、0下限和双实例池正确；
- 默认预算7点和自定义c+1点正确；
- 合成模型自适应分界与101格穷举oracle一致；
- 真实代表枪械在默认100秒内完成，超出能力时返回诚实partial而不越过deadline；
- CLI与WebUI完整支持full/incremental、两条轴、取消、选择和保存；
- 全新WebUI进程的2560×1440浏览器流程通过，旧capability失败关闭；
- `pytest`、`mypy src`、`ruff check .`、JS语法检查全部通过；覆盖率不低于项目95%门槛；
- 清理中间产物和无用文件并整理项目树；
- 更新文档状态并创建只包含需求3变更的Git提交，记录commit hash；
- 提交后没有遗漏的需求3未提交修改；若工作树仍脏，只能是已识别的用户无关改动。

## 20. 2026-08-27真实性能验收记录

使用当前PVE schema 2 generation、`maxDepth=3`、预算300,000 RUB、要求消音器、默认预算7点、
人机分界5、8个worker和120秒全局上限，在任务API真实路径运行：

| 枪械/模式 | 可达物品 | 墙钟 | 预算点 | 参考 | 实际权重点 | 分界 | 结论 |
|---|---:|---:|---:|---:|---:|---:|---|
| Vector full | 277 | 7.453s | 7/7验证 | 2/2验证 | 24 | 6 | complete |
| Saiga-12 full | 442 | 13.875s | 7/7验证 | 2/2验证 | 25 | 6 | complete |
| M4A1 full | 580 | 69.187s | 7/7验证 | 2/2验证 | 27 | 8 | complete |
| Vector incremental | 277 | 7.031s | 7/7验证 | 2/2验证 | 24 | 6 | complete |
| M4A1 incremental | 580 | 68.719s | 7/7验证 | 2/2验证 | 29 | 9 | complete |

五组均 `scanCompleted=101`、`boundariesProven=true`、`timedOut=false` 且无warning。这里的
`scanCompleted=101` 表示完整逻辑域已经证明，不表示实际运行了101次求解；实际点数见表。

同轮修复还验证 acquisition schema 1 current manifest 能通过刷新生成schema 2并保留旧generation；
schema 2内容哈希损坏仍由严格加载器拒绝。该行为同步回需求2及其详细设计。
