"""电源排查入口：生成报告、重放 JSON 或启动仅监听本机的交互服务。"""

import argparse
import base64
import binascii
import tempfile
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / ".agents/skills/pcbguard/scripts"))
from board import load_json
from power import public_board, decide, new_session, render_workspace, scan, analyze_design
from project import PROJECT_SUFFIXES, parse_project, project_files


def read_project(path):
    path = Path(path)
    if path.is_dir():
        indexes = list(path.glob("*.eprj3"))
        if len(indexes) != 1:
            raise ValueError("请选择含一个 .eprj3 索引的工程文件夹")
        path = indexes[0]
    index = load_json(path) if path.suffix.lower() == ".eprj3" else None
    return project_board(project_files(path), index, path.name)


def project_board(files, index, title):
    parts, placed, geometry, key = parse_project(files, index)
    board = analyze_design(parts, placed, geometry, key, title, title, title)
    if not board["rails"]:
        detail = "；".join(f"{i['ref']} {i['reason']}" for i in board["issues"])
        raise ValueError("未识别到可分析的降压电源。" + detail)
    return board


def import_project(data):
    title = str(data["title"])[:100]
    if "archive" in data:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "board.epro2"
            path.write_bytes(base64.b64decode(data["archive"], validate=True))
            return project_board(project_files(path), None, title)
    files = []
    indexes = []
    for name, blob in sorted(data["files"].items()):
        suffix = PurePosixPath(name).suffix.lower()
        if suffix not in PROJECT_SUFFIXES:
            continue
        decoded = base64.b64decode(blob, validate=True)
        if suffix == ".eprj3":
            indexes.append(json.loads(decoded.decode("utf-8-sig")))
        else:
            files.append((name, decoded))
    if len(indexes) != 1:
        raise ValueError("请一次选择一个包含 .eprj3 的完整工程文件夹")
    return project_board(files, indexes[0], title)


def load_boards(full_local=False):
    boards = []
    for key, title in [("serializer", "双路串化板 · 6 路 Buck"), ("gimbal", "三轴云台板 · 独立迁移验证")]:
        folder = ROOT / "examples/power" / key
        sch, pcb = folder / "schematic.enet", folder / "board.epcb2"
        if full_local and key == "serializer" and (ROOT / "local/串化板来源.json").exists():
            files = load_json(ROOT / "local/串化板来源.json")
            if all(Path(files[k]).is_file() for k in ("schematic", "after")):
                sch, pcb = Path(files["schematic"]), Path(files["after"])
        elif full_local and key == "gimbal":
            full = ROOT / "local/Quad_08_GIMBAL.epro2"
            if full.is_file():
                pcb = full
        board = scan(sch, pcb, key, title)
        if key == "serializer":
            board["caution"] = "示例板曾有焦味，未查明热源前保持断电。"
            board["notice"] = "历史实物曾返修、过压和反馈焦味。新测量前先断电核查；地图为 12 月 12 日交付版，不能替代早期返修实物。"
        else:
            board["notice"] = "第三方真实 EDA 工程（gridinwork，CERN-OHL-P-2.0）；原作者注明未制板、布线未完成。本页读数演示均为模拟。"
        boards.append(board)
    return boards


def load_scenarios():
    return load_json(ROOT / "examples/power/scenarios.json")


def prepare(boards, output, custom=False):
    scenarios = [] if custom else load_scenarios()
    render_workspace(boards, output, scenarios)
    if custom:
        return
    rows = ["# PCBGuard 电源分析验证", "", "这是程序重放与模拟验证；未给硬件上电。", "",
            "| 板卡 | 芯片 | 分压 | 计算值 | 输出候选测点 |", "|---|---|---|---|---|"]
    for board in boards:
        for rail in board["rails"]:
            rows.append(f"| {board['id']} | {rail['id']} {rail['model']} | {rail['upper']} / {rail['lower']} | {rail['expected_v']:.4f} V | {', '.join(rail['roles']['output']['points'])} |")
        for issue in board["issues"]:
            rows.append(f"\n未完成识别：{issue['ref']}：{issue['reason']}")
    rows += ["", "## 阶段重放", "", "| 场景 | 阶段 | 证据类型 | 判断 | 下一步 |", "|---|---|---|---|---|"]
    index = {b["id"]: b for b in boards}
    for example in scenarios:
        session = example["session"]
        for stage in session["stages"]:
            current = {**session, "active_stage": stage["id"]}
            result = decide(index[session["board_id"]], current)
            rows.append(f"| {example['title']} | {stage['label']} | {stage['source']} | {result['status']} ({result['code']}) | {result['next']['instruction']} |")
    rows += ["", "输出窗口 ±5% 为工具筛查阈值；有可用封装数据时标记焊盘中心，否则仅标器件位置。", "",
             "复现：`python -X utf8 power_demo.py`。交互：`python -X utf8 power_demo.py --serve`。", "",
             "云台板来源及许可证：`examples/power/gimbal/provenance.json`、`LICENSE-CERN-OHL-P-2.0.txt`。"]
    (ROOT / "reports/电源分析验证.md").write_text("\n".join(rows) + "\n", encoding="utf8")


