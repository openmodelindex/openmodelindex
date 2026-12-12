# Independent assessment of the OMI architecture (Claude, 2026-12-11)

Status: research note. It does not change PROTOCOL.md, SCHEMA.md or ROADMAP.md. Companion files: [CLAUDE-PROPOSAL.md](CLAUDE-PROPOSAL.md) (recommended architecture and plan) and [CLAUDE-TESTS.md](CLAUDE-TESTS.md) (commands, raw results, limitations). Scripts are in [experiments/claude/](experiments/claude/).

Every claim below carries one of three labels:

- **[Verified]** observed in a local experiment described in CLAUDE-TESTS.md.
- **[Source]** read in upstream documentation or source code at the pinned revision; not executed.
- **[Assumption]** reasoning or general knowledge not checked for this project.

## Summary

1. **The core design holds.** Nostr events plus NIP-77 reconciliation gave bidirectional replication, partition recovery, survival after the founding node was deleted, a clean join through a surviving peer, and offline snapshot restore, using only unmodified existing software (strfry, nak, and a 60-line Khatru wrapper). 27 of 27 survival checks passed. [Verified]
2. **Replication needs no original code.** The only OMI-specific logic exercised was an admission policy script (about 90 lines) and a cron-style loop of `strfry sync`. [Verified]
3. **Reuse NIP-35 for listings instead of a JSON-in-content schema.** Put model metadata in tags of kind 2003. Tags are indexed by unmodified relays, readable by existing NIP-35 clients, and need no custom parser to filter. Carry v2 infohashes, file SHA-256 digests and IPFS CIDs as `i` tag prefixes (`btmh:`, `sha256:`, `ipfs:`), the same pattern NIP-35 already uses for `imdb:` and `tcat:`. Both strfry and Khatru answered `#i` queries on these with no changes. [Verified]
4. **Reuse NIP-32 labels (kind 1985) for attestations, withdrawals and supersession** instead of new content types. [Verified that they store, replicate and resolve out of order; semantics are a proposal]
5. **Relay defaults are the main risk, not the protocol.** Three upstream defaults silently break OMI requirements: strfry drops events older than 3 years; Khatru's NIP-77 handler only considers `maxQueryLimit × 20` events and reports a complete sync anyway; and NIP-09 deletion and NIP-40 expiry are processed by default. All three are fixable by configuration or policy, but must be pinned in an OMI operator profile. [Verified for the first two; Source for NIP-40]
6. **Transport-neutral listings are practical.** OpenFace (BitTorrent) and 6529 (IPFS) both publish raw-file SHA-256 per file. That digest, not names, CIDs or infohashes, is the correct join key. A metadata-only import of the same model from both archives, signed by two independent keys on two nodes, replicated and was associated automatically by weight-file digest. [Verified]
7. **Do not expect archive file sets to match.** Across 406 OpenFace records and 232 6529 folders, 29 pairs share at least one weight file, only 2 share the exact same weight files, and none share an identical complete file set (OpenFace packs whole repositories; 6529 selects files and adds conversions). Association has to be per file, and one torrent can contain several 6529 artifacts. [Verified on catalog metadata]
8. **No alternative protocol is simpler overall.** Plain signed snapshots, git, BEP 46 mutable torrents and IPFS are good as optional recovery channels, but none provides multi-writer, bidirectional, policy-filtered merge with as little new code. [Source and Assumption; not prototyped]

## 1. Relay implementations

