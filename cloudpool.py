#!/usr/bin/env python3
"""cloudpool - join cloud storage accounts you own into one drive.

cloudpool does not create accounts and does not log in for you.
You add each provider once with `rclone config`, then cloudpool:
  * keeps a list of the remotes you want to pool
  * builds one rclone `union` remote from them
  * mounts that union as a normal disk (a drive letter on Windows)
  * reports the real, measured free space of every member

Storage is not striped. Each file lands on one provider, with the
policy you choose. The biggest single file is limited by that provider.
"""

from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

VERSION = "2.0.0"
POOL_NAME = "cloudpool"

# The provider registry is data, not code. Priority, high to low:
#   1. --providers-file PATH
#   2. CLOUDPOOL_PROVIDERS_FILE
#   3. ~/.cloudpool/providers.json
#   4. providers.json next to this script
#   5. the built-in copy below (a fallback, used only when no file is found)
# Files in ~/.cloudpool/providers/custom/*.json are added on top of the result.
#
# free_gb: real free tier at sign-up, December 2026. Where a service asks
# for tasks or referrals, this is the sign-up amount.
SERVICES = [
    {
        "id": "mega",
        "rclone_type": "mega",
        "url": "https://mega.io/",
        "free_gb": 20,
        "max_file": "no hard cap",
        "status": "alive",
        "note": "End-to-end encrypted. Transfer quota limits downloads.",
    },
    {
        "id": "google",
        "rclone_type": "drive",
        "url": "https://drive.google.com/",
        "free_gb": 15,
        "max_file": "5 TB",
        "status": "alive",
        "note": "15 GB shared with Gmail and Photos.",
    },
    {
        "id": "mediafire",
        "rclone_type": "",
        "url": "https://www.mediafire.com/",
        "free_gb": 10,
        "max_file": "10 GB (free)",
        "status": "verify",
        "note": "More space from tasks, but rclone 1.76 has no MediaFire backend.",
    },
    {
        "id": "box",
        "rclone_type": "box",
        "url": "https://www.box.com/",
        "free_gb": 10,
        "max_file": "250 MB",
        "status": "alive",
        "note": "250 MB file cap and 10 GB/month download cap on free.",
    },
    {
        "id": "pcloud",
        "rclone_type": "pcloud",
        "url": "https://www.pcloud.com/",
        "free_gb": 2,
        "max_file": "no hard cap",
        "status": "alive",
        "note": "2 GB at sign-up, 10 GB after tasks and referrals. Idle accounts are deleted.",
    },
    {
        "id": "icedrive",
        "rclone_type": "",
        "url": "https://icedrive.net/",
        "free_gb": 10,
        "max_file": "no hard cap",
        "status": "verify",
        "note": "Free plan has no client-side encryption, and rclone 1.76 has no Icedrive backend.",
    },
    {
        "id": "koofr",
        "rclone_type": "koofr",
        "url": "https://koofr.eu/",
        "free_gb": 10,
        "max_file": "no hard cap",
        "status": "alive",
        "note": "10 GB, 7-day trash.",
    },
    {
        "id": "onedrive",
        "rclone_type": "onedrive",
        "url": "https://onedrive.live.com/",
        "free_gb": 5,
        "max_file": "250 GB",
        "status": "alive",
        "note": "5 GB since 2016, not 15 GB.",
    },
    {
        "id": "yandex",
        "rclone_type": "yandex",
        "url": "https://disk.yandex.com/",
        "free_gb": 5,
        "max_file": "no hard cap",
        "status": "alive",
        "note": "Free space changes by region and promotion.",
    },
    {
        "id": "dropbox",
        "rclone_type": "dropbox",
        "url": "https://www.dropbox.com/",
        "free_gb": 2,
        "max_file": "300 MB (free web)",
        "status": "alive",
        "note": "2 GB, 3 devices.",
    },
    {
        "id": "adrive",
        "rclone_type": "webdav",
        "url": "https://www.adrive.com/",
        "free_gb": 50,
        "max_file": "2 GB (free)",
        "status": "verify",
        "note": "Advertised 50 GB free. Check the current offer before you count it.",
    },
    {
        "id": "yunpan360",
        "rclone_type": "",
        "url": "https://yunpan.360.cn/",
        "free_gb": 0,
        "max_file": "-",
        "status": "dead",
        "note": "360 Yunpan closed in 2017. The 36 TB claim is gone.",
    },
    {
        "id": "copy",
        "rclone_type": "",
        "url": "https://www.copy.com/",
        "free_gb": 0,
        "max_file": "-",
        "status": "dead",
        "note": "Copy.com closed in 2016.",
    },
    {
        "id": "hubic",
        "rclone_type": "",
        "url": "https://hubic.com/",
        "free_gb": 0,
        "max_file": "-",
        "status": "dead",
        "note": "OVH closed Hubic. The domain no longer serves storage.",
    },
    {
        "id": "firedrive",
        "rclone_type": "",
        "url": "https://www.firedrive.com/",
        "free_gb": 0,
        "max_file": "-",
        "status": "dead",
        "note": "Firedrive shut down.",
    },
    {
        "id": "surdoc",
        "rclone_type": "",
        "url": "https://www.surdoc.com/",
        "free_gb": 0,
        "max_file": "-",
        "status": "dead",
        "note": "No working storage service found.",
    },
    {
        "id": "shared",
        "rclone_type": "",
        "url": "https://www.shared.com/",
        "free_gb": 0,
        "max_file": "-",
        "status": "dead",
        "note": "Shared.com stopped its storage service.",
    },
    {
        "id": "ozibox",
        "rclone_type": "",
        "url": "https://ozibox.com/",
        "free_gb": 0,
        "max_file": "-",
        "status": "dead",
        "note": "No working storage service found.",
    },
]

SERVICE_INDEX = {s["id"]: s for s in SERVICES}
PROVIDERS: dict[str, dict] = {}
REGISTRY_SOURCE = "built-in"
GB = 1000 ** 3
TB = 1000 ** 4
ROOT = Path(__file__).resolve().parent


def custom_provider_dir() -> Path:
    return state_dir() / "providers" / "custom"


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"warning: cannot read {path}: {exc}", file=sys.stderr)
        return {}
    return data if isinstance(data, dict) else {}


def _entries(data: dict):
    """Yield (id, entry) from either {id: entry} or one entry with an "id"."""
    if isinstance(data.get("id"), str):
        yield data["id"], {k: v for k, v in data.items() if k != "id"}
        return
    for pid, entry in data.items():
        if isinstance(entry, dict):
            yield pid, entry


def provider_sources(explicit: str | None = None) -> list[Path]:
    paths = []
    if explicit:
        paths.append(Path(explicit).expanduser())
    env = os.environ.get("CLOUDPOOL_PROVIDERS_FILE")
    if env:
        paths.append(Path(env).expanduser())
    paths.append(state_dir() / "providers.json")
    paths.append(ROOT / "providers.json")
    return paths


def load_providers(explicit: str | None = None) -> tuple[dict[str, dict], str]:
    """Return (registry, source label). Custom files are merged last."""
    registry: dict[str, dict] | None = None
    source = "built-in"
    for path in provider_sources(explicit):
        if not path.is_file():
            continue
        data = _read_json(path)
        if data:
            registry = {pid: dict(entry) for pid, entry in _entries(data)}
            source = str(path)
            break
    if registry is None:
        registry = {s["id"]: {k: v for k, v in s.items() if k != "id"} for s in SERVICES}

    for path in sorted(custom_provider_dir().glob("*.json")) if custom_provider_dir().is_dir() else []:
        for pid, entry in _entries(_read_json(path)):
            registry[pid] = {**registry.get(pid, {}), **entry}

    # A file can mark an entry as removed. Drop it from the live registry.
    registry = {pid: e for pid, e in registry.items() if e.get("status") != "removed"}
    return registry, source


