"""Generate the 100-decision readiness ledger from the reviewed HTML source."""

from __future__ import annotations

import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "docs" / "decisions" / "modular-refactor-decision-agenda-report.html"
OUTPUT = ROOT / "docs" / "decisions" / "decision-readiness.md"

OVERRIDES = {"A-06": 2, "A-07": 1, "E-08": 2, "L-04": 2, "L-05": 1, "C-10": 1, "P-07": 2, "G-05": 2, "G-08": 2}
FUTURE_ONLY = {
    "A-06", "P-01", "P-02", "P-04", "P-07", "P-09", "G-05",
    "S-04", "S-05", "S-06", "S-07", "S-12", "S-13", "S-14", "S-15",
}
SPECIFIC_CONTRACTS = {
    "D-01": "R7-FR-003",
    "D-02": "database-ownership.md / R7-FR-003",
    "D-04": "R7-FR-004",
    "D-05": "R7-FR-004/005",
    "L-09": "R8-FR-006",
    "M-03": "R4 Mode Contract / R9-FR-005",
    "M-04": "R4-FR-004",
    "P-03": "R7-FR-006 / R8-FR-006",
    "P-05": "R7-FR-006",
    "S-08": "R5-FR-001",
    "C-03": "R6-FR-002",
    "G-08": "本文件支持矩阵",
}


def main() -> None:
    html = REPORT.read_text(encoding="utf-8")
    match = re.search(r'<script type="application/json" id="issue-data">(.*?)</script>', html, re.DOTALL)
    if match is None:
        raise RuntimeError("issue-data not found")
    issues = json.loads(match.group(1))
    if len(issues) != 100 or len({item["id"] for item in issues}) != 100:
        raise RuntimeError("expected 100 unique decisions")

    lines = [
        "# Decision readiness ledger",
        "",
        "状态：100 项议题均已选择默认方案；本表区分“方案已定”和“功能已经实现”。选定不代表代码完成，也不代表未来阶段功能进入 CLI v1。",
        "",
        "## 已关闭的参数空白",
        "",
        "| 议题 | 当前默认值 | 何时允许改变 |",
        "|---|---|---|",
        "| D-04 旧 JSON 冲突 | M1 只接受 `items/**/*.json` 与可选 `config/disabled_items.json`；按内容 hash 幂等；同 id 不同内容、非整数、孤儿引用均零容忍阻塞 | 新数据域必须先新增版本化导入合同和 fixture |",
        "| D-05 发布必需资源 | Catalog：item id、类别、槽位/关系引用完整；名称至少有一个可展示值，缺翻译可显式回退。Economy：每个 mode 的 items 报价与 source UTC 必需；traders/barters/tasks 只有在声明 route capability 时必须同 generation 完整 | M2 用上游样本签署字段清单后只可收紧，不可静默放宽 |",
        "| L-09 求解时限 | 普通配装默认 30 秒、最大 120 秒；敏感性默认 120 秒、最大 600 秒；结果回显 effective limit | M3 在本机基准证明更安全后通过决策变更 |",
        "| M-04 三模式时间偏差 | source UTC 最大差 5 分钟为正常，>5 至 15 分钟标低置信，>15 分钟拒绝跨模式差异结论；各列原始事实仍可显示 | M4 受控样本校准后通过版本化阈值调整 |",
        "| P-01 Future service 并发 | 不适用于 CLI v1；若未来启用服务，初始上限为 CPU 重任务 1、网络刷新 2、总运行 3 | 服务化设计重新审查时 |",
        "| P-04 Future service TTL | CLI v1 无 job/token；显式保存 artifact 不自动过期。未来默认 job 状态 30 分钟、临时 result token 15 分钟 | 服务化设计重新审查时 |",
        "| S-08 识别阈值 | M6 基准签署前禁止 `accepted`，最多返回 `ambiguous`；候选最多 5 个 | 固定公开测试集达到预先签署的 precision/recall 后，阈值随 model version 发布 |",
        "| C-03 仪式加成 | 自动加成关闭；用户显式输入游戏显示阈值或调整值 | M5 以 1 RUB 边界证据签署公式和舍入阶段后 |",
        "| G-08 支持环境 | 只承诺本机验收：Windows NT 10.0.26200（注册表 25H2 build 26200.9457）、x64、Python 3.12.14；HTML 报告只验收主屏 2560×1440。未测试平台不声明支持 | 用户要求扩展矩阵并提供对应环境后 |",
        "",
        "性能基准从功能正确性分离：M1 的 `about`、`doctor`、`db status` 在本机暖启动目标为 2 秒内；真实旧资源 dry-run 的目标为 30 秒内。未达到时记录基准失败，不以跳过校验换速度。M2–M6 的算法门槛在各自 fixture 固定后签署。",
        "",
        "## 100 项方案状态",
        "",
        "| ID | 议题 | 已选方案 | 实施状态 | 规格/证据入口 |",
        "|---|---|---|---|---|",
    ]
    for issue in issues:
        issue_id = issue["id"]
        index = OVERRIDES.get(issue_id, 0)
        option = issue["options"][index]["label"]
        if issue_id in FUTURE_ONLY:
            state = "已决定；CLI v1 明确不实施"
        elif issue["phase"] in {"Phase 0", "Phase 1"}:
            state = "已决定；M0/M1 可直接实施"
        else:
            state = f"已决定；到 {issue['phase']} 按合同实施"
        evidence = SPECIFIC_CONTRACTS.get(issue_id, f"议题验收条件；{issue['phase']}")
        title = str(issue["title"]).replace("|", "\\|")
        option = str(option).replace("|", "\\|")
        lines.append(f"| {issue_id} | {title} | 方案 {index + 1}：{option} | {state} | {evidence} |")

    lines.extend(
        [
            "",
            "## 使用规则",
            "",
            "- 实现前同时检查本表、对应正式需求合同和 `selected-decisions.md`；本表不复制公式。",
            "- 若本表把议题标为 Future only，任何 CLI v1 代码不得为了‘以后可能需要’预建服务、HTTP、token 或桌面进程。",
            "- 对应里程碑未到时，方案可以保持已决定但功能仍是 Not implemented；不得把设计完成写成能力完成。",
            "- 任何数值默认的改变都需要新 fixture、用户可见影响和决策记录，不能只改常量。",
        ]
    )
    OUTPUT.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"generated {OUTPUT} with {len(issues)} decisions")


if __name__ == "__main__":
    main()