| | strfry | Khatru (fiatjaf.com/nostr/khatru) | Relayer | nak |
|---|---|---|---|---|
| Revision examined | commit e96f967 (2026-12-08) | module v0.0.0-20261109232600-26892fc52a80 | v2.3.2 (2026-11-25) | 0.22.3 |
| License | GPL-3.0 | Unlicense | Unlicense | Unlicense |
| Language / form | C++ standalone relay | Go library; you write main() | Go framework plus example binaries | Go CLI |
| Storage | LMDB (embedded) | LMDB, BoltDB, bleve, others | eventstore v0.17 (PostgreSQL in the example binary) | in-memory test relay |
| NIP-77 server | yes [Verified] | yes [Verified] | yes [Source] | yes, `nak serve --negentropy` [Source] |
| NIP-77 client (initiates sync) | `strfry sync --dir both` [Verified] | `nip77.NegentropySync` in library [Source] | no [Source] | `nak sync relay1 relay2` [Verified] |
| Live push between nodes | `strfry router` [Source] | not built in | not built in | no |
| Admission policy | external plugin, any language, JSON over stdin [Verified] | Go hooks (`OnEvent`, policies package) [Verified] | Go interface `AcceptEvent` [Source] | none |
| Export / import | `strfry export` / `import` JSONL [Verified] | via eventstore code or nak | via storage | `nak req` / `nak event` |
| Search | none | NIP-50 via bleve eventstore [Verified] | `search` example [Source] | `--search` client flag |
| Observed size | 20 MB binary, about 20 to 50 MB RSS idle, 190 MB RSS while serving a 100k-event sync | 13 MB binary without search; 163 MB with bleve (language models from lingua-go); about 40 MB RSS | not run | Homebrew package |

Findings:

- **strfry** is the most complete zero-code option: relay, sync client, live router, export/import, policy plugin, Prometheus metrics. It does not ship release binaries; it must be built (C++20, several system libraries). Built cleanly on macOS arm64 with Homebrew [Verified]. ARM64 Linux and Raspberry Pi builds are documented by the community but not tested here [Assumption]. GPL-3.0 is fine for running it as a separate process beside MIT OMI code; bundling strfry binaries in an OMI release requires offering its source [Assumption: standard GPL reading, not legal advice].
- **Khatru** is the best base if OMI later wants one Go binary. The old `github.com/fiatjaf/khatru` and `github.com/nbd-wtf/go-nostr` repositories are archived; current code lives in the `fiatjaf.com/nostr` module, which is unversioned (pseudo-versions only) [Source]. Pin by pseudo-version and expect API churn.
- **Relayer** is maintained (release 2025-11), but depends on the archived `go-nostr` v0.52 and `eventstore` packages, its reference binary needs PostgreSQL, and the basic example deletes events older than three months on a timer [Source]. Not recommended as the OMI base.
- **nak** is ideal for fixtures, signing, verification (`nak verify`), schema validation against the kinds registry (`nak validate`) and ad-hoc two-relay sync. Not intended as a runtime daemon.

## 2. NIP-77 and Negentropy

- Negentropy implementations exist in C++ (strfry, reference), Go (fiatjaf.com/nostr/nip77), JavaScript and Rust (hoytech/negentropy, MIT) [Source].
- **Cross-implementation sync works in both directions**: strfry client against Khatru server, nak (Go) against strfry and Khatru [Verified].
- **Efficiency is excellent.** With 100,000 shared events and 500 unique on each side, a bidirectional sync took 0.5 s and moved about 0.9 MB, almost all of it the 1,000 missing events themselves. A no-op resync moved 733 bytes [Verified].
- **Bootstrapping an empty node is a bulk download**: 101,000 events took 51 s and 83 MB (compressed) over loopback [Verified]. Snapshots are the better path for large first joins.
- **Truncation is the main hazard.** Khatru's handler queries at most `maxQueryLimit × 20` events for a NIP-77 session. With `limit=5` and 150 events, strfry reported "Set reconcile complete. Have 0 need 100", fetched 100, and a second sync fetched nothing more. The oldest 50 events were never offered [Verified]. strfry instead returns `NEG-ERR blocked: too many query results` when a filtered query exceeds `maxSyncEvents`, which is the correct, loud failure [Verified]. strfry's full-database sync uses a precomputed tree and was not limited [Verified]. OMI must require that a node either serves the complete matching set or returns NEG-ERR, and should test every implementation against this.
- NIP-77 does not discover peers, does not carry policy, and does not remember rejections. A node that rejects an event is offered it again on every session (6 rejections of one event over 3 syncs) [Verified]. Cost is small at pilot scale but grows with spam. Mitigations without code: narrow sync filters (for example by allowed authors) so unwanted events are never in the reconciled set [Assumption]; with code: a per-peer rejected-ID cache in a future scheduler.

