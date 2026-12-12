# OMI interoperability profile — pilot draft 0.2

Status: selected for implementation, not a stable public wire standard. This supersedes draft 0.1; earlier research fixtures remain experimental. See SCHEMA.md and OPERATOR-PROFILE.md for the pilot record and node requirements. MUST denotes a pilot conformance requirement.

## Reuse existing standards

- Nostr [NIP-01](https://github.com/nostr-protocol/nips/blob/master/01.md): signed persistent events, event IDs, BIP-340 signatures, filters and WebSocket transport.
- [NIP-77](https://github.com/nostr-protocol/nips/blob/master/77.md): Negentropy reconciliation; use existing implementations.
- [NIP-35](https://github.com/nostr-protocol/nips/blob/master/35.md): torrent listings with a v1 infohash. OMI adds a model-specific tag profile.
- [NIP-32](https://github.com/nostr-protocol/nips/blob/master/32.md): signed labels for independent attestations and author withdrawals.
- [NIP-11](https://github.com/nostr-protocol/nips/blob/master/11.md): relay capability documents.
- BitTorrent BEP [3](https://www.bittorrent.org/beps/bep_0003.html), [5](https://www.bittorrent.org/beps/bep_0005.html), [9](https://www.bittorrent.org/beps/bep_0009.html), [52](https://www.bittorrent.org/beps/bep_0052.html); [IPFS CID and addressing standards](https://docs.ipfs.tech/how-to/address-ipfs-on-web/); [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785) for new canonical JSON manifests.

OMI defines metadata and operator behavior, not new cryptography, consensus, networking, storage or file distribution. Pin upstream versions and preserve their licenses. The initial package uses unmodified strfry (LMDB) and existing signing/sync tooling. Other implementations MUST pass the same conformance tests. Khatru is a candidate, not certified.

## Roles and topology

A full node provides durable event storage, a relay endpoint, a means of initiating bidirectional reconciliation with configured peers, and local search (CLI is sufficient for pilot). The components may be separate processes. Read-only mirrors may contribute to replication without accepting public submissions. Search indexes are rebuildable projections; do not introduce a second authoritative database.

Operators supply peer WebSocket URLs. A node can bootstrap from any compatible reachable peer or independently obtained snapshot. No default peer, OMI domain, central registry, account, blockchain or third-party service is mandatory. Peer configuration is manual in this pilot; later evaluate NIP-66 relay advertisements as untrusted optional hints. Never automatically connect to arbitrary advertised URLs. This avoids creating a new discovery protocol prematurely.

A disconnected network cannot discover unknown peers by magic. Retention, independent operators, addresses, and reachable connections are necessary. Partitions or divergent local policies can produce different catalogs.

## Signed event storage and admission

Store original NIP-01 events and deduplicate by event ID. Verify the event ID and signature, structural and OMI schema validity, resource limits and local admission policy on EVERY ingestion path, including sync, local submission and snapshot import. Never re-sign remote events. Do not treat a valid signature as evidence of authenticity of the model.

Use only persistent regular events within the selected profile. Refuse NIP-09 deletion requests and NIP-40 expiration tags at OMI relay admission; there is no protocol-wide erase or expiry. Author withdrawals, corrections and third-party warnings are new events. An operator may remove locally held records or suppress them. Configure rejection policy as needed to prevent automatic re-admission. No node can force another to retain or remove an event.

Relay admission, relay/export disclosure and search presentation are distinct policies. The reference node accepts and serves only its OMI catalog; document any additional restrictions and apply them consistently. Nodes may legitimately differ. Eventual convergence is expected between connected nodes with compatible admission/disclosure policies, not among all nodes globally.

## Bidirectional synchronization

Use NIP-77 to learn event IDs missing on each side and NIP-01 EVENT/REQ to exchange the original signed objects. Both peers can contribute records. Use the same profile filters on both sides; in a dedicated OMI-only database a complete full-database sync is permitted. A successful reconciliation of IDs alone is not proof that event transfer or admission completed.

A relay MUST reconcile the complete matching set or explicitly fail (NEG-ERR or an observable session failure). Silent truncation is nonconformant. A client MUST report partial/incomplete transfer or rejected events distinctly from successful synchronization and retry transient failures with backoff. Do not advance a checkpoint on partial success. If resource limits prevent complete filtered reconciliation, use disjoint, exhaustive supported filters or a validated snapshot, then reconcile; never silently discard old events. Do not rely on timestamp-only pagination for completeness (same-second collisions).

Run periodic bidirectional sync with configurable peer list, bounded time/concurrency, jitter, failure backoff and diagnostics. Use existing strfry sync --dir both initially; test handling of its actual exit statuses and transfer outcomes. Persistent policy disagreement should not trigger tight retry loops. Avoid new custom reconciliation code; add rejected-ID suppression only if measured need and existing tooling cannot address it. New records during sync are caught in subsequent rounds. Optional live router may be added after scheduled sync works.

Clarification (pilot notes 1 and 2): differences caused by events that arrived on either side after a session began are not partial results; implementations may re-run the transfer within the same round before reporting. Report each peer session with one of four outcomes: `complete` (no differences remain), `complete-with-policy-differences` (the only remaining differences are events that one side refused during the session), `partial` (some events were exchanged but unexplained differences or errors remain) and `failed` (no usable session). Only `partial` and `failed` count as failures for backoff. Success needs positive evidence of completion (the reconciliation result and the stored transfer), not only a zero exit status.

Public peer connections use WSS and normal TLS validation. Local isolated testing may use WS. NIP-11 should advertise actual supported NIPs; do not claim conformance solely from a capability document.

## Portable recovery

Export exact original event objects as UTF-8 JSONL/NDJSON (one per line). Include a separate manifest with format version, profile marker, event count, uncompressed byte length and SHA-256 of exact snapshot bytes. Optionally compress with gzip and sign manifest using existing tools. No secrets, logs, local settings or derived search indexes. Snapshots contain metadata only.

Import MUST validate the snapshot integrity (if a manifest is supplied), each event's ID/signature, schema and local policy before insertion. Native bulk import that bypasses admission MUST NOT receive unvalidated input. Use normal verified admission or a verified, policy-filtered offline staging path with equivalent behavior. Report invalid/rejected lines and outcomes; no silent partial restore. Bound input and decompression, allow streaming, and make repeated imports idempotent. Clarification: an event the local store could not write (for example because the disk is full) is a failed import, not a policy rejection. Rebuild search projections locally.

Snapshots may be published independently over HTTPS, BitTorrent, IPFS or removable media. No specific origin is trusted or mandatory. Digest/signature checks do not establish completeness or provenance of every claim. A restored node reconciles later events with any compatible peer.

## Operational requirements and release gates

OPERATOR-PROFILE.md defines mandatory operational constraints. SCHEMA.md defines the draft pilot event kinds and their limitations. Do not send provisional events to unrelated public relays. Public interoperability is gated on resolving kind/identifier allocation, independent-host TLS testing, safe import and full-set reconciliation. Existing upstream NIPs are drafts; pin versions for reproducibility.

Research basis: research/REUSE-ASSESSMENT.md, research/IPFS-AND-6529.md, research/CLAUDE-ASSESSMENT.md, research/CLAUDE-PROPOSAL.md and research/CLAUDE-TESTS.md. Local experiments support the design but do not certify this revised profile or production readiness.
