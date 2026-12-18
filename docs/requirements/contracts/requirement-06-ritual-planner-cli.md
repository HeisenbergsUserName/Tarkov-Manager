# 需求6：仪式规划 CLI

## Status and scope

- `legacy_status`：Not present；旧版没有此业务模块。
- `cli_status`：Implemented（M5；验收见 [`../../development/m5-acceptance.md`](../../development/m5-acceptance.md)）。
- 模块：Ritual 拥有规则、组合、配方、计时和历史；Catalog/Economy/Progression 只提供事实与成本。
- 首版不提供社区提交、账户、云短码或未经证实的自动加成。

## Command contracts

### R6-FR-001 `ritual optimize`

输入包含 mode、规则集版本、目标档位、0–5 个固定 item id、允许重复与否、成本口径和玩家资料 revision。候选最多 5 槽。默认目标依次最小化：完整获得成本、超过目标的基础价值、物品数量，再以稳定 item id 序列平局。

输出包含一个首选解和最多 5 个备选解。所有方案先按 item id multiset 去重，再按完整获得成本、超过目标的基础价值、物品数量、稳定 item id 序列排序；首选解是排序第一项。每项必须回显规则集、ComputationContext、固定项、补充项、总基础价值、调整后价值、完整/未知成本、档位、可能时长、排除原因及 `optimality=proven|not_proven`。缺失成本不能当 0；若完整方案不存在，只能返回带原因的不可用或合同允许的 not_proven 部分证据。

### R6-FR-002 value and bonus

规则证据关闭前禁用自动加成。用户必须以显式参数提供游戏显示的实际目标或调整值；CLI 不猜测隐藏公式。所有 RUB/基础价值按整数计算，边界用 1 单位 fixture 签署后才能启用版本化公式。

### R6-FR-003 recipes

`ritual recipe` 创建、查看和删除命名配方；`ritual import` 只读取版本化 JSON，先 dry-run 再 `--apply`；`ritual clone` 创建新 id，不改源配方。导入遇到未知 item、重复 id、规则版本不支持或数值非整数时整份阻塞。跨 mode/赛季 clone 只复制 item multiset 和用户说明，必须选择目标规则集并按目标 Economy generation 重新定价，旧价格只作历史证据。

`ritual optimize --save` 在产生计划的同一业务边界内把它保存为不可变数据库结果；不存在脱离生产命令的通用 `result save`。`result list/show` 读取已保存结果，`result export --export-format json|markdown` 只导出已保存结果。JSON 至少包含 schema version、plan/result id、mode、规则集、ComputationContext、item multiset、排序字段、optimality 和警告；Markdown 是同一结果的可读投影。目标存在时不覆盖，导入 Markdown 不受支持。

### R6-FR-004 active lifecycle

`ritual start` 每个 mode 最多一个 active，保存开始 UTC、游戏显示时长、计划和当时成本证据。`ritual cancel` 保留取消记录但不创建奖励。`ritual complete` 需要显式奖励项，保存完成 UTC、当时奖励估值和缺价项；不能用后来价格改写历史。

### R6-FR-005 history

`ritual history` 可按 mode、状态和日期筛选。ROI 分母使用开始时已冻结的完整机会成本；缺奖励价不进入已知奖励合计并单列，不能当 0。默认“自有物品”仍按当前机会成本；沉没成本 0 只有显式参数可选。

## Errors and boundaries

无效规则/输入退出 2；所需 generation 或规则数据缺失退出 3；并发 active/写锁冲突退出 5；求解器内部错误退出 10。Ritual 不读取 Scanner 图片，不抓市场，不写 Economy 表。

## Independent acceptance oracle

手算 fixture 至少覆盖：单件刚好到阈值、5 件重复最低成本、固定 2 件后补 3 槽、成本相同按超额和平局键选择、不同价格口径产生不同解、商人等级不足、低深度过滤无解、缺基础价值/成本、350001/400000 边界、三个 mode 隔离、取消以及缺奖励价的 ROI。
