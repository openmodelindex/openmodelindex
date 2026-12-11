# OMI record schema — design draft 0.1

Status: proposed pilot profile, not a finalized standard. Use [NIP-01](https://github.com/nostr-protocol/nips/blob/master/01.md) for event envelope, ID calculation and BIP-340 signatures; do not invent a separate signature or canonicalization scheme.

## Envelope

Each record is an immutable Nostr event with id, pubkey, created_at, kind, tags, content and sig, as defined by NIP-01. The event id is the record ID. The pubkey is the submitter, not necessarily the original model publisher. Store the original content string exactly.

Use a provisional regular event kind 7864 for isolated pilot deployments, with the exact tag ["t","openmodelindex-v0"] for filtering. This number is not registered or guaranteed free; check the current registry and coordinate allocation before public interoperability. Do not send pilot events to unrelated public relays. Event content is a UTF-8 JSON object containing schema_version (integer 1 for this draft) and type. Supported types: listing, attestation, withdrawal. A listing may also include supersedes (prior listing event ID). Events referencing another event use a NIP-01 e tag with that ID. The content target and e tag must agree. Unknown event types or schema versions are not interpreted as valid current listings. Unknown optional fields in known versions are retained without interpretation.

## Listing content

Required fields (strings unless stated):

| Field | Meaning |
|---|---|
| schema_version | Integer 1 |
| type | listing |
| name | Model or release name |
| publisher | Claimed upstream publisher |
| source_url | HTTPS URL to the original release or repository |
| revision | Specific upstream release identifier, commit or version; use a pinned revision rather than a mutable branch |
| license | SPDX expression where applicable, otherwise LicenseRef identifier |
| license_url | HTTPS link to upstream license or permission evidence |
| magnet | Standard BitTorrent magnet URI, with at least one valid exact topic |
| format | e.g. safetensors, gguf, mixed, other |
| size_bytes | Positive integer, total distributed payload size, within JSON safe integer range |

Optional: description (plain text), parameter_count (positive integer), quantization (string), architecture (string), base_models (array of upstream references), supersedes (event ID), tags (array of plain strings), manifest_sha256 (lowercase 64-hex digest of an external manifest), manifest_url (HTTPS URL to that manifest), files (small inline manifest). A manifest URL and digest are supplied together. No mandatory upstream provider.

The optional files array contains objects with path (relative normalized slash-separated string), size_bytes (nonnegative integer) and sha256 (lowercase 64-hex digest of exact file bytes). Reject absolute paths, traversal, control characters and duplicates. For a complete manifest, file sizes sum to the payload size; do not represent a partial list as complete. For large manifests omit the inline list, use a separately distributed manifest and bind its exact UTF-8 JSON bytes with SHA-256. Its format is an object with files in the same shape. This digest proves integrity of the manifest, not provenance. Store manifest data as metadata only; do not execute or automatically retrieve remote content.

Magnet identifiers follow BEP 9: accept v1 btih (normalize valid hex/base32 to lowercase hex) and v2 btmh (SHA-256 multihash, 1220 followed by 64 hex digits). Hybrid magnets can contain both; treat the claimed relationship as unverified until torrent metadata proves it. Do not make an upstream URL or tracker mandatory. Construct displayed magnet links from validated exact topics and vetted optional parameters; never automatically contact tracker or web-seed URLs supplied by an untrusted record.

An event ID identifies a statement, not the model or swarm. Group listings using verified torrent identities and, separately, upstream publisher/source/revision and format/quantization. Multiple torrents may distribute identical files; never infer equivalence from names alone. Prefer reuse of existing swarms rather than generating duplicate torrents.

## Attestation content

Required: schema_version, type=attestation, target (listing event ID), claim, result, observed_at (Unix seconds integer), evidence (plain text description or evidence reference). Optional: evidence_url, evidence_sha256. Include the target e tag. Claims for pilot: origin_match, publisher_confirmation, redistribution_permission, swarm_availability, security_warning. Results: confirmed, rejected, unknown. The attester must describe the actual method and scope; availability is time-dependent. Publisher confirmation requires independent association of the signing identity with the publisher, not merely a self-assertion. An origin match requires comparing exact files or a complete file manifest to a pinned authoritative upstream release. A valid signature alone is not verification. No global reputation score or mandatory trust root.

## Withdrawal and correction

A withdrawal includes schema_version, type=withdrawal, target, reason (plain text) and e tag. Only the listing author can withdraw their own statement; anyone may issue an independent warning attestation. A correction is a new listing with supersedes and an e tag pointing to the previous event; only the original author can supersede their own listing. Keep both events where local policy permits. Out-of-order references are allowed and resolved when the target arrives. A withdrawal or supersession does not modify another author's records or delete a remote record.

## Search presentation

Display separate indicators for listing existence, origin verification, publisher confirmation, redistribution evidence, observed swarm availability (with date), and warnings. Unknown is not false; unavailable is not permanently lost. No 'safe model' badge. Treat filenames, descriptions and links as untrusted; escape output. Prefer data-only model formats where appropriate, but no file format establishes model safety or provenance. Provide user-visible warnings about executable model formats and BitTorrent peer IP exposure.

## Pilot validation limits (configurable operating policy)

Default maximum serialized event size 64 KiB, content string 48 KiB, short label 256 UTF-8 bytes, description 4 KiB, 64 tags, URL 4 KiB; bound JSON depth, fields and arrays. Enforce strict JSON without duplicate keys and safe integer ranges. Check event timestamp validity under NIP-01 and bound future skew locally; do not reject legitimate historical events solely due to age. Publish local limits and report rejection reasons. Pilot limits may change based on measured requirements. Keep large manifests out of the signed event. Test canonical Nostr ID and signature validation with upstream vectors; publish OMI-specific fixtures before declaring the schema stable.
