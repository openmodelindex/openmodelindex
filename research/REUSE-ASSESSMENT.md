# Reuse-first research — initial findings (2026-12-11)

Status: documentation/source reconnaissance, not executed interoperability or performance tests. This note supplements the design drafts; it does not silently replace them.

## Most important discovery: NIP-35

[NIP-35](https://github.com/nostr-protocol/nips/blob/master/35.md) already describes decentralized torrent indexes on Nostr. Regular kind 2003 contains torrent title, v1 infohash (x tag), file paths/sizes, optional trackers and category/external references. The torrent payload stays outside Nostr. Existing clients include [dtan](https://github.com/v0l/dtan); [Lighthouse](https://github.com/jblemee/lighthouse) is another self-hosted indexer worth inspecting.

This is a closer fit than NIP-94 (single-file metadata). Investigate an OMI profile of NIP-35 for v1/hybrid torrents, with model-specific metadata and attestations as compatible extensions or linked records. Do not mislabel a v2 hash as the NIP-35 x tag; pure v2 needs an explicit interoperable extension or separate kind. Preserve existing hashes and do not regenerate torrents merely for indexing. Avoid duplicating the listing if a single compatible representation suffices. Check whether existing clients safely ignore extra tags and display the intended content. The provisional kind 7864 in SCHEMA.md is not yet approved or registered; reconsider it before public deployment. Use the [kind registry](https://github.com/nostr-protocol/registry-of-kinds). NIP-78 is not an obvious public index alternative because its current spec calls for owner-only access.

## Candidate components

| Component | Documented capabilities | Tradeoffs |
|---|---|---|
| [strfry](https://github.com/hoytech/strfry) | Standalone C++ relay, embedded LMDB, NIP-77 sync in both directions, router for live propagation, JSONL import/export, write-policy plugin | GPL-3.0; run separately rather than incorporating code into MIT implementation; check ARM64 build and memory |
| [Khatru](https://pkg.go.dev/fiatjaf.com/nostr/khatru) | Embeddable Go relay with validation hooks, optional Negentropy and session limits | Current module differs from archived legacy GitHub package; verify pinned versions, storage adapters, deletion policy and query completeness |
| [Relayer](https://github.com/fiatjaf/relayer) | Go relay framework, built-in NIP-77 and reference binary; Unlicense | Review policy hooks, NIP-09 behavior, storage interfaces, release maturity |
| [nak](https://github.com/fiatjaf/nak) | CLI for signed events, relay queries and synchronization | Verify current commands and flags; suitable for fixtures and experiments, not necessarily bundled runtime |
| [NIP-77](https://github.com/nostr-protocol/nips/blob/master/77.md) | Standard set reconciliation, followed by normal Nostr event exchange | Does not discover peers or settle admission conflicts; bound resource use |
| [NIP-94](https://github.com/nostr-protocol/nips/blob/master/94.md) | Standard file metadata vocabulary | Not a full multi-file model release or provenance schema |
| [OpenFace](https://github.com/openface-ai/openface) | Model archive and torrent metadata source to evaluate for import | Verify upstream schema, manifest signatures, license and API locally; no mandatory dependency |

Additional source: [Nostr developer guide: relay synchronization](https://nostrcg.github.io/devguide/relays/sync-tools/). The maintained Go module is [fiatjaf.com/nostr](https://pkg.go.dev/fiatjaf.com/nostr); check current source rather than automatically choosing legacy github.com/nbd-wtf/go-nostr or github.com/fiatjaf/khatru.

## Recommended sequence

1. Prototype with unmodified strfry on loopback, separate databases/configs for A/B/C/D, and synthetic signed events. Start with documented sync --dir both and a narrow OMI filter. Use a separate test key per author. Measure complete ID sets using export/scan, not counts alone.
2. Exercise ROADMAP.md survival test, reconnection, old/same-second events, independent policy rejection, snapshots, malicious data and bounded retries. Ensure no propagation to unrelated relays. Explicitly test NIP-09 deletion/expiration interactions: ordinary relay defaults must not silently undermine OMI append-only corrections.
3. Try one NIP-35 listing with an existing client; evaluate model fields and hybrid/v2 handling. Compare a custom-kind profile against NIP-35 plus minimal extensions and linked attestations. Record actual client behavior.
4. Evaluate an independent Go relay for interoperability with strfry, then decide whether one binary or a small existing-relay-plus-index package is simpler in practice. LMDB is acceptable for the event store; use SQLite FTS5 only if useful as a derived search projection, not a second authoritative store.
5. Compare a non-Nostr baseline (e.g. signed append-only feeds plus standard reconciliation) only if it demonstrably reduces deployment, maintenance or interoperability burden. Avoid bespoke consensus, cryptography and networking.
6. Inspect OpenFace manifests/catalog and import one permitted existing release without downloading weights or minting a duplicate swarm. Document pinned revision, original provenance and redistribution evidence. An archive witness is not automatically a publisher attestation.

## Proposed minimal OMI-specific code

Model metadata validation and normalization, trust/attestation projection, local editorial rules, peer scheduling/configuration if not already supplied by relay tooling, and search UI/CLI. Prefer existing sync, cryptography, event transport, persistence, export and torrent tools. No website or production deployment until the survival test passes.

## Unknowns to resolve with evidence

Exact versions, licenses/transitive obligations, ARM64 install/build size and memory, NIP-77 interoperability and resource limits, event-kind choice, v2-only torrent support, policy rejection behavior, complete export under load, and independent bootstrap. No runtime tests have been executed for this note.
