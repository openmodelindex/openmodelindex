# OMI event profile: pilot draft 0.2

Status: selected for isolated implementation and conformance testing, not a public stable schema. Existing experiments used earlier markers/tag forms and need updated fixtures. All fields are untrusted signed claims.

## 1. Envelope and kinds

Use NIP-01 event envelope, ID and signature unchanged. Store the exact original tags and content. Event ID identifies a statement, not a model, file, package or publisher. Pubkey identifies its author, not necessarily the upstream publisher.

All pilot events MUST carry exactly one ["t","omi-v0.2"] marker (additional category t tags are allowed on listings). Use this exact new marker to separate the revised profile from old experiments. No migration of signed records by rewriting; authors can issue new signed statements.

- Kind 2003: NIP-35 compatible listing with exactly one valid v1 infohash (v1-only or hybrid). Preserve NIP-35 title/x/file structure.
- Kind 7864: provisional regular listing for packages without a v1 locator, including IPFS-only, v2-only and HTTPS-only. This number is experimental, not registered or reserved for OMI. Check the current kind registry and coordinate before any public interoperability. Do not publish it to unrelated relays.
- Kind 1985: NIP-32 label for attestation or author withdrawal, namespace org.openmodelindex.

Both listing kinds share one semantic schema and the same local search treatment. Only wire compatibility determines the kind. Do not invent a v1 infohash to satisfy NIP-35. Comments and other Nostr event types are outside the initial profile. Do not accept an expiration tag.

## 2. Listing tags

Content is a plain-text description, possibly empty. Tag values are strings. Exactly one of each required singleton; reject ambiguous duplicate singleton values. Unknown tags may be retained without interpretation subject to limits. Required tags in addition to the profile marker:

| Tag | Meaning |
|---|---|
| ["title", name] | Model/package title |
| ["publisher", name] | Claimed upstream publisher |
| ["r", source_url] | HTTPS upstream release/repository URL |
| ["revision", revision] | Specific upstream revision, version or immutable release identifier |
| ["license", expression] | SPDX expression when available, otherwise LicenseRef with evidence |
| ["license_url", url] | HTTPS upstream license or redistribution evidence |
| ["format", format] | e.g. safetensors, gguf, mixed, other |
| ["size", bytes] | Positive decimal integer, total package payload bytes |
| distribution locator(s) | At least one validated package locator, see section 3 |

Optional singleton tags: ["quantization", value], ["architecture", value], ["params", count], ["manifest", sha256, uri], ["files_complete", "true" or "false"], ["published", unix_seconds, basis], ["e", event_id, "", "supersedes"]. Optional repeated tags: ["base_model", upstream_reference], ["t", category], ["i", "tcat:ai,model,..."], file and hash tags below. Category t tags are not required. License is a claim; local public-node policy decides whether evidence is sufficient to list. Never infer redistribution permission from presence of a license string.

Published date (clarification, optional): ["published", unix_seconds, basis] is the date the upstream publisher first published the model or package, as documented by the upstream source, in unix seconds (UTC). basis is short plain text naming where the date comes from, for example "huggingface:createdAt". It is never the time of import, mirroring, rediscovery or signing; created_at is the signing time and is never a publication date. Omit the tag when the upstream source documents no date. Signing tools reject a malformed value; readers treat an absent, repeated or malformed value, or one later than the event's created_at or the current time by more than the timestamp skew (section 6), as unknown, and the listing stays valid. Listings without the tag remain valid. Readers may treat the earliest known date among listings of the same upstream model as the model's date, so a later copy of an old model is not new.

Integers are canonical nonnegative decimal strings, within JSON safe integer range (size and params positive; zero allowed for individual files). Hashes are lowercase hexadecimal where specified. Validate URLs with a real parser; no credentials or dangerous schemes. Render all fields as text unless safely constructed links.

## 3. Distribution locators

A listing describes one concrete downloadable package and one or more claimed alternative locators for that same package. Multiple archives can make independent statements about the same bytes. Differing packages MUST be separate listings, even if derived from the same model. Prefer existing swarms and content IDs. No mandatory tracker, gateway or upstream platform.

