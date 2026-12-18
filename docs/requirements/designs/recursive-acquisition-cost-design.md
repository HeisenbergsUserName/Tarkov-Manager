# 需求1详细设计：递归获得成本与利润图

## 1. 文档状态

- 设计状态：独立审阅通过，可作为实现基线
- 审阅记录：2026-08-25，经四轮独立审阅；所有阻塞/高严重度问题已闭环
- 对应需求：`requirement-01-recursive-cost-profit-graph.md`
- 实现范围：Python 领域层、持久化快照、优化器预算桥接、Web API、WebUI、中英文文案、测试与验收
- 设计基线日期：2026-08-25
- 上游模式：应用 `pve` / `pvp` / `pvps` 分别映射到 JSON API `pve` / `regular` / `pvp-season`

本文是需求1的实现级设计。此前需求文档与本文冲突时，以用户在 2026-08-25 明确确认并记录在
本文第 2 节的决定为准；实现前同步修订需求文档中的旧成本策略描述。

## 2. 已确认产品决定

1. 第一版直接让优化器使用递归获得成本，不保留“市场页先行、优化器后接入”的过渡阶段。
2. 不读取、记录、上传或推断玩家仓库；现在和将来都不为玩家库存预留接口。
3. 删除 `cash_outlay` 和 `opportunity` 产品策略。系统只提供“重购成本”：所有输入物品都按当前
   允许的获得路线重新取得。
4. 价格模式按游戏模式分别保存，默认 `smart`，可选 `composite`、`avg24h`、`last_low`。
5. 来源策略按游戏模式分别保存，默认 `mixed`，可选 `flea`、`trader`。
6. `mixed` 可组合跳蚤、商人现金和商人易货；`flea` 只允许跳蚤；`trader` 允许商人现金和商人
   易货，且递归输入也不允许使用跳蚤。
7. 易货批次数必须向上取整。多余产出只显示，不抵扣、不出售，也不跨路线复用。
8. 默认查询数量为 5，最小 1，最大 10,000，只接受整数。
9. 易货递归上限默认 1，允许 0、1、2、3。
10. 玩家资料为空时采用最松约束：最高玩家等级、最高商人等级、任务视为完成、允许跳蚤、
    edition 不限制。自定义资料中未填写的字段仍采用最松约束。
11. 不跟踪用户当前周期已经购买的数量，也不预留实时限购接口。API 的静态 `buyLimit` 作为
    “假设本周期尚未购买”的理论容量；`restockAmount` 仅展示，不作为实时库存保证。
12. 外币报价使用上游 `priceRUB` 参与比较，UI 同时显示原始币种金额和折算 RUB。
13. 无价物品默认不允许进入优化器；高级开关允许后，结果只声明“已知成本满足预算”。
14. 快照超过 72 小时后，在用户主动查看成本、利润或启动优化时要求确认；进入页面本身保持被动。
15. 第一版同时交付领域服务、优化器接入、市场详情路线树、优化结果路线展开、玩家资料、价格与
    来源高级设置、快照刷新/过期提醒和中英文 UI。
16. 藏身处制作、制作利润、制作时间、燃料、设施等级、技能加成和任务奖励获得路线均不进入成本图。

## 3. 目标与非目标

### 3.1 目标

对任意有效 item id 和数量，基于同一模式的完整数据快照：

- 枚举跳蚤、商人现金、商人易货和允许的混合路线；
- 递归解析易货输入，检测循环并对合法子问题记忆化；
- 按玩家可用性、来源策略和价格模式选择最低完整成本；
- 返回可解释的最佳路线、代表性备选、缺失原因、容量、覆盖率、置信度和快照身份；
- 计算跳蚤/商人出售利润；
- 为优化器提供同一份严格成本报价，不在 CP-SAT 中复制价格选择规则。

### 3.2 非目标

- 玩家仓库、已有材料、`cash_outlay`、机会成本；
- 藏身处制作和全部藏身处成本条件；
- 玩家实时商人库存或已消耗限额；
- 成交量、成交速度和自动交易；
- 跨模式回退或套利；
- 将多余易货产出复用于另一条路线；
- 自动判断价格变化由哪次游戏补丁造成。UI 只能说“显著价格变化”，不能断言更新原因。

## 4. 当前代码差距与迁移边界

当前 `budget.py` 只比较单件商人现金价和跳蚤价；`optimizer_prices.py` 只保存优化器涉及物品的
价格字段；`flea_market.py` 的易货结构用于市场展示，不提供递归成本。新实现遵循以下边界：

- 递归算法不得写入 `web_service.py`、`webui.py` 或 CP-SAT 建模函数。
- `api_client.py` 继续负责 HTTP 和原始 JSON 形状校验；新增快照适配器只消费经过验证的数据。
- `flea_market.calculate_flea_fee` 提取/扩展为可复用手续费实现，市场雷达与利润服务使用同一函数。
- `budget.py` 变成优化器和成本领域之间的薄桥接层；旧的单件二选一逻辑仅作为旧快照兼容代码，
  不得在新 capability 下参与求解。
- `optimizer_prices.py` 第一版保留文件读取兼容性和旧测试，不再作为递归 capability 的价格来源。
- CLI 和 WebUI 都消费同一成本服务；CLI 不静默联网。

## 5. 模块设计

新增模块：

```text
src/tarkov_optimizer/
├── acquisition_models.py     # 枚举、不可变请求/路线/结果模型和序列化
├── acquisition_snapshot.py   # 获取、校验、裁剪、原子保存、加载和过期判断
├── acquisition_pricing.py    # smart/composite/固定字段价格与置信度
├── acquisition_graph.py      # 快照索引和来源标准化
└── acquisition_service.py    # 递归、混合路线、利润、缓存和 quote book
```

现有模块修改职责：

```text
api_client.py       HTTP 传输与基础响应验证
paths.py            新快照/标签路径
budget.py           接受 AcquisitionQuoteBook，不自行解析易货
optimizer.py        把 quote book 传入预算、结果树和备选项
alternatives.py     用递归成本排序同属性备选并验证未知成本
web_service.py      编排快照/服务，不承载算法
webui.py            新路由和结构化错误码
web_assets/*        设置、过期确认、路线树和利润 UI
cli.py              显式刷新入口及本地快照消费
```

领域对象使用 frozen dataclass 和 `Literal`/枚举；HTTP 边界才转换为 camelCase JSON。所有成本以
整数 RUB 保存，内部加权计算使用 `Decimal`，最终采用 `ROUND_HALF_UP`，避免 Python 银行家舍入。

