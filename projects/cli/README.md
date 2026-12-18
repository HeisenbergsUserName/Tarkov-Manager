# Windows 无界面 CLI

[Windows 项目](../webui/README.md)同时安装 `tarkov` 和 `tarkov-webui`。在仓库根目录可用 `.\tarkov.cmd` 直接传入下文的参数。无界面入口不会启动 HTTP 服务或浏览器，普通查询和计算不会隐式联网。输入可以来自用户指定的本地文件和显式请求的无凭据 HTTPS JSON 数据源。

## 安装与验证

要求 uv 和 Python 3.12+。从 `projects/webui` 运行以下命令，预先安装依赖后也可以直接使用 `.\.venv\Scripts\tarkov.exe`。以下示例中的 `tarkov` 表示这个命令。

```powershell
uv sync --frozen
uv run --frozen tarkov --format json about
uv run --frozen tarkov --format json db status
```

CLI 和 WebUI 默认使用本目录的 `var/tarkov_optimizer.db`。二者都可用 `--db <path>` 选择其他文件。目录中的数据库、备份、历史验收资料仍在原位置。源码和测试已移至 [core](../core/README.md)，原 `projects/cli` 不再是独立 uv 工程。

## 配装求解器

从零配装和预设改装的 `--budget`、参数分析预算轴的 `--budget-max-rub` 均将 0 视为未设置上限。需要限制预算时请填写正整数。必选物品与排除物品都只接受本体之外的全局可达物品 ID。

`loadout sensitivity` 的 `--axis budget` 保留分界数加一个采样点及两个参考点，使用二分区间证明。`--axis weight` 扫描全部 201 个权重刻度，不限制预算和采购资格，仅证明性能评分。参考报价不决定入选，无法完整计价的结果仍能查看，但不能保存为已计价配装。两轴并用时，预算只作用于预算轴。通过 `proofFrom` 追踪区间继承，`solverRuns` 仅列出直接计算。

直接运行 CLI 时，从零配装、预设改装和参数分析默认排除游戏目录中的瞄具与瞄具基座。显式传入 `--allow-sights` 可允许它们参与计算。WebUI 依据三项本机偏好提交显式参数，首次使用均为「自动」。单独调用 CLI 不读取或覆盖 WebUI 的偏好。查看已有记录不会自动重算。

WebUI 权重刻度为 −10 到 10，默认刻度 0。实际权重为 `3 × (10/3)^(刻度/10)`，再转为整数千分值。CLI 仍可用 `--recoil-weight-milli` 直接设置千分值。参数分析的 `--current-log-position` 与 WebUI 使用同一刻度和 0.1 步长。

新分析的权重点编号为 0 到 200，按刻度从小到大排列。中点为 100，+3.9 为 139。请按 `slider` 找到目标行并读取当次返回的 `pointIndex`，不要直接复用旧版 −50 到 50 的编号。已保存的历史分析保留原始刻度和编号。

`loadout optimize`、`loadout preset` 和 `loadout sensitivity` 使用同一套 CP-SAT 整数模型。大型任务默认尝试 SCIP 提供初始解。小模型默认由 CP-SAT 直接求解。

调试输出中的 `scip_verified_hint` 表示辅助候选通过整数复核。`cp_sat_all_objectives_proven` 只覆盖已建模范围。请以最终状态为准，仅 `OPTIMAL` 表示当前业务范围的全局最优已获证明。

`purchase_blocked_by_rules` 表示当前模式的已发布数据明确禁止跳蚤、没有商人现金来源，且没有易货或每条易货都缺少可获得的必要输入。此类候选不参与新增采购，已拥有实例和有独立供应依据的联合预设仍可参与。`procurement_choice_missing` 表示来源证据不足，`procurement_price_incomplete` 表示候选存在缺价路线，未必是所选方案缺价。

预设增量求解复用基线中已有的实例时，玩家档案的购买资格不影响保留该实例。其下级需要新增采购的物品仍逐件检查购买资格。禁用、排除和锁定约束继续生效。

配装根物品必须在当前目录的 `types` 中明确包含 `gun` 或 `weapon`，并且至少有一个槽位。没有槽位的旧输入重新校验时会被拒绝。可选槽位可以留空，是否存在多个有效方案由后续约束决定。

预设命令 `--lock-subtree` 使用基线中的槽位路径，`root` 表示整个基线。找不到的子树路径会被忽略，其余有效锁定继续执行。成功返回时，人类可读模式在 stderr 列出被忽略的路径。JSON 模式在结果的 `warnings` 中返回 `loadout_subtree_lock_ignored`，同名 `diagnostics` 项的 `parameters.paths` 列出路径。此时最优性仅针对实际执行的约束。单点 `--lock-path` 的无效路径仍按错误处理。