| Tag | Meaning |
|---|---|
| ["x", v1hex] | NIP-35 v1 infohash, exactly 40 lowercase hex; required only for kind 2003; forbidden on kind 7864 |
| ["i", "btmh:1220..."] | v2 SHA-256 multihash (1220 followed by 64 lowercase hex); at most one. The value after `btmh:` is exactly the `xt=urn:btmh:` value of a BEP 9 magnet (clarification) |
| ["i", "ipfs:<CID>"] | Package-level IPFS CID, directory or single-file package; use a real CID parser and normalize to CIDv1 base32 on publication. Written `ipfs:` without `//`; `ipfs://` is the link form, not the tag form (clarification) |
| ["download", HTTPS_URL] | Optional direct package download, no required central URL; not the same as upstream source URL |

Repeat IPFS or direct locators only if the author claims they identify the same package. A direct URL is mutable and not content-addressed. Optional locator-specific metadata (e.g. IPFS CID profile) may be preserved in a linked manifest; a file CID or manifest CID is NOT automatically a package locator. External identifier prefixes are provisional extensions to the existing i-tag convention; check NIP-35/NIP-73 interoperability before stable release.

Construct magnet URIs using validated hashes: xt=urn:btih:<v1hex> and/or xt=urn:btmh:<multihash>. Hybrid association is a claim until confirmed by torrent metadata. Optional tracker tags may be retained for NIP-35 compatibility but are not automatically contacted or incorporated into displayed links by default. Clarification (pilot notes 6): publishing tools convert CIDv0 to CIDv1 base32 before signing; relays and validators accept only canonical lowercase CIDv1 base32 (minimal varints, canonical base32, a non-empty digest, 32 bytes for sha2-256) and reject anything else rather than rewriting signed events. Construct ipfs:// links from parsed CIDs; optional gateway is an operator/user choice. Never fetch submitted URLs, torrents or model files automatically.

## 4. Package files and matching

A model release is a conceptual upstream revision. A package is a concrete file set (including format, quantization, configs and tokenizers). A locator is a claim about where a package may be obtained. A record is a signed assertion. These are not interchangeable.

Use NIP-35-compatible ["file", path, bytes] entries, optionally extended to ["file", path, bytes, sha256] or ["file", path, bytes, sha256, role]. Raw SHA-256 is the digest of exact file bytes, not an IPFS CID or torrent pieces root. Role examples: weights, tokenizer, config, license, other. Role is a claim; file extension and size alone cannot establish role. Reject duplicate or unsafe paths (absolute, traversal, backslash, control characters). Optional ["i","sha256:<64 lowercase hex>"] indexes a declared weight-file digest. When corresponding file entries are inline the digest must match a declared weight file. If only an external manifest is supplied, digest tags are unverified hints until checked against it. Do not require every digest to be indexed.

A complete inline manifest requires ["files_complete","true"], a digest and size for every file, and the sum of sizes equal to package size. Default is incomplete. A partial or absent file list is valid and MUST NOT be treated as a complete package identity. Large manifests should use ["manifest", sha256, uri] instead of exceeding event limits.

For new OMI manifests use UTF-8 RFC 8785 canonical JSON with format "omi-manifest-0.2" and files array of objects {path, size_bytes, sha256, optional role}. Manifest files describe a complete package; validate uniqueness, sum, and all digests. Existing external manifests may be referenced by exact byte digest (including native 6529 manifest format); an importer MUST recognize/validate the format before using it for comparison. URI is HTTPS or ipfs:// with parsed CID. No mandatory retrieval: external manifests may be obtained separately by operator tools with explicit opt-in, limits and network controls. Do not load arbitrary remote manifests on public search requests.

