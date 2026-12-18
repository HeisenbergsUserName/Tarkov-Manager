# 需求4详细设计：跳蚤市场三模式并排比较

> 2026-12-15 已取消物品与固定配装跨模式比价。本文仅保留历史设计与验收依据，当前市场功能以需求 9 和需求 10 为准。

## 1. 文档状态

- 对应需求：[`../contracts/requirement-04-three-mode-market-comparison.md`](../contracts/requirement-04-three-mode-market-comparison.md)
- 设计状态：独立审阅通过
- 设计日期：2026-08-27
- 审阅日期：2026-08-27（最小必要上下文子 Agent，三轮审阅，最终 PASS）
- 实现状态：已完成；2026-08-27 通过全量回归、静态检查和真实浏览器验收
- 唯一验收视口：Windows `2560 × 1440`
- 强依赖：需求1递归获得成本与利润图
- 可选输入：需求3中用户已经选定的敏感性方案

本文取代需求4原始草案中尚未确认的默认值。任何与需求1至需求3冲突的地方，优先保持已经实现的
数据身份、模式隔离、固定结构重算和 capability 失败关闭契约；需求4只新增三模式协调、比较和展示。

## 2. 已确认产品决策

1. 保留现有单模式 Market Radar，在同一页面增加“单模式雷达 / 三模式比较”分段切换。
2. WebUI 提供完整交互和图表；CLI 提供等价数据、进度、详情及 JSON/Markdown 导出。
3. 首屏只取三份 `items` 快照，默认使用 `avg24hPrice` 和“部分有价”筛选。
4. “部分有价”表示至少两个模式存在有效正价格；只有一个模式有价时只进入数据缺失视图。
5. 稳健历史榜由第二次明确动作启动，只处理当前筛选后的前200个快照候选，并明确标记覆盖范围。
6. `traders`、`barters`、`tasks` 只在路线、获得成本或配装功能首次需要时加载。
7. 普通单品路线数量固定为1；配装按结构中的实际实例数量计算。
8. 每模式使用该模式本地保存的玩家资料，同时返回忽略解锁的理论最低路线与当前玩家路线；空资料
   沿用需求1的完全解锁语义并显示警告。
9. 出售净收益使用当前选择的比较价格口径作为跳蚤挂单毛价；情报中心3级为共享开关，默认关闭。
10. 基础刷新强制重新请求三个模式的 `items`；历史缓存30分钟，后台终态15分钟。
11. 单模式重试复用另外两个成功模式的冻结结果；新全量刷新取代旧作业。
12. 不适配物品集合。配装来源只允许当前活动优化结果、已选需求3方案和兼容的已保存 JSON。
13. 固定配装只返回三个模式各自独立的成本、路线和缺失原因；不计算模式间总价差、最高/最低模式、
    配件差额或贡献排名。
14. 普通物品的三模式价格背离、置信度、筛选和排序继续保留。
15. 历史统计和五级置信度使用真实三模式样本校准，公式和阈值在本文中固定。

## 3. 目标与非目标

### 3.1 目标

- 在一次显式操作后并行取得 PVE、PVP、PVPS 的当前市场快照。
- 以 item id 构建三模式并集，保留模式独有记录并显式表达缺失。
- 使用可解释公式计算普通物品的绝对价差、百分比价差和倍率。
- 按需取得单品或前200个候选的三模式历史，并在同一 UTC 窗口内稳健聚合。
- 将五级数据置信度与价格差异、利润完全分开。
- 按需复用需求1，提供三模式独立的获得与出售路线。
- 对固定结构配装分别提供三个模式的整套采购数据，不改变结构。
- 任一模式、阶段或物品失败时保留其他成功数据，绝不以零或跨模式数据回填。

### 3.2 非目标

- 跨模式转移、交易或“可执行套利”建议。
- 自动购买、挂单、压价、成交速度预测或把报价深度解释成销量。
- 全市场三模式历史的自动批量下载。
- 物品集合、第三方配装格式、手工配装树编辑。
- 对固定配装做跨模式差额、贡献或高低排名。
- 按模式重新优化固定配装或自动替换配件。
- 藏身处制作、燃料、设施、技能和制作利润。
- 移动端、窄屏、1080p、4K或其他视口验收。

## 4. 现状与边界

### 4.1 可复用实现

- `game_modes.py` 已固定 `pve -> /pve`、`pvp -> /regular`、`pvps -> /pvp-season`。
- `flea_market_api.py` 已实现 `/{mode}/prices/{itemId}`、404为空、4次尝试及退避。
- `flea_market.py` 已有单模式缓存、历史展示和市场手续费实现，但其全市场多周期评分流程不能直接
  承担需求4：它绑定当前应用模式，并会为大量物品加载历史。
- `acquisition_snapshot.py`、`acquisition_service.py` 和相关图模块提供需求1的模式隔离快照和递归路线。
- `joint_procurement.py` 和需求2/3结果结构可用于固定配装的整套联合采购。
- `sensitivity_jobs.py` 已证明 epoch、取消和“旧 worker 不覆盖新结果”的作业模式。
- WebUI 当前把活动优化结果保存在浏览器状态；服务器不持久保留“当前结果”。
- 玩家资料已按 `tarkov.acquisition.{mode}` 保存在浏览器 localStorage，可直接读取三个模式的设置。

### 4.2 不直接扩展单模式 FleaMarketService

三模式功能新增独立领域服务，不把一个 `FleaMarketService` 实例在三个模式间切换。原因：

- 单模式服务的 `_snapshot`、`_details`、`_history_cache` 和 `_analysis` 都是单一模式状态；
- 需求4要求同一时刻保留三组成功/失败状态与冻结身份；
- 单模式 Market Radar 的行为和缓存必须保持兼容；
- 三模式首屏禁止触发现有的7天/30天全市场历史分析。

## 5. 模块设计

新增模块：

```text
market_comparison_models.py
    枚举、请求模型、快照/历史/置信度/背离/作业公共结构与严格校验

market_comparison_snapshot.py
    items与中英文标签抓取、裁剪、身份哈希、原子缓存和三模式item-id连接

market_comparison_statistics.py
    正数规则、背离公式、2小时桶、异常点、覆盖率、波动率、五级置信度和稳定排序

market_comparison_history.py
    单品/前200候选历史作业、全局与每模式并发限制、缓存、取消和部分失败

market_comparison_routes.py
    需求1快照匹配/补全、理论与玩家路线、出售净收益及路线置信度桥接

market_comparison_builds.py
    配装来源验证、固定树规范化、三模式独立联合采购和逐节点参考路线

market_comparison_jobs.py
    快照、历史、路线准备和配装作业注册表；epoch/revision/TTL/取消/重试

market_comparison_rendering.py
    CLI表格、Markdown和JSON投影，不拥有业务计算
```

修改模块：

```text
web_service.py / webui.py
    注册服务、声明capability并暴露版本化HTTP端点

web_assets/index.html / app.js / app.css / i18n.js
    三模式子视图、筛选、进度、详情、历史、路线和配装数据UI

cli.py / rendering.py / serialization.py
    三模式交互、进度、选择和显式导出

acquisition_snapshot.py
    提取可复用的items子集内容身份与“用已冻结items补齐关系资源”的构建入口

projects/legacy/README.md / projects/legacy/docs/architecture.md / docs/requirements/contracts/README.md
    统一中英文用户入口、Agent 模块索引、状态和维护边界
```

## 6. 基础快照

### 6.1 显式网络边界

打开页面、切换 Market Radar 子视图、切换全局游戏模式、切换语言、修改筛选和排序都不得发起
三模式网络请求。只有以下动作允许联网：

