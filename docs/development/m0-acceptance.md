# M0 acceptance record

状态：Complete（2026-09-20，同一最小上下文独立审查 Agent 最终结论：Approve）。本文记录 M0 的可重复证据；它不表示 M1 功能已经实现。

## 1. Scope and approved product changes

- 旧版完整移动到 `projects/legacy/` 并冻结；新版在 `projects/cli/` clean-room 实现。
- CLI v1 不提供 HTTP、WebUI、后台 Job Service、token、常驻伴随进程、屏幕捕获、全局热键或覆盖层。
- 旧版自动写 `output/` 改为显式 `result export`；已有目标默认不覆盖。
- 三模式比较固定 PVE/PVP/PVPS 三列，单列失败允许整体 `partial`，绝不补零或跨模式回退。
- 旧数据只读导入；任何旧文件的移动、修改或删除不属于新版命令权限。

以上是批准的产品形态变化，不允许借此改变需求 1–4 的金额公式、缺失语义、模式隔离、稳定排序或重验要求。

## 2. Frozen legacy verification

拆分前执行并通过：

```powershell
uv lock --check
uv run ruff check .
uv run mypy src
uv run pytest
```

拆分后在 `projects/legacy/` 执行结果：

- Ruff：通过；
- mypy：`Success: no issues found in 56 source files`；
- pytest：`434 passed, 2 warnings`，coverage `95.05%`，约 39.55 秒；
- 旧 CLI 输入 `0` 正常退出，退出码 0。

拆分后的第一次 `uv lock --check` 与虚拟环境建立并发，因临时 `.venv` 无效而失败；随后本轮 sandbox 中 `uv` 不再位于 PATH。该检查只具有“拆分前通过且 lockfile 未修改”的证据，不能写成拆分后已重新通过。M1 建立独立环境时必须再次运行新版 lock 校验。

## 3. Move-integrity evidence

Git blob 对照以旧路径 `src/`、`tests/`、`items/` 为来源，以 `projects/legacy/` 下对应新路径为目标：

| 集合 | 文件数 | path + blob 聚合 SHA-256 |
|---|---:|---|
| all | 2943 | `463646eb0e7d75dcbd9618859c80a48fa216ac7e71cc858aad14b9352d9d1e83` |
| `src/` | 61 | `5a554ed540f7b6f935d18be6b70f54579ecebb1deebcd46111bc4bfa85ff40bc` |
| `tests/` | 40 | `94962adfa261890fa063081c1b29616154cd8e10227b991ad7998579f7e18788` |
| `items/` | 2842 | `fc0cd403620400bc18be8634b724042dcab07c712dfd76cbdb409dcfc19cb78c` |

逐文件比较结果为 2943 matched、0 mismatches。该证据证明搬移没有改变受 Git 管理的旧源码、测试和 item 资源；它不覆盖原本未跟踪的运行缓存。

## 4. Legacy black-box baseline

旧 CLI 菜单输出按以下规则规范化：UTF-8 解码、CRLF 转 LF、去除每行尾随空白、保留菜单顺序和最终提示、不包含绝对路径或时间。规范化 SHA-256：

```text
515cf51c49c7e7c91267475724a6b63f0c59da35654ba927f6ae766214051958
```

该 hash 只用于证明冻结入口仍可启动，不要求新版复制菜单文字或编号。

## 5. Independent semantic golden set

Manifest：[`golden/manifest.json`](golden/manifest.json)。它把字段分为 exact、set-equivalent、ignored 和 approved-difference；每个 fixture 都记录 requirement IDs、唯一 acceptance ID、oracle 类型、逐项规范化类别和 SHA-256。当前共 7 个 fixture。失败关闭的验证命令：

```powershell
python docs/development/validate_design_artifacts.py
```

该 verifier 会检查缺失/额外 fixture、metadata、重复 acceptance ID、SHA-256、JSON 可解析、100 项决策覆盖、文档链接和 HTML 内嵌 Markdown；任一不符退出 1。2026-09-20 实际输出：

```text
PASS: links, 100 decisions, readiness, golden hashes, embedded Markdown
```

Fixture 覆盖批次向上取整、三模式 partial、语言不改变数值身份、旧资源幂等导入、WAL 恢复安全、仪式 1 单位边界和 Scanner 阈值未签署时失败关闭。它们均从合同手算或状态机推导，不复制旧测试。

## 6. Design closure checklist

| Gate | Evidence | Status |
|---|---|---|
| 100 项议题都有默认选择 | `selected-decisions.md`、`decision-readiness.md` | Pass |
| CLI 与 Future service/desktop 分离 | CLI clean-room 设计 §2/§6，产品设计 §14/§16–17 | Pass |
| 需求 1–4 优先级不被议题覆盖 | CLI clean-room 设计 §3 | Pass |
| 平台、数据、配装、市场、Scanner、Ritual 有正式合同 | contracts 01–09 | Pass |
| 每张 SQLite 表有唯一 writer | `database-ownership.md` | Pass |
| 老功能隐藏子流程已列出 | `legacy-feature-parity.md` 补充表 | Pass |
| 旧版物理完整性和运行基线 | 本文 §2–4 | Pass |
| 独立手算 golden 可复核 | 本文 §5 | Pass |
| 同一独立审查 Agent 复审 | 四轮均由 `clean_room_design_review` 执行；最终 `Approve` | Pass |

M0 退出条件已满足。后续任何合同变化都必须重新运行 verifier，并判断是否需要重新独立审查。
