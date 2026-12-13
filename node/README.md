# OMI node

The installable Open Model Index node (profile draft 0.2). A node
stores OMI listings and labels, checks every incoming record against the OMI 0.2 profile
and your own local policy, and synchronizes with the peers you choose. It handles metadata
only: nothing here downloads, seeds or serves model files.

This page is the short reference for an install without Docker. To run a node with Docker,
follow [docs/run-a-node.md](../docs/run-a-node.md). The complete guide is
[docs/operator-guide.md](../docs/operator-guide.md) (online:
https://github.com/openmodelindex/openmodelindex/blob/main/docs/operator-guide.md). New to
OMI? Start with [QUICKSTART.md](../QUICKSTART.md).

| Component | Role | Version | License |
|---|---|---|---|
| [strfry](https://github.com/hoytech/strfry) | relay, storage (LMDB), NIP-77 sync | pinned commit in `VERSIONS` | GPL-3.0, unmodified |
| [nak](https://github.com/fiatjaf/nak) | keys, signing, signature checks | pinned release, SHA-256 checked | Unlicense |
| `omi` (this directory) | validation, policy, sync scheduling, snapshots, CLI | 0.2.6 | MIT (repository `LICENSE`) |

`omi` needs Python 3.8 or newer and its standard library only.

## Install

Build tools for strfry (skip if you reuse a strfry binary):

```sh
# Debian, Ubuntu, Raspberry Pi OS 64-bit: prints the apt-get command (--install runs it)
sh scripts/deps-debian.sh
# macOS (Homebrew)
brew install pkg-config libtool openssl zlib lmdb flatbuffers secp256k1 zstd libuv perl
```

From a checkout: `sh node/install.sh --link-dir ~/.local/bin`.
From a release tarball: `tar xzf omi-node-0.2.6.tar.gz && cd omi-node-0.2.6 && ./install.sh --link-dir ~/.local/bin`.

Installs into `~/.local/omi` (`--prefix DIR` to change), builds strfry (`--jobs N` to
limit parallel compile jobs on small machines) at the pinned commit
(50 seconds on a fast laptop, several minutes elsewhere), downloads nak and checks its
SHA-256, never uses `sudo`. Reuse existing pinned binaries with `--strfry-binary PATH` and
`--nak-binary PATH` (install then takes about 2 seconds). `omi --version` should print
`omi 0.2.6`.

## Use

```sh
omi init --name my-node        # creates ~/.omi; --home DIR or OMI_HOME for another place
omi key new                    # signing key, only needed to publish
omi start
omi doctor                     # checks installation and node; needs `omi init` first
omi status

omi peer add wss://omi.example.org
omi sync                       # one two-way round with every peer

omi validate --template examples/listing-torrent.json   # works without a node
omi publish examples/listing-torrent.json --dry-run
omi publish examples/listing-torrent.json

omi search tiny
omi show <id or 8+ character prefix>

omi export --gzip
omi import <snapshot> --manifest <manifest>
omi remove <full id> --reason "why"
omi stop
```

`--home DIR` goes before the command: `omi --home DIR status`.

The `examples/` paths are relative to this `node/` directory. More validated examples are
in `../docs/examples/`.

## Node directory

```
~/.omi/
  omi.conf          settings (edit, then `omi config` and restart)
  policy.conf       allow_authors, block_authors, deny_ids_file (applies immediately)
  peers.txt         peer URLs
  deny-ids.txt      records removed with `omi remove`; never re-admitted
  strfry.conf, policy-plugin.sh   generated; do not edit
  db/               the database (LMDB)
  keys/             author.key (secret, mode 600), author.pub
  logs/             relay.log (includes client IPs), sync.log, rejected.log
  state/            relay pid, per-peer sync state
  snapshots/        exports
```

The relay listens on `127.0.0.1:7777`. For peers on other hosts, keep it there and put a TLS
reverse proxy in front; peers must use `wss://`. Plain `ws://` is accepted only for loopback
unless you pass `omi peer add --insecure` (isolated test networks only).

## Sync results

| Status | Meaning |
|---|---|
| `complete` | both sides hold the same records |
| `complete-with-policy-differences` | remaining differences are records one side refused |
| `partial` | records still differ after `max_passes` attempts; retried later |
| `failed` | could not connect or the peer refused; retried with backoff |

`omi sync` exits 0 only if every peer is `complete` or `complete-with-policy-differences`,
otherwise 2. Results are appended to `logs/sync.log`. `omi sync --loop` runs every
`interval` plus random `jitter` seconds (`[sync]` in `omi.conf`). systemd user units are in
`<prefix>/share/omi/systemd/`.

## Snapshots

`omi export` writes the records as JSON Lines plus a manifest (format, profile, count, bytes,
SHA-256). No keys, logs or paths. `omi import` checks the manifest and passes every record
through the normal admission checks (format, signature, your policy); re-importing is
harmless; exit status 2 means some lines were refused.

## Tests

```sh
python3 -m unittest discover -s tests -p 'test_*.py'
STRFRY_BINARY=... NAK_BINARY=... bash tests/conformance.sh   # full suite on the installed package
```

See [TESTING.md](TESTING.md) and `tests/last-conformance-run.txt`. `fixtures/generate.py`
regenerates signed fixtures with public test-only keys that must never be used for real
records.

## More

- Troubleshooting: [docs/troubleshooting.md](../docs/troubleshooting.md)
- Writing records: [docs/submitting-records.md](../docs/submitting-records.md),
  [docs/metadata-format.md](../docs/metadata-format.md)
- Privacy and logs: [docs/privacy-and-security.md](../docs/privacy-and-security.md)
- Specification issues found while building the node: [PILOT-NOTES.md](PILOT-NOTES.md)
- Known limits: tested on macOS arm64 and in CI on Linux amd64 and arm64; no peer discovery
  (peers are configured by hand; the Docker setup starts from `wss://piraitebay.com`); strfry's
  relay log records client IP addresses (kept 7 days by default, `[logs]` in `omi.conf`).
- Automatic catalog import (`omi ingest`): [docs/operator-guide.md](../docs/operator-guide.md#automatic-catalog-import-optional).
