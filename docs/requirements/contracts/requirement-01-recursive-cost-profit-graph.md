# 需求1：递归成本与利润图

## Status And Ownership

- `legacy_status`：Implemented（冻结旧版的详细设计经四轮独立审阅通过；实现验收见旧版测试）
- `cli_status`：Implemented（M2；验收见 [`../../development/m2-acceptance.md`](../../development/m2-acceptance.md)）
- 优先级：P0
- 主要领域：市场数据、获得成本、预算、易货分析
- 依赖：现有 `api_client.py`、`flea_market_api.py`、模式/语言隔离和价格快照
- 后续消费者：需求2、需求3、需求4、现有优化器预算约束
- 详细设计：[需求1详细设计：递归获得成本与利润图](../designs/recursive-acquisition-cost-design.md)

> CLI v1 解释规则：本文的金额、路线、缺失值和隔离语义仍是正式合同；旧 `api_client`、HTTP、WebUI、后台 job 和浏览器验收文字仅作为 legacy evidence，不是新版实施要求。新版传输、进度和验收以需求 7 与 CLI clean-room 设计为准。

## Objective

建立一个统一、可解释、按模式隔离的获得成本领域服务。对任意物品和数量，服务应比较跳蚤购买、
商人现金购买和商人易货，递归解析易货输入物品的成本，返回当前策略下的最低可用路线、
备选路线、限制条件、覆盖率和可出售利润。

本需求的重点不是在市场页面多显示几个易货条目，而是让优化器、市场分析和后续三模式
比较共用同一个成本语义。

藏身处制作及全部藏身处相关条件暂不纳入本需求。即使上游提供 `crafts` 和 `hideout` 数据，也不
读取为获得路线，不计算制作成本、时间、燃料或制作利润。

## Terminology And Cost Policies

- 获得路线：从现金或其他物品获得目标物品的一种完整方式。
- 路线节点：商人购买、跳蚤购买、易货或不可定价来源。
- 物品节点：以稳定 item id 标识的物品和所需数量。
- 超边：需要多个输入物品才能产生一个或多个输出物品的易货关系。
- 重购成本：假设所有物品都需要重新取得时的完整获得成本。

本需求只支持重购成本。产品不读取玩家仓库，也不实现或预留 `cash_outlay`、机会成本和库存接口。

## User Stories

1. 用户可以查看一个配件的最低获得成本，并知道该价格来自跳蚤、商人还是易货。
2. 用户可以展开易货路线，看到每种输入物品、数量、子路线和小计。
3. 用户可以配置玩家等级、商人等级和未完成任务，只使用当前可获得路线；未填写资料按最松约束。
4. 用户可以切换“当前玩家可用”和“忽略解锁条件”并比较两者差异。
5. 用户可以看到跳蚤出售、商人出售和易货的净利润及数据置信度。
6. 优化器预算第一版即消费同一递归成本结果，而不在求解器中重新实现价格选择规则。

## Data Sources

| 数据 | JSON API 来源 | 关键字段 |
|---|---|---|
| 当前市场和物品 | `/{mode}/items` | `lastLowPrice`, `avg24hPrice`, `types`, `minLevelForFlea`, `buyFromTrader`, `sellToTrader` |
| 商人条件 | `/{mode}/traders` | `levels`, `resetTime`, `buyAllowed`, `buyProhibited` |
| 易货 | `/{mode}/barters` | `requiredItems`, `offeredItem`, `minTraderLevel`, `taskUnlock`, `buyLimit`, `restockAmount` |
| 任务条件 | `/{mode}/tasks` | task prerequisites and ids |
| 历史和深度 | `/{mode}/prices/{itemId}` | `price`, `priceMin`, optional `offerCount`, `timestamp`（只供现有市场分析按需读取，不进入获得成本快照） |

所有关系以 item id、trader id 和 task id 连接。名称只用于本地化展示。

## Functional Requirements

### R1-FR-001 Route Normalization

将所有来源标准化为统一路线结构，至少包含：

```json
{
  "routeType": "flea|trader|barter|mixed|unavailable",
  "outputItemId": "item-id",
  "outputCount": 1,
  "costRUB": 62000,
  "complete": true,
  "available": true,
  "requirements": [],
  "inputs": [],
  "source": {},
  "warnings": []
}
```

### R1-FR-002 Recursive Cost Resolution

目标物品的重购成本定义为所有完整且允许路线中的最小值：

```text
C(item, quantity) = min(flea, trader, barter routes)
```