- “刷新三模式比较”；
- “生成稳健历史榜”；
- 展开单品后点击“加载三模式历史”；
- 展开路线或获得成本时点击“准备三模式路线”；
- 固定配装数据页点击“取得三模式配装数据”；
- 失败列的显式“重试此模式”。

### 6.2 抓取内容

每个模式使用独立 transport/client context，并发抓取：

```text
/{mode}/items
/{mode}/items_zh
/{mode}/items_en
```

在一次用户动作中同时取得两种受支持语言，确保后续语言切换只重渲染，不隐式联网。翻译端点失败不使
数值快照失败：该语言使用另一语言，再回退 item id，并记录 `translation_fallback`。数值 `items`
端点失败则该模式失败，禁止从其他模式或旧缓存伪装为本次成功。

### 6.3 裁剪字段

每个 item 只持久化：

```text
id, name-key, shortName-key, category ids, handbook category ids,
basePrice, lastLowPrice, avg24hPrice, low24hPrice, high24hPrice,
changeLast48hPercent, lastOfferCount, updated, lastScan,
fleaMarketFee, minLevelForFlea, types,
buyFromTrader, sellToTrader,
edition, editions, gameVersion, gameVersions,
containsItems, properties.defaultPreset/baseItem/default
```

不嵌入完整 trader/category 子图。名称标签按 `zh-CN`、`en` 分开保存。

### 6.4 有效值

- 价格：非布尔、有限、严格大于0的整数或数值；响应统一 `ROUND_HALF_UP` 为整数 RUB。
- `lastOfferCount`：非布尔、有限、非负数；展示保留整数，缺失与0区分。
- 时间：必须包含时区，统一转 UTC；无法解析则保留缺失原因。
- `types` 含 `noFlea` 时，残留跳蚤价格字段不构成有效跳蚤价格。
- 模式中没有 item id 为 `record_missing`；存在记录但没有有效价格为 `price_missing`。
- 名称或翻译缺失不影响 item-id 连接。

### 6.5 身份

```text
numericContentId = SHA256(canonical trimmed numeric items)
labelContentId[locale] = SHA256(canonical labels)
routeItemsContentId = SHA256(requirement-1 item subset)
generationId = SHA256(schema + mode + numericContentId + fetchedAt + random nonce)
comparisonSetId = SHA256(schema + ordered successful mode generation ids + failed-mode states)
labelProjectionId[locale] = SHA256(schema + comparisonSetId + locale + ordered labelContentIds)
```

每次强制刷新即使内容相同也产生新 `generationId`。`contentId` 可用于判断内容相同，`generationId`
用于阻止旧页面/旧作业写入新结果。`comparisonSetId` 只标识数值集合，不随语言变化；
`labelProjectionId` 标识同一数值集合的本地化投影。语言切换只在已抓取的两套标签间切换投影，不创建
新数值集合、不联网。需要依赖名称查询或本地化名称稳定排序的请求必须同时提交二者。

### 6.6 持久化

路径：

```text
output/market_comparison/snapshots/{mode}.json
```

一个模式文件含数值区和两套标签区，避免重复保存数值。写入采用临时文件、flush/fsync、原子替换。
磁盘只保留每模式当前快照；运行中的作业持有不可变内存副本，所以替换磁盘当前值不会改变旧作业。
临时排名和筛选结果不写磁盘。

## 7. item-id连接与可用性

结果行是三个模式 item id 的并集。固定列顺序为 PVE、PVP、PVPS；价格高低不改变列。

每模式状态枚举：

```text
available
record_missing
price_missing
no_flea
trader_or_barter_only
unpriced
snapshot_failed
history_not_found
history_failed
route_locked
route_unavailable
```

状态和数值分离。缺失不序列化为0。模式独有物品保留本地化名称；若当前语言只在缺失模式有标签，
按 `当前语言成功标签 -> 另一语言成功标签 -> item id` 选择稳定显示名。

默认 `availabilityFilter=partial`：至少两个模式对当前口径有有效值。其他选项：

```text
all_priced       三个模式都有有效值
partial          至少两个模式有有效值（默认）
missing_data     少于两个模式有值或任一阶段失败
```

## 8. 快照背离

### 8.1 口径

```text
avg24h           默认，使用 avg24hPrice
last_low         使用 lastLowPrice
robust_history   仅历史作业完成后可选
acquisition_cost 仅路线准备完成后可选
```

指定字段缺失时不跨口径回退。需求1 `smart` 回退只属于获得成本路线，不能悄悄改变快照比较口径。

### 8.2 公式

对当前口径中2或3个有效正价格 `p`：

```text
absoluteSpreadRUB = max(p) - min(p)
percentageSpread = absoluteSpreadRUB / median(p) * 100
priceRatio = max(p) / min(p)
```

两个值时 `median(p)` 是两者算术平均。金额 `ROUND_HALF_UP` 到整数；百分比和倍率内部保留 Decimal，
API 返回4位小数，UI 分别显示1位和2位。并列最高/最低返回数组 `highestModes`、`lowestModes`，不任意
挑选一个模式。

### 8.3 排序

默认排序：

```text
percentageSpread desc
comparisonConfidence desc
minimumParticipatingFreshness desc
localizedName asc
itemId asc
```

用户可改为绝对价差、百分比、倍率、置信度、当前价格或指定最高/最低模式。任何数值并列仍以置信度、
新鲜度、本地化名称和 item id 稳定收尾。置信度只是透明的次级排序键和独立列，不与利润/价差合成
隐藏总分。

### 8.4 筛选

- 名称匹配当前语言名称、另一语言名称、shortName 和 item id；大小写不敏感。
- 分类使用稳定 category id，标签只负责展示。
- 最低报价深度和最低五级置信度必须由所有实际参与该行背离的模式满足。
- `minOfferCount=0` 表示关闭深度门槛，字段缺失也通过；设置为正数后，缺失深度证据不能通过。
  快照口径使用 `lastOfferCount`；稳健历史口径使用满足10.5节覆盖门槛后的历史报价深度中位数；
  获得成本口径使用获胜路线所有实际 flea 叶的最小 `lastOfferCount`。纯商人路线标记
  `depth_not_applicable`：门槛为0时通过，门槛为正数时因没有可证明的报价深度而不通过；混合路线
  任一 flea 叶深度缺失也不能通过正门槛。
- `all_priced` 要求三模式有效；`partial` 要求至少两模式有效。
- 只有一个有效模式的记录不能通过背离筛选，只能在 `missing_data` 查看。

## 9. 稳健历史候选

“生成稳健历史榜”冻结当前：

```text
comparisonSetId + labelProjectionId + locale
+ query + category ids + flea state + availability filter
+ min depth + min confidence + highestPriceMode + lowestPriceMode
+ historyDays
```

候选选择固定使用冻结快照的 `avg24h` 价格、快照五级置信度和该口径的最高/最低模式；即使页面此前
查看 `robust_history` 或 `acquisition_cost`，也不能循环依赖这些派生口径。服务端规范化并重新应用
上述全部筛选，按快照 `percentageSpread desc` 及第8.3节稳定键选择前200个；客户端不能提交任意
200个 id 冒充候选。名称查询和名称收尾使用请求的 `locale + labelProjectionId`。响应返回：

```text
eligibleCount
candidateCount <= 200
candidateSelectionId
selectionBasis = avg24h_percentage_spread
isFullMarket = eligibleCount <= 200
```

页面固定显示“历史榜覆盖 X / Y 个当前候选”；`X < Y` 时不得使用“全市场历史榜”。

## 10. 数据校准与历史统计

### 10.1 校准数据

2026-08-27 使用上游实时数据执行确定性分层抽样：

- 三模式各5312条 item 记录；有效 `avg24hPrice` 分别为 PVE 3697、PVP 3550、PVPS 3460；
- 从至少两个模式有价的候选中选120个 item id；覆盖价格、最小报价深度、三模式完整/部分覆盖和
  快照背离极端值；
