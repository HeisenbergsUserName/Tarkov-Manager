# Linux 流量监控

这个工具独立于 Tarkov Manager。它有自己的 [Python 依赖](pyproject.toml)、[systemd 单元](linux-traffic.service)、[请求转发入口](ingress.py)、[采样器](usage.py)和[报表](report.py)。运行时不导入项目核心、不读取游戏数据，也不要求网站嵌入统计脚本。应用可以绕开本工具在回环地址单独运行。

## 统计口径

- 每分钟读取 Linux 的 `/proc/net/dev`，按网卡记录接收和发送字节差。忽略回环接口，重启后的第一次读取只建立基线。计数器重置不会产生负流量。
- 网卡计数包含其他服务和更新器的网络活动。虚拟接口和物理接口可能包含同一批数据，报表逐接口列出。按 IP 过滤只影响 HTTP 明细，不会把网卡字节数归到某个访问者。
- 反向代理只向显式配置的回环端口转发。访问记录取 TCP 对端 IP，忽略伪造的转发头。保存时间、来源 IP、允许的请求类型、HTTP 状态、结果分类和处理毫秒数。原始 URL、查询串、Cookie、请求参数与响应不写入统计库。未知路径统一归类为 other。
- 请求类型由 [routes.json](routes.json) 设置。服务器独立统计可以看到实际 HTTP 请求，无法得知没有引起网络请求的页面内点击。签名比较与选择候选使用不同请求路径。流式响应的状态表示 HTTP 层结果，页面中显示的业务错误不一定会改变 HTTP 状态。
- 新工具使用 `/var/lib/linux-traffic/access.sqlite3`，保留明细最多 30 天，每小时回收，提前一小时清理避免过期。主数据库上限 256 MiB，空间不足时先回收较早的访问明细。写入队列最多保留 8,192 条，正常运行时每秒提交，异常退出可能损失尚未提交的记录。报表包含累计丢弃条数。
- 管理接口不对外开放。访问报告默认含 IP，向他人分享前请脱敏。

## 查看

使用 Windows PowerShell 7.3 以上版本，从本目录运行。先按[部署配置](../../docs/deployment.md)导入 SSH 环境变量。按北京时间展示。

```powershell
# 只取汇总和每个网络接口的流量
.\scripts\usage.ps1 -Hours 24 -Limit 0 -Recent 0
# 回看 7 天，附最近 30 条明细
.\scripts\usage.ps1 -Hours 168 -Recent 30 -Json
```

Linux 上也可以本机执行。

```bash
sudo /usr/bin/python3 -I -B /opt/linux-traffic/live/report.py --hours 24 --limit 0 --json
systemctl status linux-traffic
```

## 构建和部署

在本目录安装并验证独立依赖。

```powershell
uv sync --frozen
uv run --frozen python -B -m unittest discover -s tests
uv run --frozen python -B build.py
```

把 `dist/linux-traffic.tar.xz` 解到独立版本目录，准备与 `versions.json` 匹配的 Linux Python 3.12 环境。当前安装的版本链接为 `/opt/linux-traffic/live`，运行环境为 `/opt/linux-traffic/runtime`。按照[部署配置](../../docs/deployment.md)生成 systemd 环境文件和证书路径配置。对新配置先用回环地址和空闲端口测试，再切换 HTTP 入口。

正式入口监听 TCP 443，转发至 127.0.0.1 的 18766 端口。UMask 为 0077，StateDirectory 权限为 0700。请求统计和网卡统计共用流量工具私有库，游戏应用无法访问。停用流量代理会中断这一公网入口，回环站点和数据更新器仍可运行。

网页计算请求在同一条 NDJSON 连接中先等待再执行，入口的回环请求总超时为 260 秒，单次连续读等待上限为 130 秒。这样排队最长接近一轮计算时，仍保留完整求解和传输时间。排队和进度响应内容不会写入访问记录。

## IP 证书和续期

保留 TCP 80 和 443 的公网入站规则。linux-redirect 在 80 上单独响应 HTTP-01，其他 GET 和 HEAD 按原路径及查询参数返回 308，拒绝明文 POST。验证根目录为 `/var/www/tarkov-acme`，其中只允许管理员写入。443 使用 systemd LoadCredential 将证书链和私钥交给独立的动态用户，私钥不进入代码包或网站目录。

本机 Certbot 5.12.1 安装在服务器独立环境 `/opt/certbot`。首次部署先让 80 能读取验证目录，使用 `certbot certonly --preferred-profile shortlived --webroot -w /var/www/tarkov-acme --ip-address "$PUBLIC_HOST" --cert-name "$PUBLIC_HOST"`。首次签发完成后，在解包目录执行 `sudo env PUBLIC_HOST="$PUBLIC_HOST" bash configure-host.sh`。后续由 linux-cert-renew.timer 每六小时检查一次，随机延迟最多 15 分钟。证书变化时重启入口，校验实际返回的证书指纹。未到续期时间且证书一致时不中断服务。续期重启可能短时中断新连接。

```bash
sudo systemctl list-timers linux-cert-renew.timer
sudo journalctl -u linux-cert-renew -n 30
sudo /opt/certbot/bin/certbot renew --dry-run --cert-name "$PUBLIC_HOST" --no-random-sleep-on-renew
sudo systemctl start linux-cert-renew.service
```
