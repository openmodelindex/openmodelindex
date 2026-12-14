# OMI node operator guide

This is the complete guide to installing and running an Open Model Index node without
Docker (profile draft 0.2). With Docker, follow [run-a-node.md](run-a-node.md) instead. To try
it quickly, start with [../QUICKSTART.md](../QUICKSTART.md). If you do not yet know what OMI is, read
[How it works](how-it-works.md) first.

Every command shown here was run against the reference node (`omi 0.2.6`) on macOS
(arm64) while writing this guide. Output is abbreviated where marked.

Contents:

1. [What you are installing](#1-what-you-are-installing)
2. [Requirements](#2-requirements)
3. [Install](#3-install)
4. [Create and start a node](#4-create-and-start-a-node)
5. [The node directory](#5-the-node-directory)
6. [Configuration reference](#6-configuration-reference)
7. [Peers and synchronization](#7-peers-and-synchronization)
8. [Running continuously](#8-running-continuously)
9. [Accepting connections from other hosts](#9-accepting-connections-from-other-hosts)
10. [Publishing records](#10-publishing-records)
11. [Searching and inspecting](#11-searching-and-inspecting)
12. [Local policy and removing records](#12-local-policy-and-removing-records)
13. [Backups, snapshots and recovery](#13-backups-snapshots-and-recovery)
14. [Upgrading and uninstalling](#14-upgrading-and-uninstalling)
15. [Command reference](#15-command-reference)
16. [Testing your installation](#16-testing-your-installation)
17. [Known limits of the pilot](#17-known-limits-of-the-pilot)

---

## 1. What you are installing

A node is three programs and one folder of data:

| Part | What it does | Source and license |
|---|---|---|
| strfry | Stores records in an embedded database (LMDB), serves them over WebSocket, synchronizes with peers (NIP-77) | [hoytech/strfry](https://github.com/hoytech/strfry), pinned commit in `node/VERSIONS`, GPL-3.0, unmodified |
| nak | Creates keys, signs records and checks signatures | [fiatjaf/nak](https://github.com/fiatjaf/nak), pinned release, Unlicense |
| `omi` | The command you use. Checks records against the OMI format and your local rules, schedules sync, makes snapshots, searches | this repository, MIT, Python 3.8+ standard library only |
| node directory | Your settings, database, keys and logs | `~/.omi` by default |

The node never downloads, stores, seeds or serves model files. It handles metadata only.

The node does not need a domain, an account with anyone, a GPU, Docker, a database
server or a public IP address. It needs one of those (a public address and a TLS
certificate) only if you want other people's nodes to connect to yours.

## 2. Requirements

- Linux or macOS, 64-bit (amd64 or arm64). 32-bit systems are refused: strfry maps a
  64 GiB database file. On a Raspberry Pi, use the 64-bit Raspberry Pi OS.
- Python 3.8 or newer (`python3 --version`). On macOS, the first call to `python3`
  may ask to install the Xcode command line tools; accept it.
- Disk: about 65 MB for the installed programs, plus about 280 MB for the strfry source
  and build files kept in `<prefix>/src` if you build from source (safe to delete after
  installing), plus the database: roughly 3 KB per record (measured: 32 MB for 10,000
  records, 272 MB for 100,000).
- Memory: small. The idle relay used about 25 MB resident memory in the walkthrough.
- Only if you build strfry from source (the default): a C++ toolchain and the libraries
  below, and several minutes of build time.

Build tools for strfry:

Debian, Ubuntu or Raspberry Pi OS (64-bit): the package list is kept in one script, also
used by the Linux CI:

```sh
sh node/scripts/deps-debian.sh              # prints the apt-get command
sudo sh node/scripts/deps-debian.sh --install
```

macOS with Homebrew:

```sh
brew install pkg-config libtool openssl zlib lmdb flatbuffers secp256k1 zstd libuv perl
```

Linux status: the installer and systemd units are written for Linux, and Linux is being
tested in CI (see [../node/TESTING.md](../node/TESTING.md)). Check that file
for the current tested distributions and any extra packages.

## 3. Install

You need the `node/` directory of this repository, either from a git checkout or a release
tarball (`omi-node-<version>.tar.gz`, built by `node/scripts/package.sh`).

From a checkout:

```sh
git clone https://github.com/openmodelindex/openmodelindex
cd openmodelindex
sh node/install.sh --link-dir ~/.local/bin
```

From a tarball:

```sh
tar xzf omi-node-0.2.6.tar.gz
cd omi-node-0.2.6
./install.sh --link-dir ~/.local/bin
```

What the installer does:

- installs everything into one directory, `~/.local/omi` by default (`--prefix DIR` to
  change it). It refuses `/`, `/usr`, `/usr/local`, `/etc`, `/bin`, `/sbin` and your home
  directory itself;
- clones strfry into `<prefix>/src/strfry`, checks out the pinned commit and builds it
  (log in `<prefix>/src/strfry-build.log`), then refuses the binary unless its version
  string matches the pinned commit. It needs `git`, `make` and `perl`;
- downloads the pinned nak release from GitHub and refuses it unless its SHA-256 matches
  `node/VERSIONS`;
- copies the `omi` command, the validator and the policy plugin, plus `README.md`,
  `VERSIONS`, `systemd/`, `fixtures/` and license notices into `<prefix>/share/omi`;
- with `--link-dir DIR`, puts an `omi` symlink in `DIR`. Make sure `DIR` is on your `PATH`;
- never uses `sudo`.

Installer options (from `sh node/install.sh --help`):

| Option | Meaning |
|---|---|
| `--prefix DIR` | install directory (default `~/.local/omi`) |
| `--strfry-binary PATH` | reuse an existing strfry built at the pinned commit; skips the build |
| `--nak-binary PATH` | reuse an existing nak of the pinned version; skips the download |
| `--link-dir DIR` | also symlink `omi` into `DIR` |
| `--jobs N` | parallel compile jobs for strfry; the default is chosen from CPUs and free memory (about 1.5 GiB per job). Use `--jobs 1` on machines with little memory |

Measured on an Apple M-series laptop (build dependencies already installed): about 2
seconds with both `--strfry-binary` and `--nak-binary`, and 50 seconds for a full install
that clones and builds strfry and downloads nak. Expect several minutes on a small
server or a Raspberry Pi, plus the time to install the build dependencies.

Check the result:

```sh
omi --version          # prints: omi 0.2.6
```

`omi doctor` checks the installation and a node together, so run it after
`omi init` (next section). Run before a node exists, it reports
`no node at ~/.omi; run omi init (or pass --home)`.

## 4. Create and start a node

```sh
omi init --name my-node
omi key new            # only if you will publish records
omi start
omi status
omi doctor
```

Measured: each of these takes well under one second.

Example output:

```
$ omi init --name my-node
Initialized OMI node in /home/me/.omi (relay ws://127.0.0.1:7777)
Next: `omi start`, then `omi peer add <url>` and `omi sync`.

$ omi start
relay started (pid 47148) on ws://127.0.0.1:7777

$ omi status
node:    /home/me/.omi
relay:   ws://127.0.0.1:7777  running (pid 47148)
events:  0
author:  16bb3e6e...  (your public key)
peers:   (none)

$ omi doctor
ok    strfry found  (/home/me/.local/omi/bin/strfry)
ok    nak found  (/home/me/.local/omi/bin/nak)
ok    historical events retained
ok    policy plugin configured
ok    bound to loopback  (127.0.0.1)
ok    keys directory private  (0o700)
ok    author key private
ok    relay answers NIP-11  (nips [1, 11, 77])
```

`omi init` options: `--name` (shown to peers in the relay information document),
`--bind` (default `127.0.0.1`) and `--port` (default `7777`). `init` refuses to run in a
directory that already holds a node or is not empty.

### Several nodes on one machine

Every command accepts `--home DIR` before the command name, or reads the `OMI_HOME`
environment variable:

```sh
omi --home ~/omi-a init --name a --port 7777
omi --home ~/omi-b init --name b --port 7778
OMI_HOME=~/omi-b omi start
```

Give each node its own port. `--home` must come before the command (`omi --home DIR
status`, not `omi status --home DIR`).

Warning: if another program already listens on the port, the pilot's `omi start` can
wrongly report "relay started" because it sees the other program answering. Check
`logs/relay.log` for `unable to listen on port` and `omi status` for `stopped`. See
[troubleshooting.md](troubleshooting.md).

## 5. The node directory

```
~/.omi/
  omi.conf          your settings (edit this)
  policy.conf       your admission policy (edit this)
  peers.txt         peers to synchronize with, one URL per line
  deny-ids.txt      records you removed; never re-admitted
  strfry.conf       generated from omi.conf; do not edit
  policy-plugin.sh  generated; do not edit
  db/               the record database (LMDB)
  keys/             author.key (secret, mode 600) and author.pub
  logs/             relay.log, sync.log, rejected.log
  state/            relay pid and per-peer sync state (peers.json)
  snapshots/        exports made with `omi export`
```

The directory is created with mode 700 and `keys/` with mode 700. The generated files are
rewritten by `omi config` and on every `omi start`, so edits to them are lost.

## 6. Configuration reference

`omi.conf` (created by `omi init`):

| Section and key | Default | Meaning |
|---|---|---|
| `[node] name` | `omi-node` | name in the relay information document (NIP-11) |
| `[node] bind` | `127.0.0.1` | address the relay listens on. Keep loopback; use a reverse proxy for remote peers |
| `[node] port` | `7777` | relay port |
| `[sync] interval` | `300` | seconds between rounds in `omi sync --loop` |
| `[sync] jitter` | `60` | extra random seconds added to each interval |
| `[sync] timeout` | `300` | hard limit for one sync attempt with one peer |
| `[sync] idle_timeout` | `60` | abort a sync after this many seconds without activity |
| `[sync] concurrency` | `2` | peers synchronized at the same time |
| `[sync] max_backoff` | `3600` | upper bound in seconds for retry delay after failures |
| `[sync] max_passes` | `3` | transfer passes per peer before unexplained differences count as `partial` |
| `[limits] max_import_bytes` | `4294967296` | largest snapshot `omi import` accepts (uncompressed bytes) |
| `[limits] max_import_events` | `5000000` | most records `omi import` accepts |
| `[limits] max_gzip_ratio` | `50` | largest uncompressed to compressed size ratio of a gzip snapshot |
| `[limits] min_free_bytes` | `1073741824` | imports and exports stop, and `omi doctor` fails, below this much free disk |
| `[sync] ca_file` | empty | extra CA certificates (PEM) to trust for `wss://` peers, for example a private test CA |
| `[logs] retention_days` | `7` | days the relay log (which holds client IP addresses) is kept; `0` keeps none |
| `[logs] max_bytes` | `10485760` | the relay log is also rotated above this size |

After editing `[node]`, run `omi config` and restart (`omi stop && omi start`). `[sync]`
changes are read at the start of every round, including in `--loop` mode. `[limits]`
apply to the next import.

Fixed limits (from the profile, not configurable in `omi.conf`): records up to 64 KiB, at
most 256 tags, tag values up to 4 KiB, titles and other short fields up to 256 bytes,
descriptions up to 4 KiB, timestamps at most 900 seconds in the future and no lower
bound (historical records are kept).

`policy.conf` is described in [section 12](#12-local-policy-and-removing-records).

## 7. Peers and synchronization

```sh
omi peer add wss://omi.example.org
omi peer list
omi sync
omi status
```

Example:

```
$ omi peer add ws://127.0.0.1:18700
added peer ws://127.0.0.1:18700
$ omi sync
ws://127.0.0.1:18700                     complete have 0 need 3, added 3
$ omi sync
ws://127.0.0.1:18700                     complete have 0 need 0, added 0
```

`have` is the number of records you had that the peer lacked, `need` the number the peer
had that you lacked.

Rules for peer URLs:

- `wss://` for any peer on another host. Plain `ws://` is accepted only for loopback
  (`127.0.0.1`, `::1`, `localhost`) unless you add `--insecure`, which exists for isolated
  test networks only.
- No user name or password, query string or fragment in the URL.
- You cannot add your own node as its own peer.

Every sync is two-way: you receive what the peer has and you lack, and the peer receives
what you have and it lacks. Each side checks every record against the OMI format and its
own policy, so a peer can never force a record onto your node.

Each result is one of:

| Status | Meaning | Exit status |
|---|---|---|
| `complete` | both sides now hold the same records | 0 |
| `complete-with-policy-differences` | remaining differences are only records one side refused | 0 |
| `partial` | records still differ for no recorded reason after `max_passes` attempts; retried later | 2 |
| `failed` | could not connect, or the peer refused the sync; retried with backoff | 2 |

`omi sync` exits 0 only if every peer ends `complete` or
`complete-with-policy-differences`. Every result is appended to `logs/sync.log` as one
JSON line, for example:

```json
{"added": 3, "dups": 0, "elapsed": 0.28, "have": 0, "need": 3, "passes": 1, "peer": "ws://127.0.0.1:18700", "rejected_by_peer": 0, "rejected_here": 0, "started": 1797052805, "status": "complete", "still_different": 0}
```

Useful options:

| Command | Effect |
|---|---|
| `omi sync --peer URL` | sync with one URL (it does not need to be in `peers.txt`; the result is still logged) |
| `omi sync --force` | ignore backoff |
| `omi sync --json` | print results as JSON |
| `omi sync --loop [--quiet]` | run rounds forever, every `interval` plus random `jitter` seconds |
| `omi peer remove URL` | remove a peer and its sync state |

After a failure a peer is retried with exponential backoff: the delay doubles from
`interval` up to `max_backoff`, with random spread so nodes do not retry in lockstep.
`omi sync` without `--force` prints `skipped (backing off until HH:MM:SS)` for such peers.

`omi sync` prints a warning if your own relay is not running: you can still pull, but
peers cannot reach you.

To join an existing network, see [joining-a-network.md](joining-a-network.md). To start
a new one, see [starting-an-independent-network.md](starting-an-independent-network.md).

## 8. Running continuously

### Linux with systemd (user services)

User units are installed in `<prefix>/share/omi/systemd/`:

```sh
mkdir -p ~/.config/systemd/user
cp ~/.local/omi/share/omi/systemd/omi-*.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now omi-relay omi-sync
loginctl enable-linger "$USER"     # keep running after you log out
```

The units assume the default prefix (`~/.local/omi`) and home (`~/.omi`). If you used
others, edit both `ExecStart` lines before `daemon-reload`. `omi-relay` runs
`omi start --foreground`; `omi-sync` runs `omi sync --loop --quiet` and requires the relay
unit.

Check them with `systemctl --user status omi-relay omi-sync` and
`journalctl --user -u omi-sync`.

For a server deployment with a reverse proxy and TLS, see
[../DEPLOYMENT.md](../DEPLOYMENT.md) and [../deploy/](../deploy/) (maintained separately;
check that they exist in your copy).

### macOS or without systemd

Run the relay in the background with `omi start` and the sync loop in a terminal
multiplexer or with your system's scheduler:

```sh
omi start
nohup omi sync --loop --quiet >/dev/null 2>&1 &
```

`omi start` does not restart the relay after a reboot or crash. A launchd agent or cron
`@reboot` entry that runs `omi start` is enough for a personal node.

## 9. Accepting connections from other hosts

Keep the relay bound to `127.0.0.1` and put a TLS reverse proxy (Caddy or nginx) in front
of it. Give peers your `wss://` address. A minimal Caddy configuration:

```
omi.example.org {
    reverse_proxy 127.0.0.1:7777
}
```

Caddy obtains a certificate automatically and proxies WebSocket connections without extra
configuration. You need a domain name pointing at the machine and ports 80 and 443 open.
[../DEPLOYMENT.md](../DEPLOYMENT.md) covers this in detail.

What this exposes: anyone who can reach the address can read every record on your node
and can try to upload records. Uploads still pass the OMI format check and your
`policy.conf`. If you want to accept records only from yourself and chosen authors, set
`allow_authors` (section 12). Read [privacy-and-security.md](privacy-and-security.md)
before you do this.

Do not set `bind = 0.0.0.0` to skip the proxy. Peers on other hosts must use `wss://`, and
`omi doctor` reports a non-loopback bind as a failure.

## 10. Publishing records

Short version:

```sh
omi key new
omi validate --template my-listing.json
omi publish my-listing.json --dry-run
omi publish my-listing.json
```

`publish` checks the template, signs it with `keys/author.key`, checks the signed record
again, and stores it on your node. Peers receive it on their next sync. A file may hold one
JSON template or many, one per line (JSON Lines).

Publishing the same template twice creates two separate records, because each gets the
current time. Put a fixed `created_at` in the template if you want re-publishing to be
harmless (the second copy is then identical and stored once).

The full guide, including how to write templates, labels, corrections and withdrawals, is
[submitting-records.md](submitting-records.md). The format is in
[metadata-format.md](metadata-format.md).

Keys: `omi key new` creates a key with nak, `omi key import < keyfile` imports an existing
secret key (64 hex characters or `nsec1...`), `omi key show` prints your public key. Neither `new` nor `import`
overwrites an existing key. The secret key goes to nak through its environment and
standard input, never on a command line.

### Automatic catalog import (optional)

A node can check public catalogs on a schedule and list new open-weight packages without
anyone curating them: the 6529 AI registry (`6529`) and the OpenFace catalog (`openface`).
Pirate Face (`pirateface`) is supported but off by default (see below). Import is **off by
default**. It never downloads model weights, never seeds torrents and never runs anything it
finds. It reads catalog metadata and matching Hugging Face metadata, and fetches bounded
small non-LFS ancillary files to compare their hashes. It does not check the bytes served
by torrent or IPFS sources. A listing
indexes public facts (name, publisher, the license as the upstream declares it, sizes,
hashes, locators). It does not host or redistribute the weights.

Every record from every source goes through the same objective rules
([../catalog/ADMISSION.md](../catalog/ADMISSION.md) lists each rule and why):

- **admitted**: the metadata is valid, safe to show and confirmed against the upstream
  publisher. A restrictive, conditional or unrecognized license is shown as declared (or as
  `NOASSERTION` when the upstream declares none); it is not a reason to hold a record.
- **deferred**: evidence is missing, for example a file not yet compared by SHA-256, an
  upstream answer that cannot be read now, or the request budget ran out. The reason and the
  next retry time are stored and later runs retry by themselves (50 minutes, then doubling up
  to 7 days; budget deferrals are retried on the next run). Nothing for you to do.
- **rejected**: invalid or unsafe data, a license the source and the upstream state
  differently, an upstream that gates access, two records that contradict each other,
  duplicates, or anything a source's robots.txt or terms forbid. Rejected records are not
  stored; every run checks them again, so one that becomes valid is admitted then.
- **review**: only a genuine permission question for a human: records of a source whose
  terms for collecting its metadata are unresolved (Pirate Face, if you turn it on). The
  queue is meant to stay empty.

There are two modes:

- **publish**: publish every admitted record. This is the recommended setting once import
  is on.
- **review**: a dry run. The same rules run and the results are listed, but nothing is
  signed or published.

```sh
OMI_INGEST=publish omi ingest run
omi ingest status            # last runs, counts, queue and deferred records by reason
omi ingest deferred          # records waiting for evidence, with their next retry time
omi ingest review            # the queue (items that need a human are class "review")
omi ingest reconcile         # dry run: what the rules make of the queue and your listings
omi ingest reconcile --apply # the same, for real (publishes admitted records in publish mode)
```

`omi ingest approve KEY [--publish-now]` and `omi ingest reject KEY --note "why"` remain for
the exceptional review item. An approval only answers a review question: it never overrides
a rejection or a deferral.

#### After upgrading from 0.2.5 or earlier

Earlier versions queued most records for approval. Run `omi ingest reconcile` once: it
re-checks every queued, held or deferred record and every listing this node published, under
the current rules, and prints how many would be admitted, deferred, rejected or left for a
human, with reasons. It writes and publishes nothing. `omi ingest reconcile --apply` then does
it for real; it is the same as a normal run, so nothing is approved in bulk.

For your own published listings, reconcile reports those that are objectively invalid (they
fail validation, carry an unsafe URL, or duplicate another of your listings) and those that
contradict another of your listings about the same locator. It does not withdraw anything
unless you ask: `omi ingest reconcile --apply --withdraw-invalid` (publish mode) publishes a
withdrawal for the invalid ones only. A withdrawal cannot be undone; a withdrawn package is
never published again by this node. Listings whose source record changed are superseded
automatically by the next publish run.

#### Settings

| Setting | Default | Meaning |
|---|---|---|
| `OMI_INGEST` | `off` | `off`, `review` (dry run) or `publish` |
| `OMI_INGEST_SOURCES` | `6529 openface` | sources to check |
| `OMI_INGEST_AUTO_PUBLISH` | empty | empty or `all`: every enabled source whose collection terms are resolved; a list limits it; `none` publishes approved items only |
| `OMI_INGEST_MAX_REQUESTS` | `600` | requests per source and run |
| `OMI_INGEST_HOURS` | `1` | hours between runs in the container |

Each run makes at most 600 requests per source, at least one second apart per site, and obeys
robots.txt. A first run over a large catalog stops early and defers the rest; later runs
continue from the local cache, so after some hours every package has been checked. Small
upstream files (configs, tokenizers, model cards; at most 10 MiB, never LFS files and never
files named as weights) are fetched once so their SHA-256 can be compared; this is what lets
OpenFace records be verified.

With Docker Compose, set `OMI_INGEST`, `OMI_INGEST_SOURCES`, `OMI_INGEST_AUTO_PUBLISH`,
`OMI_INGEST_HOURS` and the Pirate Face settings in `.env`; the container runs an import every
`OMI_INGEST_HOURS` (with a little random spread), first about 15 minutes after it starts. The
v0.2.7 Compose file also passes the import limits, `OMI_NOSTRFACE_*`, `OMI_PROGRESS`,
`OMI_PROGRESS_INTERVAL` and `OMI_STOP_TIMEOUT` from `.env`; empty values use the node's defaults.
Upgrade the Compose file as well as the image: the v0.2.6 file requires an override for these
additional settings ([run-a-node.md](run-a-node.md#all-settings)).
Run the commands with `docker compose exec omi omi ingest status`. Without Docker (including the
systemd install of [DEPLOYMENT.md](../DEPLOYMENT.md), which has no import timer), run
`omi ingest run` with `OMI_INGEST=publish` set from cron or a systemd timer; a second run started
while one is still going exits with status 3 and does nothing.

#### Sources

- `6529`: the registry files in the 6529-ai repository are Apache-2.0
  ([../catalog/LICENSING.md](../catalog/LICENSING.md)).
- `openface`: OpenFace publishes a full catalog snapshot and invites anyone to mirror it.
  OMI takes only its identifiers (infohashes, file paths) and confirms every other fact with
  Hugging Face; OpenFace's own text is never copied.
- `pirateface`: off by default and never published automatically. Its terms state no reuse
  terms for its metadata, and its robots.txt disallows `/api`, the only place its torrents'
  file lists are published. OMI always obeys robots.txt, so with Pirate Face turned on its
  records are rejected with the reason `robots-disallowed` and checked again every run. If
  Pirate Face ever allows `/api`, records that meet every other rule still go to the review
  queue until its terms are clarified. It has no supported way to list its whole catalog, so
  it is checked only for the repositories and search words in `OMI_PIRATEFACE_REPOS` and
  `OMI_PIRATEFACE_QUERIES` (by default, the models named in the original list of magnets).
- `nostrface`: off by default, read only. It reads the signed catalog on
  `wss://relay.nostrface.co` (never writes to it) and checks every record with Hugging Face
  like the other sources. NostrFace has not granted permission to reuse its catalog, so every
  record is held automatically (reason `source-permission`, never the review queue). To turn
  it on, add it to `OMI_INGEST_SOURCES` (for example `6529 openface nostrface`). Only after
  NostrFace grants reuse in writing, also set `OMI_NOSTRFACE_PERMISSION=granted`; records that
  meet every rule are then published like OpenFace ones. Optional limits:
  `OMI_NOSTRFACE_MAX_EVENTS` (new events read per run, default 500), `OMI_NOSTRFACE_PAGE`
  (100), `OMI_NOSTRFACE_TIME_BUDGET` (seconds, 120), `OMI_NOSTRFACE_AUTHORS` (accepted signing
  keys; default the NostrFace indexer key). Original events are kept in `ingest/nostrface/`.
  A full page with no verified timestamps, or a second containing at least 400 events (fewer with
  a smaller byte budget), leaves backfill pending with an explicit reason instead of skipping
  records. Dense seconds may require a future source pagination method to finish.
  Details: [../catalog/ADMISSION.md](../catalog/ADMISSION.md).

Published records are signed with this node's own key (`keys/author.key`), exactly like
`omi publish`. In v0.2.7 the container creates this key once when started with
`OMI_INGEST=publish`, and never replaces an existing key. Back it up separately and privately;
snapshots exclude keys. Without Docker, or on v0.2.6, run `omi key new` once before publishing.
Without a key, a publish run fails with `publish mode needs an author key`.
If `policy.conf` has an `allow_authors` list (or `OMI_ALLOW_AUTHORS` is set),
it must include this node's public key (`omi key show`); otherwise nothing is published, the
batch stays staged and `omi ingest status` says so.

#### Progress and stopping

`omi ingest run`, `reconcile`, `labels` and `approve --publish-now`, and a one-off `omi sync`,
report progress on stderr while they work: the source, the stage (fetch index, classify, check
upstream, stage batch, publish, read back, reconcile), records done, requests used against the
budget, the counts so far (admitted, published, deferred, rejected, unchanged) and the elapsed
time. When a network request has waited more than about 2 seconds, the line names the host and
path it is waiting for.

- In a terminal (including `docker compose exec omi ...`) this is one line that updates in place,
  plus a summary line for each source.
- Without a terminal (`docker compose exec -T`, `docker compose logs`, cron, the container's
  scheduled runs) it is plain timestamped lines: one per stage, one per finished source, a final
  summary, and one every 10 seconds in between (`OMI_PROGRESS_INTERVAL`).
- stdout keeps only the result, so `--json` output stays pure JSON. `--quiet` turns progress off;
  `OMI_PROGRESS=auto|tty|plain|off` overrides the detection.

Ctrl+C (SIGINT) or SIGTERM stops a run at its next safe point (a network wait is abandoned at
once). Sources already finished, the download cache and staged batches are kept; the run prints
`Stopped. N records saved; run again to continue.` and exits with 130 (SIGINT) or 143 (SIGTERM).
Running it again continues from there and never publishes a record twice: a batch interrupted
while publishing stays staged and the next run publishes only what the relay does not hold yet.
A second Ctrl+C exits at once; state files are always written to a temporary file and renamed, so
nothing is left half written. After SIGTERM a run exits on its own within `OMI_STOP_TIMEOUT`
seconds (default 20).

Only one ingest run works at a time. A second one exits with status 3 and says which process
holds the lock; add `--wait` to wait for it instead. `omi ingest stop` asks the run in progress to
stop (like Ctrl+C) and waits until it has saved its work.

With Docker Compose:

- `docker compose exec omi omi ingest run` has a terminal, so Ctrl+C reaches the run directly.
- With `docker compose exec -T`, Docker versions that forward signals pass Ctrl+C to the run.
  Where Docker does not, Ctrl+C ends only the local `docker` command and the run keeps going in
  the container; stop it with `docker compose exec omi omi ingest stop`.
- `docker compose stop` stops the scheduled run cleanly within the 30 second grace period, and the
  next run after a start continues where it stopped.

## 11. Searching and inspecting

```sh
omi search llama 8b
omi search --sha256 <64-hex file digest>
omi search --author <64-hex public key>
omi search tiny --limit 5 --json
omi show <event id or a prefix of at least 8 characters>
```

Example:

```
$ omi search tiny
28ecbe8bd749  [2003]  Example Tiny Model 1B (synthetic)  safetensors  license Apache-2.0  1.0 MB  by 16bb3e6e  2026-12-12
    magnet:?xt=urn:btih:1111...&xt=urn:btmh:1220...
    label: withdrawn=confirmed by 16bb3e6e
    label: security_warning=confirmed by e46cb9b8
96fbc9c3ec44  [7864]  Example Tiny Model 1B (synthetic, IPFS package)  safetensors  license Apache-2.0  1.0 MB  by 16bb3e6e  2026-12-12
    ipfs://bafybeidmhdaoh23qj4qswhxvofzf4ecdoiwktyoiu6yx2nwzz52kstapua
2 result(s)
```

Search matches every word against the description and the first value of every tag,
case-insensitively; title matches rank higher. It reads the whole database on each
query, which is fine at pilot scale.

`omi show` prints the full record, the download locators built from its validated
identifiers (magnet, `ipfs://`, HTTPS), every label about it, and listings that share a
declared weight-file digest. It marks:

- a `withdrawn` label not written by the listing's author as `(not by the listing author:
  no effect)`;
- shared weight digests as **related package**, and identical complete file lists as
  **matching declared package**. Neither means the packages are verified equal; only a
  `package_equivalence` label from someone you trust says that;
- a correction (`supersedes`) by a different author as ignored.

Note: `omi search` lists labels but does not apply these rules. A withdrawn or superseded
listing still appears in search results; use `omi show` to see its status.

Nothing is downloaded or fetched by search or show. All text from other people is printed
with control and direction-changing characters escaped, so a record cannot alter your
terminal.

### Web search page (optional)

`omi-web` serves a read-only search page for a node, using only the Python standard
library:

```sh
node/bin/omi-web --home ~/.omi            # http://127.0.0.1:8077/
node/bin/omi-web --home ~/.omi --port 8080 --brand node/web/brands/archive.conf
node/bin/omi-web --home ~/.omi --rebuild  # delete and rebuild the search index, then exit
```

It reads records from the relay's database, checks each again, and keeps a search index in
`state/search.db` that it refreshes every 30 seconds and can rebuild at any time. It never
writes to the node and never fetches URLs from records. It needs strfry: if `omi-web` runs
from a checkout rather than the install prefix, set `OMI_STRFRY` to the installed strfry
(for example `~/.local/omi/bin/strfry`).

Like the relay, keep it on loopback and put the reverse proxy in front of it for public
access. By default it logs request lines, including search terms, but not client IP
addresses: see [privacy-and-security.md](privacy-and-security.md#the-web-search-interface-omi-web).
Configuration, branding and the demo: [../node/web/README.md](../node/web/README.md).

IPFS packages get download links on public HTTPS gateways, so visitors need no extra software.
Choose the gateways with `ipfs_gateways` in `web.conf` or `OMI_WEB_IPFS_GATEWAYS`: URL templates
separated by spaces, with `{cid}` and an optional `{path}`, or `none` to show only `ipfs://` links.
The default is `https://ipfs.orbitor.dev/ipfs/{cid}/{path} https://ipfs.filebase.io/ipfs/{cid}/{path}`.
The links point straight at the gateway; the node never fetches or proxies them. Which gateways
were tested and why these two: [ipfs-gateways.md](ipfs-gateways.md).

## 12. Local policy and removing records

Every record, from every path (your own publishing, sync in either direction, snapshot
import), passes two checks:

1. the OMI format check (not configurable; see [metadata-format.md](metadata-format.md));
2. your `policy.conf`:

```ini
[policy]
# If non-empty, only these authors (64-hex public keys, space separated) are accepted.
allow_authors =
# Authors never accepted by this node.
block_authors =
# Event ids this node's operator removed; used by `omi remove`. One id per line.
deny_ids_file = deny-ids.txt
```

Changes take effect on the next record, without a restart.

To take one record off your node and keep it off:

```sh
omi remove <full 64-hex event id> --reason "why"
```

This deletes it from your database and adds it to `deny-ids.txt`. Your peers keep their
copies; on the next sync the record is offered again and refused, and the sync result is
`complete-with-policy-differences`. Nothing is published, and no other node is affected.

Every refused record is logged with its reason in `logs/rejected.log`, one JSON line each
(rotated at 1 MiB):

```json
{"t": 1797052852, "id": "7ac73dde...", "kind": 1985, "pubkey": "e46cb9b8...", "source": "Sync", "reason": "blocked: event removed by this node's operator"}
```

If you later remove an author from `block_authors` or an id from `deny-ids.txt`, their
records come back on the next sync with any peer that still has them.

How to decide what to accept and show is a policy question. A draft public listing policy
is in [listing-policy.md](listing-policy.md).

## 13. Backups, snapshots and recovery

```sh
omi export --gzip                       # into ~/.omi/snapshots/
omi export --gzip --out /backup/omi     # anywhere else
```

Example:

```
exported 7 events
snapshot: .../omi-snapshot-20261212T052050Z.jsonl.gz
manifest: .../omi-snapshot-20261212T052050Z.manifest.json
```

A snapshot is plain JSON Lines, one signed record per line, exactly as received. The
manifest records the format, profile, record count, byte size and SHA-256 of the
uncompressed data:

```json
{
 "format": "omi-snapshot-0.2",
 "profile": "omi-v0.2",
 "events": 7,
 "bytes": 6725,
 "sha256": "dad902dd68f3e9c4fb7d716f09c4c397f70f1bc0ccd622558f1ff6b07c18bef9",
 "file": "omi-snapshot-20261212T052050Z.jsonl",
 "created_at": 1797052850,
 "compressed": {"file": "omi-snapshot-20261212T052050Z.jsonl.gz", "encoding": "gzip"}
}
```

Snapshots contain no keys, logs, settings or local paths. They can be shared publicly
(they contain only records that are public anyway) over any channel: HTTPS, BitTorrent,
IPFS, a USB stick.

Restore on the same or a new machine:

```sh
omi init && omi start
omi import omi-snapshot-<time>.jsonl.gz --manifest omi-snapshot-<time>.manifest.json
omi peer add wss://... && omi sync
```

Example:

```
manifest verified: 7 events, 6725 bytes, sha256 dad902dd68f3e9c4
lines read: 7, invalid before upload: 0, uploaded: 7, accepted (new or already present): 7, rejected by policy: 0
import complete
```

`import` needs the relay running, because every record goes through the same checks as
synced records (strict JSON, format, signature, your policy). It refuses a snapshot that
does not match its manifest. Without `--manifest` it still checks every record, but
cannot tell whether the file was truncated. Importing the same snapshot twice is
harmless. Exit status 2 means some lines were refused; they are listed.

Back up `keys/author.key` separately and privately if you publish. It is never included in
snapshots. If you lose it, you can no longer publish corrections or withdrawals as the
same author.

The `db/` directory can be copied while the relay is stopped, but only to the same strfry
version and platform. Snapshots are the portable backup.

Measured restore speed: about 800 records per second (125 seconds for 100,000), limited by
the per-record policy check. Bootstrapping an empty node with `omi sync` is about twice as
fast. See [../node/PILOT-NOTES.md](../node/PILOT-NOTES.md) section 12.

## 14. Upgrading and uninstalling

Upgrade: get the new `node/` directory and run `install.sh` again with the same
`--prefix`. It replaces the programs and leaves node directories alone. If `VERSIONS`
changed the strfry commit, the installer rebuilds strfry; take a snapshot first (`omi
export`) in case the new strfry cannot read the old database, then restart the relay.
After upgrading, run `omi config`, restart, and run `omi doctor`.

Uninstall: stop every node (`omi stop`), remove the prefix directory
(`~/.local/omi`) and the `omi` symlink. Node directories (`~/.omi`) are separate; delete
them only if you no longer want the data and keys.

## 15. Command reference

Global options come before the command: `omi [--home DIR] [--version] COMMAND ...`.

| Command | Purpose |
|---|---|
| `init [--name N] [--bind ADDR] [--port P] [--peer URL]` | create a node directory, optionally with first peers |
| `config` | regenerate `strfry.conf` from `omi.conf` |
| `key new` / `key import` / `key show` | create, import (hex or `nsec1` on stdin) or show the author key |
| `start [--foreground]` / `stop` | start or stop the relay |
| `status [--json]` | relay, record count, author and last sync result per peer |
| `peer add URL [--insecure]` / `peer remove URL` / `peer list` | manage peers |
| `sync [--peer URL] [--insecure] [--force] [--loop] [--quiet] [--json]` | two-way sync |
| `publish FILE [--dry-run]` | sign templates and store them (`-` reads stdin) |
| `validate FILE [--template] [-v]` | check records or templates; needs no node |
| `search [TERMS...] [--sha256 H] [--author PK] [--limit N] [--json]` | search local listings |
| `show ID` | one record with locators, labels and related listings |
| `export [--out DIR] [--gzip]` | write a snapshot and manifest |
| `import FILE [--manifest M]` | verify and import a snapshot through normal admission |
| `remove ID [--reason TEXT]` | remove a record locally and never re-admit it |
| `doctor` | check installation and configuration |
| `ingest ACTION` (run, status, review, deferred, reconcile, approve, reject, labels, stop) | automatic catalog import ([section 10](#automatic-catalog-import-optional); `omi ingest --help`) |
| `serve [omi-web options]` | run the read-only search page (`omi serve --help-web`) |
| `publish-snapshot [--torrent] [--ipfs] [--ots] ...` | write a reproducible snapshot release (`omi publish-snapshot --help`) |

Exit status: 0 success, 1 error (message on stderr starting with `omi:`), 2 partial
outcome (some records invalid or refused, or a peer not complete). `omi ingest` uses its own:
0 success, 2 failure, 3 another run holds the lock, 130 or 143 stopped by Ctrl+C or SIGTERM.

Environment: `OMI_HOME` (node directory), `OMI_STRFRY` and `OMI_NAK` (use these tool paths
instead of the installed ones).

## 16. Testing your installation

From a checkout:

```sh
cd node
python3 -m unittest discover -s tests -p 'test_*.py'
STRFRY_BINARY=~/.local/omi/bin/strfry NAK_BINARY=~/.local/omi/bin/nak bash tests/conformance.sh
```

The unit tests check the validator against signed fixtures in a few seconds. The
conformance suite builds the release tarball, installs it in a temporary directory, runs
several nodes on loopback ports (`BASE_PORT`, default 17700) and checks synchronization,
policy, removal, recovery and snapshots. It removes only the directory it created.
Details: [../node/TESTING.md](../node/TESTING.md) and
`node/tests/last-conformance-run.txt` for the latest recorded result.

## 17. Known limits of the pilot

- Tested on macOS (arm64) and in CI on Linux amd64 and arm64. Copying the whole index from
  the public node piraitebay.com to a separate host, and restoring it offline, is tested in CI;
  records flowing back from a separately administered node has not been tested yet.
- No peer discovery. A new node starts from the peers it is given (the Docker setup starts from
  `wss://piraitebay.com`); further peers are added by hand.
- strfry's relay log records client IP addresses. See
  [privacy-and-security.md](privacy-and-security.md).
- Kind 7864 and the `btmh:`, `ipfs:` and `sha256:` identifier prefixes are provisional. Do
  not send OMI records to unrelated public Nostr relays.
- Specification issues found while building the node are in
  [../node/PILOT-NOTES.md](../node/PILOT-NOTES.md).
- Problems with these instructions are listed in [review-findings.md](review-findings.md).