- 请求 PVE/PVP/PVPS 共360个30天历史端点；
- 样本含14个主要物品类型，配件占72.5%，而当前有价 PVE 市场配件约占59%；因此样本略偏配件，
  但历史质量校准主要按价格、深度、模式和时间覆盖分层；
- 原始历史没有发现无效正价格或重复时间戳；样本内有效历史点的 `offerCount` 覆盖为100%，但产品
  仍必须支持字段缺失；
- 活跃序列的采样间隔中位数在三个模式、24小时/7天/30天窗口均约2小时；
- 7天有历史样本的2小时桶覆盖中位数约为 PVE 70.2%、PVP 48.8%、PVPS 67.3%；
- 7天样本对齐到完整桶后的最近点年龄中位数约为 PVE 2h、PVP 4h、PVPS 2h，长尾可超过72h；
- 保守孤立点规则对7天价格中位数的改变在三个模式P90均低于1.7%，不应使用更激进的全局去异常。

同日再次拉取三模式完整 `items` 并按11.2节公式计算快照分数，得到：

| 模式 | 有效候选 | depth P90 | score P10 / P25 / P50 / P75 / P90 | 很低/低/中/高/很高 |
|---|---:|---:|---|---|
| PVE | 3697 | 33 | 43.9 / 79.9 / 86.4 / 94.2 / 100.0 | 142 / 346 / 211 / 1009 / 1989 |
| PVP | 3549 | 17 | 36.2 / 70.5 / 84.5 / 93.0 / 100.0 | 282 / 490 / 6 / 1111 / 1660 |
| PVPS | 3461 | 26 | 44.3 / 76.8 / 87.2 / 94.5 / 100.0 | 141 / 434 / 180 / 750 / 1956 |

120件历史样本按11.3节公式的分数分位如下；`N` 是该窗口至少有一个有效桶的序列数：

| 窗口/模式 | N | score P10 / P25 / P50 / P75 / P90 |
|---|---:|---|
| 24h PVE / PVP / PVPS | 82 / 60 / 67 | 48.3/78.7/92.1/100/100 · 49.4/70.6/95.6/100/100 · 53.3/79.0/95.8/100/100 |
| 7d PVE / PVP / PVPS | 109 / 89 / 86 | 35.7/48.1/86.3/94.1/97.1 · 30.6/39.7/75.8/94.2/97.0 · 35.3/55.5/85.6/95.2/96.9 |
| 30d PVE / PVP / PVPS | 119 / 110 / 101 | 35.7/50.6/77.3/92.8/96.5 · 27.0/41.1/63.4/91.4/97.0 · 27.6/36.5/64.9/77.3/82.0 |

权重先按“能否代表当前可成交状态”确定：快照中新鲜度35和深度25为主，双价格、24小时范围和48小时
变化字段完整性共40；历史中实际桶覆盖40为主，新鲜度20、横跨窗口15、报价字段覆盖15、清洁度10。
随后用上表检查分布，确保任何模式都不会因模式名称被系统性封顶。`85` 对应新鲜、密集且主要字段完整，
`70` 对应可用于通常判断，`50` 对应明显稀疏但仍可解释，`30` 是仅供谨慎参考的下界；这四个语义
分界也落在真实分布的不同区段，而不是按五等分强行切割。实现 fixture 必须保留四个边界两侧及各模式
典型样本的最小字段，并记录它对应的校准类别。

校准原始数据是设计阶段中间产物，不提交。实现测试保留覆盖边界的最小公开数据 fixture，并在最终
清理中删除 `output/r4-calibration*` 和校准脚本。

### 10.2 公共窗口

历史作业启动时一次性捕获：

```text
analysisEndUTC = floor(server UTC now / 2h) * 2h
analysisStartUTC = analysisEndUTC - historyDays
historyDays in {1, 7, 30}
window = [analysisStartUTC, analysisEndUTC)
```

`analysisEndUTC` 是最近一个完整2小时桶的起点，当前未完成桶不参与。所有模式和物品严格使用相同
半开区间，恰好相交 `historyDays * 12` 个桶。不得使用“每个模式自身最大时间戳减N天”，否则陈旧
模式会被错误平移成看似完整。量化后的窗口身份进入缓存键和响应，也使同一2小时段内的请求可以命中
30分钟缓存。

### 10.3 规范化和2小时桶

1. 解析 epoch 毫秒；拒绝缺失、非整数、`timestamp < start`、`timestamp >= end` 和未来点，并分别计数。
2. `price` 必须是有效正数；`offerCount` 缺失不影响价格点。
3. 桶号：`floor(timestampUTC / 2h)`；响应回显 `bucketSeconds=7200`。
4. 同桶多个有效点：价格取中位数；可用报价深度取中位数；原始点数保留。
5. 图表可以画原始点；所有跨模式历史指标只使用桶序列。

选择2小时而不是1小时，是因为校准中三个模式的主采样间隔都是2小时。固定UTC epoch桶确保三个模式
边界一致，但不要求同一个桶在三个模式都存在。

### 10.4 保守孤立异常点

只有同时满足下列条件的桶才从统计序列排除；原始图仍展示并标注：

```text
seriesBucketCount >= 8
左右相邻桶时间差均 > 0 且 <= 6h
左右对数价格跳变方向相反（尖峰后立即反转）
当前log价格相对相邻点log线性插值的残差 > ln(1.50)
当前offerCount存在，且 < 全序列有效offerCount中位数 * 0.70
```

`offerCount` 缺失时不能作为低深度证据，因此不自动排除价格。连续两个候选、持续跳变、长缺口后的
新价格阶段和 PVPS 生命周期变化都保留。返回 `outlierCount`、`outlierRate` 和排除索引；任何排除
都不改变原始响应。

### 10.5 历史指标

对排除孤立异常后的桶价 `b`：

```text
robustCenterPrice = median(b)
p10Price = linear_percentile(b, 0.10)
p90Price = linear_percentile(b, 0.90)
```

至少1桶可显示原始摘要；至少4桶且首末跨度至少6小时才允许作为 `robust_history` 背离口径。否则
返回指标但 `basisUsable=false`，不进入背离。

覆盖率：

```text
expectedBuckets = historyDays * 12
priceCoverage = clamp(occupiedPriceBuckets / expectedBuckets, 0, 1)
spanCoverage = min(1, (lastBucketStart - firstBucketStart + 2h) / windowDuration)
offerCountCoverage = clamp(occupiedOfferBuckets / occupiedPriceBuckets, 0, 1)
missingOfferCountRatio = 1 - offerCountCoverage
```

由于窗口半开且两端按桶对齐，`occupiedPriceBuckets <= expectedBuckets`。实现仍对所有覆盖因子执行
`clamp(…, 0, 1)`，并将最终分数限制在0..100，作为异常输入的第二道防线。

报价深度均值/中位数只在至少8个有效 offer 桶且 `offerCountCoverage >= 0.70` 时返回；否则价格统计
保留，深度指标为 `null` 并给出 `insufficient_offer_coverage`。

### 10.6 波动率

金融意义上的波动使用对数收益率，不使用价格水平标准差。对相邻清洁桶且 `0 < deltaHours <= 12`：

```text
standardizedReturn_i = ln(price_i / price_(i-1)) / sqrt(deltaHours / 24)
returnCenter = median(standardizedReturn)
returnMAD = median(abs(standardizedReturn_i - returnCenter))
robustDailyVolatilityPercent = 1.4826 * returnMAD * 100
```

`1.4826` 将正态情形下 MAD 转换为标准差量级；输出是“每日平方根时间标准化的稳健波动百分比”，
不是30天总涨跌。至少7个有效相邻收益才计算；MAD为0时结果为0，不视为缺失。超过12小时的缺口
不进入波动率，避免把长时间无样本后的价格制度变化当作一个可比短周期收益。

