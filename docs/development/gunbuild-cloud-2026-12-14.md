# 2026-12-14 云端 GunBuild 后台性能实测

本次只部署 GunBuild 的 CLI、WebUI 工作进程及求解依赖。服务器私有目录为 `$GUNBUILD_BENCH`，占用 435 MiB，保留虚拟环境、公开数据快照、SQLite 库和复测脚本。未启动常驻服务，未开放端口。系统是 Ubuntu 24.04.4 x86_64，2 vCPU、3,723 MiB RAM。Python 3.12.3，OR-Tools 9.15.6755，SCIP 10.0.0，未启用可选商业引擎。

## 数据与测量

服务器在北京时间 21:28 从 [Tarkov.dev](https://json.tarkov.dev/endpoints) 直接获取三个模式的 items 和 barters，六次响应均为 HTTP 200。项目适配脚本使用公开数据自带的名称，不附加翻译或本机用户设置。CLI 分模式发布 5,462 件物品和 PVE 8,133、PVP 8,133、PVPS 8,030 条报价。SQLite 完整性通过，外键错误和保存结果均为零。早先本地精简库的分段传输被自动审批拦截，已删除唯一开始传输的残片并确认无残留。测试没有使用本机数据库。与先前 Windows 测试的数据版本和运行环境均有差异。

每次使用独立进程运行 WebUI worker，串行执行，默认计入根物品价格，无预算上限。墙钟时间包括工作进程启动、数据读取、求解、复核和 JSON 输出，不含排队、SSH 或浏览器访问。CPU 时间累计各线程，峰值 RSS 来自 Linux 子进程资源统计。各组单次测量，未测试并发。[原始指标](../../projects/cli/.test-runs/gunbuild-cloud-20261214/metrics.json)

| 模式 | 样例 | 可达边数 | 时限 s | 墙钟 s | CPU s | 峰值 MiB | 状态 |
|---|---|---:|---:|---:|---:|---:|---|
| PVE | 基准 | 4836 | 30 | 25.397 | 38.687 | 262.70 | FEASIBLE |
| PVP | 基准 | 4836 | 30 | 25.248 | 38.609 | 269.15 | FEASIBLE |
| PVPS | 基准 | 4836 | 30 | 25.805 | 39.591 | 269.69 | FEASIBLE |
| PVE | 基准 | 4836 | 60 | 25.464 | 38.744 | 263.02 | FEASIBLE |
| PVE | P10 | 38 | 30 | 3.018 | 3.009 | 206.47 | FEASIBLE |
| PVE | P50 | 772 | 30 | 4.102 | 4.102 | 221.09 | OPTIMAL |
| PVE | P90 | 3556 | 30 | 7.397 | 8.612 | 240.00 | OPTIMAL |

基准沿用 [solver-envelope.py](benchmarks/solver-envelope.py) 的 baseline 输入。P10、P50、P90 取 163 个非空候选图按可达边数排序后的三个样例，表示输入规模分位，不能据此推断耗时分位。七次全部返回可行结果，CP-SAT 全部完成已建模目标的证明。四次基准均留下 `price_gap_check_inconclusive`，P10 报告缺价可能影响成本。只有 P50 和 P90 完成完整最优性证明。[缺价复核](../../projects/core/src/tarkov_optimizer_cli/loadout_cp_search.py#L78) 的每阶段上限为 6 秒，本次延长总时限未改善 PVE 基准状态。

项目附带的 480 候选合成基准投影 10.623 ms，求解 426.287 ms，状态 OPTIMAL。另一个 35 条记录的合成用例运行从零、预设、头部兼容及敏感性分析均成功。合成用例在同一进程运行，不能和上表直接对比。

## 复测

通过 SSH 在原服务器执行下列命令。保持一个任务一个进程，指标追加至 `metrics.jsonl`。运行前确认没有其他测试占用 CPU。

```sh
cd $GUNBUILD_BENCH
export PYTHONPATH="$PWD/src" PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1
for p in pve/30 pvp/30 pvps/30 pve/60; do
  .venv/bin/python bench.py "$p"
done
.venv/bin/python scale.py
```

## 2026-12-14 关闭缺价参与后的复测

本机从零和预设进阶选项使用三档单选，默认关闭。CLI 用 `--unpriced-policy off|unlimited|on` 替换 `--allow-unpriced`。按预算解析有效策略，冻结请求继续保存布尔字段 `allowUnpriced`，旧结果无需转换。详见[求解合同](../requirements/contracts/requirement-08-loadout-core-and-head.md#r8-fr-010-缺价对最优性的影响)。

- 关闭或仅无限预算且有正预算时，建模前过滤缺价路线。保留有价替代来源与已拥有的实例。最优性只针对有效的有价范围。
- 允许缺价时，已知采购支出或已知净增量不能超过预算。价格不全时总价为 null，不生成可保存记录，连接图改用独立的展示数据。预设复验保留缺价节点、来源和容量检查。有限预算下提示可能超限。
- CLI 运行 `python -B -m pytest -q -o addopts= -p no:cacheprovider`，选择 test_loadout*.py 和 test_m3_cli_integration.py、独立临时目录。809 项通过，3 条第三方 SWIG 弃用警告。已知支出刚好等于 40,000 ₽ 时可行，预算少 1 ₽ 时不返回超支方案。Ruff 和 83 个 CLI 源文件的 mypy 通过。
- WebUI 运行 `python -B -m unittest discover -s tests -q`，32 项通过。[无头浏览器测试](../../projects/webui/tests/unpriced_policy_browser.py)经真实表单和工作进程验证 14 组组合，包括默认值、空预算、0、正预算、结构图、保存禁用与超限提示。

服务器在原目录替换 src，旧代码保留于 before-policy。上传包 112 个文件逐一比对通过。服务器未开放网站或新增监听端口。使用同一份云端数据库、同一基准、相同 30 秒上限和单任务串行方式。[本次原始数据](../../projects/cli/.test-runs/gunbuild-cloud-20261214/off-metrics.json)中六次均确认缺价参与关闭，缺价批次为 0，未触发缺价复核。数据库完整性正常，没有保存业务结果。

| 任务 | 更新前 s | 关闭后 s | CPU s | 峰值 MiB | 有价范围状态 |
|---|---:|---:|---:|---:|---|
| PVE 基准 | 25.397 | 11.543 | 13.086 | 263.56 | OPTIMAL |
| PVP 基准 | 25.248 | 11.248 | 12.808 | 264.24 | OPTIMAL |
| PVPS 基准 | 25.805 | 11.534 | 13.087 | 259.34 | OPTIMAL |
| PVE P10 | 3.018 | 2.921 | 2.919 | 205.68 | OPTIMAL |
| PVE P50 | 4.102 | 3.816 | 3.808 | 219.71 | OPTIMAL |
| PVE P90 | 7.397 | 5.729 | 5.726 | 235.83 | OPTIMAL |

三个模式基准均值从 25.483 秒降至 11.442 秒，下降约 55.1%。这是两次单轮观测。旧版还检查缺价对最优性的影响，新版关闭时缩小证明范围，不能将耗时差解释成同一问题下算法的纯提速。

复测命令在上述同一目录和虚拟环境下运行，结果追加到 `off-metrics.jsonl`。

```sh
for m in pve pvp pvps; do
  .venv/bin/python bench_off.py "$m/30"
done
.venv/bin/python scale_off.py
```
