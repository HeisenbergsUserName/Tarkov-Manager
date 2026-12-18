# 需求2详细设计：默认预设增量改装

## 1. 文档状态

- 设计状态：已实现并通过验收；2026-08-27补充schema升级回归
- 审阅记录：2026-08-26，两轮最小上下文独立审阅；全部BLOCKER/HIGH已关闭，第二轮结论通过
- 对应需求：`../contracts/requirement-02-preset-incremental-build.md`
- 设计基线日期：2026-08-26；实现同步日期：2026-08-27
- 前置能力：需求1递归获得成本与利润图已经实现
- 实现范围：数据快照、默认预设水合、增量求解、拆件回收、CLI、Web API、WebUI、序列化、测试与验收
- 上游模式：应用 `pve` / `pvp` / `pvps` 分别映射 JSON API `pve` / `regular` / `pvp-season`

本文是需求2的实现级设计。需求文档与本文冲突时，以第2节记录的用户确认决定为准；实现前必须同步修订冲突的需求描述。

实现基线提交为 `453a80f`。2026-08-27代码复核确认不存在最低增量支出、最少改动或
`incrementalStrategy` 的有效实现路径；旧字段由服务端显式拒绝。同期补充快照升级行为：刷新时先只读
检查current manifest的schema，schema 1不交给严格schema 2加载器而直接创建新generation并切换
current；旧generation保留。schema 2仍走严格哈希/manifest校验，损坏时刷新失败关闭。

## 2. 已确认产品决定

1. 子弹不属于改装范围。默认预设中的弹匣和枪膛一律视为空；弹药不进入基线树、采购、差异、属性或回收计算。
2. 最终配装继续保持现有约束：同一 item id 最多安装一个实例。默认预设可以包含同一 item id 的多个实例；最终只可保留其中至多一个，其余实例必须作为拆件参与统一回收计算。
3. 删除“最低净增量支出”“最少改动”“性能优先”三策略以及 `incrementalStrategy` 接口，不实现最少改动目标。
4. 增量模式采用与当前计算器一致的产品交互：用户输入成本绝对上限，并使用现有性能属性权重滑块。增量模式中的成本上限严格约束 `net_upgrade_rub`，不是毛采购额。
5. 性能必须严格最大化，不允许当前递归成本求解器的 0.5% 性能让步。只有证明并固定最优性能值后，才能以未定价采购数量、净花费和稳定键作为不损失性能的确定性次级目标。
6. 基线含有全局禁用或本次临时排除物品时，含义是最终方案必须拆除该物品；它本身不使默认预设失效。若该实例又被锁定，则返回可定位路径的 `INFEASIBLE`。
7. 官方 API 默认预设是扁平物品多重集，不提供父节点和插槽路径。服务端通过兼容关系重建完整树；若有多棵合法树，稳定地选择一棵，不向用户额外提示歧义。
8. 拆件默认全部按最高合法商人 `priceRUB` 回收。跳蚤回收实例上限默认 `0`；仅用户设置为正数时才允许最多相应数量的正收益实例走跳蚤。
9. 跳蚤手续费必须扣除。`deductFleaFee=false` 是非法请求。手续费复用需求 1 的情报中心与藏身处管理等级规则。
10. 24小时历史仅在用户设置跳蚤名额大于0并主动求解时按需获取。每批最多3次尝试（首次加2次重试），退避约0.5秒和1.5秒；最终失败的实例回退商人价，并在结果中显示物品、次数和失败原因。
11. CLI 与 WebUI 都必须覆盖完整增量功能，不允许只实现 WebUI。
12. 商人回收不受玩家等级、忠诚等级或任务过滤；取当前模式全部合法卖出报价中的最高正 `priceRUB`。无报价或异常0值按0回收，但结果必须显示异常提醒。
13. 价格刷新只重算当前结构的采购、回收和净花费；不会自动重新求解或改变结构。界面提示用户再次求解才会按新价格优化结构。
14. `net_upgrade_rub` 可以为负数，不截断为0。负数表示预计回收超过新增采购，并以“预计净回收”展示。
15. 多种合法预设树使用确定性规则选择，但不显示额外的歧义提示。

## 3. 上游数据事实与边界

### 3.1 已验证格式

2026-08-26 对官方 `https://json.tarkov.dev/pve/items` 的只读验证得到：

- 武器 `properties.defaultPreset` 是预设 item id；
- 预设 item 的 `types` 包含 `preset`；
- 预设 `properties.baseItem` 指回根枪，并提供预设汇总属性；
- `containsItems` 仅包含 `item`、`count`、`attributes`，当前 `attributes` 为空，不包含父节点或槽位路径；
- PVE 当前有163个枪械默认预设，预设引用均存在；
- 10个默认预设有某个非弹药 mod 的 `count` 为2或3；
- 1个默认预设含弹药，按产品决定过滤。

这些数字只作为设计证据，不得硬编码。实现和测试必须接受其他模式、未来快照或缺失/异常数据。

### 3.2 权威数据

默认预设身份、扁平物品多重集、直接整套报价及模式价格均来自同一个需求1 acquisition generation。兼容性、槽位过滤和属性使用当前已加载的本地物品结构；开始水合前必须验证其模式身份与 acquisition generation 的模式一致。禁止跨模式回退。

### 3.3 不可验证的玩家实例条件

项目不能验证 found-in-raid、耐久、库存和实际挂单资格。`fleaResaleItemLimit > 0` 表示用户确认最多有 N 个拆件实例满足实际出售条件。仍须排除 `noFlea`、市场禁用、无有效价格或净收益不优于商人的实例。

## 4. 目标与非目标

### 4.1 目标

