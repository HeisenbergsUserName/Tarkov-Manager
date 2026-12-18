# Feature Requirements

本目录保存已经确认方向的长期功能需求；各文档的状态字段标识是否已经实现。编号同时表示推荐实施顺序；后续实现、测试、
能力协商和变更记录应引用需求编号，不要在业务代码中复制另一套需求说明。

跨需求的产品边界、统一 SQLite 数据层、现有功能重新归属，以及新增“物品识别”和“仪式规划”模块，统一见
[产品需求与模块化重构设计](../../architecture/product-requirements-and-modular-design.md)。该文档是目标架构草案；需求 1–4 的精确计算
合同在正式变更前仍以本目录的既有文档为准。审阅时可直接打开同目录的
[离线设计报告](../../architecture/product-requirements-and-modular-design-report.html)；需要逐项核对已选决策时，使用
[模块化重构决策议题报告](../../decisions/modular-refactor-decision-agenda-report.html)。

| 编号 | 文档 | 核心交付 | 主要依赖 |
|---|---|---|---|
| 需求1 | [递归成本与利润图](requirement-01-recursive-cost-profit-graph.md)（[详细设计](../designs/recursive-acquisition-cost-design.md)） | 统一计算跳蚤、商人和易货的可解释获得成本及出售利润 | 旧数据导入与新上游适配器 |
| 需求2 | [默认预设和增量改装](requirement-02-preset-incremental-build.md)（[详细设计](../designs/preset-incremental-build-design.md)） | 仅以游戏数据的默认预设为基线，计算采购、拆件回收和净增量成本（CLI M3 已验收） | 需求1 |
| 需求3 | [成本与后坐力权重敏感性](requirement-03-multi-objective-sensitivity.md)（[详细设计](../designs/optimizer-sensitivity-design.md)） | 按预算分界和对数权重人机分界输出性能变化、联合预设拆解成本与切换原因（CLI M3 已验收） | 需求1、需求2 |
| 需求4 | [三模式比价历史合同](requirement-04-three-mode-market-comparison.md) | 2026-12-15 已取消，不再验收 | 无 |
| 需求5 | [本地图片物品识别 CLI](requirement-05-item-scanner-cli.md) | 本地图片候选、歧义、纠正与隐私诊断；实时捕获与覆盖层延期 | Catalog、Economy、识别资源 |
| 需求6 | [仪式规划 CLI](requirement-06-ritual-planner-cli.md) | 最低成本祭品组合、档位解释、配方导入/克隆、计时和冻结历史 | Catalog、Economy、Progression、规则集 |
| 需求7 | [CLI 平台、共享数据和旧资源导入](requirement-07-cli-platform-and-data.md) | CLI 输出/错误、上下文、SQLite、写锁、显式刷新与幂等导入 | 所有模块的基础设施 |
| 需求8 | [配装核心、替代件和头部兼容](requirement-08-loadout-core-and-head.md) | 从零优化补充、替代件全树重验、违规保存和头部兼容 | 需求1–3、Catalog |
| 需求9 | [单模式 Radar 与差价速查](requirement-09-market-radar-and-price-gap.md) | 单模式行情、历史、渠道报价、筛选排序 | 需求1、Catalog、Economy |

## Shared Product Rules

- 应用模式固定为 `pve`、`pvp`、`pvps`，分别映射上游 `/pve`、`/regular`、
  `/pvp-season`。PVE 仍是默认模式。
- 模式、语言、价格快照和计算缓存必须隔离；不得静默跨模式回退。
- 中文和英文都必须覆盖新增界面和响应文案。
- 打开或切换页面保持被动。网络刷新、批量历史下载或大规模分析只能由用户明确触发。
- 新版首发为纯 CLI；旧版 WebUI 仅留在 `projects/legacy/` 作为行为证据，不进入首轮重构范围。
- `offerCount` 只能解释为报价深度，不能解释为成交量或周转速度。
- 缺失价格、缺失历史和不可用路线不得按零值参与比较；必须返回明确的覆盖率和原因。
- 当前四项需求暂不纳入藏身处制作、设施等级、制作时间、燃料或制作利润；上游即使提供这些
  数据也不进入本轮成本图、优化目标。
- 需求2只接受游戏数据 `defaultPreset`。拆件默认按商人最高 RUB 回收价抵扣；高级跳蚤回收实例
  上限默认 `0`，启用后使用高置信度去异常 24 小时均价或 `lastLowPrice`，并扣除手续费。
- 新版 CLI 子命令必须回显所用模式、数据版本和有效参数；能力缺失时失败关闭，不静默降级。
- 状态字段必须分别写 `legacy_status` 与 `cli_status`；旧版已实现不等于新版已实现。CLI v1 完成声明必须经过
  终端端到端、JSON/文件输出、并发/中断恢复、静态边界和集成验收。真实浏览器验收只适用于冻结旧版证据或未来获批的 WebUI，不是 CLI v1 门禁。

## Recommended Delivery Sequence

1. 建立与 WebUI 无关的跳蚤/商人/易货递归获得成本领域服务，并保持现有预算价格策略可兼容。
2. 将领域服务接入基线配装和树差异模型，交付增量采购清单。
3. 在同一求解模型上增加预算敏感性、对数权重敏感性和默认预设联合拆解获得路线。
4. 复用成本领域服务，交付单模式 Radar、历史统计和差价分析。
5. 在共享事实层稳定后实现仪式规划，再以版本化识别资源实现本地图片识别。
