# Implementation status

| Milestone | Scope | Status | Evidence |
|---|---|---|---|
| M0 | 目录拆分、决策冻结、clean-room 设计、独立审查 | Complete | `m0-acceptance.md`；独立复审 Approve；设计 verifier PASS |
| M1 | CLI 外壳、路径、SQLite 初始化、旧资源只读导入 | Complete | `m1-acceptance.md`；66 passed / 1 environment skip；branch coverage 95.37% |
| M2 | Catalog / Economy / Progression | Complete | `m2-acceptance.md`；schema v8；425 passed / 0 skipped；branch coverage 95.89%；独立复审 Approve |
| M3 | 配装、预设增量、敏感性、头部兼容 | Complete | `m3-acceptance.md`；schema v16；1331 passed / 0 skipped；branch-aware coverage 95.13%；真实非平凡 Catalog 四路径性能 PASS；独立复审 Approve；`M3_ACCEPTED_BASE` |
| M4 | 市场雷达、三模式比较、差价速查 | Complete | `m4-acceptance.md`；schema v17；必需快照指标、三模式缺失/partial、整套共享容量联合采购、双方向差价、保存/导出与 5,001-item 性能 PASS |
| M5 | 仪式规划 CLI | Complete | `m5-acceptance.md`；schema v18/v20；规则/容量感知求解、fresh 配方创建/逻辑删除、生命周期/历史/克隆 PASS |
| M6 | 本地图片物品识别 CLI | Complete | `m6-acceptance.md`；schema v19；离线 OCR、纠正隔离、隐私与 2560x1440 性能 PASS |
| M7 | 完整回归、打包、旧版退役评估 | Complete | `m7-acceptance.md`；1616 passed / 0 skipped；branch-aware coverage 95.13%；Ruff/format/strict mypy/design/golden/package/install PASS；独立复审 0 个未解决 P0/P1/P2；本地 MVP 已验收，未创建发布 tag |
| 最终 CLI 复验 | 旧版退役、项目解除 Git 管理、CLI 全量复验 | Complete | [2026-12-06 最终验收](cli-final-acceptance-2026-12-06.md)。1,616 通过，含分支计量的总覆盖率 95.12%，静态检查、真实目录基准、离线构建和安装通过。 |
| 默认库与实价配装 | 缓存清理、三模式实库更新与受限配装验收 | Complete | [2026-12-06 实库与配装验证](live-cli-loadout-2026-12-06.md)。九处缓存和四个旧工作树移除，默认库发布 5,498 项物品及三份模式独立经济版本，七项实价验证断言通过。 |
| 配装生命周期复测 | 预算证明、缺价诊断、衍生配装计价及约束、SQLite 备份清理 | Complete | [2026-12-06 实价复测](live-loadout-followup-2026-12-06.md)。1,621 项在全量与定向补跑中通过，合并覆盖率 95.17%，实价链路与离线安装复验通过。 |
| W1 本机 WebUI | Gemini 前端、共享 CLI 后端和真实数据库接线 | Complete | [2026-12-06 本机 WebUI 验收](webui-acceptance-2026-12-06.md)。48 个命令执行通过，浏览器 9 项、WebUI 后端 9 项及相关 CLI 127 项通过，离线安装通过。 |
| 2026-12-12 实库刷新与 M4A1 | 三模式目录与经济数据、人机工效上下限、无预算配装 | Complete | [生效版本](../../projects/cli/.test-runs/live-m4a1-20261212/db-status.json)含 5,464 项物品，SQLite 快速完整性检查通过，外键违规为零。CLI 回归 136 项通过。原生全图搜索触及时限，独立整数求解证明目录的加权得分上界为 234.3，CLI 复核三模式所选树均为人机工效 60、后坐修正 −58.1 个百分点。 [上界证明](../../projects/cli/.test-runs/live-m4a1-20261212/pvp-theoretical-score-scip-cp-proof.json) · [常规 PVP](../../projects/cli/.test-runs/live-m4a1-20261212/pvp-scip-cli.json) · [PVE](../../projects/cli/.test-runs/live-m4a1-20261212/pve-scip-cli.json) · [赛季 PVP](../../projects/cli/.test-runs/live-m4a1-20261212/pvps-scip-cli.json) |
| M4A1 消音配装 | 必装消音器，排除 Radian Model 1 原厂预设的 12 件配件 | Complete | [目录得分上界](../../projects/cli/.test-runs/live-m4a1-20261212/pvp-suppressed-no-model1-preset-theoretical-score-scip-cp-proof.json)为 223.3。三模式配装额外避开原厂件同型号异色版本以及其他 Radian 配件，仍达到人机工效 59.5、后坐修正 −54.6 个百分点和满额 223.3 分。CLI 核对了消音器类别、已安装物品、属性和全部报价。 [常规 PVP](../../projects/cli/.test-runs/live-m4a1-20261212/pvp-suppressed-no-radian-brand-no-model1-preset-no-preset-colors-scip-summary.json) · [PVE](../../projects/cli/.test-runs/live-m4a1-20261212/pve-suppressed-no-radian-brand-no-model1-preset-no-preset-colors-scip-summary.json) · [赛季 PVP](../../projects/cli/.test-runs/live-m4a1-20261212/pvps-suppressed-no-radian-brand-no-model1-preset-no-preset-colors-scip-summary.json) |
| 改枪模块专项验收 | 六个 CLI/WebUI 入口、实库复验和结果生命周期 | Complete | [验收报告](loadout-audit-2026-12-12.md)。大型图按可行性诚实交付，修复零净预算保留、最低价参考约束、兼容性验证和 WebUI 启动问题。全量与补跑合计 1,630 项通过，含分支覆盖率 95.09%。 |
| 2026-12-13 Windows WebUI 一键启动 | [启动WebUI.cmd](../../启动WebUI.cmd) 与 [维护规范](../../AGENTS.md) | Complete | 在 projects/webui 运行 `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`，11 项通过。变更的 Python 文件通过 Ruff、格式与 mypy 检查。隐藏 CMD 从其他工作目录启动，拦截 Windows 默认浏览器调用核对地址为 http://127.0.0.1:8766/，未打开前台窗口。首页返回 200，重复启动未干扰已有服务，关闭接口返回 202 后 CMD 自动以 0 退出且端口释放。 |

| 2026-12-13 配装表单与关服 | 本地名称联想、顶部模式、可空预算、自动关页 | Complete | 在 projects/webui 运行 `.\.venv\Scripts\python.exe -m unittest discover -s tests -v` 通过 12 项。[无头浏览器用例](../../projects/webui/tests/loadout_browser.py) 通过六个子页、三模式、预算省略与零值、深链接、关服失败及关页回退检查。隐藏 CMD 实测截取默认浏览器目标，由独立无头 Chrome 新标签页加载真实目录，切页后确认关服，仅本页关闭，CMD 退出码 0，8766 端口释放。 |

| 2026-12-14 配装整数求解器 | CP-SAT 主引擎、SCIP 辅助、Gurobi 可选、旧生产算法退役 | Complete | [验收记录](loadout-cp-sat-2026-12-14.md)。CLI 1,641 项、分支计量 95.22%，WebUI 13 项和无头浏览器通过。实库三模式候选完整，已知数据范围内完成优化，采购证据缺失仍标 FEASIBLE。 |

| 2026-12-14 采购受限诊断与求解器精简 | 三模式 34 条记录复核，删除 Gurobi 实现和依赖 | Complete | [逐项核对与验收](blocked-purchases-2026-12-14.md)。三个模式原 34 条来源缺失误报均归零。CLI 1,642 项通过，含分支覆盖率 95.23%，WebUI 13 项及无头浏览器通过。真实缺价仍按不完整处理。 |

| 2026-12-14 本机工作台与模块精简 | 本机六页重设计，移除两个功能，统一数据库到 17，压力测试 | Complete | [逐页审查、性能与不兼容项](desktop-workbench-2026-12-14.md)。CLI 1,483 项、覆盖率 95.28%，WebUI 13 项、31 命令矩阵通过。PVE 全目录 172 项无时限中止，38 项证明最优，125 项可行，9 项未判定。 |

| 2026-12-14 配装控件与连接树 | 物品列表边框、指数滑块、阶段进度、图标树、默认筛选 | Complete | [本机验证记录](loadout-controls-2026-12-14.md)。CLI 1,484 项通过，覆盖率 95.25%，WebUI 14 项、31 项接口和 18 项页面操作通过，实库核对五层结构。 |

| 2026-12-14 权重滑轨与刻度 | 独立轨道，每 1 一格，每 5 标数 | Complete | [本机 Firefox 2560 × 1440 实测](../../projects/webui/.test-runs/slider-ticks/firefox.png)轨道 330 × 8 像素，21 条刻度对齐，5 个主刻度数字居中。在 projects/webui 执行 `python tests/loadout_browser.py` 通过刻度、101 个权重值、重置与提交检查。 |

| 2026-12-14 权重刻度样式 | 统一为 10px 常规字重与界面暖灰色 | Complete | [本机 Firefox 实测](../../projects/webui/.test-runs/slider-ticks/firefox-muted.png)确认五处数字均为 10px、400、#b4b2ac，21 处刻度与滑块中心对齐。 |

| 2026-12-14 配装刻度与预算输入 | 刻度读数、短刻度线、万位增减、千位分组及进阶选项 | Complete | [Firefox 验收](../../projects/webui/.test-runs/slider-ticks/firefox-budget.png)核对刻度 +2.4 仍提交 4005，输入 0 或减至 0 时不提交预算。[CLI 回归](../../projects/cli/.test-runs/cp-budget-input-zero.log)1,487 项通过，覆盖率 95.25%。WebUI 14 项及浏览器回归通过。三个入口的显式 0 均改为无上限。 |

| 2026-12-14 滑块方向提示 | 滑轨上方左侧「人机工效倾向」、右侧「低后坐力倾向」 | Complete | [本机 Firefox 截图](../../projects/webui/.test-runs/slider-ticks/firefox-directions.png)。在 projects/webui 执行 `python tests/loadout_browser.py`，从零配装、预设改装和参数分析的文字及两端对齐检查通过。 |

| 2026-12-14 滑块读数居中 | 移除标题及重置按钮，读数改为 12px | Complete | [本机 Firefox 验收](../../projects/webui/.test-runs/slider-ticks/firefox-centered.png)确认读数居中并与两侧文案同排。运行 `python tests/loadout_browser.py` 通过三页布局、101 个刻度及提交回归。 |

| 2026-12-14 配装类别选择与缺价核验 | 两行常驻选项和候选报价影响检查 | Complete | [验收记录](price-gap-controls-2026-12-14.md)。三页各 9 种组合与 4 次实库页面验证通过，CLI 1,491 项、覆盖率 95.22%，WebUI 14 项通过。 |

| 2026-12-14 配装条件与游戏属性 | 三组安装选项、弹匣单选、双轴绝对值限制、属性切换、右键菜单及配装禁用名单 | Complete | [表单](../../projects/webui/.test-runs/build-attributes/options.png) 与 [属性](../../projects/webui/.test-runs/build-attributes/stats.png)。本机 2560 × 1440 无头 Firefox 排版检查通过。WebUI 目录运行 `python tests/loadout_browser.py` 验证三页各 27 种选择、边界换算和禁用恢复。WebUI 单测 15 项、浏览器 18 个命令通过。[CLI 结果](../../projects/cli/.test-runs/cp-build-controls-final.log) 1,493 项通过，覆盖率 95.22%。 |

本机目录版本 `tarkov-dev-live-5ae5e6f9f82cc3ea-baseprice-recoil-pct-v1` 的 390 个游戏预设均在双轴整数取整误差范围内，精度估算与快照的最大偏差为 0.014 MOA。独立数据库副本中，指定物品求解和禁用后重算均返回 `OPTIMAL`，第二次未选入已禁用物品。打开已保存记录、切换属性和跳转物品详情验证通过。三个模式分别读取配装专用名单，全局设置未变。两个 wheel 离线构建通过，已核对 WebUI 包内属性文件与脚本。

| 2026-12-14 配装提示与禁用名单页 | 计算时限 0.1–100 秒、仅在未取得严格解时提示、名单独立页签 | Complete | [0.5 秒超时](../../projects/webui/.test-runs/timed-ui/timeout.png)、[正常结果](../../projects/webui/.test-runs/timed-ui/success.png) 和 [名单页](../../projects/webui/.test-runs/timed-ui/management.png)。[CLI 回归](../../projects/cli/.test-runs/cp-subsecond.log) 1,499 项通过，覆盖率 95.22%。WebUI 单测 15 项和 18 个命令的浏览器冒烟检查均通过。 |