## 3. NIP-35 and existing torrent indexes

- NIP-35 (draft, optional) defines kind 2003: `title`, `x` (v1 infohash), `file` (path, size), `tracker`, `t` categories and prefixed `i` references; kind 2004 for comments. Kind 2003 is listed in the kinds registry as in use [Source].
- **dtan** (reference client) parses tags with a switch and ignores unknown ones, accepts `x` only as 40 hex characters, and builds the magnet only from the v1 hash, deliberately dropping untrusted parameters [Source]. So an OMI listing with extra tags displays in dtan, a hybrid torrent works, and a pure v2 torrent would show no usable magnet [Source; dtan not run].
- **Lighthouse** (MIT fork of bertho-zero/lighthouse) indexes kind 2003, adds web-of-trust filtering and publishes curator decisions as a non-standard addressable kind 30172 [Source]. It proves demand for curated NIP-35 indexing, but its curation kind is not standardized; OMI should prefer NIP-32 labels.
- **Can OMI profile NIP-35 instead of inventing a format? Yes**, for anything with a BitTorrent locator. The current SCHEMA.md stores a JSON object in `content` under an unregistered kind 7864. That hides fields from relay indexes, from NIP-35 clients and from NIP-50 search. The tag profile in CLAUDE-PROPOSAL.md keeps every SCHEMA.md field but moves it into tags. Unknown tags are ignored by existing clients [Source], and strfry/Khatru stored and served events with 20+ tags without issue [Verified].
- **v2-only torrents**: NIP-35 has no field for them. Carry the v2 multihash as `["i","btmh:1220…"]` (indexed, queryable [Verified]) and propose an upstream NIP-35 amendment. Until then, prefer hybrid torrents (all 406 OpenFace records are hybrid v1+v2 [Verified]).
- **IPFS-only artifacts** do not fit kind 2003 (no torrent, no magnet). Use a separate kind until upstream discussion settles it, so NIP-35 clients are not shown unusable entries. The experiment used provisional 7864 [Verified as workable]; the number must still be coordinated with the registry.

## 4. OpenFace and 6529: interoperability

**OpenFace** (MIT, v0.3.0, commit fd43c9f): a BitTorrent archive of Hugging Face snapshots with deterministic hybrid torrents (same repo and revision produce the same v1 and v2 infohashes), per-file SHA-256, BEP-19 web seeds and a public JSONL catalog snapshot [Source]. The catalog fetched on 2026-12-11 had 406 records, all hybrid, 403 with embedded witness signatures [Verified].

- Its "100% forkable" catalog is a single upstream: mirrors pull from openface.co; there is no peer-to-peer merge [Source]. Witness trust is pinned to two hardcoded Ed25519 keys when talking to openface.co [Source].
- Witness signatures cover `sha256(json.Marshal(Go struct))` with some fields cleared. That depends on Go struct field order and encoder behavior, so other languages cannot reliably reproduce the digest [Source]. OMI should reference these signatures (the import prototype records them as `archive_witness` tags), not treat them as verified provenance.
- OpenFace's deterministic packing is valuable to OMI: anyone can recompute the infohash from a pinned revision, so a listing's torrent identity can be checked without trusting the lister [Source].
- Its catalog snapshot carries no explicit data license; code is MIT [Source]. Ask before bulk import.