def get_rclone_backends() -> set[str]:
    """Backend type names that this rclone build knows."""
    if not rclone():
        return set()
    proc = run_rclone(["help", "backends"])
    names = set()
    for line in (proc.stdout or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.endswith(":"):
            continue
        names.add(stripped.split()[0].lower())
    return names


# ----------------------------------------------------------------- helpers


def state_dir() -> Path:
    override = os.environ.get("CLOUDPOOL_HOME")
    if override:
        return Path(override)
    return Path.home() / ".cloudpool"


def state_path() -> Path:
    return state_dir() / "state.json"


def load_state() -> dict:
    path = state_path()
    if not path.exists():
        return {"members": [], "local": None}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: cannot read {path}: {exc}", file=sys.stderr)
        raise SystemExit(2)
    data.setdefault("members", [])
    data.setdefault("local", None)
    return data


def save_state(state: dict) -> None:
    directory = state_dir()
    directory.mkdir(parents=True, exist_ok=True)
    state_path().write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def rclone() -> str | None:
    return shutil.which("rclone")


def run_rclone(args: list[str], check: bool = False) -> subprocess.CompletedProcess:
    binary = rclone()
    if not binary:
        print("error: rclone is not installed.", file=sys.stderr)
        print("Install it first: https://rclone.org/install/", file=sys.stderr)
        raise SystemExit(2)
    proc = subprocess.run(
        [binary, *args], capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if check and proc.returncode != 0:
        message = (proc.stderr or proc.stdout).strip()
        print(f"error: rclone {' '.join(args)} failed:\n{message}", file=sys.stderr)
        raise SystemExit(1)
    return proc


def remote_names() -> list[str]:
    if not rclone():
        return []
    proc = run_rclone(["listremotes"])
    return [line.strip().rstrip(":") for line in proc.stdout.splitlines() if line.strip()]


def parse_size(text: str) -> int:
    """'2G', '500MB', '1024' -> bytes. Raises ValueError."""
    cleaned = str(text).strip().lower().replace(" ", "")
    if not cleaned:
        raise ValueError("empty size")
    cut = 0
    while cut < len(cleaned) and (cleaned[cut].isdigit() or cleaned[cut] == "."):
        cut += 1
    number, unit = cleaned[:cut], cleaned[cut:].rstrip("b") or "b"
    if not number:
        raise ValueError(f"no number in '{text}'")
    units = {"b": 1, "k": 1000, "m": 1000 ** 2, "g": 1000 ** 3, "t": 1000 ** 4}
    if unit not in units:
        raise ValueError(f"unknown unit in '{text}'")
    return int(float(number) * units[unit])


def human(size: float | int) -> str:
    size = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if abs(size) < 1000 or unit == "PB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1000
    return f"{size:.1f} PB"


def upstream_of(member: str) -> str:
    return f"{member}:"


# ----------------------------------------------------------------- commands


def cmd_services(args: argparse.Namespace) -> int:
    print(f"{'ID':<11}{'FREE':>7}  {'STATUS':<7}{'MAX FILE':<18}PROVIDER")
    print("-" * 78)
    for service in SERVICE_INDEX.values():
        free = f"{service.get('free_gb') or 0} GB" if service.get("free_gb") else "-"
        print(
            f"{service['id']:<11}{free:>7}  {service.get('status', 'verify'):<7}"
            f"{service.get('max_file', '-') :<18}{service.get('url', '')}"
        )
    alive = sum(int(s.get("free_gb") or 0) for s in SERVICE_INDEX.values() if s.get("status") == "alive")
    print("-" * 78)
    print(f"One account per living provider: {alive} GB. That is {alive / 1000:.2f} TB, not 36 TB.")
    print("Some providers give more with tasks, referrals or a paid plan.")
    print("Run `cloudpool.py services --notes` for the catch on each one.")
    if args.notes:
        print()
        for service in SERVICE_INDEX.values():
            print(f"{service['id']}: {service.get('note', '')}")
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    service = SERVICE_INDEX.get(args.service)
    if not service:
        print(f"error: unknown service '{args.service}'.", file=sys.stderr)
        print("Known: " + ", ".join(SERVICE_INDEX), file=sys.stderr)
        return 2
    if service.get("status") == "dead":
        print(f"error: {args.service} has no working storage service.", file=sys.stderr)
        print(f"  {service['note']}", file=sys.stderr)
        return 2
    if not service["rclone_type"]:
        print(f"error: {args.service} has no rclone backend.", file=sys.stderr)
        return 2

    name = args.name or args.service
    state = load_state()
    if name not in state["members"]:
        state["members"].append(name)
        save_state(state)
        print(f"Added '{name}' to the pool list.")

    existing = remote_names() if rclone() else []
    if name in existing:
        print(f"rclone remote '{name}:' is already configured.")
    else:
        print()
        print(f"Next: approve the login for '{name}' once:")
        print(f"  rclone config create {name} {service['rclone_type']}")
        print(f"  rclone config reconnect {name}:   # if the login expires")
    print()
    print(f"Then build the pool:  python cloudpool.py pool")
    return 0


def cmd_remove(args: argparse.Namespace) -> int:
    state = load_state()
    if args.name not in state["members"]:
        print(f"'{args.name}' is not in the pool list.")
        return 0
    state["members"].remove(args.name)
    save_state(state)
    print(f"Removed '{args.name}' from the pool list. The rclone remote is untouched.")
    print("Run `python cloudpool.py pool` to rebuild.")
    return 0


def cmd_members(args: argparse.Namespace) -> int:
    state = load_state()
    configured = set(remote_names())
    if getattr(args, "json", False):
        rows = [
            {"member": member, "remote": f"{member}:", "ready": member in configured}
            for member in state["members"]
        ]
        if state["local"]:
            rows.append({"member": "(local)", "path": state["local"], "ready": True})
        print(json.dumps(rows, indent=2))
        return 0
    if not state["members"] and not state["local"]:
        print("The pool is empty. Add one:  python cloudpool.py add mega")
        return 0
    print(f"{'MEMBER':<14}{'RCLONE REMOTE':<16}NOTE")
    print("-" * 60)
    for member in state["members"]:
        ready = "ready" if member in configured else "NOT CONFIGURED yet"
        print(f"{member:<14}{member + ':':<16}{ready}")
    if state["local"]:
        print(f"{'(local)':<14}{state['local']}  (ready)")
    return 0


def cmd_local(args: argparse.Namespace) -> int:
    path = Path(args.path).expanduser()
    if not path.exists() or not path.is_dir():
        print(f"error: '{path}' is not a folder.", file=sys.stderr)
        return 2
    state = load_state()
    state["local"] = str(path)
    save_state(state)
    print(f"Local folder added as a pool member: {path}")
    print("Run `python cloudpool.py pool` to rebuild.")
    return 0


def pool_remote(name: str | None) -> str:
    name = (name or "default").strip() or "default"
    return POOL_NAME if name == "default" else f"{POOL_NAME}-{name}"


def build_upstreams(members: list[str], local: str | None) -> list[str]:
    upstreams = [upstream_of(m) for m in members]
    if local:
        # A local folder is an upstream too. rclone wants the path in quotes
        # when it has a space, and no "local=" prefix.
        upstreams.append(f'"{local}"')
    return upstreams


def cmd_pool(args: argparse.Namespace) -> int:
    state = load_state()
    if not state["members"] and not state["local"]:
        print("Nothing to pool. Add a member first:  python cloudpool.py add mega")
        return 2

    config = {**load_pool_config(getattr(args, "config", None)), **load_config()}
    policy = args.policy or config.get("default_policy") or "epmfs"
    if args.mirror:
        policy = "all"
    if policy not in POLICIES:
        print(f"error: unknown policy '{policy}'.", file=sys.stderr)
        print("Known: " + ", ".join(POLICIES), file=sys.stderr)
        return 2

    members = list(state["members"])
    if args.members:
        wanted = [name.strip() for name in args.members.split(",") if name.strip()]
        missing = [name for name in wanted if name not in members]
        if missing:
            print("error: not in the pool list: " + ", ".join(missing), file=sys.stderr)
            return 2
        members = wanted

    if members:
        members, notes = filter_members(policy, members, args, config)
        for note in notes:
            print(f"policy: {note}")

    upstreams = build_upstreams(members, state["local"])
    remote = pool_remote(args.pool_name)
    # The union backend refuses to point at a single upstream.
    if len(upstreams) < 2:
        print("error: a pool needs at least two members, and you have one.", file=sys.stderr)
        print("Add a second account, or a local folder:", file=sys.stderr)
        print("  python cloudpool.py add onedrive", file=sys.stderr)
        print("  python cloudpool.py local C:/path/to/folder", file=sys.stderr)
        return 2

    missing = [m for m in members if m not in set(remote_names())]
    if missing and not args.dry_run:
        print("error: these remotes are not configured in rclone:", ", ".join(missing), file=sys.stderr)
        print("Configure each one once:  rclone config create <name> <type>", file=sys.stderr)
        return 2

    create_policy = POLICIES[policy]["create_policy"]
    try:
        min_free = args.min_free or config.get("min_free") or "1G"
        parse_size(min_free)
    except ValueError:
        min_free = "1G"
    args_list = [
        "config", "create", remote, "union",
        "upstreams", " ".join(upstreams),
        "action_policy", "epall",
        "create_policy", create_policy,
        "search_policy", "ff",
        "min_free_space", min_free,
    ]
    if args.dry_run:
        print(f"policy {policy}: {POLICIES[policy]['reads']}")
        print("rclone " + " ".join(f'"{a}"' if " " in a else a for a in args_list))
        return 0

    run_rclone(args_list, check=True)
    state.setdefault("pools", {})[(args.pool_name or "default")] = {
        "remote": remote,
        "policy": policy,
        "members": members,
        "min_free": min_free,
    }
    save_state(state)
    print(f"Pool remote '{remote}:' is built from {len(upstreams)} member(s), policy {policy}.")
    print(f"New files: {POLICIES[policy]['reads']}.")
    print()
    print("Show real capacity:  python cloudpool.py stats")
    print(f"Mount as a disk:     python cloudpool.py mount --pool {args.pool_name or 'default'}")
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    state = load_state()
    if not state["members"] and not state["local"]:
        print("The pool is empty. Add one:  python cloudpool.py add mega")
        return 2
    if state["members"] and not rclone():
        print("rclone is not installed, so free space cannot be measured.")
        print("Install it: https://rclone.org/install/")
        return 2

    totals = {"total": 0, "used": 0, "free": 0}
    measured = 0
    unknown = []
    rows = []

    for member in state["members"]:
        proc = run_rclone(["about", f"{member}:", "--json"])
        if proc.returncode != 0:
            unknown.append(member)
            rows.append({"member": member, "note": "about not supported or login expired"})
            continue
        try:
            data = json.loads(proc.stdout or "{}")
        except json.JSONDecodeError:
            unknown.append(member)
            rows.append({"member": member, "note": "unreadable reply"})
            continue
        total = int(data.get("total") or 0)
        used = int(data.get("used") or 0)
        free = int(data.get("free") or 0)
        measured += 1
        for key, value in (("total", total), ("used", used), ("free", free)):
            totals[key] += value
        rows.append({"member": member, "total": total, "used": used, "free": free, "note": "ok"})

    if state["local"]:
        try:
            usage = shutil.disk_usage(state["local"])
        except OSError:
            unknown.append("(local)")
            rows.append({"member": "(local)", "note": "folder is missing"})
        else:
            measured += 1
            totals["total"] += usage.total
            totals["used"] += usage.used
            totals["free"] += usage.free
            rows.append(
                {
                    "member": "(local)",
                    "total": usage.total,
                    "used": usage.used,
                    "free": usage.free,
                    "note": "ok",
                }
            )

    if getattr(args, "json", False):
        print(json.dumps({"members": rows, "pooled": totals, "measured": measured}, indent=2))
        return 0

    print(f"{'MEMBER':<14}{'TOTAL':>12}{'USED':>12}{'FREE':>12}  NOTE")
    print("-" * 76)
    for row in rows:
        if "total" not in row:
            print(f"{row['member']:<14}{'-':>12}{'-':>12}{'-':>12}  {row['note']}")
            continue
        print(
            f"{row['member']:<14}{human(row['total']):>12}"
            f"{human(row['used']):>12}{human(row['free']):>12}  {row['note']}"
        )

    print("-" * 76)
    print(f"{'POOLED':<14}{human(totals['total']):>12}{human(totals['used']):>12}{human(totals['free']):>12}")
    print()
    print(f"Measured {measured} member(s). Pool size is the sum, not a stripe:")
    print("one file still fits on one provider only.")
    if totals["free"] and totals["free"] < TB:
        print(f"That is {totals['free'] / GB:.0f} GB of free space, about {TB / totals['free']:.0f}x short of 1 TB.")
    if unknown:
        print(f"No numbers for: {', '.join(unknown)}")
    if args.cost:
        print_cost_table()
    return 0


def bandwidth_limit(args: argparse.Namespace) -> str:
    """rclone --bwlimit value from the flags the user gave."""
    if getattr(args, "bwlimit_schedule", None):
        return args.bwlimit_schedule
    up = getattr(args, "bwlimit_up", None)
    down = getattr(args, "bwlimit_down", None)
    if up and down:
        return f"{up}:{down}"
    return up or down or ""


def cmd_mount(args: argparse.Namespace) -> int:
    state = load_state()
    if not state["members"] and not state["local"]:
        print("The pool is empty. Add one:  python cloudpool.py add mega")
        return 2

    settings = load_config()
    args.cache_size = args.cache_size or settings.get("cache_size") or "10G"
    args.cache_mode = args.cache_mode or settings.get("cache_mode") or "writes"
    args.bwlimit_up = args.bwlimit_up or settings.get("bwlimit_up")
    args.bwlimit_down = args.bwlimit_down or settings.get("bwlimit_down")
    pool_name = args.pool or settings.get("pool") or "default"
    saved = (state.get("pools") or {}).get(pool_name) or {}
    remote = saved.get("remote") or pool_remote(pool_name)
    if remote not in set(remote_names()):
        print(f"error: the pool remote '{remote}:' does not exist yet.", file=sys.stderr)
        print(f"Build it first:  python cloudpool.py pool --pool-name {pool_name}", file=sys.stderr)
        return 2

    is_windows = platform.system() == "Windows"
    target = args.target or ("X:" if is_windows else str(Path.home() / "CloudPool"))
    cache = Path(os.environ.get("TEMP", "/tmp")) / f"cloudpool-cache-{pool_name}"

    command = [
        "mount", f"{remote}:", target,
        "--vfs-cache-mode", args.cache_mode,
        "--vfs-cache-max-size", args.cache_size,
        "--cache-dir", str(cache),
        "--dir-cache-time", args.dir_cache_time,
        "--volname", args.volname,
    ]
    if args.cache_max_age:
        command.extend(["--vfs-cache-max-age", args.cache_max_age])
    if args.read_only:
        command.append("--read-only")
    limit = bandwidth_limit(args)
    if limit:
        command.extend(["--bwlimit", limit])
    # Extra rclone flags the provider asks for, from the registry.
    for member in saved.get("members") or state["members"]:
        for extra in (SERVICE_INDEX.get(member) or {}).get("mount_args") or []:
            if extra not in command:
                command.append(extra)
    if is_windows:
        command.append("--network-mode")
    elif args.daemon:
        command.append("--daemon")

    if limit:
        print(f"Bandwidth limit: {limit}")
    if args.read_only:
        print("Mounted read only.")
    print("Running:")
    print("  rclone " + " ".join(f'"{a}"' if " " in a else a for a in command))
    if getattr(args, "dry_run", False):
        return 0
    print()
    print(f"The drive '{target}' appears when the mount is ready. Press Ctrl+C to unmount.")
    if is_windows and not Path("C:/Program Files (x86)/WinFsp").exists() and not Path("C:/Program Files/WinFsp").exists():
        print()
        print("WinFsp was not found. Windows needs it to mount a drive:")
        print("  https://winfsp.dev/rel/")
    sys.stdout.flush()
    proc = run_rclone(command)
    return proc.returncode


def cmd_doctor(args: argparse.Namespace) -> int:
    print(f"cloudpool {VERSION}")
    print(f"python   {platform.python_version()} on {platform.system()}")
    binary = rclone()
    if not binary:
        print("rclone   MISSING -> https://rclone.org/install/")
    else:
        proc = run_rclone(["version"])
        first = (proc.stdout or "").splitlines()
        print(f"rclone   {(first[0] if first else 'unknown')}  ({binary})")

    if platform.system() == "Windows":
        winfsp = any(
            Path(p).exists() for p in ("C:/Program Files (x86)/WinFsp", "C:/Program Files/WinFsp")
        )
        print(f"WinFsp   {'found' if winfsp else 'MISSING -> https://winfsp.dev/rel/'}")
    else:
        fuse = shutil.which("fusermount3") or shutil.which("fusermount")
        print(f"FUSE     {'found' if fuse else 'MISSING -> install fuse3 to mount'}")

    state = load_state()
    configured = set(remote_names())
    ready = [m for m in state["members"] if m in configured]
    print(f"members  {len(state['members'])} in list, {len(ready)} ready in rclone")

    if args.deep:
        deep_check(state["members"])
    if args.speed:
        speed_check(state["members"])
    if args.deep or args.idle:
        print()
        print("Idle account check:")
        print_idle_warnings(state["members"])
    return 0


def deep_check(members: list[str]) -> None:
    print()
    if not members:
        print("Deep check: no cloud member in the list yet. Add one:  add mega")
        return
    print("Deep check: login and answer time")
    print(f"{'MEMBER':<14}{'LOGIN':<8}{'WAIT':>8}{'FREE':>11}  NOTE")
    print("-" * 76)
    advice = []
    quota_data = load_quota()["providers"]
    for member in members:
        started = time.perf_counter()
        proc = run_rclone(["about", f"{member}:", "--json"])
        waited = int((time.perf_counter() - started) * 1000)
        if proc.returncode != 0:
            print(f"{member:<14}{'FAIL':<8}{waited:>6}ms{'-':>11}  login expired or blocked")
            advice.append(f"Reconnect {member}: rclone config reconnect {member}:")
            continue
        mark_seen(member)
        try:
            data = json.loads(proc.stdout or "{}")
        except json.JSONDecodeError:
            data = {}
        free = int(data.get("free") or 0)
        notes = []
        limits = quota_limits(member)
        limit = limits.get("daily_download_gb")
        down_today = used_today(quota_data.get(member, {}), "download")
        if limit and down_today > limit * GB * 0.8:
            notes.append(f"near daily download limit ({human(down_today)} of {human(limit * GB)})")
        if waited > 3000:
            notes.append("slow answer, the connection or the provider may be busy")
        print(f"{member:<14}{'OK':<8}{waited:>6}ms{human(free):>11}  {', '.join(notes) or 'ok'}")
    print("-" * 76)
    if advice:
        print("What to do:")
        for line in advice:
            print(f"  {line}")


def speed_check(members: list[str]) -> None:
    print()
    if not members:
        print("Speed test: no cloud member in the list yet.")
        return
    sample = Path(os.environ.get("TEMP", "/tmp")) / "cloudpool-speed.bin"
    size = 256 * 1024
    sample.write_bytes(os.urandom(size))
    print(f"Speed test: one {human(size)} test file, up then down, then deleted")
    print(f"{'MEMBER':<14}{'UP':>12}{'DOWN':>12}  NOTE")
    print("-" * 62)
    for member in members:
        remote = f"{member}:.cloudpool-speed-test.bin"
        started = time.perf_counter()
        up = run_rclone(["copyto", str(sample), remote])
        up_seconds = max(time.perf_counter() - started, 0.001)
        if up.returncode != 0:
            print(f"{member:<14}{'failed':>12}{'-':>12}  upload refused or quota full")
            continue
        back = sample.with_name("cloudpool-speed-back.bin")
        started = time.perf_counter()
        down = run_rclone(["copyto", remote, str(back)])
        down_seconds = max(time.perf_counter() - started, 0.001)
        if back.exists():
            back.unlink()
        run_rclone(["deletefile", remote])
        up_rate = (size / 1000 ** 2) / up_seconds
        down_rate = (size / 1000 ** 2) / down_seconds if down.returncode == 0 else 0
        note = "ok" if down.returncode == 0 else "download failed, the test file may stay on the member"
        print(f"{member:<14}{up_rate:>9.2f} MB/s{down_rate:>9.2f} MB/s  {note}")
    print("-" * 62)
    print("One small file is not a full speed test. It shows that both ways work.")
    sample.unlink(missing_ok=True)


def cmd_providers(args: argparse.Namespace) -> int:
    action = args.action or "list"
    handler = {
        "list": providers_list,
        "show": providers_show,
        "add": providers_add,
        "remove": providers_remove,
        "validate": providers_validate,
        "search": providers_search,
        "export": providers_export,
        "import": providers_import,
        "sync": providers_sync,
    }.get(action)
    if handler is None:
        print(f"error: unknown action '{action}'.", file=sys.stderr)
        return 2
    return handler(args)


def providers_list(args: argparse.Namespace) -> int:
    items = list(SERVICE_INDEX.values())
    tag = getattr(args, "tag", None)
    if tag:
        items = [s for s in items if tag.lower() in [t.lower() for t in s.get("tags", [])]]
    if getattr(args, "alive", False):
        items = [s for s in items if s.get("status") == "alive"]
    if getattr(args, "json", False):
        print(json.dumps(PROVIDERS, indent=2))
        return 0
    if not items:
        print("No provider matches.")
        return 0
    print(f"{'ID':<12}{'FREE':>7}  {'STATUS':<7}{'TIER':<11}TAGS")
    print("-" * 78)
    for s in items:
        free = f"{s['free_gb']} GB" if s.get("free_gb") else "-"
        tags = ",".join(s.get("tags", [])) or "-"
        print(
            f"{s['id']:<12}{free:>7}  {s.get('status', 'verify'):<7}"
            f"{str(s.get('tier', '-')):<11} {tags}"
        )
    print("-" * 78)
    print(f"{len(items)} provider(s). Registry from: {REGISTRY_SOURCE}")
    return 0


def providers_show(args: argparse.Namespace) -> int:
    service = SERVICE_INDEX.get(args.id)
    if not service:
        print(f"error: unknown provider '{args.id}'.", file=sys.stderr)
        return 2
    print(json.dumps(service, indent=2))
    return 0


def _write_custom(entry: dict) -> Path:
    folder = custom_provider_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{entry['id']}.json"
    path.write_text(json.dumps(entry, indent=2) + "\n", encoding="utf-8")
    return path


def _parse_tags(value: str | None) -> list[str]:
    if not value:
        return []
    return [t.strip() for t in value.split(",") if t.strip()]


def providers_add(args: argparse.Namespace) -> int:
    pid = args.id.strip().lower().replace(" ", "-")
    if pid in SERVICE_INDEX:
        print(f"error: '{pid}' is already in the registry. Use `providers show {pid}`.", file=sys.stderr)
        return 2
    entry = {
        "id": pid,
        "rclone_type": args.type,
        "display_name": args.display_name or pid,
        "url": args.url or "",
        "free_gb": args.free_gb or 0,
        "max_file": args.max_file or "-",
        "status": "alive",
        "tier": args.tier or "free",
        "note": args.note or "",
        "tags": _parse_tags(args.tags),
    }
    path = _write_custom(entry)
    print(f"Added provider '{pid}' (rclone type '{args.type}').")
    print(f"Saved to: {path}")
    if args.type and rclone() and get_rclone_backends() and args.type.lower() not in get_rclone_backends():
        print(f"warning: rclone does not know the backend '{args.type}'. Check the type name.")
    return 0


def providers_remove(args: argparse.Namespace) -> int:
    pid = args.id
    if pid not in SERVICE_INDEX:
        print(f"error: unknown provider '{pid}'.", file=sys.stderr)
        return 2
    path = _write_custom({"id": pid, "status": "removed"})
    print(f"Removed provider '{pid}' from the registry.")
    print(f"Saved to: {path}  (delete that file to bring it back)")
    return 0


def providers_validate(args: argparse.Namespace) -> int:
    backends = get_rclone_backends()
    dead = [s for s in SERVICE_INDEX.values() if s.get("status") == "dead"]
    problems = []
    for pid, entry in SERVICE_INDEX.items():
        status = entry.get("status", "")
        if status not in ("alive", "verify", "dead"):
            problems.append(f"{pid}: status '{status}' is not alive, verify or dead")
        if status == "dead":
            continue
        rtype = (entry.get("rclone_type") or "").strip()
        if not rtype:
            # status "verify" already says "not usable yet", so that is not a problem.
            if status == "alive":
                problems.append(f"{pid}: no rclone_type, so it cannot be added")
        elif backends and rtype.lower() not in backends:
            problems.append(f"{pid}: rclone has no backend '{rtype}'")
        if not isinstance(entry.get("free_gb", 0), (int, float)):
            problems.append(f"{pid}: free_gb is not a number")
    print(f"Checked {len(SERVICE_INDEX)} provider(s), {len(dead)} marked dead.")
    if not backends:
        print("rclone was not found, so backend names were not checked.")
    if problems:
        for line in problems:
            print(f"  problem: {line}")
        print(f"{len(problems)} problem(s).")
        return 1
    print("No problems found.")
    return 0


def providers_search(args: argparse.Namespace) -> int:
    word = args.text.lower()
    hits = []
    for pid, entry in SERVICE_INDEX.items():
        blob = " ".join(
            str(entry.get(key, "")) for key in ("note", "url", "display_name", "rclone_type")
        ) + " " + " ".join(entry.get("tags", []))
        if word in pid.lower() or word in blob.lower():
            hits.append(entry)
    if not hits:
        print(f"No provider matches '{args.text}'.")
        return 0
    for entry in hits:
        free = f"{entry['free_gb']} GB" if entry.get("free_gb") else "-"
        print(f"{entry['id']:<12}{free:>7}  {entry.get('status', 'verify'):<7}{entry.get('note', '')}")
    print(f"\n{len(hits)} match(es).")
    return 0


def providers_export(args: argparse.Namespace) -> int:
    print(json.dumps(PROVIDERS, indent=2))
    return 0


def providers_import(args: argparse.Namespace) -> int:
    path = Path(args.path).expanduser()
    if not path.is_file():
        print(f"error: '{path}' is not a file.", file=sys.stderr)
        return 2
    data = _read_json(path)
    entries = {pid: entry for pid, entry in _entries(data)}
    if not entries:
        print(f"error: no providers found in {path}.", file=sys.stderr)
        return 2
    folder = custom_provider_dir()
    folder.mkdir(parents=True, exist_ok=True)
    for pid, entry in entries.items():
        target = folder / f"{pid}.json"
        target.write_text(json.dumps({"id": pid, **entry}, indent=2) + "\n", encoding="utf-8")
        print(f"Imported '{pid}' -> {target}")
    print(f"{len(entries)} provider(s) imported into {folder}")
    return 0


# ----------------------------------------------------------------- config

# Precedence, low to high:
#   built-in defaults, ./cloudpool.json, ~/.cloudpool/config.json,
#   CLOUDPOOL_<KEY> environment variables, command line flags.

CONFIG_KEYS = (
    "default_policy",
    "min_free",
    "cache_size",
    "cache_mode",
    "bwlimit_up",
    "bwlimit_down",
    "pool",
    "registry_url",
)


def config_path() -> Path:
    return state_dir() / "config.json"


def load_config() -> dict:
    data: dict = {}
    for path in (ROOT / "cloudpool.json", config_path()):
        if path.is_file():
            data.update(_read_json(path))
    for key in CONFIG_KEYS:
        value = os.environ.get("CLOUDPOOL_" + key.upper())
        if value:
            data[key] = value
    return data


def config_sources() -> list[tuple[str, dict]]:
    sources = []
    for label, path in (
        ("script folder", ROOT / "cloudpool.json"),
        ("user", config_path()),
    ):
        if path.is_file():
            sources.append((f"{label} ({path})", _read_json(path)))
    env = {key: os.environ["CLOUDPOOL_" + key.upper()] for key in CONFIG_KEYS
           if os.environ.get("CLOUDPOOL_" + key.upper())}
    if env:
        sources.append(("environment", env))
    return sources


def cmd_config(args: argparse.Namespace) -> int:
    action = args.action or "show"

    if action == "path":
        print(f"user config:    {config_path()}")
        print(f"script folder:  {ROOT / 'cloudpool.json'}")
        return 0

    if action == "set":
        if not args.key or args.value is None:
            print("error: config set needs a key and a value.", file=sys.stderr)
            print("Keys: " + ", ".join(CONFIG_KEYS), file=sys.stderr)
            return 2
        if args.key not in CONFIG_KEYS:
            print(f"error: unknown key '{args.key}'.", file=sys.stderr)
            print("Keys: " + ", ".join(CONFIG_KEYS), file=sys.stderr)
            return 2
        path = save_config_value(args.key, args.value)
        print(f"Saved {args.key} = {args.value} in {path}")
        return 0

    if action == "unset":
        data = _read_json(config_path()) if config_path().exists() else {}
        if args.key not in data:
            print(f"'{args.key}' is not in the user config.")
            return 0
        data.pop(args.key)
        config_path().write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"Removed {args.key} from {config_path()}")
        return 0

    merged = load_config()
    print(f"{'KEY':<16}{'VALUE':<28}FROM")
    print("-" * 70)
    sources = config_sources()
    for key in CONFIG_KEYS:
        value = merged.get(key, "-")
        origin = "default"
        for label, data in reversed(sources):
            if key in data:
                origin = label
                break
        print(f"{key:<16}{str(value)[:27]:<28}{origin}")
    print("-" * 70)
    print("Set one with:  python cloudpool.py config set default_policy cost_aware")
    return 0


# ---------------------------------------------------------------- plugins


def load_plugins() -> list[tuple[str, str]]:
    """Add POLICIES from every file in ~/.cloudpool/plugins/*.py."""
    folder = state_dir() / "plugins"
    added: list[tuple[str, str]] = []
    if not folder.is_dir():
        return added
    for path in sorted(folder.glob("*.py")):
        spec = importlib.util.spec_from_file_location(f"cloudpool_plugin_{path.stem}", path)
        if spec is None or spec.loader is None:
            continue
        module = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        except Exception as exc:  # a bad plugin must not stop the tool
            print(f"warning: plugin {path.name} failed to load: {exc}", file=sys.stderr)
            continue
        for name, info in (getattr(module, "POLICIES", {}) or {}).items():
            if isinstance(info, dict) and info.get("create_policy"):
                POLICIES[name] = {**info, "plugin": path.name}
                added.append((name, path.name))
    return added


# ---------------------------------------------------------------- policies

# Each policy picks two things: which members join the pool, and what rclone
# does with a new file. rclone's union backend decides the second part with
# its create_policy setting, so a policy here is a name plus a filter.

POLICIES: dict[str, dict] = {
    "epmfs": {
        "reads": "most free space, but only a member that already has the folder",
        "create_policy": "epmfs",
    },
    "mfs": {
        "reads": "the member with the most free space",
        "create_policy": "mfs",
    },
    "lus": {
        "reads": "the member with the least used space",
        "create_policy": "lus",
    },
    "newest": {
        "reads": "the member with the newest copy",
        "create_policy": "newest",
    },
    "rand": {
        "reads": "a random member",
        "create_policy": "rand",
    },
    "all": {
        "reads": "every member, so every write is a full copy",
        "create_policy": "all",
    },
    "cost_aware": {
        "reads": "free plans first, paid plans only when the free ones are full",
        "create_policy": "epmfs",
        "filter": "free_tier",
    },
    "tiered": {
        "reads": "the members you list first, then the rest",
        "create_policy": "epmfs",
        "filter": "tier_order",
    },
    "quota_guard": {
        "reads": "drop any member that is near its transfer limit or too full",
        "create_policy": "epmfs",
        "filter": "quota",
    },
}


def load_pool_config(explicit: str | None = None) -> dict:
    candidates = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    candidates.append(state_dir() / "pool-config.json")
    candidates.append(ROOT / "pool-config.json")
    for path in candidates:
        if path.is_file():
            data = _read_json(path)
            if data:
                return data
    return {}


def free_space(member: str) -> int | None:
    proc = run_rclone(["about", f"{member}:", "--json"])
    if proc.returncode != 0:
        return None
    try:
        return int(json.loads(proc.stdout or "{}").get("free") or 0)
    except json.JSONDecodeError:
        return None


def near_quota(member: str) -> str:
    """'' when the member has room, else the reason to skip it."""
    limits = quota_limits(member)
    entry = load_quota()["providers"].get(member, {})
    day_limit = limits.get("daily_download_gb")
    if day_limit and used_today(entry, "download") >= day_limit * GB:
        return f"daily download limit reached ({show_limit(day_limit)})"
    month_limit = limits.get("monthly_download_gb")
    if month_limit and used_month(entry, "download") >= month_limit * GB:
        return f"monthly download limit reached ({show_limit(month_limit)})"
    return ""


def filter_members(policy: str, members: list[str], args, config: dict) -> tuple[list[str], list[str]]:
    """Return (members to pool, notes about what was dropped)."""
    info = POLICIES.get(policy) or {}
    notes = []
    original = list(members)
    kind = info.get("filter")

    if kind == "free_tier":
        kept = []
        for member in members:
            tier = ((SERVICE_INDEX.get(member) or {}).get("tier") or "free").lower()
            if tier in ("paid", "self-hosted"):
                notes.append(f"{member}: paid plan, so it is left out of the write set")
                continue
            kept.append(member)
        members = kept or members
    elif kind == "tier_order":
        order = args.tier_order or config.get("tier_order") or []
        if isinstance(order, str):
            order = [name.strip() for name in order.split(",") if name.strip()]
        if order:
            rank = {name: index for index, name in enumerate(order)}
            members = sorted(members, key=lambda name: rank.get(name, len(rank)))
            notes.append("order: " + ", ".join(members))
    elif kind == "quota":
        kept = []
        for member in members:
            reason = near_quota(member)
            if reason:
                notes.append(f"{member}: {reason}")
                continue
            kept.append(member)
        members = kept
        if not members:
            notes.append("every member is over its limit; the pool keeps all of them")
            members = original

    try:
        floor = parse_size(args.min_free or config.get("min_free") or "1G")
    except ValueError:
        floor = GB
    kept = []
    for member in members:
        space = free_space(member)
        if space is not None and space < floor:
            notes.append(f"{member}: {human(space)} free, under the {human(floor)} floor")
            continue
        kept.append(member)
    return (kept or members), notes


def cmd_policies(args: argparse.Namespace) -> int:
    print(f"{'POLICY':<12}{'RCLONE CREATE POLICY':<21}WHAT A NEW FILE DOES")
    print("-" * 92)
    for name, info in POLICIES.items():
        mark = "  (plugin)" if info.get("plugin") else ""
        print(f"{name:<12}{info['create_policy']:<21}{info['reads']}{mark}")
    print("-" * 92)
    print(f"Plugin folder: {state_dir() / 'plugins'}  (each *.py may set POLICIES)")
    print("Use one with:  python cloudpool.py pool --policy cost_aware")
    print("Per-folder policies are not possible: rclone applies one policy to the")
    print("whole union. Make a second pool instead:  pool --pool-name archive")
    return 0


# ------------------------------------------------------------------ quota


def quota_path() -> Path:
    return state_dir() / "quota.json"


def bonus_path() -> Path:
    return state_dir() / "bonus.json"


def today_key() -> str:
    return datetime.date.today().isoformat()


def month_key() -> str:
    return datetime.date.today().strftime("%Y-%m")


def load_quota() -> dict:
    data = _read_json(quota_path()) if quota_path().exists() else {}
    data.setdefault("providers", {})
    return data


def save_quota(data: dict) -> None:
    state_dir().mkdir(parents=True, exist_ok=True)
    quota_path().write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _now_stamp() -> str:
    return datetime.datetime.now().replace(microsecond=0).isoformat()


def record_usage(pid: str, kind: str, nbytes: int) -> None:
    """Add to the day and month counters for one provider and kind."""
    data = load_quota()
    entry = data["providers"].setdefault(pid, {})
    counter = entry.setdefault(kind, {})
    for key in (today_key(), month_key()):
        counter[key] = int(counter.get(key, 0)) + int(nbytes)
    save_quota(data)


def mark_seen(pid: str) -> None:
    data = load_quota()
    data["providers"].setdefault(pid, {})["last_seen"] = _now_stamp()
    save_quota(data)


def used_today(entry: dict, kind: str) -> int:
    return int((entry.get(kind) or {}).get(today_key(), 0))


def used_month(entry: dict, kind: str) -> int:
    return int((entry.get(kind) or {}).get(month_key(), 0))


def quota_limits(pid: str) -> dict:
    return ((SERVICE_INDEX.get(pid) or {}).get("quota") or {})


def show_limit(value) -> str:
    return f"{float(value):g} GB" if value else "-"


def cmd_quota(args: argparse.Namespace) -> int:
    data = load_quota()
    action = getattr(args, "action", None) or "show"
    provider = getattr(args, "provider", None)

    if action == "reset":
        if provider:
            data["providers"].pop(provider, None)
        else:
            data["providers"] = {}
        save_quota(data)
        print("Quota counters cleared." if not provider else f"Cleared the counters for '{provider}'.")
        return 0

    if action == "add":
        if not provider:
            print("error: name the provider, for example: quota add mega --download 2G", file=sys.stderr)
            return 2
        if not getattr(args, "download", None) and not getattr(args, "upload", None):
            print("error: give --download and/or --upload.", file=sys.stderr)
            return 2
        for kind, value in (
            ("download", getattr(args, "download", None)),
            ("upload", getattr(args, "upload", None)),
        ):
            if not value:
                continue
            try:
                size = parse_size(value)
            except ValueError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
            record_usage(provider, kind, size)
            print(f"Recorded {human(size)} {kind} for '{provider}'.")
        return 0

    state = load_state()
    names = list(dict.fromkeys([*state["members"], *data["providers"].keys()]))
    if not names:
        print("Nothing counted yet. Add a member:  python cloudpool.py add mega")
        print("Then record real use:  python cloudpool.py quota add mega --download 2G")
        return 0
    print(f"{'PROVIDER':<12}{'DOWN TODAY':>12}{'LIMIT':>10}{'DOWN MONTH':>12}{'LIMIT':>10}{'UP TODAY':>11}  LAST SEEN")
    print("-" * 92)
    for pid in names:
        entry = data["providers"].get(pid, {})
        limits = quota_limits(pid)
        down_today = used_today(entry, "download")
        down_month = used_month(entry, "download")
        up_today = used_today(entry, "upload")
        last = entry.get("last_seen")
        print(
            f"{pid:<12}{human(down_today):>12}"
            f"{show_limit(limits.get('daily_download_gb')):>10}"
            f"{human(down_month):>12}"
            f"{show_limit(limits.get('monthly_download_gb')):>10}"
            f"{human(up_today):>11}  {last or 'never'}"
        )
    print("-" * 92)
    print("These numbers count what you record with 'quota add'. rclone does not")
    print("report real use, so add your own transfers if you need an exact figure.")
    return 0


# ------------------------------------------------------------------ bonus


def load_bonus() -> dict:
    data = _read_json(bonus_path()) if bonus_path().exists() else {}
    data.setdefault("claimed", {})
    return data


def save_bonus(data: dict) -> None:
    state_dir().mkdir(parents=True, exist_ok=True)
    bonus_path().write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def bonus_total(entry: dict, claimed: list[str]) -> int:
    """Extra GB this account can hold, counting claimed items only."""
    bonus = entry.get("bonus") or {}
    total = 0
    for name, size in (bonus.get("achievements") or {}).items():
        if name in claimed:
            total += int(size)
    return total


def cmd_bonus(args: argparse.Namespace) -> int:
    data = load_bonus()
    claims = data["claimed"]

    if args.claim:
        if not args.provider:
            print("error: name the provider, for example: bonus mega --claim mobile_app", file=sys.stderr)
            return 2
        entry = SERVICE_INDEX.get(args.provider) or {}
        known = (entry.get("bonus") or {}).get("achievements") or {}
        if args.claim not in known:
            print(f"error: '{args.claim}' is not a bonus for '{args.provider}'.", file=sys.stderr)
            print("Known: " + (", ".join(known) or "none"), file=sys.stderr)
            return 2
        claims.setdefault(args.provider, [])
        if args.claim not in claims[args.provider]:
            claims[args.provider].append(args.claim)
            save_bonus(data)
        print(f"Marked '{args.claim}' as claimed for '{args.provider}'.")
        return 0

    if args.provider:
        entry = SERVICE_INDEX.get(args.provider)
        if not entry:
            print(f"error: unknown provider '{args.provider}'.", file=sys.stderr)
            return 2
        mine = claims.get(args.provider, [])
        bonus = entry.get("bonus") or {}
        base = int(entry.get("free_gb") or 0)
        achievements = bonus.get("achievements") or {}
        print(f"{entry.get('display_name', args.provider)} bonus tracker")
        print("-" * 40)
        print(f"{'Base free:':<22}{base} GB")
        if achievements:
            achieved = bonus_total(entry, mine)
            print(f"{'Claimed so far:':<22}{achieved} GB")
            for name, size in achievements.items():
                mark = "claimed" if name in mine else "not claimed"
                print(f"  {name:<20}{size:>3} GB  {mark}")
        referral = bonus.get("referral_gb") or 0
        share = 0
        if referral:
            share = max(0, min(args.referrals or 0, bonus.get("max_referrals") or 0))
            cap = bonus.get("max_referrals") or 0
            print(f"  {'referrals':<20}{referral:>3} GB each, up to {cap}")
            if share:
                print(f"    {share} referral(s) counted: {share * referral} GB")
        print("-" * 40)
        print(f"Now: {base + bonus_total(entry, mine) + share * referral} GB")
        if achievements:
            print("Mark one as done:  python cloudpool.py bonus " + args.provider + " --claim <name>")
        return 0

    rows = [
        (pid, entry)
        for pid, entry in SERVICE_INDEX.items()
        if entry.get("bonus") and entry.get("status") == "alive"
    ]
    if not rows:
        print("No provider in the registry lists a bonus.")
        return 0
    print(f"{'PROVIDER':<12}{'BASE':>7}{'CLAIMED':>9}{'OPEN':>7}  ACHIEVEMENTS")
    print("-" * 74)
    for pid, entry in rows:
        mine = claims.get(pid, [])
        achievements = (entry.get("bonus") or {}).get("achievements") or {}
        open_items = [name for name in achievements if name not in mine]
        print(
            f"{pid:<12}{str(entry.get('free_gb', 0)) + ' GB':>7}"
            f"{str(bonus_total(entry, mine)) + ' GB':>9}{len(open_items):>7}  "
            + (", ".join(achievements) or "-")
        )
    print("-" * 74)
    print("A bonus is free space the provider gives after a task. Do the task on")
    print("their site or app first, then mark it here with --claim.")
    return 0


# ------------------------------------------------------------- idle + cost


def idle_days(pid: str) -> tuple[int | None, int | None]:
    entry = load_quota()["providers"].get(pid, {})
    stamp = entry.get("last_seen")
    policy = (SERVICE_INDEX.get(pid) or {}).get("idle_policy") or {}
    limit = policy.get("days")
    if not stamp:
        return None, limit
    try:
        then = datetime.datetime.fromisoformat(stamp)
    except ValueError:
        return None, limit
    return (datetime.datetime.now() - then).days, limit


def print_idle_warnings(members: list[str]) -> None:
    warned = 0
    for pid in members:
        days, limit = idle_days(pid)
        if days is None or not limit:
            continue
        if days >= limit * 0.8:
            action = ((SERVICE_INDEX.get(pid) or {}).get("idle_policy") or {}).get("action", "warn")
            print(f"  idle: {pid} last seen {days} days ago (policy: {action} at {limit})")
            warned += 1
    if warned == 0:
        print("  idle: no member is near its idle limit.")


def price_per_tb(entry: dict) -> tuple[float | None, dict]:
    paid = entry.get("paid") or {}
    per_tb = paid.get("price_per_tb_month")
    if per_tb is None and paid.get("price_per_month") and paid.get("space_tb"):
        per_tb = paid["price_per_month"] / paid["space_tb"]
    return (float(per_tb) if per_tb is not None else None), paid


def print_cost_table() -> None:
    rows = []
    for pid, entry in SERVICE_INDEX.items():
        if entry.get("status") == "dead":
            continue
        per_tb, paid = price_per_tb(entry)
        if per_tb is None:
            continue
        rows.append((pid, entry, per_tb, paid))
    print()
    print(f"{'PROVIDER':<12}{'FREE':>9}  {'PAID PATH':<24}{'/TB/MO':>8}  EGRESS")
    print("-" * 76)
    for pid, entry, per_tb, paid in rows:
        free = f"{entry.get('free_gb')} GB" if entry.get("free_gb") else "no free"
        path = str(paid.get("plan") or "by use")[:25]
        egress = "free" if paid.get("no_egress") else "charged"
        print(f"{pid:<12}{free:>9}  {path:<24}{'$' + format(per_tb, '.2f'):>8}  {egress}")
    print("-" * 76)
    if not rows:
        print("No price data in the registry yet. Add a 'paid' block to an entry.")
        return
    cheapest = min(rows, key=lambda row: row[2])
    for target in (1, 10):
        cost = cheapest[2] * target
        print(f"Cheapest {target} TB: {cheapest[0]} at about ${cost:.0f}/month "
              f"(${cheapest[2]:.2f}/TB/month).")
    print("Prices are the ones written in providers.json. Check the provider site.")


# -------------------------------------------------- verify, fix and trash

TRASH_DIR = ".cloudpool-trash"


def resolve_pool(state: dict, name: str | None) -> str:
    saved = (state.get("pools") or {}).get(name or "default") or {}
    return saved.get("remote") or pool_remote(name)


def member_sources(state: dict, pool_name: str | None) -> list[str]:
    saved = (state.get("pools") or {}).get(pool_name or "default") or {}
    members = saved.get("members") or state["members"]
    sources = [f"{member}:" for member in members]
    if state["local"]:
        sources.append(state["local"])
    return sources


def join_source(source: str, path: str) -> str:
    if source.endswith(":"):
        return f"{source}{path}"
    return str(Path(source) / path)


def list_files(source: str) -> dict[str, dict]:
    proc = run_rclone(["lsjson", "-R", "--files-only", source])
    if proc.returncode != 0:
        return {}
    try:
        items = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        return {}
    found = {}
    for item in items:
        if not isinstance(item, dict) or not item.get("Path"):
            continue
        found[item["Path"]] = {
            "size": item.get("Size"),
            "mtime": item.get("ModTime"),
            "hashes": item.get("Hashes") or {},
        }
    return found


def pick_winner(group: list[dict], strategy: str) -> dict:
    if strategy == "largest":
        return max(group, key=lambda item: item.get("size") or 0)
    if strategy == "primary":
        return group[0]
    return max(group, key=lambda item: str(item.get("mtime") or ""))


def cmd_verify(args: argparse.Namespace) -> int:
    state = load_state()
    if not state["members"] and not state["local"]:
        print("The pool is empty. Add one:  python cloudpool.py add mega")
        return 2
    sources = member_sources(state, args.pool)
    if len(sources) < 2:
        print("error: verify compares two or more members. The pool has one.", file=sys.stderr)
        return 2

    groups: dict[str, list[dict]] = {}
    for source in sources:
        print(f"reading {source}")
        data = list_files(source)
        print(f"  {len(data)} file(s)")
        for path, info in data.items():
            groups.setdefault(path, []).append({"member": source, "path": path, **info})

    shared = {path: group for path, group in groups.items() if len(group) > 1}
    differ = []
    by_size = 0
    for path, group in shared.items():
        sizes = {item.get("size") for item in group}
        if len(sizes) > 1:
            differ.append((path, group))
            continue
        common = set.intersection(*(set((item.get("hashes") or {})) for item in group))
        if common:
            # Compare one hash type that every member has. MEGA has no MD5,
            # so comparing whole hash sets gives false differences.
            kind = sorted(common)[0]
            values = {(item["hashes"].get(kind) or "") for item in group}
            if len(values) > 1:
                differ.append((path, group))
            continue
        # No hash is common to all members. Size is all we can trust.
        by_size += 1

    print()
    print(f"{len(shared)} file(s) sit on more than one member.")
    if by_size:
        print(f"{by_size} of them share no hash, so size only was compared.")
    if not differ:
        print("All shared files match on size and on any hash the members share.")
        return 0

    print(f"{len(differ)} of them differ:")
    for path, group in differ[: args.max_files]:
        print(f"  {path}")
        for item in group:
            kinds = ",".join(sorted((item.get("hashes") or {}))) or "no hash"
            print(f"    {item['member']:<16}{human(item.get('size') or 0):>10}  "
                  f"{item.get('mtime')}  {kinds}")
    if len(differ) > args.max_files:
        print(f"  ... and {len(differ) - args.max_files} more. Use --max-files to show more.")

    if not args.fix:
        print()
        print("To copy the winner over the others:")
        print(f"  python cloudpool.py verify --fix --strategy {args.strategy}")
        return 1

    fixed = 0
    for path, group in differ[: args.max_files]:
        winner = pick_winner(group, args.strategy)
        for item in group:
            if item["member"] == winner["member"]:
                continue
            proc = run_rclone([
                "copyto",
                join_source(winner["member"], path),
                join_source(item["member"], path),
            ])
            if proc.returncode == 0:
                fixed += 1
            else:
                print(f"  could not copy to {item['member']}: {path}", file=sys.stderr)
    print(f"Copied {fixed} file(s) from the winning member.")
    return 0


def trash_stamp(folder: str) -> str | None:
    """'2026-12-12T15-00-00' -> date, else None."""
    head = folder.split("T")[0]
    try:
        return datetime.date.fromisoformat(head).isoformat()
    except ValueError:
        return None


def cmd_trash(args: argparse.Namespace) -> int:
    state = load_state()
    if not state["members"] and not state["local"]:
        print("The pool is empty. Add one:  python cloudpool.py add mega")
        return 2
    remote = resolve_pool(state, args.pool)
    action = args.action or "list"

    if action == "put":
        if not args.path:
            print("error: give the file, for example: trash put Photos/old.jpg", file=sys.stderr)
            return 2
        stamp = datetime.datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
        target = f"{TRASH_DIR}/{stamp}/{args.path.strip('/')}"
        proc = run_rclone(["moveto", f"{remote}:{args.path}", f"{remote}:{target}"])
        if proc.returncode != 0:
            print("error: the move failed. Is that path in the pool?", file=sys.stderr)
            return 1
        print(f"Moved to {target}")
        print("Restore it with:  python cloudpool.py trash restore " + target)
        return 0

    if action == "restore":
        if not args.path:
            print("error: give the trash path from `trash list`.", file=sys.stderr)
            return 2
        raw = args.path.strip().strip("/").replace("\\", "/")
        if not raw.startswith(TRASH_DIR + "/"):
            raw = f"{TRASH_DIR}/{raw}"
        parts = raw.split("/")
        if len(parts) < 3:
            print(f"error: give the path from `trash list`, {TRASH_DIR}/<stamp>/<file>", file=sys.stderr)
            return 2
        back = "/".join(parts[2:])
        proc = run_rclone(["moveto", f"{remote}:{raw}", f"{remote}:{back}"])
        if proc.returncode != 0:
            print("error: the restore failed.", file=sys.stderr)
            return 1
        print(f"Restored to {back}")
        return 0

    if action == "empty":
        stamps = []
        proc = run_rclone(["lsf", "--dirs-only", f"{remote}:{TRASH_DIR}"])
        for line in (proc.stdout or "").splitlines():
            name = line.strip().rstrip("/")
            if name:
                stamps.append(name)
        if not stamps:
            print("The trash is empty.")
            return 0
        keep_after = None
        if args.older_than:
            days = int(str(args.older_than).rstrip("d") or 0)
            keep_after = datetime.date.today() - datetime.timedelta(days=days)
        removed = 0
        for name in stamps:
            day = trash_stamp(name)
            if keep_after and day and datetime.date.fromisoformat(day) >= keep_after:
                continue
            if not args.confirm:
                print(f"would purge {TRASH_DIR}/{name}")
                continue
            run_rclone(["purge", f"{remote}:{TRASH_DIR}/{name}"])
            removed += 1
        if not args.confirm:
            print("Nothing was deleted. Add --confirm to delete these.")
        else:
            print(f"Purged {removed} trash folder(s).")
        return 0

    proc = run_rclone(["ls", f"{remote}:{TRASH_DIR}"])
    if proc.returncode != 0:
        print("The trash folder does not exist yet. It appears after the first "
              "`trash put`.")
        return 0
    lines = [line for line in (proc.stdout or "").splitlines() if line.strip()]
    if not lines:
        print("The trash is empty.")
        return 0
    print(f"{'SIZE':>10}  FILE")
    print("-" * 70)
    for line in lines:
        size, _, path = line.strip().partition(" ")
        try:
            readable = human(int(size))
        except ValueError:
            readable = size
        print(f"{readable:>10}  {TRASH_DIR}/{path.strip()}")
    print("-" * 70)
    print("This trash is a folder inside the pool, not the provider's own trash.")
    return 0


# ------------------------------------------------------------------- sync


def load_profiles(explicit: str | None = None) -> tuple[dict, str]:
    candidates = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    candidates.append(state_dir() / "sync-profiles.json")
    candidates.append(ROOT / "sync-profiles.json")
    for path in candidates:
        if path.is_file():
            data = _read_json(path)
            if data.get("profiles"):
                return data["profiles"], str(path)
    return {}, ""


def build_sync_command(name: str, profile: dict) -> list[str]:
    source = os.path.expanduser(str(profile.get("source") or ""))
    dest = profile.get("dest") or f"{POOL_NAME}:{name}"
    command = ["sync", source, dest]
    for rule in profile.get("filters") or []:
        rule = str(rule)
        # rclone wants one filter list, in order: + includes, - excludes.
        if rule.startswith("!"):
            command.extend(["--filter", f"- {rule[1:]}"])
        else:
            command.extend(["--filter", f"+ {rule}"])
    if profile.get("bwlimit"):
        command.extend(["--bwlimit", str(profile["bwlimit"])])
    if profile.get("extra_args"):
        command.extend(str(arg) for arg in profile["extra_args"])
    return command


def run_hook(command: str, fields: dict) -> None:
    text = command
    for key, value in fields.items():
        text = text.replace("{" + key + "}", str(value))
    print(f"hook: {text}")
    proc = subprocess.run(text, shell=True, capture_output=True, text=True, errors="replace")
    output = (proc.stdout or "") + (proc.stderr or "")
    for line in output.splitlines():
        if line.strip():
            print(f"  {line.strip()}")


def cmd_sync(args: argparse.Namespace) -> int:
    profiles, source_file = load_profiles(getattr(args, "profiles", None))
    if not profiles:
        print("No sync profiles found. Create sync-profiles.json next to the script:")
        print('  {"profiles": {"photos": {"source": "~/Pictures",')
        print('     "dest": "cloudpool:Photos", "filters": ["*.jpg", "!*.tmp"]}}}')
        return 2

    if args.list:
        print(f"{len(profiles)} profile(s) from {source_file}")
        print(f"{'PROFILE':<12}{'SOURCE':<28}{'DEST':<26}FILTERS")
        print("-" * 92)
        for name, profile in profiles.items():
            filters = " ".join(profile.get("filters") or []) or "all files"
            print(
                f"{name:<12}{str(profile.get('source', ''))[:27]:<28}"
                f"{str(profile.get('dest', ''))[:25]:<26}{filters}"
            )
        print("-" * 92)
        print("Run one:  python cloudpool.py sync --profile photos")
        return 0

    if args.profile:
        if args.profile not in profiles:
            print(f"error: no profile '{args.profile}'.", file=sys.stderr)
            print("Known: " + ", ".join(profiles), file=sys.stderr)
            return 2
        chosen = {args.profile: profiles[args.profile]}
    else:
        chosen = profiles

    state = load_state()
    results = state.setdefault("sync", {})
    failures = 0
    for name, profile in chosen.items():
        command = build_sync_command(name, profile)
        print(f"=== {name}: rclone " + " ".join(f'"{a}"' if " " in a else a for a in command))
        if args.dry_run:
            continue
        started = time.time()
        proc = run_rclone(command)
        seconds = int(time.time() - started)
        for stream in (proc.stdout, proc.stderr):
            for line in (stream or "").splitlines():
                if line.strip():
                    print(f"  {line.strip()}")
        ok = proc.returncode == 0
        results[name] = {
            "when": _now_stamp(),
            "exit": proc.returncode,
            "seconds": seconds,
        }
        save_state(state)
        print(f"{name}: {'done' if ok else 'FAILED'} in {seconds}s")
        if not ok:
            failures += 1
        hooks = profile.get("hooks") or {}
        hook = hooks.get("on_complete") if ok else hooks.get("on_error")
        if hook:
            run_hook(str(hook), {"profile": name, "exit": proc.returncode, "dest": profile.get("dest", "")})
    if args.dry_run:
        print("Dry run: nothing was copied.")
        return 0
    return 1 if failures else 0


def schedule_time(expression: str) -> tuple[str, str]:
    """'daily 02:00' or '0 2 * * *' -> ('DAILY', '02:00')."""
    text = str(expression or "").strip().lower()
    for word in ("daily at ", "daily ", "every day at ", "every day "):
        if text.startswith(word):
            return "DAILY", text[len(word):].strip()
    parts = text.split()
    if len(parts) == 5:
        minute, hour = parts[0], parts[1]
        if minute.isdigit() and hour.isdigit():
            return "DAILY", f"{int(hour):02d}:{int(minute):02d}"
        if minute == "0" and hour.startswith("*/"):
            return "HOURLY", f"{int(hour[2:] or 1):02d}:00"
    return "DAILY", "02:00"


def cmd_install_service(args: argparse.Namespace) -> int:
    script = str(Path(__file__).resolve())
    python = sys.executable
    profiles, _ = load_profiles(getattr(args, "profiles", None))
    if profiles and args.profile and args.profile not in profiles:
        print(f"error: no profile '{args.profile}'.", file=sys.stderr)
        return 2
    task = args.name or f"cloudpool-{args.profile or 'sync'}"
    run_command = f'"{python}" "{script}" sync --profile {args.profile}'
    kind, at = schedule_time(args.schedule)

    if platform.system() == "Windows":
        command = [
            "schtasks", "/Create", "/TN", task, "/SC", kind,
            "/ST", at, "/TR", run_command, "/F",
        ]
        print("Windows scheduled task command:")
        print("  " + " ".join(f'"{part}"' if " " in part else part for part in command))
        if args.dry_run:
            print("Dry run: the task was not created.")
            return 0
        proc = subprocess.run(command, capture_output=True, text=True, errors="replace")
        if proc.returncode != 0:
            print("error: schtasks failed:", file=sys.stderr)
            print((proc.stderr or proc.stdout).strip(), file=sys.stderr)
            print("Run the same command in a terminal that is started as administrator.", file=sys.stderr)
            return 1
        print(f"Scheduled task '{task}' created: every day at {at}.")
        print(f"Remove it with:  schtasks /Delete /TN {task} /F")
        return 0

    cron = f"{int(at.split(':')[0])} {int(at.split(':')[1])} * * *" if kind == "DAILY" else "0 * * * *"
    line = f"{cron} {run_command}  # {task}"
    print("Add this line to your crontab (crontab -e):")
    print("  " + line)
    if args.dry_run:
        print("Dry run: nothing was added.")
    return 0


def cmd_service(args: argparse.Namespace) -> int:
    action = args.action or "list"
    if platform.system() == "Windows":
        proc = subprocess.run(
            ["schtasks", "/Query", "/FO", "LIST"],
            capture_output=True, text=True, errors="replace",
        )
        lines = [line.strip() for line in (proc.stdout or "").splitlines()]
        names = []
        for index, line in enumerate(lines):
            if line.lower().startswith("taskname:") and index + 2 < len(lines):
                candidate = line.split(":", 1)[1].strip()
                if "cloudpool" in candidate.lower():
                    names.append(candidate)
        if action == "remove":
            if not args.name:
                print("error: give --name.", file=sys.stderr)
                return 2
            proc = subprocess.run(
                ["schtasks", "/Delete", "/TN", args.name, "/F"],
                capture_output=True, text=True, errors="replace",
            )
            print((proc.stdout or proc.stderr or "").strip())
            return proc.returncode
        if not names:
            print("No cloudpool scheduled task found.")
            return 0
        print("cloudpool scheduled tasks:")
        for name in names:
            print(f"  {name}")
        return 0

    print("On this system cloudpool does not install a service.")
    print("Use the crontab line that `install-service` prints.")
    return 0


# ------------------------------------------------------------- setup tools


def save_config_value(key: str, value) -> Path:
    data = _read_json(config_path()) if config_path().exists() else {}
    data[key] = value
    state_dir().mkdir(parents=True, exist_ok=True)
    config_path().write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return config_path()


def ask(prompt: str, default: str) -> str:
    try:
        answer = input(prompt)
    except EOFError:
        return default
    return answer.strip() or default


def cmd_init(args: argparse.Namespace) -> int:
    print("cloudpool setup wizard")
    print("=" * 56)
    choices = [
        service for service in SERVICE_INDEX.values()
        if service.get("status") == "alive" and service.get("rclone_type")
    ]
    print("Step 1/4: which providers do you have an account with?")
    for index, service in enumerate(choices, 1):
        free = f"{service.get('free_gb') or 0} GB"
        print(f"  {index:>2}. {service['id']:<12}{free:>7}  {str(service.get('note', ''))[:44]}")
    raw = ask("Numbers, comma separated (empty = skip): ", "")
    picks = []
    for part in raw.replace(" ", "").split(","):
        if part.isdigit() and 1 <= int(part) <= len(choices):
            picks.append(choices[int(part) - 1]["id"])

    state = load_state()
    for pid in picks:
        if pid not in state["members"]:
            state["members"].append(pid)
    if picks:
        save_state(state)
        print("Added: " + ", ".join(picks))

    print()
    print("Step 2/4: what should a new file do?")
    names = list(POLICIES)
    for index, name in enumerate(names, 1):
        print(f"  {index}. {name:<12}{POLICIES[name]['reads'][:48]}")
    choice = ask(f"Number 1-{len(names)} [1]: ", "1")
    policy = names[int(choice) - 1] if choice.isdigit() and 1 <= int(choice) <= len(names) else names[0]
    save_config_value("default_policy", policy)
    print(f"Policy saved: {policy}")

    print()
    print("Step 3/4: where should the drive appear?")
    default_target = "X:" if platform.system() == "Windows" else str(Path.home() / "CloudPool")
    target = ask(f"Target [{default_target}]: ", default_target)

    print()
    print("Step 4/4: logins")
    if picks:
        approve = ask("Approve the logins now? [y/N]: ", "n")
        if approve.lower().startswith("y") and rclone():
            existing = set(remote_names())
            for pid in picks:
                if pid in existing:
                    print(f"{pid}: already configured")
                    continue
                rtype = (SERVICE_INDEX.get(pid) or {}).get("rclone_type")
                print(f"{pid}: rclone config create {pid} {rtype}")
                subprocess.run([rclone(), "config", "create", pid, rtype])
    else:
        print("No provider chosen, so there is nothing to log in to.")

    print()
    print("=" * 56)
    print("Next steps:")
    print("  python cloudpool.py members")
    print("  python cloudpool.py pool")
    print(f"  python cloudpool.py mount --target {target}")
    return 0


def cmd_migrate(args: argparse.Namespace) -> int:
    name = args.name
    proc = run_rclone(["config", "show", name])
    if proc.returncode != 0:
        print(f"error: rclone has no remote '{name}'.", file=sys.stderr)
        return 2
    upstreams = ""
    for line in (proc.stdout or "").splitlines():
        if line.strip().startswith("upstreams"):
            upstreams = line.split("=", 1)[-1].strip()
            break
    if not upstreams:
        print(f"error: '{name}' has no upstreams setting, so it is not a union.", file=sys.stderr)
        return 2
    try:
        parts = shlex.split(upstreams)
    except ValueError:
        parts = upstreams.split()

    state = load_state()
    added, skipped = [], []
    for part in parts:
        if part.endswith(":") and len(part) > 1:
            remote = part[:-1]
            info = run_rclone(["config", "show", remote])
            rtype = ""
            for line in (info.stdout or "").splitlines():
                if line.strip().startswith("type"):
                    rtype = line.split("=", 1)[-1].strip()
                    break
            provider = next(
                (pid for pid, entry in SERVICE_INDEX.items()
                 if entry.get("rclone_type") == rtype and entry.get("status") != "dead"),
                None,
            )
            if remote not in state["members"]:
                state["members"].append(remote)
            added.append(f"{remote} ({rtype or 'unknown type'}"
                         + (f" as {provider}" if provider else "") + ")")
        else:
            path = Path(os.path.expanduser(part))
            if path.is_dir():
                state["local"] = str(path)
                added.append(f"local folder {path}")
            else:
                skipped.append(part)

    save_state(state)
    print(f"Read '{name}' with {len(parts)} upstream(s).")
    for line in added:
        print(f"  added {line}")
    for line in skipped:
        print(f"  skipped {line} (not a remote and not a folder)")
    print()
    print("Next:")
    print("  python cloudpool.py members")
    print("  python cloudpool.py pool")
    return 0


COMMAND_NAMES = [
    "sync", "install-service", "service", "config", "providers", "services",
    "add", "remove", "members", "local", "pool", "policies", "verify", "trash",
    "stats", "mount", "doctor", "quota", "bonus", "init", "migrate", "completion",
]


def cmd_completion(args: argparse.Namespace) -> int:
    shell = args.shell
    program = args.program or "cloudpool"
    words = " ".join(COMMAND_NAMES)
    if shell == "bash":
        print(f'complete -W "{words}" {program}')
    elif shell == "zsh":
        print(f"#compdef {program}")
        print(f"_arguments '1:command:({words})'")
    elif shell == "fish":
        for name in COMMAND_NAMES:
            print(f"complete -c {program} -f -a {name}")
    elif shell == "powershell":
        print(f"Register-ArgumentCompleter -Native -CommandName {program} -ScriptBlock {{")
        print("    param($wordToComplete, $commandAst, $cursorPosition)")
        print(f"    '{words}'.Split(' ') | Where-Object {{ $_ -like \"$wordToComplete*\" }} |")
        print("        ForEach-Object { [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_) }")
        print("}")
    else:
        print(f"error: '{shell}' is not supported.", file=sys.stderr)
        return 2
    return 0


# ------------------------------------------------------------ ec + registry


def providers_sync(args: argparse.Namespace) -> int:
    url = args.url or load_config().get("registry_url")
    if not url:
        print("error: give --url, or save one first:", file=sys.stderr)
        print("  python cloudpool.py config set registry_url https://example.com/providers.json", file=sys.stderr)
        return 2
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=30) as reply:
            raw = reply.read().decode("utf-8", "replace")
    except Exception as exc:  # network and TLS errors are all the same to the user
        print(f"error: cannot download {url}: {exc}", file=sys.stderr)
        return 1
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"error: {url} is not JSON: {exc}", file=sys.stderr)
        return 1
    entries = {pid: entry for pid, entry in _entries(data)}
    if not entries:
        print(f"error: no providers in {url}.", file=sys.stderr)
        return 1
    folder = custom_provider_dir()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "registry.json"
    target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    new = [pid for pid in entries if pid not in SERVICE_INDEX]
    known = [pid for pid in entries if pid in SERVICE_INDEX]
    print(f"Downloaded {len(entries)} provider(s) from {url}")
    print(f"  new: {len(new)}" + (f" ({', '.join(new[:8])})" if new else ""))
    print(f"  already known: {len(known)}")
    print(f"Saved to: {target}")
    print("Run `python cloudpool.py providers validate` to check the new entries.")
    return 0


