# Reproducible experiments (Claude, 2026-12-11)

Status: local experiments on one machine, loopback only, synthetic metadata plus metadata (never weights) from two public archives. Findings are interpreted in [CLAUDE-ASSESSMENT.md](CLAUDE-ASSESSMENT.md). Raw outputs of the final runs are in [experiments/claude/results/](experiments/claude/results/).

## Environment

| Item | Version |
|---|---|
| Host | macOS 27.2.1, Apple silicon (arm64), 10 cores, 64 GB RAM |
| strfry | commit `e96f967323b5a8ce375e0f3417d17722d8e15402`, built from source with Homebrew libraries |
| fiatjaf.com/nostr (Khatru, nip77, eventstore) | `v0.0.0-20261109232600-26892fc52a80` |
| nak | 0.22.3 (Homebrew) |
| Go / Python / jq | 1.27.4 / 3.9.6 (stdlib only) / 1.7.1 |
| OpenFace catalog | `https://openface.co/api/v1/snapshot/catalog.jsonl`, fetched 2026-12-11, SHA-256 `a9f21d9a5848f245cb836ddd019b5b7ae0e17baea6193a8f97614bb463c4194e`, 406 lines |
| 6529-ai registry | repository commit `83078487ae701445d746e5cdd9f479d600efa459`; `pins/registry/index.json` SHA-256 `7fdc5454…3eb0`, `pins/ipfs.tsv` SHA-256 `085c918b…1d67`, `pins/registry/manifests/vibevoice-1.5b.json` SHA-256 `4a2dc43c…13ca` |

Not tested: Linux, ARM64 Linux, Raspberry Pi, WAN links, TLS, Relayer at runtime, dtan or other clients at runtime, BitTorrent or IPFS clients, OpenFace witness signature verification.

## Setup

```sh
# strfry (pinned)
brew install nak pkg-config libtool openssl zlib lmdb flatbuffers secp256k1 zstd libuv perl
git clone https://github.com/hoytech/strfry && cd strfry
git checkout e96f967323b5a8ce375e0f3417d17722d8e15402
git submodule update --init && make setup-golpe && make -j10
export STRFRY_CONF_TEMPLATE="$PWD/strfry.conf"   # upstream defaults; lib.sh overrides per node
export PATH="$PWD:$PATH"

# Khatru test node and event generator (from this repository)
cd research/experiments/claude
(cd khatru-node && go build -o "$HOME/bin/khatru-node" .)
(cd gen-events && go build -o "$HOME/bin/gen-events" .)
export PATH="$HOME/bin:$PATH"
export OMI_WORK=/tmp/omi-work    # any empty directory; defaults to ./work
```

Each `run-*.sh` script deletes and recreates `$OMI_WORK`, starts its own relays on ports 7771 to 7776 of 127.0.0.1, and stops them at the end. Run them with `bash`, one at a time.

## Files

| File | Purpose |
|---|---|
| `lib.sh` | shared helpers: per-node strfry config from upstream defaults, start/stop, `sync_both`, ground-truth id listing, synthetic listing publisher |
| `omi-policy.py` | strfry write-policy plugin: OMI kinds only, NIP-09 refused, infohash/CID shape checks, optional author blocklist |
| `khatru-node/` | Khatru relay with LMDB, NIP-77, optional NIP-50 search via bleve, same policy rules in Go |
| `gen-events/` | deterministic signed synthetic listings for scale tests |
| `run-survival.sh` | ROADMAP.md section 2 survival test (S0 to S6) |
| `run-limits.sh` | relay-default edge cases (L1 to L5) |
| `run-scale.sh` | 10k / 100k sync measurements |
| `run-itag.sh` | `i`-tag identifiers indexed by both relays |
| `import-archives.py`, `associate.py`, `run-import.sh` | metadata import from OpenFace and 6529, association by file SHA-256 |
| `crossmatch.py` | archive-wide overlap analysis by file SHA-256 |