## 6. 数据快照

### 6.1 快照目的

快照保证一次递归和一次优化使用同一时刻的数据，避免递归中途价格变化；同时提供离线重复计算、
结果追溯、模式隔离和缓存身份。快照不是历史价格，也不代表未来成交价格。

### 6.2 上游请求

一次显式刷新获取当前模式的：

```text
/{mode}/items
/{mode}/traders
/{mode}/barters
/{mode}/tasks
```

并获取 items、traders、tasks 的 `zh` 与 `en` 翻译资源。`barters` 只按稳定 id 连接，不需要翻译
端点。不得请求 `crafts` 或 `hideout`。价格历史仍由现有市场分析按需获取，不进入获得成本快照。

### 6.3 数值快照内容

数值快照只保留成本图需要的字段：

- item：id、基础价、`lastLowPrice`、`avg24hPrice`、`lastOfferCount`、`updated`、`fleaMarketFee`、
  `minLevelForFlea`、types、
  `buyFromTrader`、`sellToTrader`、edition/version 限制字段（存在时）；
- trader：id、等级上限/等级条件、resetTime、货币及必要的买卖限制字段；
- barter：id、trader id、`requiredItems`、`offeredItem`、`minTraderLevel`、`taskUnlock`、
  `buyLimit`、`restockAmount`；
- task：id、前置 id 和用于展示/搜索的关联键。任务前置关系不用于自动推断完成状态。

任何名称不进入数值内容哈希。

### 6.4 文件与身份

```text
config/acquisition/
├── pve/
│   ├── current.json                       # 原子 manifest 指针
│   └── generations/<generation-id>/
│       ├── numeric.json
│       ├── labels_zh-CN.json
│       └── labels_en.json
├── pvp/...
└── pvps/...
```

整个 `config/acquisition/` 是本地运行数据并加入 `.gitignore`。调用点只通过 `paths.py` helper 取得
路径，不拼接字符串。第一版不自动删除旧 generation，避免清理过程误删仍被旧结果引用的数据。

数值快照 envelope：

```json
{
  "schemaVersion": 1,
  "gameMode": "pve",
  "sourceMode": "pve",
  "contentId": "sha256-of-canonical-numeric-content",
  "generationId": "sha256-of-mode-schema-content-fetched-at-and-refresh-nonce",
  "fetchedAt": "2026-08-25T06:28:09Z",
  "sources": {},
  "counts": {"items": 5312, "traders": 0, "barters": 789, "tasks": 0},
  "data": {}
}
```

`contentId` 只表示数值内容，可用于复用纯数值 memo；`generationId` 唯一标识一次成功刷新，输入
还包含加密随机 refresh nonce，因此即使内容和时钟值都相同也不同。标签文件包含 schema、mode、
locale、generationId 和按实体类型分组的 id→name。
标签变化不改变 `contentId`；展示缓存另含 locale 和 generationId。

### 6.5 刷新原子性

1. 并发下载所有必需基础端点和两种语言资源。
2. 验证根对象、实体容器、稳定 id、引用字段和数值范围。
3. 在内存中标准化并构图试运行。
4. 任一基础端点失败：保留当前 manifest，不创建可见的新快照。
5. 某个翻译端点失败：新 generation 复制上一代对应标签或写英文回退，并返回警告。
6. 在新的 generation 目录写齐 numeric 和两种标签并完成校验。
7. 最后以 `Path.replace` 原子替换唯一的 `current.json` manifest；进程中断只会留下未引用目录。
8. manifest 成功替换后才切换 WebState 中的服务实例。

### 6.6 过期与被动加载

- `age > 72h` 定义为过期；恰好 72h 不过期。
- `GET /api/state` 和页面切换只读取本地元数据，绝不联网或构图。
- 用户点击路线计算、利润计算或优化时：
  - 无快照：返回结构化 `snapshot_required`；UI 提供“刷新后继续”。
  - 过期且请求未携带确认：返回 `stale_snapshot_confirmation_required`。
  - 用户选择继续：请求携带当前 generation id 的确认，本次页面会话不重复提醒同一 generation。
- 用户点击刷新是唯一网络刷新入口；刷新失败时旧快照仍可在明确确认后使用。
- 页面始终显示抓取时间、上游 item `updated` 范围、模式、状态和过期标记。

## 7. 市场价格算法

### 7.1 分析基线

2026-08-25 对允许跳蚤且同时具备两个价格字段的横截面分析：

| 模式 | 有效样本 | 差异中位数 | 差异 85% 分位 | 显著阈值 | 报价深度 P90 |
|---|---:|---:|---:|---:|---:|
| PVE | 3702 | 13.5% | 44.3% | 45% | 31 |
| PVP | 3554 | 8.3% | 35.0% | 35% | 18 |
| PVPS | 3437 | 11.0% | 36.4% | 37% | 25 |

阈值和深度基准属于 `pricingAlgorithmVersion=1`，不会随每次快照自动漂移。未来重新分析后通过
算法版本升级，而不是就地改变旧结果。

### 7.2 有效字段

- 正整数 `avg24hPrice` 和 `lastLowPrice` 才有效；0、负数、布尔值和非数值视为缺失。
- `types` 包含 `noFlea` 时，无论是否残留价格字段，跳蚤路线都不存在。
- `lastOfferCount` 是非负整数报价深度，只影响置信度/综合权重，不代表成交量。
- 两个价格都缺失时跳蚤路线 `complete=false`；不得使用 0 或 basePrice 回退。

### 7.3 smart（默认）

```text
relativeGap = abs(lastLowPrice / avg24hPrice - 1)
absoluteGap = abs(lastLowPrice - avg24hPrice)

significant = relativeGap >= modeThreshold AND absoluteGap >= 1000
smartPrice = lastLowPrice if significant else avg24hPrice
```

模式阈值：PVE 0.45、PVP 0.35、PVPS 0.37。只有一个字段时使用存在的字段，增加
`single_price_fallback` 警告并降低置信度。

### 7.4 composite

综合价格是将当前最低报价向 24 小时稳定锚点收缩：

```text
if offerCount == 0:
    spotWeight = 0
else:
    spotWeight = 0.25 + 0.50 * min(1, ln(1 + offerCount) / ln(1 + depthP90))

if significant and offerCount > 0:
    spotWeight = max(spotWeight, 0.75)

compositePrice = round_half_up(
    avg24hPrice * (1 - spotWeight) + lastLowPrice * spotWeight
)
```

`depthP90` 分别为 PVE 31、PVP 18、PVPS 25。只有一个字段时直接使用该字段，不做加权。

