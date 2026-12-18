# M2 Catalog / Economy 最小字段基线

状态：M2-00 implementation baseline 3。对应 golden：`golden/m2-catalog-economy-minimal.json`、`golden/m2-economy-typed-routes.json` 与 `golden/m2-sale-evidence.json`。

本文只固定 M2 建立 schema 和 normalizer 所需的最小公共字段，不复制任何旧版内部对象形状。上游适配器可以读取更多字段，但只有经过版本化 normalizer 的字段能进入共享数据库。

## 通用规则

- 稳定 ID 必须是去除首尾空白后仍非空的字符串；数据库按原始大小写保存，比较 item/mode/revision identity 时精确匹配。
- JSON 数值不能是布尔值、浮点数、`NaN` 或 Infinity。金额、数量、尺寸和等级进入领域前必须已经是整数。
- RUB 金额使用 64 位有符号整数范围 `0..9_223_372_036_854_775_807`；`0` 只表示来源明确提供的零金额，缺失必须是 `null` 加稳定原因，不能用零代替。
- 用户请求 quantity 范围固定为 `1..10_000`。批次、配方输出量、槽位数量和 stack size 范围为 `1..2_147_483_647`。
- `mode` 只允许 `pve`、`pvp`、`pvps`。任意未知值整份 staging 失败。
- locale 只影响展示投影，不进入数值 content identity；item ID、关系、金额和稳定排序不能随 locale 改变。

## Catalog 最小字段

每个 item 必须提供：

- `itemId`：本 revision 内唯一；
- `width`、`height`、`stackMaxSize`：正整数；
- `texts`：至少一个 locale；每个 locale 必须有非空 `name`，`shortName` 可缺失；
- `aliases`：可为空；规范化后重复值去重，但多个 item 可以共享同一 alias，查询必须返回歧义集合；
- `slots`：可为空；每个 slot 的 `slotId` 在该 item 内唯一，`required` 为布尔值，allowed/excluded item ID 集合不能重叠。

Catalog staging 必须验证所有 item/category/slot/contains/conflict/ammo 引用都闭合在同次待发布 revision；任何孤儿、同 ID 不同内容或规范化 alias 为空均阻塞整次发布。

## Economy 最小字段

每个 generation 必须提供：

- `generationId`、`catalogRevisionId`、`mode`；
- `sourceFetchedAt`：带时区的 UTC 时间；
- `quotes`：可为空，但必需资源集合是否完整由 mode staging 清单判断；
- quote 的 `itemId`、`source` 和 `unitPriceRUB`；若价格缺失，则改为 `unitPriceRUB=null` 与非空 `missingReason`；两者不能同时存在；
- source 至少区分 `flea`、`trader_cash`、`barter`；商人、任务和易货的详细字段在对应 DTO fixture 签署后加入，不能塞入未版本化 raw JSON 后由领域层猜测。

同一个 item 在三个 mode 的 quote 不得互读。Economy generation 必须绑定已经发布、引用闭合且 `m2_eligible=true` 的 Catalog revision；引用其他 revision、旧版不完整 revision 或未知 item 时该 mode staging 失败，不影响另外两个 mode 的 active generation。

### Economy typed route fields（baseline 2）

业务层禁止从 `evidence_json` 猜测路线字段；该字段只保存不参与计算的原始证据。结构化字段如下：

- 所有 quote：`evidenceKey` 在 generation + item + source 内唯一；`buyLimit` 缺失表示无静态上限，存在时为正整数。
- flea quote：可选 `minPlayerLevel` 与布尔 `noFlea`；不得带 trader 专属字段。
- trader cash quote：必须有 `traderId`；可选 `requiredTraderLevel`、`taskUnlockId`、`allowedEditions` 与 `buyLimit`。
- barter：必须有 `barterId`、`outputItemId`、正整数 `outputCount`、`traderId` 和至少一个 requirement；每个 requirement 使用稳定 `itemId` 与正整数 `quantity`；可选解锁字段与 trader cash 相同。
- `allowedEditions` 是排序、去重后的稳定字符串集合；空集合表示没有 edition 限制，不表示未知。
- route identity 由稳定来源类型、item/barter ID 与 evidence key 组成；本地化名称和 `evidence_json` 不参与。

## Sale evidence 与利润字段（baseline 3）

[`m2-sale-evidence.json`](golden/m2-sale-evidence.json) 签署 M2-12 的最小字段与手算结果。它不授权从旧代码或 `evidence_json` 推断字段。

- item 的出售证据必须明确提供 `basePriceRUB` 与默认 `defaultFleaSellPriceRUB`；缺失使用 `null` 加稳定 missing reason，不能回退为 0，也不能把获得成本、历史价或任意 trader 报价冒充这些字段。
- `offerPriceMode` 只允许 `per_item` 或 `whole_stack`，默认 `per_item`。前者的售价是每件价格且 gross 为 `unit price × quantity`；后者的售价是整组总价且 `requireAll=true`。
- 本地 `fleaFeeFormulaVersion=1` 是净收入和利润的正式计算来源。相同输入口径下发布的 API fee 只作 comparison evidence；不能直接替换本地公式。未知公式版本必须失败关闭，运行时校验不得隐式联网。
- typed trader sell offer 固定字段为：`offerId`、`itemId`、`traderId`、`priceRUB`、`originalPrice`、`currency`、`legal`、`unavailableReason`、`missingReason`。稳定 ID 必须非空；金额遵守 RUB/整数范围；`legal=false` 必须有非空 `unavailableReason`，并且无论报价多高都不能参与最高合法回收价选择。`priceRUB=null` 时必须提供非空 `missingReason`；有价格时 `missingReason` 必须为 `null`。
- 商人利润选择同一 mode、同一 Economy generation、同一 item 的最高合法 `priceRUB`；相同价格按 `offerId`、`traderId` 确定性排序。无合法回收价时 trader 视图 unavailable，gross/profit/rate 全为 `null`，绝不使用 0。
- 缺 base price 时可以保留已知 flea gross，但 fee/net/profit unavailable；缺 acquisition cost 时 fee、net 和 trader gross仍可展示，但两个 profit/rate 都为 `null`。
- 默认出售视图必须可只依赖已发布 generation 运行。用户显式覆盖跳蚤售价或 base price 时，输出必须标注 override；若保留显式 trader offer 功能，其排序、去重后的完整 typed 集合也属于 override。

出售结果身份除通用 ComputationContext 外，还必须包含 `priceMode`、`offerPriceMode`、Intel 3 开关、`fleaFeeFormulaVersion` 和 `overrideFingerprint`。fingerprint 至少覆盖自定义跳蚤售价、自定义 base price 与规范化显式 trader offers；任何一项变化必须产生不同身份。默认发布证据由 Economy generation identity 冻结。locale、终端格式和本地化商人名不得进入数值身份。

## 仍待补充的 fixture

当前已覆盖商人等级/任务锁字段、现金与跳蚤报价、一层易货、缺失价格、循环关系、共享 buy limit、Profile revision、失败原子发布，以及最小手续费/出售利润手算。价格历史的业务消费者与更大范围的 API fee 对照样本仍待签署；这些未签署范围不能宣称已完成。