## 11. 五级数据置信度

### 11.1 展示级别

```text
very_high  很高  85 <= score <= 100
high       高    70 <= score < 85
medium     中    50 <= score < 70
low        低    30 <= score < 50
very_low   很低   0 <= score < 30
unavailable 不可用（独立状态，不是第六级）
```

API 同时返回0..100分、级别、各分量和原因；UI 默认只展示级别，展开后解释分量。置信度只描述数据
可依赖程度，不包含价差、利润或潜在机会。所有加权因子先限制在0..1，原始总分和应用上限后的最终
分数都限制在0..100。

### 11.2 快照口径分数

所选字段无有效价格或 `noFlea` 时为 `unavailable`。否则：

```text
snapshotScore =
    35 * freshnessFactor(lastScanAge)
  + 25 * depthFactor
  + 15 * dualPriceCompleteness
  + 15 * rangeCompleteness
  + 10 * changeCompleteness

depthFactor = min(1, ln(1 + lastOfferCount) / ln(1 + perModeOfferP90))
dualPriceCompleteness = 1 if avg24hPrice and lastLowPrice valid else 0
rangeCompleteness = 1 if low24hPrice and high24hPrice valid else 0
changeCompleteness = 1 if changeLast48hPercent finite else 0
```

`perModeOfferP90` 从同一冻结快照中所有有效正报价深度计算并回显；低于1时使用1。校准中三模式报价
深度P90约为33、17、26，采用模式内平滑对数尺度可避免把 PVP/PVPS 系统性深度差直接误判为坏数据。

新鲜度：

```text
age <= 4h   -> 1.00
age <= 8h   -> 0.90
age <= 24h  -> 0.70
age <= 72h  -> 0.40
age <= 168h -> 0.15
age > 168h  -> 0.00
```

缺少 `lastScan` 时可用 `updated`，但增加 `scan_time_missing` 并将最终级别上限设为 `low`；
`lastOfferCount` 缺失时 `depthFactor=0` 且上限 `medium`；只有一个价格字段时上限 `low`；年龄超过
72h上限 `low`，超过168h上限 `very_low`。上限在分数计算后应用并回显原因。
若 `lastScan` 和 `updated` 都缺失、无法解析或位于服务器未来容差（5分钟）之外，则时间证据无效：
`freshnessFactor=0`、原因 `scan_time_unavailable|scan_time_in_future`、最终级别上限 `very_low`；
不得把负年龄裁成最新数据。5分钟以内的时钟偏差按0小时处理并记录 `clock_skew_tolerated`。

### 11.3 历史口径分数

没有有效价格桶为 `unavailable`。否则：

```text
historyScore =
    40 * priceCoverage
  + 20 * freshnessFactor(latestHistoryAge)
  + 15 * spanCoverage
  + 15 * offerCountCoverage
  + 10 * cleanliness

cleanliness = max(0, 1 - outlierRate / 0.20)
```

不足4桶或跨度不足6小时仍可获得 `very_low/low` 质量说明，但 `basisUsable=false`。缺少报价深度不会
删除价格，最终级别上限为 `high`。最近点超过72h上限 `low`，超过168h上限 `very_low`；异常点率
超过20%上限 `very_low`。

### 11.4 获得成本口径

需求1原有 `high/medium/low` 路线置信度保持原契约并原样返回，但只用于解释需求1路线，绝不映射成
需求4分数或上限。尤其忽略需求1对 PVPS 的模式级 `medium` 封顶；需求4按下列真实证据独立计算，
任何模式都没有名称级上限。

每条被选获得路线生成 `routeEvidence[]`：

```text
flea leaf
    使用该物品所选价格字段的 snapshotScore
trader cash leaf
    min(routeSnapshotFreshnessScore, currencyConversionEvidenceScore)
barter leaf
    min(routeSnapshotFreshnessScore, 每种投入品递归路线的 evidenceScore)
preset/bundle leaf
    min(routeSnapshotFreshnessScore, 预设关系完整度, 获得该整体的递归 evidenceScore)
```

`routeSnapshotFreshnessScore` 使用11.2同一新鲜度阶梯，满分70；关系记录的必需 id、数量、币种/输出
数量均完整再加30。RUB现金币种转换证据为100；非RUB现金转换取其汇率来源的快照分数。预设关系完整
为100，任一必需父子/数量缺失则该路线不可用，而不是猜测。

一条完整路线的 `acquisitionDataScore` 是全部实际使用证据的最低分。完整且无警告时结构分为100；
`truncated` 或递归深度截止将最终分数上限设为49，检测到未知叶、循环后没有可定价替代、无效数量或
过期关系确认则该路线 `unavailable`。如果另一个完整候选路线获胜，只评估获胜路线，不让未使用候选
降低分数。响应同时保留原始需求1路线置信度、需求4证据列表、分数和上限原因，明确二者不是同一指标。

### 11.5 比较置信度

普通物品行的 `comparisonConfidence` 是实际参与背离的2或3个模式中最低五级分数。每模式分数仍独立
展示。默认最低置信度为 `very_low`，不隐藏低质量记录；用户筛选时所有参与模式都必须达到门槛。

不预设 PVPS 硬上限。模式本身不降低等级；PVPS 的生命周期差异通过跨度、新鲜度、覆盖率和界面日期
自然表达。未来若再次增加模式级上限，必须重新校准并升级 schema/capability。

## 12. 历史请求、缓存与并发

### 12.1 请求类型

- 单品历史：一个 item id × 三模式；只由单品详情按钮启动。
- 稳健历史榜：最多200 item ids × 三模式；只由“生成稳健历史榜”启动。

全局最多6个历史请求并行，每模式最多2个。使用4次总尝试，重试间隔1s、2s、4s；仅408、429、
500、502、503、504和可识别的临时网络错误重试。404直接归一为 `history_not_found`。

### 12.2 缓存键

数值历史与本地化投影分两层。内部数值缓存键：

```text
schema + mode + endpointFamily=history + itemId
+ analysisStartUTC + analysisEndUTC + bucketSeconds
+ numericContentId
```

面向请求/导出的投影缓存键：

```text
schema + locale + labelProjectionId + numericHistoryCacheId
```

这样满足 locale 隔离，同时允许两种语言安全复用完全相同的数值下载。磁盘路径使用完整键 SHA256，
不拼接用户 item id。缓存自成功抓取起30分钟有效；失败不写成功缓存，终态作业仍保留15分钟供解释。
缓存内容包含原始点、规范化诊断和 source URL；读取时重新验证 schema、mode、item id、量化窗口、
数值快照身份和投影身份。

同一2小时段内启动的请求得到相同 `analysisStartUTC/analysisEndUTC`，因此30分钟TTL可以命中。三模式
部分命中时，命中列和新抓列仍使用请求创建时冻结的同一窗口；不得让未命中列改用新的服务器时间。
跨越2小时边界的新请求使用新窗口，即使旧缓存尚未过期也不混用。

### 12.3 取消与取代

网络调用本身不可强行中断；取消事件在请求前后、重试前和统计批次间检查。取消后的晚到响应可进入
相同身份的安全历史缓存，但不得写入被取消/取代作业结果。每次进度更新都验证 `jobId + epoch +
revision`。

`cancel.expectedRevision` 用于发现客户端引用了未来/错误对象，不作为易竞态的严格乐观锁：同一 job 的
当前 revision 已向前推进时仍接受取消并返回实际 revision；已终态则200幂等返回终态；job 已被另一个
snapshot supersede 时返回409及替代 jobId。这样进度刚好推进不会让取消按钮失效。

## 13. 三模式路线与出售数据

### 13.1 路线准备

首次请求路线、`acquisition_cost` 或配装数据时，用户点击显式准备按钮。每个模式独立执行：