### 7.5 手动模式

- `avg24h`：优先 avg24；缺失时回退 lastLow 并警告。
- `last_low`：优先 lastLow；缺失时回退 avg24 并警告。
- 用户自定义利润挂单价覆盖价格模式，但不改变获得成本的价格模式。

### 7.6 置信度

响应使用 `high | medium | low | unavailable`，并返回原因数组，不伪造精确概率：

- high：双价格完整、快照未过期、报价深度达到当前模式中位数、未发生字段回退；
- medium：双价格完整但深度较低，或 smart 检测到显著变化；
- low：单字段回退、快照过期、PVPS 显著变化且深度低，或上游约束字段不完整；
- unavailable：无可用价格。

多个原因取最低等级。由于用户明确认为 PVPS 长期样本稳定性不足，PVPS 的总体市场置信度最高为
`medium`，并固定返回 `pvps_limited_longitudinal_confidence`；单个字段完整性仍单独报告，避免把
“字段完整”误写成“市场长期可靠”。

## 8. 玩家可用性

请求模型：

```json
{
  "availabilityMode": "player",
  "playerProfile": {
    "level": null,
    "traderLevels": {"trader-id": 3},
    "incompleteTaskIds": ["task-id"],
    "allowFlea": null,
    "edition": null
  }
}
```

最松约束规则：

- `level=null`：视为满足全部玩家等级要求；
- 缺少某 trader id：视为该商人最高等级；
- task id 不在 `incompleteTaskIds`：视为完成；
- `allowFlea=null`：视为 true；
- `edition=null`：不应用 edition 排除；
- 未知任务/商人 id 不导致崩溃，返回 `unknown_profile_reference` 警告。

`availabilityMode=ignore_unlocks` 忽略等级、任务和 edition 锁定，但仍遵守：模式、`noFlea`、价格
存在性、来源策略、静态容量和安全限制。UI 的自定义资料使用“未完成任务”而不是“已完成任务”
列表，才能保持未填写即最松约束。

## 9. 领域模型与 JSON 契约

### 9.1 请求上下文

```text
AcquisitionContext
  game_mode
  price_mode
  source_policy
  availability_mode
  player_profile
  max_depth
  max_nodes
  max_routes_per_node
  max_alternatives
  expected_generation_id
  confirmed_stale_generation_id
```

locale 不进入数值上下文；仅在序列化展示时加入。

### 9.2 标准路线

`routeType` 扩展为：

```text
flea | trader | barter | mixed | unavailable
```

标准响应：

```json
{
  "routeType": "barter",
  "routeId": "barter:stable-id",
  "outputItemId": "item-id",
  "requestedCount": 5,
  "outputCount": 2,
  "transactionCount": 3,
  "producedCount": 6,
  "surplusCount": 1,
  "costRUB": 62000,
  "complete": true,
  "available": true,
  "capacity": {
    "transactionLimit": 5,
    "sufficient": true,
    "restockAmount": 100000,
    "restockIsInformational": true
  },
  "capacityUsage": {"offer-or-barter-id": 3},
  "requirements": [],
  "inputs": [],
  "segments": [],
  "source": {},
  "confidence": {"level": "medium", "reasons": []},
  "warnings": []
}
```

`mixed` 使用 `segments` 表示每个来源承担的数量；普通易货使用 `inputs` 表示递归材料。

### 9.3 结果

```json
{
  "schemaVersion": 1,
  "gameMode": "pve",
  "locale": "zh-CN",
  "snapshot": {
    "contentId": "...",
    "generationId": "...",
    "fetchedAt": "...",
    "sourceUpdatedAt": "...",
    "ageHours": 1.2,
    "stale": false
  },
  "request": {},
  "item": {"id": "...", "name": "..."},
  "bestRoute": {},
  "alternatives": [],
  "coverage": {
    "visitedSubproblems": 8,
    "completeSubproblems": 8,
    "candidateRoutes": 12,
    "completeRoutes": 10,
    "priceCoverageRate": 1.0,
    "routeCoverageRate": 0.8333
  },
  "profit": {},
  "warnings": [],
  "truncated": false
}
```

没有完整路线时仍返回 200 和 `bestRoute.routeType=unavailable`；无效输入、快照缺失/过期未确认、
模式或 generation id 不一致使用结构化 4xx。`contentId` 只标识可复用的数值内容，不能用于并发保护、
过期确认或结果冻结。

## 10. 图索引与路线标准化

`AcquisitionGraph.from_snapshot` 一次构建：

```text
items_by_id
traders_by_id
tasks_by_id
flea_offer_by_item_id
cash_offers_by_item_id
barters_by_output_item_id
best_trader_sell_by_item_id
```

构图要求：

- 不修改快照对象；必要字段复制为不可变领域值。
- 缺失 item 外键的易货保留为不完整路线并记录具体 id。
- 商人现金报价以 `priceRUB` 比较，保留 `price`、currency 和 currency item。
- `buyAllowed`/`buyProhibited` 只用于判断商人从玩家处回收物品，不限制已经明确存在的商人销售
  offer；商人出售路线由 item 的 `buyFromTrader` 与独立 trader/barter 数据确定。
- `sellToTrader` 只用于利润视图，不成为获得路线。
- 同一 id 重复记录确定性去重；内容冲突保留第一条稳定排序记录并警告快照质量问题。

## 11. 递归解析算法

### 11.1 深度语义

根物品深度为 0。`maxDepth=3` 允许最多 3 条连续易货边：

```text
target(0) -> input(1) -> input(2) -> input(3)
```

深度 3 的节点仍可用跳蚤或商人现金获得，但不得继续展开易货。达到限制的易货候选返回
`depth_limit_reached`，不参与最佳完整成本。

### 11.2 子问题键

```text
contentId
+ gameMode
+ itemId
+ quantity
+ priceMode
+ sourcePolicy
+ availabilityMode
+ playerProfileFingerprint
+ maxDepth
+ currentDepth
+ ancestorItemIdSetFingerprint
```

循环裁剪依赖祖先上下文，因此祖先 item id 集合的稳定 fingerprint 必须进入 key。用于展示的有序
递归栈仍随请求保存，以返回准确 cycle path。请求内若缓存带 cycle path 的诊断，键还必须包含有序
祖先栈 fingerprint；纯数值计划可只用祖先集合 fingerprint。任何包含截断、未知外键或循环候选的
结果都不写入跨请求共享 memo，只能在本请求内复用；locale、名称和 UI 展开状态不进入数值缓存。

