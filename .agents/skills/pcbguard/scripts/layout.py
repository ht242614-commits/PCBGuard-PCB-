"""Read footprint-local pads and project them into board coordinates."""
import json
import math
from board import pcb_stream


def layout(path, records, parts, docs=None):
    pads, labels, tracks, vias, outlines, free_pads = {}, [], [], [], [], []
    labels_by_id, footprints = {}, {}
    for (kind, uid), item in records.items():
        if kind == 'ATTR':
            parent = item['parentId']
            if item['key'] == 'Footprint':
                footprints[parent] = item['value']
            if item['key'] == 'Designator':
                labels_by_id[parent] = item['value']
                if item.get('valueVisible') and item.get('layerId') in (3, 4):
                    labels.append([item['value'], item['x'], item['y'], (item.get('angle') or 0) % 360,
                                   item['layerId'] - 2, item['fontSize'], item.get('origin')])
        elif kind == 'LINE' and item['layerId'] in (1, 2, 3, 4, 11):
            tracks.append([item[k] for k in ('layerId','startX','startY','endX','endY','width','netName')])
        elif kind == "PAD":
            size = item.get("defaultPad", {})
            if size.get("width") and size.get("height"):
                free_pads.append([item["centerX"], item["centerY"], size["width"], size["height"],
                                  item.get("padAngle", 0), size.get("padType"), item["layerId"]])
        elif kind == 'VIA':
            vias.append([item['centerX'], item['centerY']])
        elif kind == 'POLY' and item.get('layerId') == 11:
            outlines.append(item.get('path', []))
    if docs is None:
        from project import documents
        if path.suffix.lower() == ".eprj3":
            from project import project_files
            import io
            docs = documents(io.StringIO(data.decode("utf-8-sig")) for _, data in project_files(path))
        else:
            with pcb_stream(path) as stream:
                docs = documents([stream])
    library = {}
    for (kind, uuid), doc in docs.items():
        if kind != "FOOTPRINT":
            continue
        origin = doc.get(("CANVAS", "CANVAS"), {})
        library[uuid] = (origin, {uid: data for (k, uid), data in doc.items() if k == "PAD"})
    for kind, uid in records:
        if kind != 'PAD_NET':
            continue
        _, parent, number, pad_id, *_ = json.loads(uid)
        ref = labels_by_id.get(parent)
        p = parts.get(ref)
        fp = footprints.get(parent)
        if fp not in library:
            device = docs.get(("DEVICE", fp), {})
            fp = device.get(("META", "META"), {}).get("attributes", {}).get("Footprint")
        origin, local_pads = library.get(fp, ({}, {}))
        pad = local_pads.get(pad_id)
        if not p or not pad or str(pad['num']) != str(number):
            continue
        a = math.radians(p['angle'])
        x = pad['centerX'] - origin.get("originX", 0)
        y = pad['centerY'] - origin.get("originY", 0)
        flip = -1 if p['layer'] == 2 else 1
        y *= flip
        size = pad['defaultPad']
        if size.get("padType") == "POLYGON" or not size.get("width") or not size.get("height"):
            continue
        pads.setdefault(f'{ref}.{number}', []).append([
            p['x'] + x*math.cos(a) - y*math.sin(a), p['y'] + x*math.sin(a) + y*math.cos(a),
            size.get('width') or 6, size.get('height') or 6, p['angle'] + flip*pad.get('padAngle', 0), size.get('padType'), pad.get('layerId') == 12])
    return dict(pads=pads, labels=labels, tracks=tracks, vias=vias, outlines=outlines, free_pads=free_pads)
