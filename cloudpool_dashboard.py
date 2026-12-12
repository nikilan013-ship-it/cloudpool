#!/usr/bin/env python3
"""cloudpool dashboard - a local page that shows the pool state.

Run it:            python cloudpool_dashboard.py
Then open:         http://127.0.0.1:8765

It starts a small server on this PC only (127.0.0.1). It calls
cloudpool.py for the data, so it shows the same numbers as the tool.
No account, no login, no internet.

The page also keeps a small history in ~/.cloudpool/dashboard.json:
free space samples and the result of each copy check.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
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
SAMPLE_GAP_SECONDS = 120
MAX_SAMPLES = 240
MAX_CHECKS = 30

STATS_CACHE: dict = {"when": 0.0, "data": None}
FILES_CACHE_SECONDS = 30
MAX_FILES = 5000
FILES_CACHE: dict = {"when": 0.0, "data": None}


def state_dir() -> Path:
    home = os.environ.get("CLOUDPOOL_HOME")
    return Path(home) if home else Path.home() / ".cloudpool"


def history_path() -> Path:
    return state_dir() / "dashboard.json"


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
    try:
        return json.loads((state_dir() / "state.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"members": [], "local": None}


def load_history() -> dict:
    try:
        data = json.loads(history_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    data.setdefault("samples", [])
    data.setdefault("checks", [])
    return data


def save_history(data: dict) -> None:
    try:
        history_path().parent.mkdir(parents=True, exist_ok=True)
        history_path().write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"warning: cannot save history: {exc}", file=sys.stderr)


def now_stamp() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%dT%H:%M")


def add_sample(data: dict) -> None:
    if "error" in data or not data.get("pooled"):
        return
    history = load_history()
    samples = history["samples"]
    if samples and time.time() - samples[-1].get("epoch", 0) < SAMPLE_GAP_SECONDS:
        return
    history["samples"] = samples[-(MAX_SAMPLES - 1):] + [{
        "when": now_stamp(),
        "epoch": time.time(),
        "free": data["pooled"].get("free"),
        "used": data["pooled"].get("used"),
    }]
    save_history(history)


def record_check(result: dict, output: str) -> None:
    history = load_history()
    differ = re.search(r"(\d+) of them differ", output)
    if differ:
        summary = f"{differ.group(1)} file(s) differ"
    elif "All shared files match" in output:
        summary = "no differences"
    elif result.get("ok"):
        summary = "finished"
    else:
        summary = "check failed"
    history["checks"] = history["checks"][-(MAX_CHECKS - 1):] + [{
        "when": now_stamp(),
        "ok": result.get("ok", False),
        "code": result.get("code"),
        "summary": summary,
    }]
    save_history(history)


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


def providers_json() -> list[dict]:
    try:
        proc = run_cloudpool(["providers", "list", "--alive", "--json"], timeout=60)
        data = json.loads(proc.stdout or "{}")
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return []
    rows = []
    for pid, entry in data.items():
        if not isinstance(entry, dict):
            continue
        rows.append({
            "id": pid,
            "name": entry.get("display_name") or pid,
            "free_gb": entry.get("free_gb"),
            "rclone_type": entry.get("rclone_type"),
        })
    rows.sort(key=lambda row: (-(row.get("free_gb") or 0), row["id"]))
    return rows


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
    add_sample(data)
    return data


def member_info(name: str) -> dict | None:
    for row in members_json():
        if row.get("member") == name:
            return row
    return None


def file_target(action: str, member: str, path: str) -> tuple[str, str, str]:
    info = member_info(member)
    if info is None:
        return "", "", "unknown member"
    if not info.get("ready"):
        return "", "", "member not signed in"
    rel = str(path or "").replace("\\", "/").strip("/")
    if not rel or ".." in rel.split("/"):
        return "", "", "bad file path"
    local_path = str(info.get("path") or "")
    if local_path and (member == "(local)" or Path(local_path).is_absolute()):
        root = Path(local_path).resolve()
        target = (root / rel).resolve()
        if target != root and root not in target.parents:
            return "", "", "file is outside the folder"
        return str(target), str(root), ""
    remote = str(info.get("remote") or "")
    if not remote:
        return "", "", "member has no remote"
    return remote + rel, "", ""


def path_guard(member: str, path: str) -> str:
    _, _, err = file_target("", member, path)
    return err


def delete_file(member: str, path: str) -> dict:
    target, root, err = file_target("delete", member, path)
    if err:
        return {"ok": False, "output": err}
    if root:
        try:
            item = Path(target)
            if not item.is_file():
                return {"ok": False, "output": "file not found"}
            item.unlink()
        except OSError as exc:
            return {"ok": False, "output": f"could not delete: {exc}"}
    else:
        try:
            proc = run_rclone(["deletefile", target], timeout=180)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "output": f"delete did not run: {exc}"}
        if proc.returncode != 0:
            out = ((proc.stdout or "") + (proc.stderr or "")).strip()
            return {"ok": False, "output": out or "delete failed"}
    FILES_CACHE.update(when=0.0, data=None)
    return {"ok": True, "output": f"Deleted {path} from {member}."}


def read_file_bytes(member: str, path: str):
    target, root, err = file_target("download", member, path)
    if err:
        return b"", None, err
    if root:
        try:
            item = Path(target)
            if not item.is_file():
                return b"", None, "file not found"
            return item.read_bytes(), item.name, ""
        except OSError as exc:
            return b"", None, f"could not read: {exc}"
    try:
        proc = subprocess.run(
            [rclone_bin(), "cat", target], capture_output=True, timeout=180,
            stdin=subprocess.DEVNULL, creationflags=0x08000000 if os.name == "nt" else 0,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return b"", None, f"download did not run: {exc}"
    if proc.returncode != 0:
        msg = (proc.stderr or b"").decode("utf-8", "replace").strip()
        return b"", None, msg or "download failed"
    rel = str(path or "").replace("\\", "/").strip("/")
    return proc.stdout or b"", rel.rsplit("/", 1)[-1] or rel, ""


def files_data(force: bool = False) -> dict:
    age = time.time() - FILES_CACHE["when"]
    if not force and FILES_CACHE["data"] is not None and age < FILES_CACHE_SECONDS:
        return FILES_CACHE["data"]
    rows: list[dict] = []
    errors: list[str] = []
    truncated = False
    for member in members_json():
        name = str(member.get("member") or "")
        remote = str(member.get("remote") or "")
        path = str(member.get("path") or "")
        if not member.get("ready"):
            errors.append(f"{name}: not signed in")
            continue
        if path and (name == "(local)" or Path(path).is_absolute()):
            base = Path(path)
            if not base.is_dir():
                errors.append(f"{name}: folder not found")
                continue
            for item in sorted(base.rglob("*")):
                if not item.is_file():
                    continue
                if len(rows) >= MAX_FILES:
                    truncated = True
                    break
                try:
                    info = item.stat()
                except OSError:
                    continue
                rel = item.relative_to(base).as_posix()
                rows.append({
                    "path": rel,
                    "name": item.name,
                    "size": info.st_size,
                    "member": name,
                    "location": str(item),
                    "modtime": datetime.datetime.fromtimestamp(info.st_mtime).strftime("%Y-%m-%d %H:%M"),
                })
            continue
        if not remote:
            errors.append(f"{name}: no remote")
            continue
        try:
            proc = run_rclone(["lsjson", remote, "--recursive"], timeout=180)
            entries = json.loads(proc.stdout or "[]") if proc.returncode == 0 else []
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            errors.append(f"{name}: could not list files ({exc})")
            continue
        if proc.returncode != 0:
            errors.append(f"{name}: could not list files")
            continue
        for entry in entries:
            if entry.get("IsDir"):
                continue
            if len(rows) >= MAX_FILES:
                truncated = True
                break
            rel = str(entry.get("Path") or "")
            rows.append({
                "path": rel,
                "name": rel.rsplit("/", 1)[-1],
                "size": entry.get("Size") or 0,
                "member": name,
                "location": remote + rel,
                "modtime": str(entry.get("ModTime") or "")[:16].replace("T", " "),
            })
    rows.sort(key=lambda row: row["path"].lower())
    data = {
        "files": rows,
        "count": len(rows),
        "errors": errors,
        "truncated": truncated,
        "scanned": now_stamp(),
    }
    FILES_CACHE.update(when=time.time(), data=data)
    return data


def status() -> dict:
    state = read_state()
    saved = (state.get("pools") or {}).get("default") or {}
    members = members_json()
    known = {row.get("member") for row in members}
    choices = [row for row in providers_json() if row["id"] not in known]
    history = load_history()
    return {
        "version": tool_version(),
        "members": members,
        "local": state.get("local"),
        "pool": {
            "remote": saved.get("remote") or "cloudpool",
            "policy": saved.get("policy") or "epmfs",
            "members": saved.get("members") or state.get("members") or [],
            "built": bool(saved),
        },
        "checks": doctor_lines(),
        "providers": choices,
        "last_check": (history["checks"] or [None])[-1],
    }


def run_action(name: str, provider: str = "") -> dict:
    commands = {
        "pool": (["pool"], 240),
        "verify": (["verify"], 600),
        "stats": (["stats"], 300),
    }
    if name == "add":
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", provider or ""):
            return {"ok": False, "code": 2, "output": "Pick a provider from the list."}
        entry = next((row for row in providers_json() if row["id"] == provider), None)
        if entry is None:
            return {"ok": False, "code": 2, "output": f"unknown provider: {provider}"}
        try:
            proc = run_cloudpool(["add", provider], timeout=120)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "code": 2, "output": f"add did not run: {exc}"}
        output = ((proc.stdout or "") + (proc.stderr or "")).strip()
        hint = ""
        if proc.returncode == 0:
            hint = (f'Sign in once in a terminal: rclone config create {provider} '
                    f'{entry.get("rclone_type") or provider}')
        return {"ok": proc.returncode == 0, "code": proc.returncode,
                "output": output, "hint": hint}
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
    result = {"ok": proc.returncode == 0, "code": proc.returncode, "output": output}
    if name == "verify":
        record_check(result, output)
    return result


# --- sign in without a terminal -------------------------------------------
# Paste mode: providers that take a user name and a password.
LOGIN_FIELDS = {
    "mega": [("user", "Mega email"), ("pass", "Mega password")],
    "webdav": [("url", "WebDAV URL"), ("user", "User name"), ("pass", "Password")],
}

JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
TOKEN_RE = re.compile(
    r"Paste the following into your remote machine --->\s*(\{.*?\})\s*<---End paste", re.S)


def rclone_bin() -> str:
    return shutil.which("rclone") or str(Path.home() / "bin" / "rclone.exe")


def run_rclone(args: list[str], timeout: float = 120) -> subprocess.CompletedProcess:
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    return subprocess.run(
        [rclone_bin(), *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout, creationflags=flags,
        stdin=subprocess.DEVNULL,
    )


def provider_row(pid: str) -> dict | None:
    return next((row for row in providers_json() if row["id"] == pid), None)


def remember_member(name: str) -> None:
    try:
        run_cloudpool(["add", name], timeout=60)
    except (OSError, subprocess.SubprocessError):
        pass


def test_remote(name: str) -> dict:
    try:
        proc = run_rclone(["lsd", f"{name}:", "--max-depth", "1"], timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "output": f"the test did not run: {exc}"}
    out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    return {"ok": proc.returncode == 0, "output": out}


def public_job(job: dict | None) -> dict | None:
    if not job:
        return None
    return {"state": job.get("state"), "log": job.get("log"), "when": job.get("when")}


def sign_in_with_fields(pid: str, fields: dict) -> dict:
    row = provider_row(pid)
    if row is None:
        return {"ok": False, "output": "Unknown provider. Press Refresh page and try again."}
    wanted = LOGIN_FIELDS.get(row.get("rclone_type") or "")
    if not wanted:
        return {"ok": False, "output": "This provider needs the browser sign-in."}
    pairs: list[str] = []
    missing: list[str] = []
    for key, label in wanted:
        value = str(fields.get(key) or "").strip()
        if not value:
            missing.append(label)
        pairs += [key, value]
    if missing:
        return {"ok": False, "output": "Fill in: " + ", ".join(missing)}
    try:
        proc = run_rclone(["config", "create", pid, row["rclone_type"], *pairs,
                           "--obscure", "--non-interactive"])
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "output": f"rclone did not run: {exc}"}
    out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    if proc.returncode != 0:
        return {"ok": False, "output": "rclone could not save the login:\n" + (out or "no output")}
    remember_member(pid)
    test = test_remote(pid)
    if test["ok"]:
        return {"ok": True, "output": f"Signed in '{pid}'. The login works.\n\n"
                + (test["output"] or "The account is empty.")}
    return {"ok": False, "output": f"Saved the login for '{pid}', but the test failed:\n"
            + test["output"]}


def start_browser_sign_in(pid: str) -> dict:
    row = provider_row(pid)
    if row is None:
        return {"ok": False, "output": "Unknown provider. Press Refresh page and try again."}
    if not row.get("rclone_type"):
        return {"ok": False, "output": "This provider has no rclone backend."}
    with JOBS_LOCK:
        old = JOBS.get(pid) or {}
        proc = old.get("proc")
        if proc is not None and proc.poll() is None:
            proc.kill()
        job = {"state": "running", "log": "opening the sign-in page...", "when": now_stamp()}
        JOBS[pid] = job
    threading.Thread(target=run_authorize, args=(pid, row["rclone_type"], job),
                     daemon=True).start()
    return {"ok": True, "job": public_job(job)}


def run_authorize(pid: str, rtype: str, job: dict) -> None:
    flags = 0x08000000 if os.name == "nt" else 0
    try:
        proc = subprocess.Popen(
            [rclone_bin(), "authorize", rtype], stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
            creationflags=flags,
        )
    except OSError as exc:
        job.update(state="error", log=f"rclone authorize did not start: {exc}")
        return
    job["proc"] = proc
    text = ""
    assert proc.stdout is not None
    for line in proc.stdout:
        text += line
        clean = line.strip()
        if clean and not clean.startswith("{") and "<---" not in clean:
            job["log"] = clean[-180:]
    proc.wait()
    job.pop("proc", None)
    if proc.returncode != 0:
        job.update(state="error", log="The browser sign-in stopped. Nothing changed.")
        return
    match = TOKEN_RE.search(text)
    if not match:
        job.update(state="error", log="No token came back from the sign-in page.")
        return
    job["log"] = "saving the login..."
    try:
        created = run_rclone(["config", "create", pid, rtype, "token", match.group(1),
                              "--non-interactive"])
    except (OSError, subprocess.SubprocessError) as exc:
        job.update(state="error", log=f"rclone did not run: {exc}")
        return
    if created.returncode != 0:
        out = ((created.stdout or "") + (created.stderr or "")).strip()
        job.update(state="error", log="Could not save the login: " + (out or "no output"))
        return
    remember_member(pid)
    test = test_remote(pid)
    if test["ok"]:
        job.update(state="done", ok=True,
                   log=f"Signed in '{pid}'. The login works.")
    else:
        job.update(state="done", ok=False,
                   log=f"Saved the login for '{pid}', but the test failed: "
                       + (test["output"] or "no output"))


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
    --good: #1f8a5f; --warn: #b26a00; --bad: #b42318;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; background: var(--bg); color: var(--ink);
    font: 15px/1.45 "Segoe UI", system-ui, -apple-system, sans-serif;
  }
  .wrap { max-width: 960px; margin: 0 auto; padding: 28px 20px 48px; }
  h1 { font-size: 24px; margin: 0; letter-spacing: -0.2px; }
  .version { color: var(--soft); font-size: 13px; }
  .sub { color: var(--soft); margin: 6px 0 24px; font-size: 14px; }
  .grid { display: grid; gap: 14px; grid-template-columns: repeat(auto-fit, minmax(185px, 1fr)); }
  .card {
    background: var(--card); border: 1px solid var(--line); border-radius: 12px;
    padding: 16px 18px;
  }
  .label { font-size: 12px; text-transform: uppercase; letter-spacing: .06em; color: var(--soft); }
  .big { font-size: 24px; font-weight: 600; margin-top: 4px; }
  .hint { color: var(--soft); font-size: 13px; margin-top: 2px; }
  .pill { font-size: 12px; padding: 2px 8px; border-radius: 999px; background: var(--accent-soft); color: var(--accent); }
  .pill.off { background: #f1f2f6; color: var(--soft); }
  .pill.bad { background: #fdecec; color: var(--bad); }
  section { margin-top: 26px; }
  h2 { font-size: 15px; margin: 0 0 10px; }
  table { width: 100%; border-collapse: collapse; }
  th, td { text-align: left; padding: 10px 8px; border-bottom: 1px solid var(--line); font-size: 14px; }
  th { color: var(--soft); font-weight: 600; font-size: 12px; text-transform: uppercase; letter-spacing: .05em; }
  tr:last-child td { border-bottom: 0; }
  .right { text-align: right; }
  .bar { height: 6px; background: #edf0f6; border-radius: 4px; overflow: hidden; margin-top: 6px; }
  .bar > span { display: block; height: 100%; background: var(--accent); }
  .actions { display: flex; gap: 10px; flex-wrap: wrap; }
  button, select {
    font: inherit; border: 1px solid var(--line); background: #fff; color: var(--ink);
    padding: 9px 16px; border-radius: 9px; cursor: pointer;
  }
  button:hover { border-color: #c6cbe0; }
  button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  button:disabled { opacity: .55; cursor: progress; }
  input {
    width: 100%; font: inherit; border: 1px solid var(--line); background: #fff;
    color: var(--ink); padding: 9px 12px; border-radius: 9px;
  }
  input:focus { outline: 2px solid var(--accent-soft); border-color: var(--accent); }
  pre {
    background: #101527; color: #d7dcef; border-radius: 12px; padding: 14px 16px;
    font: 12.5px/1.5 "Cascadia Mono", Consolas, monospace; min-height: 90px;
    max-height: 300px; overflow: auto; white-space: pre-wrap; margin: 12px 0 0;
  }
  .checks { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 10px; }
  .check { font-size: 12.5px; color: var(--soft); background: #fff; border: 1px solid var(--line); border-radius: 999px; padding: 4px 10px; }
  .empty { color: var(--soft); font-size: 14px; }
  code { background: #eef0f7; padding: 1px 6px; border-radius: 5px; font-size: 13px; }
  .connect { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
  .connect select { min-width: 230px; }
  #chart { width: 100%; height: 150px; display: block; margin-top: 8px; }
  .legend { display: flex; gap: 16px; color: var(--soft); font-size: 12.5px; margin-top: 6px; }
  details.tutorial { background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: 14px 18px; margin-bottom: 6px; }
  details.tutorial summary { cursor: pointer; font-weight: 600; }
  details.tutorial summary::marker { color: var(--accent); }
  .steps { margin: 12px 0 0; padding-left: 0; list-style: none; }
  .steps li { margin: 0 0 14px; padding-left: 34px; position: relative; }
  .steps li b { display: block; }
  .steps .note { color: var(--soft); font-size: 13.5px; }
  .stepnum { position: absolute; left: 0; top: 0; width: 23px; height: 23px; line-height: 23px;
    text-align: center; border-radius: 50%; background: var(--accent-soft); color: var(--accent);
    font-size: 12px; font-weight: 700; }
  .field { margin-top: 10px; }
  .field .label { margin-bottom: 4px; }
  .note { color: var(--soft); font-size: 13.5px; margin: 8px 0 0; }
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

  <details class="tutorial" open>
    <summary>How to use this page, step by step</summary>
    <ol class="steps">
      <li><span class="stepnum">1</span><b>Add a new account</b>
        <span class="note">Go to <em>Connect an account</em>. Pick a provider you already own.
        Type the email and password, or press <em>Sign in with the browser</em>, and finish on
        the provider page. CloudPool saves the login and tests it for you. You never open a
        terminal. The account also goes into the pool list.</span></li>
      <li><span class="stepnum">2</span><b>Measure the free space</b>
        <span class="note">Press <em>Measure free space</em>. CloudPool asks every member for
        its real free space. The first card then shows a true number, not a guess.</span></li>
      <li><span class="stepnum">3</span><b>Connect the members into one pool</b>
        <span class="note">Press <em>Rebuild pool</em>. CloudPool writes the union remote
        <code>cloudpool:</code> and puts every ready member inside it.
        The Members table and the pool card show the result.</span></li>
      <li><span class="stepnum">4</span><b>Verify the copies</b>
        <span class="note">Press <em>Check copies</em>. CloudPool compares the same file on
        every member and reports differences. The last-check card keeps the result.
        Run it after a big upload, or once a week.</span></li>
      <li><span class="stepnum">5</span><b>Edit the pool</b>
        <span class="note">Drop a member: <code>python cloudpool.py remove NAME</code>.
        Add a folder on this PC: <code>python cloudpool.py local "C:\\Folder"</code>.
        Change where new files go: <code>python cloudpool.py config set policy lus</code>
        (see <code>python cloudpool.py policies</code> for all names).
        Press <em>Rebuild pool</em> after any change.</span></li>
      <li><span class="stepnum">6</span><b>Use the drive</b>
        <span class="note">Mount it: <code>python cloudpool.py mount --target X:</code>.
        Then copy files to <code>X:</code> like a normal disk.
        Check the setup any time with <code>python cloudpool.py doctor</code>.</span></li>
    </ol>
  </details>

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
    <div class="card">
      <div class="label">Last copy check</div>
      <div class="big" id="lastcheck">-</div>
      <div class="hint" id="lastcheckwhen">no check yet</div>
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
        No members yet. Use the Connect box below, or run <code>python cloudpool.py add mega</code>.
      </p>
    </div>
  </section>

  <section>
    <h2>Free space over time</h2>
    <div class="card">
      <svg id="chart" viewBox="0 0 600 150" preserveAspectRatio="none" role="img" aria-label="Free space history"></svg>
      <div class="legend" id="legend">No samples yet.</div>
    </div>
  </section>

  <section>
    <h2>Connect an account</h2>
    <div class="card">
      <div class="field">
        <div class="label">1. Pick a provider you own</div>
        <div class="connect">
          <select id="provider" onchange="renderSignIn()"></select>
          <button class="primary" id="signinbutton" onclick="signIn()">Sign in</button>
          <button onclick="addOnly()">Add without a login</button>
        </div>
        <p class="note" id="provnote"></p>
      </div>
      <div id="signinfields"></div>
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
    <p class="note">
      <strong>Measure free space</strong> asks every member for its free space.<br>
      <strong>Rebuild pool</strong> joins the ready members into the pool. Run it after you
      add, remove or edit a member.<br>
      <strong>Check copies</strong> compares the same file on every member.<br>
      <strong>Refresh page</strong> reads the state again. It sends nothing.
    </p>
    <pre id="output">Ready. Pick an action above.</pre>
  </section>

  <section>
    <h2 id="filescount">Files</h2>
    <div class="field">
      <input id="filesearch" type="text" placeholder="Search a file name, a folder, or a member" oninput="renderFiles()">
      <div class="connect" style="margin-top:10px;">
        <select id="filemember" onchange="renderFiles()"></select>
        <button onclick="loadFiles(true)">Scan files again</button>
      </div>
      <p class="note" id="filesnote"></p>
    </div>
    <div class="card" style="padding: 6px 18px; margin-top:12px;">
      <table>
        <thead>
          <tr><th>File</th><th>Location</th><th class="right">Size</th><th>Changed</th><th>Member</th><th>Actions</th></tr>
        </thead>
        <tbody id="files"></tbody>
      </table>
      <p class="empty" id="emptyfiles" hidden>No files yet. Scan files again after you upload a file.</p>
    </div>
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
  return ready ? '<span class="pill">ready</span>' : '<span class="pill off">not set</span>';
}

function drawChart(samples) {
  const chart = document.getElementById("chart");
  const legend = document.getElementById("legend");
  chart.innerHTML = "";
  if (!samples || samples.length < 2) {
    chart.style.height = "0";
    legend.textContent = samples && samples.length
      ? "One sample so far. Measure free space again later to draw the line."
      : "No samples yet. Run Measure free space to start the history.";
    return;
  }
  chart.style.height = "150px";
  const values = samples.map(s => Number(s.free || 0));
  const low = Math.min(...values), high = Math.max(...values);
  const span = Math.max(high - low, 1);
  const points = values.map((value, index) => {
    const x = (index / (values.length - 1)) * 600;
    const y = 140 - ((value - low) / span) * 120;
    return x.toFixed(1) + "," + y.toFixed(1);
  });
  chart.innerHTML =
    '<polyline fill="none" stroke="#4f5bd5" stroke-width="2.5" points="' + points.join(" ") + '"/>' +
    '<polyline fill="none" stroke="#4f5bd5" stroke-opacity="0.12" stroke-width="10" points="' + points.join(" ") + '"/>';
  legend.textContent = samples.length + " samples, " + samples[0].when.replace("T", " ") +
    " to " + samples[samples.length - 1].when.replace("T", " ") +
    ". Range " + size(low) + " to " + size(high) + " free.";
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

    const last = info.last_check;
    document.getElementById("lastcheck").textContent = last
      ? (last.summary === "no differences" ? "Clean" : last.summary)
      : "-";
    document.getElementById("lastcheckwhen").textContent = last
      ? last.when.replace("T", " ") : "no check yet";

    const checks = document.getElementById("checks");
    checks.innerHTML = info.checks.map(line => '<span class="check">' + line + "</span>").join("");

    const select = document.getElementById("provider");
    const current = info.providers || [];
    if (!current.length) {
      select.innerHTML = '<option value="">Every provider is already in the pool</option>';
    } else {
      select.innerHTML = current.map(row =>
        '<option value="' + row.id + '">' + row.name +
        (row.free_gb ? " - " + row.free_gb + " GB free" : "") + "</option>").join("");
    }
    PROVIDERS = {};
    for (const row of current) PROVIDERS[row.id] = row;
    renderSignIn();

    const members = info.members;
    document.getElementById("emptymembers").hidden = members.length > 0;
    let stats = {};
    try { stats = await get("/api/stats"); } catch (error) { stats = { error: String(error) }; }
    const byName = {};
    for (const row of (stats.members || [])) byName[row.member] = row;

    document.getElementById("members").innerHTML = members.map(member => {
      const row = byName[member.member] || {};
      const used = row.used || 0, total = row.total || 0;
      const percent = total ? Math.min(100, (used / total) * 100) : 0;
      const remote = member.remote || member.path || "";
      return "<tr><td><strong>" + member.member + "</strong></td><td>" + remote + "</td>" +
        '<td class="right">' + size(row.free) + "</td>" +
        '<td class="right">' + size(row.used) +
        '<div class="bar"><span style="width:' + percent.toFixed(1) + '%"></span></div></td>' +
        "<td>" + badge(member.ready) + "</td></tr>";
    }).join("");

    document.getElementById("free").textContent = stats.pooled ? size(stats.pooled.free) : "-";
    document.getElementById("measured").textContent =
      stats.error ? stats.error : "measured on " + (stats.measured || 0) + " member(s)";

    const history = await get("/api/history");
    drawChart(history.samples || []);
    document.getElementById("output").textContent = "Ready. Pick an action above.";
  } catch (error) {
    document.getElementById("output").textContent =
      "Cannot reach the dashboard server. " + error;
  }
}

async function post(payload, path) {
  const response = await fetch(path || "/api/action", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  return await response.json();
}

async function act(name) {
  const out = document.getElementById("output");
  const buttons = document.querySelectorAll("button");
  buttons.forEach(button => button.disabled = true);
  out.textContent = "Running " + name + "...";
  try {
    const result = await post({ action: name });
    out.textContent = (result.ok ? "$ done" : "$ exit " + result.code) +
      "\\n" + (result.output || "no output");
    await refresh();
    out.textContent = (result.ok ? "$ done" : "$ exit " + result.code) +
      "\\n" + (result.output || "no output");
  } catch (error) {
    out.textContent = "The action failed: " + error;
  } finally {
    buttons.forEach(button => button.disabled = false);
  }
}

let PROVIDERS = {};
const NL = String.fromCharCode(10);

const LOGIN_FIELDS = {
  mega: [
    {key: "user", label: "Mega email", type: "text"},
    {key: "pass", label: "Mega password", type: "password"}
  ],
  webdav: [
    {key: "url", label: "WebDAV address", type: "text"},
    {key: "user", label: "User name", type: "text"},
    {key: "pass", label: "Password", type: "password"}
  ]
};

function currentProvider() {
  const select = document.getElementById("provider");
  return select && select.value ? PROVIDERS[select.value] : null;
}

function renderSignIn() {
  const box = document.getElementById("signinfields");
  const note = document.getElementById("provnote");
  const button = document.getElementById("signinbutton");
  const row = currentProvider();
  box.innerHTML = "";
  if (!row) {
    note.textContent = "There is no provider left to add.";
    button.hidden = true;
    return;
  }
  button.hidden = false;
  const wanted = LOGIN_FIELDS[row.rclone_type] || null;
  if (wanted) {
    note.textContent = "Type the login for " + row.name +
      " here. CloudPool saves it and tests it. No terminal.";
    button.textContent = "Sign in";
    box.innerHTML = wanted.map(field =>
      '<div class="field"><div class="label">' + field.label + '</div>' +
      '<input id="f-' + field.key + '" type="' + field.type + '" autocomplete="off" ' +
      'spellcheck="false" placeholder="Paste here"></div>').join("");
  } else {
    note.textContent = row.name +
      " asks you to sign in on its own web page. Press the button and finish the sign-in there.";
    button.textContent = "Sign in with the browser";
    box.innerHTML = '<p class="note" id="joblog"></p>';
  }
}

async function signIn() {
  const row = currentProvider();
  if (!row) return;
  const out = document.getElementById("output");
  const buttons = document.querySelectorAll("button");
  buttons.forEach(button => button.disabled = true);
  const wanted = LOGIN_FIELDS[row.rclone_type] || null;
  try {
    if (wanted) {
      const fields = {};
      for (const field of wanted) {
        const input = document.getElementById("f-" + field.key);
        fields[field.key] = input ? input.value : "";
      }
      out.textContent = "Saving the login for " + row.id + "...";
      const result = await post({ provider: row.id, fields: fields }, "/api/signin");
      const text = (result.ok ? "$ signed in" : "$ not signed in") + NL +
        (result.output || "no output");
      if (result.ok) await refresh();
      out.textContent = text;
    } else {
      out.textContent = "Opening the sign-in page for " + row.id + "...";
      const started = await post({ provider: row.id, browser: true });
      if (!started.ok) {
        out.textContent = started.output || "The sign-in did not start.";
        return;
      }
      out.textContent = "Waiting for the browser sign-in..." + NL +
        ((started.job || {}).log || "");
      pollJob(row.id);
    }
  } catch (error) {
    out.textContent = "The sign-in failed: " + error;
  } finally {
    buttons.forEach(button => button.disabled = false);
  }
}

async function pollJob(pid) {
  const out = document.getElementById("output");
  const log = document.getElementById("joblog");
  let job = null;
  try {
    const info = await get("/api/job?provider=" + encodeURIComponent(pid));
    job = info.job;
  } catch (error) {
    out.textContent = "Cannot reach the dashboard server. " + error;
    return;
  }
  if (!job) return;
  if (log) log.textContent = job.log || "";
  if (job.state === "running") {
    out.textContent = "Waiting for the browser sign-in..." + NL + (job.log || "");
    setTimeout(() => pollJob(pid), 1500);
    return;
  }
  const finished = (job.state === "done" ? "$ done" : "$ stopped") + NL + (job.log || "");
  const worked = job.state === "done" && (job.log || "").indexOf("The login works") !== -1;
  if (worked) {
    await refresh();
    renderSignIn();
  }
  out.textContent = finished;
}

async function addOnly() {
  const select = document.getElementById("provider");
  if (!select.value) return;
  const out = document.getElementById("output");
  const buttons = document.querySelectorAll("button");
  buttons.forEach(button => button.disabled = true);
  out.textContent = "Adding " + select.value + "...";
  try {
    const result = await post({ action: "add", provider: select.value });
    const text = (result.ok ? "$ done" : "$ exit " + result.code) + NL +
      (result.output || "no output") +
      (result.hint ? NL + NL + result.hint : "");
    if (result.ok) await refresh();
    out.textContent = text;
  } catch (error) {
    out.textContent = "The action failed: " + error;
  } finally {
    buttons.forEach(button => button.disabled = false);
  }
}

let FILES = [];
let FILES_SCANNED = "";
function esc(text) {
  return String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}
async function renderFiles() {
  const search = (document.getElementById("filesearch").value || "").toLowerCase();
  const only = document.getElementById("filemember").value || "";
  const rows = (FILES || []).filter(row =>
    (!only || row.member === only) &&
    (!search || (row.path + " " + row.location + " " + row.member).toLowerCase().includes(search)));
  document.getElementById("files").innerHTML = rows.slice(0, 500).map(row =>
    "<tr><td><strong>" + esc(row.name) + "</strong><br><span class='empty'>" + esc(row.path) + "</span></td>" +
    "<td>" + esc(row.location) + "</td>" +
    '<td class="right">' + size(row.size) + "</td>" +
    "<td>" + esc(row.modtime || "-") + "</td>" +
    "<td>" + esc(row.member) + "</td>" +
    '<td><button data-member="' + esc(row.member) + '" data-path="' + esc(row.path) + '" class="dlbtn">Download</button> ' +
    '<button data-member="' + esc(row.member) + '" data-path="' + esc(row.path) + '" class="delbtn">Delete</button></td></tr>').join("");
  document.querySelectorAll(".dlbtn").forEach(function(b) { b.onclick = function() { downloadFile(b.getAttribute("data-member"), b.getAttribute("data-path")); }; });
  document.querySelectorAll(".delbtn").forEach(function(b) { b.onclick = function() { deleteFile(b.getAttribute("data-member"), b.getAttribute("data-path")); }; });
  document.getElementById("emptyfiles").hidden = rows.length > 0;
  document.getElementById("filescount").textContent = "Files (" + rows.length + ")";
  const note = document.getElementById("filesnote");
  const extra = rows.length > 500 ? " The list stops at 500. Use the search box." : "";
  note.textContent = FILES_SCANNED ? ("Last scan: " + FILES_SCANNED + extra) : "";
}
async function loadFiles(force) {
  const note = document.getElementById("filesnote");
  if (force) note.textContent = "Scanning files...";
  try {
    const data = await get("/api/files" + (force ? "?scan=1" : ""));
    FILES = data.files || [];
    FILES_SCANNED = data.scanned || "";
    const select = document.getElementById("filemember");
    const names = [...new Set(FILES.map(row => row.member))];
    const old = select.value;
    select.innerHTML = '<option value="">All members</option>' + names.map(name => '<option value="' + esc(name) + '">' + esc(name) + '</option>').join("");
    if (names.includes(old)) select.value = old;
    renderFiles();
    if (data.errors && data.errors.length) {
      note.textContent = (FILES_SCANNED ? "Last scan: " + FILES_SCANNED + " " : "") + "Not scanned: " + data.errors.join("; ");
    }
    if (data.truncated) {
      note.textContent = (note.textContent ? note.textContent + " " : "") + "The list stops at 5000 files.";
    }
  } catch (error) {
    note.textContent = "Cannot scan files: " + error;
  }
}
function fileUrl(member, path) {
  return "/api/download?member=" + encodeURIComponent(member) + "&path=" + encodeURIComponent(path);
}
function downloadFile(member, path) {
  window.open(fileUrl(member, path), "_blank");
}
async function deleteFile(member, path) {
  if (!confirm("Delete " + path + " from " + member + "?")) return;
  try {
    const result = await post({member: member, path: path}, "/api/delete");
    const note = document.getElementById("filesnote");
    note.textContent = result.output || (result.ok ? "Deleted." : "Delete failed.");
    if (result.ok) loadFiles(true);
  } catch (error) {
    document.getElementById("filesnote").textContent = "Delete failed: " + error;
  }
}
refresh();
loadFiles(false);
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
        elif path == "/api/history":
            data = load_history()
            self.send_json({"samples": data["samples"], "checks": data["checks"]})
        elif path == "/api/files":
            self.send_json(files_data("scan=1" in self.path))
        elif path == "/api/download":
            query = self.path.split("?", 1)[1] if "?" in self.path else ""
            params = {}
            for part in query.split("&"):
                if "=" in part:
                    key, value = part.split("=", 1)
                    from urllib.parse import unquote_plus
                    params[key] = unquote_plus(value)
            data, name, err = read_file_bytes(params.get("member", ""), params.get("path", ""))
            if err:
                self.send_json({"error": err}, 404)
            else:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        elif path == "/api/job":
            query = self.path.split("?", 1)[1] if "?" in self.path else ""
            pid = ""
            for part in query.split("&"):
                if part.startswith("provider="):
                    pid = part.split("=", 1)[1]
            self.send_json({"job": public_job(JOBS.get(pid))})
        else:
            self.send_json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        path = self.path.split("?")[0]
        if path not in ("/api/action", "/api/signin", "/api/delete"):
            self.send_json({"error": "not found"}, 404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self.send_json({"ok": False, "code": 2, "output": "bad request"}, 400)
            return
        provider = str(payload.get("provider") or "")
        if path == "/api/signin":
            fields = payload.get("fields")
            self.send_json(sign_in_with_fields(provider, fields if isinstance(fields, dict) else {}))
            return
        if payload.get("browser"):
            self.send_json(start_browser_sign_in(provider))
            return
        if path == "/api/delete":
            self.send_json(delete_file(str(payload.get("member") or ""), str(payload.get("path") or "")))
            return
        self.send_json(run_action(str(payload.get("action") or ""), provider))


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
