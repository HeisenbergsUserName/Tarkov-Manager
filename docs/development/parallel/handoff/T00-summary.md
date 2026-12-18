# T00 Git baseline handoff

日期：2026-09-28
状态：READY WITH DOCUMENTED LIMITATIONS

## Git baseline

- 起始 HEAD：`04b3a494373f301f087ef5efbc6614d70bb6bb53`（`main`）。
- 工作分支：`codex/t00-baseline`。
- baseline commit：`adba7cd2d60f030c215b60575369e4622acc1b8b`。
- annotated tag：`parallel-base-m3-20260928`。
- tag object：`04910fb74a9d74a5ee55c4b51fbfa394f1bcd7fa`。
- tag target：`adba7cd2d60f030c215b60575369e4622acc1b8b`。
- 仓库 object format：`sha1`；上面的 40 字符 commit ID 是本仓库的完整对象 ID。

baseline commit 含拆分后的完整项目状态。由于 commit 无法在自身内容中记录自己的最终 SHA，本交接文件作为 tag 之后的独立文档 commit 提交；tag 保持指向经过验收的 baseline commit。

## 精确暂存范围

仅暂存以下已审查白名单：

- 根部 `.gitignore`、`Readme.md`、`AGENTS.md`；
- `docs/**`；
- `projects/cli/**`；
- `projects/legacy/**`；
- move manifest 对应的旧根路径删除：`Prompt.md`、`config/`、`doc/`、`items/`、`pyproject.toml`、`src/`、`start_webui.cmd`、`start_webui.vbs`、`tests/`、`uv.lock`。

未使用 `git add -A`、`git reset` 或 `git clean`。以下本机状态均未跟踪：虚拟环境、pytest/mypy/Ruff/coverage 缓存、audit/test 临时目录、`projects/cli/var`、legacy runtime output/config snapshots、`references/external` 与本地 Agent/editor 状态。commit 前检查结果：

- 非忽略未跟踪文件：0；
- 未暂存 tracked 修改：0；
- tracked-but-ignored 文件：0；
- staged runtime/cache 路径命中：0。

## 目录移动证据

- 冻结 legacy 应跟踪文件：2,956；额外非忽略 legacy 文件：0。
- 旧 `src/` 61 文件、`tests/` 40 文件、`items/` 2,842 文件逐文件 Git blob 对照：0 mismatch。
- 10 份行为合同/设计按 `repository-layout.md` 移至 `docs/requirements/contracts` 与 `docs/requirements/designs`。
- rename-aware review 识别 2,952 个 100% rename；其余合同/设计及 5 个既有 legacy 文档/配置差异均逐项审查。
- 未读取或解释 `projects/legacy/src` 内容；legacy source 只参与自动 Git blob 完整性比对和 Git 暂存。

## 门禁证据

从 `projects/cli/`：

```text
.venv\Scripts\ruff.exe check src tests
PASS

.venv\Scripts\ruff.exe format --check src tests
PASS: 90 files already formatted

.venv\Scripts\mypy.exe --no-incremental --strict src tests
PASS: 90 files

.venv\Scripts\pytest.exe -q --basetemp .test-runs\t00-full-20260928-a -p no:cacheprovider
802 passed in 243.21s
0 skipped / 0 xfailed
branch coverage 95.09% (required 95%)
```

修复相关聚焦回归：`60 passed in 13.27s`。

从仓库根部：

```text
projects\cli\.venv\Scripts\python.exe docs\development\validate_design_artifacts.py
PASS: links, 100 decisions, readiness, golden hashes, embedded Markdown

projects\cli\.venv\Scripts\python.exe docs\development\validate_m3_golden.py
PASS: 9 M3 golden fixtures and manifest hashes independently recomputed

git diff --check
PASS
```

Clean-room/安全检查：

- 新 CLI source/tests 中 `projects/legacy/src` 引用：0；
- 新 CLI source/pyproject 中禁用网络/UI 框架命中：0；
- 新 CLI、docs 与根规则中的常见私钥/API token 模式命中：0；
- 没有浏览器/WebUI 验收：当前项目和 T00 均为 CLI-only，且未改变 UI。

## Tag worktree 验证

从 tag 建立一次性 detached worktree 后验证：

- HEAD 精确为 baseline commit；
- worktree status clean；
- `AGENTS.md`、`docs/`、`projects/cli/`、`projects/legacy/` 全部存在；
- tracked counts：docs 85、CLI 94、legacy 2,956；
- tracked runtime/cache 路径：0。

验证 worktree 已移除，没有遗留临时副本。

未来 T10 的精确创建命令：

```powershell
git worktree add "..\worktrees\t10-head" -b codex/t10-m3-head-taxonomy parallel-base-m3-20260928
```

## 已知限制

- 当前环境没有 PATH `uv`、`.venv\Scripts\uv.exe`，且 `.venv\Scripts\python.exe -m uv --version` 返回 `No module named uv`；因此未运行 `uv lock --check`，也未联网安装工具。
- M3 保持 In progress。schema v13 preset/type、result export 与 head taxonomy provider 的新增切片独立审查，以及 production orchestration/solver、Loadout CLI、result save、正式 taxonomy、真实 Catalog 性能和最终 M3 验收仍未完成。
- T00 未实现任何新产品功能。
