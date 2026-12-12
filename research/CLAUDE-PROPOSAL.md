# Proposed minimal OMI architecture (Claude, 2026-12-11)

Status: proposal for discussion. It does not modify the foundational specifications. Evidence for each choice is in [CLAUDE-ASSESSMENT.md](CLAUDE-ASSESSMENT.md) and [CLAUDE-TESTS.md](CLAUDE-TESTS.md).

## Principle

OMI should be a **profile** of existing standards plus an **operator configuration**, not a new protocol. Original code is limited to the parts no existing tool provides: OMI-specific validation, archive import, and a search page.

## 1. Components of a full node

```
            peers (any compatible relay)
                 ▲          │
   NIP-77 sync + EVENT/REQ  │  NIP-01
                 │          ▼
┌──────────────────────────────────────────┐
│ relay (pilot: strfry, unmodified)        │
│   LMDB event store (authoritative)       │
│   write policy: omi-policy (OMI code)    │
├──────────────────────────────────────────┤
│ sync loop: strfry sync --dir both per    │
│   configured peer, with jitter (cron)    │
│ optional: strfry router for live push    │
├──────────────────────────────────────────┤
│ search page (OMI code, read only)        │
│   queries the relay with REQ / #i / NIP-50│
└──────────────────────────────────────────┘
 snapshots: strfry export → JSONL + SHA-256, published anywhere
```

No model files are stored, no IPFS or BitTorrent client runs, and no account or external service is needed.

## 2. Event profile

### 2.1 Listing with a BitTorrent locator: NIP-35 kind 2003

All SCHEMA.md listing fields move from JSON `content` into tags. `content` holds the plain-text description.

| Tag | Meaning | Indexed by relays |
|---|---|---|
| `["title", name]` | NIP-35 title | no (bleve indexes it for NIP-50) |
| `["x", v1hex]` | NIP-35 v1 infohash, lowercase | yes |
| `["i", "btmh:1220<64 hex>"]` | v2 infohash multihash | yes |
| `["file", path, size, sha256]` | NIP-35 file entry plus raw-file SHA-256 as a 4th element | no |
| `["i", "sha256:<hex>"]` | one per weight file, for "who lists these bytes" queries | yes |
| `["i", "ipfs:<cid>"]` | optional additional IPFS locator (with the CID profile noted in a `cidprofile` tag) | yes |
| `["t", "omi-v1"]`, `["t", "ai-model"]`, `["i", "tcat:ai,model,<task>"]` | profile marker and categories | yes |
| `["license", spdx]`, `["license_url", url]` | license claim | no |
| `["publisher", name]`, `["r", source_url]`, `["revision", rev]` | upstream claim | `r` yes |
| `["format", …]`, `["quantization", …]`, `["architecture", …]`, `["params", n]`, `["size", bytes]` | model facts | no |
| `["manifest", sha256, url]` | optional external manifest, RFC 8785 canonical JSON | no |
| `["e", id, "", "supersedes"]` | correction of the author's own earlier listing | yes |

Existing NIP-35 clients see a normal torrent. Keep the total under the operator size limit; large file lists go into the external manifest.

### 2.2 Listing without a torrent

Same tags, no `x`, at least one `ipfs:` (or later another locator scheme), under a separate kind coordinated with the kinds registry (the experiments used provisional 7864). Option to revisit: an upstream NIP-35 amendment that makes `x` optional and adds `btmh:`/`ipfs:` locators, which would let one kind cover both.

### 2.3 Attestations, withdrawals, comments: existing kinds

