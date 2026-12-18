# 同属性替换即时预览验收

## 本机先行验收 · READY

在 `projects/webui` 运行以下检查并审阅本机改动后，才进入试用版更新。项目主目录无 Git 仓库。使用改动前文件快照逐项比对，检查了对比接口、预览状态、结果操作和对应测试。确认保存及导出继续按服务端签发的键重新验证，未将前端显示数据当成写入依据。无新增依赖、外部请求、凭据或启动流程变更。

| 检查 | 退出码 | 结果 |
|---|---:|---|
| `uv lock --check --offline`、`uv sync --frozen --offline --check` | 0 | 依赖环境一致 |
| `python -B -m unittest discover -s tests -q` | 0 | 32 项通过，失败和跳过均为 0 |
| `python -B -m coverage run --branch --source=src/tarkov_optimizer_webui -m unittest discover -s tests -q` | 0 | 同一组 32 项，含分支的覆盖率 83%，equivalents.py 为 86%。使用 CLI 环境的 coverage，未统计浏览器 JavaScript 和独立子进程 |
| `ruff check .`、`ruff format --check .`、`mypy src`、`node --check` | 0 | 20 个 Python 文件格式检查，9 个源文件类型检查，15 个脚本语法检查 |
| `uv build --wheel --offline` | 0 | 核对 wheel 中修改的后端与前端内容 |
| `python -B tests/equivalents_browser.py` | 0 | 真实循环服务与无头 Chrome，未记录控制台和页面错误 |
| `python -B tests/build_policies_browser.py`、`python -B tests/unpriced_policy_browser.py` | 0 | 偏好及 14 组从零、预设缺价回归通过 |

### 关键判定

- [接口用例](../../projects/webui/tests/test_webui.py)中的 600 和 620 两个选项，后者的提前展示数据与切换后返回的树、节点和批次一致。拒绝用客户端构造的方案保存。
- [浏览器用例](../../projects/webui/tests/equivalents_browser.py)使用独立合成目录。主动阻止请求发出，选中后即应看到新分支与 777 + 200 + 30 = 1,007 的支出。核对提示、忙碌状态可见，保存、复制、导出和恢复均不可用。
- 双击、其他行和键盘入口、切至已算完的 PVP 再切回 PVE 均未产生第二次替换。故意拒绝请求后恢复上一次确认的结构与详情，再次选择成功。后续连续替换、恢复及已保存记录和文件输出核对通过。
- 互斥范围是当前页面。后台仍要更新下一轮可选项，用户无需等候这些计算才看到新方案。

## 公网试用版 · READY

本机先行验收通过后，在 `projects/gunbuild-trial` 运行 `python -B build.py`、`node --check dist/trial.js`、`ruff check .` 与 `ruff format --check .`，退出码均为 0。核对差异时检查了候选只读展示、签名令牌传递、页面内缓存及失败回滚。发布前用合成数据验证了七节点到六节点的同步切换、核对和缓存恢复。服务器接收原有签名选项，展示数据不参与授权或计算。

发布包通过压缩完整性及部署前检查。服务 active、enabled，部署文件与程序包一致，运行库完整，访客设置、档案和结果表为空。应用访问日志保持关闭。

运行 [公网浏览器测试](../migration/archive/gunbuild-trial-review-20261216.zip) `python -B verify.py http://192.0.2.10`，退出码 0。真实求解后，在发出网络请求前核对候选价格、结构和全树锁。模拟中断恢复原树和 Markdown，再放行一次真实请求，确认预览和返回的节点一致。恢复原方案命中页面缓存，没有新增比较请求。三个界面状态在 14 种 16:9 尺寸下共 42 组检查通过，图标、五项默认禁用名单、Markdown、跨标签页隔离和刷新重置通过。未启用公网保存或导出，无持久化缓存。
