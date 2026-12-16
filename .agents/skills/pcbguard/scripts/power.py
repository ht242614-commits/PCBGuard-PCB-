"""从网络寻找 Buck 分压与测点；按独立测量阶段规划下一步。仅使用标准库。"""

import copy
import json
import math
from pathlib import Path

from board import board_records, load_json, netlist_components, pcb_components
from diagnose import quantity

RESOURCES = Path(__file__).resolve().parent.parent / "references"


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def contacts(parts, network, prefix=None):
    return [f"{ref}.{pin}" for ref, part in parts.items()
            if prefix is None or ref.startswith(prefix)
            for pin, net in part["pins"].items() if net == network]


def network(parts, contact):
    ref, pin = contact.rsplit(".", 1)
    return parts.get(ref, {}).get("pins", {}).get(pin)


def passive_parts(parts, prefix, a, b):
    return [ref for ref, part in parts.items() if ref.startswith(prefix)
            and len(part["pins"]) == 2 and set(part["pins"].values()) == {a, b}]


def scan(schematic, pcb, board_id, title):
    """仅识别已核对的精确型号。位号、网名和分压阻值均来自输入工程。"""
    parts = netlist_components(Path(schematic))
    from layout import layout
    records = board_records(Path(pcb))
    placed = pcb_components(records)
    geometry = layout(Path(pcb), records, placed)
    return analyze_design(parts, placed, geometry, board_id, title, schematic, pcb)


