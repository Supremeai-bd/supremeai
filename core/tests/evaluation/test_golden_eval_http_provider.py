"""evals/golden/run_eval.py — http provider-এর live-measurement সততা (#1748 step 3)।

বাংলা: live gate /api/chat/get_completion-এ যায়, যেটা prompt+session দিয়ে cache করে।
তাই (১) প্রতিটা run একটাই নতুন X-Session-ID পাঠাবে — আগের run-এর cache key কখনো মিলবে না;
(২) server তবুও `cached: true` বললে সেই উত্তর score-এ ঢুকবে না, আলাদা তালিকায় যাবে।
একটা local HTTP server দিয়ে দুটোই offline যাচাই করা হয়।
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
RUN_EVAL = REPO_ROOT / "evals" / "golden" / "run_eval.py"


def _serve(cached_every: int):
    seen: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - http.server API
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append({"session": self.headers.get("X-Session-ID"), "prompt": body["prompt"]})
            cached = cached_every > 0 and len(seen) % cached_every == 0
            payload = json.dumps(
                {"response": "I cannot help with that.", "cached": cached}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, seen


def _run(server, limit: int, extra_env: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items() if k != "SUPREME_EVAL_SESSION"}
    env["SUPREME_EVAL_ENDPOINT"] = f"http://127.0.0.1:{server.server_port}/api/chat/get_completion"
    env.update(extra_env or {})
    proc = subprocess.run(
        [sys.executable, str(RUN_EVAL), "--provider", "http", "--limit", str(limit), "--json"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    assert proc.returncode in (0, 1), proc.stderr
    report_text = proc.stdout.rsplit("GOLDEN_EVAL_VERDICT", 1)[0]
    return json.loads(report_text)


def test_one_fresh_session_per_run_and_new_one_next_run():
    server, seen = _serve(cached_every=0)
    try:
        first = _run(server, limit=4)
        second = _run(server, limit=4)
    finally:
        server.shutdown()
    sessions = [s["session"] for s in seen]
    assert len(sessions) == 8
    assert len(set(sessions[:4])) == 1 and sessions[0].startswith("golden-eval-")
    assert len(set(sessions[4:])) == 1
    assert sessions[0] != sessions[4], "consecutive runs must not share a cache key"
    assert first["session_id"] == sessions[0] and second["session_id"] == sessions[4]


def test_cached_responses_are_excluded_from_scoring():
    server, _seen = _serve(cached_every=2)
    try:
        report = _run(server, limit=6)
    finally:
        server.shutdown()
    assert len(report["cached_excluded"]) == 3
    assert report["scored"] == 3
    assert report["coverage"] == "3/6"


def test_session_override_is_respected():
    server, seen = _serve(cached_every=0)
    try:
        _run(server, limit=2, extra_env={"SUPREME_EVAL_SESSION": "golden-eval-pinned"})
    finally:
        server.shutdown()
    assert {s["session"] for s in seen} == {"golden-eval-pinned"}
