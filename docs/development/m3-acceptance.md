# M3 acceptance — Loadout CLI

日期：2026-09-29
结论：**PASS**。T20～T22 已逐提交审查并集成；三轮独立只读终审的全部 P1/P2 已关闭，最终结论为 **Approve**，当前无剩余 P0/P1/P2。

## 验收范围

M3 交付纯 CLI 的完整 Loadout 纵切片：从零优化、官方默认预设增量改装、重价、替代件、成本/权重敏感性和头部兼容，以及不可变保存、查看与显式导出。所有计算消费已发布且冻结的 Catalog/Economy/Profile context；不引入 HTTP、WebUI、屏幕捕获、全局热键或常驻进程。

## 集成基线

- 起点：`M3_CORE_BASE`（`m3-core-base-20260929` / `f112dc23`）。
- T20：`12db659`、`b994e6e`、`a567b1f`、`95fb159`；审查修复 `9365b5e`。
- T21：`44bfaec`、`4ad8505`、`eadd8bc`、`d8dd723`；审查修复 `8812044`。
- T22：`643fcf5`、`7549834`、`6545331`、`bfd30be`、`05b69ee`；审查修复 `5aae5eb`。
- T23：生产接线 `7fd48ab`；预验收文档 `fcdf5e2`；首轮终审修复 `7528750`；可复现实 Catalog 门禁 `68e396a`；固定证据 `9fd0c97`。
- 下游基线：日期标签 `m3-accepted-20260929`；规范别名 `M3_ACCEPTED_BASE`。两个 ref 均指向最终 acceptance commit，供 T30～T32 分支使用。

## 已完成合同

- `loadout head/optimize/preset/reprice/substitute/sensitivity` 六个命令由同一 production composition root 注册；argparse 严格，最终结果写 stdout，进度和错误写 stderr，退出码稳定。
- 全局 human/JSON 只控制最终显示；producer 的 `--export-json/--export-markdown` 与已保存结果的 `result export` 都是显式写入、原子创建且不覆盖。
- optimize、preset、reprice、substitute 与 sensitivity 显式保存使用不可变领域结果和 `platform_results` 同事务发布；父结果、context identity、solution/result identity 与 export receipt 冻结。
- snapshot freshness 在 delivery 前检查，并在 `BEGIN IMMEDIATE` 后重新核对 active Catalog/Economy、disabled revision 和按 profile id 选择的 active profile；线程 barrier 用例证明检查后切换 active pointer 不能发布陈旧结果。
- Delivery candidate、数据库、导出和返回结果共享一次采样的 elapsed value，不会产生同一结果内部计时漂移。
- 普通取消不发布；Ctrl+C/deadline 使用单一执行控制。只有 sensitivity 可按合同发布已独立重验的 partial，并要求显式 partial save。
- full/incremental 求解、默认预设、锁定、回收、联合批次、预算、属性、冲突、共享容量、替代和重价均在保存前用固定结构独立重验；篡改 solver payload 失败关闭。
- `reprice --tree --allow-violation-save` 是唯一可保存预算违规树的入口；结果必须 `valid=false`，其他违规与普通超预算结果失败关闭。
- PVE/PVP/PVPS、profile 和 context 严格隔离，无隐式联网、刷新或跨范围回退。

## Migration 与恢复

schema head 为 v16。参数化验收逐一从 v1～v15 升级到 v16，验证 marker 保留、重复初始化幂等、完整 migration 记录、`integrity_check` 和 `foreign_key_check`；另对每个起点注入下一 migration 失败，证明 `user_version`、marker 和表结构整体回滚。v13 preset/type、v14 head taxonomy、v15 result idempotency 和 v16 delivery receipt/export 全部在共享注册中。

## 可重复门禁

在 `projects/cli/` 后台执行：