**6529 AI** (Apache-2.0, commit 8307848, newer than the 9f785a1 named by the 6529.io page): IPFS archive with a registry index (297 entries) and one manifest per entry, stored in git under `pins/registry/` and pinned on IPFS [Source].

- Manifests (`6529.ai.manifest.v2`) list each file's path, size, raw SHA-256, CID, role (weights, license, ...) and upstream `huggingface.co` repo, path and revision; they record license SPDX, license-condition bits, format and quantization, and name the tool and inputs for converted files [Source]. The index's `manifestSha256` matched the bytes of the committed manifests [Verified for 2 manifests].
- Manifests are serialized with RFC 8785 (JSON Canonicalization Scheme), so their digests are reproducible across languages [Source]. This is stronger than OpenFace's approach and worth reusing for any OMI external manifest.
- CIDs depend on chunking parameters. 6529 records `cidProfile` 2 (CIDv1, raw leaves, 1 MiB chunks, 174 links per node); the newer `unixfs-v1-2025` profile gives the same file a different CID [Source]. A CID is therefore not a file identity across archives; raw SHA-256 is.
- Import is feasible without IPFS at all, from the git repository. Because the registry is versioned in git and pinned by CID, an importer can pin an exact index revision [Source].

**Association result.** Joining both archives on weight-file SHA-256 found 29 overlapping pairs, 2 with identical weight files (Qwen3-TTS-12Hz-1.7B-CustomVoice and VibeVoice-1.5B) and 0 with identical complete file sets [Verified]. Several matches link different model names (for example a TTS fine-tune that reuses a base model's tokenizer weights), which confirms that names cannot establish or rule out equivalence. Small files (`.gitattributes`, licenses, tokenizers) are shared across unrelated repositories and must be excluded when inferring "same artifact" [Verified].

## 5. Alternative protocols

| Option | What it would replace | Verdict |
|---|---|---|
| Signed NDJSON snapshots over HTTP/torrent/IPFS only | Nostr entirely | Simplest possible, but one-way: no merge of independent writers, no push, every node re-downloads. Keep as a recovery channel [Assumption] |
| Git repositories (one file per record) | Replication | Union merge works, signatures via SSH/GPG, many mirrors. In practice centralizes on a forge and pull-request review; no live propagation. Good snapshot channel [Assumption] |
| BitTorrent BEP 46 (mutable items in DHT, BEP 44) | Snapshot discovery | Lets a key publish "latest snapshot infohash" without a server. Single writer per key, about 1 KB items, needs DHT client libraries. Useful optional channel later [Source: BEP 44/46] |
| IPFS + OrbitDB / IPNS | Replication | Heavy runtime (libp2p, IPFS node), JS-centric, pinning still required. Contradicts the lightweight goal [Assumption] |
| Hypercore / Autobase | Replication | Strong append-only logs; multi-writer needs Autobase; JavaScript ecosystem only [Assumption] |
| AT Protocol | Everything | Relays and PDS are heavy, and DID PLC is a central directory. Fails the no-central-authority rule [Assumption] |
| ActivityPub | Replication | Identity tied to domains, push only, no reconciliation [Assumption] |
| Iroh docs / Willow | Replication | Modern range-based reconciliation, Rust, younger ecosystems and fewer independent implementations [Assumption] |
| DHT crawlers (Bitmagnet MIT, magnetico AGPL, archived) | Discovery | Find infohashes but provide no provenance or curation; possible future availability signal [Source] |

Nostr's advantages that were demonstrated here: several independent implementations interoperate, events are self-verifying, any node can write, and the needed sync, export and policy tools already exist.

## 6. Storage, search, portability, resources, licensing

- **Storage**: about 2 KB of LMDB per listing (208 MB for 100,500 synthetic listings with 10 tags each) [Verified]. 100k real listings with large file lists will be larger [Assumption].
- **Search**: strfry has none. Khatru plus the bleve eventstore gave working NIP-50 search with no OMI code beyond wiring [Verified], at the cost of a 163 MB binary because bleve's wrapper imports lingua-go language detection [Verified]. A SQLite FTS5 projection, or bleve without lingua, should be much smaller [Assumption]. Hash lookups need no search engine: `#i` tag filters work on both relays [Verified].
- **Portability**: `strfry export` produced JSONL in which every event verified independently with `nak verify`; re-import was idempotent [Verified]. `strfry import` bypasses the write-policy plugin [Verified], so restoring from an untrusted snapshot needs a policy filter in front of import.
- **Resources**: idle strfry about 20 MB RSS; 190 MB while serving a 100k-event sync; Khatru about 40 MB [Verified, macOS arm64]. Raspberry Pi targets remain untested.
- **Licensing**: strfry GPL-3.0 (run separately); Khatru, nak, Relayer Unlicense; negentropy and go-nostr MIT; bleve and lingua Apache-2.0; LMDB OpenLDAP Public License [Source]. 6529 data is in an Apache-2.0 repository; OpenFace catalog data has no stated license [Source].

## 7. Discovery, bootstrap, partitions, spam, editorial policy

- **Bootstrap**: a clean node with only one surviving peer's URL obtained the full admitted set and contributed back [Verified]. A snapshot plus any peer also worked [Verified].
- **Partitions**: same-second events, a 2015 timestamp, and a withdrawal arriving before its target all converged after reconnection [Verified], once strfry's age limit was raised.
- **Peer discovery**: no OMI-specific mechanism is needed yet. Manual peers for the pilot; later, reuse NIP-66 kind 30166 relay discovery events (they carry supported NIPs and `t` topics) as untrusted peer hints, and NIP-11 documents for self-description [Source]. NIP-65 is about users' relays, not peers [Source].
- **Spam resistance** options that already exist: per-node policy plugins and Khatru rate-limit policies [Verified/Source], NIP-13 proof of work [Source], author allowlists via filters [Assumption], NIP-42 auth for submissions [Source]. Strict nodes reduce wasted traffic by syncing with author filters [Assumption].
- **Editorial independence**: a node that blocked an author by local policy did not receive that author's event, and the event stayed on the other nodes after repeated syncs [Verified]. No remote deletion path exists once NIP-09 is refused.

## 8. Provenance, attestations, permissions, BitTorrent versions

- Event signatures prove who made a statement, not that it is true [Verified: imported records are signed by the importer, not the publisher].
- **Publisher confirmation** can reuse NIP-05 (a domain's `/.well-known/nostr.json` maps names to keys) and NIP-39 external identity claims, instead of a new mechanism [Source; not tested].
- **Attestations** fit NIP-32 labels: namespace `org.openmodelindex`, label = claim (`origin_match`, `redistribution_permission`, ...), `e` tag = target, extra tags for result, method and observation time [Verified storage and replication].
- **Redistribution permission**: 6529 already separates permissive and conditional licenses with machine-readable condition bits [Source]; OpenFace uses Hugging Face license strings (`mit`, `cc-by-sa-4.0`) that need normalizing to SPDX [Verified in catalog]. Neither establishes permission by itself; OMI should keep license claims separate from verification labels, as SCHEMA.md already says.
- **BitTorrent v1/v2**: hybrid torrents satisfy NIP-35 `x` and keep v2 benefits; v2 per-file `pieces root` gives a file identity inside a torrent [Source: BEP 52]. OpenFace publishes both hashes for every record [Verified].

## Recommendations

1. Keep Nostr and NIP-77. Treat strfry as the reference relay for the pilot and Khatru as the second, independent implementation for interoperability.
2. Replace the JSON-in-content listing with a NIP-35 kind 2003 tag profile; use a separate coordinated kind only for non-torrent artifacts.
3. Replace custom attestation and withdrawal types with NIP-32 labels.
4. Publish an "OMI operator profile": required relay settings (no age cutoff, NIP-09 and NIP-40 refused, complete-or-error sync, size limits) and a conformance test (CLAUDE-TESTS.md L1 to L5).
5. Use raw-file SHA-256 as the only cross-transport identity; carry it as `i` tags so any relay can answer "who lists these bytes".
6. Import OpenFace and 6529 metadata as attributed claims signed by the importer, after asking both projects about data terms.
7. Defer any original server code until the pilot shows a need; see CLAUDE-PROPOSAL.md.

## Sources

Nostr: [NIP-01](https://github.com/nostr-protocol/nips/blob/master/01.md), [NIP-05](https://github.com/nostr-protocol/nips/blob/master/05.md), [NIP-09](https://github.com/nostr-protocol/nips/blob/master/09.md), [NIP-11](https://github.com/nostr-protocol/nips/blob/master/11.md), [NIP-13](https://github.com/nostr-protocol/nips/blob/master/13.md), [NIP-32](https://github.com/nostr-protocol/nips/blob/master/32.md), [NIP-35](https://github.com/nostr-protocol/nips/blob/master/35.md), [NIP-39](https://github.com/nostr-protocol/nips/blob/master/39.md), [NIP-40](https://github.com/nostr-protocol/nips/blob/master/40.md), [NIP-42](https://github.com/nostr-protocol/nips/blob/master/42.md), [NIP-50](https://github.com/nostr-protocol/nips/blob/master/50.md), [NIP-65](https://github.com/nostr-protocol/nips/blob/master/65.md), [NIP-66](https://github.com/nostr-protocol/nips/blob/master/66.md), [NIP-70](https://github.com/nostr-protocol/nips/blob/master/70.md), [NIP-77](https://github.com/nostr-protocol/nips/blob/master/77.md), [NIP-94](https://github.com/nostr-protocol/nips/blob/master/94.md), [kinds registry](https://github.com/nostr-protocol/registry-of-kinds).
Software: [strfry](https://github.com/hoytech/strfry) (docs/negentropy.md, docs/plugins.md, docs/router.md, strfry.conf), [negentropy](https://github.com/hoytech/negentropy), [fiatjaf.com/nostr](https://pkg.go.dev/fiatjaf.com/nostr) (khatru, nip77, eventstore/lmdb, eventstore/bleve), [Relayer](https://github.com/fiatjaf/relayer), [nak](https://github.com/fiatjaf/nak), [dtan](https://github.com/v0l/dtan) (src/nostr-torrent.ts), [Lighthouse](https://github.com/jblemee/lighthouse) (docs/federation.md, docs/curation.md), [Bitmagnet](https://github.com/bitmagnet-io/bitmagnet), [magnetico](https://github.com/boramalper/magnetico).
Archives: [OpenFace](https://github.com/openface-ai/openface) (spec/CANONICAL_PACKING.md, spec/manifest.v1.schema.json, pkg/manifest), [OpenFace catalog snapshot](https://openface.co/api/v1/snapshot/catalog.jsonl), [6529-ai](https://github.com/6529-Collections/6529-ai) (docs/models.md, pins/README.md, pins/registry/, crates/ai-models/src/registry/canonical.rs), [6529 pinned models page](https://6529.io/ai/models/pinned).
BitTorrent: [BEP 3](https://www.bittorrent.org/beps/bep_0003.html), [BEP 9](https://www.bittorrent.org/beps/bep_0009.html), [BEP 19](https://www.bittorrent.org/beps/bep_0019.html), [BEP 44](https://www.bittorrent.org/beps/bep_0044.html), [BEP 46](https://www.bittorrent.org/beps/bep_0046.html), [BEP 52](https://www.bittorrent.org/beps/bep_0052.html). IPFS: [lifecycle](https://docs.ipfs.tech/concepts/lifecycle/), [addressing](https://docs.ipfs.tech/how-to/address-ipfs-on-web/). JSON canonicalization: [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785).
