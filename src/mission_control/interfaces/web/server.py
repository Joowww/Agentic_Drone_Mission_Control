"""Mission viewer: http://127.0.0.1:8765 . Read-only GET API + static files. Never executes or authorizes anything.

    PYTHONPATH=$PWD:$PWD/src:$PWD/gazebo python -m mission_control.interfaces.web.server [--port 8765]
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import unquote, urlparse

from mission_control.observation import mission_report
from mission_control.observation import mission_story
from mission_control.interfaces.web import data

STATIC = Path(__file__).with_name("static")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css"}


class Handler(BaseHTTPRequestHandler):
    server_version = "TFGMissionViewer/1"

    def _send(self, code, body: bytes, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, value, code=200):
        self._send(code, json.dumps(value, default=str).encode())

    def do_GET(self):  # noqa: N802
        path = unquote(urlparse(self.path).path)
        parts = [p for p in path.split("/") if p]
        try:
            if parts==['api','experiments']:return self._json(data.pipelines())
            if len(parts)==4 and parts[:2]==['api','experiments']and parts[3]=='view':return self._json(data.pipeline_view(parts[2]))
            if len(parts)==3 and parts[:2]==['api','experiments']:return self._json(data.pipeline_detail(parts[2]))
            if len(parts)>=5 and parts[:2]==['api','experiments']and parts[3]=='artifact':
                raw=data.pipeline_artifact(parts[2],'/'.join(parts[4:]))
                return self._send(200,raw,'application/json'if parts[-1].endswith(('.json','.jsonl'))else'application/octet-stream')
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
            name = "index.html" if not parts else parts[-1]
            f = STATIC / name
            if len(parts) <= 1 and f.suffix in TYPES and f.is_file():
                return self._send(200, f.read_bytes(), TYPES[f.suffix])
        except KeyError:
            pass
        return self._json({"error": "not found"}, 404)

    def do_POST(self):  # noqa: N802 - the viewer never accepts commands
        return self._json({"error": "read-only viewer"}, 405)

    def log_message(self, *args):
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args(argv)
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Mission viewer on http://127.0.0.1:{args.port}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
