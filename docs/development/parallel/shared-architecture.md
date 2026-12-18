# Shared architecture and integration contracts

本文件冻结并行开发必须共同遵守的接口语义。它不新增产品需求；若与正式 requirement/decision 冲突，以正式文件为准，并由集成负责人记录变更。

## 1. 产品边界

- CLI v1 是短生命周期前台命令，不启动 HTTP、GUI、浏览器、resident process、全局热键或屏幕捕获。
- 普通计算和查询绝不隐式联网。只有用户明确执行的 refresh/provider update 可访问外部源。
- 一个 SQLite 数据库承载所有模块；各领域保持唯一 writer 和独立表前缀。
- 数据身份使用稳定 ID、revision/generation、mode、profile revision 和规则版本；名称/locale/终端格式不进入数值身份。
- modes 固定为 `pve`、`pvp`、`pvps`，禁止跨模式回退或补值。
- 缺失价格、路线、引用或能力不得变成 0、空成功或其他模式数据。

## 2. 分层合同

```text
CLI parser/renderer
  → command fragment
    → application service
      → pure domain + solver port
      → read-only projections
      → module repository
```

禁止：

- CLI handler 直接拼业务 SQL；
- domain 层读取 SQLite、文件系统或网络；
- 一个模块写另一个模块的表；
- renderer 重新计算成本、属性或身份；
- repository 从 `raw_json` 推断已经存在正式关系表的业务事实。

## 3. ComputationContext

所有会产生价格、方案、敏感性或历史结果的用例必须冻结并回显：

```text
schemaVersion
mode
catalogRevision
economyGeneration
profileRevision (optional)
rulesVersion
versioned parameters/settings identities
contextIdentity
```

同一次计算中的 Catalog/Economy/Profile/settings 必须来自同一冻结上下文。运行过程中 active pointer 改变不能让当前计算静默换数据；发布前若合同要求 freshness，则失败关闭或明确保存为 stale/invalid 派生结果。

## 4. Loadout application contract

Wave 1 应稳定以下共享形状，具体 Python 名称可由 T11 定稿，但语义不能变：

```text
LoadoutApplicationService
  optimize(request, execution) -> LoadoutApplicationResult
  preset(request, execution) -> LoadoutApplicationResult
  reprice(request, execution) -> LoadoutApplicationResult
  substitute(request, execution) -> SubstituteApplicationResult
  sensitivity(request, execution) -> SensitivityApplicationResult
  head(request, execution) -> HeadApplicationResult
```

固定流水线：

```text
validate request
→ freeze snapshot
→ build reachable model
→ solve/evaluate
→ build canonical tree and unique procurement ledger
→ independent full revalidation
→ one immutable application result
→ optional explicit save/export
```

### 4.1 统一结果 envelope

至少包含：

```text
schemaVersion / command / status
networkRequested=false
request
context / contextIdentity
elapsedMs
partial / incompleteReasons
warnings / diagnostics
persistence{requested,saved,resultId,parentResultId}
exports
domain result
```

human/JSON/Markdown 必须从同一个冻结结果投影，不允许各自重新计算。

## 5. Solver port

production solver 必须接受：

- 冻结的、已经投影的 model；
- 单一 absolute deadline；
- stop token；
- progress sink；
- versioned objective/constraints。

必须返回：

```text
OPTIMAL | FEASIBLE | INFEASIBLE | UNKNOWN | CANCELLED
solution (optional)
bestBound (when available)
allStagesOptimal
candidateComplete
procurementComplete
diagnostics
```

只有 `OPTIMAL` 且候选、路线和采购证明完整的点能证明 sensitivity boundary。当前 `solve_from_zero` 与 `solve_incremental` 保留为独立小图 oracle，不能成为 production adapter 的别名。

## 6. Loadout 不变量

- compatible、required slot、item/category/slot conflict、disabled、profile availability、capacity、budget、attribute threshold 和 lock 都是硬约束。
- 最终武器树中同一 item ID 最多一个；defaultPreset 基线允许不同路径存在重复实例。
- defaultPreset 是普通增量模式唯一基线；自定义树和保存结果不能静默代替。
- 普通 optimize 不得使用 sensitivity 专属的联合默认预设拆解来源。
- 所有成本只从唯一 `procurementBatches` 汇总；节点只引用 batch ID，不能重复携带整批成本。
- 缺失获得路线不能按 0 成本成为合法最优解。
- 回收证据缺失时，收益视图 unavailable；Loadout 保守预算可贡献 0，但必须带原因。
- result immutable；reprice/substitute/manual edit 产生新 result 并保留 parent。
- 只有显式 manual-tree + `allowViolationSave` 可保存 `valid=false`；普通 optimize/preset 不发布违规结果。

## 7. Head taxonomy

头部角色必须来自版本化、签署、关系化的 Catalog taxonomy：

```text
helmet
attachment
eye_coverage
face_cover
headset
headset_blocking
night_vision
thermal
```

需要 revision、taxonomy version、complete flag、role→category 关系和内容 hash。禁止按英文名称、类别名称片段或 UI 标签猜角色。正式合同缺失时 provider 必须失败关闭。

## 8. Result 与 artifact

- `ResultRepository` 是 `platform_results` 唯一 writer；领域 repository 和统一索引在同一事务发布。
- 统一索引只保存稳定路由信息，不复制领域完整 payload。
- `result show` 先验证索引→领域路由、schema、parent/context，再返回冻结对象。
- `result export` 只能导出已验证的 `ResultView`；目标存在时不覆盖；文件 hash/byte count 写入 receipt。
- CLI 短生命周期下不存在跨进程“当前结果”；`result save` 必须保存由同一命令产生或明确指定的完整 application result。

## 9. M4/M5/M6 模块边界

### Market

只读取 Catalog/Economy/Loadout；拥有 market analysis/filter/history aggregate。三模式固定三列，单列失败不影响其他列，不补 0。

### Ritual

只读取 Catalog/Economy/Profile；拥有 ruleset/recipe/plan/active/reward。规则版本和证据状态必须进入结果身份；不能把社区推测伪装成已验证规则。

### Scanner

只读取本地图片、Catalog/Economy/Profile；拥有 resource version/correction/diagnostics。默认不保存图片；候选必须允许 ambiguous/not_found；Future desktop 能力不进入 CLI v1。

## 10. 错误、输出和退出码

- `0`：命令合同内完成；某些明确支持 partial 的操作可成功返回 partial。
- `2`：参数、输入 schema、互斥选择或用户校验错误。
- `3`：数据库、active revision、evidence、result 或 capability 缺失。
- `4`：显式外部 provider/solver adapter 不可用或失败。
- `5`：锁冲突、取消、deadline、发布前 context 冲突。
- `10`：未预期内部错误。

错误只写 stderr，不能泄漏绝对路径、堆栈、令牌或原图。成功业务 JSON 只写 stdout；进度写 stderr，并使用稳定 phase code。

## 11. 验收共同要求

- 本机 Windows/Python 3.12；不宣称跨平台支持。
- deterministic ordering 和 stable identity 必须用输入乱序反例证明。
- migration 必须覆盖旧版本升级、重复执行、失败回滚、不可变触发器和备份恢复。
- 全量 pytest 必须达到 branch-aware coverage 95%。
- Ruff check、Ruff format、mypy source+tests、design validator、相关 golden 和 `git diff --check` 全绿。
- 每个里程碑完成前必须进行一个不读取 legacy 源码的独立只读审查。
