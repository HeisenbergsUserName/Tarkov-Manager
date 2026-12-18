# M2 acceptance — Catalog / Economy / Progression

日期：2026-09-28
结论：**PASS**。独立审查提出的 mixed 批次、Profile edition、价格口径和环境 skip 已修复；最小上下文独立复审结论为 **Approve**，未发现剩余 P0/P1/P2。

## 验收范围

M2 交付纯 CLI 的 Catalog、三模式 Economy、Profile/Progression、递归获得路线与出售收益基础设施。它不包含 M3 配装求解、M4 市场排名、M5 仪式规划、M6 图片识别，也不引入 HTTP、GUI、屏幕捕获、全局热键或常驻后台进程。

## 已完成合同

- SQLite schema v8：Catalog revision、PVE/PVP/PVPS 独立 Economy generation、typed 原始市场价格/quotes/barters/fees/history/trader sell offers、含 edition 的不可变 Profile revision 和冻结路线缓存。
- Catalog 搜索、稳定降级、全局 disable/enable；被全局禁用的物品在路线求解中 fail closed。
- 显式本地 `data refresh catalog/economy` 原子发布；普通查询和计算不联网。
- 递归获得路线覆盖跳蚤、现金商人、易货、循环、缺价、批次、玩家条件、共享限额、稳定排序与有界 `not_proven`。
- 价格口径覆盖 `smart/composite/avg24h/last_low`，模式阈值、深度权重和半入舍入使用版本化常量；选择进入计算与缓存身份。
- `price sell` 默认读取已发布 fee/history/trader 回收证据，显式覆盖值进入计算身份并与发布证据分开展示。
- 版本化旧 acquisition schema 1/2 可生成 typed Economy payload；Catalog、禁用设置、Economy 与导入回执在同一事务发布，重复 apply 不增行，任一失败全批回滚。
- 旧资源真实只读预检继续 fail closed：三个 active snapshot 各有 2,470 个不在迁移 Catalog 中的 Economy item，六个 active pointer/numeric 文件被阻塞；没有通过放宽引用闭包来迁移不完整数据。

## 可重复证据

在 `projects/cli/` 后台执行：

```text
uv run pytest -q --basetemp .test-runs/full-m2-final-20260928-a -p no:cacheprovider
425 passed, 0 skipped
branch coverage: 95.89% (required 95%)

uv run ruff check src tests
PASS

uv run ruff format --check src tests
PASS (42 files)

uv run mypy --no-incremental src tests
PASS (42 source files)

uv lock --check
PASS (16 packages)
```

从仓库根目录执行：

```text
projects/cli/.venv/Scripts/python.exe docs/development/validate_design_artifacts.py
PASS: links, 100 decisions, readiness, golden hashes, embedded Markdown

git diff --check -- projects/cli docs/development docs/migration
PASS

rg -n -F "projects/legacy/src" projects/cli/src projects/cli/tests
no matches

rg -n "requests|httpx|urllib|socket|playwright|selenium|tkinter|PyQt|flask|fastapi" projects/cli/src projects/cli/pyproject.toml
no matches
```

符号链接权限相关用例已改为确定性模拟路径类型，不依赖本机创建 symlink 的权限；本轮没有 skip 或 xfail。

## 已知边界

- 本阶段刷新输入是用户明确指定的签署 JSON 文件，不包含网络下载器；未来如增加网络源，仍必须只由显式 refresh 命令触发。
- 真实旧资源因引用闭包不完整而保持阻塞是正确结果，不是待绕过的失败。
- M2 只提供 M3–M6 可依赖的公开 DTO 与稳定身份，不提前实现后续算法。

## 独立复审

审查者只读取 clean-room 规则、M2 计划/需求、新 CLI 源码与测试，未读取 `projects/legacy/src`。首轮发现并促成修复：多产出易货的部分批次数、Profile edition 持久化、四种价格口径的真实选择、环境相关 skip。修复后复核 214 项相关测试及全部静态门禁，最终结论 **Approve**。
