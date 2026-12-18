# 差价速查详细设计

## 1. 文档状态

- 设计日期：2026-09-04
- 原始设计状态：独立审阅通过并已实现
- 双出口增量设计状态：独立审阅通过
- 增量审阅日期：2026-09-04（最小必要上下文子 Agent，两轮审阅，最终 PASS）
- 增量实现状态：已完成
- 增量验收结论：PASS（READY WITH DOCUMENTED LIMITATIONS）
- 目标界面：WebUI 与交互式 CLI 功能对等
- WebUI 验收视口：Windows `2560 × 1440`
- 依赖：现有 PVE/PVP/PVPS 获得成本快照、商人/易货数据、跳蚤手续费公式

本设计只固定本次已经确认的产品与计算口径。审阅通过前不得开始功能实现；若审阅发现会改变
产品结果的歧义，应先返回用户确认，不能由实现者自行扩大需求。

## 2. 已确认的产品决策

1. 新增顶级“差价速查”模块，与“物品库”“改装优化”“头部兼容”“市场雷达”“数据管理”平级。
2. 模块跟随顶栏当前 `PVE`、`PVP` 或 `PVPS`，三个模式的数据、结果、作业和身份严格隔离。
3. 打开模块、切换模式、切换语言、切换结果类别或修改筛选均不得自动联网；只有用户明确点击
   “刷新并扫描”才刷新当前模式的完整获得成本快照并计算结果。
4. “当前跳蚤售价”固定为有效的 `lastLowPrice`，不得替换成 24 小时均价、综合价或 `smart` 价。
5. 第一类结果是“商人购入套利”：每一个商人现金报价或易货报价单独形成一条排名记录；同一行同时
   计算“从跳蚤出售”和“由最高价商人回收”两个出口，不因出口不同复制报价行。
6. 第一类结果按一个商人刷新周期（下称“一个 CD”）计算理论周期利润。周期数量使用静态
   `buyLimit`；`restockAmount` 只显示，不参与容量或利润计算。
7. 易货材料按各材料当前有效 `lastLowPrice` 直接求和，不递归寻找材料的商人或易货路线。
8. 易货 `buyLimit` 表示本 CD 可执行的交换次数；一次交换的全部产出均计入本 CD 销售数量，
   不把单次材料成本除成展示或排名使用的单件成本。
9. 第一类的跳蚤出口假设本 CD 的全部产出都能以扫描时的 `lastLowPrice` 单件出售；必须先按数量 1
   计算并舍入单件手续费，再乘以总产量。不允许把总产量一次传给手续费函数后只舍入一次。
   不模拟成交速度、价格滑点或可承接数量。
10. 情报中心可选无、1、2、3 级，默认无。选择 1 至 3 级后，旁边显示藏身处管理等级（0 至 51 级，默认 0），切回无时隐藏并跳过提交。仅 3 级提供跳蚤手续费减免，减免比例为 `30% × (1 + min(管理等级, 50) × 1%)`，50 和 51 级均为 45%。
11. 第一类按出口分别准入：跳蚤出口沿用“获取成本严格低于跳蚤毛收入且净收益率不低于 `-10%`”；
    商人回收出口必须满足回收总收入严格高于获取成本。任一出口准入即可保留该报价。
12. 第一类的推荐出口取两个可计算出口中周期净利润更高者；完全相等时稳定选择跳蚤出口。排名、
    最低利润和最低收益率筛选均读取推荐出口数值，并提供“全部 / 跳蚤 / 商人回收”推荐出口筛选。
13. 第一类提供“全部报价 / 当前玩家可用”筛选。全部报价仍显示忠诚等级、任务、版本、限购等
    条件；当前玩家口径复用现有玩家等级、商人等级、任务、版本及跳蚤准入设置。
14. 第一类商人回收出口从该物品全部有效 `sellToTrader` 中取最高 RUB 报价，允许回售给原购买商人；
    周期收入等于“最高单件回收价 × buyLimit × 单次产量”，不扣跳蚤手续费。
15. 第一类当前玩家可用性按推荐出口判定：两个出口均要求购买报价解锁；易货均要求所有材料可从
    跳蚤获取；只有推荐为跳蚤出口时才额外要求产出物可上跳蚤及玩家可使用跳蚤。
16. 输出物品为 `noFlea`、缺 `lastLowPrice` 或缺 `basePrice` 时只令跳蚤出口不可计算；若商人回收
    出口严格盈利，报价仍须进入第一类结果。易货材料仍必须可上跳蚤且具有有效 `lastLowPrice`。
17. 第二类结果是“跳蚤低于商人”：检查所有可上跳蚤且同时存在商人回收价的物品，不要求该物品
    也由商人出售；每个物品只取最高有效商人回收价。
18. 第二类只计算单件利润和单件收益率，因为商人回收没有对应的个人 CD 售卖上限，
    `lastOfferCount` 也不是可购买数量或成交量。
19. 商人回收价使用 API 的理想状态 RUB 价格；界面必须提示耐久度、剩余使用次数等实际状态可能
    降低游戏内报价。
20. 两类收益率均定义为 `净利润 / 获取成本 × 100%`。跳蚤出口候选最低收益率为 `-10%`；商人
    回收出口必须严格盈利；第二类在其原始
    价格关系成立时自然为正数。
21. “按绝对价差排序”表示按 RUB 金额而非百分比排序，保留正负号，不使用数学 `abs()`：
    第一类按推荐出口的本 CD 净利润降序，第二类按单件净利润降序。
22. WebUI 使用市场雷达现有的表格视觉、物品图片、名称复制、筛选条、粘性表头和 50 行渐进渲染；
    不复制市场雷达的潮汐评分、历史图或详情指标。
23. WebUI 和 CLI 必须提供对等的刷新、两类结果切换、筛选、推荐出口筛选、排序、分页/继续加载和
    报价详情。
24. 本需求不自动购买、不自动挂单、不写导出文件、不创建后台定时刷新。
25. 当前工作树中本任务开始前已有的文档合并修改由用户授权提交；应独立成提交，不与本功能提交混合。

## 3. 术语与数据字段

| 术语 | 本需求中的唯一含义 |
|---|---|
| 当前跳蚤售价 | 当前模式快照中严格大于 0 且物品非 `noFlea` 的 `lastLowPrice` |
| 现金报价 | 物品 `buyFromTrader` 中具有有效 `priceRUB` 的一条记录 |
| 易货报价 | `barters` 中结构完整、产出与材料数量有效的一条记录 |
| `buyLimit` | 假设玩家本周期尚未购买时，一个 CD 内可购买的物品数或可执行的易货次数 |
| `restockAmount` | 上游提供的商人补货/全局库存信息；仅显示，不保证当前库存，不参与计算 |
| 周期总产量 | 现金报价为 `buyLimit`；易货报价为 `buyLimit × offeredItem.count` |
| 周期获取成本 | 现金报价为 `buyLimit × priceRUB`；易货报价为 `buyLimit × 单次材料总成本` |
| 跳蚤出口周期利润 | 假设周期总产量均以扫描时最低价成交后的毛收入，减手续费和周期获取成本 |
| 商人回收周期利润 | 周期总产量乘最高单件回收价，再减周期获取成本；不产生跳蚤手续费 |
| 推荐出口 | 两个可计算出口中周期净利润更高者；利润完全相等时固定为跳蚤 |
| 收益率 | `净利润 / 获取成本 × 100%`，不是利润占销售额的比例 |
| 报价量 | `lastOfferCount`，仅表示上游当前市场报价深度，不代表销量、库存件数或成交速度 |