从 `projects/webui` 执行 `python tests/loadout_browser.py`，六个表单的时限边界、小数提交、成功及未完成样式、右键菜单和名单管理均通过。在本机数据副本上用无头 Chrome 2560 × 1440 提交同一从零配装请求。设置 0.5 秒时实际返回 `loadout_deadline_exceeded`，约 1.55 秒后页面显示一个黄色提示框。改回 100 秒后返回 `OPTIMAL`，无额外状态行或缺价说明。名单测试在副本中从 5 条增加至 6 条，三模式切换并刷新后仍保留，筛选后重新启用并刷新恢复到 5 条。

| 2026-12-14 同属性替换 | 从零、预设、单件及三类局部组合、悬停及右栏 | Complete | [六组本机计算记录](../../projects/webui/.test-runs/equivalents/matrix.json) 与 [无头浏览器计时](../../projects/webui/.test-runs/equivalents/ui-times.json)。从零、预设实际从提交到显示候选分别为 7.727 和 9.060 秒，两次连续切换并恢复、关闭及点空白收起、详情模式、叶子与分支悬停检查通过。 |

六组分别为 PVE 默认、限定预算并改变偏好、预设、PVP 计入本体、PVE 放宽选项及 PVPS。主任务返回的 elapsedMs 加冻结数据重新载入与候选检索为 6.532–9.734 秒，不计进程启动与界面轮询。额外候选依次为 4、3、30、8、20、4 个。逐项复算两项整数属性、物品唯一性、可用性、预算及整套采购净额。五组 OPTIMAL。PVPS 为 FEASIBLE，存在可能影响同分最低支出的候选缺价。各组均未触及检索上限。`projects/webui` 的 `python -m unittest tests.test_equivalents` 覆盖组合、单件、同分不同属性、共享计价、预算、禁用、过期选择及限时。离线构建已核对脚本及游戏目录分组数据入包。

| 2026-12-14 仅按槽位语义选取组入口 | 删除物品类别回退，保留不同角色嵌套与单件比较 | Complete | [分组规则](../../projects/core/src/tarkov_core/equivalents.py) 和 [回归用例](../../projects/webui/tests/test_equivalents.py)。在 projects/webui 运行 `python -m unittest discover -s tests -q`，22 项通过。Ruff 与 mypy 通过。 |

在当前活动游戏目录上只读遍历 172 个本体的 1,893,579 条候选路径，核对每条路径的分组与逐层取首个同类语义的基准一致。跨类嵌套从 15 个本体降至 12 个，按默认禁用项、默认排除项及祖先冲突过滤后由 14 个降至 11 个。390 套预设中 279 套可直接唯一还原，入口偏差由 9 套降至 0 套，仍有 2 套存在跨类嵌套。其余 111 套未作唯一判定。以上为结构统计，没有逐本体启动求解。

### 2026-12-14 同属性组合逐槽独立检索 · Complete

本次规则取代上文逐层取首个同类语义的旧规则。已占用的显式语义槽都可作为组合根，组外结构固定，无映射位置仍为单件。不同入口各自保留共有方案。[规则](../requirements/contracts/requirement-10-local-webui.md) · [实现](../../projects/core/src/tarkov_core/equivalents.py) · [回归测试](../../projects/webui/tests/test_equivalents.py)

在 `projects/webui` 使用项目虚拟环境运行 `python -B -X utf8 -m unittest discover -s tests -q`，24 项通过。新增场景验证同类和跨类的 A → B → C 可分别替换为 D → F → G、A → D → C、A → H → I，涵盖共有方案、切换恢复、无候选叶子和隔层语义。对 `src/tarkov_optimizer_webui/equivalents.py` 与 `tests/test_equivalents.py` 运行 Ruff check、Ruff format --check、mypy 均通过。

[活动目录验证](../../projects/webui/.test-runs/slot-nesting-20261214/independent-groups.json) 逐路径核对整树样例的入口集合。2,394 条可行路径中，配装禁用过滤后同类 2,359 条、跨类 20 条均保留内外入口。另复跑三个 PVE 跨类完整样例，改动前后两栏各自的候选 ID 集合及共有候选的价格一致。该结果不代表逐路径枚举了全部组合。

### 2026-12-14 GB-01 跨槽替换与 GB-03 预设复用 · Complete

- GB-01 按保留节点上发生变化的槽位识别跨槽替换，同槽单件替换仍交给子入口。[WebUI 回归](../../projects/webui/tests/test_equivalents.py)覆盖同类、跨类和无映射子槽。[PVE 复核](../../projects/webui/.test-runs/gunbuild-review-20261214/gb01-after.json)对同一构造起点的 4 条目标路径逐条固定验证，原先父组全部拒绝，修复后全部通过。常规限时检索显示两套更便宜的物品组合，另两条路径与已展示组合物品及价格相同。保留原有集合去重和时限，未修改 GB-05、GB-06。
- GB-03 [模型回归](../../projects/core/tests/test_loadout_production_solver.py)覆盖两种模型投影。构造玩家无购买资格但已锁定原实例的预设，保留父节点，必需下级单独采购 7 ₽，回收 0 ₽。禁用、排除或无法购买必需下级时均正确判为不可行。当前本机无个人档案，本项使用构造数据验证。
- 分别在子项目运行测试。CLI 使用 `python -B -X utf8 -m pytest -o addopts= --strict-config --strict-markers -p no:cacheprovider --basetemp $tmpBase -q --tb=short $testFiles`，其中 `$tmpBase` 是独立临时目录，`$testFiles` 是 33 个 `tests/test_loadout*.py` 文件的路径。784 项通过，3 条 SWIG 弃用警告。WebUI 使用 `python -B -X utf8 -m unittest discover -s tests -q`，25 项通过。四个改动的 Python 文件均通过 Ruff 检查、格式检查及 mypy。

### 2026-12-14 GB-02 子树锁定警告与 GB-04 根类型校验 · Complete

- [CLI 警告回执](../../projects/webui/.test-runs/gunbuild-review-20261214/gb02-after.json)覆盖中英文 stderr 和 JSON。无效子树锁定在成功结果中报告，混合输入的有效锁定继续执行。根路径 `root` 和单点锁定的语义未变。WebUI 仅补齐测试数据，未修改运行逻辑。
- [活动目录核查](../../projects/webui/.test-runs/gunbuild-review-20261214/gb04-after.json)核对三份本机导出的 5,464 条类型与属性类别。当前 8 条无类型记录均被 PVE CLI 拒绝。27 条近战、16 条 grenade 和 7 条信号弹药均未通过根类型校验。172 条 gun 记录有 9 条无槽，其中 8 条为信号类，均仍可返回零子项结果。没有 weapon 类型记录，保留该类型的显式判真。
- 在 CLI 项目用上节测试命令加入 `test_m3_cli_integration.py`。首次 803 项通过，1 个旧基准样例因未声明根类型失败。补充显式类型后，`test_loadout_production_benchmark.py` 两项均通过，合计 804 项通过。WebUI 用 `python -B -X utf8 -m unittest discover -s tests -q` 复跑 25 项通过。改动文件通过 Ruff、格式检查和 mypy。测试用的目录根节点需显式声明类型，未修改业务数据库。

### 2026-12-14 GunBuild 根物品至少一个槽位 · Complete

根节点要求显式 gun 或 weapon 类型并至少有一个槽位，CLI、整树校验、WebUI 中英文根列表、物品筛选与跳转一致。[逐项核查](../../projects/webui/.test-runs/build-root-audit-20261214/核查报告.md)覆盖三个模式。PVE CLI 拒绝了原有的 9 个零槽位输入；剩余 163 条中 159 条默认结构可变，2 条受默认筛选限制，2 条结构固定。此前 GB-04 的零槽位通过结果已被本次规则取代。

在 CLI 项目按上述配装测试命令运行 33 个 test_loadout 文件和 test_m3_cli_integration，807 项通过，3 条 SWIG 弃用警告。WebUI 运行 `python -B -X utf8 -m unittest discover -s tests -q`，25 项通过。改动的 Python 文件通过 Ruff、格式检查和 mypy，两个 JS 文件通过 Node 语法检查。无数据库转换。旧的零槽位输入无法再用作配装根。

### 2026-12-14 WebUI 三项配装偏好 · Complete

从零配装、预设改装与参数分析首次均为「自动」。以实际求解参数为准，每个 WebUI 任务进入求解阶段后写一次本机 `platform_settings.webui_build_policies`（设置键为 `webui_build_policies`）。保存内容仅有三项类别选择。三模式共享，独立 CLI 仍按原参数规则执行。此前根节点核查中的默认筛选对应旧 WebUI 和直接调用 CLI 的默认值。

- [配置测试](../../projects/core/tests/test_settings.py)与 CLI 集成测试在独立临时库运行 `python -m pytest -o addopts= -p no:cacheprovider --basetemp $tmpBase -q tests/test_settings.py tests/test_m3_cli_integration.py`，22 项通过。
- [WebUI 测试](../../projects/webui/tests/test_webui.py)在项目虚拟环境运行 `python -B -X utf8 -m unittest discover -s tests -q`，27 项通过。一次备份预览临时文件清理断言失败，新库整套复跑通过。实际 CLI 任务覆盖无效请求、无解、参数分析单次保存及同属性预览不更新。独立核对三种命令共 81 种三项参数组合，映射一致。
- [无头浏览器回归](../../projects/webui/tests/build_policies_browser.py)以带 Playwright 的 Python 运行 `python -B -X utf8 tests/build_policies_browser.py`，2560 × 1440。两次独立服务共用临时库，通过初始值、未提交编辑、跨表单、切换模式、刷新、重启、具体弹匣不继承及求解恢复全自动验证。未修改用户数据库中的偏好。Ruff、格式检查、后端 mypy 及三份 JS 的 Node 语法检查通过。

### 2026-12-14 同属性替换按节点选择物品 · Complete

按点击位置的候选物品去重。每次求解只接受已证明最低支出的完整组合，再排除这件物品在该位置的全部候选边。更换组内节点保留上级及已占用的其他分支。下级调整从子项入口进入，跨槽案例也迁到原子项入口。当前项使用手选结构的实际价格。右栏接口 `panels[].options[]` 从 `items[]` 改为 `itemId`，旧页面需要刷新。原始结果、数据库和已保存方案无需迁移。

- 在 `projects/webui` 运行 `python -B -X utf8 -m unittest discover -s tests -q`，31 项通过。覆盖 30 个下级组合占一个根物品名额、同类与跨类独立替换、保留手选兄弟项、共享批次、预算、冲突与恢复。Ruff、格式检查、后端 mypy 和前端脚本语法检查通过。
- [六组冻结记录回放](../../projects/webui/.test-runs/node-choices-20261214/matrix.json)涵盖三模式、预算和预设改装，验证每个列表 itemId 唯一、价格升序、两项整数属性及最终物品唯一性。含重新加载的检索耗时 1.032–1.563 秒，均未触及检索上限。[跨槽回放](../../projects/webui/.test-runs/node-choices-20261214/cross-slot.json)中原有 4 条可行目标路径都能在子项入口找到相应物品及最低价格，另 2 条受原有筛选限制。
- 在 2560 × 1440 无头浏览器运行 `python -B -X utf8 tests/equivalents_browser.py` 和 `python -B -X utf8 tests/build_policies_browser.py`。独立测试库验证每行只显示一个物品、切换根时自动选最低价下级、手动调整、回看价格、切换回去和恢复原方案，以及原有三项偏好保存。

### 2026-12-14 GunBuild 计算后保存与导出 · Complete

