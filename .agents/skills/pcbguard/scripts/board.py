"""读取嘉立创专业版文件夹工程或单板快照中的当前有效记录。"""

import json
import io
import zipfile
from contextlib import contextmanager
from pathlib import Path


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


@contextmanager
def pcb_stream(path):
    if path.suffix.lower() == ".epro2":
        with zipfile.ZipFile(path) as archive:
            files = [n for n in archive.namelist() if n.lower().endswith(".epru")]
            if len(files) != 1:
                raise ValueError("需要包含一个 .epru 的嘉立创工程压缩包")
            with archive.open(files[0]) as raw, io.TextIOWrapper(raw, encoding="utf-8-sig") as stream:
                yield stream
    else:
        with path.open(encoding="utf-8-sig") as stream:
            yield stream


def read_board(path, expected_uuid=None):
    active = False
    found = False
    records = {}
    with pcb_stream(path) as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            header, sep, payload = line.strip().partition("||")
            if not sep or not payload:
                raise ValueError(f"{path.name} 第 {line_no} 行格式不完整")
            # 旧版文件的末条记录可以直接以 JSON 结束。空记录用 ||| 表示。
            body = payload.removesuffix("|")
            try:
                meta = json.loads(header)
                item = json.loads(body) if body else None
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name} 第 {line_no} 行 JSON 不完整") from exc
            kind = meta["type"]
            if kind == "DOCHEAD":
                active = item["docType"] == "PCB" and (
                    expected_uuid is None or item.get("uuid") == expected_uuid
                )
                if active and found:
                    raise ValueError("文件包含多个匹配的 PCB 文档，请提供单板快照")
                found |= active
            elif active and kind in {"NET", "VIA", "COMPONENT", "ATTR", "PAD_NET", "LINE", "POLY", "PAD"}:
                key = kind, meta["id"]
                # 同一图元可有多次记录。最新记录的空正文表示删除。
                ticket = int(meta["ticket"])
                if key not in records or ticket >= records[key][0]:
                    records[key] = (ticket, item)
    if not found:
        raise ValueError(f"{path.name} 未找到匹配的 PCB 文档")
    return {key: item for key, (_, item) in records.items() if item is not None}


def board_records(path):
    if path.suffix.lower() in {".epcb2", ".epru", ".epro2"}:
        return read_board(path)
    if path.suffix.lower() != ".eprj3":
        raise ValueError("请提供 .eprj3、.epcb2、.epru 或 .epro2")
    project = load_json(path)
    boards = project["profile"]["pcbs"]
    if len(boards) != 1:
        raise ValueError("工程含零个或多个 PCB，请指定其中一份 .epcb2 文件")
    uuid, entry = next(iter(boards.items()))
    title = entry["title"]
    if not title or "/" in title or "\\" in title or ":" in title:
        raise ValueError("无法按标题定位 PCB，请直接指定 .epcb2")
    board = path.parent / "pcb" / (title + ".epcb2")
    return read_board(board, uuid)


def board_data(path):
    nets = set()
    vias = []
    for (kind, uid), item in board_records(path).items():
        if kind == "NET":
            nets.add(json.loads(uid)[1])
        elif kind == "VIA":
            vias.append((uid, item["netName"], item["centerX"], item["centerY"]))
    return nets, vias


def device_names(path, ref):
    records = board_records(path)
    names = []
    for (kind, _), attr in records.items():
        if kind != "ATTR" or attr.get("key") != "Designator" or attr.get("value") != ref:
            continue
        component = records.get(("COMPONENT", attr["parentId"]), {})
        device = component.get("attrs", {}).get("DeviceName", {})
        if isinstance(device, str):
            device = json.loads(device)
        names.append(device.get("name"))
    return names


def pcb_components(records):
    """把器件、位号和焊盘网络关联起来。相同针号的多个焊盘必须同网。"""
    labels = {}
    pads = {}
    for (kind, uid), item in records.items():
        if kind == "ATTR" and item.get("key") == "Designator":
            labels.setdefault(item["parentId"], set()).add(item["value"])
        if kind == "PAD_NET":
            _, parent, number, *_ = json.loads(uid)
            pads.setdefault(parent, {}).setdefault(str(number), set()).add(item.get("padNet"))
    parts = {}
    for uid, refs in labels.items():
        component = records.get(("COMPONENT", uid))
        if not component:
            continue
        if len(refs) != 1:
            raise ValueError("器件位号存在冲突")
        ref = next(iter(refs))
        if not ref:
            continue
        if ref in parts:
            raise ValueError(f"重复位号 {ref}，请先确认工程版本")
        device = component.get("attrs", {}).get("DeviceName") or {}
        if isinstance(device, str):
            device = json.loads(device)
        parts[ref] = {
            "name": device.get("name"),
            "x": component.get("x"), "y": component.get("y"), "layer": component.get("layerId"),
            "angle": component.get("angle", 0),
            "pins": {n: next(iter(nets)) if len(nets) == 1 else None for n, nets in pads.get(uid, {}).items()},
        }
    return parts


def netlist_components(path):
    parts = {}
    for component in load_json(path)["components"].values():
        props = component["props"]
        ref = props.get("Designator")
        if not ref:
            continue
        if ref in parts:
            raise ValueError(f"网表中位号 {ref} 重复")
        nets = {}
        for key, pin in component["pinInfoMap"].items():
            number = str(pin.get("number", key))
            nets.setdefault(number, set()).add(pin.get("net"))
        parts[ref] = {
            "name": props.get("DeviceName"),
            "value": props.get("Value") or props.get("Name"),
            "pins": {n: next(iter(values)) if len(values) == 1 else None for n, values in nets.items()},
        }
    return parts


def split_networks(schematic, pcb):
    """同一原理图网络在 PCB 被分成多组时列出成员，允许整网改名。"""
    groups = {}
    missing = []
    compared = 0
    for ref, part in schematic.items():
        actual = pcb.get(ref, {}).get("pins", {})
        for pin, expected in part["pins"].items():
            if not expected:
                continue
            contact = f"{ref}.{pin}"
            network = actual.get(pin)
            if not network:
                missing.append(contact)
                continue
            compared += 1
            groups.setdefault(expected, {}).setdefault(network, []).append(contact)
    if not compared and not missing:
        raise ValueError("原理图网表没有可比对的已命名网络针脚")
    splits = {name: nets for name, nets in groups.items() if len(nets) > 1}
    return {"compared": compared, "missing": sorted(missing), "splits": splits}