所有数量和价格字段必须拒绝布尔值、非有限数、零和负数。货币报价以现有上游 `priceRUB`
参与计算，同时保留原始币种与金额供详情显示。

## 4. 目标与非目标

### 4.1 目标

- 在当前模式的一次显式刷新后，以同一 generation 的物品、商人和易货数据生成两份可解释排名。
- 扫描每一条商人报价，保留报价身份、商人、解锁条件、周期限额和完整计算分解。
- 对现金与易货使用确定性、可单元测试的周期利润公式。
- 对跳蚤买入、最高商人回收提供全物品单件利润排名。
- 缺失、非法、过期或结构不完整的数据绝不作为 0 参与计算，并提供排除原因计数。
- WebUI 和 CLI 使用同一领域结果与筛选/排序规则，避免两个入口产生不同排名。
- 价格 generation 之外另行冻结本地静态展示投影，以可靠提供图片和双语分类；静态展示数据不得
  反向参与价格、手续费、可用性或利润计算。

### 4.2 非目标

- 递归购买易货材料、组合不同来源、使用玩家仓库或扣除已经消耗的本周期限额。
- 使用 `avg24hPrice`、历史稳健价格或预测价格替换 `lastLowPrice`。
- 根据 `lastOfferCount` 推断能够买入/卖出的数量。
- 模拟价格滑点、成交等待时间、竞争压价、商人全局库存耗尽或跳蚤挂单槽位。
- 根据耐久度、护甲数值、剩余使用次数动态修正商人回收价。
- 把不同模式的结果并排、合并或互相回填。
- 自动刷新、通知、自动交易、结果导出或持久化派生排行榜。
- 修改现有市场雷达及三模式比较的计算口径。

## 5. 领域计算

### 5.1 公共有效性规则

物品只有同时满足以下条件才可使用跳蚤价格：

```text
item exists
types does not contain "noFlea"
lastLowPrice is a finite positive whole-number RUB value
```

第一类只在计算跳蚤出口时要求输出物品具有有效正 `basePrice`；缺失时该出口记录
`missing_flea_fee_basis`，但不妨碍继续计算商人回收出口。报价的 `buyLimit` 必须为正整数；缺失时记录
`missing_buy_limit`，该报价不参与周期排名。`restockAmount` 缺失不影响计算。

### 5.2 现金报价周期利润

对一条现金报价：

```text
transactions = buyLimit
totalOutputQuantity = buyLimit
cycleAcquisitionCostRUB = priceRUB × buyLimit
cycleGrossRUB = lastLowPrice × totalOutputQuantity
unitFeeRUB = fleaFee(basePrice, lastLowPrice, count=1,
                     requireAll=false, discount=0% or 30%)
cycleFeeRUB = unitFeeRUB × totalOutputQuantity
cycleNetRevenueRUB = cycleGrossRUB - cycleFeeRUB
cycleProfitRUB = cycleNetRevenueRUB - cycleAcquisitionCostRUB
profitRate = cycleProfitRUB / cycleAcquisitionCostRUB
rawSpreadRUB = cycleGrossRUB - cycleAcquisitionCostRUB
```

跳蚤出口候选条件：

```text
cycleAcquisitionCostRUB < cycleGrossRUB
profitRate >= -0.10
```

### 5.3 易货报价周期利润

一条易货的每种材料必须存在、可上跳蚤且具有有效 `lastLowPrice`。材料成本不扣手续费，因为此处
是从跳蚤买入材料；不递归寻找更低来源。

```text
singleTransactionMaterialCostRUB =
    Σ(requiredItem.count × requiredItem.lastLowPrice)

transactions = buyLimit
outputPerTransaction = offeredItem.count
totalOutputQuantity = buyLimit × outputPerTransaction
cycleAcquisitionCostRUB = singleTransactionMaterialCostRUB × buyLimit
cycleGrossRUB = outputItem.lastLowPrice × totalOutputQuantity
unitFeeRUB = fleaFee(outputItem.basePrice, outputItem.lastLowPrice,
                     count=1, requireAll=false, discount=0% or 30%)
cycleFeeRUB = unitFeeRUB × totalOutputQuantity
cycleNetRevenueRUB = cycleGrossRUB - cycleFeeRUB
cycleProfitRUB = cycleNetRevenueRUB - cycleAcquisitionCostRUB
profitRate = cycleProfitRUB / cycleAcquisitionCostRUB
rawSpreadRUB = cycleGrossRUB - cycleAcquisitionCostRUB
```

跳蚤出口候选条件与现金报价一致。结果必须展示单次材料总成本、每项材料的数量/最低价/小计、交换次数、
单次产量和周期总产量。不得只显示一个由材料成本除以产量得到的“单件易货成本”。

### 5.4 商人购入、商人回收出口

对 5.2 或 5.3 已得到周期获取成本与周期总产量的每一条独立报价，从输出物品的
`sellToTrader` 中选择有效 `priceRUB` 最大的报价；数值并列时按 trader id 升序稳定选择。候选中允许
回售给原购买商人。商人回收不产生跳蚤手续费：

```text
bestTraderUnitRevenueRUB = max(sellToTrader.priceRUB)
traderCycleGrossRUB = bestTraderUnitRevenueRUB × totalOutputQuantity
traderCycleNetRevenueRUB = traderCycleGrossRUB
traderCycleFeeRUB = 0
traderCycleProfitRUB = traderCycleNetRevenueRUB - cycleAcquisitionCostRUB
traderCycleProfitRate = traderCycleProfitRUB / cycleAcquisitionCostRUB
traderCycleRawSpreadRUB = traderCycleGrossRUB - cycleAcquisitionCostRUB
```

商人回收出口只有在 `traderCycleGrossRUB > cycleAcquisitionCostRUB` 时准入；等价地，周期净利润必须
严格大于 0。缺少有效回收报价只令本出口不可计算，不影响跳蚤出口。

### 5.5 推荐出口、整行准入与玩家可用性

一条报价分别得到 `fleaSale` 与 `traderResale`；不可计算的出口为 `null`，并在结构化诊断中保留原因。
整行准入条件固定为：

```text
include = fleaSale.qualifies OR traderResale.qualifies
recommendedExit = argmax(calculable exit profitRUB)
tie -> flea
```

推荐出口在所有“可计算”出口中选利润最高者，而不是只在“已达到本出口准入门槛”的出口中选择。
这样推荐值始终代表该报价实际可计算的最佳退出方式；整行是否进入列表仍由上述任一出口准入规则决定。
顶层 `cycle.grossRUB/feeRUB/netRevenueRUB/rawSpreadRUB/profitRUB/profitRate` 是推荐出口的兼容投影，
排名与公共利润筛选只读取这些字段。

玩家可用性先检查现金/易货报价本身的等级、忠诚、任务和版本条件；易货还总是检查每一项材料的
玩家跳蚤可用性。推荐为 `flea` 时再检查输出物品的玩家跳蚤可用性；推荐为 `trader` 时不要求输出
物品可上跳蚤或玩家已解锁跳蚤。理论结果仍展示所有条件与不可用原因。

`summary.traderOfferCandidates` 是最终保留的独立购买报价数，`summary.traderOfferExcluded` 是规范化
去重后未进入结果的独立购买报价数，两者之和等于被评估的 canonical 报价数。`exclusionReasons` 只记录
每个最终排除报价的一个终止原因并与 `traderOfferExcluded` 对账。上游重复记录不属于另一份独立报价，
单列在 `normalizationDiagnostics.duplicateOfferRecords`，不进入上述候选/排除对账。