1. 从冻结 comparison item 快照计算与需求1一致的 `routeItemsContentId`；
2. 检查 `config/acquisition/{mode}` 当前快照；只接受 schema v2+、同模式、未超过需求1的72小时
   过期边界且其 items 子集哈希完全相同；
3. 匹配则复用；v1、缺失、过期或 items 不同则使用冻结 items 和新抓取的 `traders/barters/tasks`
   构建新的原子需求1快照；
4. 翻译失败沿用需求1标签回退；数值/关系失败只使该模式路线阶段失败；
5. 返回每模式 generation、content id、是否复用、来源 URL、抓取时间和记录数。

不得因为本地 PVP/PVPS 仍是 v1 而回退到 PVE。需求1普通功能仍可按原规则提示刷新；需求4只在路线
阶段要求 v2+。

### 13.2 共享路线设置

```text
quantity = 1（单品）
priceMode = smart（可选 composite/avg24h/last_low）
sourcePolicy = mixed（可选 flea/trader）
maxDepth = 3（高级最大5）
intelligenceCenter3 = false（共享开关）
availabilityBasis = player（可切换 theoretical）
```

三个模式必须使用相同价格模式、来源策略、深度和手续费开关，避免把不同用户设置伪装成经济体差异。
玩家资料按模式分别读取 localStorage/CLI 输入。`availabilityBasis` 只选择背离、利润和默认展开使用哪套
结果，不改变底层快照；默认 `player` 表示按当前玩家限制估算。

每模式返回两份需求1结果：

```text
theoreticalRoute: availabilityMode=ignore_unlocks
playerRoute: availabilityMode=player, playerProfile=per-mode profile
```

空资料保留需求1的完全解锁语义，并返回 `unconfigured_profile_assumes_unlocked`；UI 不得简单标为
“当前角色真实可用”。警告只附着在 `playerRoute`，理论路线不显示“资料未配置”警告。路线结果身份
包含共同设置、三份资料规范化哈希和两个 availability mode；相同资料下允许复用等价子树。

当比较口径为 `acquisition_cost` 时，每模式同时返回：

```text
costByAvailability.theoretical
costByAvailability.player
selectedAvailabilityBasis
selectedAcquisitionCostRUB = costByAvailability[selectedAvailabilityBasis]
```

背离、筛选和排序只使用明确选择的 `selectedAvailabilityBasis`；另一套成本保留供切换，不静默回退。

### 13.3 出售净收益

跳蚤假设挂单毛价来自当前比较口径；若 `robust_history` 尚未完成或该模式不可用，不跨口径回退。
出售结果按两个 availability basis 分别计算，UI默认显示 `selectedAvailabilityBasis`：

```text
fleaGrossRUB = selectedBasisPrice * quantity
fleaFeeRUB = requirement-1 shared fee formula(count=quantity)
fleaNetRUB = fleaGrossRUB - fleaFeeRUB
fleaProfitRUB[basis] = fleaNetRUB - acquisitionCostRUB[basis]

traderGrossRUB = highest valid trader RUB sell price * quantity
traderNetRUB = traderGrossRUB
traderProfitRUB[basis] = traderNetRUB - acquisitionCostRUB[basis]
```

Intel3开启时沿用需求1的30%手续费折扣。`bestSellRoute[basis]` 只在同一模式、同一 availability basis
内从有效 flea/trader 净收益中取最大值；平局稳定优先 trader（无成交不确定性），再按 trader id。
禁止跨 basis 或跨模式合并买卖路线。

## 14. 固定配装三模式数据

### 14.1 来源

```text
current_result
    浏览器当前活动优化结果；请求携带冻结 result，服务端重新验证结构

selected_sensitivity
    已由需求3 select 成功返回的 result，必须含 sensitivityContext 和 selectable=true

saved_json
    仅允许服务端枚举的 output/*.json token；解析后的绝对路径必须仍在 output_dir 内
```

不接受客户端任意文件路径、第三方格式或只有 item id 的扁平清单。服务端验证：root、tree、item id、
slot/child结构、重复实例路径、模式来源元数据和最大节点数。价格、路线、图像和旧采购字段全部视为不可信，
只提取固定结构。

### 14.2 结构身份

规范化树按 `parentInstancePath + slotId + childOrdinal + itemId` 建立稳定实例路径；根固定。结构内容
身份：

```text
buildStructureId = SHA256(canonical root/item/slot/path/count structure)
```

同 item id 重复实例分别保留；弹药沿用优化结果树现有语义，不从缺失的弹匣/枪膛内容推断新实例。

### 14.3 每模式输出

三个模式完全独立，根枪计入整套替换成本。每模式同时计算 `theoretical` 与 `player` 两套可用性；
默认展示 `player`，切换不联网。每个 availability basis 返回：

```text
procurementByAvailability[basis].jointBuildProcurement
    整套结构的权威联合采购结果、已知总成本、未知数量、购物批次、限额和完成状态

procurementByAvailability[basis].nodeStandaloneRoutes
    每个实例按需求1独立取得1件（重复实例按总数量另给聚合）的参考路线

procurementByAvailability[basis].fulfillment
    联合采购批次如何满足节点需求、直接购买/易货/预设拆解和余量

missingNodes / lockedNodes / warnings
snapshotIdentity / routeSettings / playerProfileSummary
```

联合采购总成本只与 `shoppingBatches`/计划成本对账。`nodeStandaloneRoutes` 明确标注“单件独立参考”，
因为整套联合采购可能利用批量产出、共享静态限额或预设拆解，节点独立参考成本不要求相加等于整套总额。
这避免为了制造可加性而做没有经济意义的任意成本分摊。空玩家资料警告只出现在 `player` 数据集；
理论数据集无此警告。响应的 `selectedAvailabilityBasis` 只控制默认投影，不删除另一套数据。

若某模式有未知或不可获得节点：

- `completeBuildCostRUB=null`；
- 返回 `knownBuildCostRUB`、未知/不可获得实例数和逐节点原因；
- 不把未知节点计0后声称完整成本；
- 另外两个模式照常返回。

### 14.4 禁止的投影

配装响应和UI均不生成：

```text
highestCostMode / lowestCostMode
buildCostSpreadRUB
nodeDeltaRUB / contributionShare
跨模式配装成本排序或溢价文案
```

三列并排只为方便读取三份独立数据。

## 15. 作业模型

### 15.1 注册表

`MarketComparisonJobRegistry` 管理四种作业：

```text
snapshot
history
routes_prepare
build
```

每种作业记录：

```text
jobId, kind, epoch, revision, status, phase,
createdMonotonic, completedMonotonic, cancelEvent,
progress, perMode, result, error, parentIdentity
```

终态：`complete / partial / failed / cancelled / superseded / expired`。运行中作业不因15分钟TTL过期；
终态自完成起15分钟惰性清理。状态轮询只返回小型元数据快照；大结果在终态后通过不可变
`resultToken` 分页读取，避免轮询反复深拷贝数千行。worker 不暴露 traceback、系统路径或原始异常。

### 15.2 全量刷新

新 snapshot 作业：

- 增加全局 snapshot epoch；
- 将旧活动 snapshot 及其未完成子作业设为 `superseded` 并触发取消；
- 三个模式各自独立 future；
- 每完成一个模式即冻结该列并更新进度；
- 3模式成功为 `complete`；2模式成功为 `partial` 且可排名；1模式成功为 `partial`、
  `divergenceAvailable=false`，只允许浏览可用列及缺失数据；0模式成功才为 `failed`；
- 旧 worker 只能写相同 jobId/epoch/revision。

### 15.3 单模式重试

