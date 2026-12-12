# OMI roadmap — pilot draft 0.2

## 0. Architecture research — completed locally

See research/REUSE-ASSESSMENT.md, research/IPFS-AND-6529.md and the CLAUDE reports. Existing software passed 27 local survival checks. Adopt Nostr NIP-01/77, NIP-35 where compatible, NIP-32, strfry/LMDB and transport-neutral package metadata. SCHEMA.md and OPERATOR-PROFILE.md are the revised implementation target, not yet validated. Preserve research and results.

## 1. Next deliverable: installable private pilot

Reuse experimental scripts and upstream tools. Keep implementation separate from research.

- Pinned strfry build/install and minimal configuration; document upstream license and source obligations.
- Strict OMI 0.2 validation and independent admission policy, using existing parsers/signature tools.
- CLI for initialization, start/stop/status, peers, synchronization, signed fixture publication, local search and snapshot export/import. Wrap existing commands rather than reinventing them.
- Recurring bidirectional sync with timeouts, bounded concurrency, backoff, jitter and partial-transfer diagnostics.
- Verified, policy-filtered snapshots and offline restore; derived search is not authoritative.
- Valid/invalid signed fixtures for both listing kinds and NIP-32 labels.
- Reproducible Linux installation and optional container. No model weights, GPU, paid services, required accounts or public submissions.

Test the actual packaged node. Use isolated temporary paths and safe cleanup. Work in small commits.

## 2. Conformance and survival — release gate

Use separate data/config/key directories for A/B/C with topology A–B–C. Verify exact ID-set convergence, partition/reconnect, old and same-second events, out-of-order corrections/labels, malformed IDs/signatures and locators, expiration and NIP-09 rejection, size limits, independent policies and idempotence. Destroy A; B/C continue. D joins knowing only C, recovers the index and contributes back. E restores a validated snapshot offline and reconciles later events. Test import policy bypass, corrupted snapshots, unsafe URLs, complete-set-or-error reconciliation, scheduler recovery, IPFS-only/v2-only listings, shared weights versus complete package equality and conflicting labels.

Run locally first, then on separately administered Linux hosts over TLS. Measure 10k/100k records and ARM64/Pi-class resources when available. Report exact versions, commands, outcomes and untested cases. Test independent implementation interoperability; Khatru is not certified until silent truncation is resolved. A new relay implementation is unnecessary for the private pilot.

## 3. Interoperability and metadata imports

Resolve provisional kind 7864 and identifier conventions with upstream maintainers before public interoperability. Test NIP-35 client compatibility and pure-v2 behavior. Do not publish provisional events to unrelated relays. Confirm OpenFace/6529 data terms before bulk import. Prototype a small permitted metadata import with pinned provenance, license evidence and complete versus partial manifests. Never infer package equivalence from shared weights. No weight downloads or duplicate swarms.

## 4. Public discovery and deployment

After applicable gates: minimal read-only search UI, magnet/IPFS links, source/version/format/license evidence and separate verification indicators. No compulsory accounts or analytics. Publish installation docs, release checksums, optional peer addresses and snapshots. Review public listing policy, security, legal obligations and submission controls. Documentation at openmodelindex.org; independently branded node at piraitebay.com. Neither is required. Public deployment and spending require operator coordination.

## 5. Later, only if justified

Optional NIP-66 peer hints, verification/availability agents, IPFS/torrent snapshot distribution, live router and a single-binary alternative. No blockchain, token, obligatory registry or new protocol without demonstrated need.

## Working practice

One repository, small commits, documented decisions and tests. Preserve experimental results. Make specification changes explicit. Success is independent recoverable nodes, not traffic to the founding node.
