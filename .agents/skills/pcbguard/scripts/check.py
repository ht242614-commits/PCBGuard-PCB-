"""PCBGuard 只读核验。输入规则和证据，输出结构化的逐项结果。"""

import argparse
import json
import math
from pathlib import Path
from zipfile import BadZipFile

from board import (
    board_data, board_records, device_names, load_json, netlist_components, pcb_components,
    split_networks,
)


CONDITION_NAMES = {
    "point": "测点",
    "device": "芯片型号",
    "state": "工作状态",
    "nsleep_v": "芯片端 nSLEEP 电压",
    "vm_v": "芯片端 VM 电压",
    "load": "外部负载",
}


def has_text(value):
    return isinstance(value, str) and bool(value.strip())


def finding(status, target, observed, expected, action):
    return dict(status=status, target=target, observed=observed, expected=expected, action=action)


def check_device(rule, path):
    ref, expected = rule["ref"], rule["device_name"]
    if not has_text(ref) or not has_text(expected):
        raise ValueError("请给出位号和工程中的目标器件名")
    names = device_names(path, ref)
    if len(names) != 1 or not has_text(names[0]):
        return [finding("待核实", ref, "缺少唯一的器件名", expected, "核对板卡版本、位号和器件属性")]
    if names[0] != expected:
        return [finding("不符", ref, names[0], expected, "按选型依据核对器件参数，确认替代料或改版后复查")]
    return [finding("通过", ref, names[0], expected, "工程选型与约定一致，实物装配另行核实")]


def read_parts(path):
    if path.suffix.lower() in {".json", ".enet"}:
        return netlist_components(path)
    return pcb_components(board_records(path))


def check_pins(rule, path):
    return compare_pins(rule, read_parts(path))


def compare_pins(rule, parts):
    ref, expected = rule["ref"], rule["pins"]
    if not isinstance(expected, dict) or not expected or not has_text(ref):
        raise ValueError("请明确位号、针号和目标网络")
    pins = parts.get(ref, {}).get("pins", {})
    results = []
    for number, net in expected.items():
        if not has_text(number) or not has_text(net):
            raise ValueError("针号与预期网络名不能为空")
        observed = pins.get(number)
        target = f"{ref}.{number}"
        if not has_text(observed):
            results.append(finding("待核实", target, "缺针、无网名或映射不唯一", net, "核对封装针号及网表"))
        elif observed == net:
            results.append(finding("通过", target, net, net, "针号与所选约定一致"))
        else:
            results.append(finding("不符", target, observed, net, "核对板卡版本、引脚功能和网络连接，修订后复查"))
    return results


def check_vias(rule, path):
    name, limit = rule["net"], rule["max_vias"]
    if not has_text(name) or type(limit) is not int or limit < 0:
        raise ValueError("请提供确切网名和非负整数过孔上限")
    nets, vias = board_data(path)
    expected = f"最多 {limit} 个过孔"
    if name not in nets:
        return [finding("待核实", name, "未找到该网络", expected, "核对网名和板卡版本")]
    hits = [f"{uid} ({x:.3f}, {y:.3f})" for uid, net, x, y in vias if net == name]
    evidence = f"{len(hits)} 个过孔"
    if hits:
        evidence += "，文件原始坐标 " + "、".join(hits)
    if len(hits) > limit:
        return [finding("不符", name, evidence, expected, "按过孔编号定位，复核此网的过孔约束和换层需求")]
    return [finding("通过", name, evidence, expected, "仅验证指定网络的过孔数量")]


def numeric(value):
    return type(value) in (float, int) and math.isfinite(value)


def matches(value, condition):
    if has_text(condition):
        return value == condition
    if not isinstance(condition, dict) or not condition or condition.keys() - {"min", "max", "gt", "lt"}:
        raise ValueError("工况仅支持非空区间 min/max/gt/lt 或明确的文字值")
    if not all(numeric(v) for v in condition.values()):
        raise ValueError("工况边界必须是有限数字")
    return (numeric(value)
            and condition.get("min", -math.inf) <= value <= condition.get("max", math.inf)
            and condition.get("gt", -math.inf) < value < condition.get("lt", math.inf))


def check_voltage(rule, path):
    lo, hi = rule["min_v"], rule["max_v"]
    if not numeric(lo) or not numeric(hi) or lo > hi:
        raise ValueError("电压范围无效")
    if not has_text(rule["point"]) or not has_text(rule["next_check"]):
        raise ValueError("请填写测点和越界时的复核方法")
    when = rule["when"]
    if not isinstance(when, dict) or not when or "point" in when or "voltage_v" in when:
        raise ValueError("when 应单独描述测量工况，测点和电压范围请在规则顶层填写")
    conditions = {"point": rule["point"], **when}
    points = load_json(path)["readings"]
    if not isinstance(points, list) or not points:
        raise ValueError("缺少测量记录")
    results = []
    for row in points:
        if not all(has_text(row[key]) for key in ("stage", "point", "source")):
            raise ValueError("每条记录都需要填写阶段、测点和数据来源")
        target = f'{row["stage"]} · {row["point"]} · {row["source"]}'
        expected = f"{lo:g}–{hi:g} V"
        value = row.get("voltage_v")
        observed = f"{value:g} V" if numeric(value) else "缺少有效读数"
        pending = [CONDITION_NAMES.get(k, k) for k, spec in conditions.items() if not matches(row.get(k), spec)]
        if not numeric(value):
            pending.append(f'{rule["point"]} 电压')
        if pending:
            action = "请在规则要求的同一工况下核实" + "、".join(pending) + "。"
            results.append(finding("待核实", target, observed, "满足工况后 " + expected, action))
        elif lo <= value <= hi:
            results.append(finding("通过", target, observed, expected, "该工况下此测点在范围内，继续核验实际功能"))
        else:
            results.append(finding("不符", target, observed, expected, rule["next_check"]))
    return results


def check(rule_path, data_path):
    rule = load_json(rule_path)
    handlers = {
        "device": (check_device, {"ref", "device_name"}),
        "pins": (check_pins, {"ref", "pins"}),
        "vias": (check_vias, {"net", "max_vias"}),
        "voltage": (check_voltage, {"point", "when", "min_v", "max_v", "next_check"}),
    }
    kind = rule["kind"]
    if kind not in handlers or not has_text(rule["basis"]):
        raise ValueError("请提供支持的规则类型和判断依据")
    handler, fields = handlers[kind]
    unknown = rule.keys() - fields - {"kind", "basis"}
    if unknown:
        raise ValueError("无法执行的额外规则字段 " + "、".join(sorted(unknown)))
    return {"basis": rule["basis"], "results": handler(rule, Path(data_path))}


def main():
    parser = argparse.ArgumentParser(description="PCBGuard 只读核验，输出 JSON")
    parser.add_argument("--splits", action="store_true", help="比较原理图网表与 PCB，查找被分拆的网络")
    parser.add_argument("rule", type=Path, help="规则 JSON，使用 --splits 时传入原理图网表")
    parser.add_argument("data", type=Path, help="证据文件或单板工程")
    args = parser.parse_args()
    try:
        if args.splits:
            report = split_networks(netlist_components(args.rule), read_parts(args.data))
        else:
            report = check(args.rule, args.data)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, BadZipFile) as exc:
        parser.error(f"输入无法核验，检查文件和必填字段：{exc}")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