双出口各自不可计算或未准入的可重叠统计放入 `routeDiagnostics.flea` 与
`routeDiagnostics.trader`；统计分母为全部去重后被评估的 canonical 报价，既包含最终保留行也包含最终
排除行，因而不得与排除报价数求和。已保留行仍在自身 `*UnavailableReason`/`qualifies` 字段保留对应
诊断；该诊断增加路线计数，但不增加最终排除数。

### 5.6 跳蚤买入、商人回收

对每个具有有效跳蚤价格的物品，从 `sellToTrader` 中选择有效 `priceRUB` 最大的报价；数值并列时
按稳定的 trader id 排序。商人购买物品不产生跳蚤手续费。

```text
acquisitionCostRUB = lastLowPrice
traderRevenueRUB = max(sellToTrader.priceRUB)
unitProfitRUB = traderRevenueRUB - acquisitionCostRUB
profitRate = unitProfitRUB / acquisitionCostRUB
```

候选条件：

```text
lastLowPrice < traderRevenueRUB
profitRate >= -0.10
```

每个物品只产生一行，但详情保留所有有效商人回收报价并按价格降序显示。

### 5.7 手续费与精度

- 复用 `flea_market.calculate_flea_fee()`，公式版本和来源随结果返回。
- 每条报价只允许以 `count=1, require_all=false` 调用手续费函数；函数返回的整数是已经舍入的
  `unitFeeRUB`，再由本需求乘以 `totalOutputQuantity` 得到 `cycleFeeRUB`。这是“逐件挂单后相乘”
  的固定口径，不能改成“总量费用最后舍入”。
- 情报中心及藏身处管理的减免比例按需求 1 计算。
- 所有 RUB 结果使用现有手续费函数的整数舍入口径；收益率保留内部双精度，API 返回小数，
  UI/CLI 显示两位百分比。
- 任何一次费用计算失败都不得假定手续费为 0；跳蚤出口变为不可计算并记录原因。若商人回收出口
  严格盈利，整条报价仍须保留。

### 5.8 稳定排序

默认排序：

```text
商人购入套利：recommended cycleProfitRUB DESC,
                profitRate DESC,
                item id ASC,
                trader id ASC,
                offer type ASC,
                offer id ASC

跳蚤低于商人：unitProfitRUB DESC,
                profitRate DESC,
                item id ASC
```

“RUB 金额”不是数学绝对值。负利润永远排在正利润之后；不因 `abs(negative)` 很大而提前。

### 5.9 报价身份

报价身份先按会影响购买、解锁、限购或收益计算的完整 canonical 字段归一化。现金报价通常没有上游
id，按以下 canonical 字段生成：

```text
itemId, traderId, priceRUB, originalPrice, currency, currencyItemId,
minTraderLevel, taskUnlockId, buyLimit, restockAmount, sorted editions
```

字段经带类型的 canonical JSON 序列化并取 SHA-256，得到 `cash:{hash}:1`。barter 的 canonical 身份包含
output、requiredItems（含 attributes）、trader 与全部限制字段；同一 canonical 身份只有一条业务报价。
上游若以不同 id 重复发布完全相同的记录，视为数据源重复而不是两份独立限购，确定性保留字典序最小
的有效上游 id，并计入 `normalizationDiagnostics.duplicateOfferRecords`；没有上游 id 时使用
`barter:{hash}:1`。价格、材料、产出、商人、解锁条件、限购、库存或版本限制任一字段不同，仍作为独立
报价排名。不同 generation 中字段变化即是新报价，不承诺沿用旧 id。任何地方不得直接把上游数组序号
当作报价身份。

### 5.10 语言无关的筛选/排序合同

双出口增量将合同版本提升为 `filterSortSpecVersion=2`。服务为每行生成只用于筛选的
`filterKeys`：双语名称和
shortName 使用 Unicode NFKC 后 `lower()`，再与原始 item id 组成 `searchTextByLocale`；category id、
trader id、offer type、recommendedExit、playerAvailable、lastOfferCount、推荐利润和推荐收益率均为明确
类型字段。WebUI 对输入只做
同样的 NFKC、trim 和 Unicode lowercase，然后执行 substring；其他筛选只做精确 id/布尔比较或数值
`>=`。排序选项只允许已定义的数值键降序，所有并列最终按 item id、trader id、offer type、offer id
的 Unicode code-point 升序打破，不使用本地化名称或 `Intl.Collator`。

Python 领域层负责生成 filterKeys、默认排序并供 CLI 调用；浏览器 JS 按上述语言无关合同投影已完成
结果。两端必须使用同一份手写 golden fixture `tests/fixtures/price_gap_filter_sort_v2.json`：pytest
验证 Python，真实浏览器中执行 JS 过滤/排序并核对同一组期望 id 序列。这样不声称浏览器能直接调用
Python 函数，但可以证明两个实现对合同一致。

## 6. 数据身份、模式隔离与刷新

### 6.1 显式刷新

“刷新并扫描”必须调用现有 `refresh_snapshot(game_mode=...)`，一次取得并冻结当前模式的：

```text
items
traders
barters
tasks
labels_zh-CN
labels_en
```

扫描必须只读取这次返回的不可变 generation。不得在刷新中途混入旧 generation，也不得在网络
失败时把旧快照伪装成“最新结果”。旧快照仍保留在磁盘供现有功能使用，但差价作业失败并明确提示。
刷新成功后，WebState 必须在同一个 `acquisition_lock` 临界区内使 `_acquisition_graph` 与
`_acquisition_generation_id` 缓存失效；否则其他功能可能继续使用刷新前的获得成本图。

### 6.2 身份字段

每次结果至少绑定：

```text
schemaVersion
gameMode
contentId
generationId
fetchedAt
sourceUpdatedAt
staticProjectionContentId
locale-independent calculation settings
calculationId
```

`calculationId` 由 schema、gameMode、generationId、手续费公式版本、手续费折扣状态、玩家资料指纹
及固定 `-10%` 门槛确定性生成。`staticProjectionContentId` 只绑定展示投影，不进入金额公式；语言不
进入计算身份；一份结果同时携带中英文标签，语言切换只重渲染。

### 6.3 静态展示投影

现有 acquisition generation 没有图片和完整分类字段。不得在 worker 运行中临时读取可变的
`WebState.items`。WebState 在接受 start 请求时必须立即深复制并冻结一个只读静态投影，并用新增
`static_projection_content_id()` 对下列全部规范化字段的 canonical JSON 计算 SHA-256：

```text
item id
localizations.zh-CN/en.name
localizations.zh-CN/en.shortName
image512pxLink / image8xLink / iconLink / gridImageLink 中可用的首选值
normalized category id/name
localizations.zh-CN.categoryName
localizations.en.categoryName
```

现有 `item_data_content_id()` 不覆盖这些展示字段，不得用于代替此投影哈希。该投影连同
`staticProjectionContentId` 传入 worker。图片、短名称或分类缺失只降级为占位图/名称回退/“其他”，不使价格
扫描失败。静态投影只用于显示与分类筛选，价格、商人、易货、手续费基数和可用性仍只能来自本次
acquisition generation。模式或本地数据在作业期间改变时，worker 继续使用启动时冻结的投影；响应
仍须通过 mode、job id、generation 和 staticProjectionContentId 校验后才能渲染。

### 6.4 前端隔离

浏览器状态按模式保存：

```text
priceGapResultsByMode = {pve, pvp, pvps}
priceGapJobsByMode = {pve, pvp, pvps}
```

