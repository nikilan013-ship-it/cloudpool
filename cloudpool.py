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
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

VERSION = "1.0.0"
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


def build_upstreams(state: dict) -> list[str]:
    upstreams = [upstream_of(m) for m in state["members"]]
    if state["local"]:
        # A local folder is an upstream too. rclone wants the path in quotes
        # when it has a space, and no "local=" prefix.
        upstreams.append(f'"{state["local"]}"')
    return upstreams


def cmd_pool(args: argparse.Namespace) -> int:
    state = load_state()
    if not state["members"] and not state["local"]:
        print("Nothing to pool. Add a member first:  python cloudpool.py add mega")
        return 2

    upstreams = build_upstreams(state)
    # The union backend refuses to point at a single upstream.
    if len(upstreams) < 2:
        print("error: a pool needs at least two members, and you have one.", file=sys.stderr)
        print("Add a second account, or a local folder:", file=sys.stderr)
        print("  python cloudpool.py add onedrive", file=sys.stderr)
        print("  python cloudpool.py local C:/path/to/folder", file=sys.stderr)
        return 2

    missing = [m for m in state["members"] if m not in set(remote_names())]
    if missing and not args.dry_run:
        print("error: these remotes are not configured in rclone:", ", ".join(missing), file=sys.stderr)
        print("Configure each one once:  rclone config create <name> <type>", file=sys.stderr)
        return 2

    # epmfs = existing path, most free space. New files go to the member
    # with the most room that already has the folder.
    create_policy = "all" if args.mirror else "epmfs"
    args_list = [
        "config", "create", POOL_NAME, "union",
        "upstreams", " ".join(upstreams),
        "action_policy", "epall",
        "create_policy", create_policy,
        "search_policy", "ff",
        "min_free_space", args.min_free,
    ]
    if args.dry_run:
        print("rclone " + " ".join(f'"{a}"' if " " in a else a for a in args_list))
        return 0

    run_rclone(args_list, check=True)
    print(f"Pool remote '{POOL_NAME}:' is built from {len(upstreams)} member(s).")
    if args.mirror:
        print("Mode: mirror. Every write goes to every member (uses N copies of the space).")
    else:
        print("Mode: pool. Each file lands on one member with the most free space.")
    print()
    print("Show real capacity:  python cloudpool.py stats")
    print("Mount as a disk:     python cloudpool.py mount")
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

    print(f"{'MEMBER':<14}{'TOTAL':>12}{'USED':>12}{'FREE':>12}  NOTE")
    print("-" * 76)
    for member in state["members"]:
        proc = run_rclone(["about", f"{member}:", "--json"])
        if proc.returncode != 0:
            unknown.append(member)
            print(f"{member:<14}{'-':>12}{'-':>12}{'-':>12}  about not supported or login expired")
            continue
        try:
            data = json.loads(proc.stdout or "{}")
        except json.JSONDecodeError:
            unknown.append(member)
            print(f"{member:<14}{'-':>12}{'-':>12}{'-':>12}  unreadable reply")
            continue
        total = int(data.get("total") or 0)
        used = int(data.get("used") or 0)
        free = int(data.get("free") or 0)
        measured += 1
        for key, value in (("total", total), ("used", used), ("free", free)):
            totals[key] += value
        print(f"{member:<14}{human(total):>12}{human(used):>12}{human(free):>12}  ok")

    if state["local"]:
        try:
            usage = shutil.disk_usage(state["local"])
        except OSError:
            unknown.append("(local)")
            print(f"{'(local)':<14}{'-':>12}{'-':>12}{'-':>12}  folder is missing")
        else:
            measured += 1
            totals["total"] += usage.total
            totals["used"] += usage.used
            totals["free"] += usage.free
            print(
                f"{'(local)':<14}{human(usage.total):>12}{human(usage.used):>12}"
                f"{human(usage.free):>12}  ok"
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
    return 0


def cmd_mount(args: argparse.Namespace) -> int:
    state = load_state()
    if not state["members"] and not state["local"]:
        print("The pool is empty. Add one:  python cloudpool.py add mega")
        return 2
    if POOL_NAME not in set(remote_names()):
        print(f"error: the pool remote '{POOL_NAME}:' does not exist yet.", file=sys.stderr)
        print("Build it first:  python cloudpool.py pool", file=sys.stderr)
        return 2

    is_windows = platform.system() == "Windows"
    target = args.target or ("X:" if is_windows else str(Path.home() / "CloudPool"))
    cache = Path(os.environ.get("TEMP", "/tmp")) / "cloudpool-cache"

    command = [
        "mount", f"{POOL_NAME}:", target,
        "--vfs-cache-mode", "writes",
        "--vfs-cache-max-size", args.cache_size,
        "--cache-dir", str(cache),
        "--dir-cache-time", "1m",
        "--volname", "CloudPool",
    ]
    if is_windows:
        command.append("--network-mode")
    elif args.daemon:
        command.append("--daemon")

    print("Running:")
    print("  rclone " + " ".join(f'"{a}"' if " " in a else a for a in command))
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
    return 0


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
    p.set_defaults(func=cmd_members)

    p = sub.add_parser("local", help="add a local folder to the pool")
    p.add_argument("path")
    p.set_defaults(func=cmd_local)

    p = sub.add_parser("pool", help="build or rebuild the union remote")
    p.add_argument("--dry-run", action="store_true", help="print the rclone command only")
    p.add_argument("--mirror", action="store_true", help="write every file to every member")
    p.add_argument("--min-free", default="1G", help="skip members with less free space (default 1G)")
    p.set_defaults(func=cmd_pool)

    p = sub.add_parser("stats", help="measure real free space per member and pooled")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("mount", help="mount the pool as a disk")
    p.add_argument("--target", help="drive letter on Windows, mount path elsewhere")
    p.add_argument("--cache-size", default="10G", help="local write cache size (default 10G)")
    p.add_argument("--daemon", action="store_true", help="run in the background (not on Windows)")
    p.set_defaults(func=cmd_mount)

    p = sub.add_parser("doctor", help="check rclone, WinFsp or FUSE, and members")
    p.set_defaults(func=cmd_doctor)
    return parser


def main(argv: list[str] | None = None) -> int:
    global PROVIDERS, SERVICE_INDEX, REGISTRY_SOURCE
    parser = build_parser()
    args = parser.parse_args(argv)
    PROVIDERS, REGISTRY_SOURCE = load_providers(getattr(args, "providers_file", None))
    SERVICE_INDEX = {pid: {**entry, "id": pid} for pid, entry in PROVIDERS.items()}
    return args.func(args)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nStopped.")
        raise SystemExit(130)