Sync is always measured by comparing the complete sorted event-ID set: `strfry scan '{}'` for strfry nodes (local database ground truth), paged `nak req` with `until` for Khatru nodes. Counts alone are never used as proof.

## E1: survival test (`run-survival.sh`)

Topology A–B–C (strfry), B runs `strfry sync <peer> --dir both` against A and C as a stand-in for cron. Keys: one per author, one blocked author. C runs with `OMI_BLOCK_AUTHORS=<blocked pubkey>`. Age limit raised to 100 years.

| Step | What happened | Result |
|---|---|---|
| S1 | 4 listings on each of A, B, C plus one NIP-32 attestation; one sync round | all three hold the same 13 IDs |
| S2 | C partitioned; two same-second listings on each side, a 2015-dated listing on C, a listing on A whose withdrawal label was published on C first, a correction on C; reconnect | all hold the same 21 IDs; old, same-second and out-of-order events present |
| S3 | tampered content with original id/sig; malformed `x`; 70 KB content; NIP-09 deletion; resend of the full set; blocked author published on A | rejected with `invalid: bad event id`, `invalid: x must be 40 lowercase hex`, `invalid: event too large: 70424`, `blocked: NIP-09 deletions…`; duplicates added nothing; blocked author's event on A and B but not C, and still on A and B after further syncs |
| S4 | A stopped and its data directory deleted; new listing on B | reached C |
| S5 | clean Khatru node D, given only C's URL, runs `nak sync D C` | D holds the same 22 IDs as C; D's new listing reached B through C; NIP-50 search on D returned it; `strfry sync` from C to D also worked |
| S6 | `strfry export` from C, SHA-256 recorded; each line checked with `nak verify`; imported twice into new node E offline; E then synced with C | 24 events, 0 verification failures, re-import idempotent, E recovered a listing published after the snapshot, E = C |

Result: `pass=27 fail=0` (identical in three runs). Runtime about 24 s. RSS: strfry 20 to 24 MB, Khatru with search 41 MB. See `results/survival.txt`.

## E2: relay default edge cases (`run-limits.sh`)

| Case | Setup | Observed |
|---|---|---|
| L1 | strfry with upstream `rejectEventsOlderThanSeconds = 94608000` | a listing dated 2015 was rejected |
| L2 | Khatru with `-limit 5` (NIP-77 cap 100), 150 events; strfry `sync --dir down` | "Set reconcile complete. Have 0 need 100"; 100 fetched; a second sync fetched none; kept created_at range 1790000051 to 1790000150, so the oldest 50 were never offered |
| L3 | strfry with `maxSyncEvents = 50`, 150 events | filtered sync: exit 1, `NEG-ERR … blocked: too many query results`, nothing transferred; full-DB sync: all 150 (precomputed tree, limit not applied) |
| L5 | `strfry import` of a kind 1 event into a node whose plugin rejects kind 1 | `1 added, 0 rejected`: import does not run the write policy |
| L4 | B blocks A's author; three `sync_both A B` sessions | B's plugin rejected the same event 6 times |

## E3: scale (`run-scale.sh`)

Two strfry nodes share N signed synthetic listings (50 authors, 10 tags each); each also holds 500 the other lacks. Third node C starts empty.

| Measure | N = 10,000 | N = 100,000 |
|---|---|---|
| JSONL size of shared set | 7.8 MB | 78 MB |
| `strfry import` (no plugin; see L5) | 1.0 s | 8.3 s |
| bidirectional sync of 500 + 500 missing | 0.42 s, 422 KB up / 461 KB down | 0.50 s, 423 KB up / 463 KB down |
| no-op resync | 0.09 s, 733 B | 0.10 s, 733 B |
| empty node bootstrap via NIP-77 | 5.7 s, 9.0 MB down | 50.9 s, 82.7 MB down |
| LMDB size per node | 25 to 28 MB | 208 to 224 MB |
| RSS of node serving the bootstrap | 52 MB | 190 MB |
| RSS of other nodes | 20 to 22 MB | 20 to 40 MB |