切换模式后只能恢复该模式自己的结果。异步响应必须同时匹配请求时的 mode、job id 和 generation；
不匹配的旧响应丢弃。不能将 PVE 行留在 PVP 页面。

## 7. 模块与代码边界

### 7.1 新增模块

```text
price_gap.py
    纯领域类型、有效值校验、现金/易货/回收公式、排除原因、稳定排序与筛选

price_gap_service.py
    当前模式快照刷新、冻结静态展示投影、标签/商人名称投影、玩家可用性判断、全量扫描、
    结果身份与进度回调

price_gap_jobs.py
    WebUI 后台作业注册、revision/epoch、终态保留、取消和旧 worker 防覆盖
```

`price_gap.py` 不访问网络、磁盘、WebUI 或 CLI，所有核心公式均可用手算 fixture 独立验证。
`price_gap_service.py` 复用 `acquisition_snapshot` 和 `AcquisitionGraph` 的结构/可用性语义，但易货材料
成本绝不调用递归 `AcquisitionService.resolve()`。

“当前玩家可用”不能只复用 `barter_availability()`，而应按推荐出口组合：

```text
现金报价 = trader direct offer available
           AND (recommendedExit != flea OR output item flea access available)

易货报价 = trader barter offer available
           AND every required material flea access available
           AND (recommendedExit != flea OR output item flea access available)
```

跳蚤访问复用 `AcquisitionGraph.direct_availability()` 对对应 item 的 flea direct offer 的判断，包含
`allowFlea`、玩家等级、物品最低跳蚤等级和 `noFlea`。输出物检查只用于推荐跳蚤出口；推荐商人回收
不得因输出 `noFlea` 或玩家未解锁跳蚤而不可用。易货材料始终检查跳蚤访问。全部报价视图保留不可用
报价并返回全部原因；当前玩家可用筛选只保留上述合取条件为真的报价。这里仍不得调用递归成本解析。

### 7.2 修改模块

```text
web_service.py
    注册 PriceGapService/作业，协调 acquisition_lock，声明 capability，校验请求并返回结果

webui.py
    增加启动、状态、结果和取消 HTTP 路由

web_assets/index.html
    新增顶级导航、两类切换、进度、筛选、表格和详情区域

web_assets/app.js
    模式隔离状态、作业轮询、客户端筛选/渐进渲染、详情与键盘交互

web_assets/app.css
    复用市场雷达 token 和表格结构，新增最小必要的差价状态样式

web_assets/i18n.js
    新增所有中英文 UI、状态、错误、字段和详情文案

cli.py / rendering.py
    新增差价速查菜单、刷新进度、两类列表、筛选、分页和详情

projects/legacy/README.md / projects/legacy/docs/architecture.md
    更新用户入口、运行流、模块地图、数据与限制
```

不得把批量扫描公式继续堆进已经较大的 `web_service.py`，也不得让 WebUI 和 CLI 分别重新实现公式。

## 8. 服务与作业状态

### 8.1 作业阶段

```text
queued
refreshing_snapshot
building_indices
scanning_trader_offers
scanning_trader_resale
sorting
completed | failed | cancelled
```

进度包含阶段、已处理/总数、百分比、简短中英文消息和最近事件。新启动的同模式作业取代旧作业；
不同模式作业可各自存在，但刷新共享 acquisition snapshot 写锁，避免写入冲突。

### 8.2 生命周期

- 作业 id 使用不可预测随机值。
- `gameMode`、玩家资料、情报中心设置、固定价格字段/门槛、静态展示投影及其 content id 必须在
  start 接受时复制到不可变 job input；worker 禁止再次读取可变的 `WebState.game_mode/items`。
- 每个模式维护单调 epoch；worker 只可写入启动时 epoch 对应的槽位。
- 取消是协作式的，在网络请求之间和扫描批次之间检查事件。
- 终态作业至少保留 15 分钟；与现有作业注册表一致，未知、已清理和过期 id 统一返回
  `price_gap_job_expired`，HTTP 410，不承诺区分从未存在与已经过期。
- 浏览器只做 best-effort 取消，关闭通知可能丢失；服务器 shutdown 或 heartbeat 超时必须取消活动
  作业。worker 使用 daemon 线程且定期检查取消事件，应用退出后不得依靠非 daemon 线程存活。

## 9. HTTP API 合同

能力协商：

```json
{
  "optimizerCapabilities": {
    "priceGapQuickCheck": 2,
    "priceGapQuickCheckSchema": 2
  }
}
```

前端只有在两个字段均满足时才启用“刷新并扫描”；缺少能力时失败关闭并提示重启/更新本地 WebUI。
双出口改变了第一类结果中 `cycle` 的语义并新增推荐出口筛选，因此不是向 v1 客户端透明的纯附加字段；
作业状态、结果、能力值和前端断言统一提升到 schema v2。获得成本快照 schema 保持原版本，不随本
模块结果合同升级，避免重现把两种 schema 混淆的模式切换故障。

### 9.1 启动作业

```text
POST /api/price-gap/start
```

请求：

```json
{
  "gameMode": "pve",
  "intelligenceCenterLevel": 0,
  "hideoutManagementLevel": 0,
  "playerProfile": {
    "level": null,
    "traderLevels": {},
    "incompleteTaskIds": [],
    "allowFlea": null,
    "edition": null
  }
}
```

服务端固定 `lastLowPrice`、`minProfitRate=-0.10` 和显式刷新，不接受客户端覆盖这些已确认口径。
请求模式必须等于当前 `WebState.game_mode`；否则返回 409，不能静默切换。

响应：

```json
{
  "schemaVersion": 2,
  "jobId": "opaque-id",
  "gameMode": "pve",
  "status": "queued",
  "phase": "queued",
  "revision": 1
}
```

### 9.2 查询状态与结果

```text
GET /api/price-gap/status?id={jobId}
GET /api/price-gap/result?id={jobId}&token={resultToken}
POST /api/price-gap/cancel
```

状态响应的固定 schema：

```json
{
  "schemaVersion": 2,
  "jobId": "opaque-id",
  "gameMode": "pve",
  "status": "queued|running|cancelling|completed|failed|cancelled|superseded",
  "phase": "queued|refreshing_snapshot|building_indices|scanning_trader_offers|scanning_trader_resale|sorting|completed|failed|cancelled|superseded",
  "revision": 2,
  "progress": {
    "processed": 120,
    "total": 5312,
    "percent": 32.5,
    "messageKey": "priceGapScanningTraderOffers"
  },
  "startedAt": "2026-09-04T00:00:00Z",
  "completedAt": null,
  "snapshot": {
    "generationId": "generation-after-refresh",
    "contentId": "numeric-content"
  },
  "summary": null,
  "resultToken": null,
  "error": null
}
```

`resultToken` 只在 `completed` 终态返回；`summary` 同时提供两类候选/排除数。失败时 `error` 为
`{"code": "stable_code", "message": "localized-safe-message"}`，不能包含 traceback。状态转移只允许：

```text
queued -> running -> completed
queued|running -> cancelling -> cancelled
queued|running -> failed
queued|running -> superseded
```

取消请求固定为：

```json
{"jobId": "opaque-id", "gameMode": "pve", "expectedRevision": 2}
```

`expectedRevision` 只拒绝“客户端声称比服务端更新”的非法未来 revision；重复取消终态作业幂等返回
当前状态。结果端点仅在 `completed` 且 token 使用常量时间比较通过时返回完整结果。未完成返回
`price_gap_job_not_ready`/409；token 错误返回 403；模式不匹配返回 409；未知、清理或过期 id 统一
返回 `price_gap_job_expired`/410。