- 仅以当前模式枪械的 API 默认预设作为已拥有基线；
- 从扁平多重集确定性重建合法、带实例路径的基线树；
- 在最终同 item id 单实例约束下严格最大化现有性能分；
- 将新增采购减拆件净回收后的净花费作为硬预算；
- 支持实例/子树锁定、最终物品必选和排除、属性范围及现有兼容性约束；
- 输出最终树、结构差异、采购路线、拆件回收、安装顺序、属性对比和全部成本口径；
- CLI、Web API、WebUI、Markdown和JSON语义一致；
- capability 缺失、模式/快照改变或过期状态必须失败关闭。

### 4.2 非目标

- 弹药、弹匣装弹、枪膛弹药和弹药数量；
- 自定义/current/saved/其他 API 预设基线；
- 最少改动、三策略选择、帕累托方案或权重敏感性；
- 最终树同 item id 多实例；
- 自动读取仓库、耐久、FIR或真实挂单状态；
- 实际出售、挂单或游戏内拖拽自动化；
- 藏身处制作、燃料、时间或利润；
- 移动端或非2560×1440布局验收。

## 5. 实现架构（原实现前差距已闭环）

实现已经保留 `properties.defaultPreset`、preset item和 `containsItems`，并通过下列模块表达带路径的基线
实例、拆件回收和增量预算。`optimizer.py` 已接受 `IncrementalContext`；CLI、Web API和WebUI均已有
增量入口。以下模块清单是当前架构，不再是待实现建议。

新增模块：

```text
src/tarkov_optimizer/
├── preset_models.py          # 基线实例、边、路径、诊断、差异和序列化模型
├── preset_hydration.py       # 多重集展开、弹药过滤、确定性兼容树重建与验证
├── incremental_recovery.py   # 商人/跳蚤回收报价、质量门槛、重试和冻结报价集
└── incremental_build.py      # 增量模型扩展、差异、操作顺序、成本结果编排
```

现有模块职责修改：

```text
acquisition_snapshot.py  扩展同 generation 的预设、回收和扫描时间字段
acquisition_models.py    增加增量报价集身份或共用基础快照身份值对象
optimizer.py             接收可选 IncrementalContext，构造净预算和严格分层求解
tree.py                  为最终树生成与基线一致的实例路径
alternatives.py          手动替代后触发增量差异与冻结成本重算
web_service.py           编排预设预览、准备任务、求解、重算；不承载领域算法
webui.py                 新增预设和准备任务路由
cli.py                   增量交互、锁定、回收设置和终端进度
rendering.py             Markdown/终端增量章节
serialization.py         保持结构化JSON，不重复计算领域结果
web_assets/*             模式、预览、锁定、进度、差异、成本和双语UI
```

领域对象使用 frozen dataclass、枚举和只读 tuple。金额使用整数 RUB；均值和手续费中间值沿用需求1的 `Decimal`/明确舍入规则。HTTP边界转换 camelCase，内部保持 snake_case。

## 6. 快照与数据迁移

### 6.1 acquisition snapshot schema v2

将 `SNAPSHOT_SCHEMA_VERSION` 从1升到2。保留已有字段，并为 item 增加：

- `containsItems`：仅为 preset 保存 `item`、整数 `count` 和必要属性；
- `properties`：仅保存武器的 `propertiesType/defaultPreset`，以及预设的 `propertiesType/baseItem/default/ergonomics/recoilVertical/recoilHorizontal/moa`；
- `lastScan`：`latest_market` 的快照时间，缺失时可退到 item `updated`，但响应必须标记时间来源；
- 回收资格所需的 `basePrice`、`minLevelForFlea`、`types`、`sellToTrader` 已在v1中；
- 市场级 `enabled`、`foundInRaidRequired` 若上游存在独立资源，则作为 generation 的 `fleaMarket` 小对象保存。若当前JSON资源不提供，明确返回 `unknown`，不能擅自当作可验证。

`_trim_record` 不直接保留任意完整 `properties`；使用专用的结构化裁剪函数，避免快照膨胀和无关字段进入内容哈希。

### 6.2 v1兼容与能力

- v1快照继续可用于需求1；
- capability只表示后端代码能力：新版后端即使只有v1/缺失快照也始终声明 `incrementalBuild=1`；
- v1、缺失、模式不匹配等数据问题通过 `incrementalBuildState.available=false` 和结构化 `reason`
  表达，预设入口显示“刷新成本数据以启用默认预设增量改装”；只有旧代码才缺少capability；
- 显式刷新写v2 generation，不原地修改旧generation；
- `contentId`和`generationId`继续覆盖数值内容，模式、价格、预设和回收必须同代；
- 不迁移或删除旧generation。

### 6.3 本地物品数据

`data_update.py` 继续只把枪和可达mod写入 `items/`，但必须验证每个预设所引用的非弹药物品都存在于本地兼容图。缺失项作为带 item id 的预设诊断；不得临时跨模式下载或按0属性继续。

新增 `config/item_data_state.json`，至少记录 schemaVersion、gameMode、源endpoint、updatedAt、
itemCount和 `itemDataContentId`。内容身份对会影响水合、路径、兼容与属性的规范化字段计算SHA-256：

```text
item id/types/category ids/conflictingItems/conflictingCategories/conflictingSlotIds
ergonomics/recoil/weight等求解属性
properties.slots按slot index保留id/required及allowed/excluded item/category ids
```

名称、图片、描述和本地化不得进入哈希。规范化对象按key和数组稳定排序；slot index及slot原始顺序
属于结构身份，不能被排序抹掉。`data_update.py` 在staging中先计算清单，再替换 `items/`，最后原子
替换清单；若内容替换后清单写入失败，运行时重算哈希与旧清单不一致，增量功能安全关闭并要求刷新，
不得声称旧内容仍完整可用。

