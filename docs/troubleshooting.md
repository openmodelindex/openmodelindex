# Troubleshooting an OMI node

Start with these three commands. They are safe to run at any time:

```sh
omi status
omi doctor
tail -n 20 ~/.omi/logs/relay.log
```

If you use `--home DIR` or `OMI_HOME`, replace `~/.omi` with your node directory
throughout this page.

## Installation

| Symptom | Cause and fix |
|---|---|
| `install: ERROR: strfry build failed; install the build dependencies ...` | A library or tool is missing. Look at the end of `<prefix>/src/strfry-build.log` (default `~/.local/omi/src/strfry-build.log`); it names the missing header (for example `lmdb.h`, `secp256k1.h`, `flatbuffers`). Install the packages listed in [operator-guide.md section 2](operator-guide.md#2-requirements) and run the installer again. The installer prints the last 15 lines of the log when the build fails. It reuses the existing clone. |
| build fails or the machine freezes while compiling on a small server or Raspberry Pi | Not enough memory for parallel compiles. Run the installer again with `--jobs 1`. |
| `unsupported architecture armv7l` (or `i686`, ...) | The node needs a 64-bit OS. On a Raspberry Pi, install the 64-bit Raspberry Pi OS. |
| `install: ERROR: git is required` / `make is required` / `perl is required` | Install them (`xcode-select --install` on macOS; `sh node/scripts/deps-debian.sh` on Debian/Ubuntu). |
| `python3 (3.8 or newer) is required` | Install Python 3. On macOS, running `python3` once offers to install the command line tools. |
| `install: ERROR: nak checksum mismatch` | The download was altered or incomplete. Do not work around it. Retry; if it persists, report it. |
| `no pinned nak checksum for <os>/<arch>` | Your platform has no pinned nak build. Build nak yourself at the pinned version and pass `--nak-binary`. |
| `strfry binary is not the pinned commit` | The binary you passed with `--strfry-binary` was built from another commit. Build at the commit in `node/VERSIONS` or let the installer build it. |
| `refusing prefix ...` | The installer will not install into `/`, `/usr`, `/usr/local`, `/etc`, `/bin`, `/sbin` or your home directory itself. Use a dedicated directory such as `~/.local/omi`. |
| `omi: command not found` after install | The link directory is not on your `PATH`. Add `export PATH="$HOME/.local/bin:$PATH"` to your shell profile, or run `~/.local/omi/bin/omi` directly. |
| `omi doctor` says `no node at ...` right after installing | `doctor` checks a node. Run `omi init` first. |

## Starting the relay

| Symptom | Cause and fix |
|---|---|
| `omi: no node at /home/you/.omi; run omi init (or pass --home)` | No node in that directory. Run `omi init`, or point `--home`/`OMI_HOME` at your node. |
| `relay exited (code N); see .../relay.log` | strfry could not start. Read the last lines of `logs/relay.log`. |
| `relay started` but `omi status` shows `stopped` right after | Almost always the port is taken by another program, and `omi start` saw that program answer (a known pilot bug). `logs/relay.log` ends with `unable to listen on port`. Find the other program (`lsof -i :7777` on macOS, `ss -ltnp` on Linux), or change `port` in `omi.conf`, run `omi config`, then `omi start`. |
| `relay did not answer on ws://...` | strfry started but did not answer within about half a minute. Check `relay.log`, and that the database disk is not full. |
| `relay already running (pid N)` | It is. `omi stop` first if you meant to restart. |
| Changes to `omi.conf` have no effect | Node settings apply after `omi config` and `omi stop && omi start`. Sync settings apply on the next round. |
| `strfry.conf` edits disappear | It is generated. Edit `omi.conf` instead. |

## Peers and sync

| Symptom | Cause and fix |
|---|---|
| `plain ws:// is only allowed for loopback peers` | Use the peer's `wss://` address. `--insecure` exists only for isolated test networks. |
| `peer URL must be ws:// or wss://host...` | Remove any user name, password, `?query` or `#fragment` from the URL. |
| a peer shows `failed (strfry sync exited 1)` | Could not connect. Check the URL, that the peer is up, DNS, and TLS (`curl -sI https://host/` should answer). `omi sync --peer URL --force` retries now and prints the error. More detail is in `logs/sync.log`. |
| a peer shows `skipped (backing off until ...)` | Earlier failures; the node waits before retrying. `omi sync --force` retries now. |
| `partial` keeps repeating | Records still differ after several passes. Check `logs/sync.log`. The peer may be overloaded, restarting, or timing out on a large transfer; raise `timeout`/`idle_timeout` in `omi.conf [sync]`. |
| `complete-with-policy-differences` | Normal when your node and the peer accept different records (different `policy.conf`, removed records, or a peer running a different validator). `rejected here N / by peer M` says which side refused. Your `logs/rejected.log` has the reasons for your side. |
| `warning: local relay is not running` | The sync itself still works in both directions (it reads and writes the database directly), but other nodes cannot connect to yours and you cannot publish. Run `omi start`. |
| sync seems to do nothing for a peer | Is it in `omi peer list`? Did it back off? Check `omi status`. |

## Publishing and validating

| Symptom | Cause and fix |
|---|---|
| `no author key; run omi key new` | Create or import a signing key. |
| `author key already exists ...; refusing to overwrite` | Keys are never overwritten. Remove the old key file yourself only if you are sure (back it up first). |
| `template must not contain 'id'` (or `pubkey`, `sig`) | You passed a signed record. Remove those fields, or use `omi import` for signed records. |
| `relay not running; omi start first` | `publish` stores to your running relay. `--dry-run` works without it. |
| `line N: INVALID: ...` / `not published: ...` | The listed problems are exact. Common ones: numbers not written as strings, uppercase hex, `http://` URLs, `files_complete=true` with sizes that do not add up, `x` tag on kind 7864. See [metadata-format.md](metadata-format.md). |
| `relay rejected: blocked: ...` | Your own `policy.conf` refuses this author or id (for example your own key is not in `allow_authors`). |
| a record I published does not appear on a peer | Run `omi sync`. If the result shows `rejected by peer`, that peer's policy refused it; only its operator can see why. |

## Search, show and remove

| Symptom | Cause and fix |
|---|---|
| `omi search` finds nothing | Search matches every word you type; try fewer words. Check `omi status` that events are not 0. |
| `no event X on this node` | Use at least 8 characters of the id, or the full id. |
| `give the full 64-hex event id` | `omi remove` needs the full id, not a prefix, so you cannot remove the wrong record by accident. |
| a removed record came back | It did not, unless you edited `deny-ids.txt` or `policy.conf`. Removed ids stay in `deny-ids.txt`; every later attempt to admit them is logged in `rejected.log`. |
| a withdrawn listing still shows in search | Expected in the pilot: search shows labels but does not hide anything. `omi show ID` tells you whether the withdrawal came from the listing's author. |

## Snapshots

| Symptom | Cause and fix |
|---|---|
| `snapshot does not match its manifest ...; nothing imported` | The file was altered, truncated or paired with the wrong manifest. Get a fresh copy. Nothing was imported. |
| `snapshot exceeds max_import_bytes` / `max_import_events` | Raise the limits in `omi.conf [limits]` if you trust the source and have disk space. |
| `snapshot line longer than 65536 bytes; refusing` | The file is not an OMI snapshot, or it is damaged. |
| `import PARTIAL` with exit status 2 | Some lines were invalid or refused by your policy; they are listed. Everything else was imported. Re-running is safe. |
| `relay not running; omi start first` | Import goes through the running relay so that every record is checked. |
| `no manifest supplied` | A warning. Every record is still checked, but a truncated file cannot be detected. Use `--manifest`. |

## Automatic catalog import

Start with `omi ingest status` (with Docker: `docker compose exec omi omi ingest status`).

| Symptom | Cause and fix |
|---|---|
| `publish mode needs an author key` (in Docker logs: `catalog import failed (exit 2)`) | The node has no signing key. Run `omi key new` once and back up `keys/author.key`. |
| `this node's key is not in allow_authors` | `policy.conf` (or `OMI_ALLOW_AUTHORS`) limits authors and leaves out the node's own key. Add `omi key show`'s key. The staged batch is published by the next run. |
| `another ingest run is in progress` (exit 3; Docker: `catalog import skipped`) | Only one run works at a time. Wait, add `--wait`, or stop it with `omi ingest stop`. |
| Ctrl+C in `docker compose exec -T` does not stop the run | Docker did not forward the signal. Run `docker compose exec omi omi ingest stop`. |
| Many records `deferred` with reason `budget` | Normal on a large first import: each run checks up to 600 requests per source and later runs continue (`omi ingest deferred`). |
| Nothing from `pirateface` or `nostrface` is published | Intended: see [Automatic catalog import](operator-guide.md#sources). |

## Events missing between nodes

1. On the node that lacks it: `grep <id> logs/rejected.log` and check `deny-ids.txt` and
   `policy.conf`.
2. Run `omi sync --force` and read the line for each peer.
3. Very old records: OMI nodes keep records of any age, but other Nostr relays usually
   drop anything older than a few years. Use OMI nodes as peers.
4. Records with a timestamp more than 15 minutes in the future are refused until that
   time. Check the clock on the publishing machine.

## Clock, disk and machine sleep

- Keep the system clock correct (NTP). A fast clock makes your new records look like they
  come from the future and peers refuse them.
- strfry reserves a large virtual address space for its database (64 GiB). That is not
  disk usage. Actual usage is about 3 KB per record. `omi doctor` fails, and imports and
  exports stop, when free space falls below `[limits] min_free_bytes` (1 GiB); nothing else
  watches the disk.
- Laptops that sleep stop syncing. Timings measured during sleep are meaningless.

## Still stuck

Collect, without your keys: `omi --version`, `omi doctor`, `omi status --json`, the last
50 lines of `logs/relay.log` and `logs/sync.log`, and your OS. Never share
`keys/author.key`.
