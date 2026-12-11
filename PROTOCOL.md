# OMI protocol — design draft 0.1

Status: proposed; not yet a stable wire standard. Normative language here describes the intended pilot behavior. Resolve open issues in ROADMAP.md before freezing a public version.

## Existing standards first

- Nostr [NIP-01](https://github.com/nostr-protocol/nips/blob/master/01.md): immutable event envelope, SHA-256 event IDs, BIP-340 Schnorr signatures, WebSocket messages and filters.
- [NIP-77](https://github.com/nostr-protocol/nips/blob/master/77.md): Negentropy set reconciliation.
- [NIP-11](https://github.com/nostr-protocol/nips/blob/master/11.md): relay capability discovery.
- [NIP-94](https://github.com/nostr-protocol/nips/blob/master/94.md): related file metadata vocabulary. Evaluate interoperability for single-file listings; OMI needs release-level, multi-file and attestation semantics, so do not assume NIP-94 is sufficient.
- BitTorrent [BEP 3](https://www.bittorrent.org/beps/bep_0003.html), [BEP 5](https://www.bittorrent.org/beps/bep_0005.html), [BEP 9](https://www.bittorrent.org/beps/bep_0009.html), [BEP 52](https://www.bittorrent.org/beps/bep_0052.html): torrent metadata, DHT, magnets, v2 and hybrid torrents.

Use mature libraries; do not implement cryptography, BitTorrent or Negentropy from scratch. Pin compatible upstream revisions and document them before release.

## Roles and topology

A full node consists of a persistent event store, a Nostr-compatible relay endpoint, a replication client and a derived search index. These can be one process or separate components. A node can initiate outbound sync or accept incoming sync. A read-only mirror may participate without accepting new public submissions.

An operator supplies one or more peer WebSocket URLs. Nodes may join any reachable compatible peer; no hardcoded seed is necessary. Initial pilot peer configuration is manual. Later, optional peer advertisements may be exchanged; they are untrusted hints, not authority. NIP-65 describes user relay preferences rather than a complete peer discovery mechanism. Evaluate reuse before adding any OMI-specific discovery event.

At least one reachable peer or an independently obtained snapshot is required for bootstrap. Network partitions, blocked hosts, lost peer addresses and deliberate filtering may prevent global convergence.

## Event validation and storage

See SCHEMA.md for the proposed OMI event profile. Verify NIP-01 event ID and signature over the original serialized fields, validate schema and size, and apply the operator's admission policy before persisting. Never re-sign remote events. Store originals without modification and deduplicate by event ID. Receiving the same event twice is harmless.

Use regular persistent events, not replaceable or ephemeral events. Corrections, attestations and withdrawals are new signed events. A withdrawal is a statement by its author, not a command to delete data from other nodes. An operator can remove or suppress local records as required; no global delete primitive exists.

Search visibility and willingness to accept/relay are separate policies. Nodes need not preserve material they choose not to store. Do not claim that every node has the same catalog. Two connected nodes with compatible policies should eventually contain the same admitted events.

## Bidirectional synchronization

Use NIP-01 EVENT, REQ, EOSE, OK and CLOSE messages for event transport. A relay's OK acceptance is not proof of availability elsewhere. Use NIP-77 NEG-OPEN/NEG-MSG/NEG-CLOSE to determine missing IDs in both directions, then fetch missing events by ID and push locally held events using NIP-01. Verify all received events independently. Track rejected events per peer and avoid tight retry loops; refresh rejection state after policy changes.

For the first small pilot a complete event exchange is acceptable if the chosen relay exposes complete matching sets without truncation; implement NIP-77 before the public release. Never treat EOSE alone as proof a limited query returned the entire index. No exclusive timestamp cursor: old, delayed and same-second events must converge. Repeat reconciliation periodically with backoff, bounded concurrency and jitter, and after reconnection. New events arriving during a session are recovered in subsequent sessions.

Advertise NIP-77 support via NIP-11 when implemented. Prefer WSS for public peers and normal TLS certificate validation; local test environments may use WS. The signing key identifies an event author, not the relay operator or a legal identity.

## Portable recovery

Export the accepted original event objects as UTF-8 NDJSON (one NIP-01 event per line), without private keys, operator configuration, access logs or derived indexes. An optional separate manifest records export format version, event count, byte length and SHA-256 of the exact uncompressed file. A gzip-compressed copy may be offered. Snapshot publishers may sign a manifest, but importers must independently validate each event and apply local policy. A snapshot digest detects corruption, not completeness or authenticity by itself.

Import is streaming and idempotent. Rebuild search indexes locally. Snapshots can be copied over HTTPS, local files, removable media or independent torrents. No particular snapshot origin is authoritative. A newly restored node can reconcile missing events from any compatible peer. A snapshot contains metadata only, never model weights.

## Operational security

Default public search to read-only access; model submission and signing can use a local CLI or separately enabled endpoint. Allow peer event intake without an account; apply limits by size, connection, rate and local resource budget. No private key is sent to another node. Bound decompression, parsing, database growth, reconciliation sessions and export requests. Do not evaluate submitted code, fetch arbitrary URLs, render raw HTML or automatically download model files. Public deployments require TLS, secure key storage, least privilege, backups, and explicit peer configuration. Guard outbound peer connections against SSRF and private-network access unless the operator explicitly configures a local peer. Treat peer announcements as untrusted.

## Open decisions

Event kind allocation and upstream coordination; minimal relay/library selection; exact OMI discovery extension (if any); policy interoperability; signed snapshot manifests; resource limits and version negotiation. No new global service should be introduced to resolve these questions.
