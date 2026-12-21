"""Mission viewer: http://127.0.0.1:8765 . Read-only GET API + static files.

    PYTHONPATH=$PWD:$PWD/src:$PWD/gazebo python -m mission_control.interfaces.web.server [--port 8765] [--console]

Without ``--console`` it never executes or authorizes anything. With ``--console`` the home page can also run the
demo steps through ``console.Console`` (loopback only, same-origin requests carrying the X-TFG-Console header).
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from mission_control.observation import mission_report
from mission_control.observation import mission_story
from mission_control.interfaces.web import console as console_mod
from mission_control.interfaces.web import data

STATIC = Path(__file__).with_name("static")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css",
         ".svg": "image/svg+xml", ".webmanifest": "application/manifest+json"}


class Handler(BaseHTTPRequestHandler):
    server_version = "TFGMissionViewer/1"
    console: console_mod.Console | None = None

    def _send(self, code, body: bytes, ctype="application/json", filename: str | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, value, code=200):
        self._send(code, json.dumps(value, default=str).encode())

    def do_GET(self):  # noqa: N802
        url = urlparse(self.path)
        path = unquote(url.path)
        parts = [p for p in path.split("/") if p]
        if parts[:2] == ["api", "console"]:
            return self._console_get(parts[2:], parse_qs(url.query))
        try:
            if parts == ["api", "missions"]:
                return self._json(data.list_missions())
            if len(parts) == 3 and parts[:2] == ["api", "missions"]:
                return self._json(data.mission_detail(parts[2]))
            if len(parts) == 5 and parts[:2] == ["api", "missions"] and parts[3] == "plan":
                return self._send(200, data.plan_bytes(parts[2], parts[4]), "application/json")
            if len(parts) == 4 and parts[:2] == ["api", "missions"] and parts[3] in ("report.md", "report.json"):
                rep = data.mission_detail(parts[2])["report"]       # same report object the page shows
                if parts[3] == "report.json":
                    return self._json(rep)
                return self._send(200, mission_report.markdown(rep).encode(), "text/markdown; charset=utf-8")
            if parts == ["api", "stories"]:
                return self._json(mission_story.stories())
            if len(parts) == 3 and parts[:2] == ["api", "stories"]:
                return self._json(mission_story.story(parts[2]))
            if len(parts) == 4 and parts[:2] == ["api", "figures"]:
                return self._send(200, mission_story.figure(parts[2], parts[3]), "image/png")
            if len(parts) == 3 and parts[:2] == ["api", "replay"]:
                return self._json(data.replay(parts[2]))
            name = parts[-1] if parts else ("index.html" if "mission" in parse_qs(url.query) else "monitor.html")
            f = STATIC / name
            if len(parts) <= 1 and f.suffix in TYPES and f.is_file():
                return self._send(200, f.read_bytes(), TYPES[f.suffix])
        except KeyError:
            pass
        return self._json({"error": "not found"}, 404)

    def _console_get(self, parts, query):
        c = self.console
        if c is None:
            return self._json({"enabled": False})
        try:
            if parts == ["status"]:
                return self._json({"enabled": True, **c.status()})
            if parts == ["missions"]:
                if (query.get("all") or [None])[0]:
                    return self._json(c.missions(limit=60, executions=True))
                return self._json(c.missions())
            if len(parts) == 2 and parts[0] == "missions":
                return self._json(c.mission(parts[1], (query.get("execution") or [None])[0]))
            if len(parts) == 2 and parts[0] == "jobs":
                return self._json(c.job(parts[1]))
            if len(parts) == 2 and parts[0] == "telemetry":
                return self._json(c.telemetry(parts[1]))
            if len(parts) == 2 and parts[0] == "opik-export":
                return self._send(200, c.opik_file(parts[1]), filename=f"opik-{parts[1]}.json")
            if parts == ["planner", "missions"]:
                return self._json(c.planner_missions())
            if len(parts) == 3 and parts[:2] == ["planner", "missions"]:
                version = (query.get("version") or [None])[0]
                return self._json(c.planner_mission(parts[2], int(version) if version and version.isdigit() else None))
            if parts == ["execution-id"]:
                return self._json({"execution_id": c.new_execution_id()})
        except console_mod.ConsoleError as exc:
            return self._json({"error": str(exc)}, exc.code)
        return self._json({"error": "not found"}, 404)

    def do_POST(self):  # noqa: N802 - commands only through the console, only from this page
        c = self.console
        if c is None:
            return self._json({"error": "read-only viewer"}, 405)
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        if (self.headers.get("X-TFG-Console") != "1" or not host.startswith("127.0.0.1:")
                or (origin is not None and origin != f"http://{host}")):
            return self._json({"error": "forbidden"}, 403)
        parts = [p for p in urlparse(self.path).path.split("/") if p]
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if size > 10_000_000:
                return self._json({"error": "petición demasiado grande"}, 413)
            body = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._json({"error": "cuerpo JSON no válido"}, 400)
        g = body.get
        actions = {
            "ollama": lambda: c.start_ollama(),
            "chat": lambda: c.chat(g("text"), g("model"), g("session"), bool(g("vpn")), g("scenario")),
            "plan": lambda: c.plan(g("text"), g("model"), bool(g("vpn")), g("scenario")),
            "plan-check": lambda: c.plan_check(g("mission_id")),
            "prepare": lambda: c.prepare(g("mission_id"), g("execution_id")),
            "approve": lambda: c.approve(g("mission_id"), g("execution_id"), g("vehicle"), g("operator"), g("statement")),
            "fly": lambda: c.fly(g("mission_id"), g("execution_id"), g("operator"), bool(g("opik")), g("simulator") or "sitl"),
            "import-check": lambda: c.import_check(g("files")),
            "import": lambda: c.import_plans(g("upload"), g("scenario")),
            "opik-export": lambda: c.opik_export(g("mission_id"), g("execution_id")),
            "planner-place": lambda: c.planner_place(g("text")),
            "planner-check": lambda: c.planner_check(g("mission")),
            "planner-terrain": lambda: c.planner_terrain(g("mission")),
            "planner-airspace": lambda: c.planner_airspace(g("mission")),
            "planner-save": lambda: c.planner_save(g("mission"), g("id")),
            "planner-chat": lambda: c.planner_chat(g("text"), g("model"), bool(g("vpn")), g("mission")),
        }
        if len(parts) != 3 or parts[:2] != ["api", "console"] or parts[2] not in actions:
            return self._json({"error": "not found"}, 404)
        try:
            return self._json(actions[parts[2]]())
        except console_mod.ConsoleError as exc:
            return self._json({"error": str(exc)}, exc.code)

    def log_message(self, *args):
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--console", action="store_true", help="let the home page run the demo steps on this computer")
    ap.add_argument("--host", default="127.0.0.1",
                    help="address to listen on; 0.0.0.0 only inside a container published on 127.0.0.1")
    args = ap.parse_args(argv)
    if args.console:
        Handler.console = console_mod.Console()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Mission viewer on http://127.0.0.1:{args.port}" + (" (consola activa)" if args.console else ""))
    srv.serve_forever()


if __name__ == "__main__":
    main()