### 11.3 单一路线

跳蚤：

```text
cost = selectedFleaUnitPrice * requestedQuantity
```

商人现金：

```text
transactions = requestedQuantity
cost = priceRUB * transactions
```

静态限额不足时该单一路线 `capacity.sufficient=false`，但作为备选返回；在 `mixed` 中可以承担不超过
限额的部分。

易货：

```text
transactions = ceil(requestedQuantity / outputCount)
produced = transactions * outputCount
surplus = produced - requestedQuantity
inputRequired = transactions * barterInputCount
inputPlanFrontier = resolvePlans(inputItemId, inputRequired)
planFrontier = nondominatedCartesianMerge(all inputPlanFrontiers)
```

同一条易货内相同 item id 的输入先合并数量再递归。每个子路线返回
`capacityUsage[stableOfferOrBarterId] = transactions`；父路线合并输入时累加向量，并按同一静态
`buyLimit` 校验总消耗。内部解析结果不是单一 `bestRoute`，而是有界的 `PlanFrontier`。父路线按输入
逐个做笛卡尔合并，每合并一个输入就立即删除被支配计划；只有某个输入没有完整计划，或全部组合
都超限时，整条易货才不完整。这样既不会让两个分支重复使用同一限购，也不会丢失“稍贵但少用
限额”的可行路线。

支配定义：在输出覆盖相同请求的前提下，计划 A 的成本不高于 B，且对容量全集中的每个稳定 id
都有 `usageA <= usageB`，并至少一项严格更优，则 A 支配 B。缺失的 usage 视为 0。每次合并按成本、
容量总消耗、segment 数、surplus、稳定 route id 排序，每个子问题保留最多 12 个非支配计划；达到
`MAX_FRONTIER_MERGES=2_000_000` 或计划上限会返回 `frontier_truncated` 和
`optimality=not_proven`。发生截断时仍可返回已经验证的完整计划，但不能据此断言全局最低或无解。
外部 `bestRoute` 和备选路线只在最终 frontier 完成后投影产生。

`PlanFrontier` 同时支持完整 `Plan` 和仅价格未知的 `PartialPlan`。PartialPlan 只能在一个已经通过
来源策略、玩家解锁、结构和容量检查的价格叶上产生；该叶增加 `unknownLeafCount=1`、未知部分对
`knownCostRUB` 贡献 0。父易货和 mixed 路线用完全相同的笛卡尔合并继续累加其他输入的
`knownCostRUB`、交易次数、surplus 与 `capacityUsage`，因此不会因一个输入缺价而丢掉其余 10 万
RUB 已知材料成本或共享限额。PartialPlan 沿用 Pareto 支配：unknownLeafCount、knownCostRUB 和
每一个容量消耗必须全部不劣且至少一项严格更优，不能按字段做词典序淘汰；它不参与普通
`bestRoute`，只在 `allowUnpriced=true` 的优化 quote book 中暴露。

锁定/策略禁止/结构缺失/循环/深度或容量不可行不会产生 PartialPlan；截断只影响最优性证明，也不能
凭空产生 PartialPlan。

### 11.4 混合路线

混合路线是非负成本、整数批次的最小覆盖问题：

```text
minimize sum(segmentCost(route, transactions))
subject to sum(transactions * routeOutputCount) >= requestedQuantity
           0 <= transactions <= staticTransactionLimit
           transactions is integer
```

实现使用稀疏有界动态规划，不把递归采购变量直接塞入枪械 CP-SAT：

1. 输出 1 件、线性成本的跳蚤/商人现金路线组成 residual fill：按单位成本和稳定 id 排序后贪心
   填充，有限商人路线先受 `buyLimit` 限制，跳蚤承担剩余量；这些路线不展开数量枚举。
2. 只有不可拆分的易货批次进入 DP。每条易货只生成 `0..min(buyLimit, ceil(request/output)+1)`；
   当前数据易货上限最大 50。
3. DP 状态为 `(processedBarterIndex, producedQuantity)`，产出只保留到
   `requestedQuantity + maxRouteOutputCount - 1`。
4. 每个状态保留上述 `PlanFrontier`：成本更低且对每个静态容量的消耗都不更多时支配另一 plan；
   每个状态最多保留 `maxPlansPerState=12`，截断即标记 `optimality=not_proven`。
5. 每次合并 plan 都累加并校验 capacity vector；然后用 residual fill 补足剩余数量。
6. 相同成本优先更少 segment、更少 surplus、更少容量消耗、稳定 route id。
7. 选择覆盖请求数量的最低状态，重建 `mixed.segments`。

为了遵守“多余产出不复用”，不同顶层 segment 独立解析其输入；两个不同易货 segment 即使需要
同一种下层材料，也不合并并共享下层批次余量。单个 segment 内的同 id 输入仍会合并。该语义使
路线树可解释、DP 成本可加且结果确定；响应用 `surplusNotReused=true` 明确回显。

复杂度边界：若易货数为 B、稀疏产出状态为 S、单易货枚举上限为 L、每状态保留计划为 K，则
时间上界为 `O(B*S*L*K)`，空间为 `O(S*K)`；residual fill 为 `O(D log D)`。公开请求另设
`MAX_DP_TRANSITIONS=2_000_000` 和 `MAX_DP_STATES=20_000`，超过即停止扩展并标记无法证明最优，
不能返回未标注的近似最低价。

`DEFAULT_MAX_NODES` 只统计唯一递归子问题 `(item, quantity, depth, ancestorFingerprint)`，DP state 和
transition 由上述两个独立限制统计。当前实测每物品最多 7 条直接路线、深度 5 最大约 40 个静态
图状态；实现后必须用真实算法补充 quantity=10,000 基准，未通过性能预算不得交付。

```text
DEFAULT_MAX_DEPTH = 3
HARD_MAX_DEPTH = 5
MAX_REQUEST_QUANTITY = 10_000
DEFAULT_MAX_NODES = 128
DEFAULT_MAX_ROUTES_PER_NODE = 12
DEFAULT_MAX_ALTERNATIVES = 8
MAX_DP_STATES = 20_000
MAX_DP_TRANSITIONS = 2_000_000
MAX_FRONTIER_MERGES = 2_000_000
```

超过任何限制时返回截断警告。若截断可能影响最佳路线，结果标记 `optimality=not_proven`；不得仍
宣称全局最低。当前完整 API 数据未超过每节点路线限制。

### 11.5 循环

使用当前递归栈中的 item id 检测循环。发现 `A -> B -> C -> A`：

