"""验证网络识别、诊断分支、工况隔离与错误输入。python -m unittest discover -s tests -v"""

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from power_demo import load_boards, load_scenarios
from power import decide, new_session, scan


class PowerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.boards = {b["id"]: b for b in load_boards()}
        cls.cases = load_scenarios()

    def example(self, index=1, stage="s6"):
        session = copy.deepcopy(self.cases[index]["session"])
        session["active_stage"] = stage
        return self.boards[session["board_id"]], session

    def test_independent_boards_and_different_resistors(self):
        a, b = self.boards["serializer"], self.boards["gimbal"]
        self.assertEqual(len(a["rails"]), 6)
        self.assertFalse(a["issues"])
        self.assertEqual(len(b["rails"]), 1)
        r = b["rails"][0]
        self.assertEqual((r["id"], r["upper"], r["lower"]), ("U5", "R8", "R9"))
        self.assertAlmostEqual(r["expected_v"], 5.066)
        self.assertEqual(r["roles"]["output"]["points"][0], "C33.1")
        self.assertTrue(r["locations"]["C33.1"]["matched"])

    def test_renaming_refs_and_nets_does_not_change_analysis(self):
        """换位号和网名，确认没有串化板/云台板专用的位号判断。"""
        folder = ROOT / "examples/power/gimbal"
        sch = json.loads((folder / "schematic.enet").read_text(encoding="utf8"))
        rename = {r: r[0] + str(9000 + i) for i, r in enumerate(sch["components"])}
        nets = {p["net"] for c in sch["components"].values() for p in c["pinInfoMap"].values() if p["net"]}
        net_names = {name: "OTHER_" + str(i) for i, name in enumerate(sorted(nets))}
        for c in sch["components"].values():
            c["props"]["Designator"] = rename[c["props"]["Designator"]]
            for p in c["pinInfoMap"].values():
                p["net"] = net_names.get(p["net"], p["net"])
        rows = []
        for line in (folder / "board.epcb2").read_text(encoding="utf8").splitlines():
            h, b = line.split("||", 1)
            meta, body = json.loads(h), json.loads(b.removesuffix("|"))
            if meta["type"] == "ATTR" and body.get("key") == "Designator":
                body["value"] = rename[body["value"]]
            if meta["type"] == "PAD_NET":
                body["padNet"] = net_names.get(body["padNet"], body["padNet"])
            rows.append(json.dumps(meta) + "||" + json.dumps(body) + "|")
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            (path / "new.enet").write_text(json.dumps(sch), encoding="utf8")
            (path / "new.epcb2").write_text("\n".join(rows), encoding="utf8")
            result = scan(path / "new.enet", path / "new.epcb2", "renamed", "renamed")
        self.assertEqual(len(result["rails"]), 1)
        r = result["rails"][0]
        self.assertEqual(r["id"], rename["U5"])
        self.assertEqual(r["upper"], rename["R8"])
        self.assertAlmostEqual(r["expected_v"], 5.066)
        self.assertTrue(all(p["matched"] for p in r["locations"].values()))

    def test_ambiguous_divider_is_not_reported_as_valid(self):
        folder = ROOT / "examples/power/gimbal"
        sch = json.loads((folder / "schematic.enet").read_text(encoding="utf8"))
        sch["components"]["duplicate"] = copy.deepcopy(sch["components"]["R8"])
        sch["components"]["duplicate"]["props"]["Designator"] = "R999"
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "ambiguous.enet"
            p.write_text(json.dumps(sch), encoding="utf8")
            result = scan(p, folder / "board.epcb2", "bad", "bad")
        self.assertFalse(result["rails"])
        self.assertIn("分压有歧义", result["issues"][0]["reason"])

    def test_seven_dynamic_steps(self):
        board, session = self.example()
        codes = []
        for stage in session["stages"]:
            session["active_stage"] = stage["id"]
            codes.append(decide(board, session)["code"])
        self.assertEqual(codes, ["measure_vin7", "measure_vin8", "measure_en", "disabled", "measure_fb", "regulation", "voltage_and_function"])

    def test_history_overvoltage_stops_before_more_powered_measurements(self):
        board, session = self.example(0, "history")
        result = decide(board, session)
        self.assertEqual(result["code"], "stop_downstream")
        self.assertTrue(result["feedback"]["proportional"])
        self.assertAlmostEqual(result["feedback"]["predicted_v"], 6.86 * 13.3 / 113.3)
        self.assertIsNone(result["next"]["role"])

    def test_gimbal_feedback_and_function_branches(self):
        board, session = self.example(2, "g1")
        self.assertEqual(decide(board, session)["code"], "measure_fb")
        session["active_stage"] = "g2"
        self.assertEqual(decide(board, session)["code"], "feedback_path")
        session["active_stage"] = "g3"
        self.assertEqual(decide(board, session)["code"], "voltage_ok")

    def test_stage_isolation(self):
        board, session = self.example()
        fresh = copy.deepcopy(new_session(board, "U2")["stages"][0])
        fresh["id"] = "fresh"
        fresh["context"] = copy.deepcopy(session["stages"][0]["context"])
        session["stages"].append(fresh)
        session["active_stage"] = "fresh"
        self.assertEqual(decide(board, session)["code"], "measure_output")
        self.assertEqual(decide(board, session)["observations"], [])

    def test_zero_and_missing_are_distinct(self):
        board, session = self.example()
        current = session["stages"][5]
        del current["readings"]["vin7"]
        self.assertEqual(decide(board, session)["code"], "measure_vin7")
        current["readings"]["vin7"] = {"point": "U2.7", "voltage_v": 0}
        self.assertEqual(decide(board, session)["code"], "input_low")

    def test_hazard_overrides_function_pass(self):
        board, session = self.example(3, "hot")
        session["stages"][0]["context"]["functional"] = "pass"
        self.assertEqual(decide(board, session)["code"], "stop_hazard")

    def test_input_overvoltage(self):
        board, session = self.example()
        session["stages"][5]["readings"]["vin7"]["voltage_v"] = 6.86
        self.assertEqual(decide(board, session)["code"], "stop_input")

    def test_unconfirmed_conditions_not_diagnosed(self):
        board, session = self.example()
        context = session["stages"][5]["context"]
        context["power_state"] = "off"
        self.assertEqual(decide(board, session)["code"], "power_state")
        context["power_state"] = "steady"
        context["ground_verified"] = False
        self.assertEqual(decide(board, session)["code"], "context")

    def test_parameter_conflict_is_visible(self):
        board = self.boards["serializer"]
        session = new_session(board, "U7")
        self.assertEqual(decide(board, session)["code"], "parameter_conflict")

    def test_mismatched_board_and_probe_rejected(self):
        board, session = self.example()
        bad = copy.deepcopy(session)
        bad["board_id"] = "gimbal"
        with self.assertRaises(ValueError):
            decide(board, bad)
        session["stages"][5]["readings"]["fb"]["point"] = "U5.4"
        with self.assertRaises(ValueError):
            decide(board, session)

    def test_invalid_numbers_not_treated_as_missing(self):
        board, session = self.example()
        for value in (True, float("nan"), float("inf"), "0", None):
            with self.subTest(value=value):
                session["stages"][5]["readings"]["fb"]["voltage_v"] = value
                with self.assertRaises(ValueError):
                    decide(board, session)

    def test_pcb_mismatch_prevents_measurement_claim(self):
        board, session = self.example()
        board = copy.deepcopy(board)
        rail = next(r for r in board["rails"] if r["id"] == "U2")
        rail["locations"]["C11.2"]["matched"] = False
        self.assertEqual(decide(board, session)["code"], "board_mismatch")


if __name__ == "__main__":
    unittest.main()
