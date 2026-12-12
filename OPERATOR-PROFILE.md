# OMI operator profile — pilot draft 0.2

This is implementation-independent. The reference package uses unmodified strfry, pinned at the tested commit e96f967323b5a8ce375e0f3417d17722d8e15402 until an explicitly tested upgrade. Do not advertise compatibility until the conformance suite passes.

| Requirement | Reference implementation approach |
|---|---|
| Retain valid historical events | Override strfry's default three-year age rejection; test 2015 and older fixtures. Document effective limits; no routine age-based expiry. |
| Bounded future skew | 900 seconds initially; report rejection. |
| Persistent regular events only | Accept the SCHEMA.md kinds and marker; reject kind 5, expiration tags, unrelated and ephemeral events. |
| Complete reconciliation | Serve the entire matching set or fail explicitly. Test over query limits, with same-second timestamps, and with more than 100k events. |
| Safe ingestion | Apply signature, schema and local-policy checks to every path. Native strfry import bypasses its policy plugin; never directly import untrusted files. |
| Bounded resource use | Configure event and connection limits, sync timeout/concurrency, backoff/jitter, disk monitoring and snapshot size/decompression limits. |
| Independent policies | Local author allow/blocklists and listing decisions; no remote deletion or mandatory trust authority. |
| Safe network configuration | Explicit peers; WSS/TLS for external peers; loopback by default; no automatic untrusted URL fetching. |
| Portable state | Export original JSONL events with manifest; restore offline and reconcile; no private keys or logs in exports. |
| Privacy | No required search identity, analytics or third-party assets. Minimize logs and protect secrets. Clarification: relay logs that record client IP addresses need a documented, enforced retention period (reference node: `[logs] retention_days`, default 7, 0 disables the relay log). |

## Packaging

Start with the smallest practical reproducible package: strfry + its configuration, OMI validator/policy, sync scheduler, CLI and snapshot tools. Use upstream binaries or reproducible pinned builds; preserve upstream licensing and source obligations (strfry GPL-3.0, OMI MIT). Prefer existing tools and OS scheduling over new services. Docker is optional, not a requirement. Use separate directories for data/configuration, secure permissions and documented upgrade/backup procedures. No default shared signing keys. Do not publish test private keys as production credentials.

## Conformance gates

Run automated tests against each supported implementation, including all ingestion paths, malformed and oversized inputs, old and same-second events, NIP-09 and NIP-40 behavior, import policy bypass, full-set reconciliation versus truncation, policy divergence, missing/rejected event handling, partition recovery, independent-host survival and offline restore. Compare complete event ID sets, not counts or successful exit codes alone. Verify that test harnesses cannot silently truncate or delete arbitrary operator data; use isolated temporary directories and refuse unsafe cleanup paths. Tests must exercise actual scheduler and installation package, not only manual relay commands.

Khatru's observed silent truncation is a blocker for certifying that implementation. Raising its query limit alone is not a proof of completeness; require a complete-set guarantee or explicit failure and retest. Existing research establishes local feasibility, not conformance with this draft.

## Public operation

Before public launch: review licenses/data terms, public listing and reporting policy, legal obligations, spam/resource controls, parser and output safety, TLS and recovery. Public search is read-only; submission is separately controlled. Operators may decide what they accept, retain and expose. The index does not guarantee availability, model safety or publisher authenticity. No model files are hosted or downloaded by default.