易货路线成本：

```text
batches = ceil(requested output / route output)
barterCost = Σ C(input, batches × input quantity)
```

不得使用小数批次或按单件比例拆分不可拆分的易货，避免低估实际支出。

限额不足时，`mixed` 可以使用多个来源共同覆盖请求数量；`flea` 只允许跳蚤；`trader` 只允许
商人现金和商人易货，且递归输入同样禁用跳蚤。不同混合 segment 的多余产出不得互相复用。

### R1-FR-002A Flea Price Modes

默认 `smart`；高级设置支持 `composite`、`avg24h` 和 `last_low`。显著差异判定同时要求绝对差额
至少 1,000 RUB，各模式比例阈值为 PVE 45%、PVP 35%、PVPS 37%。`smart` 在普通差异时使用
`avg24hPrice`，显著差异时使用 `lastLowPrice`。`composite` 按报价深度在 25%..75% 之间调整
`lastLowPrice` 权重，模式深度基准分别为 31、18、25；详细公式和舍入见详细设计。

### R1-FR-003 Player Availability

路线可用性至少考虑：

- 游戏模式；
- 是否允许跳蚤以及玩家最低等级；
- 商人忠诚等级；
- `taskUnlock`；
- 游戏版本/edition限制（字段存在时）；
- `noFlea`；
- 当前价格是否存在。

购买限制和补货数量不应使路线永久不可用，但必须作为容量限制和警告返回。

用户不维护实时已购数量。静态 `buyLimit` 按“本周期尚未购买”作为理论容量；`restockAmount` 只作
信息展示。限额不足时，默认 `mixed` 策略可组合跳蚤、商人现金和商人易货；高级设置还可切换为
只用跳蚤或只用商人（商人现金和易货，递归输入同样禁用跳蚤）。

一次路线及一套优化结果中的所有分支必须共享静态限额容量，不能让不同递归分支或不同配件各自重复
消费同一 `buyLimit`。递归必须保留成本/容量非支配计划，父易货组合各输入的计划前沿，不能只组合
每个输入的最低路线。优化器把物品选择、采购计划选择、共享容量和预算直接联立求解；只能返回满足
联合约束的 build。

### R1-FR-004 Cycle Safety

解析器必须检测易货循环。循环中的路线可以作为不可完整解析的备选路线返回，但不得递归到
无限深度，也不得把循环输入视为零成本。实现应使用当前递归栈检测或强连通分量分析，并为合法
子问题使用记忆化缓存。

### R1-FR-005 Missing Data Semantics

- 缺失价格不是 `0 RUB`。
- 任一必需输入无法定价时，整条路线 `complete=false`。
- 无法定价的路线不得参与最低完整成本选择。
- 当没有完整路线时，返回结构化原因，而不是抛出普通 KeyError 或空结果。
- 缺失 `offerCount` 只影响流动性/置信度，不影响已有价格本身的可用性。
- 高级“允许无价物品”只允许已经通过来源、解锁、结构和容量检查但价格叶缺失的 partial plan 进入
  优化；partial plan 必须向父级传播其余已知成本和容量。锁定、策略禁止、缺外键、循环、深度限制、
  容量不足或单纯因截断未找到路线的物品不得借此放行。

### R1-FR-006 Profit Views

情报中心可选无、1、2、3 级，默认无。选择 1 至 3 级后，旁边显示藏身处管理等级（0 至 51 级，默认 0），切回无时隐藏并跳过提交。仅 3 级提供跳蚤手续费减免，减免比例为 `30% × (1 + min(管理等级, 50) × 1%)`，50 和 51 级均为 45%。按未取整手续费乘以剩余比例后四舍五入至整数卢布。

至少计算：

```text
fleaNet = target sell price - flea fee
fleaProfit = fleaNet - acquisition cost
traderProfit = best trader sell price - acquisition cost
profitRate = profit / acquisition cost
```

所有利润必须标注重购成本、目标出售价格口径、手续费假设和数据时间。报价深度可以作为风险指标，
不得转换为预计成交量。

### R1-FR-007 Alternative Routes

结果返回最佳路线和有界数量的备选路线。默认至少保留：

- 最低完整成本路线；
- 最低完整混合路线；
- 最低成本的跳蚤、商人和易货代表路线各一条。

相同成本使用路线类型和稳定 id 做确定性排序；本地化来源名称不得参与数值排序。

## Domain Model And Cache Identity

