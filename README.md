# cloudpool

Join the cloud storage accounts **you** own into one drive, using
[rclone](https://rclone.org/).

- One disk letter on Windows (or one mount path on Linux and macOS).
- New files go to the member with the most free space.
- Capacity is measured, not guessed.
- No account creation. No shared logins. No automated sign-ups.

## Read this first: the 36 TB list is dead

A list that often goes around promises more than 36 TB of free storage.
Here is the state of that list:

| Service | Claimed | Now |
| --- | --- | --- |
| 360 Yunpan (yunpan.360.cn) | 360 GB, up to 36 TB | Closed in 2017. The 36 TB claim is gone. |
| Copy.com | 15 GB | Closed in 2016. |
| Hubic.com | 25 GB | Closed by OVH. |
| Firedrive.com | 20 GB | Shut down. |
| SurDoc.com | 100 GB | No working storage service found. |
| Shared.com | 100 GB | Shut down. |
| Ozibox.com | 100 GB | No working storage service found. |
| MEGA | 50 GB | 20 GB free now. |
| OneDrive | 15 GB | 5 GB since 2016. |
| MediaFire | 10 GB | 10 GB, more from tasks. |
| pCloud | 10 GB | 2 GB at sign-up, 10 GB after tasks and referrals. |
| Box | 10 GB | 10 GB, but 250 MB per file on free. |
| Adrive | 50 GB | Advertised. Verify before you count it. |

Run `python cloudpool.py services` for the current table in the tool.

One account per living provider sums to 129 GB with the table above,
not 36 TB. That is more than 400 times short of 36 TB. Extra accounts
do not fix this: most providers forbid several free accounts per person,
and they delete idle or duplicated accounts.

**You can reach many terabytes only by paying for it.** cloudpool still
helps there: pool a paid 2 TB plan with your free tiers, and use one
drive letter for all of them.

## What cloudpool really does

```
local disk ─┐
mega:       ├──► union cloudpool: ──► X:  (one drive)
pcloud:     │
drive:      ┘
```

The pool does not stripe a file across providers. Each file lands on
one provider, chosen by policy. So:

- Total free space adds up.
- The biggest single file is limited by the provider that holds it
  (Box free: 250 MB).
- If one provider goes offline, only its files are missing.

## Install

1. Install rclone: <https://rclone.org/install/>
   On Windows: `winget install Rclone.Rclone`
2. On Windows, install WinFsp so a drive letter can appear:
   <https://winfsp.dev/rel/> (or `winget install WinFsp.WinFsp`)
3. Get this repo:

```bash
git clone https://github.com/YOUR-NAME/cloudpool.git
cd cloudpool
```

Python 3.9 or newer. No third-party packages.

## Use

```bash
# 1. See which providers still exist
python cloudpool.py services --notes

# 2. Add a provider to the pool list
python cloudpool.py add mega
python cloudpool.py add pcloud --name pcloud-2

# 3. Approve the login once (rclone asks for the password or opens a browser)
rclone config create mega mega
rclone config create pcloud-2 pcloud

# 4. Check that the machine has what it needs
python cloudpool.py doctor

# 5. Build the pool
python cloudpool.py pool
```

A pool needs at least two members. One account alone is not a pool,
and rclone refuses a union with a single upstream. Add a second
account, or a local folder, before you run `pool`.

```bash
# 6. Measure real free space
python cloudpool.py stats

# 7. Mount it as a drive
#    Windows: drive X:
python cloudpool.py mount
#    Linux or macOS: ~/CloudPool, in the background
python cloudpool.py mount --daemon
```

Add your own disk to the same drive letter:

```bash
python cloudpool.py local D:/Archive
python cloudpool.py pool
```

### Policies

| Policy | What a new file does |
| --- | --- |
| `epmfs` (default) | Most free space, but only on a member that already has the folder. |
| `mfs` | Most free space. |
| `lus` | Least used member. |
| `newest` | The member with the newest copy. |
| `rand` | A random member. |
| `all` | Every member, so each write is a full copy. Uses N copies of the space. |
| `cost_aware` | Free plans first. Paid plans join only when the free ones are gone. |
| `tiered` | The members you name in `--tier-order` come first. |
| `quota_guard` | Drops a member near its transfer limit, or under `--min-free`. |

```bash
python cloudpool.py policies                    # list them in the tool
python cloudpool.py pool --policy cost_aware
python cloudpool.py pool --policy tiered --tier-order mega,google
python cloudpool.py pool --min-free 5G          # drop members under 5 GB free
python cloudpool.py pool --members mega,google  # use only these two
```

A policy is a name plus a filter. The last three also check each member
with `rclone about` and leave out the ones with no room.

There is no per-folder policy. rclone gives the whole union one policy,
so use a second pool for an archive, for example:

```bash
python cloudpool.py pool --pool-name archive --policy quota_guard
python cloudpool.py pool --pool-name mirror --policy all
python cloudpool.py mount --pool archive --target A:
python cloudpool.py mount --pool mirror --target M:
```

A named pool is a second rclone remote, `cloudpool-archive:` and so on.
Each mount needs its own drive letter.

### Mount speed and cache

```bash
python cloudpool.py mount --cache-size 20G      # bigger local write cache
python cloudpool.py mount --cache-mode full     # off, minimal, writes or full
python cloudpool.py mount --cache-max-age 1h    # drop cached files sooner
python cloudpool.py mount --bwlimit-up 1M       # slow uploads
python cloudpool.py mount --bwlimit-down 10M    # slow downloads
python cloudpool.py mount --bwlimit-schedule "08:00,500k 18:00,5M"
python cloudpool.py mount --read-only           # no writes at all
python cloudpool.py mount --dry-run             # print the rclone command
```

Unmount: press Ctrl+C in the mount window. On Windows you can also
right-click the drive and choose Eject.

## Quota, cost and health

Free plans limit transfers, not only space. MEGA gives 20 GB but limits
downloads, for example. cloudpool keeps a counter per provider:

```bash
python cloudpool.py quota                       # counters and limits
python cloudpool.py quota add mega --download 2G
python cloudpool.py quota add mega --upload 500M
python cloudpool.py quota reset mega
```

rclone does not report real use, so the counters hold only what you
record. The limits come from the `quota` block in `providers.json`.

Prices live in the `paid` block of `providers.json`. Check them on the
provider site before you trust them.

```bash
python cloudpool.py stats --cost      # free space plus the paid price per TB
```

Health of every member:

```bash
python cloudpool.py doctor --deep     # login, answer time, quota warning
python cloudpool.py doctor --speed    # one 256 KiB file up and down, then deleted
python cloudpool.py doctor --idle     # warn about accounts near their idle limit
```

Bonuses are free space for a task, such as installing the phone app:

```bash
python cloudpool.py bonus                       # every provider with a bonus
python cloudpool.py bonus mega                  # one provider, in detail
python cloudpool.py bonus mega --claim mobile_app
python cloudpool.py bonus mega --referrals 3
```

Do the task on the provider site or app first. `--claim` only records
that you did it; it does not claim the space for you.

## Providers are data, not code

The provider list lives in `providers.json`, not in the script. Edit it,
or add your own file, and the code stays the same. cloudpool reads the
registry in this order, first match wins:

1. `--providers-file PATH`
2. the `CLOUDPOOL_PROVIDERS_FILE` environment variable
3. `~/.cloudpool/providers.json`
4. `providers.json` next to the script
5. the copy built into the script, used only when no file is found

Files in `~/.cloudpool/providers/custom/` are added on top of that
result, so your own entries win.

```bash
python cloudpool.py providers list                 # table of providers
python cloudpool.py providers list --alive --json  # live ones, as JSON
python cloudpool.py providers show mega            # one provider, as JSON
python cloudpool.py providers search s3-compatible # find by word or tag
python cloudpool.py providers add mynas \
    --type webdav --url https://nas.local --free-gb 0 --tags self-hosted
python cloudpool.py providers remove mediafire     # hide one
python cloudpool.py providers validate             # check rclone type names
python cloudpool.py providers export > mine.json
python cloudpool.py providers import mine.json
```

`validate` asks rclone which backends this build knows, and reports an
entry whose type is wrong. It found two real problems when it was
written: rclone 1.76 has no MediaFire and no Icedrive backend, so those
two entries are marked `verify` and `add` refuses them with a reason.

Two kinds of entry do not work through rclone at all: one with an empty
`rclone_type`, and a `status` of `dead`. `add` says so and stops.

## Check copies and recover files

A pool holds one copy of each file. Copies appear when a file exists on
more than one member, for example in a mirror pool. `verify` reads every
member and compares the copies it finds:

```bash
python cloudpool.py verify                        # report only
python cloudpool.py verify --fix --strategy newest
python cloudpool.py verify --strategy largest --max-files 50
```

The three strategies are `newest` (last change wins), `largest` (biggest
file wins) and `primary` (the first member in the pool wins). Exit code
is 1 when copies differ, so a script can catch it.

A trash folder inside the pool holds files you removed on purpose:

```bash
python cloudpool.py trash put Photos/old.jpg
python cloudpool.py trash list
python cloudpool.py trash restore .cloudpool-trash/2026-12-12T14-54-56/Photos/old.jpg
python cloudpool.py trash empty --older-than 30d --confirm
```

This is a folder in the pool, not the provider's own trash. `trash put`
moves the file to `.cloudpool-trash/<time>/<same path>`.

## Backups on a schedule

A profile runs `rclone sync` from a file, `sync-profiles.json`, next to
the script. It is JSON, not YAML, because cloudpool has no outside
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

A filter without `!` keeps those files. A filter with `!` skips them.
The placeholders `{profile}`, `{exit}` and `{dest}` work in a hook.

```bash
python cloudpool.py sync --list
python cloudpool.py sync --profile photos
python cloudpool.py sync --dry-run         # print the commands only
```

Run a profile every night:

```bash
python cloudpool.py install-service --profile photos --schedule "daily 02:00" --dry-run
python cloudpool.py install-service --profile photos --schedule "daily 02:00"
python cloudpool.py service list
python cloudpool.py service remove --name cloudpool-photos
```

On Windows this makes a Task Scheduler job, and the task may need an
administrator terminal. On Linux and macOS, `install-service` prints a
crontab line and adds nothing; add the line with `crontab -e`.

The last run of each profile is stored in `~/.cloudpool/state.json`.

## Use it from code

The pool is a normal rclone remote, so every rclone command works:

```bash
rclone copy ./photos cloudpool:backup/photos
rclone size cloudpool:
rclone about cloudpool:
```

## Rules and limits

- Use one account per provider, on the plan you signed up for. Many
  providers cancel accounts that break this rule.
- Free tiers change without notice. `stats` shows what you really have.
- Some providers rate-limit reads and writes. Large copies can pause.
- Keep a second copy of important data. A pool is not a backup.

## Tested

Run on Windows 10 with rclone 1.76.1 and WinFsp 2.2:

- Install with `winget install Rclone.Rclone` and `winget install WinFsp.WinFsp`.
  winget puts `rclone.exe` in a package folder, not on PATH, so copy it to a
  folder that is on PATH. `doctor` then shows rclone and WinFsp as found.
- `services`, `add`, `local`, `members`, `pool` and `stats` were run.
- `pool` refuses a single member with a clear message, as rclone requires.
- `mount` made drive `X:` with the volume name CloudPool. Files listed,
  and a file written to `X:` landed in a member folder.
- `stats` measured each member and the local folder, then summed them.
- Then with a real MEGA account plus a local folder: `about mega:` showed
  `20 GiB` free, `pool` built `cloudpool:`, `stats` showed
  `21.5 GB` for MEGA and `30.0 GB` for the folder, and `mount` made `X:`.
  A file written to `X:` landed in the folder. A file copied to `mega:`
  showed up on `X:` after the one minute dir cache time. Reads worked.
- `providers list`, `show`, `search`, `add`, `remove`, `validate`,
  `export` and `import` were run. `validate` found the two providers that
  rclone 1.76 cannot reach (MediaFire, Icedrive).
- `policies` and `pool --policy` were run with every policy name. Two
  named pools, `cloudpool-work:` and `cloudpool-mirror:`, were built from
  two local remotes, and `mount --pool` picked the right one each time.
- `mount --dry-run` with `--bwlimit-up 1M --bwlimit-down 10M`,
  `--cache-mode full`, `--cache-max-age 1h` and `--read-only` printed the
  expected rclone command.
- `quota`, `quota add`, `quota reset`, `bonus`, `bonus --claim`,
  `stats --cost`, `doctor --deep`, `doctor --idle` and `doctor --speed`
  were run. `doctor --deep` reached `mega:` in 2.4 s and recorded the
  visit.   `doctor --speed` copied one 256 KiB file up and down through
  MEGA, then deleted it from the member.
- `verify` found one file that differed between two local test remotes,
  `--fix --strategy newest` copied the newer copy over the older one, and
  the next `verify` was clean. `trash put`, `list`, `restore` and `empty`
  moved a file out of the pool and back.
- `sync` ran a profile with a `*.jpg` keep filter and a `*.tmp` skip
  filter: the JPEG landed in the destination and the `.tmp` file did not.
  A hook ran after it. `install-service --dry-run` printed the
  `schtasks` command but made no task.

Not tested with a real cloud account on this machine: that needs the
account holder to finish the login once.

## License

MIT. See [LICENSE](LICENSE).
