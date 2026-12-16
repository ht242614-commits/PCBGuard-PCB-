"""Read paired EasyEDA Pro V3 schematic pages and PCB from one project."""
from collections import defaultdict
from hashlib import sha256
from math import cos, radians, sin
from pathlib import Path
from zipfile import ZipFile
import io
import json

from board import pcb_components
from layout import layout

DOCUMENT_TYPES = {"SCH", "SCH_PAGE", "PCB", "SYMBOL", "FOOTPRINT", "DEVICE"}
PROJECT_SUFFIXES = {".eprj3", ".esch2", ".epcb2", ".elib2", ".esym2", ".efoo2", ".edev2"}
MAX_PROJECT = 100_000_000


def documents(streams):
    """Scope record IDs to each document and apply updates and deletions in ticket order."""
    result = {}
    for stream in streams:
        current = None
        for line in stream:
            if not line.strip():
                continue
            head, body = line.strip().split("||", 1)
            meta = json.loads(head)
            kind = meta["type"]
            payload = body.removesuffix("|")
            if kind == "DOCHEAD":
                doc = json.loads(payload)
                key = doc["docType"], doc["uuid"]
                current = result.setdefault(key, {}) if key[0] in DOCUMENT_TYPES else None
            elif current is not None and "id" in meta:
                key = kind, meta["id"]
                ticket = int(meta["ticket"])
                if key not in current or ticket >= current[key][0]:
                    current[key] = ticket, json.loads(payload) if payload else None
    return {key: {rec: body for rec, (_, body) in values.items() if body is not None}
            for key, values in result.items()}


def project_files(path):
    if path.suffix.lower() == ".epro2":
        with ZipFile(path) as archive:
            streams = [i for i in archive.infolist() if i.filename.lower().endswith(".epru")]
            if not streams or sum(i.file_size for i in streams) > MAX_PROJECT:
                raise ValueError("工程缺少 .epru 数据或解压后超过 100 MB")
            return [(i.filename, archive.read(i)) for i in streams]
    if path.is_dir():
        indexes = list(path.glob("*.eprj3"))
        if len(indexes) != 1:
            raise ValueError("请选择含一个 .eprj3 索引的工程文件夹")
        path = indexes[0]
    if path.suffix.lower() != ".eprj3":
        raise ValueError("请选择 .epro2 或含 .eprj3 的工程文件夹")
    files = sorted(p for p in path.parent.rglob("*")
                   if p.is_file() and p.suffix.lower() in PROJECT_SUFFIXES - {".eprj3"}
                   and p.resolve().is_relative_to(path.parent.resolve()))
    if sum(p.stat().st_size for p in files) > MAX_PROJECT:
        raise ValueError("工程源文件总计超过 100 MB")
    return [(p.relative_to(path.parent).as_posix(), p.read_bytes()) for p in files]


def parse_project(files, index=None):
    docs = documents(io.StringIO(data.decode("utf-8-sig")) for _, data in files)
    boards = [uuid for kind, uuid in docs if kind == "PCB"]
    if index is not None:
        profile = index.get("profile", {})
        boards = [uuid for uuid in boards if uuid in profile.get("pcbs", {})]
    if len(boards) != 1:
        raise ValueError("当前支持工程中含一块 PCB，请检查工程文件是否完整或导出单板工程")
    records = docs["PCB", boards[0]]
    board = records.get(("META", "META"), {}).get("board")
    schematics = {uuid for (kind, uuid), recs in docs.items()
                  if kind == "SCH" and recs.get(("META", "META"), {}).get("board") == board}
    if index is not None:
        pcb_entry = profile["pcbs"][boards[0]]
        owner = pcb_entry.get("board_uuid") or pcb_entry.get("board") or board
        if owner:
            schematics |= {uuid for uuid, item in profile.get("schematics", {}).items()
                           if (item.get("board_uuid") or item.get("board")) == owner}
        sheets = {uuid for uuid, item in profile.get("sheets", {}).items()
                  if item.get("schematic_uuid") in schematics}
    else:
        sheets = set()
    pages = [recs for (kind, uuid), recs in docs.items()
             if kind == "SCH_PAGE" and (uuid in sheets or
                 recs.get(("META", "META"), {}).get("schematic") in schematics)]
    if not pages:
        available = [recs for (kind, _), recs in docs.items() if kind == "SCH_PAGE"]
        if not schematics and len({p.get(("META", "META"), {}).get("schematic") for p in available}) == 1:
            pages = available
    if not pages:
        raise ValueError("未找到与 PCB 配套的原理图页，请检查工程文件是否齐全")
    placed = pcb_components(records)
    parts = schematic_parts(pages, docs, placed)
    geometry = layout(None, records, placed, docs=docs)
    digest = sha256()
    digest.update(boards[0].encode("utf8"))
    if index is not None:
        digest.update(json.dumps(profile, sort_keys=True).encode("utf8"))
    for _, data in files:
        digest.update(sha256(data).digest())
    return parts, placed, geometry, digest.hexdigest()[:16]


def attr_index(records):
    result = defaultdict(dict)
    for (kind, _), item in records.items():
        if kind == "ATTR":
            result[item.get("parentId")][item["key"]] = item.get("value")
    return result


def axis_up(records):
    setting = records.get(("CANVAS", "CANVAS"), {}).get("yAxisDirection")
    return setting == "up" if setting else any(d.get("yAxisDirection") == "up" for d in records.values())