建议新增独立领域模块，例如 `acquisition_graph.py` 和 `acquisition_service.py`，不得把递归算法写入
`web_service.py`。缓存键至少包含：

```text
schema version + game mode + numeric snapshot content identity
+ item id + quantity + price mode + source policy + player availability fingerprint
```

本地化名称变化不应使纯数值图重新计算；展示缓存可以单独包含 locale。快照必须另外提供每次刷新都
唯一的 generation identity，用于过期确认、并发保护和结果冻结；即使刷新内容相同也不得复用旧确认。

## Proposed API Contract

能力标识：

```json
{"optimizerCapabilities": {"recursiveAcquisitionCost": 1}}
```

建议请求：

```json
{
  "gameMode": "pve",
  "locale": "zh",
  "itemId": "item-id",
  "quantity": 5,
  "priceMode": "smart",
  "sourcePolicy": "mixed",
  "maxDepth": 1,
  "availabilityMode": "player",
  "playerProfile": {
    "level": 32,
    "traderLevels": {"trader-stable-id": 3},
    "incompleteTaskIds": [],
    "allowFlea": true
  }
}
```

响应必须回显模式、价格模式、来源策略、玩家限制摘要、快照时间和数据覆盖率。默认数量为 5，合法
范围为 1..10,000；易货递归上限可选 0、1、2、3，默认 1。0 禁用所有易货，目标物品的首次兑换计一层。

## WebUI Requirements

- 市场详情和优化结果中的价格可展开为获得路线树。
- 每层显示物品、数量、路线类型、成本、小计、解锁条件和缺失原因。
- 提供价格模式、来源策略和“当前玩家可用/忽略解锁条件”切换。
- 路线树按需展开；首屏不得一次渲染完整图。
- 打开市场页面不触发构图或网络请求。用户明确刷新/计算后才允许执行。
- 只按 `2560 × 1440` 验收，路线树应在桌面侧栏或详情区域中完整可读。

## Non-Functional Requirements

- 同一请求中的重复子问题只解析一次。
- 默认最大递归深度为 1，高级设置硬上限为 3；默认最大返回备选 8、每节点路线 12、节点 128，
  并用截断警告说明是否仍能证明最优。
- 对完整快照预建索引，禁止在每个递归节点线性扫描全部易货。
- 数量 10,000 的混合路线不得建立稠密的“数量 × 全部组合”表；状态/转移达到硬上限时返回
  `optimality=not_proven`，不得将截断解释为不可行。
- 三种模式的图、价格和缓存绝对隔离。
- 计算过程不得修改上游原始快照对象。
- 任何用户输入数量和价格必须做非负、整数和合理上限验证。

## Out Of Scope

- 自动读取玩家仓库；
- 预测真实成交速度；
- 自动下单、挂单或跨模式套利；
- 藏身处制作、设施等级、制作时间、燃料、技能加成和制作利润；
- 把任务奖励当作可无限重复的稳定获得路线。
- 玩家仓库、已有材料、现金支出策略、机会成本以及相关预留接口。

## Acceptance Matrix

| 场景 | 预期证据 |
|---|---|
| 现金/跳蚤二选一 | 选择更低完整成本并保留另一条备选路线 |
| 两层易货 | 正确递归、数量取整和小计相加 |
| 路线循环 | 有界终止，循环路线不参与最低成本 |
| 商人/任务锁定 | 玩家模式排除，忽略限制模式可见并标注锁定原因 |
| 无价格输入 | 路线不完整，不以零成本取胜 |
| 允许无价 | 纯缺价叶可进入并保留其余已知成本/容量；锁定或结构无效物品仍被排除 |
| `noFlea` | 忽略残留跳蚤字段 |
| 三模式相同 item id | 结果和缓存互不污染 |
| 利润 | 独立重算手续费、净收入、利润和利润率 |
| 跨分支共享限额 | 路线树和整套 build 不会重复消费同一静态 buyLimit |
| 相同内容再次刷新 | generation 改变、旧过期确认失效，冻结结果仍保持原金额 |
| WebUI被动加载 | 进入页面不会产生市场请求 |
| 旧后端 | 缺少 capability 时前端失败关闭 |

## Delivery Phases

1. 跳蚤/商人/易货路线标准化、索引、递归成本和循环测试。
2. 玩家可用性、价格/来源策略和优化器价格桥接。
3. 利润计算、路线树 WebUI 和详情接口。
4. 性能、三模式隔离、缺失数据和真实浏览器验收。