- NIP-32 kind 1985, `["L","org.openmodelindex"]`, `["l", claim, "org.openmodelindex"]`, `["e", target]`, plus `["result", confirmed|rejected|unknown]`, `["observed_at", unix]`, `["method", text]`, optional `["evidence", url, sha256]`. Claims: the SCHEMA.md list plus `same_bytes` (two listings carry identical files) and `withdrawn` (only meaningful from the listing's author).
- NIP-35 kind 2004 for comments.
- NIP-09 kind 5 is refused by policy, so no remote deletion exists; withdrawal is a label.

### 2.4 Artifact identity and multiple locators

- An **artifact** is a set of files identified by raw SHA-256. No new cross-transport hash is introduced.
- A node derives groups locally from `sha256:` tags (see `associate.py`). Only weight files, or all files above a size floor, count toward grouping; small shared files are ignored.
- Independent submitters can list the same bytes under different locators; clients show one artifact with several sources, each with its own submitter, license claim and labels.
- A `same_bytes` label records that someone actually compared files; a computed tag match is shown as "same declared hashes", not as verified.

## 3. Operator profile (required configuration)

| Setting | Value | Why |
|---|---|---|
| strfry `rejectEventsOlderThanSeconds` | effectively unlimited | default 3 years drops legitimate history |
| `rejectEventsNewerThanSeconds` | keep bounded (default 900) | limits future-dated spam |
| `maxEventSize` | 64 KiB (default) | matches SCHEMA.md limits |
| NIP-09 kind 5 | rejected by policy | append-only semantics |
| NIP-40 `expiration` tag | rejected by policy | Khatru deletes expired events by default |
| NIP-77 | serve complete set or NEG-ERR | Khatru's default truncates silently |
| Khatru `maxQueryLimit` | ≥ expected set ÷ 20, or use strfry | see above |
| Snapshot import | pipe through omi-policy before `strfry import` | import bypasses the plugin |
| Bind / TLS | loopback relay behind a TLS reverse proxy for public peers | standard practice |

A conformance script (an extension of `run-limits.sh`) should check any implementation against these before it is listed as compatible.

## 4. What needs original code

| Piece | Size estimate | Exists today in experiments/claude? |
|---|---|---|
| `omi-policy`: validate the tag profile, size and kind rules, optional allow/blocklists | ~150 lines, any language | yes, prototype (Python, strfry plugin protocol) |
| Sync scheduler: peer list file, cron or systemd timer running `strfry sync`, backoff | shell or ~100 lines | partly (loop in lib.sh) |
| Snapshot tooling: export, SHA-256 manifest, policy-filtered import | shell, ~30 lines | partly |
| Importers: OpenFace catalog, 6529 registry → unsigned events | ~100 lines each | yes, prototype |
| Search page: static HTML/JS querying the relay over WebSocket, or a small server | ~300 lines | no |
| Conformance tests | shell | yes (`run-survival.sh`, `run-limits.sh`, `run-itag.sh`) |

Everything else (event format, signatures, storage, reconciliation, transport, export, verification) is existing software.

## 5. Implementation plan

**Phase 0: decisions (no code).** Adopt or reject: NIP-35 tag profile, NIP-32 labels, i-tag identifiers, operator profile. Ask the kinds registry and NIP-35 authors about `btmh:`/`ipfs:` and a non-torrent kind. Contact OpenFace and 6529 about data terms and shared vocabulary.

**Phase 1: pilot on existing software.** Package strfry (pinned commit) + omi-policy + sync timer + snapshot script as a documented install. Run the four-node survival test across three independently administered hosts over TLS. Publish fixtures (valid and invalid events) and the conformance script.

**Phase 2: second implementation.** Turn the Khatru experiment into an optional single Go binary (relay, NIP-77 client sync, policy, search without lingua or via SQLite FTS5). Gate on strfry ↔ Go conformance, including the truncation test.

**Phase 3: imports and search.** Import a small set of permissively licensed artifacts from OpenFace and 6529 as importer-signed claims, with archive references. Ship the read-only search page with separate indicators for listing, verification labels, license claim and observed availability.

**Phase 4: optional channels.** NIP-66 peer hints, snapshots over BitTorrent and IPFS, BEP 46 pointer to the latest snapshot, verification agents that publish `origin_match`/`same_bytes` labels.

## 6. Open questions

- Kind number for non-torrent listings, and whether NIP-35 maintainers will accept optional `x`.
- Whether `i` tags with `sha256:` collide with any NIP-73 external-identifier convention (NIP-73 also uses `i`); coordinate the prefix.
- Event size for models with hundreds of files (6529 has one entry with 210 files): inline file tags versus external manifest.
- Raspberry Pi resource figures and strfry ARM64 builds.
- Legal review of operating a public index of model locators.