- 生成 `complete=false` 的循环候选；
- 返回完整 cycle path；
- 不写入成功 memo；
- 不使用 0 成本；
- 继续评估同一节点其他现金/跳蚤/易货路线。

### 11.6 最佳与备选

只有 `complete=true` 且 `available=true` 的路线参与最佳选择。排序：

```text
costRUB
segmentCount
surplusCount
routeTypePriority (trader, flea, barter, mixed)
sourceStableId
routeId
```

备选去重后至少尝试保留：最佳路线、最低 flea、最低 trader cash、最低 barter、最低 mixed。不存在
的类型不生成占位。锁定、不完整和循环路线可在诊断区保留，但不挤占默认 8 条完整备选名额。

## 12. 缺失数据、覆盖率和错误

稳定原因码：

```text
unknown_item
missing_flea_price
flea_prohibited
flea_level_locked
trader_level_locked
task_locked
edition_locked
missing_trader_price_rub
missing_input_item
missing_input_price
capacity_insufficient
cycle_detected
depth_limit_reached
node_limit_reached
route_limit_reached
  snapshot_required
  snapshot_mode_mismatch
  snapshot_generation_changed
  stale_snapshot_confirmation_required
```

覆盖率分母只统计实际进入评估范围的候选和子问题；因深度/节点/路线限制未进入的数量单独报告，
不通过缩小分母美化覆盖率。

## 13. 利润

### 13.1 跳蚤利润

用户自定义挂单价默认是“每件价格”；未输入时使用当前 priceMode 解析出的每件价格。请求数量默认
5。高级设置 `offerPriceMode` 明确区分：

- `per_item`（默认）：输入为每件售价，作为一个含 count 件、可按件购买的 offer；
- `whole_stack`：输入为整组总售价，买家必须整组购买，对应 `requireAll=true`。

手续费公式版本化为 `fleaFeeFormulaVersion=1`，依据 Tarkov Wiki Trading 页面：

```text
feePerItem = V_O * T_i * 4^P_O + V_R * T_r * 4^P_R
T_i = 0.03
T_r = 0.03
```

沿用现有对 `P_O`/`P_R` 和 1.08 次幂的实现，并扩展为 count-aware：

```text
per_item:
    Q = count
    V_O = basePrice
    V_R = unitSellPrice
    gross = unitSellPrice * count

whole_stack:
    Q = 1
    V_O = basePrice * count
    V_R = wholeStackSellPrice
    gross = wholeStackSellPrice

fee = round_half_up((V_O*T_i*4^P_O + V_R*T_r*4^P_R) * Q * (1-discount))
```

该口径与 tarkov.dev schema 中 `fleaMarketFee(itemId, price, count, requireAll)` 对齐。情报中心可选无、1、2、3 级，默认无。选择 1 至 3 级后，旁边显示藏身处管理等级（0 至 51 级，默认 0），切回无时隐藏并跳过提交。仅 3 级提供跳蚤手续费减免，减免比例为 `30% × (1 + min(管理等级, 50) × 1%)`，50 和 51 级均为 45%。

```text
fleaGross = gross defined by offerPriceMode
fleaFee = count-aware fee
fleaNet = fleaGross - fleaFee
fleaProfit = fleaNet - acquisitionCost
fleaProfitRate = fleaProfit / acquisitionCost
```

获得成本为 0 时利润率为 null。返回 basePrice、count、requireAll、税率、减免、公式版本、来源
URL、价格模式和时间。

API 校验：数值快照保留 item 的 `fleaMarketFee`，在其已知报价口径可比较时返回
`apiEstimateRUB`、`localComparableFeeRUB` 和差异率；差异超过 5% 显示
`fee_formula_validation_difference`。另外保存 tarkov.dev `count/requireAll` 调用的脱敏离线 fixture，
用参数化测试校验本地公式。运行时不得为了全市场校验自动发 GraphQL 请求；若未来加入在线校验，
只能由用户主动利润动作触发。

利润缓存键必须额外包含 generationId、自定义售价、quantity、offerPriceMode、Intel 3 开关和
fleaFeeFormulaVersion；获得成本的纯数值 memo 不包含这些利润字段。

### 13.2 商人利润

选择合法 `sellToTrader`/`sellFor` 中最高 `priceRUB`：

```text
traderGross = bestTraderSellPriceRUB * quantity
traderProfit = traderGross - acquisitionCost
```

保留原币种与折算价。无合法商人回收价时该利润视图不可用，不使用 0。

## 14. 优化器接入

### 14.1 Quote book

`AcquisitionService.build_quote_book(item_ids, quantity=1)` 为当前优化上下文预计算：

```text
item id -> AcquisitionQuote(
  cost_rub,
  complete,
  confidence,
  best_route_summary,
  content_id,
  generation_id,
  warnings,
  plan_frontier_with_capacity_usage,
  frontier_truncated,
)
```

优化器中的每个枪械/配件实例数量为 1；当前模型禁止重复 item id，因此每个选择变量使用单件
计划前沿。quote book 在求解开始前冻结，求解过程中不联网、不刷新、也不改变价格模式。每个前沿
保留成本和容量消耗不同的非支配计划，因此“稍贵但避开共享限额”的路线仍可供整枪模型选择。

### 14.2 函数签名迁移

`optimize_build`、预算约束、树成本、同属性备选排序接受显式 `BudgetQuoteProvider`。旧调用不传时
保留当前单件价格 fallback，保证现有低层单元测试和非递归调用可迁移；WebUI/CLI 宣告
`recursiveAcquisitionCost=1` 后必须传新 provider，禁止静默 fallback。

采购计划变量：

- 对每个完整 Plan 建立 `y[item, plan]`，并约束 `sum(y[item,*]) = x[item]`；
- `allow_unpriced_items=true` 时，同样可为 11.3 定义的 PartialPlan 建立 y；其预算系数是传播后保留的
  `knownCostRUB`，未知计数系数是 `unknownLeafCount`，容量系数使用完整传播的 `capacityUsage`；
- 开关关闭时过滤全部 PartialPlan；若该 item 因此没有完整 Plan，强制 `x[item]=0`；
- `unknown_item`、`missing_input_item`、任何等级/任务/edition/noFlea/策略锁定、循环、深度/节点/
  路线/前沿截断或容量不足都不得转成 PartialPlan。若截断前已有完整 Plan 只能使用该 Plan 并标记
  not_proven；没有已验证 Plan 时不能把“未知是否存在”当作“仅价格未知”放行；
