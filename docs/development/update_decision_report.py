"""Apply reviewed decision text to the generated interactive HTML report."""

from __future__ import annotations

import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "docs" / "decisions" / "modular-refactor-decision-agenda-report.html"


def update_issue(issues: list[dict[str, object]], issue_id: str, values: dict[str, object]) -> None:
    matches = [issue for issue in issues if issue.get("id") == issue_id]
    if len(matches) != 1:
        raise RuntimeError(f"expected one {issue_id}, found {len(matches)}")
    matches[0].update(values)


def main() -> None:
    html = REPORT.read_text(encoding="utf-8")
    pattern = re.compile(
        r'(<script type="application/json" id="issue-data">)(.*?)(</script>)',
        re.DOTALL,
    )
    match = pattern.search(html)
    if match is None:
        raise RuntimeError("issue-data script block not found")
    issues = json.loads(match.group(2))

    update_issue(
        issues,
        "D-02",
        {
            "legacy": "新版首发是多个短生命周期 CLI 进程，不存在一直运行的主服务，但多个终端仍可能同时尝试写数据库。",
            "flow": "CLI 写命令 → 同目录跨进程排他锁 → 短事务 → SQLite WAL；只读命令只读取已发布版本。",
            "ambiguity": "需要决定多个 CLI 进程怎样避免同时迁移、导入或保存，且不能假设有后台服务替它们排队。",
            "options": [
                {"label": "跨进程写锁 + 短事务", "desc": "所有写命令先取得同一个排他锁，5 秒未取得就安全失败；符合纯 CLI 进程模型。"},
                {"label": "专用数据库写线程", "desc": "只能处理同一进程内的并发，不能阻止另一个 CLI 进程同时写入。"},
                {"label": "多进程直接 WAL 写", "desc": "组件自治，但锁冲突、迁移和恢复风险最高。"},
            ],
            "recommendation": "建议跨进程排他锁、SQLite WAL、5 秒 busy timeout 与短事务配合；只读命令不取写锁。",
            "acceptance": "两个 CLI 同时写时只有一个进入事务，另一个等待后成功或稳定返回 database_busy；崩溃不留下半发布数据。",
            "deps": "依赖数据库路径、锁恢复和迁移入口。",
        },
    )
    update_issue(
        issues,
        "M-03",
        {
            "legacy": "需求 4 已经规定每个模式独立成功或失败，缺失不能补零，也不能偷偷改用另一个模式的数据。",
            "flow": "固定检查 PVE/PVP/PVPS → 每个模式独立绑定 generation → 对齐 item → 输出固定三列比较。",
            "ambiguity": "这里需要把需求 4 的部分成功语义落实为统一展示和退出状态，避免实现时又变成整体失败。",
            "options": [
                {"label": "固定三列，允许逐模式部分成功", "desc": "总是显示 PVE/PVP/PVPS；失败列写清原因，其余列继续给出结果。"},
                {"label": "自动退化为可用模式", "desc": "方便但会悄然改变比较口径。"},
                {"label": "永远完整失败", "desc": "实现简单，但违反需求 4 已确认的逐模式部分成功合同。"},
            ],
            "recommendation": "建议固定三列并允许逐模式部分成功；失败模式不得出现 0 或跨模式回退，总状态明确标记 partial。",
            "acceptance": "缺一模式时另外两列仍可核对；失败列包含 generation 和原因；相同输入稳定产生相同 partial 状态。",
            "deps": "依赖需求 4、ComparisonContext 和 JSON 输出合同。",
        },
    )
    update_issue(
        issues,
        "E-09",
        {
            "options": [
                {"label": "摘要 + 按需展开标识", "desc": "首次只给有界摘要；用户用持久结果 id 和节点 id 展开，不需要 HTTP 临时 token。"},
                {"label": "总是返回完整树", "desc": "一次得到全部细节，但大路线树会拖慢终端和 JSON。"},
                {"label": "只返回最佳总价", "desc": "最精简，但失去可解释性和审计证据。"},
            ],
            "recommendation": "建议 CLI 首次输出有界摘要，再用结果 id 与节点 id 显式展开；不创建 HTTP 临时 token。",
        },
    )
    update_issue(
        issues,
        "G-09",
        {
            "recommendation": "建议把数据库迁移、金额公式、图片隐私、禁止输入模拟、双语输出和键盘可操作作为 CLI v1 阻塞门禁；WebUI 一致性留给 Future desktop，实验功能默认关闭。",
        },
    )

    encoded = json.dumps(issues, ensure_ascii=False, separators=(",", ":"))
    updated = html[: match.start()] + match.group(1) + encoded + match.group(3) + html[match.end() :]
    REPORT.write_text(updated, encoding="utf-8", newline="\n")
    print(f"updated {REPORT} ({len(issues)} issues)")


if __name__ == "__main__":
    main()