### 9.3 结果骨架

```json
{
  "schemaVersion": 2,
  "gameMode": "pve",
  "calculationId": "...",
  "snapshot": {
    "contentId": "...",
    "generationId": "...",
    "fetchedAt": "...",
    "sourceUpdatedAt": {},
    "staticProjectionContentId": "...",
    "labelSources": {
      "zh-CN": {"status": "fresh|previous_generation|fallback", "sourceGenerationId": null},
      "en": {"status": "fresh|previous_generation|fallback", "sourceGenerationId": null}
    },
    "warnings": []
  },
  "settings": {
    "fleaPriceField": "lastLowPrice",
    "minProfitRate": -0.1,
    "intelligenceCenterLevel": 0,
    "hideoutManagementLevel": 0,
    "feeDiscount": 0.0,
    "assumesFullSaleAtCurrentLow": true,
    "filterSortSpecVersion": 2,
    "fleaFeeFormula": {
      "version": 1,
      "source": "https://escapefromtarkov.fandom.com/wiki/Trading#Tax"
    }
  },
  "summary": {
    "traderOfferCandidates": 0,
    "traderOfferExcluded": 0,
    "traderResaleCandidates": 0,
    "traderResaleExcluded": 0,
    "exclusionReasons": {},
    "normalizationDiagnostics": {"duplicateOfferRecords": 0},
    "routeDiagnostics": {"flea": {}, "trader": {}}
  },
  "traderOffers": [],
  "traderResales": []
}
```

强制计算资源为 `items/traders/barters/tasks`；任一刷新失败则作业失败。中英文翻译是非计算资源：
沿用现有 `refresh_snapshot()` 的“新翻译 -> 上一 generation 标签 -> 原始键/id fallback”顺序，
但实现需把每种语言实际来源及上一 generation id 结构化返回。翻译 fallback 只产生 warning，不能
改变 calculationId 或把旧数值混入新 generation。item 名称优先使用本 generation 标签，短名称、
图片和分类来自已绑定的静态投影；商人和 `taskUnlock` 的双语标签来自 acquisition labels。

商人报价行的固定字段与类型：

```json
{
  "offerId": "stable-offer-id",
  "offerType": "cash|barter",
  "item": {
    "id": "item-id",
    "labels": {"zh-CN": "名称", "en": "Name"},
    "shortLabels": {"zh-CN": "简称", "en": "Short"},
    "image": "https://...|null",
    "category": {
      "id": "normalized-id|other",
      "defaultIncluded": true,
      "labels": {"zh-CN": "分类", "en": "Category"}
    }
  },
  "trader": {
    "id": "trader-id",
    "normalizedName": "mechanic",
    "labels": {"zh-CN": "机械师", "en": "Mechanic"},
    "resetTime": "timestamp|null",
    "refreshIntervalSeconds": 7200
  },
  "market": {"lastLowPriceRUB": 1500, "lastOfferCount": 20, "lastScan": "timestamp|null"},
  "cycle": {
    "buyLimit": 5,
    "restockAmount": 100000,
    "transactions": 5,
    "outputPerTransaction": 1,
    "totalOutputQuantity": 5,
    "acquisitionCostRUB": 5000,
    "recommendedExit": "trader",
    "grossRUB": 8000,
    "unitFeeRUB": 0,
    "feeRUB": 0,
    "netRevenueRUB": 8000,
    "rawSpreadRUB": 3000,
    "profitRUB": 3000,
    "profitRate": 0.6,
    "fleaSale": {
      "qualifies": true,
      "qualificationReason": null,
      "grossRUB": 7500,
      "unitFeeRUB": 79,
      "feeRUB": 395,
      "netRevenueRUB": 7105,
      "rawSpreadRUB": 2500,
      "profitRUB": 2105,
      "profitRate": 0.421
    },
    "fleaSaleUnavailableReason": null,
    "traderResale": {
      "qualifies": true,
      "qualificationReason": null,
      "grossRUB": 8000,
      "unitFeeRUB": 0,
      "feeRUB": 0,
      "netRevenueRUB": 8000,
      "rawSpreadRUB": 3000,
      "profitRUB": 3000,
      "profitRate": 0.6,
      "bestTraderOffer": {
        "traderId": "therapist",
        "traderLabels": {"zh-CN": "医生", "en": "Therapist"},
        "priceRUB": 1600,
        "originalPrice": 1600,
        "currency": "RUB"
      },
      "allTraderOffers": []
    },
    "traderResaleUnavailableReason": null
  },
  "availability": {"theoretical": true, "playerAvailable": true, "reasons": []},
  "requirements": {
    "minTraderLevel": 3,
    "taskUnlock": {"id": "task-id", "labels": {"zh-CN": "任务", "en": "Task"}},
    "editions": []
  },
  "filterKeys": {
    "searchTextByLocale": {"zh-CN": "规范化名称 item-id", "en": "normalized name item-id"},
    "categoryId": "category-id",
    "traderId": "trader-id",
    "offerType": "cash",
    "recommendedExit": "trader",
    "playerAvailable": true,
    "lastOfferCount": 20,
    "profitRUB": 3000,
    "profitRate": 0.6
  },
  "cash": {"priceRUB": 1000, "originalPrice": 1000, "currency": "RUB"},
  "barter": null
}
```

易货行把 `cash` 设为 null，`barter` 固定为：

```json
{
  "singleTransactionMaterialCostRUB": 1100,
  "materials": [
    {
      "itemId": "material-id",
      "labels": {"zh-CN": "材料", "en": "Material"},
      "image": "https://...|null",
      "count": 2,
      "lastLowPriceRUB": 400,
      "subtotalRUB": 800,
      "playerFleaAvailable": true,
      "availabilityReasons": []
    }
  ]
}
```

回收行固定为：

```json
{
  "item": {"id": "item-id", "labels": {}, "shortLabels": {}, "image": null, "category": {}},
  "market": {"lastLowPriceRUB": 1000, "lastOfferCount": 12, "lastScan": null},
  "bestTraderOffer": {
    "traderId": "therapist",
    "traderLabels": {"zh-CN": "医生", "en": "Therapist"},
    "priceRUB": 1200,
    "originalPrice": 1200,
    "currency": "RUB"
  },
  "allTraderOffers": [
    {
      "traderId": "therapist",
      "traderLabels": {"zh-CN": "医生", "en": "Therapist"},
      "priceRUB": 1200,
      "originalPrice": 1200,
      "currency": "RUB"
    }
  ],
  "unitProfitRUB": 200,
  "profitRate": 0.2,
  "idealConditionWarning": true,
  "filterKeys": {
    "searchTextByLocale": {"zh-CN": "规范化名称 item-id", "en": "normalized name item-id"},
    "categoryId": "category-id",
    "bestTraderId": "therapist",
    "lastOfferCount": 12,
    "unitProfitRUB": 200,
    "profitRate": 0.2
  }
}
```

上例中的顶层兼容投影必须逐字段复制推荐出口；示例推荐为 `trader` 时，顶层数值应与
`traderResale` 一致，不能保留 `fleaSale` 数值。`fleaSale` 或 `traderResale` 不可计算时整个对象为
`null`，对应 `*UnavailableReason` 使用稳定机器码；可计算但不满足本出口准入门槛时保留完整计算并将
`qualifies=false`。第一类回收出口和第二类回收行复用同一报价规范化与稳定排序函数。