- 根枪是否计预算保持现有 `budget_include_root=false`；此时根枪视为用户已持有，不建立采购计划、
  可用性或容量约束。若显式启用 `budget_include_root=true`，根枪与配件一样必须存在合法采购计划。

同一 item 若存在多个价格未知但结构有效的路线，可形成多个非支配 PartialPlan 供联立模型选择。
PartialPlan 只表示“该可用获得路线的一部分价格未知”；它不能绕过玩家可用性，也不能让结果宣称
总预算已验证，最终必须显示“仅已知成本满足预算”。

“性能相同或接近”定义为：先在已经联立容量和预算的完整模型中求最大整数化性能 `S*`，再允许
`score >= S* - max(1 score quantum, ceil(abs(S*) * 0.005))`，即最多 0.5% 的容差。求解采用分阶段
目标而不是巨大混合权重：

1. 在总时限的 60% 内最大化性能；
2. 若第一阶段证明 OPTIMAL，固定上述性能下界，最小化未知价格实例数；
3. 固定未知数量最优值，最小化联立计划变量得到的已知采购成本；
4. 使用稳定 item id/结构做确定性选择。

若第一阶段只有 FEASIBLE，该 incumbent 已经满足联合容量与预算；禁止为了成本降低性能，后续只在
相同整数性能中减少未知数量和成本，最终仍标记 `optimality=not_proven`。每阶段共享同一个总
deadline，不重置 60 秒。这样未知成本的 0 系数不会获得系统性优势。

### 14.3 联立采购规划与预算验证

采购计划变量直接进入现有枪械 CP-SAT，而不是在产生 relaxed build 后延迟验证：

```text
for each item i:        sum_p y[i,p] = x[i]
for each capacity c:    sum_i,p usage[i,p,c] * y[i,p] <= buyLimit[c]
known acquisition cost: sum_i,p cost[i,p] * y[i,p]
budget:                 known acquisition cost <= maxBudgetRUB
```

不同 item 的 surplus 不共享。预算为空时仍保留计划选择和容量约束，以保证显示的整枪成本不重复
使用静态限额。因为第一阶段的性能目标已经在该联合可行空间中求解，`S*` 不会被一个采购不可行的
高性能配装错误抬高，也不会漏掉性能稍低但真正可执行的配装。

每个 item 默认保留最多 12 条非支配计划。若任何相关前沿截断：

- 找到的联合可行 build 可以作为 FEASIBLE incumbent 返回；
- 结果必须标记 `procurement_plan_truncated` 和 `optimality=not_proven`；
- 模型无 incumbent 时只能报告“在已枚举计划中未找到”，不能证明全局不可行。

所有内部重求解、冲突诊断和替代项检查必须复用同一个冻结 quote book、generation id 和总 deadline。
只有完整计划前沿未截断且 CP-SAT 证明最优时才返回 OPTIMAL。

### 14.4 结果冻结

结果包含：

- `acquisitionContext`（content/generation id、模式、价格/来源策略、玩家摘要、深度）；
- 每个已选节点的成本摘要和完整最佳路线树；
- 同属性备选的成本摘要；
- 已知总成本、未知数量和“仅验证已知预算”标记。

刷新快照不会自动改变已显示结果的结构或嵌入成本。若 generation 改变后用户切换同属性备选，UI 要求
重新优化，不能把新成本混入旧结果。generation 未改变时，应用同属性备选也必须把替换后的完整树
送入同一冻结 quote book 的联合采购模型，重新选择所有采购计划并验证容量与预算；验证失败则禁止
应用并显示具体的容量/预算原因。保存使用结果内嵌的 generation id、content id 和成本。

现有 `result_preview_payload`、`save_result_payload`、`prepare_result_for_display` 和
`refresh_result_total_price` 必须迁移：预览/保存只能补充名称、图片和纯展示字段，成本直接从结果
内嵌的联合采购 plan 重建；禁止读取当前 `self.items` 或当前 acquisition service 重算。现有冲突
诊断、回退求解、同属性替换和任何内部 `optimize_build` 调用都必须显式接收同一冻结 provider，
新 capability 下不允许旧价格 fallback。

### 14.5 CLI

- 数据菜单增加“刷新获得成本数据”，这是显式联网操作。
- CLI 优化只读取本地同模式快照；缺失时提示先刷新，不自动下载。
- 过期时在 CLI 明确询问是否继续；拒绝则返回结构化状态而不求解。
- CLI 使用默认 smart/mixed/depth 1/最松玩家资料；第一版不新增完整高级设置向导。

## 15. Web API

### 15.1 Capability

```json
{
  "optimizerCapabilities": {
    "recursiveAcquisitionCost": 1
  }
}
```

旧后端缺少 capability 时，前端禁用获得成本、递归预算和利润动作并提示重启/更新，不能回退旧算法。

### 15.2 状态

`GET /api/state` 增加：

```json
{
  "acquisitionSnapshot": {
    "available": true,
    "contentId": "...",
    "generationId": "...",
    "gameMode": "pve",
    "fetchedAt": "...",
    "sourceUpdatedAt": {"min": "...", "max": "..."},
    "ageHours": 2.4,
    "stale": false,
    "counts": {}
  },
  "acquisitionDefaults": {
    "quantity": 5,
    "priceMode": "smart",
    "sourcePolicy": "mixed",
    "maxDepth": 3,
    "hardMaxDepth": 5,
    "maxQuantity": 10000
  }
}
```

该接口不加载图、不联网。

### 15.3 刷新

`POST /api/acquisition/refresh`

请求只需当前 mode；locale 不决定数值图，刷新同时尝试两种标签。使用 WebState lock 防止同一进程
重复刷新。返回新状态、覆盖率、警告和已更新实体数。

### 15.4 解析

`POST /api/acquisition/resolve`

```json
{
  "gameMode": "pve",
  "locale": "zh-CN",
  "itemId": "item-id",
  "quantity": 5,
  "priceMode": "smart",
  "sourcePolicy": "mixed",
  "availabilityMode": "player",
  "playerProfile": {},
  "maxDepth": 3,
  "intelligenceCenterLevel": 0,
  "hideoutManagementLevel": 0,
  "customFleaSellPriceRUB": null,
  "offerPriceMode": "per_item",
  "allowUnpriced": false,
  "expectedGenerationId": "generation-seen-by-page",
  "confirmedStaleGenerationId": null
}
```

响应完整回显有效参数，不接受未知枚举。服务端以 WebState 当前 mode 为准并验证请求 mode 相同，
防止旧页面跨模式提交。`expectedGenerationId` 必须等于动作开始时捕获的当前代；过期数据只有在
`confirmedStaleGenerationId` 与同一代完全相等时才允许继续。刷新完成即使内容未变化也会创建新代，
因此旧确认必然失效。优化请求使用同样两个字段。