计算命令不再接受保存和导出参数。新增 [loadout save / export](../../projects/core/src/tarkov_optimizer_cli/loadout_output.py)，从新版 JSON 文件或标准输入处理已完成的结果。新旧参数对照及调用示例见 [CLI 说明](../../projects/cli/README.md#计算后的配装操作)。WebUI 使用已完成任务和当前预览标识，结果底部的三个操作共用 CLI 的保存与导出逻辑。原有数据库记录无需转换。旧脚本需移除求解参数中的保存和导出标志，旧无摘要 JSON 不作为新命令输入。

- CLI 配装及集成测试 807 项通过，3 条 SWIG 弃用警告。手工重价的预算授权移至保存后，相关用例及生产适配器 190 项通过。最终复测 150 项通过，覆盖独立输出、幂等、拒绝篡改、冻结版本变化、原始记录派生、整次分析及单点保存。命令为 `python -B -X utf8 -m pytest -o addopts= -p no:cacheprovider --basetemp $tmpBase -q $testFiles`，使用独立临时目录，全组包含 test_loadout*.py 与 test_m3_cli_integration.py。
- 在 WebUI 子项目执行 `python -B -X utf8 -m unittest discover -s tests -q`，31 项通过。[任务矩阵](../../projects/webui/.test-runs/command-matrix.json)通过 31 个命令，含从已完成的任务保存再重价、替代和导出。[六组原始与同属性预览复验](../../projects/webui/.test-runs/post-solve-20261214/matrix.json)核对三模式、预算、预设、含本体计价的选中方案和成本。
- [无头浏览器验收](../../projects/webui/tests/equivalents_browser.py)使用独立样本、2560 × 1440，运行 `python -B -X utf8 tests/equivalents_browser.py`。确认求解前没有输出控件，成功后三个按钮紧靠技术详情上方。两种下载均包含手选方案且不自动入库。保存后新增一条记录，操作过程仅提交一次主任务。偏好重启测试仍通过。Ruff、格式检查、相关 mypy 与 JS 语法检查通过。

### 2026-12-14 GunBuild 当前方案详情与原文导出 · Complete

取代上一节所述的底部三按钮布局。「保存结果」位于「简要 / 详细」属性切换左边。默认折叠的[详情](../../projects/webui/src/tarkov_optimizer_webui/frontend/js/build-details.js)独立选择 Json / Markdown、简要 / 详细。导出和复制都使用当前正文，切换同属性方案或恢复时重新加载所选内容。简要 JSON 仅保留完整结果中的相关字段，无法用于事后保存。游戏属性文件已移至 CLI 包，WebUI 和 [Markdown 格式化](../../projects/core/src/tarkov_optimizer_cli/loadout_display.py)共用。没有数据库变动。

- 在 WebUI 运行 `python -B -X utf8 -m unittest discover -s tests -q`，31 项通过。无头 Chrome 2560 × 1440 执行 [同属性与详情验收](../../projects/webui/tests/equivalents_browser.py) 及偏好重启测试。验证初始折叠、按钮对齐、连续两次更换、手动恢复、四种正文、下载字节与传入复制接口的文本一致。复制接口在测试页中被替代，未读写系统剪贴板。[合成测试界面](../../projects/webui/.test-runs/build-details-20261214/detail.png)
- [六组本机记录对照](../../projects/webui/.test-runs/build-details-20261214/comparison.json)覆盖 PVE、PVP、PVPS 和预设。将实际前端属性函数与 Markdown 逐项比对，每组 10 项一致，核对 86 个结构节点的 ID、价格和摘要字段。
- CLI 独立临时库运行 `python -B -X utf8 -m pytest -o addopts= -p no:cacheprovider --basetemp $tmpBase -q tests/test_m3_cli_integration.py`，15 项通过；随后新增并单独通过多预算点生成两套不同结构的导出测试。CLI、WebUI wheel 均已离线构建，检查共享属性文件仅入包一次。相关 Ruff、mypy 和 JS 语法检查通过。

### 2026-12-14 从零配装计价、精确 ID 检索与详情默认值 · Complete

从零配装默认计入本体价格，时限 30 秒。「已拥有本体」默认未选，对应 CLI 的 `--root-owned`。旧脚本应删除 `--include-root`，需要仅计配件时显式加 `--root-owned`。不改写原记录。三个页面的本体、必须包含与排除物品支持完整 ID 严格匹配，保留名称检索。保存按钮改为 30 像素高。详情默认折叠，首次展开为 Markdown 简要。

- CLI 使用项目虚拟环境、独立临时库运行 `python -B -X utf8 -m pytest -o addopts= --strict-config --strict-markers -p no:cacheprovider --basetemp $tmpBase -q --tb=short $testFiles`，test_loadout*.py 及 test_m3_cli_integration.py 共 808 项通过，3 条 SWIG 弃用警告。覆盖本体价格与预算、派生与重新计价。
- WebUI 的 `python -B -X utf8 -m unittest discover -s tests -q` 共 31 项通过。[无头浏览器](../../projects/webui/tests/equivalents_browser.py)验证三页面九个输入框的名称、完整 ID、截断、大小写、空格及不存在 ID 场景。合成库中默认支出 897 ₽，勾选后 120 ₽，差值恰为本体 777 ₽。保存、导出、恢复及偏好重启测试通过。[结果区截图](../../projects/webui/.test-runs/build-defaults-20261214/detail.png)。Ruff、格式检查、相关 mypy 及 JS 语法检查均通过。

### 2026-12-14 独立头部兼容工作区与已保存配装 · Complete

头部兼容使用 `#/head`。替换与重价移至 `#/results?tab=substitute` 和 `#/results?tab=reprice`，可携带 `resultId`。此前指向这三个配装子页的书签需改用新地址。WebUI 只保存和列出具体配装，参数分析可以保存单点；市场与整次分析保留导出。旧记录未迁移或删除，独立 CLI 仍可访问。已保存配装复用当前方案的四种详情视图，详细 JSON 保留原记录封装。指定路径导出按当前文本校验，拒绝覆盖。

- 在 `projects/webui` 运行 `python -B -X utf8 -m unittest discover -s tests -q`，32 项通过，包含历史分析保留、保存单点、详情导出及文件一致性检查。[命令矩阵](../../projects/webui/.test-runs/command-matrix.json)使用 `tests/check_command_matrix.py --browser`，31 个命令及浏览器流程通过，[七个侧栏工作区与历史导航](../../projects/webui/.test-runs/sidebar-notch/evidence.json)共 10 项通过。
- 在无头 Chrome 2560 × 1440 运行 `tests/equivalents_browser.py`、`tests/loadout_browser.py` 和 `tests/build_policies_browser.py`。检查来源方案继承、按钮间距、复制接口文本、真实文件导出、默认设置及导航。相关 Ruff、mypy、Node 语法检查通过。[合成记录界面](../../projects/webui/.test-runs/workspaces-20261214/saved.png) · [头部兼容工作区](../../projects/webui/.test-runs/workspaces-20261214/head.png)

### 2026-12-14 GunBuild 云端后台性能实测 · Complete

云端 2 vCPU 实例直接拉取公开数据并建库，7 次串行求解均返回可行结果，2 次证明完整最优。三模式同一基准耗时 25.25 至 25.81 秒，峰值 RSS 269.69 MiB。[测试条件、指标和复测命令](gunbuild-cloud-2026-12-14.md)。本次范围为独立工作进程，未部署公网服务。

### 2026-12-14 GunBuild 缺价三档和结构复验 · Complete

修复缺价方案结构图和预设采购节点丢失。CLI 配装与集成 809 项、WebUI 32 项及 14 组无头表单验证通过。云端同步 112 个文件，按关闭策略运行 6 次从零任务，均在有报价的范围内证明最优。[测试记录与复测命令](gunbuild-cloud-2026-12-14.md#2026-12-14-关闭缺价参与后的复测)。

### 2026-12-14 GunBuild 公网试用版 · Complete

移除有价范围最优的常规成功提示。本机 WebUI 单元测试 32 项、无头浏览器 14 组通过，保留原有导航、保存、导出及 JSON 详情。独立[试用版部署说明](../migration/archive/gunbuild-trial-review-20261216.zip)和[公网浏览器用例](../migration/archive/gunbuild-trial-review-20261216.zip)覆盖两页切换、真实求解、同属性替换、两档 Markdown、模拟复制目标、跨标签页隔离和刷新重置。[页面验收图](../../projects/cli/.test-runs/gunbuild-cloud-20261214/public-page.png)。

公网首页和目录响应 200、no-store，停用的页面和通用 API 返回 404。最终试用服务 active、enabled，部署文件与发布包一致。运行库与发布快照逐字节相同，完整性检查 ok，用户配置、档案、结果、导出和交付表均为空。HTTP 未加密，程序不保留访问日志。

### 2026-12-14 GunBuild 公网试用版图标与桌面布局 · Complete

仅更新 [公网试用版](../migration/archive/gunbuild-trial-review-20261216.zip)。删除顶部重置说明，瞄具与基座、弹匣默认不安装，消音器默认自动。服务器端逐个请求并比对 3,435 个 WebP 资源，163 个可选本体和 2,314 个配件全部覆盖。[公网浏览器验收](../migration/archive/gunbuild-trial-review-20261216.zip)验证初次加载、刷新与新标签默认值、实际提交参数及图片解码，结果树 13 张、替换面板 3 张、禁用名单 1 张。替换后 Markdown 和两档复制内容验证通过，运行库仍与发布快照一致。

本次按用户要求对公网版做一次性尺寸核对。在 960×540、1024×576、1152×648、1280×720、1366×768、1600×900、1920×1080、2560×1440 和 3840×2160 下检查七层长名称合成树与公网真实结果。收窄深层缩进并调整栏宽后，页面无横向滚动，节点名称、价格和标签未裁切。默认折叠进阶选项时，720 像素及以上高度可直接看到计算按钮，更低窗口可向下滚动。本机 WebUI 未改动。

### 2026-12-14 GunBuild 试用版默认禁用名单 · Complete

[试用版默认名单](../migration/archive/gunbuild-trial-review-20261216.zip)按游戏 ID 与本机配装禁用名单核对，5 项完全一致。[公网无头验证](../migration/archive/gunbuild-trial-review-20261216.zip)确认实际提交排除项、临时增删、模式切换、独立标签页和刷新恢复均通过。服务端发布内容与构建包一致，访客设置与结果表均为空。本机原始名单未修改。

### 2026-12-14 GunBuild 试用版静态资源缓存与目录分批加载 · Complete

公网首页使用 ETag 重新校验，公共目录、样式、脚本与图标使用内容版本地址和一年缓存期。3,435 个图标映射为 3,367 个独立资源。目录压缩后首批 35,092 字节、391 项，后台补齐 5,071 项。启动前核对两批合并后与原目录一致。求解与比较接口保持 no-store，进度流与预览数据压缩传输。

[浏览器测试](../migration/archive/gunbuild-trial-review-20261216.zip)以独立无头 Chrome 环境测量。表单可操作时间从[优化前](../../projects/cli/.test-runs/gunbuild-cloud-20261214/trial-cache-before.json)首次 5,683 ms、正常刷新 4,180 ms，变为[第一轮](../../projects/cli/.test-runs/gunbuild-cloud-20261214/trial-cache-final.json)首次 2,248 ms、刷新 450 ms 和[第二轮](../../projects/cli/.test-runs/gunbuild-cloud-20261214/trial-cache-repeat.json)首次 2,099 ms、刷新 455 ms。两轮刷新和同一浏览器新标签均确认 17 个样本图标、目录、JS 和 CSS 网络传输为零，首页仍校验。公网耗时会波动，表单可用时间不含全部搜索数据及图片解码。

[公网功能验收](../migration/archive/gunbuild-trial-review-20261216.zip)通过真实求解、同属性切换、切回原方案无新增请求、Markdown 与页面隔离检查。运行库与只读发布快照一致。Ruff 与 Node 语法检查通过。本机 WebUI 未修改。

### 2026-12-14 公网试用版对齐本机 WebUI 与标准 16:9 验收 · Complete

公网版从本机 WebUI 提取页面框架、导航高亮、表单、标题、标签与结果组件。样式以未改动的桌面 CSS 为基础，仅在公网窗口小于 1360 像素时追加紧凑规则。左侧仅保留枪械配装，内部仅保留从零配装和配件禁用名单。顶栏支持三模式、物品语言及两个子页的链接复制。无关页面、存档、导出、JSON 详情和本机关服入口不开放。本机 WebUI 未修改。

在 [试用版项目](../migration/archive/gunbuild-trial-review-20261216.zip)运行 `python -B verify_layout.py http://192.0.2.10`。2560 × 1440 下对照隔离的本机 WebUI 和线上版本，从零页 20 个、禁用名单页 16 个元素的位置、宽高、字号、颜色、内边距与间距均相同。侧栏 234 px、设置栏 400 px、间隔 20 px、结果栏 1066 px。[比对数据](../../projects/cli/.test-runs/gunbuild-cloud-20261214/layout-parity.json) · [从零配装](../../projects/cli/.test-runs/gunbuild-cloud-20261214/desktop-trial-optimize.png) · [禁用名单](../../projects/cli/.test-runs/gunbuild-cloud-20261214/desktop-trial-blocked.png)

运行 `python -B verify.py http://192.0.2.10`。修正小尺寸顶栏、深层节点和替换浮层缩放定位。960×540 至 3840×2160 共 14 种标准 16:9 分辨率，禁用名单、真实求解结果和同属性替换面板共 42 组布局检查通过。短窗口保留纵向滚动。[实测数据](../../projects/cli/.test-runs/gunbuild-cloud-20261214/trial-widescreen.json)。默认禁用项、物品语言、图标、Markdown、预览、跨标签页隔离和刷新重置通过。链接复制在隔离模拟剪贴板核对，停用页面及通用 API 返回 404。部署文件与发布包一致，服务已启用，用户设置和结果表为空。

### 2026-12-14 本机同属性替换即时预览 · Complete

先完成本机审阅和验收。接口提供展示数据，选择时同步预览，核对期间锁住页面内所有替换与旧结果输出。32 项测试、延迟与失败浏览器用例、偏好和 14 组缺价回归、类型检查和离线打包均通过。[验收记录](immediate-preview-2026-12-14.md)

### 2026-12-14 公网试用版同属性即时预览 · Complete

本机验收通过后发布。公网用户选择时立即更新结构和支出，核对期间锁定再次替换和正文复制。公网浏览器阻塞请求、失败回滚、重试、签名选项确认、缓存恢复和 42 组布局检查通过。[发布验收记录](immediate-preview-2026-12-14.md)

### 2026-12-15 公网替换预热可行性验证 · Complete

隔离基准测试完成，线上服务未变。32 次预热替换返回内容与冷启动对照一致。推荐的公共投影方案在 8 次对照中平均从 2.763 秒降至 0.369 秒。测试范围、进程隔离与生产接入前待验证项见[实验记录](gunbuild-warm-process-2026-12-15.md)。

### 2026-12-15 公网试用版预热与一次性请求进程 · Complete

本机 CLI 1,527 项、覆盖率 95.07%，WebUI 32 项。独立故障测试和 30 分钟 1,200 次替换通过后发布。正式服务三模式共 12 次替换平均 367 ms。公网 PVE 点击至解锁平均从 3.32 秒降到 0.92 秒。复查部署文件、只读库、请求进程回收和访客表，通过。[审阅、验收与上线记录](gunbuild-warm-acceptance-2026-12-15.md)

### 2026-12-15 公网首次求解预热可行性验证 · Complete

完成 8 组 24 次隔离对照。基准五组平均从 10.23 秒降至 8.02 秒，附加只读版本终检优化后为 7.06 秒。除耗时字段外结果一致。仅验证可行性，未上线。[实验及复测方法](gunbuild-initial-warm-2026-12-15.md)

### 2026-12-15 公网首次求解方案 C 与独立子项目 · Complete

[公网子项目](../migration/archive/gunbuild-trial-review-20261216.zip) 显式依赖 CLI 与 WebUI。CLI 1,531 项通过，覆盖率 95.07%。WebUI 32 项和子项目 8 项通过。版本变化、断连、崩溃、115 秒超时以及 30 分钟共 150 轮首次求解与替换验收通过后部署。线上 3,537 个运行文件与验收版本一致，14 张非公开表为空。三模式首次求解服务端均值 10.28 秒降至 7.12 秒，公网显示均值 11.34 秒降至 7.57 秒。[审阅与验收](gunbuild-scheme-c-2026-12-15.md) · [计时记录](benchmarks/gunbuild-scheme-c-2026-12-15.json)

### 2026-12-15 GunBuild 候选范围、双语复制与有价参数分析 · Complete

163 个起点共覆盖 2,498 个物品和 53 个类别。三种 CLI 命令共 12 个范围外参数用例被正确拒绝。三模式 16,392 条跳蚤行情与原始快照逐项匹配。参数分析改为先合并可用路线，再排除缺价采购并独立复验。CLI 1,538 项通过，覆盖率 95.08%。WebUI 32 项和 31 个命令入口通过。试用版已上线，四个筛选控件、双语复制、页面隔离与 42 组布局检查通过。[诊断和验收](gunbuild-filter-2026-12-15.md) · [逐项缺价明细](benchmarks/gunbuild-prices-20261215.csv)

### 2026-12-15 候选等价性及参数分析性能诊断 · Complete

核对全局结构范围及 163 个起点，逐起点 45,990 个图可达组合中有 167 个不能组成合法结构。临时副本测量原模型、紧凑计价、预算证明复用和一次性读取预设的开销。PVE 双轴实验 49 个实际探测点全部完成证明及独立复验。仅为诊断，未更改运行程序或部署。[分析与实验边界](gunbuild-scope-performance-20261215.md) · [计时汇总](benchmarks/gunbuild-scope-performance-20261215.json)

### 2026-12-15 单独扫描权重的可行性核查 · Complete

同一公开样例、100 秒时限下，正式版仅分析权重时三模式均未证明所有边界。两个纯性能实验在 29.57 秒和 40.63 秒完成 101 个刻度的区间证明，与分别耗时 69.11 秒和 91.79 秒的逐点计算所得最高评分完全一致。仅诊断，未发布功能。[口径与计时](weight-only-20261215.md)

### 2026-12-15 本体筛选发布与本机权重轴验收 · Complete

公网与本机的两个物品条件均排除全部 163 个本体。两轴采用二分区间证明。权重轴在三种模式基准样例及 PVE 全自动组各证明 101 个刻度，最高评分与逐点计算全部一致。本机 WebUI 实测 32.43 秒和 41.63 秒。预算轴仅完成实现，按要求不做功能测试。[范围及实测](weight-axis-release-20261215.md)

### 2026-12-15 本机正式版按本体筛选与独立机械瞄具开关 · Complete

仅更新本机正式版。按本体检查合法路径和必填槽位的联合补全，缓存目录结构索引。无本体时保留 2,335 个非本体物品，当前「必须包含」扣除禁用后有 2,330 件。独立逐路径补全核对 163 个本体和 45,660 个非本体组合，差异为零。加上本体共 45,823 个组合，与[完整结构核查](gunbuild-scope-performance-20261215.md)一致。两个进阶类别框均有 32 类。101 件非机械瞄具、223 件直属弹匣均有排序值。130 件机械瞄具由独立开关控制，默认不参与计算。

在 `projects/webui` 运行 `.venv/Scripts/python.exe -m unittest discover -s tests` 通过 38 项。运行 `python tests/loadout_browser.py`、`python tests/build_policies_browser.py` 和 [实库副本基准](../../projects/webui/tests/build_choices_browser.py) `python tests/build_choices_browser.py`，无头 Chrome 2560 × 1440 通过。三表单各 54 种控制组合，另核对指定机械瞄具冲突提示、勾选后保留已选非机械瞄具、切页恢复默认、保存偏好和禁用。实库副本提交一次指定两件物品的从零配装，结果包含两项且未选入机械瞄具，返回可行方案。单项结构可达不保证组合及经济约束可行。

结构索引 5 次构建中位数 144.84 ms，缓存命中中位数 3.72 ms。浏览器核对 9,794 条非机械瞄具和 1,030 条直属弹匣候选。两列表展开时切换 163 个本体，同步 DOM 更新中位数 0.9 ms、P95 1.3 ms。最大候选集 587 件，两个物品框共 100 次查询，中位数 1.6 ms、P95 2.9 ms、最大 32 ms。不计图标下载、绘制和求解时间。

CLI 配装回归初跑 818 项中 814 项通过。两项沙箱阻止的硬链接导出在隔离目录复跑通过，结构复验测试改用真实投影对象后通过。最终针对求解器、适配器和结构验证的 158 项通过。另有一项独立的预算轴测试 `test_duplicate_integer_budget_coordinates_reuse_the_cached_point_solve` 未通过，空目录桩预期 4 次求解，区间证明复用后实测 2 次。本次未改预算轴及其断言。

### 2026-12-15 本机正式版候选列表折叠与搜索弹窗 · Complete

在 `projects/webui` 运行 `python tests/loadout_browser.py`、`python tests/build_policies_browser.py` 和 `python tests/build_choices_browser.py` 通过。三种表单分别核对两个列表的独立折叠、弹窗居中、名称与 ID 搜索、禁用项、跨搜索词暂选、未改选时完成、取消与关闭、显式清空、折叠后提交及偏好恢复。实库副本遍历 163 个本体检查排序。另以无头 Chrome 2560 × 1440 实测，样例弹窗 820 × 770.5，中心为 (1280, 720)。78 条瞄具与 24 条弹匣候选逐项对应原列表，图标单击后完成可同时提交两项。各 50 次搜索的同步处理 P95 分别为 3.9 ms 和 1.9 ms，不含绘制时间。仅涉及本机前端、测试与文档。

### 2026-12-15 本机正式版候选弹窗网格 · Complete

瞄具与弹匣弹窗均采用四列卡片，原表单仍可折叠。在 `projects/webui` 运行 `python tests/loadout_browser.py` 通过三表单交互、搜索补位及完成回写测试。无头 Chrome 2560 × 1440 实库副本中，78 张瞄具卡片和 24 张弹匣卡片逐项对应原列表。弹窗居中，尺寸为 1024 × 895，首屏完整显示 4 × 3 张，搜索最后一项后自动补至左上角，保留原暂选，完成后表单同时提交两项。Node 语法检查与测试文件 Ruff 检查通过。

### 2026-12-15 本机正式版候选列表默认折叠 · Complete

在 `projects/webui` 运行 `python tests/loadout_browser.py` 和 `python tests/build_policies_browser.py` 通过。三个配装表单的瞄具、弹匣候选列表首次安装及重新安装时均折叠，点击「展开」可见。恢复已保存的安装偏好时列表仍折叠，网格弹窗可直接打开并回写。Node 语法与 Ruff 检查通过。

### 2026-12-15 本机正式版仅弹窗选择与双向排序 · Complete

已移除内嵌候选列表和展开控件。三个配装表单均只在打开弹窗时创建卡片，标题与箭头可点击，选中项为静态文本。在 `projects/webui` 运行 `python tests/loadout_browser.py`、`python tests/build_policies_browser.py`、`python tests/build_choices_browser.py` 通过。实库副本对 163 个本体逐项核对 9,794 条瞄具和 1,030 条弹匣候选的升降序、禁用状态、箭头及范围。搜索和排序保留暂选，点击完成后可合并提交。Node 语法检查和测试文件 Ruff 检查通过。

### 2026-12-15 本机权重滑块步长 0.1 · Complete

三个表单的范围仍为 −10 到 +10，默认 0。参数分析按 201 个刻度计算。点编号改为从 0 至 200 的顺序编号，旧分析记录及其原始编号不变。按旧编号选择新分析点的脚本需从当次结果按 slider 读取 pointIndex。未修改正式数据库或服务器。

在 `projects/webui` 运行 `python tests/loadout_browser.py`，从零配装 201 档逐项核对，三个表单从 +3.8 前进一格均显示 +3.9、权重千分值 4798。三个权重相关 WebUI 服务测试通过，包含全部 201 个刻度、当前点 139 和单点保存。CLI 的参数分析、仓储与请求合同测试合计 200 项，初跑和定向复测合计 199 项通过，含 201 点 SQLite 回读。剩余一项为上文已记录的预算轴重复坐标调用次数断言，实测 2 次、预期 4 次。本次未变更预算轴行为。变更文件的 Ruff、CLI mypy 与前端语法检查通过。

### 2026-12-15 本机排序文字悬停反馈 · Complete

在 `projects/webui` 运行 `python tests/loadout_browser.py` 和 `node --check src/tarkov_optimizer_webui/frontend/js/build.js` 通过。无头 Chrome 用 `CSS.forcePseudoState` 验证两个弹窗的排序文字。默认透明背景、无边框、无内边距，继承原字体。悬停由 #b4b2ac 变为 #7adadd 并显示下划线，尺寸不变，移出恢复原样，单击切换升降序。

### 2026-12-15 本机配装进阶选项精简 · Complete

在 `projects/webui` 运行 `python tests/loadout_browser.py` 通过。无头 Chrome 实测从零配装中「允许安装机械瞄具」紧接「已拥有本体」下方，三个表单均无指定的四段说明。勾选提交、时限校验和缺价结果提示逻辑保持不变。Node 语法检查、测试文件 Ruff 检查及格式检查通过。

### 2026-12-15 本机预设改装单框选择 · Complete

「预设改装」合并为单一预设入口，复用四列网格与搜索。在 `projects/webui` 运行 `python tests/loadout_browser.py`、`python tests/build_policies_browser.py`、`python tests/build_choices_browser.py` 与 `python tests/equivalents_browser.py` 通过，最后一组临时下载在沙箱外复验。Node 语法、Ruff 和 choices.py 的 mypy 检查通过。无头 Chrome 2560 × 1440 使用活动数据库副本核对 232 个默认预设，163 个可改装，其余 69 个展示但禁选。预设无独立缓存图标时显示本体图标。核对跨模式保留选择、深链接自动定位、12 个部位加载及更换预设后成功提交并返回结构树。需重启旧本机服务以加载新增目录字段。

### 2026-12-15 本机默认预设候选筛选 · Complete

本机 WebUI 的默认预设接口只返回合规、未禁用且有合法可达非弹药配件的枪械默认预设，额外排除护甲、胸挂、头盔及火箭发射器。中英文目录均为 163 项，移除 68 个非枪械预设和 1 个火箭发射器预设。未改动原始目录。在 `projects/webui` 运行 `python tests/loadout_browser.py`、Ruff、mypy 和 Node 语法检查通过。实库副本无头浏览器核对 163 张卡片全部可选，按 69 个排除项的名称、预设 ID、本体 ID 搜索合计 207 次均无结果。已复验有效与排除项链接、跨模式切换和实际提交。

### 2026-12-15 从零配装同步到公网试用版 · Complete

已更新 [本地试用项目](../migration/archive/gunbuild-trial-review-20261216.zip) 和 公网测试页。仅同步从零配装，服务仍只提供从零配装和配件禁用名单两个页面。默认消音器自动、瞄具与弹匣不安装、机械瞄具不勾选。共享代码按当前版本打包，不开放默认预设、参数分析、档案、保存或导出入口。

在 `projects/gunbuild-trial` 构建得到 106 个文件的发行包，SHA-256 为 `0c3de42152ae3375bf1ef0f48e148840eb393f4500d70b46559963fa0447d13a`。8 项包与隔离测试通过。候选目录和安装目录的 3,539 个文件一致，沿用原公开数据库、5 项禁用名单和 systemd 单元。旧版 `trial-sample-8` 保留，新版 `trial-sample-9` 在空闲时切换，17 秒就绪，服务 active、enabled。数据库逐字节一致，启动检查 14 张非公开表为空。

服务器私有网络运行 [三模式验收](../migration/archive/gunbuild-trial-review-20261216.zip)，PVE、PVP、PVPS 均为 OPTIMAL，首次计算分别 7.58、6.82、7.35 秒，均有 5 个替换面板。本地候选页与公网页分别运行 `tests/verify_layout.py`，2560 × 1440 下与正式版的 36 项对照均无差异，核对 163 个本体、2,335 件全局候选、9,794 个瞄具和 1,030 个弹匣组合。公网 `tests/verify.py`、`tests/verify_selection.py`、`tests/verify_cache.py` 通过。两弹窗同时指定物品及 +3.9 真实提交返回 FEASIBLE，包含两项且无机械瞄具。刷新及重开时脚本、样式、目录和图标均命中缓存。本次未更改工作进程生命周期，未重跑半小时压力测试。

## 2026-12-15 跳蚤分析移除跨模式比价

移除物品及保存配装的跨模式比价、关联筛选和命令。旧链接按通用未知页签规则进入单模式行情。既有数据未改写。需求 4 转为历史记录，当前合同见需求 9、10。

- CLI 在独立测试目录运行 `tests/test_market*.py` 和 `tests/test_m7_integration.py`，90 项通过。覆盖拒绝旧命令和筛选、四种参考价、最低价格过滤和独立的最近最低价列。
- WebUI 运行 `python -B -m unittest discover -s tests -p "test_*.py"`，38 项通过。运行 `python -B tests/check_command_matrix.py`，30 个任务接口全部通过。
- 2560 × 1440 无头 Chrome 在独立临时库加载本地目录和 PVE 报价样本。以 Water 查询，行情返回 10 条，差价返回 2 条，旧比价链接回到行情。核对两个页签、四个参考价选项、默认 24 小时均价和差价独立计价控件。

## 2026-12-15 头部兼容按槽位装配 · Complete

本机 WebUI 的 `#/head` 改为耳机、头部、面部、眼部四个穿戴位置和按装配路径展开的附件槽。物品查询可带入独立装备。候选基于当前目录本地判断，列出与保留装备的冲突。原批量校验表单已移除，CLI 和任务接口保留。无需转换数据。四张空槽图案来自用户提供的 equipment-cutouts 透明 PNG，在本机用 CSS 遮罩着色。

- 在 `projects/webui` 运行 `.venv/Scripts/python.exe -m unittest discover -s tests -q`，40 项通过。新增分类、预设排除、槽位过滤、环路和冲突关系测试。Ruff、改动后端模块 mypy 和前端 Node 语法检查通过。
- 运行 `python tests/head_browser.py`，2560 × 1440 无头 Chrome 在当前本机目录验证耳机 23、头部 151、面部 127、眼部 40 件。四个空槽资源加载成功，装备后切换为物品图标，卸下后恢复。验证三级附件、同槽替换、下级清除、禁选、逐件冲突提示、类别和槽位互斥、模式切换与物品查询带入。未对照游戏客户端。
- 运行 `python tests/equivalents_browser.py` 和 `python tests/loadout_browser.py`，跨工作区导航、配装详情和导出等回归通过。间距断言按实际按钮数量逐对检查。
- [四槽空白状态](../../projects/webui/.test-runs/head-20261215/empty.png) · [逐层组装](../../projects/webui/.test-runs/head-20261215/extensions.png) · [冲突提示](../../projects/webui/.test-runs/head-20261215/conflicts.png)

## 2026-12-15 单模式行情参考价计算方式

原「比较依据」改为「参考价计算方式」，只在「单模式行情 → 进阶选项」显示。保留 `basis` 参数和默认值 `avg24h`。差价分析仍使用独立的跳蚤计价依据。无需转换数据。

- 在 `projects/webui` 对 `market.js`、`schema.js` 和 `tests/browser-smoke.cjs` 运行 `node --check`，均通过。页面测试新增控件位置、名称、默认值和选项检查。
- 在本机库的临时副本上用 2560 × 1440 无头 Chrome 验证控件默认折叠，展开可见，再折叠后四个选项均能正确提交。PVE 的 600 毫升瓶装水依次返回 21,628 ₽、15,888 ₽、历史缺失、15,169 ₽，最近最低列均为 15,888 ₽。
- 手续费诊断未修改出售逻辑。当前库 `economy_fees` 为 0 条。上述物品默认 1 件时缺少基础价值，手动指定目录基础价值 2,450 ₽ 后返回手续费 2,413 ₽、净收入 19,215 ₽。未提供手续费时，详情页仍把毛收入显示在扣费后列。PVE 默认报价转售 3,169 条记录中可计算跳蚤出售收益的记录为 0。

## 2026-12-16 单模式行情默认最近最低价

「参考价计算方式」移除 24 小时均价，保留最近最低价（默认）、稳健历史价和获取成本。CLI 原 `market radar --basis avg24h` 调用需删除该参数或改为 `--basis last_low`。其他模块和获取成本内部计价不变。未改动已存数据。

- CLI 行情命令、合同、服务与统计测试合计 66 项通过，Ruff 检查通过。验证了旧参数被拒绝，只有均价时默认参考价保持缺失。
- WebUI 的 `tests.test_webui.ContractTest` 4 项通过。2560 × 1440 无头 Chrome 在本机库临时副本验证三个选项。进阶选项折叠时默认提交 `last_low`，PVE 600 毫升瓶装水参考价和最近最低价均为 15,888 ₽，该快照均价为 21,628 ₽。

## 2026-12-16 公网试用站访问统计

北京时间 00:18 上线。按本次授权替代原先关闭访问记录的约定。私有统计库保留直连 IP、时间、功能、HTTP 状态、处理结果及耗时，按 30 天滚动清理，容量不足提前淘汰。计算参数、结果、原始网址和请求头不留存。查询见[试用站说明](../migration/archive/gunbuild-trial-review-20261216.zip)。

- 在 `projects/gunbuild-trial` 执行 Ruff 检查及格式检查、构建、11 项 unittest 和离线 `tests/verify_layout.py`，全部通过。2560 × 1440 无头 Chrome 两页共 36 项布局无差异。验证空正文事件、来源 IP、缓存重验、流式失败、断连、隐私过滤、重启清理和队列溢出。
- 候选服务在服务器私有网络独立测试，7 次请求统计与预期相符，退出后第 8 条已提交。仅发布 HTTP 服务、统计模块、报表、页面、脚本和 systemd 单元。其余依赖与目录数据沿用原线上版本，逐项比对通过。测试锁文件未进入正式版。
- 服务 active、enabled，目录 0700，统计库 0600。公网 HEAD 返回 200，使用 `scripts/usage.ps1 -Hours 1 -Recent 10 -Json` 读回 1 条对应 IP 记录，首页 PV 0、丢弃 0。未在生产发起计算。重启使旧页面的替换签名失效，需要刷新后重新计算。

## 2026-12-16 合并跳蚤行情与差价，修复出售手续费

本机市场页改为上方整行查询和进阶条件、下方合并行情表。按物品查看报价，展开可查独立路线。显示模式小、中、大分别为 13 px 纯文字、38 px 图标和 68 px 图标。浏览器默认选中号。两个原页签链接均进入合并页，独立差价命令仍可用。

物品详情和市场转售都默认按最近最低价计算。稳健历史价使用完整时间区间，样本不足保留空值。CLI 出售口径改用 `--sale-price-basis`，采购计价不再隐式指定售价。WebUI 移除手输售价框，CLI 保留手工报价。已发布手续费记录缺少基价时，使用同一目录版本的正整数基础价值。未更改数据库结构或改写历史结果，旧分析需重新运行才能使用新口径。

- 从 `projects/cli` 执行 `test_cli.py`、`test_m7_integration.py`、`test_economy_evidence.py`、`test_economy_sell.py` 和全部 `test_market*.py`，189 项通过。Ruff 与 mypy 对 9 个涉及的 Python 文件通过。PVE 本机快照 3,169 条报价中有 2,706 条可计算跳蚤转售收益。测试覆盖稳健历史价可用及缺失、无报价物品、多路线和门槛筛选。
- 从 `projects/webui` 执行 `python -B -m unittest discover -s tests -q`。首次独立配装用例失败，单项与完整复跑均通过，完整结果 40 项通过。`tests/check_command_matrix.py` 的 30 个接口均通过。
- `python -B tests/market_browser.py` 在 2560 × 1440 无头 Chrome 和数据库临时副本上验证 5,464 件物品、三档宽度、切换不发新任务、翻页、展开、历史不足、商人回收及物品出售。600 毫升瓶装水最近最低价 15,888 ₽，单件手续费 1,466 ₽，净收入 14,422 ₽。本机图标缓存新增 2,027 件，合计 5,462 件，两个预设缺图使用通用图标。
- 页面截图 [小](../../projects/webui/.test-runs/market-20261216/small.png) · [中](../../projects/webui/.test-runs/market-20261216/medium.png) · [大](../../projects/webui/.test-runs/market-20261216/large.png) · [进阶选项](../../projects/webui/.test-runs/market-20261216/advanced.png)

## 2026-12-16 头部槽与附件层级 · Complete

耳机、面部和眼部并排，头部独占一行。扩展槽按父件组成嵌套列表，连线从头部下沿开始，选中路径高亮。头部标注直属槽数，原有兼容性规则和装配状态不变。

从 `projects/webui` 运行 `python -B tests/head_browser.py` 通过。2560 × 1440 无头 Chrome 验证三槽同排、头部占满行宽、6B47 的两个直属槽和三级附件路径、五槽头盔、替换和冲突显示。Node 语法检查和 Ruff 通过。[空槽](../../projects/webui/.test-runs/head-20261216/slots.png) · [6B47 附件层级](../../projects/webui/.test-runs/head-20261216/helmet-tree.png) · [完整工作区](../../projects/webui/.test-runs/head-20261216/extensions.png)

## 2026-12-16 头部冲突联动提示 · Complete

悬停或聚焦候选时，冲突提示和已装备槽共用同一组装配路径，保留同件装备触发的全部原因。仅临时改变样式。独立[听力字段核查](../../reports/head-audio-20261216/README.md)覆盖 483 件物品，未更改目录或计算规则。

在 `projects/webui` 运行 `python -B tests/head_browser.py` 通过。2560 × 1440 无头 Chrome 检查三件同时标红、深层附件、同件多原因去重、切换候选、移开、失焦、搜索、滚动和 Esc 恢复。Node 语法检查、Ruff 检查与格式检查通过。[冲突高亮截图](../../projects/webui/.test-runs/head-20261216/conflicts.png)

## 2026-12-16 头部装备听力离线报告 · Complete

[听力报告](../../reports/head-audio-20261216/头部装备听力报告.html)内嵌 140 张图标。耳机页含 28 件及八项参数，头部与面部页含 93 件头部和 19 件面部装备，保留明确的 None 等级，排除缺失记录。独立页面未改变 WebUI 启动和计算流程。

从 `projects/webui` 运行 `python -B .test-runs/head-audio-report/verify.py`，无头 Chrome 2560 × 1440 断网打开本地 HTML，逐件核对中英文名称、图标字节和全部字段。逐列升降序、Shift 组合排序、名称与 ID 搜索、位置与等级筛选、切页状态、重置和固定表头检查通过。

## 2026-12-16 耳机混音字段调查与对照页 · Complete

[混音分析及来源](../../reports/head-audio-20261216/mix/README.md)与[离线对照页](../../reports/head-audio-20261216/mix/耳机混音参数对照.html)覆盖 28 件耳机，历史库和移植配置合并后为 15 组、每组 36 项。两份记录重叠的 2 件全部一致，本机快照已有 224 个数值全部吻合。新增 28 项没有同版正式服全量证据。旧 SPT 参数另表保存，未改动项目目录数据与原 HTML。

在 `reports/head-audio-20261216/mix` 运行 `python -B build.py` 和 `python -B verify.py`，断网无头 Chrome 2560 × 1440 核对 1,008 个值、28 张图标、36 列升降序、位置筛选与三组双件对比。Ruff 检查通过。

## 2026-12-16 本机 WebUI 纵向音效影响面板 · Complete

头部兼容工作区采用当前装备、候选、音效影响三列。独立 SQLite 音效库包含 483 件目录记录、112 项明确削弱等级、28 件耳机和 15 组混音配置。Tarkov.dev 属性、历史库或移植配置、频段模型分表，运行时主库不变。

在 `projects/webui` 执行 `.venv/Scripts/python.exe -B build_head_audio.py`、`.venv/Scripts/python.exe -B -m unittest discover -s tests -q`（42 项通过）、`python -B tests/head_browser.py`（无头 Chrome 2560 × 1440）。验证实际轻度与重度、浏览器内临时中度样本、基准切换、盔挂耳机卸下、合法预览、冲突保持及来源显示。Ruff、改动模块 mypy 和 Node 语法检查通过。[全页](../../projects/webui/.test-runs/head-20261216/audio-workbench.png) · [当前装备](../../projects/webui/.test-runs/head-20261216/audio.png) · [候选变化](../../projects/webui/.test-runs/head-20261216/audio-preview.png)

## 2026-12-16 音效影响固定中位数与三频图示 · Complete

移除比较基准选择与单件参照状态。整体音色显示方向和分贝估算范围，局部均衡显示波峰或波谷及频率、倍数。查看依据精简为数据及来源。数据库和原有音效模型未改动。

在 `projects/webui` 运行 `python -B tests/head_browser.py`，无头 Chrome 2560 × 1440 验证 28 件耳机面板与预览恢复、固定中位数、旧控件与提示移除、盔挂耳机及冲突联动。Node 语法检查与 Ruff 通过。[音色图示](../../projects/webui/.test-runs/head-20261216/audio.png) · [候选对比](../../projects/webui/.test-runs/head-20261216/audio-preview.png)

## 2026-12-16 头部候选分组跳转 · Complete

点击「可用」或「不可用」计数，候选列表滚到对应分组。保留原文字元素和样式。空分组不跳转。在 `projects/webui` 运行 `python -B tests/head_browser.py`，验证跳转与返回、页面和装备区滚动位置不变、已选装备与搜索保留。Node 语法检查和 Ruff 通过。

## 2026-12-16 音效影响原值与相对值切换 · Complete

无削弱记录的护具不再占用音效面板。三频统一为零中心横条，保留局部频点与倍数。「自身与环境声」默认使用有符号原值，可切换到原值减对应中位数。「详细」保留原始发送量和单列频段估算。来源分表和原始数据未改动。

在 `projects/webui` 运行 `python -B tests/head_browser.py`，2560 × 1440 无头 Chrome 核对 28 件耳机四条发送量的两种模式、预览和恢复，以及无削弱头盔、无记录面罩和有效削弱。M32 的四项原值为 −3、−8、−6、−7.5，相对值为 +1、0、0、+2.5。音效单元测试 2 项、Node 语法检查、Ruff 均通过。[绝对值](../../projects/webui/.test-runs/head-20261216/m32-absolute.png) · [相对值](../../projects/webui/.test-runs/head-20261216/m32-relative.png) · [详细](../../projects/webui/.test-runs/head-20261216/m32-details.png)

## 2026-12-16 跳蚤分析精简列表

主表和报价明细移除产出、单件到手、跳蚤利润、商人利润、预计利润、利润率，明细中的回收利润同样移除。前端不再计算单件到手。后端继续按路线计算产出与利润，用于推荐、筛选与排序。未改动接口、物品详情或数据库。

- 在 `projects/webui` 运行 `python -B tests/market_browser.py`，2560 × 1440 无头 Chrome 验证通过。两种分析方法、三种显示大小的表头均无已移除列，单元格数量和展开行跨度匹配。Node 语法检查及测试文件 Ruff 检查通过。
- 在 `projects/cli` 对 PVE 瓶装水执行两种 `market radar` 查询，均返回路线及利润字段，保存标记为空。查询前后 `market_analyses` 均为 0 条。
- [中号列表](../../projects/webui/.test-runs/market-columns/medium.png) · [展开报价](../../projects/webui/.test-runs/market-columns/routes.png)

## 2026-12-16 跳蚤分析移除产出与利润计算

市场结果格式和规则版本升至 v2。合并行情及独立差价接口移除产出、净收入、利润和利润率计算与返回字段，包含嵌套材料路线的产出字段。删除利润筛选、排序及其 CLI 参数。每件物品先列已知总成本最低的路线，按单件报价与手续费选择出售渠道，保留易货批次和总手续费。物品详情保留独立出售收益。既有冻结结果未改写，数据库结构未变。

- 从 `projects/cli` 运行市场、出售、经济证据、CLI 及 M7 集成测试，200 项通过。13 个相关文件的 Ruff 和 mypy 检查通过。
- 本机 PVE 分别运行两种分析方法下的 `market radar` 和 `market price-gap`，递归核验 JSON 无产出、总收入、净收入、利润或利润率字段，检查总成本升序和缺价置后。行情各 5,464 件，报价分别 3,169 和 4,889 条。前后 `market_analyses` 均为 0 条。
- 从 `projects/webui` 执行单元测试，42 项通过。无头 Chrome 运行 `tests/market_browser.py`，验证利润控件已移除、三档显示、展开报价、两种分析方法和独立出售收益通过。

## 2026-12-16 头部兼容候选计数交互

仅在分组有候选时启用「可用」「不可用」跳转。悬停时显示手形指针、变色及下划线，键盘聚焦有轮廓。点击或键盘激活后在候选列表内平滑滚动。

在 `projects/webui` 通过 Node 语法检查及 Ruff 检查。使用本机库的临时副本，在 2560 × 1440 无头 Chrome 中运行 `tests/head_browser.py` 的 `check_tally`。105 件可用、46 件不可用时，两个悬停状态、双向滚动中间位置和终点均通过，页面及左侧扩展区滚动位置不变。搜索后空分组不显示手形指针。

## 2026-12-16 头部兼容候选列表缓入缓出

「可用」「不可用」跳转采用逐帧正弦缓入缓出，时长随距离变化，上限 650 ms。手动滚动或更新候选会停止动画，反向跳转从当前滚动位置起步。

在 `projects/webui` 使用本机数据库临时副本和 2560 × 1440 无头 Chrome 执行 `tests/head_browser.py` 的 `check_tally`。105 件可用、46 件不可用时双向测得约 645 ms，在 25%、50%、75% 时间点分别完成 14.4%、49.3%、85.5% 的路程。页面及左侧扩展区位置不变。另测滚到 307 px 时反向，起点仍为 307 px，单调回到顶部。中途搜索后保持顶部。Node 语法检查与 Ruff 检查通过。

## 2026-12-16 情报中心和藏身处管理等级

物品出售、跳蚤分析、预设改装与增量参数分析统一使用两个等级。管理等级允许 0 至 51，按 50 封顶。仅 3 级情报中心启用基础 30% 减免。预设回售有同价手续费证据时对该手续费应用减免，缺少手续费证据时可用冻结目录基价计算。旧布尔参数替换方式见 CLI README，数据库和已保存结果未改写。

- 2560 × 1440 无头 Chrome 在本机库临时副本上运行 `tests/market_browser.py`，核对四处下拉框、隐藏、0 至 51 的完整范围和减免预览。PVE 瓶装水默认手续费 1,466 ₽。情报中心 3 级、管理 51 级时，市场与物品详情均为 806 ₽。[页面截图](../../projects/webui/.test-runs/market-columns/fee-levels.png)
- CLI 同价 10,000 ₽ 的单件算例，3 级中心搭配管理 0、25、50、51 级分别为 420、375、330、330 ₽。输入 -1 和 52 均被拒绝。15 个 CLI 相关文件 Ruff、mypy 通过，WebUI 42 项测试通过。
- CLI 扩展回归 496 通过、1 失败。`test_duplicate_integer_budget_coordinates_reuse_the_cached_point_solve` 在从零配装的模拟求解器中预期 4 次调用，实际 2 次，另两个预算点复用了无预算上限证明。该路径没有回售设置，独立复跑结果一致，未改此逻辑或测试。

## 2026-12-16 跳蚤分析报价明细商人名称与易货深度核验

获取渠道与回收商人共用已加载的商人名称表；接口及导出保留原始 ID。无头 Chrome 运行 `projects/webui/tests/market_browser.py`，验证两种分析方法的名称和界面原有行为。[展开明细](../../projects/webui/.test-runs/market-columns/trader-names.png) 已确认同一组现金与易货报价都显示 Jaeger。

未更改计算。相同 PVE 快照、默认采购来源和数量 1 下，追溯 0、1、3 层分别保留相同的 498 条易货报价，能计算成本的分别为 469、472、472 条。0 到 1 层有 29 条成本变化，包含从缺价变为可计算的 3 条。物品查询从目标开始计数，跳蚤分析的转售材料从材料开始计数，独立的获取成本参考价使用默认深度 3。CLI 的 `test_market_service.py`、`test_market_command.py`、`test_economy.py` 合计 104 项通过。

## 2026-12-16 易货递归上限与材料报价

跳蚤分析及物品查询的易货递归上限为 0 至 3，默认 1。0 不加载易货报价，首次兑换消耗一层，材料只使用剩余层数。获取成本参考价使用同一上限。主表与明细显示材料链接和所需数量，预期单价取商人现金售价与跳蚤最近最低价的有效最小值。获取路线查询使用新的缓存标识，未改写数据库及历史结果。

- 本机 PVE 快照各 5,464 件，0、1、2、3 层分别有 0、498、498、498 条易货报价，可计价分别为 0、469、472、472 条。1 层的材料路线无易货。785 项材料中 41 项缺少直接报价。
- CLI 相关回归 341 项通过。统一底层默认值后，循环和共享限购用例显式指定多层深度，另加默认深度断言，重跑经济及市场核心测试 138 项通过。11 个涉及的 Python 文件 Ruff、mypy 通过。
- WebUI 42 项测试通过。在 2560 × 1440 无头 Chrome 中运行 `tests/market_browser.py`，验证上下限、主表和展开行、材料提示及详情跳转。瓶装水 0 层获取成本为 15,530 ₽，1 层为 11,000 ₽。[材料报价与单价提示](../../projects/webui/.test-runs/market-columns/barter.png) · [多条商人报价](../../projects/webui/.test-runs/market-columns/trader-names.png)

## 2026-12-16 正式 WebUI 左向 07 头部防护 · Complete

头部兼容左侧共用 396 × 844 防护和音效面板。原版 07 的弧形外轮廓向左，八区可选，多层取最高单层并列明细，钝伤传递显示百分比，跳弹保留原始 XYZ。候选显示实际等级范围，支持替换预览和复原。未写入主库或独立音效库。

- 在 `projects/webui` 用 `.venv/Scripts/python.exe -B build_head_protection.py ../cli/.test-runs/live-m4a1-20261212` 生成版本绑定的独立 JSON。以 12 月 16 日三模式原生快照复核 483 件、358 条记录，等级、区域、材料、耐久、钝伤和 XYZ 一致。含 252 条头盔分区和 6 条缺失区域的眼镜。
- 运行 `.venv/Scripts/python.exe -B -m unittest discover -s tests -q`，46 项通过。运行 `python -B tests/head_browser.py`，无头 Chrome 2560 × 1440 验证八区、分层、灰度、预览与恢复、冲突和听力切换。Ruff、mypy 和 Node 语法检查通过。两套独立预览在临时目录重建并通过原有交互测试。
- [工作区](../../projects/webui/.test-runs/head-20261216/head-07.png) · [防护](../../projects/webui/.test-runs/head-20261216/protection.png) · [候选预览](../../projects/webui/.test-runs/head-20261216/protection-preview.png) · [音效](../../projects/webui/.test-runs/head-20261216/effects-audio.png)

## 2026-12-16 头部兼容恢复右栏与默认音效视图 · Complete

本次调整取代上次的左栏布局。当前装备、候选和影响面板恢复原列序。用合并前离线预览保留的源码还原音效组件及样式。切换控件独立放在右栏上方，音效卡片按内容确定高度，防护视图单独显示候选等级。

- 在 `projects/webui` 运行 `.venv/Scripts/python.exe -B -m unittest discover -s tests -q`，46 项通过。`python -B tests/head_browser.py` 在 2560 × 1440 无头 Chrome 中通过三列位置、默认视图、标题和状态、音效切换、八区防护、候选预览、冲突和附件回归。两套独立预览在临时目录重建并通过交互测试。
- [默认音效](../../projects/webui/.test-runs/head-right-20261216/default-audio.png) · [同一套装备的防护视图](../../projects/webui/.test-runs/head-right-20261216/same-build-protection.png) · [多层防护](../../projects/webui/.test-runs/head-right-20261216/head-07.png)

## 2026-12-16 防护分区与装备列表 · Complete

右栏保留默认音效。防护图按原尺寸的 74% 绘制头部轮廓，灰色点阵上未覆盖区域显示分区灰度。全部防护装备按件展示，点击部位置顶高亮命中装备，再点恢复原顺序。卡片按参数合并覆盖区域，区域和跳弹 X/Y/Z 并排。

- 在 `projects/webui` 运行 `.venv/Scripts/python.exe -B -m unittest discover -s tests -q`，46 项通过。`python -B -X utf8 tests/head_browser.py` 在 2560 × 1440 无头 Chrome 验证八区灰度、标签定位、异材质分组、未标注部位、四件并列、两件按所选区域等级置顶、取消选择、预览和音效切换。Node 语法检查和 Ruff 通过。
- [空装](../../projects/webui/.test-runs/head-regions-20261216/uncovered.png) · [全部装备](../../projects/webui/.test-runs/head-regions-20261216/all-items.png) · [选中头顶](../../projects/webui/.test-runs/head-regions-20261216/protection.png) · [分区参数](../../projects/webui/.test-runs/head-regions-20261216/protection-shpm.png)

## 2026-12-16 头部防护替换底图和分区对照 · Complete

主界面使用用户提供的透明 PNG，核对文件字节一致。以 01 贴合轮廓作为当前分区，原图透明度限定着色范围，轮廓裁剪限定点击范围。其余四套边界保留在独立对比页。

- 从 `projects/webui` 运行 `python -X utf8 -B tests/head_browser.py`，无头 Chrome 2560 × 1440 验证底图、分区覆盖、锚点、区域选择、装备置顶与音效切换。运行 `.venv/Scripts/python.exe -B -m unittest discover -s tests -q`，46 项通过。Ruff 与 Node 语法检查通过。
- 从 `reports/head-protection-20261216/新底图分区/design` 运行 `python -X utf8 -B build.py` 和 `python -X utf8 -B verify.py`，五款分区的边界采样、40 个区域联动、四种显示状态和左右独立切换通过。
- [正式组件](../../projects/webui/.test-runs/head-profile-20261216/protection.png) · [交互对照](../../reports/head-protection-20261216/新底图分区/头部防护分区对比.html) · [灰度对照](../../reports/head-protection-20261216/新底图分区/灰度-五款.png)

## 2026-12-16 新版 04 斜向切面 · Complete

正式组件切换到新版 04。眼区下移，脸颊与嘴部归入脸部，下颚上界移至下唇下方。太阳穴、耳垂与后颈的分界共用交点。对比页左侧保留旧 04，右侧默认显示新版。

- 从 `projects/webui` 运行 `python -X utf8 -B tests/head_browser.py`，在 2560 × 1440 无头 Chrome 中核对眉眼、脸颊、嘴角和下颚等定位点。按原图坐标每 3 像素采样，轮廓内每点归属唯一区域，八区各自四邻域连通。区域选择、装备置顶、预览恢复和音效切换通过。Node 语法和 Ruff 检查通过。
- 从 `reports/head-protection-20261216/新底图分区/design` 运行 `python -X utf8 -B build.py` 和 `python -X utf8 -B verify.py`，通过五款设计的 40 个区域、四种显示状态和左右切换测试。[新旧放大对照](../../reports/head-protection-20261216/新底图分区/04-新旧对照-多件装配.png) · [正式组件](../../projects/webui/.test-runs/head-oblique-20261216/protection.png)

## 2026-12-16 04 下颌线与后脑分区 · Complete

沿底图阴影重新划分下颚与颈部的交界，在耳下转弯。后脑上界向头顶后侧扩展。正式组件与对照页同步，左图保留此次调整前的 04。

- 在 `projects/webui` 运行 `python -X utf8 -B tests/head_browser.py`，无头 Chrome 2560 × 1440 验证耳下、下颌线两侧、后脑上部等定位点，八区均通过覆盖唯一性、连通性和交互测试。Node 语法检查和 Ruff 通过。
- 在 `reports/head-protection-20261216/新底图分区/design` 运行 `python -X utf8 -B build.py` 和 `python -X utf8 -B verify.py`，验证五款分区、40 个交互区和四种显示状态。[放大对照](../../reports/head-protection-20261216/新底图分区/04-新旧对照-多件装配.png) · [正式组件](../../projects/webui/.test-runs/head-jawline-20261216/protection.png)

## 2026-12-16 04 部位引导线 · Complete

眼部、脸部、下颚的引导线沿侧脸外侧绕行，接近对应部位后转入。其余五条线、分区边界、标签位置和锚点保持原样。

- 在 `projects/webui` 运行 `python -X utf8 -B tests/head_browser.py`，无头 Chrome 2560 × 1440 沿八条线每隔 0.25 个 SVG 单位采样，确认进入轮廓后仅经过对应分区并在锚点结束。分区覆盖、连通性、选中置顶和音效切换通过。Node 语法检查和 Ruff 通过。
- 在 `reports/head-protection-20261216/新底图分区/design` 运行 `python -X utf8 -B build.py` 和 `python -X utf8 -B verify.py`，五款展示和交互验证通过。[正式组件](../../projects/webui/.test-runs/head-leaders-20261216/protection.png) · [引导线放大图](../../reports/head-protection-20261216/新底图分区/04-新版-多件装配.png)

## 2026-12-16 04 水平与折线引导线 · Complete

正式组件暂用 A 版。头顶标签移至左上，八条引导线水平接入，叠层和预览变化放在标签内。B 版在独立对比页中保留左右各四个标签，用 45° 折线接入相同的定位点。两版都沿用确认过的 04 分区。

- 在 `projects/webui` 运行 `python -X utf8 -B tests/head_browser.py`，八条引导线水平方向、穿区检测、点击、预览、置顶与音效切换通过。Node 语法和 Ruff 检查通过。
- 在 `reports/head-protection-20261216/新底图分区/design` 运行 `python -X utf8 -B build.py`、`python -X utf8 -B verify.py` 和 `python -X utf8 -B verify_leaders.py`。两版在实际栏宽和放大对照下通过五种状态的标签间距检查、32 条引导线采样和点击联动。[实际尺寸](../../reports/head-protection-20261216/新底图分区/04-引导线原尺寸.png) · [交互对照](../../reports/head-protection-20261216/新底图分区/04-引导线对比.html)

## 2026-12-16 正式采用 B 版折线引导线 · Complete

主项目采用 B 版，左右各四个部位标签，每条引导线通过 45° 斜段连接两段水平线。分区、锚点和音效视图保持不变。A 版仅保留在独立对照页。

- 在 `projects/webui` 运行 `python -X utf8 -B tests/head_browser.py`，通过八区方向、转角、穿区、点击、装备置顶、候选预览和音效切换验证。在 2560 × 1440 无头 Chrome 中对照更新前的 B 版，八条路径、标签坐标、锚点、转角样式和分区轮廓一致。Node 语法和 Ruff 检查通过。
- 从 `reports/head-protection-20261216/新底图分区/design` 重建独立对比页，`verify.py` 和 `verify_leaders.py` 均通过。[正式界面](../../projects/webui/.test-runs/head-elbows-20261216/head-elbows.png) · [防护组件](../../projects/webui/.test-runs/head-elbows-20261216/protection.png)

## 2026-12-16 常驻槽防护排序与详情双列展示 · Complete

四个常驻槽分别在可用和不可用组内按物品最高防护等级降序排列。已装备项仅在同等级内优先。防护详情改为两行两列，隐藏耐久，保留源数据。

- 在 `projects/webui` 运行 `python -B -X utf8 tests/head_browser.py`，2560 × 1440 无头 Chrome 对照本地原生分区数据核验四槽顺序、搜索、冲突分组、已装备项和混合等级物品，检查四属性名称、排列和溢出。扩展槽、引导线和音效交互通过。Ruff 与两份 JavaScript 的 Node 语法检查通过。[候选排序](../../projects/webui/.test-runs/head-grades-20261216/ranked.png) · [详情布局](../../projects/webui/.test-runs/head-grades-20261216/protection.png)

## 2026-12-16 共享核心、Windows 双入口、Linux 完整网页和独立流量监控 · Complete

[共享核心](../../projects/core/README.md)合并原 CLI 的业务、测试与 WebUI 共享模块。Windows 安装同时提供 WebUI 和无界面命令，保留原数据库及个人资料。Linux 使用相同前端，按控件、路由和请求参数隔离持久化，单线程预热父进程派生一次性工作进程。公网已切换，单用途试用服务已停止并取消开机启动。

- 在 core 完整回归 1,561 项通过，覆盖率 95.04%。本机 WebUI 48 项、服务器 19 项、独立流量工具 4 项通过。无头 Chrome 验证 Windows 控件仍可用、Linux 对应入口隐藏并禁用。CLI 与 WebUI 通过临时档案双向读写验收。
- 服务器每半小时刷新三种模式的行情，原始记录滚动保留 30 天。保留用户选择的独立统计。10:00 和 10:30 的自然调度均完成快照切换。2,128.68 万条模拟记录连同索引约 1.23 GiB。受限 CPU 下，单模式 532.66 万条历史的 30 天查询由 215.74 秒降至 6.07 秒。见[运行与容量证据](linux-webui-20261216.md)、[网站运维](../../projects/server/README.md)和[独立流量报告](../../tools/linux-traffic/README.md)。

## 2026-12-16 Linux 侧栏底部与顶栏行情状态隐藏 · Complete

公网版本 `release-sample-10` 只在[共享模板](../../projects/webui/src/tarkov_optimizer_webui/frontend/index.html)的侧栏底部及顶栏行情状态添加 `data-local-only`。Linux 隐藏说明、在线状态、模式徽标和行情状态，模式切换、物品语言和复制链接仍可用。访问统计与行情定时更新保持启用。

服务器包 19 项测试通过。Windows 2560 × 1440 无头 Chrome 核对公网首页、配装和物品页，六个相关节点均存在且不可见，状态接口正常。另在[本机控件检查](../../projects/webui/tests/check_desktop_controls.py)中确认这两个区域在 Windows 独立版仍可见。

## 2026-12-16 公网参数分析范围与三种配装表单默认值 · Complete

`release-sample-5` 已上线。Linux 参数分析的起点与分析内容隐藏并禁用，服务端省略参数时固定为 `full` 和 `weight`，不开放预设、预算与双轴分析。Windows 继续提供实验性选项。独立的预设改装页及常规配装预算不受影响。两端从零配装、预设改装、参数分析的「允许安装机械瞄具」都默认勾选，手动取消只影响当前表单。

- 在 `projects/server` 重建发行包，21 项测试通过。候选站和公网以窗口尺寸 2560 × 1440 的无头浏览器逐页验证三种表单的默认值、取消及重新勾选时的提交参数。中英文接口只返回允许的默认选项。正式站经入口验证 10 组受限参数返回 HTTP 400，不传起点和分析轴返回完整的 201 个权重点。上线三份运行文件逐项核对一致。
- 在 `projects/webui` 运行 48 项单元测试及 `check_desktop_controls.py`、`loadout_browser.py`、`build_policies_browser.py`，本机实验性选项、勾选状态和偏好隔离通过。原有 Windows 配置与存档无需转换。旧公网客户端若仍提交实验参数会被拒绝，刷新后使用新表单。

## 2026-12-16 Linux 网页图标批量加载与计算进度恢复 · Complete

公网已切换到 `release-sample-6`，10 个发布文件复核一致。按视口分批加载原图，抽查 100 张 WebP 字节均相同。公网测量中，头部兼容、预设弹窗和市场重开时图标网络请求均为零。受控缓冲测试重现旧版计时长时间停在 0.0 秒，新版 109 毫秒显示首次非零时间，响应结束前已显示真实求解阶段。取消、进度隔离、图标加载失败的回退和快滚复验通过。

- 在 `projects/server` 运行发行包构建、26 项单元测试、候选站浏览器验收和公网前后对照。在 `projects/webui` 运行 48 项单元测试和本机控件验收。详见[实测报告](web-delivery-20261216.md)与[原始计时](benchmarks/web-delivery-20261216.json)。

## 2026-12-17 跳蚤分析获取渠道 · Complete

- [新合同](../requirements/contracts/requirement-09-market-radar-and-price-gap.md)已在本机和公网 `release-sample-11` 验证。合并行情的 `routes` 只返回获取信息。主行提供 `recommendedExit`，取消 `unitFeeRUB` 和 `confidence` 输出。手续费仍参与主行出售判断，可信度仍用于排序与过滤。独立 `market price-gap` 保留逐条出售明细。旧页面需刷新后重新查询，读取合并行情的程序应改读主行出售建议。
- 对照本机 12 月 12 日原始 JSON 与发布记录，T7 和 RDA-78 都是上游仅 ID 不同。按模式各发现 15 条重复，14 条原先通过入库校验。核实本机原始输入与生效快照一致后，用原采集时刻和扫描时间生成三份新版本，在同一事务切换并保留旧版，外键检查通过。PVE/PVP 各 498 → 484 条易货，PVPS 520 → 506 条。未转换历史结果，旧方案重算会采用新版本。
- 在 `projects/core` 执行 `pytest --no-cov` 的市场及主机市场测试共 113 项通过，改动模块通过 Ruff、mypy。在 `projects/webui` 执行 unittest 48 项及 [2560 × 1440 无头测试](../../projects/webui/tests/market_browser.py)通过。在 `projects/server` 构建运行包，unittest 29 项通过，最终格式化后重建并复跑打包测试 2 项通过。145 个发布文件逐项比对一致，正式库 quick_check 正常，Web 服务及半小时定时器 active。
- [候选站和正式站浏览器验收](../../projects/server/tests/check_market.py)分别使用 `--tunnel 18767` 和 `--tunnel 0`。北京时间 02:10:21 的公网快照每模式 5,462 件。三个模式分别有 455、455、5 条完整估价，29、29、501 条缺价。七天内有效跳蚤记录分别为 3,517、3,239、0。赛季模式最新扫描为北京时间 12 月 7 日 20:08:06。364 条模式任务引用均有中英名称。[T7](../../projects/server/.test-runs/market-live/5c110624d174af029e69734c.png) · [RDA-78](../../projects/server/.test-runs/market-live/6acc4e8fada0d6309902b04d.png) · [前置任务](../../projects/server/.test-runs/market-live/5780cf7f2459777de4559322.png)

## 2026-12-17 PVP 最低挂牌价研究 · 离线分析完成

- [报告与复算方法](../../reports/pvp-market-20261217/README.md)覆盖 regular 目录中 3,942 个可交易 ID，3,526 件在 30 日内有观测。仅用 priceMin，短线与 UTC 日归档分开。未修改产品逻辑、市场快照或线上服务。
- 在 reports/pvp-market-20261217 中运行 study.py、cycles.py、limits.py、report.py 和 verify.py。独立复算 9,143 条限价入场，其中 7,100 条有退出价。整日周期多重检验校正后无单品通过 5% 门槛。单档条件的 16 件复现候选仅供后续验证，不能证明实际成交。离线无头检查覆盖 5 个范围、搜索、翻页、144 行模型组合与周期图，无脚本错误。

## 2026-12-17 PVP 报价数量与最低价研究 · 复核完成

- [复算步骤](../../reports/pvp-market-20261217/报价深度复算.md)沿用前一研究的 30 日价格截面。逐 ID、毫秒时间戳、最低价匹配 709,472 档。原 16 件按稳定 10 条、20 条复查，分别有 4、2 件复现。仅为历史模拟。
- 在 reports/pvp-market-20261217 执行 depth.py、events.py、check_clock.py、verify_depth.py 和 depth_report.py，独立核验 6,767 次骤减、1,513 次恢复以及 11,008 条分组入场。无头断网验证 5 页、3,942 件清单、事件筛选、分周切换和搜索。原报告、产品代码及数据库未改动。

## 2026-12-17 PVP 逐点报价权重 · 离线复核完成

- [逐点权重说明](../../reports/pvp-market-20261217/逐点权重说明.md)采用附近报价数衡量单点可靠性，不按数量变化形状选品。在 reports/pvp-market-20261217 运行 neighborhood.py 和 neighborhood_report.py，复核了 709,472 个报价档。回顾用双侧，决策仅用过去三档与当档，四次截断测试通过。3,083 件物品的 20,700 组同物品同报价数对照中，附近支持较弱与较强两侧的组内波动中位数分别为 12.50% 和 10.01%。没有据此推断可成交收益。
- 2560 × 1440 无头离线验证三种权重、时间切换、物品查询、无结果和分周表，三件物品的浏览器权重总和与本地数组一致。原研究保留供核对。

## 2026-12-17 PVP 逐点权重选型与全市场复算 · 离线完成

- [复算步骤及目录](../../reports/pvp-market-20261217/reliability/README.md)与[方法](../../reports/pvp-market-20261217/reliability/方法.md)。在 reports/pvp-market-20261217/reliability 运行全市场和高报价组各 2,851 组权重搜索、滚动限价、整日周期、八模型模拟及独立验证。原有 709,472 个报价时间档保持不变。末周全市场综合 AUC 0.57778 → 0.58267，报价充足组追加选型 0.59797 → 0.60043，非新月份验证。
- verify.py 独立核对 4,000 组权重和 7,035 次限价模拟。2560 × 1440 无头离线检查覆盖 6 页、288 条策略结果、3,942 件检索与单件曲线，浏览器读数与 Python 一致。未修改产品代码与数据库。

## 2026-12-18 公网 HTTPS · Complete

验证了证书签发和续期、HTTP 跳转、HTTPS 查询以及浏览器端求解。参见[证书配置](../../tools/linux-traffic/README.md)和[验证脚本](../../projects/server/tests/check_https.py)。

## 2026-12-18 求解器并发基准 · 隔离实测完成，未部署

- 隔离测试实例使用 release-sample-12 和 11:30 公开行情副本，按 1.8 核总配额与单 CP-SAT 搜索工作线程测量 PVE 从零配装。[压测方法与复算命令](../../reports/solver-concurrency-20261218/method.md)及[结果](../../reports/solver-concurrency-20261218/README.md)。3、4、5 路各 60 个计量请求，平均 6.89、9.00、11.26 秒，P95 为 15.92、20.17、25.18 秒。180 项均返回 OPTIMAL，评分和已知净成本与对应串行基准一致。
- 在 projects/server 使用 [汇总脚本](../../projects/server/tests/summarize_solver_concurrency.py)复算 252 个计量样本和 51 个补位样本，PowerShell 独立核对各轮分布。两个测试脚本通过 Ruff。正式 Web 和流量入口进程号保持不变，临时测试服务已退出，服务器测试副本已移除。未修改正式服务并发数及数据。

## 2026-12-18 Linux 五路计算与满载弹窗 · Complete

- 正式站已发布 `release-sample-13`。五项计算共用 1.8 核 CPU 配额，CP-SAT 每次搜索限制一个工作线程。满载立即返回 HTTP 503 和 `capacity_full`。进度按随机标识独立保存，断连只回收对应进程。更新后 `/health` 显示 `capacity=5`，145 个发布文件逐一验证，Web 服务没有异常重启，临时站和副本已移除。
- projects/core 求解与敏感性测试 187 项、projects/server 单元测试 30 项、projects/webui 单元测试 48 项通过。隔离站 [Linux 进程验收](../../projects/server/tests/check_linux.py)实测同时存在 5 个子进程，第 6 个请求立即拒绝，取消 1 个后新查询完成，其余 4 个仍在运行。三模式、配装、预设、同属性、201 点权重通过，任务回收后只读库未变。
- 在 projects/server 执行 `python -B -X utf8 tests/check_capacity_dialog.py --tunnel 18767`，五个真实请求均返回 OPTIMAL，各有 20 条连续进度。第六个请求触发[弹窗](../../projects/server/.test-runs/five/candidate.png)，两种关闭方式、重试、保留之前结果、普通错误独立显示均通过。正式站运行同一脚本 `--tunnel 0`，仅在测试浏览器模拟拒绝响应，[画面](../../projects/server/.test-runs/five/live-ui.png)与候选站一致。公网 `tests/check_browser.py --tunnel 0 --full` 和 `tests/check_https.py` 均通过。已打开的旧页面需刷新，旧版本临时同属性签名需重新计算，无持久化数据迁移。

## 2026-12-18 五路计算、三位排队和从零配装时限 · Complete

- 已发布网页 `release-sample-14`、流量入口 `release-sample-13`，核对 146 和 11 个文件。正式站容量 5，排队上限 3，验收结束在算和等待均为 0。临时站及上传副本已移除。公网和 Windows 从零配装默认 40 秒，预设和参数分析仍为 100 秒。旧页面需刷新；原临时同属性签名需要重新计算，无持久化数据转换。自定义 NDJSON 客户端应处理等待和开始消息，只有第九个计算请求才触发 `capacity_full`。
- 在 projects/core 运行 test_loadout_t20_head_optimize.py 与 test_loadout_production_solver.py 共 120 项，projects/server、projects/webui、tools/linux-traffic 单元测试分别 34、48、5 项通过。本机 equivalents_browser.py 核对默认表单和提交参数。公网中英文公开表单均已复核，check_browser.py --tunnel 0 --full 和 check_capacity_dialog.py --tunnel 0 通过。首次公网弹窗检查等待页面加载超过 30 秒，按完整浏览器验收的 60 秒上限复跑通过。
- 隔离站 [check_linux.py](../../projects/server/tests/check_linux.py) 和 [check_capacity_dialog.py --tunnel 18767](../../projects/server/tests/check_capacity_dialog.py) 验证 5 个真实求解、按序补位、排队取消与断连释放、[排队弹窗](../../projects/server/.test-runs/queue/waiting.png)的两个关闭控件、从 9.9 到 9.4 秒的动态显示、自动进入计算后从 0.0 秒计时、第 9 项[拒绝提示](../../projects/server/.test-runs/queue/candidate.png)。五项实际配装均 OPTIMAL，各收到 20 条连续进度。
- [计时测试](../../projects/server/tests/check_queue_timing.py)在候选站复测四种组合，按同批任务、CPU 实际用量和队列顺序调整预测。最终候选 12 次初始估计平均绝对误差 0.216 秒。正式 HTTPS 通过 `--public aaaaa` 复测，13:00 行情更新期间三项初估平均误差 3.359 秒，最后一次修正的最大偏差 0.354 秒。切换后初估平均误差 0.352 秒，最大 0.473 秒，第九项拒绝 0.057 秒。两批均释放全部位置。仅代表此次样本。[各轮原始数据](benchmarks/queue-estimates-20261218.json)

## 2026-12-18 GunBuild 进阶物品与类别排除专用候选 · Complete

- Windows 与 Linux 共用[结构索引](../../projects/core/src/tarkov_core/build_choices.py)。从零配装、预设改装、参数分析按全部可见武器本体的非机械瞄具和直属弹匣候选并集过滤两个进阶物品框。两个类别框去除会命中其中任一件的类别，包括混合大类。专用弹窗、机械瞄具、禁用规则和求解参数不变。已打开的旧网页需要刷新，旧的线上临时同属性比较需要重新计算。无持久化数据转换。
- 在 projects/core 运行 test_loadout_validation.py 和 test_loadout_revalidation.py 共 68 项通过。projects/webui 与 projects/server 分别执行 `python -B -m unittest discover -s tests`，49 项和 34 项通过。WebUI 的 loadout_browser.py、build_policies_browser.py 和 [build_choices_browser.py](../../projects/webui/tests/build_choices_browser.py) 通过。覆盖未选本体、跨本体直属与间接弹匣、仅间接弹匣、名称和完整 ID、旧选择提交校验和三表单专用选择。实库 163 个本体逐个核对，瞄具和弹匣各有 9,794 和 1,030 个本体与物品组合。
- Linux 运行 `python -B build.py` 打包，146 个文件中仅共享核心的 build_choices.py、choices.py 和前端 schema.js 与上一版不同。正式站已发布 `release-sample-15`，保留上一版，隔离站和上传副本已移除。对发布快照 `gen-sample-16` 的中英文目录独立核对，163 个本体共 101 件瞄具和 223 件弹匣，去重共 324 件。全局进阶物品剩 2,011 件，类别剩 22 类，类别成员与并集交集为空。
- 在 projects/server 执行 [check_browser.py](../../projects/server/tests/check_browser.py) 的 `--tunnel 18767 --full` 和 `--tunnel 0 --full`。隔离站和公网 HTTPS 均通过三个表单的四框候选核对、预设求解、权重分析、从零配装、同属性比较及详情检查，浏览器错误为零。

## 2026-12-19 公开源码的部署配置与隔离验收 · Complete

- [部署配置](../deployment.md)说明站点地址、SSH 登录信息和证书路径的设置方式。历史记录中的站点地址与发行目录已替换为示例，旧试用版审阅包也已脱敏。首次切换专用脚本已退出分发。
- 在无本机配置的导出副本中，分别从 `projects/server`、`tools/linux-traffic`、`projects/webui` 执行 `uv sync --frozen --offline`，前两个项目执行 `python -B build.py`，随后分别执行 `python -B -m unittest discover -s tests`。37、5、49 项测试通过。服务器包 146 个文件，流量工具包 12 个文件。CLI 的 `tarkov --format json about` 返回版本 1.0.0 和数据库版本 17。
- 两个 Bash 脚本通过语法检查。使用模拟证书和隔离目录验证地址校验与配置输出，用替代 SSH 命令核对两条只读运维脚本的参数。未连接、变更或重启线上服务。

状态只能在存在可重复命令、测试结果和验收证据后更新为 Complete。
