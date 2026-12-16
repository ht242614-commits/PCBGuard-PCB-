"""从仓库中的示例生成可以反复核对的中文报告。"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / ".agents/skills/pcbguard/scripts"))

from board import load_json
from check import check
from diagnose import analyze, render


def review(title, rule, inputs):
    rows = []
    sources = []
    background = []
    print(f"\n{title}")
    for label, data in inputs:
        evidence = ROOT / "examples" / data
        report = check(ROOT / "examples" / rule, evidence)
        if evidence.suffix == ".json":
            context = load_json(evidence).get("context")
            if context:
                background.extend([context, ""])
        sources.append(f"[{label}](../examples/{data})")
        for result in report["results"]:
            cells = [label, result["target"], result["observed"], result["expected"],
                     result["status"], result["action"]]
            print("  " + " · ".join(cells[:5]))
            rows.append("| " + " | ".join(str(cell).replace("|", "\\|").replace("\n", " ") for cell in cells) + " |")
    return [
        f"## {title}", "",
        *background,
        report["basis"], "",
        f"[检查规则](../examples/{rule}) · " + " · ".join(sources), "",
        "| 输入 | 检查项 | 读到的内容 | 规则要求 | 结果 | 下一步 |",
        "|---|---|---|---|---|---|",
        *rows, "",
    ]


def serializer_review(excerpts):
    sources = ROOT / "local/串化板来源.json"
    use_local = not excerpts and sources.exists()
    if use_local and not all(Path(p).is_file() for p in load_json(sources).values()):
        print("本机原工程路径已变动，改用工程摘录。")
        use_local = False
    data = analyze(ROOT / "examples/serializer", sources if use_local else None)
    name = "串化板实测诊断.html" if use_local else "串化板案例摘录.html"
    html = ROOT / "reports" / name
    render(data, html)
    log = data["gmsl"]
    print(f"双路串化板 · {data['source']} · {len(data['parts'])} 个器件")
    print(f"交互报告  {html}")
    lines = [
        "# PCBGuard · 双路串化板排障记录", "",
        f"[打开交互报告，点击位号定位]({name})", "",
        data["history"]["thermal"], "",
        "## 原理图、旧 PCB 与交付工程", "",
        "| 网络 | 12 月 10 日原理图 | 12 月 10 日 PCB | 12 月 12 日 PCB |",
        "|---|---|---|---|",
    ]
    for link in data["links"]:
        print(link["name"], " → ".join(link["status"]))
        lines.append("| " + " | ".join([link["name"], *link["status"]]) + " |")
    lines += ["", "## 最早一组同工况实测", "", data["history"]["power"]["source"], ""]
    for row in data["rails"]:
        voltage = "未测" if row["reading"] is None else f'{row["reading"]:g} V'
        lines.append(f'- {row["point"]}　设计约 {row["expected"]:.2f} V，早期实测 {voltage}')
    lines += ["", data["history"]["power"]["update"], "", "## 返修与复测", ""]
    for event in data["history"]["assembly"]:
        lines.append(f'- {event["stage"]}　{"、".join(event["refs"])}。{event["note"]}')
    summary = (f'换线对照优先排查范围为 {log["suspect"]}。双路 ID、选通和锁定同时达标 '
               f'{log["passed"]} / {len(log["samples"])} 轮，识别到 {len(log["sensors"])} 个 IMX678 地址。')
    print(summary)
    lines += ["", summary, "", data["history"]["rework"], "", data["history"]["video"], "",
              "---", "", "# 附加验证案例", ""]
    return lines


def main():
    parser = argparse.ArgumentParser(description="重放双路串化板和其他 PCBGuard 案例")
    parser.add_argument("--excerpt", action="store_true", help="仅使用随仓库提供的工程摘录")
    args = parser.parse_args()
    lines = serializer_review(args.excerpt)
    from power_demo import load_boards, prepare
    prepare(load_boards(full_local=not args.excerpt), ROOT / "reports/电源排查工作台.html")
    lines += ["[电源排查工作台](电源排查工作台.html) · [电源分析验证](电源分析验证.md)",
              "交互运行：`python -X utf8 power_demo.py --serve`，再打开终端打印的本机地址。", ""]
    lines += review("从拆下实测到工程复查 · 霍尔板 R1", "hall/r1.json", [
        ("旧工程摘录", "hall/old/hall.eprj3"), ("交付版摘录", "hall/final.epcb2"),
    ])
    lines += review("历史实测 · 按住拨杆时还要补测什么", "bench/dvdd.json", [
        ("历史记录", "bench/history.json"),
    ])
    lines += review("模拟复测 · 同样的电压在不同状态下如何判断", "bench/dvdd.json", [
        ("模拟记录", "bench/replay.json"),
    ])
    lines += review("自定义过孔上限 · 真实布线与假设要求", "hall/out.json", [
        ("霍尔板摘录", "hall/final.epcb2"),
    ])
    lines += review("接口交叉测试 · 假设霍尔板必须匹配光电门 J1", "gate/interface.json", [
        ("人为交叉", "hall/pcb.json"),
    ])
    for name, folder in [("光电门", "gate"), ("霍尔板", "hall")]:
        lines += review(f"{name} · 按本版接口定义核对", f"{folder}/interface.json", [
            ("原理图摘录", f"{folder}/schematic.json"), ("PCB 摘录", f"{folder}/pcb.json"),
        ])
    path = ROOT / "reports" / "首次体验.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    print(f"\n报告已生成  {path}")


if __name__ == "__main__":
    main()
