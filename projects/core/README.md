# 同一核心，两种运行环境

[Windows 本机](../webui/README.md)提供桌面 WebUI 和无界面 CLI。[Linux 服务器](../server/README.md)使用完整的工作台页面，禁用本机专属的持久化操作。两端使用同一个 Python 核心包 `tarkov-optimizer-core`。每端的启动入口负责选择后端和开放的功能，浏览器请求无法切换后端。

| 目录 | 负责内容 |
|---|---|
| [core/src/tarkov_optimizer_cli](src/tarkov_optimizer_cli) | 共享领域逻辑、命令解析、数据模型、求解、复验与结果格式。保留原模块名，便于复用 CLI 契约和已有测试。 |
| [core/src/tarkov_core](src/tarkov_core) | 两端共用的表单参数、目录索引、比较逻辑与[后端接口](src/tarkov_core/backend.py)。 |
| [webui](../webui) | Windows 服务、桌面专属功能和页面组件。安装两个命令入口。 |
| [backends/windows](../backends/windows/src/tarkov_windows) | 每个 WebUI 任务独立启动无窗口 CLI 子进程，流式接收进度，支持协作取消。 |
| [server](../server) | Linux 网站、只读接口白名单、签名、公开数据校验与市场数据更新。构建时打包相同的前端文件。 |
| [backends/linux](../backends/linux/src/tarkov_linux) | 预热进程、Linux fork 写时复制、单槽访问、断开与超时回收、父进程重启。 |
| [deploy/standalone](../deploy/standalone) 和 [deploy/server](../deploy/server) | 分别提供 Windows 启动脚本与 Linux 发布脚本、资源准备、systemd 服务配置。 |

## Windows

从仓库根目录启动 [WebUI](../../启动WebUI.cmd) 或运行下列任一命令。两种入口使用 `projects/webui/uv.lock`。CLI 直接执行命令，无需 HTTP 服务。WebUI 由任务队列管理线程与进度，经 `CommandBackend` 启动工作进程。每次计算读取本机数据，不复用 Linux 公共快照。

```powershell
.\tarkov.cmd --format json about
.\tarkov.cmd --format json db status
```

用户配置、档案、禁用名单和已保存方案沿用 `projects/cli/var/tarkov_optimizer.db`。备份和数据库不需要转换。命令参数见 [CLI 说明](../cli/README.md)。

## Linux

在 `projects/server` 构建发行包。网页服务经 `StreamingBackend` 调用常驻预热进程。预热时只加载发行版本的公开数据，PVE、PVP、PVPS 各用独立快照和索引。一次性子进程继承已预热的数据页，单独接收请求并完成计算。父进程不接触访客输入和结果。[独立流量工具](../../tools/linux-traffic/README.md)位于网站前方，单独接收 HTTP 请求和网卡计数，使用自己的依赖、进程和数据库。

公开服务提供原工作台的物品查询、配装、头部兼容和跳蚤分析。更新服务每 30 分钟刷新三种模式的公开报价，按上游观测时间保留 30 天的明细。运行库只读，启动和复验检查非公开表为空，输出接口拒绝保存和导出。用户选择随页面刷新而重置。发布包只包含共享业务模块、Linux 后端、网页服务和允许的资源，不带本机运行库与 CLI 启动器。部署步骤和隔离验收见 [Linux 发布说明](../server/README.md)。

## 开发与验证

在本目录运行核心回归。Windows WebUI 和 Linux 网站的集成测试分别在各自目录执行。核心不依赖任何平台后端、HTTP 服务或前端资源。平台包各自依赖核心，部署时只安装对应平台。通用后端目前没有独立使用场景，未增加占位实现。

```powershell
uv sync --frozen
uv run --frozen ruff check src tests
uv run --frozen mypy --no-incremental src tests
uv run --frozen pytest
```

从整合前的工程更新时，将 `projects/cli` 下的命令调用改为根目录的 `tarkov.cmd` 或在 `projects/webui` 运行 `uv run --frozen tarkov`。原 CLI 的源码、测试和开发依赖位于 `projects/core`。原 WebUI 的 arguments、choices、build_choices、head_choices 和 equivalents 模块改为从 `tarkov_core` 导入。Linux 部署单元位于 `projects/deploy/server`。更新共享代码后需要重新构建 Linux 包，已部署的发行目录不会自动变化。
