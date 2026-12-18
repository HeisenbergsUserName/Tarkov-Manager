# 2026-12-14 游戏目录采购诊断复核

## 34 条记录的来源

[逐条核对表](blocked-purchases-2026-12-14.csv)按游戏数据库 ID 列出三种模式的交易限制和 GP 币原始数量。数据范围是 2026-12-12 导入的本地快照，不代表此后线上市场或其他版本。三个模式中原先的 34 个 ID 完全相同。

| 原始数据 | PVE | PVP | PVPS |
|---|---:|---:|---:|
| 禁止跳蚤交易且无现金买入报价 | 34 | 34 | 34 |
| 其中有 GP 币易货 | 30 | 30 | 30 |
| 其中无独立易货记录 | 4 | 4 | 4 |
| 30 条易货中，因小数数量未进整数账的记录 | 29 | 29 | 30 |
| 30 条易货中，已入账但缺少 GP 币来源的记录 | 1 | 1 | 0 |

原始文件里的 `sellToTrader` 表示卖给商人。34 条都有该字段的记录，但 `buyFromTrader` 为空。30 条易货都只需要 GP 币。GP 币在三份冻结快照里也被禁止跳蚤交易，没有现金买入或易货产出记录。用基础估值、回收价或零填充会捏造卢布成本。小数易货按原始十进制保存在核对表中，没有舍入或作为可支付的整数交易导入。另外 4 条在快照里没有独立易货产出，无法据此判断游戏内其他获取方式。

## 修复与验证

原模型将空路线集合一律视为证据缺失。[冻结经济图检查](../../projects/core/src/tarkov_optimizer_cli/loadout_model.py)现在只在明确禁售、没有现金来源、每条易货均需已证实不可获得的输入或根本没有易货时判定规则不可用。循环引用、单纯缺价和搜索不完整不能证明禁用。已拥有实例及真实的联合预设供应仍可使用。保留被上级排除的子项诊断，便于复查整组 ID。

逐项比较旧回执和新回执的模式、冻结上下文、请求、所选结果及诊断集合。结果均未改变，34 条原 `procurement_choice_missing` 全部改为 `purchase_blocked_by_rules`，没有以新价格替换原价格。独立缺价计数如下。

| 回执 | 规则不可用 | 来源不明 | 另有缺价的候选数 | 应用计时 |
|---|---:|---:|---:|---:|
| [PVE](../../projects/webui/.test-runs/route-audit-verified/pve.json) | 34 | 0 | 6 | 7,608 ms |
| [PVP](../../projects/webui/.test-runs/route-audit-verified/pvp.json) | 34 | 0 | 14 | 6,360 ms |
| [PVPS](../../projects/webui/.test-runs/route-audit-verified/pvps.json) | 34 | 0 | 38 | 6,702 ms |

另有缺价的候选均带有 `upstream_price_missing`。PVPS 还有未完成证明的路线集合。三次均完成已建模目标的求解，业务结果仍为 `FEASIBLE`。本次没有修改线上数据、历史结果或本地经济版本。

在 `projects/cli` 中可执行以下命令复核。脚本以只读方式打开 SQLite，原始小数使用 Decimal 读取。

```powershell
.\.venv\Scripts\python.exe ../../docs/development/benchmarks/audit-blocked-purchases.py --db var/tarkov_optimizer.db --raw .test-runs/live-m4a1-20261212 --before ../webui/.test-runs/cp-sat-release --after ../webui/.test-runs/route-audit-verified --out ../../docs/development/blocked-purchases-2026-12-14.csv
```

## 引擎精简

已删除 Gurobi 实现、参数、依赖、可选安装分支及两套项目虚拟环境内的 SDK。离线重建两个 wheel 并检查内容和依赖，CLI 与 WebUI 的锁文件验证通过。仅保留 CP-SAT 和 SCIP。历史日志与先前的验收记录保留。

- [CLI 全量回归](../../projects/cli/.test-runs/cp-blocked-no-aux.log)通过 1,642 项，含分支覆盖率 95.23%，3 项 SWIG 弃用警告。严格类型和 Ruff 检查通过。
- WebUI 13 项后端测试及无头浏览器回归通过。隐藏 CMD 实测拦截默认浏览器目标，在独立无头 Chrome 验证进阶参数中开关已消失。关服后标签页关闭、CMD 退出码 0，端口释放。