增量预览要求清单mode与当前应用mode相同，且加载后重算的content id与清单一致；缺失的旧安装、
mode不一致或哈希不一致时返回 `incremental_item_data_refresh_required`。普通完整优化保持现有兼容
行为，不因旧安装缺少清单而被整体禁用。不得用 `projects/legacy/docs/generated/` 充当运行时身份来源。

另从acquisition snapshot规范化计算 `presetContentId`，输入包括root的defaultPreset指针、preset id、
baseItem以及过滤弹药前的完整 `(item id,count)` 多重集；价格、名称和扫描时间不进入该哈希。
身份显式拆为两层，禁止混用：

```text
StructuralBaselineIdentity = mode/rootId/presetId/presetContentId/itemDataContentId
PricingBaselineIdentity    = StructuralBaselineIdentity + acquisition generationId/contentId
```

前者标识水合树、instancePath和锁定；后者标识采购/回收价格证据及quote set。纯价格generation变化
且两个结构content id相同，只改变PricingBaselineIdentity。

## 7. 默认预设水合

### 7.1 输入验证

请求提供 `rootId`、`baseline.type=default_preset`、`baseline.presetId`、模式、expected acquisition
generation、`expectedItemDataContentId` 和 `expectedPresetContentId`。服务端验证：

1. root是当前本地枪械；
2. 当前generation中该枪有 `defaultPreset`；
3. 请求presetId与API默认值完全一致；
4. preset存在、类型含`preset`、`properties.baseItem`等于root；
5. `containsItems`存在，count是正整数，且恰有一个根枪实例；
6. 所有非弹药item存在于本地兼容图；
7. 模式、generation和语言边界一致。
8. 本地结构内容、预设内容与请求期望身份完全一致。

`current_tree`、`saved_tree`、`api_preset`、`baseline.tree`、非默认presetId及旧 `incrementalStrategy` 均显式返回400结构化错误，不静默忽略。

### 7.2 多重集展开与弹药过滤

- 将每条 `containsItems(item,count)` 展开为 count 个 `PresetInstance`；
- 同item实例按 `item_id` 后的稳定 ordinal `0..count-1` 区分；
- 在展开前识别 `types` 含 `ammo` 的记录并完全过滤；
- 不从弹匣容量推断或补充任何弹药；
- 根枪实例不参加拆件出售，且在最终模型中固定存在。

### 7.3 确定性树重建

重建是一个只针对小型预设多重集的约束搜索，不复用最终求解器的单实例 `x_item`：

- 根枪实例为唯一根；
- 每个非根实例恰有一条父边；
- 父实例的每个可建模槽位至多安装一个子实例；
- 子item必须通过该槽位的 allowed/excluded item/category过滤；
- 必选槽位在父实例存在时必须满足；
- `conflictingItems`、`conflictingCategories`、`conflictingSlotIds` 生效；
- 禁止循环、孤儿和实例重复使用；
- 同item不同ordinal是不同基线实例，因此允许同时安装。

候选父边按 `(parent_depth_hint, parent_item_id, parent_ordinal, slot_index, slot_id, child_item_id, child_ordinal)` 排序。搜索使用稳定变量和值顺序，找到第一棵完整合法树后停止。多解不产生用户提示；测试必须证明相同输入始终得到相同树。

若无完整合法树，返回 `preset_hydration_invalid` 及缺失item、无候选父边、必选槽位、冲突或孤儿实例诊断。不得丢弃非弹药实例后继续。

### 7.4 稳定实例路径

每个节点返回不依赖语言的 `instancePath`。根格式：

```text
root:<root-item-id>
```

子路径在父路径后追加经过百分号编码的段：

```text
<slot-index>:<slot-id>:<child-item-id>:<ordinal>
```

完整示例仅为结构说明：

```text
root:gun-id/2:mod_stock:stock-id:0/0:mod_stock_000:pad-id:0
```

前端把路径当作服务端返回的opaque key，不自行拼接。路径生成、解析和转义集中在 `preset_models.py`。
语言切换不会改变路径；相同 `StructuralBaselineIdentity` 保持稳定。路径只能在匹配其
StructuralBaselineIdentity时使用；价格身份变化不自行使路径失效。

## 8. 基线验证、排除与锁定

水合树完成后执行第二层业务验证：

- 基线结构本身必须合法；
- 全局disabled及请求 `excludedItemIds` 不使基线失效，而生成 `must_remove` 实例集合；
- root隐式保留且UI不可解锁；
- `lockedPaths` 必须精确存在于当前基线；
- 锁定单节点表示该实例及完整祖先安装边必须保留；
- 锁定子树表示节点、全部后代及其安装边必须保留；
- 同item多个基线实例可分别锁定，但最终同item只能一个；锁定两个重复实例返回 `duplicate_locked_instances`；
- 锁定与must_remove、必选/排除、兼容或属性硬约束冲突时返回 `INFEASIBLE`，诊断列出路径、item和冲突来源；
- 锁定永不写入 `disabled_items.json`，只属于本次请求/当前页面会话。

WebUI在会话内按 `(mode,rootId,presetId,itemDataContentId,presetContentId)` 保存锁定路径；结构身份任一
变化即清空锁定并提示。纯价格generation变化可保留锁定，但重新求解前必须重新准备价格报价。
CLI只在当前一次求解流程中保存。

## 9. 增量成本和回收报价

### 9.1 实例复用语义

基线是已拥有的物品多重集，最终树每个item id至多一个。对基线某item id有 `c` 个实例：