def analyze_design(parts, placed, geometry, board_id, title, schematic, pcb):
    models = load_json(RESOURCES / "power-models.json")
    rails, issues, unknown = [], [], []
    for ref, part in parts.items():
        name = part.get("name")
        if name not in models:
            if ref.startswith("U"):
                unknown.append({"ref": ref, "model": name, "status": "未支持，未作电源结论"})
            continue
        spec = copy.deepcopy(models[name])
        if "alias" in spec:
            spec = copy.deepcopy(models[spec["alias"]])
        try:
            pins = part["pins"]
            grounds = {pins.get(n) for n in spec["gnd"]}
            if len(grounds) != 1 or not all(grounds):
                raise ValueError("芯片地引脚缺失或不在同一网，不能套用单地分压模型")
            ground = next(iter(grounds))
            fb = pins.get(spec["fb"])
            if not fb or fb == ground:
                raise ValueError("FB 缺失或与地短接")
            lower = passive_parts(parts, "R", fb, ground)
            upper = [r for r, c in parts.items() if r.startswith("R") and len(c["pins"]) == 2
                     and fb in c["pins"].values() and ground not in c["pins"].values()
                     and len(set(c["pins"].values())) == 2 and all(c["pins"].values())]
            if len(upper) != 1 or len(lower) != 1:
                raise ValueError(f"分压有歧义或缺失：上臂 {upper}，下臂 {lower}；暂不计算串并联网络")
            high, low = upper[0], lower[0]
            out = next(n for n in parts[high]["pins"].values() if n != fb)
            sw = pins.get(spec["sw"])
            inductors = passive_parts(parts, "L", sw, out) if sw else []
            if len(inductors) != 1:
                raise ValueError(f"SW 到分压输出之间应有一颗电感，找到 {inductors}；不能确认 Buck 输出")
            if any(not pins.get(n) or pins[n] == ground for n in spec["vin"] + [spec["en"]]):
                raise ValueError("输入或 EN 引脚网络缺失/接地，先核对工程")
            for resistor in (high, low):
                if not parts[resistor]["value"]:
                    raise ValueError(f"{resistor} 缺少可读取的阻值，请在原理图属性核对 Value")
            rh, rl = quantity(parts[high]["value"], "ohm"), quantity(parts[low]["value"], "ohm")
            warnings = []
            for resistor in (high, low):
                try:
                    named = quantity(parts[resistor]["name"], "ohm")
                except ValueError:
                    continue  # 料号通常不是阻值；不从任意料号猜测阻值。
                if not math.isclose(named, quantity(parts[resistor]["value"], "ohm")):
                    warnings.append(f"{resistor} 的名称 {parts[resistor]['name']} 与 Value {parts[resistor]['value']} 不一致，需核对实际选料。")
            expected = spec["reference_v"] * (1 + rh / rl)
            if expected < 0.8 or expected >= spec["vin_max_v"]:
                raise ValueError("分压结果超出本工具支持的 Buck 输出范围")
            # 电容的非地端是较易接触的候选测点，仍需核对实物和 PCB 版本。
            caps = passive_parts(parts, "C", out, ground)
            if not caps:
                raise ValueError("输出没有找到接地电容，不能提供已核对的输出电容测点")
            def distance(r):
                a, b = placed.get(ref, {}), placed.get(r, {})
                if all(finite(v) for v in (a.get("x"), a.get("y"), b.get("x"), b.get("y"))):
                    return math.hypot(a["x"] - b["x"], a["y"] - b["y"])
                return float("inf")
            caps.sort(key=lambda r: (distance(r), r))
            outputs = [f"{r}.{n}" for r in caps for n, net in parts[r]["pins"].items() if net == out]
            ground_points = [f"{r}.{n}" for r in caps for n, net in parts[r]["pins"].items() if net == ground]
            roles = {
                "output": {"label": "输出电压", "points": outputs, "net": out},
                "fb": {"label": "反馈 FB", "points": [f"{ref}.{spec['fb']}"] + contacts({high: parts[high], low: parts[low]}, fb), "net": fb},
                "en": {"label": "使能 EN", "points": [f"{ref}.{spec['en']}"], "net": pins[spec["en"]]},
            }
            for n in spec["vin"]:
                roles["vin" + n] = {"label": "芯片输入 VIN 第" + n + "脚", "points": [f"{ref}.{n}"], "net": pins[n]}
            locations = {}
            for contact in set(sum([v["points"] for v in roles.values()], []) + ground_points):
                r, _ = contact.rsplit(".", 1)
                pos = placed.get(r, {})
                matched = network(placed, contact) == network(parts, contact)
                locations[contact] = {"x": pos.get("x"), "y": pos.get("y"), "layer": pos.get("layer"),
                                      "matched": matched, "precision": "封装焊盘中心" if len(geometry["pads"].get(contact, [])) == 1 else "器件中心，未解析焊盘几何"}
            rails.append({"id": ref, "model": name, "spec": spec, "ground": ground,
                          "ground_points": ground_points, "roles": roles, "locations": locations,
                          "upper": high, "lower": low, "upper_ohm": rh, "lower_ohm": rl,
                          "inductor": inductors[0], "expected_v": expected,
                          "warnings": warnings,
                          "screen_min_v": expected * .95, "screen_max_v": expected * 1.05,
                          "screen_basis": "±5% 为本工具静态排查窗口，非芯片或整板的保证精度；未计入纹波和全部误差。"})
        except (KeyError, ValueError, TypeError) as exc:
            issues.append({"ref": ref, "reason": str(exc)})
    # 通过下级芯片输入网络计算供电链限制，不把串化板的 6 V 写死在程序中。
    for rail in rails:
        out = rail["roles"]["output"]["net"]
        rail["upstream"] = [r["id"] for r in rails if r is not rail
                            and any(role["net"] == r["roles"]["output"]["net"]
                                    for key, role in rail["roles"].items() if key.startswith("vin"))]
        rail["downstream"] = [{"ref": r["id"], "max_v": r["spec"]["vin_max_v"]} for r in rails
                              if r is not rail and any(role["net"] == out for key, role in r["roles"].items() if key.startswith("vin"))]
    rails.sort(key=lambda r: (int(''.join(c for c in r['id'] if c.isdigit()) or 0), r['id']))
    return {"id": board_id, "title": title, "rails": rails, "issues": issues, "unknown": unknown,
            "geometry": geometry, "parts": placed, "schematic": str(schematic), "pcb": str(pcb),
            "boundary": "只支持型号库中的可调 Buck；未识别芯片、电平、铜皮导通、瞬态稳定性均不在本次通过范围。"}


def new_session(board, rail_id=None):
    return {"schema": 1, "board_id": board["id"], "rail_id": rail_id or board["rails"][0]["id"],
            "stages": [{"id": "initial", "label": "本次测量", "source": "user",
                        "context": {"board_version": "", "load": "", "ground_verified": False,
                                    "power_state": "unknown", "hazard": "unknown", "functional": "unknown"},
                        "readings": {}, "action": ""}], "active_stage": "initial"}