```text
.venv/Scripts/python.exe -m pytest -q --basetemp ../../.test-runs/pytest-tmp-t23-review-final -p no:cacheprovider --cov-report=term-missing
1331 passed, 0 skipped in 452.66s
branch-aware total coverage: 95.13% (required 95%)

.venv/Scripts/python.exe -m ruff check src tests
PASS

.venv/Scripts/python.exe -m ruff format --check src tests
PASS (132 files)

.venv/Scripts/python.exe -m mypy --no-incremental src tests
PASS (132 source files)
```

从仓库根目录执行：

```text
projects/cli/.venv/Scripts/python.exe docs/development/validate_design_artifacts.py
PASS: links, 100 decisions, readiness, golden hashes, embedded Markdown

projects/cli/.venv/Scripts/python.exe docs/development/validate_m3_golden.py
PASS: 9 M3 golden fixtures and manifest hashes independently recomputed

git diff --check -- projects/cli docs
PASS

clean-room runtime dependency and forbidden network/GUI import scans
PASS
```

`uv lock --check` 在当前受控 shell 与项目 venv 中不可用；本阶段未修改 `pyproject.toml` 或 `uv.lock`，也未新增依赖。

## 实际 Catalog 性能

仓库包含 checksum-bound 的 1,812,759-byte gzip 输入；解压后为 17,157,508 bytes，SHA-256 `174e27882de00ad0aba899266e5f78c0dcd41d1b2bf0e0639a4046a49e662b35`。脚本在建库前校验该 hash，且不联网。固定 evidence 记录完整调用参数、UTC、Python/Windows 环境、archive hash 和 tested commit `68e396a9bd9ed5d9a3bb2cbf04500ed50f9fb7b1`。

- 发布：5,442 items、497 presets、88,899 relationships、5,442 Economy quotes；SQLite 56,766,464 bytes；进程峰值 working set 214,990,848 bytes。
- 非平凡 Makarov 图：43 reachable items、17 slots、58 candidates、54 explored nodes、2 selected attachments；公共 optimize 返回 3-node tree。
- 真实头部链：Kiver-M 与指定面罩解析出 1 层 attachment chain。
- sensitivity：同一武器图产生 4 points / 4 solver runs / 4 approved。
- 公共命令：optimize 0.850569 s、preset 1.309785 s、head 0.929477 s、sensitivity 6.582992 s，均低于 30 s 本机门槛。

实际 Economy 对部分候选没有取得价格，因此 optimize 正确返回 `FEASIBLE`，同时标记 `candidateComplete=true`、`procurementComplete=false`、`allStagesOptimal=false` 及不完整原因；它没有冒充全局最优。其余三个路径为 `OPTIMAL`。证据见 [`evidence/m3-real-catalog-benchmark-20260929.json`](evidence/m3-real-catalog-benchmark-20260929.json)，输入见 [`evidence/inputs/json.tarkov.dev-pve-items-174e27882de00ad0.json.gz`](evidence/inputs/json.tarkov.dev-pve-items-174e27882de00ad0.json.gz)，执行器见 [`benchmarks/m3-real-catalog-benchmark.py`](benchmarks/m3-real-catalog-benchmark.py)。

## 独立复审

审查者未参与 T20～T23 实现，直接读取 clean-room 规则、需求、当前源码、测试、提交与实际 evidence，未读取 `projects/legacy/src` 或 legacy tests。前两轮发现并促成修复：同一结果 elapsed 漂移、publication TOCTOU、migration 起点覆盖不足、README/parity 矛盾、把合成数据误作真实 Catalog、真实工作量过于平凡，以及输入不可重放。第三轮在 `9fd0c97` 上独立核验 archive/hash、非平凡图、证明语义和四条性能路径，最终 **Approve**，无 P0/P1/P2。

## 已知边界

- 性能数字只代表上述 Windows 本机、归档快照与 tested commit，不宣称跨设备表现。
- 当前数据刷新仍只接受用户显式提供并签署的本地 JSON；普通计算命令不联网。
- HTTP job/token、WebUI、桌面捕获/热键/overlay 与自动库存读取仍按批准决定延期，不构成 CLI M3 缺口。