def xy(x, y):
    return round(x, 5), round(y, 5)


def anchor(part, pin, symbol_origin, symbol_up, page_up):
    x = pin["x"] - symbol_origin.get("originX", 0)
    y = (pin["y"] - symbol_origin.get("originY", 0)) * (-1 if symbol_up else 1)
    a = radians(-part.get("rotation", 0))
    mirror = -1 if part.get("isMirror") else 1
    if page_up:
        x *= mirror
    dx, dy = x * cos(a) - y * sin(a), x * sin(a) + y * cos(a)
    return xy(part["x"] + dx * (1 if page_up else mirror), part["y"] + dy * (-1 if page_up else 1))


def schematic_parts(pages, docs, placed):
    symbols = {}
    for (kind, uuid), records in docs.items():
        if kind != "SYMBOL":
            continue
        attrs = attr_index(records)
        pins = [(uid, d, attrs[uid].get("Pin Number") or attrs[uid].get("NUMBER"))
                for (kind, uid), d in records.items() if kind == "PIN"]
        symbols[uuid] = pins, records.get(("CANVAS", "CANVAS"), {}), axis_up(records)
    parts, assignments = {}, defaultdict(set)
    for i, page in enumerate(pages):
        attrs = attr_index(page)
        up = axis_up(page)
        nodes, wires = {}, defaultdict(list)
        contacts, names = [], []
        def root(point):
            nodes.setdefault(point, point)
            while nodes[point] != point:
                nodes[point] = nodes[nodes[point]]
                point = nodes[point]
            return point
        def join(a, b):
            nodes[root(a)] = root(b)

        for (kind, uid), data in page.items():
            if kind == "LINE" and data.get("lineGroup") and all(k in data for k in ("startX", "endX", "startY", "endY")):
                a = xy(data["startX"], data["startY"])
                b = xy(data["endX"], data["endY"])
                join(a, b)
                wires[data["lineGroup"]].append((a, b))
            if kind != "COMPONENT":
                continue
            values = attrs[uid]
            device = docs.get(("DEVICE", values.get("Device")), {}).get(("META", "META"), {})
            props = device.get("attributes", {}) | {k: v for k, v in values.items() if v}
            ref = values.get("Designator")
            symbol = symbols.get(props.get("Symbol"))
            if ref:
                value = props.get("Value") or props.get("Name")
                if isinstance(value, str) and value.startswith("={") and value.endswith("}"):
                    value = props.get(value[2:-1])
                name = device.get("title") or props.get("Manufacturer Part")
                part = parts.setdefault(ref, {"name": name, "value": value, "pins": {}})
                if part["name"] != name or part["value"] != value:
                    raise ValueError(f"原理图位号 {ref} 的器件资料有冲突")
            if not symbol:
                continue
            pins, origin, symbol_up = symbol
            pins = [(pid, pin, n) for pid, pin, n in pins if pin.get("partId") in (None, "", data.get("partId"))]
            if ref:
                for pid, pin, n in pins:
                    if n is not None:
                        p = anchor(data, pin, origin, symbol_up, up)
                        if attrs[uid + "-" + pid].get("NO_CONNECT") != "yes":
                            contacts.append((ref, str(n), p))
            elif len(pins) == 1 and (values.get("Global Net Name") or values.get("Name")):
                names.append((anchor(data, pins[0][1], origin, symbol_up, up),
                              values.get("Global Net Name") or values["Name"]))
        for uid, segments in wires.items():
            p = segments[0][0]
            for a, _ in segments:
                join(p, a)
            if attrs[uid].get("NET"):
                names.append((p, attrs[uid]["NET"]))
        # T junctions land on a segment, while two lines crossing without an endpoint stay separate.
        points = set(nodes) | {p for _, _, p in contacts} | {p for p, _ in names}
        for a, b in (segment for segments in wires.values() for segment in segments):
            for p in points:
                if ((a[0] == b[0] == p[0] and min(a[1], b[1]) <= p[1] <= max(a[1], b[1]))
                        or (a[1] == b[1] == p[1] and min(a[0], b[0]) <= p[0] <= max(a[0], b[0]))):
                    join(a, p)
        labels = defaultdict(set)
        for p, name in names:
            labels[root(p)].add(name)
        for ref, pin, p in contacts:
            if p in nodes:
                net = labels[root(p)]
                if len(net) <= 1:
                    assignments[ref, pin].add(next(iter(net)) if net else (i, root(p)))

    # Use PCB names for unnamed schematic nets only if pin correspondence uniquely maps both ways.
    forward, reverse = defaultdict(set), defaultdict(set)
    for (ref, pin), nets in assignments.items():
        actual = placed.get(ref, {}).get("pins", {}).get(pin)
        if actual and len(nets) == 1:
            net = next(iter(nets))
            forward[net].add(actual)
            reverse[actual].add(net)
    for (ref, pin), nets in assignments.items():
        if len(nets) != 1:
            continue
        net = next(iter(nets))
        if isinstance(net, tuple):
            target = next(iter(forward[net]), None)
            net = (target if len(forward[net]) == 1 and len(reverse[target]) == 1
                   else f"未命名网@{net[0] + 1}:{net[1]}")
        parts[ref]["pins"][pin] = net
    return parts