def validate_session(board, session):
    if not isinstance(session, dict):
        raise ValueError("测量记录必须为 JSON 对象")
    if type(session.get("schema")) is not int or session.get("schema") != 1 or session.get("board_id") != board["id"]:
        raise ValueError("记录格式或板卡不匹配，不能把另一块板的实测带入本工程")
    rail = next((r for r in board["rails"] if r["id"] == session.get("rail_id")), None)
    if rail is None:
        raise ValueError("未找到记录指定的电源")
    stages = session.get("stages")
    if not isinstance(stages, list) or not 1 <= len(stages) <= 100:
        raise ValueError("需要 1–100 个独立阶段")
    ids = set()
    for stage in stages:
        if not isinstance(stage, dict) or not isinstance(stage.get("label"), str) or not stage["label"].strip():
            raise ValueError("阶段需为对象，且有非空名称")
        if not isinstance(stage.get("id"), str) or not stage["id"] or stage["id"] in ids:
            raise ValueError("阶段编号缺失或重复")
        ids.add(stage["id"])
        if stage.get("source") not in ("user", "historical", "simulation"):
            raise ValueError("须标注用户实测、历史记录或模拟来源")
        context = stage.get("context", {})
        if not isinstance(context, dict) or any(not isinstance(context.get(key), str) for key in ("board_version", "load")):
            raise ValueError("工况需包含文本形式的板卡版本和负载")
        if context.get("power_state") not in ("unknown", "off", "startup", "steady"):
            raise ValueError("未知供电状态")
        if context.get("hazard") not in ("unknown", "clear", "active"):
            raise ValueError("未知焦味/发热状态")
        if not isinstance(context.get("ground_verified"), bool):
            raise ValueError("参考地核对字段必须为布尔值")
        if context.get("functional") not in ("unknown", "pass", "fail"):
            raise ValueError("未知功能复测状态")
        if not isinstance(stage.get("readings"), dict):
            raise ValueError("测量记录必须为对象")
        for role, reading in stage["readings"].items():
            if role not in rail["roles"] or not isinstance(reading, dict):
                raise ValueError("读数对应了未知测量项目")
            if reading.get("point") not in rail["roles"][role]["points"]:
                raise ValueError("读数测点不属于本电源的候选测点")
            if not finite(reading.get("voltage_v")) or not -1 <= reading["voltage_v"] <= 100:
                raise ValueError("电压必须为 -1 至 100 V 的有限数字，空值不能当成 0")
    if session.get("active_stage") not in ids:
        raise ValueError("当前阶段不存在")
    return rail, next(s for s in stages if s["id"] == session["active_stage"])