def _build_gf() -> tuple[list[int], list[int]]:
    """Galois field tables for GF(256) with the 0x11d polynomial."""
    exp = [0] * 512
    log = [0] * 256
    value = 1
    for index in range(255):
        exp[index] = value
        log[value] = index
        value <<= 1
        if value & 0x100:
            value ^= 0x11D
    for index in range(255, 512):
        exp[index] = exp[index - 255]
    return exp, log


GF_EXP, GF_LOG = _build_gf()


def gf_mul(left: int, right: int) -> int:
    if left == 0 or right == 0:
        return 0
    return GF_EXP[GF_LOG[left] + GF_LOG[right]]


def gf_inv(value: int) -> int:
    return GF_EXP[255 - GF_LOG[value]]


def gf_matrix_inverse(matrix: list[list[int]]) -> list[list[int]]:
    size = len(matrix)
    work = [row[:] + [1 if i == j else 0 for j in range(size)] for i, row in enumerate(matrix)]
    for column in range(size):
        pivot = next((row for row in range(column, size) if work[row][column]), None)
        if pivot is None:
            raise ValueError("shards do not add up to a solvable set")
        work[column], work[pivot] = work[pivot], work[column]
        scale = gf_inv(work[column][column])
        work[column] = [gf_mul(value, scale) for value in work[column]]
        for row in range(size):
            if row != column and work[row][column]:
                factor = work[row][column]
                work[row] = [a ^ gf_mul(factor, b) for a, b in zip(work[row], work[column])]
    return [row[size:] for row in work]