- 最终未选择该item：拆除并回收 `c` 个；
- 最终选择该item：复用恰好1个基线实例，拆除并回收 `c-1` 个；
- 若最终路径改变，仍可把一个已有实例分类为 `moved`，不产生新增采购；
- 只有最终选择且基线数量为0的item才进入新增采购。

因此采购清单依据多重集增量，而不是简单依据“added路径”；路径改变不等于必须重买。

### 9.2 商人回收

对每个可拆基线实例解析同generation item `sellToTrader`/标准化 `sellFor` 中最高正 `priceRUB`。确定性平局按 trader id、原币种和原价排序。无报价、非数值、负数或最高值为0时使用0，并记录：

```json
{"code":"zero_trader_recovery","itemId":"...","instancePath":"..."}
```

商人回收不读取玩家等级、忠诚等级或任务。

### 9.3 跳蚤资格与价格口径

`fleaResaleItemLimit` 默认0。为正时仅考虑：非`noFlea`、市场未明确禁用、存在可用价格、可计算手续费，且跳蚤净回收严格大于商人回收的实例。

请求边界为 `0 <= N <= 非root基线可拆实例总数`，只接受JSON整数且拒绝bool、负数、小数、字符串
和超限值。必须在创建准备任务或发出历史请求前完成校验。

`robust_24h_mean` 使用请求开始时冻结的UTC `asOf`，完整可重算流水线为：

1. 将上游epoch毫秒或可解析ISO时间统一为UTC epoch毫秒；无法解析的点丢弃并计入诊断；
2. 保留闭区间 `[asOf-24h, asOf]` 内、有限且严格正价格的样本；未来样本丢弃；
3. 按 `(timestamp, price, originalIndex)` 稳定排序后再进入现有依赖邻接顺序的深度确认/MAD流程；
4. 深度覆盖率分母是第2步样本数，分子是原始 `offerCount` 字段存在且为有限非负数的样本数；
   历史标准化必须保留 `offerCountPresent`，不能把“缺失”与数值0混为一谈；
5. MAD及深度确认严格使用以下布尔语义：

```text
priceOutlier = modifiedZ > 3.5                                      if MAD > 0
             = abs(price-medianPrice) > max(medianPrice*0.25, 1)    if MAD == 0
thinDepth = medianPositiveOfferCount > 0
            and offerCount < medianPositiveOfferCount*0.70
candidateOutlier = sampleCount >= 5 and priceOutlier and thinDepth
removePoint = candidateOutlier
              and previous point is not candidateOutlier
              and next point is not candidateOutlier
```

   即价格偏离且深度薄才成为离群候选；相邻多个候选视为可能的新价格区间而保留；MAD=0绝不除以0；
6. 剔除比例分母是第2步样本数，分子是该集合未进入最终保留集的数量；
7. 最终至少8个保留样本、最新保留样本距asOf不超过4小时、剔除比例不高于30%、深度覆盖率
   不低于70%才是high；任一门槛失败回退商人并逐项给原因；
8. 对最终保留价格用 `Decimal` 算术平均，按需求1 `ROUND_HALF_UP` 舍入为整数RUB。

`latest_market` 使用当前generation的 `lastLowPrice`，回显 `lastScan`；若只存在 `updated`，回显该值并标记 `timestampSource=updated_fallback`。文案只能称“最近一次市场扫描价”。

### 9.4 手续费和情报中心

每个候选实例数量固定1、`requireAll=false`，调用需求1版本化手续费函数：

- 情报中心可选无、1、2、3 级，默认无。选择 1 至 3 级后，旁边显示藏身处管理等级（0 至 51 级，默认 0），切回无时隐藏并跳过提交。仅 3 级提供跳蚤手续费减免，减免比例为 `30% × (1 + min(管理等级, 50) × 1%)`，50 和 51 级均为 45%。
- 缺少合法basePrice或手续费计算失败：回退商人并显示原因；
- 请求必须回显设置、公式版本和来源；
- `deductFleaFee`只接受true或省略，false返回 `flea_fee_required`。

### 9.5 历史重试与冻结报价集

只有 `limit>0 && basis=robust_24h_mean` 时获取历史。候选item id先去重并批量请求；不得下载全市场历史。

- 一批最多3次尝试；
- 第1次失败后约0.5秒、第2次失败后约1.5秒再试；
- 测试注入clock/sleeper，不真实等待；
- 单批成功后对所有返回item独立做质量判断；
- 最终失败的每个item生成 `history_retry_exhausted`，包括attempts=3和脱敏错误分类；
- 错误不得包含URL query、令牌、堆栈或本地敏感路径；
- 回退不占用跳蚤名额。

准备阶段生成不可变 `RecoveryQuoteSet`，绑定：`quoteSetId`、完整 `PricingBaselineIdentity`、priceBasis、limit、
intelligenceCenterLevel、hideoutManagementLevel、createdAt、每个实例报价和失败原因。Web求解必须引用同一报价集；CLI在当前
进程直接传同一对象。mode、generation、itemDataContentId、presetContentId或设置任一不一致即拒绝。

## 10. 求解模型

### 10.1 最终结构约束

复用现有 `x_item` 和 `y_parent_slot_child`：

- root固定选中；
- 最终同item id最多一条incoming，保持现有限制；
- 兼容、必选槽、最终属性、必选/排除、弹匣/瞄具/消音器等现有硬约束不变；
- `conflictingItems` 和 `conflictingCategories` 继续使用规范化双向 `x` 冲突；
- 新增枪械最终树的 `conflictingSlotIds` 约束：对每个声明冲突槽位id的候选item `i`，以及模型中
  每一条目标slot id相同的占用安装边 `y_e`（包括异常情况下item自己的incoming边），加入
  `x_i + y_e <= 1`。slot id在整棵
  已组装枪械树范围匹配，不限制为同一直接父件；声明是单向数据也足以生效，无需等待反向声明；
  若上游异常地使item自己的incoming slot命中声明，则该安装本身不可行并在诊断中暴露；
