"""검증한 연구 결과와 지정된 정적 파일만 제공하는 로컬 대시보드."""

import json
import mimetypes
import re
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from ..backtest.runs import verified_documents
from ..governance.release import active_release_status
from ..governance.settings import load_project_settings
from ..paper.worker import ACCOUNT_ID, read_account

RUN_ID = re.compile(r"[0-9]{8}T[0-9]{12}Z-[0-9a-f]{12}")
ASSETS = {"index.html", "app.js", "demo-data.js", "styles.css", "runs.html", "runs.js", "runs.css"}
ASSETS.update({"paper.html", "live.html", "operations.js"})


def dashboard_server(root: Path, port=8000):
    runs = root / "reports/generated/runs"
    assets = root / "dashboard"
    paper = root / "learning_data/paper"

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
                if path == "/api/live-status":
                    settings = load_project_settings(root)["runtime"]
                    release = active_release_status(root / "strategy_management/ACTIVE_RELEASE.json")
                    return self.respond(200, {
                        "live_enabled": settings["live_enabled"],
                        "order_submission_enabled": settings["order_submission_enabled"],
                        "release_status": release["status"],
                        "active_release_id": release["active_release_id"],
                        "trading_allowed": release["trading_allowed"],
                    })
                if path == "/api/paper":
                    return self.respond(200, sorted(
                        item.stem for item in paper.glob("*.sqlite3")
                        if ACCOUNT_ID.fullmatch(item.stem) and item.is_file() and not item.is_symlink()
                    ))
                if path.startswith("/api/paper/"):
                    account = path.removeprefix("/api/paper/")
                    file = paper / (account + ".sqlite3")
                    if not ACCOUNT_ID.fullmatch(account) or file.is_symlink() or not file.is_file():
                        return self.respond(404, {"error": "모의 계좌를 찾을 수 없습니다."})
                    return self.respond(200, read_account(file))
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
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
                return self.respond(409, {"error": "파일 또는 연구 결과를 검증할 수 없습니다."})

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