### 15.5 结构化 HTTP 错误

增加 `HttpActionError(status, code, message, details)`；handler 按其 status 返回，其他 ValueError 仍为
400、未分类运行错误仍为 500。主要状态：

- 400：输入类型/范围/枚举无效；
- 409：请求 mode/generation 与当前状态冲突；
- 428：缺失快照或过期未确认，UI 需要用户动作；
- 503：显式刷新失败且没有旧快照。

## 16. WebUI 详细设计

### 16.1 设计方向

保持现有 Tarkov 工业终端视觉，不重做全站。路线树采用“采购线路板”作为唯一新增视觉签名：竖向
线路、节点类型标牌、批次/小计和锁定警告共同表达物流流向。其余控件沿用现有字体、颜色、圆角和
面板层级，避免出现独立风格的通用卡片组件。

只按 2560×1440 验收；仍保留语义 HTML、键盘焦点和 reduced-motion，不新增其他视口验收范围。

### 16.2 全局/模式设置

在优化器预算区和市场详情共享“获得成本设置”摘要，完整设置放可折叠高级区：

- 价格：智能 / 综合 / 24h 均价 / 当前最低价；
- 来源：混合 / 跳蚤 / 商人；
- 递归深度：3、4、5；
- 当前玩家可用 / 忽略解锁；
- 自定义玩家进度开关；
- 玩家等级、商人等级、未完成任务、是否允许跳蚤、edition；
- 允许无价物品（默认关闭）；
- 情报中心和藏身处管理等级（默认均为 0）；
- 自定义跳蚤售价（可空）以及其口径：每件价格（默认）/整组总价。

设置在 localStorage 按 mode 保存。语言不是数值设置；切换语言保留数值选择，只重新渲染标签。

### 16.3 快照状态与确认

- 优化器原“更新配件价格”在新 capability 下变为“刷新获得成本数据”。
- 市场详情也提供同一动作，但两个按钮调用同一刷新服务和状态。
- 无快照/过期确认使用具有焦点圈定、Escape 关闭和返回焦点的 modal。
- 过期 modal 操作：刷新后继续、继续使用旧数据。关闭等价于取消当前动作。
- 对同一 generation id 选择继续后，本页面会话不再重复弹窗；刷新或切换模式后重新判断。

### 16.4 市场详情

现有市场详情首屏仍显示价格/潮汐，不自动计算路线。新增“获得成本”面板：

- 默认数量 5，可输入 1..10,000；
- “计算路线”按钮是唯一计算触发；
- 显示最佳成本、来源、置信度、快照时间、产出/余量和利润；
- 路线树首层渲染，子节点使用 `<details>` 按需展开；
- 备选路线按类型分组，不完整/循环/锁定路线放诊断折叠区；
- 原有 crafts/hideout 信息若继续展示，必须标记为“信息参考，不计入获得成本”。

### 16.5 优化结果

- 统计面板把旧“已知配件价格”改为“递归重购成本”，显示 generation、数据时间和策略。
- 每个结果树物品价格旁增加“查看路线”；点击展开嵌入的最佳路线树，不发网络请求。
- 无价节点显示明确原因，不显示 `0 RUB` 价格标签。
- 允许无价后显示固定警告：“预算只验证已知成本”。
- 同属性替代项显示递归成本摘要；同 generation 应用前重验整树容量/预算，失败则禁用；generation
  已改变时要求完整重新求解。

### 16.6 i18n 与可访问性

- 所有新增可见文案进入 `i18n.js`，不得在 JS 动态组件中新增仅中文字符串。
- 路线类型不能只靠颜色；同时显示文字和短标签。
- 路线展开按钮使用 `aria-expanded`/原生 details，成本更新区使用 polite live region，错误使用 alert。
- modal 管理初始焦点、Tab 圈定、Escape 和关闭后的焦点恢复。
- 所有数字输入有可见 label、min/max/step 和错误文本。

## 17. 缓存与并发

### 17.1 服务缓存

数值 memo 的顶层身份：

```text
schemaVersion + pricingAlgorithmVersion + contentId + gameMode
+ priceMode + sourcePolicy + availabilityFingerprint + maxDepth
+ ancestorItemIdSetFingerprint
```

子问题再加入 item、quantity、currentDepth。纯数值缓存不含 generationId、fetchedAt 或 locale；同内容
的新代可复用的只能是价格证据、结构和计划前沿。最终 confidence 必须在 memo 外按当前 generation 的
age/stale 状态重新合成，并在响应外壳绑定当前 generationId 和 freshness。序列化展示缓存包含 locale
和 generationId。含截断、未知外键或循环裁剪的结果只进入请求内 memo。

### 17.2 生命周期

- WebState 持有当前模式 acquisition service 的惰性引用；首次主动计算才从本地文件加载和构图。
- 模式切换丢弃服务引用和 memo；语言切换只丢弃展示缓存。
- 刷新成功以新 generation id 替换服务；旧的正在执行请求继续使用它开始时捕获的不可变服务实例。
- 使用单刷新 lock；普通只读解析可并发。memo 写入使用细粒度锁或每请求局部 memo＋只读共享索引。

## 18. 输入验证与安全

- quantity：严格整数 1..10,000，拒绝 bool、浮点字符串和科学计数法。
- depth：整数 0..3，0 禁用易货，目标物品的首次兑换计一层。
- price、fee、自定义售价：非负整数并限制在 64 位安全范围；成本累加溢出前返回错误。
- item/trader/task id 只作为字典键，不拼文件路径、URL path 或命令。
- 上游 URL 只由固定 base、已验证 mode 和固定 resource 生成。
- 日志不记录完整玩家资料，只记录 mode、generation id、请求数量、策略和结果状态。
- 保存的结果不包含账户、仓库或任何个人识别数据。

## 19. 测试设计

### 19.1 价格单元测试

- 各模式阈值正下方、正好、正上方；同时验证 1,000 RUB 绝对门槛；
- smart 普通/显著、composite 深度 0/1/P90/超过 P90；
- avg/last 手动模式和字段回退；
- `noFlea`、0/负数/bool/缺失字段；
- Decimal 半入舍入和算法版本回显；
- PVE/PVP/PVPS 参数互不串用。

独立期望值用文档公式手算，不从实现输出复制。

### 19.2 图与递归单元测试