缺失值用 JSON `null`，不使用 0 或空字符串伪装。第一类 `market.lastLowPriceRUB` 允许为 null，因为
商人回收出口可能单独使报价进入结果。`refreshIntervalSeconds` 的类型为正整数或 null；
任务不存在时整个 `taskUnlock` 为 null。响应数组进入 API 前已经按领域默认规则稳定排序；WebUI/CLI
的可选重排遵守 `filterSortSpecVersion=2` 并由共享 golden fixture 验证一致性。`allTraderOffers` 固定按
`priceRUB DESC, traderId ASC` 排序，并纳入同一 golden fixture；第二类最高回收商人筛选只能读取
`filterKeys.bestTraderId`，不得从本地化展示文本推导。

## 10. WebUI 设计

### 10.1 导航与信息结构

左侧顺序：

```text
物品库
改装优化
头部兼容
市场雷达
差价速查
数据管理
```

英文名称为 `Price Gap`，副标题为 `Trader spread scanner`。页面内部使用两个真正的 tab：

```text
商人低于跳蚤 | 跳蚤低于商人
```

每个 tab 有独立 `aria-controls`、`aria-selected`、方向键切换和焦点顺序。切换只改变同一结果的投影，
不联网、不重算。

### 10.2 视觉方案

本页面不是重新设计产品，而是延续市场雷达已有的暗色工作台语言：

- 背景、边框、文字、青色强调色直接复用现有 CSS 变量。
- 正利润用现有绿色，`0..-10%` 用琥珀色，错误/不可用用现有红色。
- 数字列使用现有等宽字体；物品图片保持透明、无额外圆角背景和阴影。
- 唯一的页面签名元素是“推荐出口 + 周期利润”双行单元格：主值显示推荐出口及本 CD 净利润，次值
  显示总产量与 CD 时长/限购，让排名依据一眼可核对。
- 不新增无关渐变、卡片堆叠、评分圆环或潮汐图。

CD 信息来源固定为：数量取报价的 `buyLimit`；下一次重置时间取 trader 的 `resetTime`；典型周期时长
按 trader normalized name 查询项目现有 `TRADER_REFRESH_INTERVAL_SECONDS` 映射。映射缺失时返回
`refreshIntervalSeconds=null` 并显示“周期未知”，不得从 `resetTime` 差值推导固定周期。

### 10.3 顶部与进度

顶部显示当前模式、数据时间、口径摘要和“刷新并扫描”按钮；运行时显示取消按钮及分阶段进度。
进入页面时的空状态明确说明不会自动联网。完成后状态条必须显示：

```text
当前模式 · generation 简写 · 快照时间 · 两类候选数 · 排除数 · lastLowPrice · 手续费折扣状态
```

### 10.4 筛选

公共筛选：

- 名称或 item id；
- 分类多选；勾选代表纳入结果，取消勾选代表排除；
- 最低利润 RUB；
- 最低收益率，默认 `-10%`，输入下限固定 `-10%`；
- 最低 `lastOfferCount`；
- 排序方式。

第一类额外支持：商人、现金/易货、全部报价/当前玩家可用，以及推荐出口“全部 / 跳蚤 / 商人回收”。
推荐出口筛选只读取 `filterKeys.recommendedExit`。第二类额外支持最高回收商人。
筛选完全在已完成结果上执行，不触发 API。

分类清单首次出现某个分类时按静态投影中的 `defaultIncluded` 初始化：武器本体与武器配件为
未勾选；护甲、头盔、耳机、面罩、夜视仪、热成像设备及其他非武器物品为勾选。用户在当前
会话中的选择以分类 id 为键，在两类列表和三个模式之间共享；程序重启后不持久化，重新使用
默认值。全选框支持全选、全不选和部分选中的 indeterminate 状态。

### 10.5 表格

第一类列：

```text
# | 物品 | 商人/方式 | 推荐出口 | CD 限额与产量 | CD 获取成本 |
推荐收入/费用 | CD 净利润 | 收益率 | 报价量 | 可用性
```

第二类列：

```text
# | 物品 | 跳蚤买入 | 最高回收商人 | 商人回收 | 单件利润 | 收益率 | 报价量
```

默认每次渲染 50 行，“继续加载”增加 50。排序序号基于完整筛选集合，不因分批渲染重新编号。
表头可用按钮必须有当前排序方向的可访问名称。

### 10.6 详情

点击物品名称或按 Enter 打开同页详情，不改变筛选：

- 现金：原币价格、RUB 折算、buyLimit、restockAmount、忠诚/任务/版本条件、完整周期公式。
- 易货：每项材料图片、名称、数量、lastLowPrice、小计、单次材料合计、交换次数、产量和完整公式。
- 第一类两个出口：分别显示是否可计算、是否达到本出口准入门槛、毛收入、手续费、净收入、周期
  利润、收益率；商人回收出口显示最高回收商人、全部有效报价和理想状态警告；不可计算时显示明确
  原因。推荐出口必须醒目标明，并说明列表排名及公共利润筛选使用该出口。
- 回收：全部有效商人报价、最高价选择依据、理想状态警告。
- 公共：快照/generation、价格扫描时间、手续费公式版本、成交与滑点假设。

返回列表后恢复滚动位置和焦点。

### 10.7 双语与可访问性

- 所有新增可见文本、ARIA、错误、空状态、进度和详情均进入 `i18n.js`。
- 中文是默认界面；英文结构和信息不得减少。
- 键盘可以完成顶级导航、两类切换、刷新、取消、筛选、打开详情、返回和继续加载。
- 使用现有可见焦点样式；状态更新使用 `aria-live=polite`，错误使用适当 alert 语义。
- 尊重 `prefers-reduced-motion`；不得添加持续动画。

## 11. CLI 设计

主菜单新增与 WebUI 同名的“差价速查 / Price Gap”。流程：

```text
选择/确认当前模式
显示“此操作将联网并刷新当前模式完整市场快照”
用户明确确认刷新并扫描
显示阶段与计数进度
选择“商人低于跳蚤”或“跳蚤低于商人”
配置与 WebUI 等价的筛选和排序；分类以 `[x]`/`[ ]` 展示并可按序号批量切换
第一类可按“全部 / 跳蚤 / 商人回收”过滤推荐出口
分页查看结果
按序号查看同等字段的详情
返回切换类别或退出模块
```

CLI 复用同一 `PriceGapService` 结果，不自行重算。终端宽度不足时允许分两行显示一条记录，但字段
不可省略到改变含义。CLI 与 WebUI 使用相同默认 `-10%`、相同排序、相同情报中心及管理等级和玩家资料。
本需求不新增自动 JSON/Markdown 导出。

## 12. 错误与降级策略

| 情况 | 行为 |
|---|---|
| 任一强制数值/关系资源刷新失败 | 整个当前模式作业失败；不把旧快照标为最新结果 |
| 翻译刷新失败 | 使用上一 generation 标签或原始键/id fallback，返回结构化来源与 warning |
| 模式在请求期间改变 | 旧作业可终止或保留，但响应不得渲染到新模式 |
| 输出物品 `noFlea` 或缺 `lastLowPrice`/`basePrice` | 跳蚤出口不可计算；若商人回收出口严格盈利仍保留该报价 |
| 输出物品没有有效商人回收报价 | 商人回收出口不可计算；不影响跳蚤出口 |
| 易货任一材料缺失、`noFlea` 或缺价 | 排除该易货报价；其他报价继续 |
| `buyLimit` 缺失/非法 | 排除周期排名；详情不可伪造数量 1 |
| 手续费无法计算 | 跳蚤出口不可计算并记录原因；若商人回收严格盈利仍保留报价，绝不把手续费记为 0 |
| 某商人名称缺翻译 | 回退另一语言，再回退 normalized name/id |
| 玩家资料非法 | 400，指出具体字段；不得默认为全部解锁掩盖输入错误 |
| 玩家资料为空 | 沿用现有最松约束，并在“当前玩家可用”筛选旁显示说明 |
| 客户端断开 | 记录现有 `http_client_disconnected`，不二次发送 500 |
| capability 缺失或 schema 不符 | 禁用动作并提示更新/完整重启 WebUI |