`retry` 不修改原作业。它创建新 snapshot job：复制另外两个成功模式的不可变结果，目标模式重新抓取，
生成新的 `comparisonSetId`。UI 原子切换到新 jobId。这样无需在已经展示的终态对象上原地变异，也能
证明旧结果不会覆盖新列。

### 15.4 子作业身份

history/routes/build 必须携带 `expectedComparisonSetId`。父快照被新全量刷新取代后，旧子作业仍可供
用户查看，但不能应用到当前页面；新请求使用旧身份返回409 `comparison_snapshot_changed`。

## 16. API契约

### 16.1 capability和状态

`GET /api/state`：

```json
{
  "optimizerCapabilities": {
    "threeModeMarketComparison": 1,
    "threeModeMarketComparisonSchema": 1
  },
  "marketComparisonDefaults": {
    "modes": ["pve", "pvp", "pvps"],
    "comparisonBasis": "avg24h",
    "availabilityFilter": "partial",
    "historyDays": 7,
    "historyCandidateLimit": 200,
    "historyCacheMinutes": 30,
    "jobTtlMinutes": 15
  }
}
```

代码支持时始终声明 capability；缓存缺失不移除 capability。前端缺少任一版本时禁用三模式切换和
动作，并提示重启/更新，不能静默降级成单模式数据填三列。

### 16.2 快照端点

```text
POST /api/market-comparison/start
GET  /api/market-comparison/status?jobId=...
POST /api/market-comparison/cancel
POST /api/market-comparison/retry
GET  /api/market-comparison/result?jobId=...&resultToken=...&cursor=...&limit=...
```

start 请求：

```json
{
  "locale": "zh-CN",
  "modes": ["pve", "pvp", "pvps"],
  "comparisonBasis": "avg24h",
  "availabilityFilter": "partial"
}
```

`modes` 缺失时使用固定三模式；存在时必须规范化后恰好是三模式且无重复，禁止子集。start 语义固定
为强制刷新，不接受容易误解的 `refresh=false`。

status 核心：

```json
{
  "jobId": "uuid",
  "status": "running|complete|partial|failed|cancelled|superseded",
  "phase": "snapshot|join|scoring|complete",
  "comparisonSetId": "sha256-or-null",
  "labelProjectionIds": {"zh-CN": "sha256", "en": "sha256"},
  "progress": {"completed": 1, "total": 3, "percent": 33},
  "perMode": {
    "pve": {
      "status": "complete",
      "phase": "snapshot",
      "meta": {
        "sourceUrls": [], "fetchedAt": "UTC", "recordCount": 5312,
        "numericContentId": "sha256", "generationId": "sha256",
        "fromCache": false
      },
      "error": null
    }
  },
  "resultReady": false,
  "resultToken": null,
  "resultSummary": null,
  "error": null
}
```

终态 `resultReady=true` 并返回不可猜测、绑定 job/revision 的 `resultToken`。结果端点默认100、最大200行，
返回 `items + nextCursor`；cursor 由服务端签发并绑定结果身份，客户端不能用 offset 越过过滤边界。
history/build/routes_prepare 复用相同终态令牌机制，小结果也只取一次，不随状态轮询重复传输。

### 16.3 历史端点

```text
POST /api/market-comparison/history/start
GET  /api/market-comparison/history/status?jobId=...
POST /api/market-comparison/history/cancel
```

单品请求：

```json
{
  "expectedComparisonSetId": "sha256",
  "expectedLabelProjectionId": "sha256",
  "locale": "zh-CN",
  "scope": "item",
  "itemId": "id",
  "historyDays": 7
}
```

排名请求额外携带完整规范化筛选，不携带任意 itemIds：

```json
{
  "expectedComparisonSetId": "sha256",
  "expectedLabelProjectionId": "sha256",
  "locale": "zh-CN",
  "scope": "ranking",
  "historyDays": 7,
  "filters": {
    "query": "",
    "categoryIds": [],
    "fleaState": "any",
    "availability": "partial",
    "minOfferCount": 0,
    "minConfidence": "very_low",
    "highestPriceMode": "any|pve|pvp|pvps",
    "lowestPriceMode": "any|pve|pvp|pvps"
  }
}
```

排名请求的全部价格、深度、置信度和最高/最低模式筛选固定按冻结 `avg24h` 快照解释；服务端回显
规范化 filters、eligible item ids 的哈希及 `candidateSelectionId`，使“当前筛选后前200”可复现。

### 16.4 路线端点

```text
POST /api/market-comparison/routes/prepare
GET  /api/market-comparison/routes/status?jobId=...
POST /api/market-comparison/item/routes
```

prepare 携带共同设置、三份玩家资料和父快照身份，同时准备 theoretical/player 两套结果。item/routes
携带 `availabilityBasis=player|theoretical` 作为默认投影，但响应同时返回两套命名成本/路线/利润，并回显
三个 acquisition generation、资料哈希和设置身份；失配返回409。

### 16.5 配装端点

```text
GET  /api/market-comparison/build/sources
POST /api/market-comparison/build/start
GET  /api/market-comparison/build/status?jobId=...
POST /api/market-comparison/build/cancel
```

build/start 只接受服务端列举 token 或经过严格结构验证的当前 result，并携带
`selectedAvailabilityBasis=player|theoretical`。请求不允许客户端提交价格或路线覆盖。响应每个模式
同时包含 `procurementByAvailability.player/theoretical`，三个模式仅共享 `buildStructureId`，成本字段
位于各自 `perMode` 下，不提供跨模式差额。

### 16.6 变更请求体与结果上限

所有 POST 使用 JSON，未知字段拒绝。公共请求体：

```text
cancel: {jobId, expectedRevision}
retry: {jobId, expectedRevision, expectedComparisonSetId, targetMode}
routes/prepare:
    {expectedComparisonSetId, routeSettings, playerProfilesByMode}
item/routes:
    {expectedComparisonSetId, routePreparationId, itemId, availabilityBasis}
build/start:
    {expectedComparisonSetId, routePreparationId, sourceToken|validatedCurrentResult,
     selectedAvailabilityBasis}
```

`routeSettings` 和 profile 使用需求1既有严格模型；服务端规范化后回显哈希。HTTP请求体最大2 MiB；
当前结果最多512个节点、树深最多64、单个字符串最多512字符、查询文本最多200字符、分类id最多64个。
保存JSON读取上限16 MiB，超限/超深/超节点在解析或递归前拒绝。`historyCandidateLimit` 固定200，结果
分页每页最大200。限制值由 capability/defaults 回显，CLI与WebUI提交前也验证。

### 16.7 HTTP和错误码

```text
400 invalid_comparison_request
400 three_modes_required
400 invalid_history_window
400 invalid_comparison_filter
400 invalid_build_source
404 comparison_item_not_found
404 saved_build_not_found
409 comparison_snapshot_changed
409 comparison_job_superseded
409 route_snapshot_mismatch
409 build_structure_mismatch
410 comparison_job_expired
410 history_job_expired
422 insufficient_modes_for_divergence
422 build_source_incompatible
428 route_snapshot_refresh_required
500 comparison_internal_error
```

单模式上游失败通常是作业 `perMode.error`，不是整个HTTP 500。HTTP 500只表示服务自身未归一化的错误；
对外消息脱敏，详细异常只进旋转日志。

## 17. WebUI设计

### 17.1 页面层级

现有 Market Radar 标题下增加可键盘操作的分段控件：

```text
[ 单模式雷达 ] [ 三模式比较 ]
```

默认仍进入现有单模式雷达，保证老行为不变。三模式子视图首次打开显示说明和禁用态结果区，不调用
API。能力缺失时只禁用三模式段，单模式雷达继续可用。

三模式子视图内部：

