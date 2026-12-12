#!/usr/bin/env python3
"""cloudpool dashboard - a local page that shows the pool state.

Run it:            python cloudpool_dashboard.py
Then open:         http://127.0.0.1:8765

It starts a small server on this PC only (127.0.0.1). It calls
cloudpool.py for the data, so it shows the same numbers as the tool.
No account, no login, no internet.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT / "cloudpool.py"
HOST = "127.0.0.1"
DEFAULT_PORT = 8765
STATS_CACHE_SECONDS = 60

STATS_CACHE: dict = {"when": 0.0, "data": None}


def python_bin() -> str:
    """The console python, so a subprocess does not need a window."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        plain = exe.with_name("python.exe")
        if plain.is_file():
            return str(plain)
    return str(exe)


def run_cloudpool(args: list[str], timeout: float = 180) -> subprocess.CompletedProcess:
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    return subprocess.run(
        [python_bin(), str(SCRIPT), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, cwd=str(ROOT), creationflags=flags,
    )


def read_state() -> dict:
    home = os.environ.get("CLOUDPOOL_HOME")
    folder = Path(home) if home else Path.home() / ".cloudpool"
    try:
        return json.loads((folder / "state.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"members": [], "local": None}


def tool_version() -> str:
    try:
        return run_cloudpool(["--version"], timeout=30).stdout.strip() or "cloudpool"
    except (OSError, subprocess.SubprocessError):
        return "cloudpool"


def doctor_lines() -> list[str]:
    try:
        text = run_cloudpool(["doctor"], timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return ["doctor did not run"]
    return [line.strip() for line in text.splitlines() if line.strip()]


def members_json() -> list[dict]:
    try:
        proc = run_cloudpool(["members", "--json"], timeout=60)
        return json.loads(proc.stdout or "[]")
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return []


def stats(refresh: bool = False) -> dict:
    age = time.time() - STATS_CACHE["when"]
    if not refresh and STATS_CACHE["data"] is not None and age < STATS_CACHE_SECONDS:
        return STATS_CACHE["data"]
    try:
        proc = run_cloudpool(["stats", "--json"], timeout=180)
        data = json.loads(proc.stdout or "{}")
        if proc.returncode != 0:
            data = {"error": (proc.stdout or proc.stderr).strip()}
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        data = {"error": f"stats did not run: {exc}"}
    STATS_CACHE.update(when=time.time(), data=data)
    return data


def status() -> dict:
    state = read_state()
    saved = (state.get("pools") or {}).get("default") or {}
    return {
        "version": tool_version(),
        "members": members_json(),
        "local": state.get("local"),
        "pool": {
            "remote": saved.get("remote") or "cloudpool",
            "policy": saved.get("policy") or "epmfs",
            "members": saved.get("members") or state.get("members") or [],
            "built": bool(saved),
        },
        "checks": doctor_lines(),
    }


def run_action(name: str) -> dict:
    commands = {
        "pool": (["pool"], 240),
        "verify": (["verify"], 600),
        "stats": (["stats"], 300),
    }
    if name not in commands:
        return {"ok": False, "code": 2, "output": f"unknown action: {name}"}
    args, timeout = commands[name]
    try:
        proc = run_cloudpool(args, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "code": 2, "output": f"{name} did not run: {exc}"}
    output = ((proc.stdout or "") + (proc.stderr or "")).strip()
    if name == "stats":
        STATS_CACHE.update(when=0.0, data=None)
    return {"ok": proc.returncode == 0, "code": proc.returncode, "output": output}


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CloudPool</title>
<style>
  :root {
    --ink: #1c2333; --soft: #5b6478; --line: #e3e7ef; --bg: #f5f6fa;
    --card: #ffffff; --accent: #4f5bd5; --accent-soft: #eceefe;
    --good: #1f8a5f; --warn: #b26a00;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: var(--bg); color: var(--ink);
    font: 15px/1.45 "Segoe UI", system-ui, -apple-system, sans-serif;
  }
  .wrap { max-width: 960px; margin: 0 auto; padding: 28px 20px 48px; }
  header { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; }
  h1 { font-size: 24px; margin: 0; letter-spacing: -0.2px; }
  .version { color: var(--soft); font-size: 13px; }
  .sub { color: var(--soft); margin: 6px 0 24px; font-size: 14px; }
  .grid { display: grid; gap: 14px; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); }
  .card {
    background: var(--card); border: 1px solid var(--line); border-radius: 12px;
    padding: 16px 18px;
  }
  .label { font-size: 12px; text-transform: uppercase; letter-spacing: .06em; color: var(--soft); }
  .big { font-size: 26px; font-weight: 600; margin-top: 4px; }
  .hint { color: var(--soft); font-size: 13px; margin-top: 2px; }
  .dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 6px; }
  .dot.on { background: var(--good); } .dot.off { background: #c9cedb; }
  section { margin-top: 26px; }
  h2 { font-size: 15px; margin: 0 0 10px; }
  table { width: 100%; border-collapse: collapse; }
  th, td { text-align: left; padding: 10px 8px; border-bottom: 1px solid var(--line); font-size: 14px; }
  th { color: var(--soft); font-weight: 600; font-size: 12px; text-transform: uppercase; letter-spacing: .05em; }
  tr:last-child td { border-bottom: 0; }
  .right { text-align: right; }
  .bar { height: 6px; background: #edf0f6; border-radius: 4px; overflow: hidden; margin-top: 6px; }
  .bar > span { display: block; height: 100%; background: var(--accent); }
  .pill { font-size: 12px; padding: 2px 8px; border-radius: 999px; background: var(--accent-soft); color: var(--accent); }
  .pill.off { background: #f1f2f6; color: var(--soft); }
  .actions { display: flex; gap: 10px; flex-wrap: wrap; }
  button {
    font: inherit; border: 1px solid var(--line); background: #fff; color: var(--ink);
    padding: 9px 16px; border-radius: 9px; cursor: pointer;
  }
  button:hover { border-color: #c6cbe0; }
  button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  button:disabled { opacity: .55; cursor: progress; }
  pre {
    background: #101527; color: #d7dcef; border-radius: 12px; padding: 14px 16px;
    font: 12.5px/1.5 "Cascadia Mono", Consolas, monospace; min-height: 90px;
    max-height: 300px; overflow: auto; white-space: pre-wrap; margin: 12px 0 0;
  }
  .checks { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 10px; }
  .check { font-size: 12.5px; color: var(--soft); background: #fff; border: 1px solid var(--line); border-radius: 999px; padding: 4px 10px; }
  .empty { color: var(--soft); font-size: 14px; }
  code { background: #eef0f7; padding: 1px 6px; border-radius: 5px; font-size: 13px; }
  footer { color: var(--soft); font-size: 12.5px; margin-top: 30px; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>CloudPool</h1>
    <span class="version" id="version"></span>
  </header>
  <p class="sub">One drive built from the cloud accounts you own. This page runs on your PC.</p>

  <div class="grid">
    <div class="card">
      <div class="label">Free in the pool</div>
      <div class="big" id="free">-</div>
      <div class="hint" id="measured">not measured yet</div>
    </div>
    <div class="card">
      <div class="label">Pool drive</div>
      <div class="big" id="poolname">-</div>
      <div class="hint" id="pooldetail"></div>
    </div>
    <div class="card">
      <div class="label">Members</div>
      <div class="big" id="membercount">-</div>
      <div class="hint" id="policy"></div>
    </div>
  </div>

  <div class="checks" id="checks"></div>

  <section>
    <h2>Members</h2>
    <div class="card" style="padding: 6px 18px;">
      <table>
        <thead>
          <tr><th>Member</th><th>Remote</th><th class="right">Free</th><th class="right">Used</th><th>State</th></tr>
        </thead>
        <tbody id="members"></tbody>
      </table>
      <p class="empty" id="emptymembers" hidden>
        No members yet. In a terminal run <code>python cloudpool.py add mega</code> or
        <code>python cloudpool.py local C:/CloudPoolDisk</code>.
      </p>
    </div>
  </section>

  <section>
    <h2>Actions</h2>
    <div class="actions">
      <button class="primary" onclick="act('pool')">Rebuild pool</button>
      <button onclick="act('verify')">Check copies</button>
      <button onclick="act('stats')">Measure free space</button>
      <button onclick="refresh()">Refresh page</button>
    </div>
    <pre id="output">Ready. Pick an action above.</pre>
  </section>

  <footer>Local only: the page listens on 127.0.0.1 and does not send data to the internet.</footer>
</div>
<script>
function size(bytes) {
  if (bytes === null || bytes === undefined) return "-";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let value = Number(bytes), index = 0;
  while (value >= 1000 && index < units.length - 1) { value /= 1000; index += 1; }
  return (index === 0 ? value : value.toFixed(1)) + " " + units[index];
}

async function get(path) {
  const response = await fetch(path, { cache: "no-store" });
  return await response.json();
}

function badge(ready) {
  return ready
    ? '<span class="pill">ready</span>'
    : '<span class="pill off">not set</span>';
}

async function refresh() {
  document.getElementById("output").textContent = "Reading state...";
  try {
    const info = await get("/api/status");
    document.getElementById("version").textContent = info.version;
    const pool = info.pool;
    document.getElementById("poolname").textContent = pool.remote + ":";
    document.getElementById("pooldetail").textContent =
      pool.built ? "built, policy " + pool.policy : "not built yet";
    document.getElementById("policy").textContent = "policy: " + pool.policy;
    document.getElementById("membercount").textContent = info.members.length;

    const checks = document.getElementById("checks");
    checks.innerHTML = info.checks.map(line => '<span class="check">' + line + "</span>").join("");

    const members = info.members;
    document.getElementById("emptymembers").hidden = members.length > 0;
    let stats = {};
    try { stats = await get("/api/stats"); } catch (error) { stats = { error: String(error) }; }
    const rows = (stats.members || []);
    const byName = {};
    for (const row of rows) byName[row.member] = row;

    const body = document.getElementById("members");
    body.innerHTML = members.map(member => {
      const name = member.member;
      const row = byName[name] || {};
      const used = row.used || 0, total = row.total || 0;
      const percent = total ? Math.min(100, (used / total) * 100) : 0;
      const remote = member.remote || member.path || "";
      return "<tr><td><strong>" + name + "</strong></td><td>" + remote + "</td>" +
        '<td class="right">' + size(row.free) + "</td>" +
        '<td class="right">' + size(row.used) +
        '<div class="bar"><span style="width:' + percent.toFixed(1) + '%"></span></div></td>' +
        "<td>" + badge(member.ready) + "</td></tr>";
    }).join("");

    document.getElementById("free").textContent = stats.pooled ? size(stats.pooled.free) : "-";
    document.getElementById("measured").textContent =
      stats.error ? stats.error
      : "measured on " + (stats.measured || 0) + " member(s)";
    document.getElementById("output").textContent = "Ready. Pick an action above.";
  } catch (error) {
    document.getElementById("output").textContent = "Cannot reach the dashboard server. " + error;
  }
}

async function act(name) {
  const out = document.getElementById("output");
  const buttons = document.querySelectorAll("button");
  buttons.forEach(button => button.disabled = true);
  out.textContent = "Running " + name + "...";
  try {
    const response = await fetch("/api/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: name })
    });
    const result = await response.json();
    out.textContent = (result.ok ? "$ done\\n" : "$ exit " + result.code + "\\n") + (result.output || "no output");
    await refresh();
    out.textContent = (result.ok ? "$ done\\n" : "$ exit " + result.code + "\\n") + (result.output || "no output");
  } catch (error) {
    out.textContent = "The action failed: " + error;
  } finally {
    buttons.forEach(button => button.disabled = false);
  }
}

refresh();
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "CloudPoolDashboard"

    def log_message(self, fmt: str, *args) -> None:
        if os.environ.get("CLOUDPOOL_DASHBOARD_VERBOSE"):
            super().log_message(fmt, *args)

    def send_json(self, data: dict, code: int = 200) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            body = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path == "/api/status":
            self.send_json(status())
        elif path == "/api/stats":
            self.send_json(stats())
        else:
            self.send_json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        if self.path.split("?")[0] != "/api/action":
            self.send_json({"error": "not found"}, 404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self.send_json({"ok": False, "code": 2, "output": "bad request"}, 400)
            return
        self.send_json(run_action(str(payload.get("action") or "")))


def main() -> int:
    parser = argparse.ArgumentParser(description="Local dashboard for cloudpool.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-open", action="store_true", help="do not open the browser")
    args = parser.parse_args()

    if not SCRIPT.is_file():
        print(f"error: {SCRIPT.name} is not next to this file.", file=sys.stderr)
        return 2
    port = args.port
    server = None
    for attempt in range(10):
        try:
            server = ThreadingHTTPServer((HOST, port + attempt), Handler)
            port = port + attempt
            break
        except OSError:
            continue
    if server is None:
        print("error: no free port near", args.port, file=sys.stderr)
        return 1
    url = f"http://{HOST}:{port}/"
    print(f"CloudPool dashboard: {url}")
    print("Close this window to stop it.")
    if not args.no_open:
        threading.Timer(0.6, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
