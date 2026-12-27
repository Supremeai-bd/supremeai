# বাংলা মন্তব্য: independent per-service uptime monitoring — service registry
# (SSOT) থেকে প্রতিটা Render service-এর production_url + health_path ধরে
# আলাদা আলাদা probe করে। একটা service down হলে বাকিগুলোর verdict ঢেকে যায় না।
"""Independent uptime monitoring for MCP / API / Worker / Brain / Scraper+.

Reads `config/service_registry.yaml` (the canonical SSOT) and probes every
Render service's `production_url + health_path` independently, so MCP, API,
Worker, Brain, Scraper (worker_green) and Browser each get their own
UP/DOWN verdict. A sleeping free-tier service (connection hang / 502 during
wake) is reported as DOWN with the raw detail — no silent masking.

Usage:
  python3 ops/ci/uptime_monitor.py                 # live probe of all registry services
  python3 ops/ci/uptime_monitor.py --timeout 30 --json
  python3 ops/ci/uptime_monitor.py --self-test     # localhost end-to-end (roster mode)

Exit code: 0 iff every probed service is UP (live mode); self-test exit 0/1
by its internal assertions.
"""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = ROOT / "config" / "service_registry.yaml"

UP, DOWN = "UP", "DOWN"


def monitored_services(registry: dict) -> list[dict]:
    """Render services with a probeable production_url + health_path."""
    out: list[dict] = []
    for key, svc in (registry.get("services") or {}).items():
        if not isinstance(svc, dict):
            continue
        if svc.get("platform") != "render":
            continue
        status = svc.get("status")
        if status and status != "live":
            continue
        url = svc.get("production_url")
        health = svc.get("health_path")
        if not url or not health:
            continue
        family = svc.get("service_family") or [key]
        out.append({
            "key": key,
            "render_name": svc.get("render_name", key),
            "family": family[0],
            "url": str(url).rstrip("/") + str(health),
            "base_url": str(url).rstrip("/"),
        })
    return sorted(out, key=lambda s: s["key"])


def _urllib_fetch(url: str, timeout: float) -> tuple[int, str]:
    req = urllib.request.Request(url, method="GET", headers={
        "User-Agent": "supremeai-uptime-monitor/1.0",
        "Accept": "application/json, text/plain, */*",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), ""
    except urllib.error.HTTPError as exc:
        return int(exc.code), f"HTTP {exc.code}"
    except Exception as exc:  # any transport failure is DOWN detail
        return 0, f"{type(exc).__name__}: {exc}"[:160]


def probe(services: list[dict], fetch_fn=_urllib_fetch, timeout: float = 15.0) -> list[dict]:
    rows: list[dict] = []
    for svc in services:
        status_code, detail = fetch_fn(svc["url"], timeout)
        verdict = UP if 200 <= status_code < 400 else DOWN
        rows.append({**svc, "verdict": verdict, "http": status_code,
                     "detail": detail if verdict == DOWN else ""})
    return rows


def _load_registry(root: Path = ROOT) -> dict:
    import yaml

    return yaml.safe_load((root / "config" / "service_registry.yaml").read_text(
        encoding="utf-8")) or {}


def _self_test() -> int:
    ok = True

    # --- unit: service selection from a synthetic registry ---
    registry = {"services": {
        "mcp_blue": {"platform": "render", "render_name": "supremeai-mcp-blue",
                     "production_url": "https://mcp.example.com",
                     "health_path": "/health"},
        "frontend": {"platform": "cloudflare", "status": "retired",
                     "production_url": "https://studio.example.com",
                     "health_path": "/api/health"},
        "firebase": {"platform": "firebase", "production_url": "https://fb.example.com",
                     "health_path": "/health"},
    }}
    selected = monitored_services(registry)
    good = [s["key"] for s in selected] == ["mcp_blue"] \
        and selected[0]["url"] == "https://mcp.example.com/health"
    ok = ok and good
    print(f"self-test service selection: {'OK' if good else 'FAIL'} "
          f"({[s['key'] for s in selected]})")

    # --- unit: verdict mapping with a fake transport ---
    fake = {selected[0]["url"]: (200, ""), "https://down.example.com/health": (503, "HTTP 503")}
    svcs = selected + [{"key": "api_blue", "render_name": "x", "family": "api_blue",
                        "url": "https://down.example.com/health",
                        "base_url": "https://down.example.com"}]
    rows = probe(svcs, fetch_fn=lambda u, t: fake[u], timeout=1)
    good = rows[0]["verdict"] == UP and rows[1]["verdict"] == DOWN
    ok = ok and good
    print(f"self-test verdicts: {'OK' if good else 'FAIL'} "
          f"({[(r['key'], r['verdict']) for r in rows]})")

    # --- e2e: real HTTP against a localhost server (200 + 500 paths) ---
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # stdlib naming
            if self.path.startswith("/health"):
                self.send_response(200)
            else:
                self.send_response(500)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):  # silence test server
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        local = [
            {"key": "mcp_blue", "render_name": "local-mcp", "family": "mcp",
             "url": f"http://127.0.0.1:{port}/health", "base_url": ""},
            {"key": "brain", "render_name": "local-brain", "family": "brain",
             "url": f"http://127.0.0.1:{port}/broken", "base_url": ""},
        ]
        rows = probe(local, timeout=5)
        good = rows[0]["verdict"] == UP and rows[0]["http"] == 200 \
            and rows[1]["verdict"] == DOWN and rows[1]["http"] == 500
        ok = ok and good
        print(f"self-test localhost e2e: {'OK' if good else 'FAIL'} "
              f"({[(r['key'], r['verdict'], r['http']) for r in rows]})")
    finally:
        server.shutdown()
        server.server_close()

    print("uptime_monitor self-test:", "OK" if ok else "FAIL")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" in argv:
        return _self_test()

    timeout = 15.0
    if "--timeout" in argv:
        timeout = float(argv[argv.index("--timeout") + 1])
    as_json = "--json" in argv

    services = monitored_services(_load_registry())
    rows = probe(services, timeout=timeout)
    down = [r for r in rows if r["verdict"] == DOWN]

    if as_json:
        print(json.dumps({"services": rows,
                          "down": [r["key"] for r in down]}, indent=2))
    else:
        for r in rows:
            extra = f" http={r['http']} {r['detail']}".rstrip() if r["verdict"] == DOWN else ""
            print(f"{r['verdict']:4} {r['key']:14} ({r['family']}) {r['url']}{extra}")
        print(f"uptime: {len(rows) - len(down)}/{len(rows)} UP"
              + (f" — DOWN: {', '.join(r['key'] for r in down)}" if down else ""))
    return 1 if down else 0


if __name__ == "__main__":
    raise SystemExit(main())