def vander_row(index: int, parts: int) -> list[int]:
    return [GF_EXP[(index * power) % 255] if power else 1 for power in range(parts)]


def gf_row_times_matrix(row: list[int], matrix: list[list[int]]) -> list[int]:
    size = len(row)
    result = []
    for column in range(size):
        total = 0
        for index in range(size):
            total ^= gf_mul(row[index], matrix[index][column])
        result.append(total)
    return result


def ec_generator(k: int, n: int) -> list[list[int]]:
    """Rows whose first k entries are the identity, so shard j holds part j.

    Vandermonde rows scaled by the inverse of its top block: the matrix stays
    MDS, so any k of the n rows can still be inverted.
    """
    base = [vander_row(index, k) for index in range(n)]
    top_inverse = gf_matrix_inverse(base[:k])
    return [gf_row_times_matrix(row, top_inverse) for row in base]


def scale_bytes(data: bytes, factor: int) -> bytes:
    if factor == 0:
        return bytes(len(data))
    if factor == 1:
        return data
    table = bytes(gf_mul(factor, value) for value in range(256))
    return data.translate(table)


def xor_bytes(left: bytes, right: bytes) -> bytes:
    return (int.from_bytes(left, "big") ^ int.from_bytes(right, "big")).to_bytes(len(left), "big")