Three distinct presentation states:
1. Related package: shared declared weight digest(s) or same upstream release. Show separate listings, not alternative downloads.
2. Matching declared package: two complete manifests have identical normalized path, byte size and raw digest tuples, independent of ordering. This is still a match of claims, not verified bytes.
3. Verified equivalent package: an independent trusted-by-operator verifier attests to complete package equivalence with method/evidence (or operator independently performs the check). Only then label different locators verified interchangeable. Preserve provenance of each assertion.

Do not group transitively on shared files. Identical weight sets with different ancillary files are separate packages. No new global artifact hash or trust root is needed; package comparison is a derived local operation. A shared file is useful discovery evidence without implying package equivalence.

## 5. NIP-32 labels

Kind 1985 has required ["L","org.openmodelindex"], ["l", claim, "org.openmodelindex"], ["e", target_event_id] (optional NIP-32 relay hint), and profile marker. Exactly one namespace and claim. Required ["result", "confirmed"|"rejected"|"unknown"], ["observed_at", unix_seconds_decimal], ["method", plain_text]. Content contains explanation/reason; optional ["evidence", uri, sha256] (digest may be omitted when evidence is an ordinary reference). Evidence need not be fetched automatically. One listing target per claim, except package_equivalence has exactly two distinct listing targets. Allow out-of-order references; resolve only when targets arrive.

Claims: origin_match, publisher_confirmation, redistribution_permission, locator_availability, security_warning, package_equivalence, withdrawn. For locator_availability require ["locator", canonical_locator] identifying the specific locator under test (magnet exact topic as urn:btih:... or urn:btmh:..., ipfs://CID or HTTPS URL). Observation time and method are necessary; availability changes. Package_equivalence refers to complete packages, not just weights; method/evidence must describe the scope. Publisher confirmation requires independent binding of key to publisher; a self-assertion is insufficient. Origin match requires actual exact file or complete manifest comparison against a pinned authoritative upstream source. No claim automatically becomes a fact merely because an event is signed.

Withdrawal: claim withdrawn, result confirmed, single target; meaningful only if author pubkey equals the target listing's pubkey. Correction: new listing with supersedes e tag; only same-author targets may be superseded. Clarification (pilot notes 4): admission does not require the target to be present, because labels and corrections can arrive before their targets; author matching for withdrawal and supersession is evaluated when listings are presented. Retain original events where local policy allows. Conflicting labels remain independent; operators choose trust and display policy. No automatic global reputation or remote deletion. Warnings do not make a model definitively safe/unsafe. Note (clarification): withdrawal labels and supersedes links are OMI conventions; generic NIP-35 clients do not read them and will keep showing withdrawn or corrected listings.

## 6. Pilot limits and UI

Default serialized event maximum 64 KiB, max 256 tags, short labels 256 UTF-8 bytes, description 4 KiB, URI 4 KiB; bound JSON nesting, parser resources and per-tag lengths. Reject duplicate JSON object keys, invalid NIP-01 types, unknown profile kinds and malformed required fields. Keep a bounded future timestamp skew (900 seconds initially), accept legitimate historical records. Reject C0 and C1 control characters, DEL and Unicode bidirectional formatting characters (U+200E, U+200F, U+202A to U+202E, U+2066 to U+2069) in all tag values and in content (newline and tab allowed in content), and strings that are not valid Unicode (unpaired surrogates) (clarification, pilot notes 5). Limits are local operational policy; publish them in NIP-11 where the relay supports it, otherwise in the NIP-11 description or the operator's documentation (clarification, pilot notes 7). A large package can be listed without full inline file data.

Show independent indicators for author/listing, declared license and evidence, origin/publisher attestations, availability per locator and observation time, warnings, and claimed versus verified package equivalence. No global safe badge. Warn that executable model formats and even data-only files may be dangerous, and peer-to-peer downloads expose network identifiers. No accounts required for search.

## 7. Before stable release

Resolve kind allocation and extension prefixes with upstream maintainers, freeze tag grammar and publish valid/invalid signed fixtures, verify NIP-35 clients against extra tags, test complete/partial manifest matching, and exercise both IPFS and v2-only listing paths. Profile changes must not mutate old signed events. This draft does not claim upstream registration or conformance certification.
