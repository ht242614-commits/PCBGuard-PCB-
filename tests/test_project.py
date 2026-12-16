"""Regression tests for native EasyEDA projects and footprint coordinates."""
import io
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from power_demo import parse_project
from layout import layout
from project import documents


def row(kind, uid, data, ticket=1):
    head = json.dumps({"type": kind, "id": uid, "ticket": ticket})
    return head + "||" + ("" if data is None else json.dumps(data)) + "|"


def document(kind, uuid, rows):
    return "\n".join([row("DOCHEAD", "DOCHEAD", {"docType": kind, "uuid": uuid}), *rows])


class NativeProjectTests(unittest.TestCase):
    def test_folder_index_pairs_schematic_and_pcb(self):
        symbol = document("SYMBOL", "sym", [
            row("PIN", "p1", {"partId": "R.1", "x": 0, "y": 0}),
            row("PIN", "p2", {"partId": "R.1", "x": 10, "y": 0}),
            row("ATTR", "a1", {"parentId": "p1", "key": "Pin Number", "value": "1"}),
            row("ATTR", "a2", {"parentId": "p2", "key": "Pin Number", "value": "2"}),
        ])
        sheet = document("SCH_PAGE", "page", [
            row("COMPONENT", "c", {"partId": "R.1", "x": 0, "y": 0, "rotation": 90}),
            row("ATTR", "a1", {"parentId": "c", "key": "Symbol", "value": "sym"}),
            row("ATTR", "a2", {"parentId": "c", "key": "Designator", "value": "R1"}),
            row("LINE", "l1", {"lineGroup": "w", "startX": -5, "startY": 0,
                               "endX": 5, "endY": 0}),
            row("ATTR", "a3", {"parentId": "w", "key": "NET", "value": "VCC"}),
            row("LINE", "l2", {"lineGroup": "v", "startX": 0, "startY": -10,
                               "endX": 10, "endY": -10}),
            row("ATTR", "a4", {"parentId": "v", "key": "NET", "value": "GND"}),
            row("ATTR", "a4", None, ticket=2),
            row("ATTR", "a5", {"parentId": "v", "key": "NET", "value": "FB"}),
        ])
        pcb = document("PCB", "pcb", [])
        files = [("pcb/Board.epcb2", pcb.encode()), ("sch/Page.esch2", (sheet + "\n" + symbol).encode())]
        index = {"profile": {"pcbs": {"pcb": {"board": "board"}},
                             "schematics": {"schematic": {"board": "board"}},
                             "sheets": {"page": {"schematic_uuid": "schematic"}}}}
        parts, _, _, _ = parse_project(files, index)
        self.assertEqual(parts["R1"]["pins"], {"1": "VCC", "2": "FB"})
        with self.assertRaisesRegex(ValueError, "原理图"):
            parse_project(files[:1], index)

    def test_bottom_pad_mirror_then_rotate_from_footprint_origin(self):
        fp = document("FOOTPRINT", "fp", [
            row("CANVAS", "CANVAS", {"originX": 100, "originY": 200}),
            row("PAD", "p", {"num": "1", "centerX": 110, "centerY": 220,
                             "padAngle": 15, "defaultPad": {"width": 6, "height": 4, "padType": "RECT"}}),
        ])
        pcb = {
            ("ATTR", "a"): {"parentId": "comp", "key": "Footprint", "value": "fp"},
            ("ATTR", "b"): {"parentId": "comp", "key": "Designator", "value": "R1"},
            ("PAD_NET", json.dumps(["PAD_NET", "comp", "1", "p"])): {"padNet": "OUT"},
        }
        parts = {"R1": {"x": 300, "y": 400, "layer": 2, "angle": 90}}
        pad, = layout(None, pcb, parts, docs=documents([io.StringIO(fp)]))["pads"]["R1.1"]
        self.assertAlmostEqual(pad[0], 320)
        self.assertAlmostEqual(pad[1], 410)
        self.assertEqual(pad[4], 75)