def cmd_ec(args: argparse.Namespace) -> int:
    print("Note: `ec` is experimental. It is not part of the pooled drive,"
          " and it is slow on large files.")
    action = args.action or "split"
    if action == "split":
        return ec_split(args)
    if action == "join":
        return ec_join(args)
    print(f"error: unknown action '{action}'.", file=sys.stderr)
    return 2


EC_BLOCK = 1 << 20  # data bytes per block, so memory stays small


def ec_split(args: argparse.Namespace) -> int:
    source = Path(args.file).expanduser()
    if not source.is_file():
        print(f"error: '{source}' is not a file.", file=sys.stderr)
        return 2
    k, n = args.k, args.n
    if k < 1 or n <= k:
        print("error: need 1 <= k < n. Example: --k 3 --n 5", file=sys.stderr)
        return 2
    size = source.stat().st_size
    # One block of data is cut into k parts of the same size, so the
    # block is part_size * k bytes, a little over EC_BLOCK.
    part_size = max(1, -(-min(EC_BLOCK, size) // k))
    block = part_size * k
    blocks = max(1, -(-size // block))
    shard_size = blocks * part_size
    folder = Path(args.dest).expanduser() if args.dest else source.parent
    folder.mkdir(parents=True, exist_ok=True)
    generator = ec_generator(k, n)
    writers = [(folder / f"{source.name}.shard{index}").open("wb") for index in range(n)]
    try:
        with source.open("rb") as handle:
            for _ in range(blocks):
                data = handle.read(block)
                data += bytes(block - len(data))
                pieces = [data[i * part_size:(i + 1) * part_size] for i in range(k)]
                for index, row in enumerate(generator):
                    blob = bytes(part_size)
                    for part, factor in zip(pieces, row):
                        blob = xor_bytes(blob, scale_bytes(part, factor))
                    writers[index].write(blob)
    finally:
        for writer in writers:
            writer.close()
    manifest = folder / f"{source.name}.ec.json"
    manifest.write_text(
        json.dumps({"file": source.name, "size": size, "k": k, "n": n,
                    "block_size": block, "part_size": part_size,
                    "blocks": blocks, "shard_size": shard_size}, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Split {source.name} ({human(size)}) into {n} shards of {human(shard_size)}.")
    print(f"Any {k} of them can rebuild the file. Full set is in {folder}")
    print(f"Manifest: {manifest.name}")
    print("Put each shard on a different member, or use `sync` with a profile.")
    return 0


def ec_join(args: argparse.Namespace) -> int:
    folder = Path(args.folder).expanduser()
    manifest_path = folder / args.manifest if args.manifest else None
    if manifest_path is None:
        found = sorted(folder.glob("*.ec.json"))
        if not found:
            print(f"error: no *.ec.json manifest in {folder}", file=sys.stderr)
            return 2
        manifest_path = found[0]
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: cannot read {manifest_path}: {exc}", file=sys.stderr)
        return 2
    name = manifest.get("file") or "rebuilt.bin"
    size = int(manifest.get("size") or 0)
    k = int(manifest.get("k") or args.k)
    n = int(manifest.get("n") or args.n)
    # Older manifests hold one part per shard and have only shard_size.
    blocks = int(manifest.get("blocks") or 1)
    part_size = int(manifest.get("part_size") or manifest.get("shard_size") or 0)
    shard_size = int(manifest.get("shard_size") or part_size * blocks)
    if part_size <= 0 or blocks < 1:
        print("error: the manifest has no shard size.", file=sys.stderr)
        return 2

    available = []
    for index in range(n):
        path = folder / f"{name}.shard{index}"
        if path.is_file():
            available.append((index, path))
    if len(available) < k:
        print(f"error: only {len(available)} shard(s) here, and {k} are needed.", file=sys.stderr)
        return 1
    chosen = available[:k]
    wrong = [path.name for _, path in chosen if path.stat().st_size != shard_size]
    if wrong:
        print(f"error: {', '.join(wrong)} has the wrong size. "
              "Check that the files match the manifest.", file=sys.stderr)
        return 1

    generator = ec_generator(k, n)
    matrix = [generator[index] for index, _ in chosen]
    try:
        inverse = gf_matrix_inverse(matrix)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    # shards = generator * parts, so parts = inverse * shards.
    # Each block is read, rebuilt and written on its own, so the memory
    # stays near (k + n) * part_size, not the size of the file.
    output = Path(args.output).expanduser() if args.output else folder / f"{name}.rebuilt"
    handles = [path.open("rb") for _, path in chosen]
    written = 0
    try:
        with output.open("wb") as out:
            for _ in range(blocks):
                blobs = [handle.read(part_size) for handle in handles]
                rebuilt = []
                for column in range(k):
                    total = bytes(part_size)
                    for position, blob in enumerate(blobs):
                        factor = inverse[column][position]
                        if factor:
                            total = xor_bytes(total, scale_bytes(blob, factor))
                    rebuilt.append(total)
                chunk = b"".join(rebuilt)
                if size:
                    chunk = chunk[: max(0, size - written)]
                out.write(chunk)
                written += len(chunk)
                if size and written >= size:
                    break
    finally:
        for handle in handles:
            handle.close()
    print(f"Used {len(chosen)} of {n} shard(s) to rebuild {name}.")
    print(f"Wrote {output} ({human(size)})")
    print("Compare it with the original before you trust it.")
    return 0


# ----------------------------------------------------------------- entry


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cloudpool",
        description="Join cloud accounts you own into one drive, with rclone.",
        epilog="Storage limits are real. Read the README before you count on many terabytes.",
    )
    parser.add_argument("--version", action="version", version=f"cloudpool {VERSION}")
    parser.add_argument(
        "--providers-file",
        help="use this provider registry file instead of the default ones",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("sync", help="run a backup profile with rclone sync")
    p.add_argument("--profile", help="which profile to run (default: all)")
    p.add_argument("--list", action="store_true", help="show the profiles")
    p.add_argument("--profiles", help="path to sync-profiles.json")
    p.add_argument("--dry-run", action="store_true", help="print the commands only")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("install-service", help="schedule a sync profile to run daily")
    p.add_argument("--profile", help="profile to run")
    p.add_argument("--name", help="name of the scheduled task")
    p.add_argument("--schedule", default="daily 02:00", help='for example "daily 02:00" or "0 2 * * *"')
    p.add_argument("--profiles", help="path to sync-profiles.json")
    p.add_argument("--dry-run", action="store_true", help="print the command only")
    p.set_defaults(func=cmd_install_service)

    p = sub.add_parser("service", help="list or remove the scheduled tasks")
    p.set_defaults(func=cmd_service, action=None, name=None)
    ssub = p.add_subparsers(dest="action")
    q = ssub.add_parser("list", help="show cloudpool scheduled tasks")
    q.set_defaults(func=cmd_service, name=None)
    q = ssub.add_parser("remove", help="delete one task")
    q.add_argument("--name", required=True)
    q.set_defaults(func=cmd_service)

    p = sub.add_parser("ec", help="experimental: split a file into shards that survive lost members")
    p.set_defaults(func=cmd_ec, action=None)
    esub = p.add_subparsers(dest="action")
    q = esub.add_parser("split", help="make k data shards and n-k parity shards")
    q.add_argument("file")
    q.add_argument("--k", type=int, default=3, help="shards needed to rebuild (default 3)")
    q.add_argument("--n", type=int, default=5, help="shards in total (default 5)")
    q.add_argument("--dest", help="folder for the shards (default: beside the file)")
    q.set_defaults(func=cmd_ec)
    q = esub.add_parser("join", help="rebuild the file from any k shards")
    q.add_argument("folder")
    q.add_argument("--manifest", help="name of the .ec.json file")
    q.add_argument("--k", type=int, default=3)
    q.add_argument("--n", type=int, default=5)
    q.add_argument("--output", help="where to write the rebuilt file")
    q.set_defaults(func=cmd_ec)

    p = sub.add_parser("init", help="set up the pool with questions")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("migrate", help="copy members out of an rclone union")
    p.add_argument("name", help="name of the existing rclone union remote")
    p.set_defaults(func=cmd_migrate)

    p = sub.add_parser("completion", help="print a shell completion script")
    p.add_argument("shell", choices=["bash", "zsh", "fish", "powershell"])
    p.add_argument("--program", help="command name to complete (default cloudpool)")
    p.set_defaults(func=cmd_completion)

    p = sub.add_parser("config", help="show or set the saved settings")
    p.set_defaults(func=cmd_config, action=None, key=None, value=None)
    csub = p.add_subparsers(dest="action")
    q = csub.add_parser("show", help="show every setting and where it comes from")
    q.set_defaults(func=cmd_config, key=None, value=None)
    q = csub.add_parser("set", help="save one setting")
    q.add_argument("key")
    q.add_argument("value")
    q.set_defaults(func=cmd_config)
    q = csub.add_parser("unset", help="remove one setting")
    q.add_argument("key")
    q.set_defaults(func=cmd_config, value=None)
    q = csub.add_parser("path", help="show where the files live")
    q.set_defaults(func=cmd_config, key=None, value=None)

    p = sub.add_parser("providers", help="inspect and edit the provider registry")
    p.set_defaults(func=cmd_providers)
    psub = p.add_subparsers(dest="action")
    q = psub.add_parser("list", help="list providers")
    q.add_argument("--json", action="store_true", help="print the registry as JSON")
    q.add_argument("--tag", help="show only providers with this tag")
    q.add_argument("--alive", action="store_true", help="show only live providers")
    q.set_defaults(func=cmd_providers)
    q = psub.add_parser("show", help="print one provider as JSON")
    q.add_argument("id")
    q.set_defaults(func=cmd_providers)
    q = psub.add_parser("add", help="add your own provider")
    q.add_argument("id")
    q.add_argument("--type", required=True, help="rclone backend type, for example b2")
    q.add_argument("--free-gb", type=float, default=0, help="free space in GB")
    q.add_argument("--url", help="provider web page")
    q.add_argument("--tags", help="comma separated tags")
    q.add_argument("--tier", help="free, freemium, paid or self-hosted")
    q.add_argument("--max-file", help="biggest file the free plan takes")
    q.add_argument("--display-name", help="name to show")
    q.add_argument("--note", help="one line about the catch")
    q.set_defaults(func=cmd_providers)
    q = psub.add_parser("remove", help="hide a provider from the registry")
    q.add_argument("id")
    q.set_defaults(func=cmd_providers)
    q = psub.add_parser("validate", help="check rclone types and fields")
    q.set_defaults(func=cmd_providers)
    q = psub.add_parser("search", help="find a provider by word or tag")
    q.add_argument("text")
    q.set_defaults(func=cmd_providers)
    q = psub.add_parser("export", help="print the registry as JSON")
    q.set_defaults(func=cmd_providers)
    q = psub.add_parser("import", help="read providers from a JSON file")
    q.add_argument("path")
    q.set_defaults(func=cmd_providers)
    q = psub.add_parser("sync", help="download a provider list from a URL")
    q.add_argument("--url", help="where the JSON list lives")
    q.set_defaults(func=providers_sync)

    p = sub.add_parser("services", help="list free tiers and whether they still exist")
    p.add_argument("--notes", action="store_true", help="show the catch for each provider")
    p.set_defaults(func=cmd_services)

    p = sub.add_parser("add", help="add a provider account to the pool list")
    p.add_argument("service", help="provider id, for example mega")
    p.add_argument("--name", help="rclone remote name (default: the provider id)")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("remove", help="drop a member from the pool list")
    p.add_argument("name")
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("members", help="show the pool list and its state")
    p.add_argument("--json", action="store_true", help="print the list as JSON")
    p.set_defaults(func=cmd_members)

    p = sub.add_parser("local", help="add a local folder to the pool")
    p.add_argument("path")
    p.set_defaults(func=cmd_local)

    p = sub.add_parser("pool", help="build or rebuild the union remote")
    p.add_argument("--dry-run", action="store_true", help="print the rclone command only")
    p.add_argument("--mirror", action="store_true", help="write every file to every member")
    p.add_argument("--policy", help="epmfs, mfs, lus, newest, rand, all, cost_aware, tiered, quota_guard")
    p.add_argument("--pool-name", help="name for a second pool (default: default)")
    p.add_argument("--members", help="use only these members, for example mega,google")
    p.add_argument("--tier-order", help="for policy tiered: members first, in this order")
    p.add_argument("--config", help="path to pool-config.json")
    p.add_argument("--min-free", default="1G", help="skip members with less free space (default 1G)")
    p.set_defaults(func=cmd_pool)

    p = sub.add_parser("policies", help="list the write policies")
    p.set_defaults(func=cmd_policies)

    p = sub.add_parser("verify", help="compare the same file across members")
    p.add_argument("--pool", help="which pool to check (default: default)")
    p.add_argument("--fix", action="store_true", help="copy the winner over the others")
    p.add_argument(
        "--strategy",
        default="newest",
        choices=["newest", "largest", "primary"],
        help="which copy wins (default newest)",
    )
    p.add_argument("--max-files", type=int, default=20, help="how many files to show or fix")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("trash", help="keep deleted files in a pool folder first")
    p.set_defaults(func=cmd_trash, action=None, path=None)
    tsub = p.add_subparsers(dest="action")
    q = tsub.add_parser("list", help="show what is in the trash")
    q.add_argument("--pool")
    q.set_defaults(func=cmd_trash, path=None)
    q = tsub.add_parser("put", help="move a pool path into the trash")
    q.add_argument("path")
    q.add_argument("--pool")
    q.set_defaults(func=cmd_trash)
    q = tsub.add_parser("restore", help="move a trash path back")
    q.add_argument("path")
    q.add_argument("--pool")
    q.set_defaults(func=cmd_trash)
    q = tsub.add_parser("empty", help="delete old trash folders")
    q.add_argument("--older-than", help="keep folders newer than this, for example 30d")
    q.add_argument("--confirm", action="store_true", help="really delete")
    q.add_argument("--pool")
    q.set_defaults(func=cmd_trash)

    p = sub.add_parser("stats", help="measure real free space per member and pooled")
    p.add_argument("--cost", action="store_true", help="add the paid-price table")
    p.add_argument("--json", action="store_true", help="print the numbers as JSON")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("mount", help="mount the pool as a disk")
    p.add_argument("--target", help="drive letter on Windows, mount path elsewhere")
    p.add_argument("--pool", help="which pool to mount (default: default)")
    p.add_argument("--cache-size", help="local write cache size (default 10G)")
    p.add_argument(
        "--cache-mode",
        choices=["off", "minimal", "writes", "full"],
        help="rclone VFS cache mode (default writes)",
    )
    p.add_argument("--cache-max-age", help="drop cached files after this time, for example 1h")
    p.add_argument("--dir-cache-time", default="1m", help="how long folder lists stay cached")
    p.add_argument("--bwlimit-up", help="upload limit, for example 1M")
    p.add_argument("--bwlimit-down", help="download limit, for example 10M")
    p.add_argument(
        "--bwlimit-schedule",
        help='time based limits as rclone reads them, for example "08:00,500k 18:00,5M"',
    )
    p.add_argument("--read-only", action="store_true", help="mount without write access")
    p.add_argument("--dry-run", action="store_true", help="print the rclone command only")
    p.add_argument("--volname", default="CloudPool", help="name the drive shows")
    p.add_argument("--daemon", action="store_true", help="run in the background (not on Windows)")
    p.set_defaults(func=cmd_mount)

    p = sub.add_parser("doctor", help="check rclone, WinFsp or FUSE, and members")
    p.add_argument("--deep", action="store_true", help="test each member login and answer time")
    p.add_argument("--speed", action="store_true", help="copy a small test file up and down")
    p.add_argument("--idle", action="store_true", help="warn about accounts near their idle limit")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("quota", help="show or record transfer use against provider limits")
    p.set_defaults(func=cmd_quota, provider=None)
    qsub = p.add_subparsers(dest="action")
    q = qsub.add_parser("show", help="show the counters")
    q.set_defaults(func=cmd_quota, provider=None)
    q = qsub.add_parser("add", help="record a transfer you made")
    q.add_argument("provider")
    q.add_argument("--download", help="amount to record, for example 2G")
    q.add_argument("--upload", help="amount to record, for example 500M")
    q.set_defaults(func=cmd_quota)
    q = qsub.add_parser("reset", help="clear the counters")
    q.add_argument("provider", nargs="?")
    q.set_defaults(func=cmd_quota)

    p = sub.add_parser("bonus", help="show free-space bonuses and mark them claimed")
    p.add_argument("provider", nargs="?")
    p.add_argument("--claim", help="mark one bonus as done")
    p.add_argument("--referrals", type=int, help="how many referrals you made")
    p.set_defaults(func=cmd_bonus)
    return parser


def main(argv: list[str] | None = None) -> int:
    global PROVIDERS, SERVICE_INDEX, REGISTRY_SOURCE
    parser = build_parser()
    args = parser.parse_args(argv)
    PROVIDERS, REGISTRY_SOURCE = load_providers(getattr(args, "providers_file", None))
    load_plugins()
    SERVICE_INDEX = {pid: {**entry, "id": pid} for pid, entry in PROVIDERS.items()}
    return args.func(args)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nStopped.")
        raise SystemExit(130)
