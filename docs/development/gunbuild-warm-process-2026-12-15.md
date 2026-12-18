# 公网同属性替换进程复用实验

2026-12-15 在云端 2 vCPU、3,723 MiB、Ubuntu 24.04.4、Python 3.12.3 上隔离测试。使用试用版 trial-sample-4 的代码与公开目录副本。没有修改在线服务。推荐复用公共快照及物品采购投影，每个请求由独立子进程重建专属模型。

## 实测结果

| 比较路径 | 8 次替换平均 | 6 次默认 | 2 次自定义 |
|---|---:|---:|---:|
| 第一轮冷启动 | 2,776 ms | 2,762 ms | 2,817 ms |
| I 预热 Python 和依赖 | 1,930 ms | 1,914 ms | 1,979 ms |
| S 加三模式公开快照 | 959 ms | 950 ms | 987 ms |
| M 再加固定样例模板 | 399 ms | 204 ms | 985 ms |
| 第二轮冷启动 | 2,763 ms | 2,744 ms | 2,821 ms |
| P 预热 Python、公开快照和公共采购投影 | 369 ms | 368 ms | 371 ms |

M 仅为每个模式预建同一个项目公开基准输入的模型。请求完全匹配才命中，改预算及排除项时退回 S。P 在启动时按模式生成所有目录槽位涉及的 7,338 条公开物品采购投影。子进程独立选择和组装所需记录，继续执行现有约束、核验、替换检索和 Markdown 生成。尚未复用可变的 CP-SAT 实例、搜索状态或访客专属模型。

P 相对同期冷启动下降 86.6%，8 次范围 361.0–375.2 ms。一次预热约 14.9 秒，预热父进程 RSS 约 223 MiB，子进程峰值 RSS 约 202 MiB。两个数字含共享页，不能直接相加作为物理内存增量。I、S、M 在同一个预热父进程内分别使用不同层，I、S 的父进程内存不能据此单独推算。

## 数据与隐私边界

使用相同公开基准，PVE、PVP、PVPS 各两次替换，另用 PVE 新增正预算并清空排除项做两次替换。只涉及一个基准起点，自定义样例不代表所有复杂约束。按各轮同一请求逐份比对完整返回结构，含候选、价格、预览与 Markdown，32 次预热输出与对应冷启动一致。工作进程计时包含进程创建、进程间通信、计算和退出，不含首次主求解、HTTP、外层签名、压缩和浏览器渲染。

预热父进程在提交测试请求前独立启动，只持有固定公开输入和公共快照。每个子进程通过单独的本地套接字接收一次请求，写入随机隔离标记，退出后由父进程回收。每次检查标记没有传回父进程或后续子进程。测试工具在内存中充当浏览器，不读取访客流量。该验证没有证明系统级内存擦除或云平台日志策略。

生产接入建议使用独立、单线程的预热进程。避免从已经处理过请求的 HTTP 进程派生子进程。公开数据或规则换版后预热新版本并核验，禁止跨模式、跨版本复用。继续由页面持有签名预览，关闭访问日志、交换与核心转储。还需验证超时、断连回收、资源上限、异常重启及长期压力。参考 [Linux fork](https://man7.org/linux/man-pages/man2/fork.2.html)、[Python 3.12 os.fork](https://docs.python.org/3.12/library/os.html#os.fork) 和 [gc.freeze](https://docs.python.org/3.12/library/gc.html#gc.freeze)。

## 复测

将[基准脚本](benchmarks/gunbuild-warm-process.py)放入原服务器私有基准目录，保留 case.json 和当前只读发布快照。脚本只在基准进程内替换数据加载入口，临时副本位于 /dev/shm。两轮退出码均为 0。测试前后线上服务进程号和版本未变，首页响应 200，基准进程已全部退出。[采样明细](benchmarks/gunbuild-warm-process-2026-12-15.json)

```sh
cd $GUNBUILD_BENCH
export GUNBUILD_COLD_REF=/opt/gunbuild-trial/trial-sample-4
export PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
ulimit -c 0
timeout 360 nice -n 15 /opt/gunbuild-trial/venv/bin/python -B -u gunbuild-warm-process.py
BENCH_PUBLIC_PARTS=1 timeout 360 nice -n 15 /opt/gunbuild-trial/venv/bin/python -B -u gunbuild-warm-process.py
```