- 水合和最终求解必须复用同一个 `conflicting_slot_ids()` 规范化helper，禁止两套语义漂移；
- must_remove item加入 `x_item=0`，除非同请求冲突并返回诊断；
- 锁定路径转为对应最终 `y_parent_slot_child=1` 和 `x_item=1`；
- 对重复基线实例，最多一个实例能映射到最终 `x_item=1`。

### 10.2 基线实例复用变量

对每个非root基线实例 `i` 建立：

```text
reuse_i ∈ {0,1}
removed_i = 1 - reuse_i
```

对每个基线item id的实例集合 `I(item)`：

```text
sum(reuse_i for i in I(item)) = x_item
```

如果最终不选，全部拆除；最终选择时恰复用一个。锁定实例强制 `reuse_i=1` 并强制其路径边；稳定次级目标优先复用实例路径键最小者，但不影响性能或净花费。

### 10.3 新增采购

仅对基线count为0的可达item建立需求1 procurement plan变量，并令其选择和 `x_item` 相等。共享商人限购、易货容量、未知叶子及generation语义继续复用需求1。root和任何已有基线item不采购。

### 10.4 回收和跳蚤名额

每个实例先具有商人回收 `trader_i`。符合跳蚤条件的实例建立：

```text
flea_recovery_i <= removed_i
sum(flea_recovery_i) <= fleaResaleItemLimit
advantage_i = flea_net_i - trader_i > 0
```

业务目标固定后，跳蚤实例的确定性优先级严格为：`advantage`降序、`flea_net`降序、安装路径升序、
item id升序、ordinal升序。不得为了用满名额选择零/负增益实例。总净花费相同时，按该顺序逐项
优先令 `flea_recovery_i=1` 并固定，保证需求规定的平局行为。

表达式：

```text
incremental_purchase_rub = 新增采购plan已知成本之和
removed_trader_baseline_rub = sum(trader_i * removed_i)
flea_advantage_rub       = sum(advantage_i * flea_recovery_i)
removed_recovery_net_rub = removed_trader_baseline_rub + flea_advantage_rub
net_upgrade_rub          = incremental_purchase_rub - removed_recovery_net_rub
```

上式的 `removed_trader_baseline_rub` 是模型内部“假设全部卖商人”的反事实基准，不是对外实际商人
回收汇总。响应中的实际路线金额必须按下式独立可加：

```text
removed_trader_recovery_rub    = sum(trader_i * (removed_i - flea_recovery_i))
removed_flea_recovery_gross_rub = sum(flea_gross_i * flea_recovery_i)
removed_flea_fee_rub            = sum(flea_fee_i * flea_recovery_i)
removed_recovery_net_rub        = removed_trader_recovery_rub
                                + removed_flea_recovery_gross_rub
                                - removed_flea_fee_rub
```

可额外返回 `removed_trader_baseline_rub` 与 `flea_advantage_rub` 作为模型证据，两者必须清楚标记为
反事实基准/增益，不能与实际路线汇总再次相加。

若允许未定价采购，预算含义为“已知净花费上限”，并返回未知数量/风险；禁用时无完整采购路线的item不得选择。回收未知不属于采购未知，统一按0并警告。

### 10.5 净预算

增量模式复用请求字段 `budgetMaxRUB`，但 capability v1 下语义明确为：

```text
net_upgrade_rub <= budgetMaxRUB
```

输入仍是0至现有 `MAX_BUDGET_RUB` 的整数或空值。`net_upgrade_rub`允许负数。响应 `constraints.budget.price_policy=incremental_purchase_minus_removed_recovery`、`include_root=false`，并回显跳蚤口径、名额和generation。

### 10.6 严格分层求解

增量模式不得调用现有带0.5% tolerance的 `solve_staged_procurement()`。新增严格求解流程，共享总 `options.time_limit`：

1. `Maximize(score_expression)`；
2. 只有第一阶段状态为OPTIMAL，加入 `score_expression == proven_best_score`；绝不使用容差；
3. 在性能完全相同下 `Minimize(unknown_purchase_count)`；证明后固定；
4. 在前两项完全相同下 `Minimize(net_upgrade_rub)`；证明后固定；
5. 按第10.4节精确顺序固定跳蚤选择；
6. 对最终 `x_item`、`y_parent_slot_child`、采购路线、复用实例组成完整规范化布尔向量，完成无碰撞
   的确定性字典序固定。

若任一阶段只得到FEASIBLE，返回当前合法方案和 `optimality=not_proven`，不得声称严格全局最优，
也不得用后续目标牺牲已有性能。

确定性向量按字段键字典序排列并以“优先0，另有规定时优先1”定义。实现按最多50个变量分块：块内
使用不超过 `2^49` 的二进制位权得到无碰撞前缀整数，求最优并固定该块值，再处理下一块。这样每个
早期bit支配块内全部晚期bit且不溢出CP-SAT int64；块间逐块固定实现完整字典序，不使用可能等和
碰撞的rank求和。跳蚤变量先按第10.4节以优先1向量处理，其后依次固定final edge、final item、
procurement plan和reuse instance。多worker及重复运行必须得到相同结构、路线、名额和实例选择。

## 11. 差异、采购、回收与操作顺序

### 11.1 实例匹配

求解后在领域层匹配基线与最终树：