结果可在部分报价被排除时成功，但 summary 必须给出排除总数和原因。只有快照整体失败或结果身份失效
才使整个作业失败。

## 13. 测试设计与独立预期值

### 13.1 单元测试

使用手算 fixture，不从实现输出反推断言：

1. 现金：basePrice 1,000、现金价 1,000、buyLimit 5、最低价 1,500、无折扣。独立公式预期
   单件手续费 79；周期手续费必须是 `79×5=395`，而不是总量一次舍入得到的 396；毛收入 7,500、
   总成本 5,000、净收入 7,105、周期利润 2,105、收益率 42.1%。
2. 易货：输出 basePrice/最低价均为 1,000；材料 A `2×400`、B `1×300`，单次产出 2，
   buyLimit 3。预期单次材料 1,100、总成本 3,300、总产量 6、毛收入 6,000；单件手续费 60、
   周期手续费 360、净收入 5,640、周期利润 2,340、收益率约 70.91%。
3. 证明易货材料成本没有递归、没有除以产量，并且多件产出计入总销售收入。
4. 恰好 `-10%` 保留，略低于 `-10%` 排除；原始总成本等于毛收入时因严格小于而排除。
5. 情报中心及管理等级不改变 offer id、毛收入或获取成本，但会改变手续费、净利润、calculationId，
   并允许使报价跨过 `-10%` 门槛而改变最终候选集合；加入一个明确跨阈值 fixture。
6. 第二类最高商人回收价、并列 trader id 稳定选择、单件利润与收益率。
7. `None`、0、负数、布尔、浮点非整数、NaN/Infinity、缺材料、`noFlea`、无 basePrice、无 buyLimit。
8. 外币现金报价使用 `priceRUB`，详情保留原币。
9. 稳定排序证明负利润不会因绝对值排在正利润前；完全并列按固定 identity 排序。
10. Unicode 中英文、重复物品的不同报价、空输入和 5,000+ 物品规模。
11. 不同上游 id 但 canonical 字段完全相同的现金/易货记录各只生成一行并计入
    `normalizationDiagnostics.duplicateOfferRecords`；限购或解锁条件不同的报价仍各自保留。
12. 同一现金或易货报价同时算出两个出口，详情保留两组独立分解；推荐出口选择利润较高者，完全
    相等时选择跳蚤，顶层兼容字段与推荐出口逐字段一致。
13. 输出物 `noFlea` 且其最高回收单价高于获取成本时，第一类仍保留，推荐出口为商人回收；商人
    回收收入使用 `buyLimit × outputPerTransaction`，手续费固定为 0。
14. 跳蚤出口满足 `-10%` 门槛或商人出口严格盈利时任一即可纳入；两者都不满足时排除。覆盖“可计算
    但不准入”与“不可计算”是不同状态。
15. 商人回收最高价允许来自原购买商人；并列按 trader id 稳定选择，全部报价顺序确定。
16. 玩家可用性覆盖推荐跳蚤时检查产出跳蚤准入、推荐商人回收时不检查产出跳蚤准入、易货两条路线
    都检查材料跳蚤准入。
17. 推荐出口筛选及 v2 golden fixture 在 Python 与浏览器 JS 中产生相同 id 顺序。
18. 手续费函数异常时跳蚤出口为 null；若商人回收严格盈利，报价仍保留并且不出现伪造的 0 手续费。
19. 用固定 fixture 精确核对 `candidates + excluded = evaluatedCanonicalOffers`、
    `sum(exclusionReasons) = excluded`，重复上游记录只进入 normalization diagnostics；route diagnostics
    对全部 canonical 报价计数，可重叠且不参与排除数求和。

### 13.2 服务与作业测试

- 每次 start 确实刷新当前模式完整快照，且只扫描返回的 generation。
- PVE/PVP/PVPS 的作业、结果、标签和 generation 不交叉。
- 同模式新作业的 epoch 阻止旧 worker 覆盖；取消、失败、过期和客户端轮询。
- acquisition 写锁与现有数据刷新/优化快照读取兼容。
- 刷新后 WebState 获得成本图缓存失效，后续功能不得读取旧 generation 图。
- 上游刷新失败时不返回旧结果为成功；局部坏报价只增加 exclusion summary。
- 玩家/理论可用性分别覆盖商人解锁、输出跳蚤准入、易货每项材料跳蚤准入和空资料语义。
- 服务层回归证明推荐商人回收的 `noFlea` 输出不检查输出跳蚤准入，而推荐跳蚤仍检查；易货两条路线
  均检查材料跳蚤准入。
- worker 使用 start 时冻结的 mode/profile/settings/static projection，作业期间修改 WebState 不改变结果。
- 静态投影 identity、缺图片/分类降级和“展示字段绝不影响金额”不变量。
- 中英文标签切换不联网、不重算且 calculationId 不变。
- 翻译成功、上一 generation 标签 fallback、原始键/id fallback 及其结构化来源元数据。

### 13.3 HTTP 合同测试

- capability 两字段、四个端点、方法限制、JSON/content-type、状态码和错误码。
- 模式不一致、非法 profile、非法布尔、未知/已清理/过期 job 的统一 410、结果未完成、token 错误、
  revision 与重复取消。
- 响应回显固定价格字段、门槛、折扣、snapshot identity 和所有关键数量。
- 响应回显 schema v2、`filterSortSpecVersion=2`、两个出口、推荐出口与手续费公式版本/来源；改变公式
  版本必须改变 calculationId。
- 第二类 `filterKeys`、最高回收商人筛选及 `allTraderOffers` 的固定排序由共享 golden fixture 覆盖。
- 缺 capability 的旧后端前端失败关闭。

### 13.4 CLI 测试

- 菜单可达、用户明确确认后才联网、取消返回不刷新。
- 两类结果、推荐出口筛选、排序、分页、双出口详情与 WebUI/领域结果一致。
- 中文/英文、空结果、作业失败、缺价摘要、窄终端换行。

### 13.5 WebUI 浏览器验收

必须对全新启动的后端在 `2560 × 1440` 执行真实浏览器验收：

1. 打开差价速查不产生上游刷新请求。
2. 三个模式逐一刷新，核对模式、generation、时间和结果隔离。
3. 两类切换、所有筛选、排序、50 行继续加载、详情及返回状态。
4. 现金、易货多件产出、`0..-10%` 琥珀状态、推荐跳蚤、推荐商人回收、仅商人出口可计算和回收
   详情各检查一个受控样本；真实数据没有某种样本时使用 API fixture，不以当前市场偶然状态代替覆盖。
5. 情报中心及管理等级重新扫描后，核对结果明确回显折扣状态、单件费用与周期费用，并在该次 generation
   内部按公式自洽；真实上游在两次刷新之间可能正常变价，不要求其他输入或 generation 保持不变。
