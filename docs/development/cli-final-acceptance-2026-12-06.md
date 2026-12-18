# CLI v1 最终验收

2026-12-06 在已解除 Git 管理的 `projects/cli/` 完成验收，结论为 **READY**。验收环境为 Windows、CPython 3.12.14，运行版本为 CLI `1.0.0`，数据库架构为 v20。

## 项目清理

- 以 M7 提交 `b39c487` 为基础核对原有 15 个本地分支。根目录汇总了已验收的 CLI 实现、未知物品价格查询回归及其测试、`py.typed` 和 T00 交接记录。移除 Git 管理前，保留文件的 Git diff 检查通过。
- 主项目的 `.git` 和关联工作树的 Git 指针已移除。RatScanner 与 Cultist Circle 的独立 Git 历史按用户确认保留。
- 新版 WebUI 的实现和本机设计资源已移除。[保留的单文件设计模板](../design/webui-reference/paper-dashboard/examples/04-paper-dark/index.html)内嵌了四份样式、图标字体和 MIT 许可。
- 冻结旧版已删除。删除前核对了[旧版前端资源归档](../migration/archive/legacy-webui-frontend.zip)的五个相对路径和原始文件大小，共计 379,232 字节，ZIP 完整性验证通过。
- 四处旧工作树路径存有九处受 Windows 权限保护的历史测试缓存。这些工作树的项目源码、旧版实现和 Git 指针均已移除。本轮验收生成的临时数据库、临时安装环境和缓存已清理。

## 验收门禁

| 检查 | 命令或证据 | 结果 |
|---|---|---|
| 依赖锁定和同步 | `uv lock --check --offline`、`uv sync --frozen --offline` | 退出 0 |
| 全量测试 | `python -B -m pytest -q -r a -p no:cacheprovider --basetemp <隔离目录> --cov-report=term --cov-report=json:<输出文件>` | 退出 0。1,616 通过，0 失败、跳过或 xfail，耗时 12 分 31 秒 |
| 覆盖率 | [Coverage JSON](../../projects/cli/.test-runs/cli-final-20261206/coverage.json) | 行覆盖率 **96.44%**，分支覆盖率 **91.37%**，含分支计量的总覆盖率 **95.12%**，超过 95% 门槛 |
| Lint / 格式 | `ruff check .`、`ruff format --check .` | 退出 0。脱离 Git 后显式排除生成目录，源码和测试检查通过 |
| 类型检查 | `mypy --no-incremental src tests` | 退出 0，177 个源文件通过 strict mypy |
| 文档与独立预期 | `validate_design_artifacts.py`、`validate_m3_golden.py` | 退出 0。文档链接、100 项决策及 9 份独立预期夹具通过 |
| 离线构建与安装 | `uv build --wheel --offline`、`uv pip install --offline` | 退出 0。独立环境验证 `about`、v20 建库与状态、仪式配方列表及 9 组帮助。中英文各提供相同的 48 个命令 |
| 隔离和静态隐私 | `test_clean_room.py`、`test_scanner_static_privacy.py`；检查 wheel 内容和依赖元数据 | 通过。离线规则和识别资源随包分发，wheel 的运行依赖为空 |

## 功能复验

| 功能 | 验收依据 |
|---|---|
| CLI、目录、经济、进度 | 支持的旧数据库架构升级到 v20，备份恢复、导入预览及发布、缺价语义、三模式隔离、获得路线和出售出口。未知物品回归断言返回 `catalog_item_unknown`。 |
| 配装与结果 | 六个配装入口、不可变结果、重新定价和导出通过业务夹具及独立预期核验。 |
| 市场 | 市场雷达、三模式共同窗口、固定配装成本、双方向差价以及 5,001 项性能夹具通过。 |
| 仪式 | 固定项、替代方案、配方历史、跨模式克隆、计时生命周期以及 200 候选性能夹具通过。 |
| 扫描 | 离线图片识别、纠正隔离、脱敏诊断与 2560×1440 性能夹具通过。 |

离线重放真实目录快照，加载 5,442 个物品、497 个预设和 88,899 条关系。配装优化、预设改装、头部兼容、敏感性分析分别耗时约 0.75、1.10、0.72、5.39 秒。配装优化因真实数据存在缺价返回 `FEASIBLE`，另外三条返回 `OPTIMAL`，与预期一致。实际在线刷新路径以模拟网络测试验证。

[全量测试日志](../../projects/cli/.test-runs/cli-final-20261206/pytest.log) · [真实目录基准](../../projects/cli/.test-runs/cli-final-20261206/m3-real-catalog.json) · [最终 CLI wheel](../../projects/cli/.test-runs/cli-final-20261206/dist/tarkov_optimizer_cli-1.0.0-py3-none-any.whl)