从零配装和预设改装使用 `--unpriced-policy off|unlimited|on`，替代旧参数 `--allow-unpriced`。旧脚本若仅在无预算时允许缺价，改用 `--unpriced-policy unlimited`。默认 `off` 和有正预算的 `unlimited` 只在已知报价内求解，保留同一物品的其他有价来源。预算为 0 或留空时 `unlimited` 允许缺价。选 `on` 始终允许缺价，正预算仅限制已知支出，实际总价可能超限。结果中 `allowUnpriced` 回显最终生效的布尔值。缺价方案保留 `tree.display` 供展示，`storage` 和总价均为 null，不能保存。

允许缺价且已选批次全部有价且只存在候选价格缺口时，CP-SAT 另行核验缺价是否影响结果。`price_gaps_proven_irrelevant` 表示已证明最高评分及同分最低净支出均不受影响。`price_gaps_may_reduce_cost` 表示同分净支出可能降低，`price_gaps_may_raise_score` 表示可能还有更高分，`price_gap_check_inconclusive` 表示无法完成证明。后三种情况都不宣称全局最优。原始缺价诊断始终保留。

## 允许的设计输入

- `../../docs/requirements/` 中的行为合同与详细设计；
- `../../docs/decisions/selected-decisions.md` 中已经选定的方案；
- `../../docs/migration/legacy-feature-parity.md` 中的功能清单；
- 独立手算样例、公开 API 合同和经审阅的 golden fixture。

## 禁止的依赖

- 不导入 `projects/legacy/src`；
- 不复制旧版函数、类、测试或内部 JSON 对象布局；
- 不把旧版 `items/`、`config/` 或 `output/` 当作新版运行目录；
- 不为了兼容旧 WebUI 而在首版添加 HTTP 层。

实现命令和当前里程碑见 [`../../docs/development/implementation-status.md`](../../docs/development/implementation-status.md)。

## 当前已实现命令

```text
tarkov about
tarkov doctor
tarkov db init|status|migrate|backup|restore
tarkov data import-legacy <directory> [--apply]
tarkov data search <query> [--locale en] [--limit 20]
tarkov data disable|enable <item-id>
tarkov data refresh catalog (--input <file> | --source-url <https-url>)
tarkov data refresh economy --mode pve|pvp|pvps (--input <file> | --source-url <https-url>)
tarkov data reload
tarkov profile list
tarkov profile show <profile-id> --mode pve|pvp|pvps
tarkov profile set <profile-id> --name <name> --mode pve|pvp|pvps --level <n> ...
tarkov price route <item-id> --mode pve|pvp|pvps ...
tarkov price sell <item-id> --mode pve|pvp|pvps [--sale-price-basis last_low|robust_history] [--history-days 1|7|30] ...
tarkov loadout head <helmet-id> --mode pve|pvp|pvps [--item <item-id> ...]
tarkov loadout optimize <root-item-id> --mode pve|pvp|pvps [--budget <RUB>] [--root-owned] [--unpriced-policy off|unlimited|on] [--time-limit <seconds>] ...
tarkov loadout preset --root <item-id> --preset <preset-id> --mode pve|pvp|pvps [--unpriced-policy off|unlimited|on] ...
tarkov loadout reprice (--result <id> | --tree <file>) --mode pve|pvp|pvps ...
tarkov loadout substitute --result <id> --target-path <path> --mode pve|pvp|pvps [--candidate <id> ...] ...
tarkov loadout sensitivity <root-item-id> --mode pve|pvp|pvps --build-mode full|incremental ...
tarkov loadout save --input <file|-> [--key <key>] [--point <AXIS:INDEX>] [--save-partial] [--allow-violation-save]
tarkov loadout export --input <file|-> --output <file.json|file.md> [--export-format json|markdown] [--brief]
tarkov market radar --mode pve|pvp|pvps [--view quote_resale|flea_to_trader] [--sale-price-basis last_low|robust_history] ...
tarkov market price-gap --mode pve|pvp|pvps [--sale-price-basis last_low|robust_history] ...
tarkov result list [--module <module>] [--limit <n>]
tarkov result show <result-id>
tarkov result export <result-id> --export-format json|markdown --output <file>
```

跳蚤出售、市场分析、预设回售和增量参数分析统一使用 `--intelligence-center-level 0..3` 和 `--hideout-management-level 0..51`，默认均为 0。原 `--intel3`、`--intelligence-center-level-3` 和 `--intelligence-center-3` 改为 `--intelligence-center-level 3`。管理等级的加成按 50 级封顶。

`market radar`、`market price-gap`、`price route`、`price sell` 的 `--max-depth` 可选 0、1、2、3，默认 1。首次兑换计一层，0 禁用易货。此前跳蚤分析中 0 层保留首次报价的行为对应现在的 1 层，旧脚本中的 4、5 需改为 0 至 3。材料的 `expectedUnitPriceRUB` 仅取商人现金售价与跳蚤最近最低价的有效最小值，缺失为空。

