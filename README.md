<p align="center">
  <img src="assets/logo.svg" alt="cloudpool" width="660">
</p>

**One drive, built from the cloud storage accounts you own.**

[![License: MIT](https://img.shields.io/badge/license-MIT-informational.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org/)
[![Platform: Windows | Linux | macOS](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey.svg)]()
[![Dependencies: none](https://img.shields.io/badge/dependencies-none-success.svg)]()
[![Release](https://img.shields.io/github/v/release/nikilan013-ship-it/cloudpool?display_name=tag)](https://github.com/nikilan013-ship-it/cloudpool/releases)
[![Dashboard](https://img.shields.io/badge/screenshot-dashboard-blue.svg)](assets/dashboard.png)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support%20the%20project-FFDD00.svg?logo=buy-me-a-coffee&logoColor=black)](https://buymeacoffee.com/nikilan)

cloudpool joins the cloud accounts you already own into one drive, using
[rclone](https://rclone.org/). You sign in to each provider once with
rclone. cloudpool builds the pool, measures the real capacity and mounts it
as a normal disk.

Each file is stored whole on one member, chosen by policy. Total free space
adds up across members, and no provider has to be trusted with your login.

```
local disk ─┐
mega:       ├──► union remote  cloudpool: ──►  X:  (one drive)
pcloud:     │
drive:      ┘
```

![The cloudpool dashboard](assets/dashboard.png)

## Download for Windows

Get `CloudPool.exe` from the [latest release](https://github.com/nikilan013-ship-it/cloudpool/releases/latest). It is one file, about 7 MB, and needs no Python. It still needs rclone and WinFsp:

```powershell
winget install Rclone.Rclone
winget install WinFsp.WinFsp
```

Double-click it to open the dashboard. In a terminal, type `.\CloudPool.exe` wherever this page says `python cloudpool.py`. Windows may say the publisher is unknown, because the file is not code-signed. The release page lists its SHA-256 so you can check your download. To update, download the newest file.

## Quick start

```bash
python cloudpool.py services --notes   # what is available
python cloudpool.py add mega           # add your account
rclone config create mega mega         # sign in once
python cloudpool.py pool               # build the union remote
python cloudpool.py mount              # Windows: X:, elsewhere: ~/CloudPool
```

A pool needs at least two members. rclone does not accept a union with one
upstream, so add a second account or a local folder:

```bash
python cloudpool.py local D:/Archive
python cloudpool.py pool
```

## Features

- **One drive.** A drive letter on Windows, or a mount path on Linux and
  macOS, for every account in the pool.
- **Write policies.** Nine policies, including free-tier-first, tier-ordered
  and quota-aware placement.
- **Measured capacity.** `stats` asks every member for its real free space.
- **Health and quota.** Reachability, speed and idle checks, transfer
  counters, and free-tier bonus tracking.
- **Copy checks.** `verify` compares copies on different members and repairs
  them; `trash` keeps deleted files in the pool for a while.
- **Scheduled backups.** Sync profiles with filters and hooks, run by
  Task Scheduler or cron.
- **Configuration and plugins.** A settings file, environment overrides and
  custom policies loaded from Python files.
- **Dashboard.** A local page that shows the pool and runs the main actions.
- **Small footprint.** One Python file, standard library only.

## Requirements

| | |
|---|---|
| Python | 3.9 or newer, no third-party packages |
| rclone | 1.60 or newer |
| WinFsp | Windows only, needed for the drive letter |

## Install

1. Install rclone from [rclone.org/install](https://rclone.org/install/), or
   `winget install Rclone.Rclone` on Windows.
2. On Windows, install WinFsp from [winfsp.dev/rel](https://winfsp.dev/rel/),
   or `winget install WinFsp.WinFsp`.
3. Clone the repository:

   ```bash
   git clone https://github.com/nikilan013-ship-it/cloudpool.git
   cd cloudpool
   ```

If rclone is installed by winget, its folder may not be on `PATH`. Copy
`rclone.exe` to a folder that is, or add the folder to `PATH`. `doctor`
reports what it finds.

## Command reference

| Command | Purpose |
|---|---|
| `add`, `remove`, `members`, `local` | Manage the member list |
| `pool` | Build or rebuild the union remote |
| `mount` | Mount the pool as a disk |
| `stats` | Measure free and used space per member |
| `doctor` | Check rclone, WinFsp and each member |
| `quota` | Show or record transfer use against provider limits |
| `bonus` | Show free-space bonuses and record claims |
| `services` | List providers, free tiers and status |
| `providers` | Inspect and edit the provider registry |
| `policies` | List the write policies |
| `verify` | Compare copies of the same file across members |
| `trash` | Move deleted files to a pool folder first |
| `sync` | Run a backup profile |
| `install-service`, `service` | Schedule a profile, list or remove tasks |
| `config` | Show or set saved settings |
| `init` | Set up the pool with questions |
| `migrate` | Copy members out of an existing rclone union |
| `completion` | Print a shell completion script |
| `ec` | Split a file into erasure-coded shards (experimental) |

Every command has detailed help, for example `python cloudpool.py mount --help`.

## Policies

A policy decides where a new file goes. The first six map to rclone union
policies. The last three add a member filter.

| Policy | Behaviour |
|---|---|
| `epmfs` | Most free space, but only on a member that already has the folder. Default. |
| `mfs` | The member with the most free space. |
| `lus` | The member with the least used space. |
| `newest` | The member with the newest copy. |
| `rand` | A random member. |
| `all` | Every member, so each write is a full copy. Uses N copies of the space. |
| `cost_aware` | Free plans first; paid plans only when the free ones are full. |
| `tiered` | The members you list first, then the rest. |
| `quota_guard` | Leaves out members near their transfer limit or under `--min-free`. |

```bash
python cloudpool.py pool --policy cost_aware
python cloudpool.py pool --policy tiered --tier-order mega,google
python cloudpool.py pool --min-free 5G
python cloudpool.py pool --members mega,google
```

rclone gives one policy to the whole union, so there is no per-folder
policy. Use a second named pool for a different rule:

```bash
python cloudpool.py pool --pool-name archive --policy quota_guard
python cloudpool.py pool --pool-name mirror --policy all
python cloudpool.py mount --pool archive --target A:
```

Each named pool is a separate rclone remote, such as `cloudpool-archive:`.

## Mount options

```bash
python cloudpool.py mount --cache-size 20G       # larger local write cache
python cloudpool.py mount --cache-mode full      # off, minimal, writes or full
python cloudpool.py mount --cache-max-age 1h     # drop cached files sooner
python cloudpool.py mount --bwlimit-up 1M        # limit upload speed
python cloudpool.py mount --bwlimit-down 10M     # limit download speed
python cloudpool.py mount --bwlimit-schedule "08:00,500k 18:00,5M"
python cloudpool.py mount --read-only            # no writes
python cloudpool.py mount --dry-run              # print the rclone command
```

Unmount with Ctrl+C in the mount window. On Windows you can also right-click
the drive and choose Eject.

## Dashboard

A local page shows the pool: free space, members, policy and health checks.
It also keeps a small history in `~/.cloudpool/dashboard.json`.

- **Connect.** Pick a provider and press Add to put it in the pool list. The
  page then tells you the `rclone config create` command to sign in once in a
  terminal.
- **Verify.** Check copies from the page. The result and its time stay in a
  card and in the history.
- **Analytics.** Every space measurement becomes a sample, and the page draws
  free space over time. Samples older than 240 are dropped.

It has buttons to rebuild the pool, check copies and measure space again.

```bash
python cloudpool_dashboard.py
```

The page opens at `http://127.0.0.1:8765/` and listens on this PC only. It
needs no account and sends nothing to the internet. `CloudPool.bat` starts
it with one double-click. Close the console window to stop it.

## Capacity, quota and health

```bash
python cloudpool.py stats              # free space per member, and pooled
python cloudpool.py stats --cost       # free space plus the paid price per TB
python cloudpool.py quota              # counters and limits
python cloudpool.py quota add mega --download 2G
python cloudpool.py quota reset mega
python cloudpool.py bonus              # free-space bonuses
python cloudpool.py bonus mega --claim mobile_app
```

rclone does not report transfer use, so the quota counters hold only the
values you record. Limits and prices come from `providers.json`; check them
on the provider site before you rely on them. A bonus is granted by the
provider after the task; `--claim` only records that the task is done.

Health checks:

```bash
python cloudpool.py doctor --deep      # login, response time, quota warning
python cloudpool.py doctor --speed     # one 256 KiB file up and down, then deleted
python cloudpool.py doctor --idle      # warn about accounts near their idle limit
```

## Providers

The provider list is data, not code. It lives in `providers.json`. The registry
is read in this order, first match wins:

1. `--providers-file PATH`
2. the `CLOUDPOOL_PROVIDERS_FILE` environment variable
3. `~/.cloudpool/providers.json`
4. `providers.json` next to the script
5. the built-in copy in the script, used only when no file is found

Files in `~/.cloudpool/providers/custom/` are merged on top, so your own
entries win.

```bash
python cloudpool.py providers list                 # table of providers
python cloudpool.py providers list --alive --json  # live ones, as JSON
python cloudpool.py providers show mega            # one provider, as JSON
python cloudpool.py providers search s3-compatible # search by word or tag
python cloudpool.py providers add mynas \
    --type webdav --url https://nas.local --free-gb 0 --tags self-hosted
python cloudpool.py providers remove mediafire
python cloudpool.py providers validate             # check rclone backend names
python cloudpool.py providers export > mine.json
python cloudpool.py providers import mine.json
```

`validate` asks rclone which backends this build supports and reports entries
whose type is wrong. An entry with an empty `rclone_type`, or with `status`
set to `dead`, cannot be used; `add` reports the reason and stops.

To update the list from a URL:

```bash
python cloudpool.py providers sync --url https://example.com/providers.json
python cloudpool.py config set registry_url https://example.com/providers.json
python cloudpool.py providers sync
```

The file is checked as JSON, saved to
`~/.cloudpool/providers/custom/registry.json`, and merged into the registry.

## Copy checks and trash

A pool holds one copy of each file. Copies exist when a file is on more than
one member, for example in a mirror pool. `verify` compares them:

```bash
python cloudpool.py verify                             # report only
python cloudpool.py verify --fix --strategy newest     # copy the winner over
python cloudpool.py verify --strategy largest --max-files 50
```

Strategies are `newest`, `largest` and `primary`. The exit code is 1 when
copies differ, so a script can act on it. Members without a common hash are
compared by size.

`trash` keeps removed files inside the pool:

```bash
python cloudpool.py trash put Photos/old.jpg
python cloudpool.py trash list
python cloudpool.py trash restore .cloudpool-trash/2026-12-12T14-54-56/Photos/old.jpg
python cloudpool.py trash empty --older-than 30d --confirm
```

This is a folder in the pool, not the provider's own trash.

## Scheduled backups

A profile runs `rclone sync` from a source folder to the pool. Profiles live
in `sync-profiles.json`. JSON is used because cloudpool has no third-party
packages.

```json
{
  "profiles": {
    "photos": {
      "source": "~/Pictures",
      "dest": "cloudpool:Photos",
      "filters": ["*.jpg", "!*.tmp"],
      "bwlimit": "10M",
      "hooks": { "on_complete": "echo done: {profile}" }
    }
  }
}
```

A filter without `!` keeps those files; a filter with `!` skips them. A hook
can use `{profile}`, `{exit}` and `{dest}`.

```bash
python cloudpool.py sync --list
python cloudpool.py sync --profile photos
python cloudpool.py sync --dry-run
python cloudpool.py install-service --profile photos --schedule "daily 02:00"
python cloudpool.py service list
python cloudpool.py service remove --name cloudpool-photos
```

On Windows this creates a Task Scheduler job. On Linux and macOS,
`install-service` prints a crontab line to add with `crontab -e`. The last run
of each profile is stored in `~/.cloudpool/state.json`.

## Settings and plugins

A later source wins: built-in defaults, `cloudpool.json` next to the script,
`~/.cloudpool/config.json`, a `CLOUDPOOL_<KEY>` environment variable, then a
command-line flag.

```bash
python cloudpool.py config                 # every key and where it comes from
python cloudpool.py config set default_policy cost_aware
python cloudpool.py config set cache_size 20G
python cloudpool.py config unset cache_size
python cloudpool.py config path
```

Keys: `default_policy`, `min_free`, `cache_size`, `cache_mode`,
`bwlimit_up`, `bwlimit_down`, `pool`, `registry_url`.

Custom policies load from `~/.cloudpool/plugins/*.py`:

```python
# ~/.cloudpool/plugins/night.py
POLICIES = {"night": {"create_policy": "rand", "reads": "a random member"}}
```

`python cloudpool.py policies` then lists `night` with a `(plugin)` mark. A
plugin that raises an error prints one warning and is skipped.

## First run and migration

```bash
python cloudpool.py init          # four questions: providers, policy, target, logins
python cloudpool.py migrate myunion   # copy the members of an rclone union
python cloudpool.py completion bash   # bash, zsh, fish or powershell
python cloudpool.py members --json
python cloudpool.py stats --json
```

`init` adds only what you choose. If you accept logins, it runs
`rclone config create` for each provider in the same terminal. `migrate` reads
the `upstreams` line of the union, adds each remote, and sets the local folder
when an upstream is a folder.

## Use from other tools

The pool is a normal rclone remote, so every rclone command works:

```bash
rclone copy ./photos cloudpool:backup/photos
rclone size cloudpool:
rclone about cloudpool:
```

## Erasure coding (experimental)

This command is separate from the pooled drive and is not needed for normal
use. It splits one file into shards, so the loss of a member does not lose
the file.

```bash
python cloudpool.py ec split big.zip --k 3 --n 5 --dest ./shards
python cloudpool.py ec join ./shards --output rebuilt.zip
```

`--k 3 --n 5` makes 5 shards; any 3 rebuild the file. The shards take about
1.7 times the size of the file. The command works in 1 MiB blocks, so memory
stays near 30 MB: a 1 GB file took 31 s to split and 15 s to rebuild on the
test machine. Shards made by an older version still rebuild.

## Testing

```bash
python -m unittest -v test_cloudpool
```

The tests use only the standard library and do not need rclone. They cover
`parse_size`, the config order, policy names, the `ec` round trip and the
empty-pool errors. The tool is developed and tested on Windows 10 with
rclone 1.76.1 and WinFsp 2.2. Commands were exercised against a real MEGA
account and a local folder, including mount, verify, trash, sync and the
erasure coding round trip.

## Scope and limits

- cloudpool pools accounts you own. It does not create accounts.
- Use one account per provider, on the plan you signed up for.
- Files are not split across providers, so the largest file is limited by the
  member that holds it.
- Free tiers change. `stats` reports what a member has now.
- Some providers rate-limit transfers. Large copies can pause.
- A pool is not a backup. Keep a second copy of important data.

## Questions and problems

[Open an issue](https://github.com/nikilan013-ship-it/cloudpool/issues). This project does not take pull requests.

## Support the project

cloudpool is free and MIT licensed. If it saves you time, you can buy me a
coffee:

[<img src="https://img.shields.io/badge/Buy%20Me%20a%20Coffee-FFDD00.svg?logo=buy-me-a-coffee&logoColor=black" alt="Buy Me a Coffee" height="36">](https://buymeacoffee.com/nikilan)

## License

MIT. See [LICENSE](LICENSE).