Loopback only: network latency and bandwidth limits are not represented.

## E4: hash identifiers in `i` tags (`run-itag.sh`)

A listing carrying `["i","sha256:<hex>"]`, `["i","btmh:1220<hex>"]` and `["i","ipfs:<cid>"]` plus an unrelated listing, published to strfry and to Khatru. `nak req -t i=sha256:<hex>` and `-t i=btmh:<hex>` each returned exactly the one matching event on both relays.

## E5: metadata import and association (`run-import.sh`)

```sh
OF_CATALOG=catalog.jsonl K_INDEX=index.json K_MANIFEST=vibevoice-1.5b.json bash run-import.sh
```

- `import-archives.py openface` turned the OpenFace record for `microsoft/VibeVoice-1.5B@c00898d257e6` (MIT) into an unsigned kind 2003 template (1.8 KB) with `x`, `btmh`, file tags with SHA-256, license, revision, and the archive's witness signature as a reference tag.
- `import-archives.py 6529` turned 6529 entry `vibevoice-1.5b` into a kind 7864 template (2.3 KB) with directory, manifest and per-file CIDs, manifest SHA-256 and upstream revision.
- Importer 1 signed the first with `nak` and published to node A; importer 2 signed the second and published to node B. After one sync both nodes held both events.
- `associate.py` on node B's local data grouped the two listings as one artifact with identical weight-file sets and two locators (BitTorrent v1+v2, IPFS).

The experiments used non-indexed `btmh` and `ipfs` tag names; E4 shows the `i`-prefixed forms recommended in CLAUDE-PROPOSAL.md work on unmodified relays.

## E6: archive overlap (`crossmatch.py`)

```sh
python3 -I crossmatch.py catalog.jsonl ipfs.tsv index.json
```

| Measure | Value |
|---|---|
| OpenFace records / models | 406 / 366; all hybrid v1+v2; 403 with embedded witness signatures |
| OpenFace distinct non-empty files | 14,048 |
| 6529 folders / distinct files / registry entries | 232 / 2,204 / 297 |
| files with the same SHA-256 in both | 298 (95 of at least 1 MiB) |
| OpenFace–6529 pairs sharing a weight file | 29 |
| pairs with identical weight-file sets | 2 (Qwen3-TTS-12Hz-1.7B-CustomVoice, VibeVoice-1.5B) |
| pairs with identical complete file sets | 0 |

Earlier passes that matched on any file, or on any file of at least 1 MiB, produced hundreds of false pairs from shared `.gitattributes`, license and tokenizer files; matching is now restricted to weight files.

## Documented versus verified

| Claim | Status |
|---|---|
| strfry ↔ strfry, strfry ↔ Khatru, nak ↔ both NIP-77 sync | verified |
| Survival after founding node deletion, join via surviving peer, offline restore | verified (single host, loopback) |
| Local policy divergence without remote deletion | verified |
| Khatru NIP-77 truncation; strfry NEG-ERR; strfry age default; import bypasses plugin | verified |
| strfry router live propagation | documented only |
| Relayer behavior | documented only |
| dtan ignores unknown tags; v1-only magnet | documented (source read) |
| Raspberry Pi feasibility | assumption, untested |
| IPFS retrieval, CID reproduction, torrent download | not tested; no weights fetched |
| OpenFace witness signatures valid | not tested |

## Limitations

- One machine; separate processes and data directories stand in for independent hosts. No NAT, TLS, latency or packet loss.
- Synthetic listings have uniform shape; real file lists vary in size.
- The sync "scheduler" is a shell loop, not a timer with backoff and jitter.
- The policy plugin checks shapes, not full SCHEMA.md semantics (URL rules, SPDX parsing, JSON depth).
- The archive analysis trusts the archives' published hashes; no file bytes were downloaded or hashed.
- One intermittent stall during development was traced to `nak event` reading an inherited open stdin; `lib.sh` now closes stdin, and the final runs completed without it.
