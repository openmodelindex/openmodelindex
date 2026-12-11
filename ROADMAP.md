# OMI roadmap

Status: design phase. The first deliverable is a working, independently replicable metadata network, not a polished public search engine. No implementation has been deployed.

## 0. Validate the design against existing infrastructure

- Compare existing Nostr relay and client libraries, especially support for persistent regular events, NIP-77, admission policies and export/import. Test existing relays before building one.
- Evaluate NIP-94 and current event-kind registry; coordinate a suitable kind or revise the event profile before public release. Document the exact upstream standards and pinned dependency versions.
- Examine OpenFace, existing model torrent catalogs and open publisher metadata formats for interoperable import without service dependency or duplication of existing swarms.
- Create small signed fixtures (including invalid ones), formalize the JSON schema, test vectors and trust semantics. Use only synthetic or clearly redistributable model metadata in tests.
- Record decisions and rejected alternatives; update the protocol and schema before freezing v1.

## 1. Minimal reference node

Proposed stack: Go for a small CLI and search/replication service, SQLite plus FTS5 for durable local storage and search, mature Nostr and Negentropy libraries or an existing compatible relay, standard HTML for a later UI. If an existing relay provides its own storage, avoid duplicating the event store without a reason; the search index can remain rebuildable. This is a proposal, not a mandated implementation language.

Provide a documented single-process installation if feasible, otherwise the smallest practical bundled deployment. No API keys, Docker requirement, GPU, model files or paid external service. Docker is an optional convenience.

Implement: init/key handling, local signed listing submission, validation and durable idempotent storage, peer add/remove and bidirectional sync, local search by name/publisher/format, export/import, and basic diagnostics. Avoid automatic model download and public submission endpoints initially. Use existing torrent clients for downloads.

## 2. Acceptance test: four-node survival

Create A, B and C with distinct data directories, keys and endpoints. Use manual peer links A–B–C; do not allow hidden dependency on a fourth authority.

1. Publish unique valid listings to each node. Verify all converge to exactly the same event ID set under identical policy.
2. Disconnect C, add records to both sides (including same-second events and an old timestamp), reconnect and verify union without duplicates.
3. Test repeated import, invalid signatures, tampered content, malformed magnet links, oversized records, withdrawal and correction arriving before their target, conflicts between independent authors, and incompatible local admission rules. Verify local filtering does not trigger remote deletion.
4. Stop A permanently, remove its data and its peer address. Continue publishing and synchronizing B and C.
5. Start a clean D with only C's peer URL. Verify D obtains the entire admitted event set from C, publishes a new record that reaches B, and can search locally without A.
6. Export a snapshot, restore E without network access, and verify event IDs/signatures and search results. Reconnect E and recover subsequent records.
7. Repeat across independently administered hosts; verify no required dependency on any OMI domain, GitHub, hosted relay or model platform. Validate NIP-77 with an independently maintained implementation before public release.

Report reproducible commands, test logs, record counts, resource usage and limitations. Failure of the survival test blocks the public launch.

## 3. Security and operational readiness

Measure disk, memory, CPU, sync traffic and startup time at 10k and 100k records, with an aspirational Raspberry Pi-class target (64-bit, 2 GB RAM, no GPU). Benchmark on real hardware before claiming support. Test peer disconnects, malformed inputs, spam, bounded retries, database recovery, snapshots, SSRF protection and output escaping. Establish clear reference-node redistribution policy and reporting/contact process. Document that indexing can carry legal obligations and that model safety cannot be guaranteed. Assess relevant licenses and local legal requirements before opening public submissions.

## 4. Public discovery

Ship a minimal local web search UI with copyable magnet links, model versions, format, size, license evidence, source and distinct verification indicators. No accounts for searching; no mandatory analytics or third-party assets. Make public submissions optional, rate limited and policy controlled. Publish a simple install guide, peer configuration, backups and node migration. Publish release binaries/checksums and source.

Use openmodelindex.org for documentation, and piraitebay.com as an independently branded node. Publish optional bootstrap peers and portable snapshots on multiple independent services; none required. Encourage operators to exchange addresses and run nodes independently.

## 5. Later work (only when justified)

Optional peer discovery, independent verification agents, availability reports with explicit timestamps, imports from existing indexes, external search clients, and community preservation/seeders. Keep model storage outside the full-node requirements. No token, blockchain, central reputation authority or mandatory commercial API.

## Working practice

Keep one repository initially. Small changes, public tests, documented decisions and regular commits. The reference implementation must be replaceable by any compatible implementation. Success is measured by independent nodes and verified interoperability, not traffic to the founding node.
