# OMI pilot node

This is the installable node for the Open Model Index private pilot (profile draft 0.2).
A node stores OMI listings and labels, checks every incoming event against the OMI 0.2
profile and your own local policy, and synchronizes with the peers you choose.

The node is a thin layer over two existing programs, used unmodified:

| Component | Role | Version | License |
|---|---|---|---|
| [strfry](https://github.com/hoytech/strfry) | Nostr relay, storage (LMDB), NIP-77 sync | pinned commit in `VERSIONS` | GPL-3.0 |
| [nak](https://github.com/fiatjaf/nak) | signing and signature checks | pinned release, SHA-256 checked | Unlicense |
| `omi` (this directory) | profile validation, policy, sync scheduling, snapshots, CLI | 0.2.0-pilot | see repository `LICENSE` |

`omi` needs only Python 3.8 or newer and its standard library. There are no Python packages to install.

Status: private pilot. Do not run it as a public service yet. Nothing here downloads, seeds or
serves model files; the node only handles metadata.

---

## 1. Install

### Prerequisites

strfry is built from source at the pinned commit, so you need its build tools first.

Debian or Ubuntu:

```sh
sudo apt install -y git g++ make pkg-config libssl-dev zlib1g-dev liblmdb-dev \
  libflatbuffers-dev libsecp256k1-dev libzstd-dev python3 curl
```

macOS with Homebrew:

```sh
brew install pkg-config libtool openssl zlib lmdb flatbuffers secp256k1 zstd libuv perl
```

### Run the installer

From a release tarball:

```sh
tar xzf omi-node-0.2.0-pilot.tar.gz
cd omi-node-0.2.0-pilot
./install.sh --link-dir ~/.local/bin
```

Or from a repository checkout: `sh node/install.sh --link-dir ~/.local/bin`.

The installer:

- installs everything into one directory, `~/.local/omi` by default (`--prefix` to change it);
- builds strfry at the pinned commit and checks the built version;
- downloads the pinned nak release and refuses it if the SHA-256 does not match `VERSIONS`;
- never uses `sudo` and refuses system directories as a prefix;
- with `--link-dir`, puts an `omi` symlink in that directory.

If you already have strfry built at the pinned commit, or the pinned nak, reuse them with
`--strfry-binary PATH` and `--nak-binary PATH`. Building strfry takes several minutes.

Check the result:

```sh
omi --version
omi doctor
```

To uninstall, stop the node and delete the prefix directory. Your node data lives separately
(see below) and is not touched.

## 2. Create and start a node

```sh
omi init --name my-node            # creates ~/.omi
omi key new                        # author key for publishing (optional)
omi start
omi status
```

All node data lives in one directory, `~/.omi` by default. Use `--home DIR` (or the
`OMI_HOME` environment variable) to run several nodes on one machine.

```
~/.omi/
  omi.conf          your settings (edit this)
  policy.conf       your admission policy (edit this)
  peers.txt         peers to synchronize with, one URL per line
  deny-ids.txt      events you removed; never re-admitted
  strfry.conf       generated from omi.conf by `omi config`; do not edit
  policy-plugin.sh  generated; do not edit
  db/               the event database (LMDB)
  keys/             author.key (secret, mode 600) and author.pub
  logs/             relay.log, sync.log, rejected.log
  state/            relay pid and per-peer sync state
  snapshots/        exports
```

By default the relay listens on `127.0.0.1:7777` only. After editing `omi.conf`, run
`omi config` and restart (`omi stop && omi start`).

### Accepting connections from other hosts

Keep the relay on loopback and put a TLS reverse proxy (for example Caddy or nginx) in front
of it, then give peers your `wss://` address. `omi` refuses plain `ws://` peers on anything
but loopback unless you pass `--insecure`, which is meant only for isolated test networks.

## 3. Peers and synchronization

```sh
omi peer add wss://omi.example.org
omi peer list
omi sync                           # one round with every peer
omi status                         # last result per peer
```

Each sync is two-way: you receive what the peer has and you do not, and the peer receives
what you have. Both sides apply their own checks, so a peer can never force an event onto
your node.

Every result is one of:

| Status | Meaning |
|---|---|
| `complete` | both sides now hold the same events |
| `complete-with-policy-differences` | the only remaining differences are events one side refused (profile or local policy). Normal when policies differ. |
| `partial` | some events still differ for no recorded reason, after `max_passes` attempts. Retried later. |
| `failed` | could not connect or the peer refused the sync. Retried with backoff. |

`omi sync` exits with status 0 only when every peer is `complete` or
`complete-with-policy-differences`, and 2 otherwise. Every result is appended to
`logs/sync.log` as one JSON line.

After a failure, a peer is retried with exponential backoff (doubling from `interval`, up
to `max_backoff`, with random spread so nodes do not retry in lockstep). `omi sync --force`
ignores the backoff.

### Run sync continuously

`omi sync --loop` runs a round every `interval` seconds plus random `jitter`. Settings are in
the `[sync]` section of `omi.conf`.

With systemd (Linux), user units are in `share/omi/systemd/` under the install prefix:

```sh
mkdir -p ~/.config/systemd/user
cp ~/.local/omi/share/omi/systemd/omi-*.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now omi-relay omi-sync
loginctl enable-linger "$USER"     # keep running after you log out
```

Edit `ExecStart` in the units if you used a different prefix or `--home`.

## 4. Publishing

Write an unsigned template (no `id`, `pubkey`, `sig`; `created_at` optional) and publish it:

```sh
omi validate --template examples/listing-torrent.json
omi publish examples/listing-torrent.json --dry-run
omi publish examples/listing-torrent.json
```

`publish` checks the template, signs it with `keys/author.key`, checks the signed event
again, and stores it on your node. Peers receive it on their next sync. A file may hold one
JSON template or many, one per line. See `examples/` and `../SCHEMA.md` for the fields.

The secret key is passed to nak through its environment and standard input, never on the
command line. To use an existing key: `omi key import < keyfile` (64 hex characters).

## 5. Searching

```sh
omi search llama 8b
omi search --sha256 <64-hex weight digest>
omi show <event id>
```

`show` prints the event, the locators built from its validated identifiers (magnet, IPFS,
HTTPS), labels about it, and related listings. Listings that share a weight file digest are
shown as **related packages**. That is not a claim that the packages are the same: only
an explicit `package_equivalence` label says that. Nothing is downloaded or fetched.

All text from other publishers is shown with control and direction-changing characters
escaped, so a listing cannot alter your terminal.

## 6. Local policy and removal

`policy.conf` controls what your node admits beyond the profile checks. Changes apply to
the next event without a restart.

```ini
[policy]
allow_authors =          # if set, only these authors
block_authors = <hex> <hex>
deny_ids_file = deny-ids.txt
```

To take one event off your node and keep it off:

```sh
omi remove <event id> --reason "why"
```

This deletes it locally and adds it to `deny-ids.txt`. It does not affect other nodes and
does not publish anything. If you later remove an author from `block_authors`, their events
are admitted again on the next sync.

Every refused event, from any path, is logged with its reason in `logs/rejected.log`
(rotated at 1 MiB).

## 7. Backups and recovery

```sh
omi export --gzip                  # snapshots/omi-snapshot-<time>.jsonl.gz + .manifest.json
```

A snapshot is plain JSON Lines, one signed event per line. The manifest records
the format, profile, event count, byte size and SHA-256 of the uncompressed file. It
contains no keys or local paths. Copy both files anywhere.

To restore, on the same or a new machine:

```sh
omi init && omi start
omi import omi-snapshot-<time>.jsonl.gz --manifest omi-snapshot-<time>.manifest.json
omi peer add wss://...  && omi sync
```

`import` checks the manifest first and refuses a snapshot that does not match. Every
event then goes through the same checks as synced events: strict JSON, profile,
signature, and your local policy. Import never bypasses admission. Importing the same
snapshot twice is harmless. Exit status 2 means some lines were refused; they are listed
in the output.

Snapshots are the backup. The `db/` directory can also be copied while the relay is
stopped, but only to the same strfry version and platform.

Back up `keys/author.key` separately and privately if you publish. It is never included
in snapshots.

## 8. Troubleshooting

| Symptom | Check |
|---|---|
| `omi start` fails | `logs/relay.log`; port in use; run `omi doctor` |
| a peer stays `failed` | the URL, TLS, and whether the peer is up; `omi sync --peer URL --force` shows the error |
| `partial` keeps repeating | `logs/sync.log`; the peer may be overloaded or stopping mid-sync |
| an event is missing | `logs/rejected.log` for its id; `deny-ids.txt`; `policy.conf` |
| events from years ago missing elsewhere | the other relay may reject old events; OMI nodes accept them |

## 9. Testing

```sh
python3 -m unittest discover -s tests -p 'test_*.py'     # validator against signed fixtures
bash tests/conformance.sh                                 # full suite on the installed package
```

`conformance.sh` builds the release tarball, installs it into a temporary directory, and
runs every check against the installed `omi`, strfry and nak on loopback ports
(`BASE_PORT`, default 17700). It removes only the temporary directory it created. Set
`STRFRY_BINARY` and `NAK_BINARY` to skip the strfry build. The latest result is in
`tests/last-conformance-run.txt`.

`fixtures/generate.py` regenerates the signed fixtures. It uses public test-only keys that
must never be used for real records.

## 10. Known limits of the pilot

- Tested on macOS (arm64). Linux follows the same steps but has not been tested yet.
- No public relay, website or discovery service. Peers are configured by hand.
- strfry's relay log includes client IP addresses.
- See `PILOT-NOTES.md` for specification issues found while building this node.