def serve(boards, output, port):
    index = {b["id"]: b for b in boards}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body, content_type="application/json; charset=utf-8"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def valid_host(self):
            return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def do_GET(self):
            if not self.valid_host():
                self.reply(403, b'{"error":"invalid host"}')
            elif self.path in ("/", "/power.html"):
                self.reply(200, output.read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/health":
                self.reply(200, b'{"ok":true,"service":"pcbguard-power"}')
            else:
                self.reply(404, b'{"error":"not found"}')

        def do_POST(self):
            if not self.valid_host() or self.headers.get("Origin") not in (None, f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
                self.reply(403, b'{"error":"invalid origin"}')
                return
            if self.path == "/project":
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 32000000:
                        raise ValueError("工程过大，请用命令行读取")
                    data = json.loads(self.rfile.read(size))
                    board = import_project(data)
                    body = json.dumps(public_board(board), allow_nan=False).encode()
                    index[board["id"]] = board
                    self.reply(200, body)
                except (ValueError, KeyError, TypeError, AttributeError, OSError, BadZipFile, binascii.Error) as exc:
                    self.reply(400, json.dumps({"error": "工程读取失败。 " + str(exc)[:300]}).encode())
                return
            if self.path != "/analyze":
                self.reply(404, b'{"error":"not found"}')
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 200000:
                    raise ValueError("记录大小超限或为空")
                session = json.loads(self.rfile.read(size))
                if not isinstance(session, dict):
                    raise ValueError("需要 JSON 对象")
                board = index.get(session.get("board_id"))
                if board is None:
                    raise ValueError("未知板卡")
                result = decide(board, session)
                self.reply(200, json.dumps(result, ensure_ascii=False, allow_nan=False).encode())
            except (ValueError, KeyError, TypeError, AttributeError) as exc:
                self.reply(400, json.dumps({"error": str(exc)}, ensure_ascii=False).encode())

    class LocalServer(ThreadingHTTPServer):
        allow_reuse_address = sys.platform != "win32"

    server = LocalServer(("127.0.0.1", port), Handler)
    print(f"电源排查工作台：http://127.0.0.1:{port}/\n仅监听本机，不自动打开浏览器；Ctrl+C 停止。", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--session", type=Path, help="重放导出的测量 JSON")
    parser.add_argument("--project", type=Path, help="嘉立创 .epro2、.eprj3 索引或工程文件夹")
    parser.add_argument("--schematic", type=Path, help="分析新板的嘉立创 .enet/JSON 网表")
    parser.add_argument("--pcb", type=Path, help="新板的单板 PCB 工程")
    parser.add_argument("--board-id", default="custom")
    args = parser.parse_args()
    try:
        if bool(args.schematic) != bool(args.pcb):
            raise ValueError("分析新板时需同时提供 --schematic 和 --pcb")
        if args.project and args.schematic:
            raise ValueError("请选择 --project 或 --schematic 与 --pcb 组合")
        if args.project:
            boards = [read_project(args.project)]
        elif args.schematic:
            boards = []
            boards.append(scan(args.schematic, args.pcb, args.board_id, "用户工程 · " + args.board_id))
            if not boards[0]["rails"]:
                raise ValueError("未找到支持的电源。" + str(boards[0]["issues"]))
        else:
            boards = load_boards(full_local=True)
        if args.session:
            session = load_json(args.session)
            if not isinstance(session, dict):
                raise ValueError("测量记录必须为 JSON 对象")
            board = next(b for b in boards if b["id"] == session["board_id"])
            print(json.dumps(decide(board, session), ensure_ascii=False, indent=2))
            return
        output = ROOT / "reports/电源排查工作台.html"
        prepare(boards, output, bool(args.project or args.schematic))
        print(f"已生成：{output}")
        if not (args.project or args.schematic):
            print(f"验证报告：{ROOT / 'reports/电源分析验证.md'}")
        for board in boards:
            print(board["title"], "已识别", len(board["rails"]), "路；未完成拓扑", len(board["issues"]), "项")
        if args.serve:
            serve(boards, output, args.port)
    except (ValueError, KeyError, TypeError, AttributeError, StopIteration, OSError, BadZipFile) as exc:
        print("无法完成电源分析：" + str(exc), file=sys.stderr)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