1. 相同完整安装路径且item相同，分类 `kept`；
2. 同一父路径/槽位的不同item配对为 `replaced`；
3. 只有该item在基线中恰有一个实例时，剩余最终节点与该唯一基线节点可匹配为 `moved`；
4. 对基线重复item，若没有精确路径保留，不声称某个物理ordinal被移动：结构差异仍按旧路径
   `removed` 和新路径 `added` 表达，另在 `inventoryReuse` 中记录复用数量1、
   `identityInferred=true`，并按稳定路径选择仅用于内部计价的代表实例；
5. 未匹配基线为 `removed`；
6. 未匹配最终为 `added`。

分类用于解释，采购/回收仍以第9.1节多重集复用为权威，避免结构上的added被错误重买。重复item
的回收记录标记 `identityInferred=true`，不向用户断言具体物理实例。父件变化导致后代失效时，
每个后代都有独立差异项和 `causedByAncestorPath`。

### 11.2 基线属性权威来源

`baselineStats` 必须使用与final tree完全相同的 `calculate_build_stats()`，从过滤弹药后的水合树
重新计算；这是属性对比和约束解释的权威值。API preset的 ergonomics/recoilVertical/
recoilHorizontal只作为 `apiPresetStats` 证据展示，不参与求解。比较前人体工学按0.01、后坐力按
整数 `ROUND_HALF_UP` 规范化；规范化后不同才记录
`preset_stat_mismatch` 信息诊断，列出字段和差值，但不使已合法水合的基线失效；空弹匣/枪膛语义
可能是合理差异来源。测试必须分别验证一致和不一致fixture。

### 11.3 操作顺序

生成拓扑化装配说明：

1. 最深层开始拆除阻挡变化的后代；
2. 拆除/替换父件；
3. 安装新增或移动的父件；
4. 从浅到深安装新子树；
5. 回收操作单独列在装配之后，不模拟游戏拖拽。

每一步含序号、动作、item、源/目标路径和原因。

### 11.4 成本字段

结果必须区分：

- `incremental_purchase_rub`；
- `replacement_total_rub`：按需求1重购最终整枪树，包括根枪，独立参考，不进入预算；
- `removed_trader_recovery_rub`：仅实际采用商人路线的实例；
- `removed_flea_recovery_gross_rub`；
- `removed_flea_fee_rub`；
- `removed_recovery_net_rub`；
- `removed_trader_baseline_rub` 和 `flea_advantage_rub`：仅作为反事实商人基准与跳蚤增益证据；
- `net_upgrade_rub`；
- 未定价新增数量、已知成本口径和0回收异常数量。

默认预设整套直接获取路线使用preset item数量1查询需求1；查不到时显示API未提供，不用逐件重购伪装。默认预设初始价格只显示，不进入增量成本。

## 12. 请求与响应契约

### 12.1 capability

```json
{"optimizerCapabilities":{"incrementalBuild":1}}
```

后端代码支持时始终声明capability；当前模式是否已有v2 acquisition snapshot由
`incrementalBuildState.available`单独返回。前端必须同时检查代码能力和数据状态，不能因为缺少数据
而把新版后端误判为旧版，也不能因为有capability就忽略刷新要求。

### 12.2 预设预览

新增 `POST /api/incremental/preset`，请求包含rootId、mode、expectedGenerationId、
expectedItemDataContentId和需求1 acquisition设置。响应分别包含StructuralBaselineIdentity和
PricingBaselineIdentity（含服务端计算的presetContentId）、水合树、属性、诊断、整套直接获取路线、
逐件重购参考值、可锁路径和快照身份。

### 12.3 回收准备任务

新增：

- `POST /api/incremental/recovery/prepare`：显式启动按需历史准备；
- `GET /api/incremental/recovery/status?jobId=...`：返回阶段、完成数、总数、重试事件和完成后的quoteSetId。

`limit=0`时无需网络任务，服务端同步生成商人报价集。`latest_market`也可同步生成，但仍返回同样quoteSet契约。任务按mode/generation隔离；切模式取消UI轮询，服务端结果自然过期。

相同完整身份和回收设置的重复prepare请求在15分钟job TTL内，仅当job仍running，或completed job
的quote set仍存在且有效时才复用；若quote set已过期或被LRU逐出，必须新建job，不能返回悬空id。
这可避免双重下载；失败终态保留15分钟供UI读取。quote set自完成起30分钟有效且最多保留32个，按LRU惰性
清理；过期返回410 `recovery_quote_set_expired`。job与quote set都不持久化到磁盘，服务重启后旧id
失效。status终态统一为 `complete/failed/expired`，failed含结构化安全错误，不返回异常堆栈。

### 12.4 求解请求

```json
{
  "rootId": "gun-id",
  "buildMode": "incremental",
  "baseline": {"type": "default_preset", "presetId": "preset-id"},
  "expectedItemDataContentId": "item-data-sha256",
  "expectedPresetContentId": "preset-sha256",
  "expectedGenerationId": "generation-id",
  "budgetMaxRUB": 120000,
  "recoilWeightMode": "direct",
  "recoilWeight": "3",
  "lockedPaths": ["opaque-instance-path"],
  "lockedSubtreePaths": [],
  "removedPartRecovery": {
    "traderPolicy": "highest_rub",
    "fleaResaleItemLimit": 0,
    "fleaPriceBasis": "robust_24h_mean",
    "deductFleaFee": true,
    "intelligenceCenterLevel": 0,
    "hideoutManagementLevel": 0,
    "quoteSetId": "quote-set-id"
  }
}
```

普通完整优化默认 `buildMode=full`，继续保留现有行为和预算语义。增量字段出现在full模式或自定义基线字段出现时显式拒绝，防止误以为已生效。

