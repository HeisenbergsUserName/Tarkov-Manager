# Linux 部署和远程验收

本机 WebUI 和 CLI 无需服务器配置。只有部署 Linux 服务、运行远程检查或查询流量时才需要下列变量。本文和历史资料中的 `192.0.2.10` 是示例地址，历史发行目录名已替换为代号。

## Windows 运维环境

在仓库根目录执行一次 `Copy-Item .env.example .env.local`。已有配置时跳过复制。用实际值编辑 `.env.local`，每行格式为 `名称=值`，路径可含空格，无需引号。该文件由 Git 忽略。也可以直接在进程中设置同名环境变量。

| 变量 | 用途 |
| --- | --- |
| `PUBLIC_HOST` | 站点 IPv4 地址，不含协议或端口。HTTPS 直连测试只需这一项。 |
| `TARKOV_SSH_USER` | SSH 远程用户名 |
| `TARKOV_SSH_KEY` | 仓库以外的私钥文件绝对路径，不填写私钥内容 |
| `TARKOV_SSH_KNOWN_HOSTS` | 已独立验证过主机指纹的 known_hosts 文件绝对路径 |

使用 PowerShell 7.3 或更高版本，每个新会话先导入本机配置。导入脚本只设置当前进程的变量，不执行文件内容。SSH 使用非交互模式和严格主机校验。缺少变量或文件时应先补齐配置。

```powershell
.\tools\import-deployment.ps1
.\projects\deploy\server\status.ps1
.\tools\linux-traffic\scripts\usage.ps1 -Hours 24 -Limit 0
```

从同一终端运行[服务器验收](../projects/server/README.md)时，Python 会继承这些变量。不要把工作站的 SSH 变量或本机配置文件复制到服务器。

## Linux 站点配置

1. 在服务器管理终端设置 `export PUBLIC_HOST=192.0.2.10`，将示例换成实际 IPv4 地址。按[证书说明](../tools/linux-traffic/README.md)准备证书。已有同名证书的站点无需重复签发。
2. 在解压后的流量工具目录运行 `sudo env PUBLIC_HOST="$PUBLIC_HOST" bash configure-host.sh`。脚本验证地址和证书文件，生成 `/etc/tarkov-manager/public.env` 与 `/etc/systemd/system/linux-traffic.service.d/tls.conf`，并重新加载 systemd。后者只为 LoadCredential 指定实际证书路径，不复制私钥。
3. 按[部署步骤](../projects/server/README.md)安装服务单元，重新加载 systemd 并在维护窗口启用或重启对应服务。核验主站、重定向、证书续期与健康检查。更换地址时先准备新证书，再重复上一步并重启服务。

从原先写死站点地址的单元升级时，请先生成以上两个配置文件。只更新代码不会改变已运行的服务器。历史试用站压缩包只供审阅，不用于部署。