def decide(board, session):
    rail, stage = validate_session(board, session)
    ctx, readings, spec = stage["context"], stage["readings"], rail["spec"]
    values = {role: row["voltage_v"] for role, row in readings.items()}
    result = {"rail_id": rail["id"], "stage": stage["label"], "source": stage["source"],
              "observations": [], "feedback": None, "screen_basis": rail["screen_basis"]}
    out, fb = values.get("output"), values.get("fb")
    if out is not None:
        result["observations"].append(f"输出 {out:g} V，设计 {rail['expected_v']:.3f} V，偏差 {(out / rail['expected_v'] - 1) * 100:+.1f}%。")
    if out is not None and fb is not None:
        predicted = out * rail["lower_ohm"] / (rail["upper_ohm"] + rail["lower_ohm"])
        proportional = abs(fb - predicted) <= max(.03, abs(predicted) * .05)
        result["feedback"] = {"predicted_v": predicted, "actual_v": fb, "proportional": proportional,
                              "basis": "仅用标称分压比核对静态读数；30 mV/5% 为排查窗口，不是芯片规格。"}
        result["observations"].append(f"按当前输出和标称分压，FB 应约 {predicted:.3f} V；实测 {fb:.3f} V。" +
                                      ("两者近似成比例；仍不能据此断定电容或芯片损坏。" if proportional else "不成比例，先核对测点、参考地、分压电阻与焊接。"))

    def finish(code, status, summary, role, instruction, why, expected=""):
        result.update(code=code, status=status, summary=summary,
                      next={"role": role, "instruction": instruction, "why": why, "expected": expected,
                            "points": rail["roles"][role]["points"] if role in rail["roles"] else []})
        return result

    # 已知危险读数优先于补充缺失字段；避免继续建议带电测量。
    if ctx.get("hazard") == "active":
        return finish("stop_hazard", "停止上电", "当前有焦味、冒烟或异常发热。", None,
                      "断电并确认储能释放，检查返修处、供电极性、短路和热源。", "现有异常足以暂停带电排查，功能恢复也不能解除此项风险。")
    for role, value in values.items():
        maximum = spec["vin_max_v"] if role.startswith("vin") else spec["en_max_v"] if role == "en" else None
        if maximum is not None and value > maximum:
            return finish("stop_input", "停止上电", f"{rail['roles'][role]['label']} {value:g} V 超出本模型排查上限 {maximum:g} V。", None,
                          "断电，先核对上级供电和读数，不继续测反馈或更换下级器件。", "先消除供电越界，再判断本级稳压。")
    limits = rail["downstream"]
    if out is not None and limits and out > min(x["max_v"] for x in limits):
        return finish("stop_downstream", "停止上电", "输出超过已识别下级芯片的推荐输入上限。", None,
                      "断电并隔离受影响下级，核查反馈分压和错料；复测前确认供电恢复。", "下级 " + "、".join(x["ref"] for x in limits) + " 的供电可能已越界。")
    if out is not None and out > rail["screen_max_v"]:
        return finish("output_high", "先断电核查", "输出高于设计排查窗口。", None,
                      "先断电核对反馈料值、测点与外部供电；不要继续让未知耐压的下级承受过压。", "已记录的 FB 可用于比例分析；缺少下级型号时，程序无法证明继续上电安全。")
    if rail["warnings"]:
        return finish("parameter_conflict", "先核对选料", "分压器件参数字段存在冲突。", None,
                      " ".join(rail["warnings"]), "当前设计值仅按 Value 推算，不能直接作为本路实物验收值。")
    if not ctx.get("ground_verified") or not ctx.get("board_version") or not ctx.get("load"):
        return finish("context", "待补信息", "先固定板卡版本、负载和参考地。", None,
                      "填写版本与负载，核对黑表笔所接的实际参考地；该电源地网为 " + rail["ground"] + "。", "不同版本、负载或参考地的读数不能直接拼成同一组证据。")
    if ctx.get("hazard") != "clear":
        return finish("check_hazard", "待确认工况", "尚未确认当前是否存在焦味或异常发热。", None,
                      "先确认当前状态。已有焦味/冒烟记录的实物保持断电，检查热源后再更新工况。", "这一步不会自动清除历史异常。")
    if ctx.get("power_state") != "steady":
        return finish("power_state", "暂缓判断", "当前不是已确认的稳定上电工况。", None,
                      "记录当前是断电、启动过程还是稳定上电；断电和启动读数不用于静态稳压验收。", "万用表上的 0 V 不能单独证明芯片损坏。")
    for role, row in readings.items():
        if not rail["locations"].get(row["point"], {}).get("matched"):
            return finish("board_mismatch", "先核对工程", f"{row['point']} 在原理图与 PCB 中的网络不一致或缺失。", role,
                          "先确认实际板卡版本、焊盘网络及导通，不能直接沿用该测点。", "原理图同网不代表 PCB 或返修实物一定导通。")
    if out is None:
        return finish("measure_output", "下一步测量", "尚无本阶段输出电压。", "output",
                      "稳定上电时测输出电容非地端，对已核对的地测直流电压。", "先确认故障现象是否发生在本路供电。",
                      f"排查窗口 {rail['screen_min_v']:.3f}–{rail['screen_max_v']:.3f} V")
    for pin in spec["vin"]:
        role = "vin" + pin
        if role not in values:
            return finish("measure_" + role, "下一步测量", "还不能确认芯片端输入正常。", role,
                          "保持相同工况，测芯片这一只输入脚；不要用电源设定值代替。", "同一网络上的其他点有电，也不能证明该引脚焊接与走线正常。",
                          f"推荐输入 {spec['vin_min_v']:g}–{spec['vin_max_v']:g} V")
        if values[role] < spec["vin_min_v"]:
            return finish("input_low", "优先查上级", f"芯片第 {pin} 脚输入偏低。", role,
                          "沿输入路径检查连接器、保护器件和上级输出，再复测本脚。", "本级供电条件未满足；优先上级 " + ("、".join(rail["upstream"]) or "输入电源/连接路径") + "。")
    if out > min(values["vin" + p] for p in spec["vin"]) + .1:
        return finish("unexpected_source", "核对测点", "Buck 输出高于已测输入，现有读数不满足单输入稳态模型。", None,
                      "断电，核对参考地、外部反向供电和读数是否来自同一工况。", "不能用普通分压诊断解释反向供电或工况混用。")
    if "en" not in values:
        return finish("measure_en", "下一步测量", "输入正常，还需确认 EN。", "en",
                      "测芯片端 EN 对地电压，保持供电和负载不变。", "输入有电但使能未成立时，低输出不代表稳压器损坏。",
                      f"≤{spec['en_low_v']:g} V 按低处理；≥{spec['en_high_v']:g} V 才继续；中间区间待核实")
    if values["en"] <= spec["en_low_v"]:
        return finish("disabled", "使能未成立", "EN 处于低电平，暂不判本级稳压器故障。", "en",
                      "追踪 EN 所在网络 " + rail["roles"]["en"]["net"] + " 的控制来源、上拉与上级 PG。", "先解决启动条件，再观察输出。")
    if values["en"] < spec["en_high_v"]:
        return finish("en_uncertain", "待核实", "EN 位于本工具不判定的中间区间。", "en",
                      "核对 EN 控制源与芯片手册门限，必要时观察启动波形。", "不把典型阈值误当成每颗芯片的保证边界。")
    if rail["screen_min_v"] <= out <= rail["screen_max_v"]:
        if ctx.get("functional") == "pass":
            return finish("voltage_and_function", "本阶段复测通过", "输出在排查窗口内，用户记录功能通过。", None,
                          "导出本阶段记录，保留修改动作、工况与功能结果。", "此结果不覆盖纹波、温升、长期稳定性或整板全部电源。")
        return finish("voltage_ok", "电压达标，功能待验", "输出在静态排查窗口内。", None,
                      "在相同工况下复测目标功能，并填写功能结果；若仍失败，转入信号或下级电路排查。", "静态电压正常不能代替功能验收。")
    if fb is None:
        return finish("measure_fb", "下一步测量", "输入与 EN 已核对，输出仍越界。", "fb",
                      "测 FB 对地电压，可选分压电阻靠 FB 的焊盘，避免探针碰到相邻引脚。", "比较输出和 FB 的比例，区分反馈路径异常与供电/环路问题。",
                      f"稳压时应接近参考 {spec['reference_v']:g} V；先按当前输出计算比例")
    proportional = result["feedback"]["proportional"]
    if not proportional:
        return finish("feedback_path", "优先查反馈路径", "FB 与当前输出不满足标称分压关系。", None,
                      f"断电后核对 {rail['upper']}、{rail['lower']} 的料值、虚焊及 FB 路径；受并联影响时隔离后测阻。", "先复核测点和地；这组数据尚不足以确定是哪颗元件损坏。")
    return finish("regulation", "输出异常，原因待证", "FB 随输出近似成比例，但偏离目标工作点。", None,
                  "断电核对输出电容实装值、焊接与电感；排除供电/使能后，再安排限流条件下的纹波、启动和负载对照。", "静态读数不能区分环路振荡、过载、错料或芯片内部异常，不直接指定更换芯片。")


def public_board(board):
    data = copy.deepcopy(board)
    # 发布报告不嵌入用户电脑的绝对路径。
    data["schematic"] = Path(data["schematic"]).name
    data["pcb"] = Path(data["pcb"]).name
    return data


def render_workspace(boards, output, sessions):
    """生成离线交互页。诊断通过同目录的本地服务 API 完成，规则仅在 Python 实现。"""
    data = {"boards": [public_board(b) for b in boards], "sessions": sessions}
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("<", r"\u003c")
    template = (RESOURCES / "power.html").read_text(encoding="utf8")
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(template.replace("__POWER_DATA__", encoded), encoding="utf8")