- 现金/跳蚤二选一；外币 priceRUB 与原币展示；
- 两层和三层易货；深度边界；
- outputCount>1 的向上取整和 surplus；
- 同一易货重复输入 id 合并；
- 循环、自环、循环旁存在现金出口；
- 任一输入缺价导致整条路线不完整；
- player/ignore unlock、最松空资料、自定义未完成任务；
- 静态 buyLimit 和混合补足；trader-only 递归禁止 flea；
- 两个兄弟输入竞争同一 offer 容量时合并 `capacityUsage`，不得各自重复使用完整限额；
- A/B 最低路线争用同一限购、但 A 有稍贵不限量路线时，父易货通过非支配前沿找到可行组合；
- 菱形依赖、同一节点在不同祖先集合下求解，以及带回边/现金出口的图，验证祖先 fingerprint 不串缓存；
- 三模式相同 item id 缓存隔离；语言切换不重算数值；
- 节点/路线/备选截断及 `optimality=not_proven`。

### 19.3 混合路线独立算例

手算：请求 10 件，商人 3×8,000，易货 2 件/批且最多 1 批、成本 18,000，跳蚤 11,000/件：

```text
3 trader + 2 barter output + 5 flea
= 24,000 + 18,000 + 55,000
= 97,000 RUB
```

测试还覆盖：只有商人策略时容量不足、易货余量、相同成本确定性排序、请求 1/5/10,000。数量
10,000 使用构造的高分支 fixture 和一份脱敏真实快照基准，断言状态数/转移数不超过硬上限、进程
内存有界且在目标机器 2 秒服务预算内完成；触顶必须返回 `optimality=not_proven`，不能伪报无解。

### 19.4 快照测试

- 四基础端点成功；任一失败不覆盖旧快照；
- 翻译失败的回退；完整 generation 目录写完后原子切换 manifest；schema/mode/hash 校验；
- 内容完全相同的连续两次刷新保持相同 contentId、产生不同 generationId，旧过期确认失效；
- 72h 正好不过期、超过 1 微秒过期；时区统一 UTC；
- 页面 state 不触发 transport；resolve/optimize 无快照返回 428；
- 过期确认必须匹配当前 generation id；刷新后旧确认失效；
- 并发刷新去重和刷新期间只读旧快照。

### 19.5 优化器与集成测试

- 预算系数使用递归成本而不是旧 min(trader,flea)；
- 易货更便宜时改变可选方案；
- 多个已选物品竞争同一限额时，计划变量与 item 变量联立；高性能采购不可行时能找到较低性能的
  联合可行 build，而不是被 relaxed `S*` 锁死；
- 两个配件可分别选择稍贵但少用容量的下层计划，验证 plan frontier 没有只保留单件最低路线；
- 超时只返回满足联立容量和预算约束的 FEASIBLE 结果；
- 未定价默认排除，开关打开后未知数量/预算声明正确；
- `allowUnpriced` 的 PartialPlan 可被联合模型选择，保留所有已知成本和容量，不把未知叶伪装成完整报价；
- `allowUnpriced` 开启时，锁定、noFlea 且无其他路线、循环/缺外键物品仍不可选；只有结构与解锁
  有效且纯缺价的叶可生成 PartialPlan，并向父级传播其余已知成本与容量消耗；
- `allowUnpriced` 在 OPTIMAL 阶段按 0.5% 整数容差先减少未知数；只有 FEASIBLE 时不降低性能目标；
- 同属性备选按递归子树成本排序；
- 同 generation 应用替代项时重新验证整树联合采购；容量或预算失败时禁止应用；
- 根枪预算排除和总参考价行为保持；
- 响应回显 context，树节点包含 content/generation id 和路线；
- 模式或 generation 改变后禁止混合旧结果；
- solve 后刷新，再执行 preview/save/display/total refresh，所有金额和路线仍来自求解时冻结的 generation；
- 所有内部 fallback 求解共用同一 provider、generation 和总 deadline，禁止读取 live item price；
- 手续费对 `count=1/5`、`requireAll=false/true`、每件/整组价、Intel 3 开关使用独立手算期望；
- 脱敏 tarkov.dev fixture 验证 count/requireAll 语义，API 与本地公式差异超过 5% 时返回警告；
- capability 缺失时前端失败关闭。

### 19.6 WebUI 浏览器验收

使用新启动的 WebUI 和 2560×1440 无头 Chromium：

1. 进入/切换市场页不产生 acquisition 或 flea 网络请求。
2. 无快照点击计算显示刷新确认；取消不请求网络。
3. 过期快照显示双操作 modal；继续后同会话不重复。
4. 刷新、正常计算、数量 1/5/10,000、无效数量。
5. smart/composite/avg/last 和 mixed/flea/trader 切换后响应回显一致。
6. 自定义跳蚤售价与每件/整组口径改变毛收入和手续费，空值恢复价格策略。
7. 自定义玩家进度锁定路线；空资料全部放行。
8. 路线树键盘展开、循环/缺失/余量显示。
9. 优化结果成本、路线展开、未知预算警告和替代项 generation 保护。
10. 中英文切换保持策略和树身份。
11. 控制台错误、pageerror、失败请求均为 0（刻意错误场景除外）。

## 20. 实施顺序

1. 同步需求文档，新增模型、价格算法和纯 fixture 单元测试。
2. 实现快照 transport/校验/原子保存和图索引。
3. 实现单一路线、递归、循环、混合 DP、覆盖率和利润。
4. 引入 quote provider，迁移 budget/optimizer/alternatives/CLI。
5. 增加 WebState、HTTP 路由、错误码、capability 和集成测试。
6. 实现设置、过期 modal、市场路线树和优化结果路线树。
7. 更新中英文文档，执行 focused tests、全量 pytest、mypy、ruff、锁文件检查、Git diff 审查。
8. 新启动服务执行 2560×1440 无头浏览器验收，清理临时服务与截图。

每个阶段保持旧测试通过；后端契约变化后的浏览器验收必须重启服务，不能依赖页面刷新。

## 21. 完成标准

只有同时满足以下条件才能声明需求1完成：

- 本文所有已确认决定均有实现和测试证据；
- 需求 acceptance matrix 全部通过；
- `uv lock --check`、ruff、mypy、完整 pytest 与覆盖率门槛通过；
- 真实新进程 WebUI 在 2560×1440 完成正常、空、过期、错误和旧 capability 流程；
- Git diff 无无关修改、调试代码、临时文件、弱化断言或敏感信息；
- 最终报告明确测试数、覆盖率、浏览器错误、限制和 READY/NOT READY 结论。