### 12.5 响应

响应回显 `buildMode`、StructuralBaselineIdentity、PricingBaselineIdentity、锁定、排除、净预算、
权重、回收设置和generation，并至少包含：

```text
baselineTree / finalTree / presetAcquisition / changes / workInstructions
shoppingList / removedPartRecovery / incrementalCosts / replacementTotal
baselineStats / finalStats / statDelta / warnings / constraints / optimality
```

每个回收实例返回商人价、候选跳蚤毛价、手续费、采用来源、净值、名额是否使用和未采用/回退原因。0回收与重试耗尽同时进入顶层warnings和逐件记录。

## 13. 价格刷新、替代项、预览和保存

- 求解结果冻结baseline tree、acquisition generation、采购plan和RecoveryQuoteSet必要证据；
- 手动选择同属性替代项后，`/api/result/preview` 重新执行实例匹配、采购校验、回收名额分配、净预算和属性校验；
- 若替代项导致净预算超限，沿用当前WebUI行为：允许临时显示和保存，但突出超预算；保存结果必须包含违规状态，不能伪称满足原求解约束；
- 显式“刷新价格”获得新generation和新RecoveryQuoteSet；只有 `itemDataContentId` 与
  `presetContentId` 均未变化时才可对当前固定结构重算金额；
- 结构身份相同时，服务端仍要用新水合结果逐条重新验证旧instancePath后才复用锁定；随后把锁定
  绑定到相同StructuralBaselineIdentity，并把新采购/回收证据绑定到新的PricingBaselineIdentity；
- 若当前模式default preset、preset内容或本地item-data内容身份变化，清空锁定和旧quote set，停止
  自动重算并提示重新预览/重新求解，避免把旧基线冒充当前默认预设；
- 保存不联网，只使用已冻结且已校验的数据；
- CLI求解后立即写文件，WebUI仍仅在用户点击保存时写文件。

## 14. CLI设计

现有枪械选择后新增构建模式选择，默认仍为完整优化：

1. `完整优化` / `默认预设增量改装`；
2. 选择增量时检查v2快照，缺失/过期按需求1规则要求显式刷新或确认；
3. 显示默认预设整套获取信息和缩进树；
4. 以编号选择锁定节点或锁定子树，支持清空和复核；
5. 输入净花费上限，继续使用现有后坐力权重、属性、必选和排除交互；
6. 输入跳蚤回收实例上限，默认0；大于0时选择价格口径并显示FIR/耐久责任提示；
7. robust模式显示按需历史进度和重试，不抢占前台窗口、不启动浏览器；
8. 显示求解状态、差异、操作顺序、采购、回收、成本和属性；
9. Markdown/JSON保存完整结构化结果。

CLI新增输入必须可通过依赖注入测试，不直接把网络/睡眠写进交互函数。

## 15. WebUI设计

唯一验收视口为Windows `2560×1440`。沿用现有视觉系统，不新建独立页面：

- 优化器设置区顶部增加“完整优化 / 默认预设增量”分段控制；默认完整优化；
- 增量模式显示默认预设卡：名称、图、整套直接获取、数据时间和不可用原因；
- 中部提供基线树，节点有“锁定此项/锁定子树”，重复item以路径实例区分；root显示固定；
- 成本输入标签改为“净花费上限”，旁边解释可被拆件回收抵扣且可能为负；
- 保留现有性能权重滑块与最终属性约束，不显示策略选择；
- 高级选项显示跳蚤实例上限，默认0；使用跳蚤回售时按所选价格口径、情报中心和藏身处管理等级计费；
- 点击求解后先显示历史准备进度，再进入求解；失败回退在结果顶部和逐件行显示；
- 结果区基线/最终树并排，使用文字+图标+颜色表达保留/拆除/替换/新增/移动；
- 固定摘要显示新增采购、商人回收、跳蚤毛价、手续费、净回收、净花费、整枪重购和属性差；
- 负净花费显示“预计净回收”，不使用负号含糊展示；
- capability缺失或snapshot v1时禁用增量控件并说明刷新/重启；
- 模式切换重新载入预设和价格；语言切换只改名称，不改路径和选择。

所有新增可交互控件具备label、键盘焦点、可见focus、ARIA状态和不依赖颜色的文本；准备进度使用 `aria-live=polite`，错误摘要可聚焦。

## 16. 错误码与诊断

至少定义：

```text
incremental_capability_required
incremental_snapshot_v2_required
incremental_item_data_refresh_required
default_preset_missing
default_preset_reference_missing
default_preset_mismatch
preset_hydration_invalid
preset_item_missing
preset_mode_mismatch
locked_path_not_found
duplicate_locked_instances
locked_excluded_conflict
recovery_quote_set_required
recovery_quote_set_mismatch
recovery_quote_set_expired
flea_fee_required
history_retry_exhausted
zero_trader_recovery
incremental_budget_infeasible
snapshot_generation_changed
```

HTTP边界使用400参数错误、409身份/代际冲突、410已过期临时资源、428需要刷新/过期确认、422可
表达但不可行的预设/锁定约束、500仅内部异常。`incremental_item_data_refresh_required` 使用428并
回显expected/actual mode和content id。CP-SAT `INFEASIBLE`仍是成功HTTP响应内的业务状态，并含路径诊断。

## 17. 测试设计

### 17.1 单元测试

- 扁平预设展开、count、ordinal、弹药过滤和空弹匣/枪膛；
- 唯一树、多棵树确定性选择、无解、孤儿、缺失项、必选槽和冲突；
- 路径转义、语言稳定、重复实例路径；
- 排除表示must_remove、单节点/子树锁定、重复实例多锁冲突；
- 商人最高RUB、0回收异常、平局稳定；
- robust 24h的乱序/ISO与epoch/闭区间边界/未来点/8样本/4小时/30%/70%分母、缺失与0深度、
  MAD=0、邻接确认、Decimal均值和ROUND_HALF_UP；