市场结果格式 v2 仅提供行情、获取成本、报价、手续费和建议出售渠道。每件物品按已知整批总成本升序列出路线，缺价置后。`market radar` 的排序字段可选 `price`、`offer_count`、`confidence` 或 `item_id`。旧命令请删除 `--min-profit`、`--min-profit-rate` 和利润相关的 `--sort` 参数。物品查询的 `price sell` 仍可单独计算出售收益。

全局选项 `--format human|json` 控制 stdout 的成功结果格式，`--db FILE` 仅用于显式便携测试路径，`--mode pve|pvp|pvps` 可为需要 mode 的命令提供默认值，`--locale en|zh-CN` 只改变 human 标签和错误文案，不改变 JSON 数值、稳定 ID 或 hash。命令局部 `--mode` 与全局值冲突时失败关闭。错误始终写 stderr；退出码为 0（成功）、2（参数/校验）、3（数据不可用）、4（外部服务）、5（并发/资源冲突）或 10（内部错误），且错误详情不会回显绝对本机路径。

`about`、`doctor`、查询命令与 `data reload` 不联网。`data reload` 只重新读取已发布的 Catalog revision，不创建 revision/generation；旧资源导入默认 dry-run，只有显式 `--apply` 才写数据库。只有 `data refresh ... --source-url <https-url>` 会显式联网；它拒绝 HTTP、URL 凭据、重定向、超限响应和非 UTF-8 JSON。`--input` 路径保持完全离线，两种输入都复用相同的原子 normalize/validate/publish 门禁。

从零配装默认购买本体，计入预算、整套支出和共享采购容量。已拥有本体时使用 `--root-owned`，此时仅计配件费用。旧脚本中的 `--include-root` 应删除，旧脚本如需维持原先默认的已拥有行为，请显式传入 `--root-owned`。已保存方案保留各自的原始计价方式。

六个 `loadout` 计算命令使用 0.1 到 100 秒的时限范围，`optimize` 默认 40 秒，其余默认 100 秒，支持小数秒。`sensitivity` 使用 `--time-limit-seconds`，其他五个命令使用 `--time-limit`。原先显式指定超过 100 秒的命令需要调整。

六个 `loadout` 计算命令使用冻结的 Catalog/Economy/Profile 上下文，不隐式刷新或联网。进度写 stderr，最终 human/JSON 结果写 stdout。计算本身不发布已保存结果或导出文件。

`optimize`、`preset` 和 `sensitivity` 均接受 `--min-attribute NAME=MILLI` 和 `--max-attribute NAME=MILLI`。`--min-attribute ergonomics=50000 --max-attribute ergonomics=60000` 将人机工效限制在 50–60，包含端点。敏感性分析的最低价基准也遵守这些门槛。`optimize` 和 `preset` 对大配件图会预留独立复验时间，已找到的可行方案可以在时限内以 `FEASIBLE` 返回。只有搜索和证据都完整时才会返回 `OPTIMAL`。

## 计算后的配装操作

要在命令结束后继续使用结果，请用全局 `--format json` 捕获标准输出。以下 PowerShell 示例中的 `$rootId` 表示已选择的本体 ID。后三条命令互相独立，按需使用。

```powershell
$result = uv run tarkov --format json loadout optimize $rootId --mode pve
$result | uv run tarkov loadout save --input -
$result | uv run tarkov loadout export --input - --output .\build.json
$result | uv run tarkov loadout export --input - --output .\build.md
```

`loadout export` 默认使用详细格式，添加 `--brief` 可以导出简要 JSON 或简要 Markdown。简要 JSON 是完整结果的字段子集，省略输入、诊断和摘要校验值，不能再用于保存。Markdown 的绝对后坐力与详细属性取自对应目录的游戏补充数据，版本不匹配时以「—」表示不可用。已拥有、沿用和合并计价项的单件参考价不再计入采购总额。

也可以使用 `--input .\build.json` 读取未编辑的新版 JSON。使用非默认数据库时，计算和后续命令都传同一个全局 `--db` 路径。保存会检查结果摘要、当前数据与档案版本、结构、价格、容量和成本；同一结果重复保存会复用记录。导出不写入已保存结果，不覆盖既有文件。旧的普通控制台输出和没有摘要的 JSON 不能直接提交给新命令。已保存的记录仍可通过 `result list/show/export` 使用。

- `loadout substitute --apply` 只返回应用后的方案。要保留这个方案，另行执行 `loadout save`。
- `loadout save` 默认保存整次参数分析。`--point budget:0` 等选择器只保存一个已核验点。部分分析需在保存时显式添加 `--save-partial`。
- 仅手工树的预算违规允许在保存时使用 `--allow-violation-save`，记录标为 `valid=false`。
- 原配装计算参数 `--save`、`--save-key`、`--export-json`、`--export-markdown`、`--save-run`、`--save-selected` 和 `--selected-idempotency-key` 已移除。输出选项转到以上两个命令，幂等键使用 `loadout save --key`。

