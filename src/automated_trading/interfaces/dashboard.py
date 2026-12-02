"""검증한 연구 결과와 지정된 정적 파일만 제공하는 로컬 대시보드."""

import json
import mimetypes
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from ..backtest.runs import verified_documents

RUN_ID = re.compile(r"[0-9]{8}T[0-9]{12}Z-[0-9a-f]{12}")
ASSETS = {"index.html", "app.js", "demo-data.js", "styles.css", "runs.html", "runs.js", "runs.css"}


def dashboard_server(root: Path, port=8000):
    runs = root / "reports/generated/runs"
    assets = root / "dashboard"

    class Handler(BaseHTTPRequestHandler):
        def respond(self, code, body, mime="application/json"):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host") not in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}:
                return self.respond(403, {"error": "로컬 호스트만 허용합니다."})
            path = urlsplit(self.path).path
            try:
                if path == "/api/runs":
                    names = sorted((p.name for p in runs.glob("*") if RUN_ID.fullmatch(p.name) and p.is_dir() and p.resolve().parent == runs.resolve()), reverse=True)
                    return self.respond(200, names)
                if path.startswith("/api/runs/"):
                    name = path.removeprefix("/api/runs/")
                    folder = runs / name
                    if not RUN_ID.fullmatch(name) or folder.resolve().parent != runs.resolve() or not folder.is_dir():
                        return self.respond(404, {"error": "실행을 찾을 수 없습니다."})
                    manifest, result = verified_documents(folder)
                    return self.respond(200, {"result": result, "run_id": name, "candidate_id": manifest["candidate_id"], "dataset_id": manifest["dataset_id"]})
                asset = "index.html" if path == "/" else path.removeprefix("/")
                if asset not in ASSETS or (assets / asset).resolve().parent != assets.resolve():
                    return self.respond(404, {"error": "없는 경로입니다."})
                mime = "text/javascript" if asset.endswith(".js") else mimetypes.guess_type(asset)[0]
                return self.respond(200, (assets / asset).read_bytes(), mime)
            except (OSError, ValueError, KeyError, TypeError):
                return self.respond(409, {"error": "파일 또는 연구 결과를 검증할 수 없습니다."})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
