# 2026-12-14 配装整数求解器验收

## 改动范围

从零配装、预设增量、敏感性分析共用 [CP-SAT 生产适配器](../../projects/core/src/tarkov_optimizer_cli/loadout_solver_adapter.py)。旧生产分支定界和采购递归搜索已删除。两个独立小图校验器位于测试目录，发行包无旧求解器和运行时回退。头部兼容、固定方案重价、替代项复验及仪式规划沿用各自合同。

正式投影按物品和连接关系建模，按选中结果重建路径。物品唯一性、父节点激活和环路约束一起保证连通。显式深度和候选限制仅在有界路径测试中使用。模型对有共同限额或共享采购批次的备选路线保留联合选择，独立且已知价格的同物品路线可安全保留最低成本项。

CP-SAT 按严格优先级逐阶段优化。主目标证明后固定整数最优值，再按需要最小化未计价批次数和净成本。最低成本参考请求跳过分数目标。大模型的前置阶段最多使用 8 个工作线程，最终成本阶段固定单线程和随机种子，不继承非确定性提示。每个阶段共享原请求时限，保留结果复验时间。

达到 256 个候选时默认尝试 SCIP，显式开启 Gurobi 时两者都可在首阶段提供候选。辅助时间受剩余时间和单次预算共同限制。整数矩阵复核会检查变量取值和所有约束。辅助引擎的最优状态、浮点界限均不直接用于业务证明。Gurobi 使用本地环境并禁用远程计算配置。未购买、替换或激活商业许可。

## 实库复测

通过独立 WebUI 服务的 `/api/jobs` 提交截图对应目录项的默认从零任务。预算留空，不计根物品，时限 35 秒，未保存业务结果。下表记录最终一轮单次测量。端到端时间包含后台进程启动及轮询。不同运行会受并发负载影响。

| 模式 | Gurobi | 端到端 | 应用计时 | 无可选采购路线 | 存在缺价路线 | 最终状态 |
|---|---|---:|---:|---:|---:|---|
| [PVE](../../projects/webui/.test-runs/cp-sat-release/pve.json) | 关 | 8.03 秒 | 7,342 ms | 34 | 6 | FEASIBLE |
| [PVE](../../projects/webui/.test-runs/cp-sat-release/pve-gurobi.json) | 开 | 7.67 秒 | 7,125 ms | 34 | 6 | FEASIBLE |
| [PVP](../../projects/webui/.test-runs/cp-sat-release/pvp.json) | 关 | 7.39 秒 | 6,968 ms | 34 | 14 | FEASIBLE |
| [PVPS](../../projects/webui/.test-runs/cp-sat-release/pvps.json) | 关 | 7.83 秒 | 7,280 ms | 34 | 38 | FEASIBLE |

四次均有 `candidateComplete=true`、`cp_sat_all_objectives_proven`，无搜索超时。缺价计数按有缺价路线的候选物品统计。采购证据不完整，PVPS 还存在一组未证明的采购路线。因此只能确认已建模范围内的最优性，完整业务范围的最优性未获证明。PVE 两次结果一致，大模型触发 `gurobi_license_limit`。PVP 和 PVPS 得到 SCIP 复核通过的初始解。前一轮与回归测试并发时，四次端到端耗时为 11.03 至 15.50 秒，不能保证每次在 10 秒内完成。

## 验证记录

- 在 `projects/cli` 使用项目虚拟环境运行 `python -m pytest -q -p no:cacheprovider` 并指定独立系统临时目录。[最终完整日志](../../projects/cli/.test-runs/cp-all-final.log)记录 1,641 项通过，分支计量覆盖率 95.22%，3 项第三方 SWIG 弃用警告。Ruff、格式、严格 mypy 覆盖全部 181 个 Python 文件。为通过严格类型检查，仪式测试从定义模块导入被替换函数的原始引用，业务代码未变。
- [整数引擎测试](../../projects/core/tests/test_loadout_integer_engines.py)和[配装回归](../../projects/core/tests/test_loadout_production_solver.py)包含独立手算与随机小图对照、环路、深层关系、路径锁、共享批次、不可行、错误提示解、辅助不可用及取消。
- 在 `projects/webui` 运行 `.\.venv\Scripts\python.exe -m unittest discover -s tests -q`，13 项通过。新增真实工作进程测试，覆盖 Windows 取消管道打开时加载原生库。运行 `python tests/loadout_browser.py` 验证三个进阶开关默认关闭和提交值。真实搜索阶段取消后约 0.28 秒返回取消状态，未发布结果。
- CLI 和 WebUI 均通过 `uv build --wheel --offline`。检查 CLI wheel 中含三个新求解模块和 OR-Tools 依赖，Gurobi 为可选依赖。隐藏 CMD 从其他目录启动，拦截默认浏览器目标，独立无头 Chrome 验证高级选项及关服自动关闭当前页，CMD 退出码 0，端口释放。
