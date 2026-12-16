"""按原理图、电源实测和 GMSL2 日志重放双路串化板的排查过程。"""

import ast
import json
import re
from pathlib import Path

from board import board_records, load_json, netlist_components, pcb_components, split_networks
from check import compare_pins, numeric


def net(parts, contact):
    ref, pin = contact.split(".")
    return parts.get(ref, {}).get("pins", {}).get(pin)


def connection(parts, group):
    nets = [net(parts, contact) for contact in group["members"]]
    if not all(nets):
        return "待核实"
    target = group.get("net", nets[0])
    if target == "GND" or any(value != target for value in nets):
        return "不符"
    return "通过"


def quantity(value, unit):
    text = str(value).split("/")[0].strip().replace("μ", "u").replace("µ", "u")
    suffix = r"[ΩR]?" if unit == "ohm" else "F"
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([kKpnumM]?)" + suffix, text)
    if not match or float(match[1]) == 0:
        raise ValueError(f"请核对元件参数和单位 {value}")
    scale = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1, "k": 1e3, "K": 1e3, "M": 1e6}
    return float(match[1]) * scale[match[2]]


def rail_result(parts, spec, volts):
    """先核实 FB 分压关系，再计算标称输出，避免直接套入在板电阻读数。"""
    top = parts[spec["upper"]]
    bottom = parts[spec["lower"]]
    fb = net(parts, spec["ic"] + "." + spec["fb_pin"])
    out = net(parts, spec["point"] + "." + spec["output_pin"])
    upper_nets = set(top["pins"].values())
    lower_nets = set(bottom["pins"].values())
    if (not fb or not out or len({fb, out, "GND"}) != 3
            or upper_nets != {fb, out} or lower_nets != {fb, "GND"}):
        raise ValueError(f'{spec["ic"]} 反馈节点与上下臂不匹配，暂缓计算')
    high = quantity(top["value"], "ohm")
    low = quantity(bottom["value"], "ohm")
    expected = spec["reference_v"] * (1 + high / low)
    reading = volts.get(spec["point"])
    if not numeric(reading):
        reading = None
    return {**spec, "expected": expected, "high": high, "low": low, "reading": reading, "network": out}


def compare_assembly(schematic, history):
    results = []
    for event in history:
        for ref in event["refs"]:
            target = schematic[ref]["value"]
            factor = quantity(event["fitted"], "F") / quantity(target, "F")
            results.append({"ref": ref, "stage": event["stage"], "target": target,
                            "fitted": event["fitted"], "ratio": round(factor, 9)})
    return results


def link_state(mask, lock, index):
    if mask is None or not mask & (1 << index):
        return "未选通" if mask is not None else "缺数据"
    if lock is None:
        return "缺数据"
    return "锁定" if lock & 0x08 else "未锁定"


def byte(text):
    if not re.fullmatch(r"0x[0-9a-fA-F]{1,2}", text):
        raise ValueError(f"非法寄存器字节 {text}")
    return int(text, 16)


def read_retest(path, expected_id):
    samples = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():
            continue
        if line.startswith("sample-"):
            if line != f"sample-{len(samples) + 1}":
                raise ValueError("复测日志采样编号重复或跳号")
            samples.append({})
            continue
        key, value = line.lower().rsplit(maxsplit=1)
        if not samples or key in samples[-1]:
            raise ValueError("复测日志缺少分组或存在重复读数")
        samples[-1][key] = byte(value)
    for row in samples:
        row["j1"] = link_state(row.get("0x0f00"), row.get("0x0013"), 0)
        row["j2"] = link_state(row.get("0x0f00"), row.get("0x5009"), 1)
        row["ok"] = (row["j1"] == row["j2"] == "锁定"
                     and row.get("0x40 id") == row.get("0x41 id") == expected_id)
    return samples


def review_links(folder, design, history):
    isolated = []
    for line in (folder / "isolated.log").read_text(encoding="utf-8-sig").splitlines():
        if line.startswith("J2 "):
            values = ast.literal_eval(line[3:])
            isolated.append(link_state(byte(values[1]), byte(values[5]), 1))
    successful = []
    for event in history["swap"]:
        mask = byte(event["enable"])
        for index, port in enumerate(("J1", "J2")):
            state = link_state(mask, byte(event[f"lock{index + 1}"]), index)
            if state == "锁定" and event["ack"] == ("0x40", "0x41")[index]:
                successful.append((port, event[port]))
    suspect = "证据不足"
    # 单选 J2 的实验发生在换线前。用两次成功的物理接线确定另一侧的排查范围。
    if len(history["swap"]) == 2 and isolated and all(state == "未锁定" for state in isolated):
        before, after = history["swap"]
        tested = before["J2"]
        same_side = before["J1"] == after["J2"] and tested == after["J1"]
        if same_side and tested != before["J1"] and successful == [("J1", before["J1"]), ("J2", after["J2"])]:
            suspect = f'{tested} / {design["ports"][tested]} 侧'
    samples = read_retest(folder / "retest.log", byte(design["serializer_id"]))
    sensors = sorted(set(re.findall(r"imx678 (7-00(?:1a|3b)): Detected imx678 id 000001",
                                    (folder / "boot.log").read_text(encoding="utf-8-sig"))))
    passed = sum(row["ok"] for row in samples)
    return {"samples": samples, "passed": passed, "sensors": sensors, "suspect": suspect,
            "isolated": isolated, "success": successful,
            "verified": passed == len(samples) >= design["required_samples"] and len(sensors) == 2}


def drawing(records):
    traces = []
    holes = []
    for (kind, _), item in records.items():
        if kind == "LINE" and item["layerId"] in (1, 2):
            traces.append([item[k] for k in ("layerId", "startX", "startY", "endX", "endY", "width", "netName")])
        elif kind == "VIA":
            holes.append([item["centerX"], item["centerY"]])
    return {"traces": traces, "holes": holes}


def analyze(folder, sources=None):
    folder = Path(folder)
    files = {"schematic": folder / "schematic.enet", "before": folder / "before.enet",
             "after": folder / "after.epcb2"}
    if sources:
        files.update({key: Path(value) for key, value in load_json(sources).items()})
    schematic = netlist_components(files["schematic"])
    before = netlist_components(files["before"])
    records = board_records(files["after"])
    after = pcb_components(records)
    design = load_json(folder / "design.json")
    history = load_json(folder / "history.json")
    u7 = load_json(folder / "u7.json")
    versions = [schematic, before, after]
    links = []
    for group in design["links"]:
        links.append({**group, "status": [connection(v, group) for v in versions],
                      "nets": [[net(v, contact) for v in versions] for contact in group["members"]]})
    power = history["power"]
    rails = [rail_result(schematic, row, power["volts"]) for row in design["rails"]]
    return {
        "source": "完整工程" if sources else "工程摘录", "parts": after, "drawing": drawing(records),
        "scan": [split_networks(schematic, part) for part in (before, after)],
        "history": history, "design": design, "links": links, "rails": rails,
        "u7": [compare_pins(u7, v) for v in versions],
        "r36": [schematic["R36"]["value"], schematic["R36"]["name"], after["R36"]["name"]],
        "assembly": compare_assembly(schematic, history["assembly"]),
        "gmsl": review_links(folder, design, history),
    }


def render(data, output):
    template = Path(__file__).resolve().parent.parent / "references" / "serializer.html"
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("<", r"\u003c")
    html = template.read_text(encoding="utf-8").replace("__CASE_DATA__", encoded)
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(html, encoding="utf-8")
