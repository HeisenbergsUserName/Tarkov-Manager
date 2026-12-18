# Tarkov Manager

Tarkov Manager 提供《逃离塔科夫》的枪械配装、头部装备兼容性查询、跳蚤市场分析和物品查询。代码包与命令行工具沿用 Tarkov Optimizer 的名称。

首次克隆后，请安装 [uv](https://docs.astral.sh/uv/) 和 Python 3.12 或更高版本。仓库不包含个人数据库、已保存方案和本机图标缓存。在「数据与档案」中初始化数据库，再按需导入物品目录和对应模式的行情数据。图标缺失时工作台会显示通用图标。

Tarkov Optimizer 使用同一份[业务核心](projects/core/README.md)，分别运行于 Windows 本机和 Linux 服务器。[Linux 网页](projects/server/README.md)使用相同的工作台和公开数据，不保存个人档案或方案。服务器每半小时从 Tarkov.dev 更新三种模式的报价，保留滚动 30 天的价格记录。Windows WebUI 与无界面 CLI 共享 `projects/cli/var/tarkov_optimizer.db`，并沿用相同的物品目录、经济、玩家档案、配装和市场分析逻辑。

Windows 安装 uv 后，双击根目录的 [启动WebUI.cmd](启动WebUI.cmd) 即可启动服务并用默认浏览器打开工作台。点击页面左下角的「结束本机服务」并确认，页面会尝试关闭当前标签页，启动窗口随服务退出自动关闭。

工作台按本机 2560 × 1440 桌面设计。直接输入物品名称搜索，或进入「枪械配装」「头部兼容」「跳蚤分析」「物品查询」。「跳蚤分析」按当前模式在同一张表中展示行情、手续费和差价。在「已保存结果」按名称、日期和模式查找具体配装，选中后可重新计价或替换物品。

本版 CLI 提供 32 个命令，数据库版本为 17。GunBuild 计算完成后，在右上角选择「保存结果」，或展开下方「详情」按当前格式和内容导出、复制。直接使用 CLI 时，参见[计算后的配装操作](projects/cli/README.md#计算后的配装操作)。此前版本 18 至 20 的数据库或备份无法直接打开或恢复。本机主库已完成一次性转换。参见[本版变更与验收](docs/development/desktop-workbench-2026-12-14.md)。

在根目录直接使用 [tarkov.cmd](tarkov.cmd) 调用无界面 CLI。它与 WebUI 共用同一套依赖，无需先启动网页服务。首次使用空库时执行 `.\tarkov.cmd db init`，然后按需导入本地数据或显式刷新。

```powershell
.\tarkov.cmd --format json about
.\tarkov.cmd --format json db status
```

- [安装与命令说明](projects/cli/README.md)
- [启动本机 WebUI](projects/webui/README.md)
- [共享核心与平台后端](projects/core/README.md) 说明两端的代码复用、部署入口和测试方式。
- [部署环境变量与 SSH 配置](docs/deployment.md)
- [Linux 网站与市场数据更新](projects/server/README.md)
- [独立 Linux 流量统计工具](tools/linux-traffic/README.md)
- [需求、决策和开发文档](docs/README.md)
- [里程碑与验收记录](docs/development/implementation-status.md)
- [旧版前端资源归档](docs/migration/archive/legacy-webui-frontend.zip)
- [保留的单文件设计模板](docs/design/webui-reference/paper-dashboard/examples/04-paper-dark/index.html)