```text
操作/设置条
├── 刷新三模式比较
├── 当前口径（24h均价/当前最低/稳健历史/获得成本）
├── 数据范围与缓存时间
└── 历史/路线/配装显式动作

三模式阶段卡
├── PVE：items / relationships / history / error / retry
├── PVP：items / relationships / history / error / retry
└── PVPS：items / relationships / history / error / retry

筛选条
└── 名称、分类、跳蚤状态、默认部分有价、最低深度、最低五级置信度、最高/最低模式、排序

固定比较表
└── 物品 | PVE | PVP | PVPS | 差异结论

详情抽屉
├── 当前指标
├── 历史图
├── 获得/出售路线
└── 数据质量解释

固定配装数据区
└── 来源选择 | PVE独立数据 | PVP独立数据 | PVPS独立数据
```

### 17.2 表格

- 列顺序永远 PVE、PVP、PVPS；不因价格变化交换。
- 每模式单元格包含价格、报价深度、五级置信度和时间；状态用文字+图标+颜色。
- 差异列显示普通物品的绝对值/百分比/倍率及参与模式；配装区没有差异列计算。
- `record_missing` 显示“不存在”，`price_missing` 显示“记录存在，无有效价格”，失败显示错误摘要和重试。
- 行虚拟化/50行分批渲染，筛选和排序在冻结结果上重新执行，不联网。
- 分页结果下载期间可逐步显示只读行和“已加载 X/Y”，但本地筛选、排序、前200历史动作和导出保持
  禁用；只有服务端声明所有页身份一致且全部加载后才启用，避免在不完整行集上产生伪全局结果。

### 17.3 历史

- 默认7天，可选24小时、30天；改变窗口本身不联网，点击加载/生成才联网。
- “叠加曲线 / 同步小图”可切换；两个视图共享同一时间范围和数据。
- 原始点可显示，异常候选以标记而非删除；统计摘要显示清洁桶指标。
- 三条线固定模式颜色，但每条同时有文字标签、线型或点型；不能只靠颜色。
- 纵轴使用 RUB，时间轴明确 UTC/本地显示切换；统计始终UTC。
- 图旁显示桶覆盖、最新点时间、样本/桶数、报价字段覆盖、异常点比例和波动率定义提示。

### 17.4 路线和资料

路线面板读取三个 `tarkov.acquisition.{mode}` localStorage 设置并允许逐模式编辑。保存仍写对应 key。
共同的价格模式、来源策略、最大深度和 Intel3 位于共享设置区。可用性切换明确标为“按玩家限制/理论
全解锁”，默认玩家限制；空资料仅在玩家口径显示“资料未配置，按完全解锁估算”。

每模式路线先显示理论/玩家两张摘要，再按需展开需求1路线树、容量、锁定、替代和出售结果。不得把
理论路线标题缩写成“当前可买”。

### 17.5 配装数据

- 来源选择列出当前结果、已选敏感性方案和经过服务端验证的保存 JSON。
- 取得数据前显示固定结构摘要和来源身份；用户确认动作后才准备路线/计算。
- 三模式卡各自可切换玩家/理论数据，分别显示完整/已知总成本、未知数量、采购批次、节点独立参考和
  失败原因；默认玩家口径，切换不联网。
- 明确提示“节点独立参考不一定相加等于联合采购总额”。
- 不出现贵/便宜、价差、贡献、最高/最低模式排序。

### 17.6 状态与可访问性

- 所有交互控件有 `<label>`、键盘焦点、可见 focus 和适当 ARIA。
- 进度使用 `aria-live=polite`，错误摘要可聚焦；重试按钮含模式名。
- 异步按钮在运行时禁用并保留明确状态，取消按钮保持可用。
- 详情抽屉/模态遵守焦点圈定、Escape关闭、关闭后返回触发控件。
- `prefers-reduced-motion` 下取消非必要位移；表格和图表不依赖动画传达状态。
- 只验收2560×1440下无横向页面溢出；表格内部允许受控横向滚动作为错误/长路线兜底，但主五列
  在默认缩放下必须完整可读。

## 18. CLI设计

主菜单增加“三模式市场比较”。网络和睡眠通过依赖注入测试，不直接写死在交互函数。

流程：

1. 显示三模式固定范围、默认 `avg24h`、默认“部分有价”和显式网络说明；
2. 用户确认刷新后并行显示三个模式进度与部分失败；
3. 以50行分页显示名称、三个价格、背离和置信度，支持相同筛选/排序；
4. 选择 item 后可显式加载1/7/30天历史或准备三模式路线；
5. 路线默认数量1，输入共同设置和三模式玩家资料；玩家/理论两套均输出并允许选择默认投影；
6. 固定配装来源可选本次 CLI 活动结果、已选敏感性结果或经过验证的保存 JSON；
7. 配装输出三段独立成本/路线，不生成跨模式差额；
8. 用户明确选择后写 JSON/Markdown；中途浏览不写输出。

CLI 和 WebUI 使用相同领域服务、公式、枚举和序列化 schema。CLI 可省略交互图，但不能省略覆盖率、
五级置信度、来源身份、缺失原因、配装数据或取消能力。

## 19. 序列化与导出

JSON 顶层：

```text
schemaVersion
kind = market_comparison_snapshot|history|item_routes|build_data
generatedAt
locale
comparisonSetId
labelProjectionId
request
perMode
items/history/build
warnings
calculationContract
```

`calculationContract` 回显桶宽、窗口、异常规则版本、置信度版本、背离公式版本、手续费公式版本和
舍入规则；路线/配装导出还回显 `selectedAvailabilityBasis`、两套 availability 结果和玩家资料规范化哈希。
Markdown 先给范围/时间/数据质量摘要，再给三模式表；配装 Markdown 使用三个独立章节，每章内分玩家
与理论小节，不生成跨模式差额。
JSON 金额是整数 RUB，缺失为 `null`，禁止 `NaN/Infinity`。

文件名经过安全化并包含种类、UTC时间和短身份；写入沿用项目原子/碰撞安全策略。WebUI 只有用户点击
保存时写文件；CLI 也需明确选择导出。

## 20. 安全、性能和兼容

- 所有 item id、job id、mode、locale、枚举、整数范围和文件 token 在HTTP边界严格验证；bool 不当整数。
- 保存 JSON 仅从 `output_dir` 枚举，解析后验证父目录，不接受 `..`、绝对路径或符号链接逃逸。
- 上游 source URL 由服务端构造，客户端不能提交任意 URL。
- 对外错误不含 traceback、用户目录、缓存路径或原始上游响应正文。
- items 三模式并行；历史全局6、每模式2；关系资源每模式独立并行但同一模式保持原子 generation。
- 排名和筛选使用预计算字段；不得每次键入都重跑历史或路线。
- 旧后端 capability 缺失时失败关闭；新前端不能把未知字段缺失解释成零。
- 单模式 Market Radar、优化器、需求1至3现有请求和输出 schema 不变。
- 更改 Python/API 后，浏览器验收必须完全停止旧服务器并启动新进程。

## 21. 测试设计

### 21.1 单元测试

