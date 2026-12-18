# 本机 WebUI 验收

2026-12-06 完成本机 WebUI。浏览器端文件由 Gemini 4 Hydrogen Medium 实现，Codex 负责页面关系、API、数据库接线和验收。视觉采用指定的 [Paper Dashboard 暗色模板](../design/webui-reference/paper-dashboard/examples/04-paper-dark/index.html)。 [页面和命令归属](../requirements/contracts/requirement-10-local-webui.md)

## 功能与数据

- 八个工作区覆盖 CLI 的 48 个叶子命令。服务由已安装的 CLI 参数解析器生成契约，并在短生命周期进程中调用 `tarkov_optimizer_cli.cli.run`。
- 默认使用 `projects/cli/var/tarkov_optimizer.db`。数据发布、计算、保存、替代、重价、备份/恢复、角色档案和图片识别沿用终端的数据库及业务逻辑。长期或取消中的任务保留 CLI 给出的进度、证明和状态。
- 发现目录发布丢掉仪式所需基础价后，在 CLI Catalog 契约增加可选 `basePrice`，保留在数值身份中。以原实价归档在隔离库通过后升级默认共享目录。5,234 项有三个模式一致的基础价，2 个上游基础价不一致的条目保留缺失。原实价快照和模式价格均保留，升级前由 CLI 建立了备份。
- 实价跨模式仪式克隆发现采购候选包含重复路线证据。在共享 CLI 层消除重复证据，保留不同成本或容量的报价，目标模式重新计算成功。

## 验收记录

| 范围 | 结果 |
|---|---|
| HTTP 命令矩阵 | 在独立 SQLite 库提交并实际执行 48 个不同命令，全部返回成功。包括初始化和迁移、恢复预览和应用、旧资源预览、各模式发布、保存和替代、仪式计划与启动/完成/取消/克隆、识别与纠错。 [矩阵回执](../../projects/webui/.test-runs/command-matrix.json) |
| 无头 Chrome | 2560×1440 检查八个页面及关键业务链，9 项通过。实测中文搜索和展示、PVE 真价路线、72,094 ₽ 含枪身配装、保存/查看/导出、三模式固定配装对比、仪式计划与完成及图片上传。无页面异常、无外部资产请求。 [浏览器证据](../../projects/webui/.test-runs/browser-smoke-dM2Jvt/browser-evidence.json) |
| WebUI 后端 | 9 项测试通过。覆盖 48 个命令的参数回转、同源限制、Windows 端口独占、共享库、恢复上传、版本冻结的物品名及协作取消。Ruff、格式和 strict mypy 通过。 |
| CLI 回归 | Catalog、仪式和 clean-room 相关 127 项通过。 |
| 安装 | CLI 与 WebUI wheel 在独立环境离线安装成功。确认 WebUI wheel 含完整 Gemini 静态资产和 48 个命令。 |

浏览器业务测试与命令矩阵使用隔离数据库。内置仪式规则仍为候选规则，WebUI 从 CLI 响应显示警告和证明范围。

[配装页面截图](../../projects/webui/.test-runs/browser-smoke-dM2Jvt/loadouts.png) · [启动说明](../../projects/webui/README.md)

## 侧栏选中箭头

修复前，选中行在纵坐标 144 至 459 像素间切换，箭头固定在 183 像素。Gemini 将固定边界凹口改为随当前选中行定位的指示元素。项目的前端、后端和验收分工已写入 `AGENTS.md`。

- 2560×1440 无头 Chrome 对八个页面、浏览器前进与后退、深链接重载共做了 11 次像素检查。全部通过，箭头中心与选中行的最大偏差为 0.5 像素。既有 9 项 WebUI 业务用例也全部通过。 [箭头修复前的证据](../../projects/webui/.test-runs/sidebar-notch/evidence-before.json) · [修复后证据](../../projects/webui/.test-runs/sidebar-notch/evidence.json)
- 无头验收结束后，通过 ComputerUse-Chrome 在真实 Chrome 分页上导航。再次核对同样的 11 个状态，箭头和选中行中心的纵坐标全部一致。验收结束后关闭了临时测试标签。