6. 全部/当前玩家可用筛选与锁定说明。
7. 中英文切换结构一致且不触发市场网络刷新。
8. 键盘导航、焦点恢复、可见焦点、ARIA tab 状态。
9. 空结果、刷新失败、取消、capability 缺失。
10. 浏览器 console error、page error、失败网络请求均为 0；预期模拟失败单独记录。

真实数据只能证明集成和展示；核心金额正确性以独立手算 fixture 为准。

## 14. 全量验收门

实现完成后按项目工具运行：

```powershell
git status --short
uv lock --check
uv sync --frozen
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest --strict-markers --cov --cov-branch --cov-report=term-missing
```

还应执行 JavaScript 语法检查、针对新增 API 的启动后 HTTP 验证、全新 WebUI 进程的真实浏览器验收、
完整 Git diff 审阅和敏感信息扫描。不得以历史测试结果替代本次工作树的现场证据。

验收报告至少包含命令、退出码、测试数、失败/跳过/xfail、行与分支覆盖率、浏览器关键流程、
console/page/network 错误、已知限制及最终 `READY` / `READY WITH DOCUMENTED LIMITATIONS` /
`NOT READY` 结论。

## 15. 清理、文档与提交

### 15.1 清理

- 删除临时 fixture、测试快照、浏览器截图/trace、缓存和仅用于调试的日志。
- 停止本任务启动的 WebUI、浏览器和后台 worker；不得关闭用户原有未知进程。
- 不删除用户文件、历史 acquisition generation 或未知未跟踪文件。
- 检查项目树中没有一次性脚本、调试开关、硬编码绝对路径或生成文档副本。

### 15.2 文档

- `projects/legacy/README.md` 的中文、英文和维护者部分同步更新。
- `projects/legacy/docs/architecture.md` 增加模块、API 和运行流。
- 本文在实现完成后更新为“审阅通过 / 已实现 / 验收结论”，记录实际测试证据摘要。
- 不新增根目录 README，不恢复已经合并的 `Readme.en.md` 或 `ReadmeForAi.md`。

### 15.3 提交策略

1. 先审阅用户授权的既有文档合并改动，作为独立文档提交；不把功能文件混入。
2. 本设计文档在独立审阅 PASS 后形成单独 design commit，不得混入“任务前既有文档合并”提交。
3. design commit 完成后创建 Goal，再开始实现。
4. 功能、测试和必要文档在完整验收与清理后形成独立提交。
5. 提交前逐项核对 staged diff，保证没有遗漏、无关文件或测试产物。

## 16. 实施顺序

1. 独立审阅本文并修订至 PASS。
2. 创建 Goal，目标同时覆盖实现、完整测试验收、清理、项目树整理和提交。
3. 建立实现前基线：Git 状态、相关测试、全量测试与静态检查。
4. 实现纯领域公式与单元测试。
5. 实现服务、作业、身份和 API 合同测试。
6. 实现 CLI 并验证功能对等。
7. 实现 WebUI、capability、双语、键盘与错误状态。
8. 运行聚焦测试、全量静态/测试检查和真实浏览器验收。
9. 审阅完整 diff，清理临时产物，更新文档与状态。
10. 分别报告既有文档、设计文档与已验收功能的提交哈希和最终验收结论。

## 17. 原始单出口版本的实现与验收记录

以下仅记录本次双出口增量开始前的已提交基线，不代表增量已经完成。原始单出口版本的领域计算、
模式隔离作业、四个 HTTP 端点、WebUI、交互式 CLI、双语文案、
共享筛选排序合同和玩家资料传递均已落地。最终证据如下：

- 独立最小上下文子 Agent 经四轮审阅后给出 `PASS`。
- `uv lock --check`、`uv sync --frozen`、`ruff format`、`ruff check .`、`mypy src` 和三份
  JavaScript `node --check` 均退出 0。
- 正式项目覆盖门禁执行全部 427 项测试，`427 passed`，0 skipped、0 xfail，行覆盖率
  `95.03%`，包含 4 项真实 Windows `cscript` 启动器测试。
- 额外分支覆盖诊断在增加最终 CLI 确认测试前执行，全部 426 项为 `426 passed`；coverage.py 的 statement+branch 综合值为
  `92.63%`。项目当前正式阈值只配置行覆盖率 95%，因此这不是功能或既有门禁失败，但记录为
  已知测试覆盖限制，后续可在全项目范围逐步补齐分支。
- `2560 × 1440` 全新后端与无头 Chrome 验收为 `PASS`：PVE/PVP/PVPS 均执行显式刷新并验证
  独立结果恢复；50→55 行渐进加载、两类切换、搜索、详情/Escape、当前玩家资料请求、双语、
  键盘 tab、Python/JS golden fixture 全部通过；console/page/request 错误均为 0。
- 真实 PVE 快照集成扫描得到 1,564 个商人报价候选和 265 个商人回收候选；坏数据分别进入
  1,883/5,047 条结构化排除统计，没有被静默当作 0 价格。
- `git diff --check` 与敏感信息模式扫描通过；测试服务和浏览器均已正常停止。

最终结论为 `READY WITH DOCUMENTED LIMITATIONS`：功能、正式项目门禁和验收均通过；唯一记录
限制是额外分支覆盖诊断尚未达到 95%，不影响项目已配置的 95% 行覆盖门禁。

## 18. 双出口增量实现与验收记录

双出口增量已按审阅通过的设计实现。新增同一购买报价的 `fleaSale`、`traderResale` 与
`recommendedExit`，推荐出口筛选和详情已在 WebUI/CLI 对等落地，能力、作业与结果合同统一升级为
schema v2。现场验收证据：

- 独立最小上下文子 Agent 首轮指出玩家可用性、手续费失败降级和重复报价统计三处冲突；修订后第二轮
  给出 `PASS`。设计提交为 `426745b`。
- `uv lock --check`、`uv sync --frozen`、`ruff check .`、`ruff format --check .`、`mypy src` 与两份
  JavaScript `node --check` 均退出 0。
- 完整项目测试为 `434 passed in 27.84s`，0 failed、0 skipped、0 xfailed；正式行覆盖门禁为 95%，
  额外 statement+branch 诊断为 93%。
- 受控 `2560 × 1440` 无头 Chrome 验收为 `PASS`：双出口详情、跳蚤/商人推荐筛选、Python/JS v2
  golden fixture、PVE/PVP/PVPS 结果隔离、分类多选、50 行渐进加载、图片、固定侧栏及中英文流程均
  通过，console/page/request error 均为 0。内置后台浏览器控制通道初始化失败，故按既定降级使用本机
  无头 Chrome；被测页面与 HTTP 服务仍是全新启动的当前工作树。
- 对现有本地快照的只读集成扫描：PVE 得到 1,585 条购买报价，其中推荐商人回收 10 条、仅商人出口
  可计算 8 条；PVP 得到 1,378 条，其中推荐商人回收 9 条且 9 条仅商人出口可计算。两模式
  `sum(exclusionReasons) == traderOfferExcluded`；本地没有 PVPS 兼容快照，因此未把缺失模式伪装成 0。
- 安全与差异检查未发现密钥、硬编码本机路径、调试开关或无关文件；临时 pytest 目录、覆盖率文件、
  WebUI 日志和本任务启动的服务均在提交前清理。

最终结论：`READY WITH DOCUMENTED LIMITATIONS`。功能和正式门禁通过；记录限制仅为项目未配置
95% 分支覆盖门禁且当前额外分支覆盖诊断为 93%，以及本机没有可供只读集成扫描的 PVPS 快照。