- 模式路径、固定三模式集合、重复/别名/子集拒绝；
- item裁剪、双语言标签回退、数值/时间有效性、`noFlea`残留价格；
- item id 并集、模式独有、记录存在但无价、失败列不回填；
- 两/三价格绝对值、百分比、倍率、Decimal舍入、最高/最低并列；
- 默认 partial、all/missing、最低深度0关闭/正数缺失失败、历史深度、纯商人仅0门槛通过及最低置信度参与模式语义；
- 稳定排序的置信度/新鲜度/中英文名称/item id 收尾；
- 共同 UTC 对齐半开区间，绝不按每模式最大点平移；1/7/30天首尾边界同时有点时覆盖率仍不超过1；
- 2小时桶边界、end点排除、同桶中位数、乱序、重复时间、未来点、无效价格；
- 缺 `offerCount` 保留价格、不生成深度、不凭缺失字段删除异常；
- 孤立尖峰五条件、持续阶段变化保留、相邻候选保留、长缺口保留；
- 中位数、线性P10/P90、覆盖率、跨度、缺失比例；
- 不规则间隔对数收益、12小时边界、MAD=0、少于7收益；
- 快照/历史/路线五级分数每个阈值前后、分量clamp、总分0..100、上限原因、unavailable；
- 获得路线跳蚤/商人现金/外币/易货/预设证据评分，原需求1置信度只解释且PVPS封顶不传播；
- 比较置信度取参与模式最低，PVPS无硬上限；
- 历史候选服务端复现全部筛选（含最高/最低模式）、固定avg24h解释、200上限、选择身份和范围文案；
- 数值/locale投影缓存键隔离，量化窗口30分钟命中、跨2小时边界不混用、三模式部分命中同窗；
- generation/content/comparisonSet/labelProjection身份、语言切换不改变数值身份、原子缓存损坏拒绝；
- job epoch/revision、取消、supersede、TTL、旧worker不可覆盖；
- 单模式重试复制成功冻结列，只请求目标模式；
- route item身份匹配、v1/过期/错模式刷新、空资料警告；
- 理论/玩家路线、`availabilityBasis`、数量1、共同设置、空资料警告归属、noFlea、按basis利润/最佳出售；
- 配装三来源、路径逃逸、结构验证、重复实例、根枪计价；
- 玩家/理论两套联合采购各自与购物批次对账，节点独立参考不被错误求和；
- 任一模式配装缺价时返回已知成本和原因，不生成差额字段；
- 中英文文案键完整。

### 21.2 数据校准 fixture

从公开样本提炼最小 fixture，不提交120×3原始抓取：

- 三模式完整且2小时规则采样；
- PVP稀疏/陈旧；
- PVPS时间跨度不足；
- 单点低深度尖峰；
- 持续价格阶段变化；
- 缺失 `offerCount`；
- 同桶重复点和边界点。
- 85/70/50/30四个分界两侧、三模式典型快照与稀疏历史边界样本；每条注明校准类别。

测试独立手算中心价、分位数、覆盖率、波动率、五级分数和背离。fixture 写明来源字段形状和抓取日期，
但不依赖实时网络。

### 21.3 API和集成测试

- `/api/state` capability/defaults；旧 capability 前端失败关闭；
- 需求文档 `/start` 示例被严格模型接受，且拒绝 `historyDays/includeRoutes` 未知字段；
- 页面 GET 和切换子视图不触发三模式 transport；
- start 三模式正常、1/2模式失败、仅一列成功仍可读但不可背离、翻译失败；
- status/分页result/cancel/retry/expired/unknown job HTTP契约、请求/节点/深度/文件大小上限；
- cancel在revision推进竞态下仍生效、终态幂等、superseded返回替代job；
- 历史单品和完整筛选前200、同2小时段缓存命中/跨边界失配、404、429/5xx重试、取消；
- route prepare 三模式复用/刷新/部分失败和 snapshot identity；
- item route 请求回显共同设置、availability basis、两套结果、三份profile和三份generation；
- build source列表、当前/敏感性/保存JSON、无效结构和路径安全；
- 保存 JSON/Markdown 只有显式动作发生；
- CLI完整、部分失败、历史、路线、配装和导出流程使用注入fixture；
- 现有单模式 flea、需求1、需求2、需求3 API回归。

### 21.4 真实浏览器验收

必须使用全新 WebUI 进程、`2560 × 1440`：

1. 导航至 Market Radar 和切换三模式子视图，网络面板确认零三模式请求；
2. 点击刷新，观察三模式并行进度、固定列、默认 partial 和 avg24h；
3. 验证同一 item id 三列、来源/时间/置信度解释和背离手算；
4. 注入一个模式失败，成功列保留且失败列无零价/回填；单列重试只请求目标模式；
5. 设置最高/最低模式等筛选后生成前200稳健历史榜，核对服务端候选身份、覆盖标记、取消和旧作业不覆盖；
6. 展开单品，检查叠加/小图、共同范围、覆盖率、缺 offer 深度不可用；
7. 准备路线，验证三份玩家资料、理论/玩家切换、空资料警告归属、按basis出售净收益和快照隔离；
8. 分别使用当前结果、已选敏感性方案和保存JSON取得玩家/理论配装数据；确认三模式独立且没有差额功能；
9. 切换中英文不联网、标签更新、数值身份不变、投影身份更新且筛选稳定；
10. 用键盘完成子视图、刷新、筛选、详情、历史、路线、配装和关闭流程；
11. 检查 console、网络错误、焦点、aria-live、表格可读性和页面无横向溢出；
12. 模拟 capability 缺失和旧 Python 进程，确认失败关闭/重启提示。

## 22. 实施顺序

1. 完成需求4与本文审阅，审阅通过后才创建 Goal。
2. 增加 models/statistics 纯领域层及校准 fixture，先让公式和五级置信度测试通过。
3. 实现 items 三模式快照、身份、原子缓存和 item-id join。
4. 实现 snapshot job、部分失败、重试、取消、TTL及API。
5. 实现快照背离、筛选、排序和候选选择。
6. 实现历史请求、量化半开窗口、两层缓存、2小时聚合、异常规则、覆盖、波动和历史作业。
7. 实现需求1快照匹配/关系补全、独立五级路线证据、理论/玩家路线和按basis出售净收益。
8. 实现固定配装来源验证、理论/玩家联合采购和三模式独立数据。
9. 实现 CLI、JSON/Markdown 输出并保持领域逻辑共享。
10. 实现 WebUI 子视图、2K表格、详情、图表、路线和配装数据。
11. 更新 README、architecture、需求状态和维护索引。
12. 运行 focused tests、全量 pytest、mypy、ruff和全新服务器真实浏览器验收。
13. 执行 acceptance-gate；任何门槛失败都回到相应实现阶段。
14. 验收通过后删除校准原始数据/脚本、缓存、日志、临时fixture和无用文件，整理项目树。
15. 复核 git diff 与项目树，选择性暂存需求4变更，审查 staged diff，创建单一需求4提交。

每个阶段保持单模式 Market Radar 和需求1至3测试通过。不得先暴露前端入口再补后端 capability。

## 23. 验收门槛

只有全部成立才可称为完成：

- 需求4 Acceptance Matrix 每项有自动化或浏览器证据；
- 真实校准结论已转成稳定 fixture 和独立手算测试，原始中间数据已清理；
- 快照、历史、路线、配装的模式/身份/错误/缓存隔离有失败注入证据；
- 2或3模式公式、对齐半开共同窗口、2小时桶、覆盖率不超过1、异常规则、波动和五级置信度独立重算一致；
- 五级阈值有校准分布、边界fixture及0..100分数证据；需求1 PVPS封顶没有传播到需求4；
- 默认 partial、前200历史范围标记、显式网络动作和旧作业防覆盖通过；
- 玩家/理论可用性贯穿获得成本、利润和配装；空资料警告归属明确；
- 固定配装三模式独立成本/路线完整，且没有任何跨模式配装差额字段或UI；
- CLI与WebUI数据能力一致，保存都需要明确动作；
- 中英文、键盘、焦点、ARIA和2560×1440真实浏览器流程通过；
- `uv run pytest`、`uv run mypy src`、`uv run ruff check .`通过；
- 浏览器 console/network 无未解释错误；
- `acceptance-gate` 最终报告为 PASS；
- 测试缓存、校准原始文件、临时脚本、日志、中间产物和确认无用文件已清理；
- Git diff无无关改动，staged diff已审查，创建一个需求4提交并回显 commit hash；
- 提交后不存在遗漏的需求4未提交改动；若工作树仍脏，只能是明确识别的用户无关改动。