- latest价格与时间来源；
- 手续费及Intel3开关；
- 3次尝试、0.5/1.5退避、最终回退和脱敏错误；
- 多重集复用、重复拆件、唯一实例moved不采购、重复实例不伪称moved、inventoryReuse、差异和祖先原因；
- baselineStats重算、apiPresetStats一致/不一致及空弹匣/枪膛；
- 负净花费不截断。

### 17.2 求解器测试

- 同一final item id仍最多一个，基线重复实例全部正确复用/拆除；
- `net_upgrade_rub <= budgetMaxRUB` 独立手算验证；
- 商人和跳蚤回收在同一模型中改变可行方案；
- 单个跳蚤实例及商人+跳蚤混合实例的聚合字段独立手算，证明实际商人汇总不含跳蚤实例、无双计；
- 跳蚤最多N个且只选正增益，实例计数和平局确定性；
- N的负数、bool、小数、字符串、超基线实例上界在任何历史请求前拒绝；
- advantage、净回收、路径、item id、ordinal的精确名额平局顺序；
- 排除、锁定、必选、属性和兼容性硬约束优先；
- 最终枪械树 `conflictingSlotIds` 的全树slot-id约束及单向声明；
- 严格性能最优：构造0.1%性能差但更便宜方案，必须选择性能更高者；
- 第一阶段未证明时返回FEASIBLE/not_proven且不做性能让步；
- 未定价允许/禁止及已知净预算语义；
- 共享采购容量和新增item才采购。
- 对同一fixture使用workers=1/8多次求解，最终x/y、采购、名额、复用和输出顺序完全相同。

### 17.3 API与集成测试

- snapshot v1需求1可用、新版capability仍声明但state unavailable；旧代码才缺capability；v2 state正确；
- default/current/custom/其他preset拒绝矩阵；
- preset预览、准备任务轮询/幂等/TTL/LRU、quoteSet身份和模式/generation失效；
- itemDataContentId/presetContentId变化清锁并使quoteSet失效；纯价格generation变化且结构身份相同才可重算；
- 请求/响应回显全部有效约束；
- limit=0不调用历史；robust只请求候选基线item；
- preset整套直接路线存在/不存在；不存在时逐件成本不得伪装为直接路线；
- preview/save/替代项/价格刷新不静默改变结构；
- 中英文文案键完整；
- CLI完整happy path、锁定、重试回退、INFEASIBLE和保存。

### 17.4 真实浏览器验收

使用全新启动的WebUI进程和 `2560×1440`：

1. 验证普通完整优化默认行为未变；
2. 载入真实脱敏默认预设fixture并锁定节点/子树；
3. 排除基线配件后确认被拆除；
4. limit=0确认无历史请求；
5. limit>0观察进度、重试、商人回退和FIR提示；
6. 验证严格性能、净预算、负净花费和重复拆件展示；
7. 手动替代与价格刷新只重算不自动求解；
8. 模式/语言切换、capability缺失和v1快照失败关闭；
9. 键盘完成模式切换、树锁定、求解和结果展开；
10. 检查浏览器console和网络响应无错误。

## 18. 实施顺序

1. 修订需求2文档和fixture，扩展snapshot v2及模式身份；
2. 实现preset_models/preset_hydration及单元测试；
3. 实现商人/跳蚤回收报价、质量门槛、重试和冻结quote set；
4. 扩展求解器的基线复用、净预算、锁定和严格分层求解；
5. 实现差异、操作顺序、成本响应、预览/保存/替代重算；
6. 实现Web API准备任务及capability；
7. 完整实现CLI；
8. 实现WebUI和中英文文案；
9. 更新README/architecture/algorithm/维护索引；
10. 运行focused tests、全量pytest、mypy、ruff和全新服务器浏览器验收；
11. 仅在全部验收通过后清理测试缓存、临时fixture、日志、中间产物和确认无用的遗留文件，复核
    项目树与文档索引；
12. 保留用户既存无关改动，按路径选择性暂存需求2变更，审查staged diff，创建单一需求2 Git提交，
    记录commit hash，并确认没有遗漏的需求2未提交改动。

每阶段保持普通完整优化测试通过。不得先打开前端入口再补后端capability或静默忽略字段。

## 19. 验收门槛

完成声明必须同时满足：

- 需求2修订后的Acceptance Matrix逐项有自动化或浏览器证据；
- 独立手算fixture验证采购、每个拆件回收、手续费、名额和净花费；
- 严格性能测试证明没有0.5%让步；
- 基线重复实例与final单实例限制同时成立；
- CLI和WebUI完整功能一致；
- capability、模式、generation、过期和旧后端全部失败关闭；
- `uv run pytest`、`uv run mypy src`、`uv run ruff check .`通过；
- 全新WebUI进程的2560×1440真实浏览器流程通过；
- 验收通过后有清理清单，确认测试缓存、临时fixture、日志、中间产物和确认无用文件已移除，项目树
  与文档索引已整理；
- Git diff和项目树复核证明无无关改动、缓存、临时fixture、日志或生成垃圾；
- `acceptance-gate`报告为PASS；
- 保留用户既存无关改动，选择性暂存后审查staged diff，创建单一需求2 Git提交并回显commit hash；
- 提交后确认不存在遗漏的需求2未提交变更；若工作树仍脏，只能是已识别且未纳入的用户无关改动；
- 以上全部成立后才可称为实现完成。
