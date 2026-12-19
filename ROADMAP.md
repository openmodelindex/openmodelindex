# OMI roadmap: draft 0.2

## 0. Architecture research (completed locally)

See research/REUSE-ASSESSMENT.md, research/IPFS-AND-6529.md and the research reports. Existing software passed 27 local survival checks. The reference node now implements Nostr NIP-01/77, NIP-35 where compatible, NIP-32, strfry/LMDB and transport-neutral package metadata. SCHEMA.md and OPERATOR-PROFILE.md are implemented and covered by the conformance tests described below. Preserve the historical research and results.

## 1. Installable node (done: v0.2.0, public)

**Status 2026-12-12: complete.** `node/` holds the package (installer, `omi` CLI, policy plugin,
snapshots, fixtures, systemd units). Hardened in the sprint: bounded memory, locks, disk-full
handling, log retention, TLS certificate checks before sync. See node/PILOT-NOTES.md.

Reuse experimental scripts and upstream tools. Keep implementation separate from research.

- Pinned strfry build/install and minimal configuration; document upstream license and source obligations.
- Strict OMI 0.2 validation and independent admission policy, using existing parsers/signature tools.
- CLI for initialization, start/stop/status, peers, synchronization, signed fixture publication, local search and snapshot export/import. Wrap existing commands rather than reinventing them.
- Recurring bidirectional sync with timeouts, bounded concurrency, backoff, jitter and partial-transfer diagnostics.
- Verified, policy-filtered snapshots and offline restore; derived search is not authoritative.
- Valid/invalid signed fixtures for both listing kinds and NIP-32 labels.
- Reproducible Linux installation and optional container. No model weights, GPU, paid services, required accounts or public submissions.

Test the actual packaged node. Use isolated temporary paths and safe cleanup. Work in small commits.

## 2. Conformance and survival (release gate)

**Status 2026-12-12: passing locally and in Linux CI; multi-host part open.** The conformance suite
(70 checks), the end-to-end integration test (30) and the three-host TLS topology test (43) pass on
macOS. GitHub Actions runs install, conformance, 10k/100k scale, systemd and constrained-memory tests on
Linux amd64 and arm64 (see node/TESTING.md for runs). Since 2026-12-13 CI also copies the whole
index from piraitebay.com to a separate host and restores it offline (public relay replication
workflow). Open: records flowing back from a separately administered internet host, a real
Raspberry Pi, interoperability with a second relay implementation (khatru still truncates;
see standards/STATUS.md).

Use separate data/config/key directories for A/B/C with topology A–B–C. Verify exact ID-set convergence, partition/reconnect, old and same-second events, out-of-order corrections/labels, malformed IDs/signatures and locators, expiration and NIP-09 rejection, size limits, independent policies and idempotence. Destroy A; B/C continue. D joins knowing only C, recovers the index and contributes back. E restores a validated snapshot offline and reconciles later events. Test import policy bypass, corrupted snapshots, unsafe URLs, complete-set-or-error reconciliation, scheduler recovery, IPFS-only/v2-only listings, shared weights versus complete package equality and conflicting labels.

Run locally first, then on separately administered Linux hosts over TLS. Measure 10k/100k records and ARM64/Pi-class resources when available. Report exact versions, commands, outcomes and untested cases. Test independent implementation interoperability; Khatru is not certified until silent truncation is resolved. A new relay implementation is unnecessary for this release.

## 3. Interoperability and metadata imports

**Status 2026-12-13: scheduled import done; upstream coordination open.** standards/ holds
the findings and unsubmitted drafts (kind 7864 registration, NIP-35 and NIP-73 amendments, khatru
issue). Kind 7864 is unclaimed; registering it blocks public interoperability. node/importers
converts OpenFace and 6529 AI metadata; catalog/initial has 27 permissive listings, catalog/review 6
conditional ones. `omi ingest` imports 6529 and OpenFace on a schedule under objective admission
rules with no routine human step (catalog/ADMISSION.md); the OpenFace terms were resolved on
2026-12-13. The owner changed this on 2026-12-19: public Pirate Face and NostrFace metadata are enabled, alongside Bit Face and direct Hugging Face variants.

Remaining: resolve provisional kind 7864 and identifier conventions with upstream maintainers, and test broader NIP-35 client compatibility and pure-v2 interoperability. Do not publish provisional events to unrelated relays. OpenFace/6529 source terms and scheduled metadata import are implemented; The 2026-12-19 public-metadata policy removes the old Pirate Face/NostrFace permission holds. Keep pinned provenance and complete versus partial manifests distinct. Never infer package equivalence from shared weights. No weight downloads or duplicate swarms.

## 4. Public discovery and deployment

**Status updated 2026-12-14: first public node running; independent production replicas unverified.** Release v0.2.7 is public. piraitebay.com is
the first public node; openmodelindex.org hosts the documentation. The read-only search interface
(`omi serve`, optional pirAItebay brand) and the deployment kit (DEPLOYMENT.md, deploy/) exist.
Listing policy is a proposal awaiting a decision (docs/listing-policy.md); kind 7864 is still
provisional.

Implemented: read-only search, magnet/IPFS/HTTPS links, package details, installation docs, release checksums and snapshots. No compulsory search accounts or analytics. Remaining: review the broader public listing policy, security, legal obligations and submission controls, and verify independently administered production replication. Documentation at openmodelindex.org; independently branded node at piraitebay.com. Neither domain is mandatory infrastructure. Public deployment and spending require operator coordination.

## 5. Later, only if justified

Optional NIP-66 peer hints, verification/availability agents, IPFS/torrent snapshot distribution, live router and a single-binary alternative. No blockchain, token, obligatory registry or new protocol without demonstrated need.

## Working practice

One repository, small commits, documented decisions and tests. Preserve experimental results. Make specification changes explicit. Success is independent recoverable nodes, not traffic to the founding node.
