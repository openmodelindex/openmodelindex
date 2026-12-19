# Catalog data licensing (findings 2026-12-11, rechecked 2026-12-12 and 2026-12-13)

Current owner decision, 2026-12-19: index public factual metadata by default. Pirate Face,
NostrFace, Bit Face and direct Hugging Face records are eligible with normal identity and
upstream checks. The absence of a metadata reuse license or a robots.txt rule is not a
source-level hold. Actual sign-in/accept-first barriers remain enforced. No upstream grant is
claimed by this decision. Earlier off/review-only conclusions below are historical and are
superseded by this decision; [SOURCE-LEADS.md](SOURCE-LEADS.md) records the new sources.


Status: findings behind catalog/initial and catalog/review (see catalog/README.md), the importer in
node/importers and the optional scheduled ingestion (`omi ingest`).

## 6529 AI
- Data source used: GitHub repository 6529-Collections/6529-ai at commit 83078487ae701445d746e5cdd9f479d600efa459 (pins/registry/index.json, pins/registry/manifests/*.json, pins/ipfs.tsv). The repository is Apache-2.0 (LICENSE and NOTICE at the repository root). Reuse of these files is permitted under Apache-2.0 with attribution and the NOTICE.
- The 6529.io web page (https://6529.io/ai/models/pinned) is covered by the 6529.io Terms of Service (6529 Collection LLC, last updated 2026-11-06), which grant no data license. The importer therefore reads the repository files, not the web page.
- Registry license classes: 269 entries "permissive", 28 "conditional" (conditions bit field defined in docs/specification-numbers.tsv). 24 manifests carry a named license with no SPDX id.

### Recheck on 2026-12-12
- main resolved to commit 5a0306b044325c64c99ede1ef91cc6f9a9cb38ae (committed 2026-12-12T14:55:49Z), read through the GitHub API.
- LICENSE at that commit: the Apache License, Version 2.0 text (terms and conditions, sections 1 to 9, without the appendix), SHA-256 074e6e32c86a4c0ef8b3ed25b721ca23aca83df277cd88106ef7177c354615ff. Unchanged license: Apache-2.0.
- NOTICE at that commit: SHA-256 504582dff4b94c37b8f51274214d29f1bbb0e639e90c68601a1408e94cae054d. Its first paragraph is the notice for the project itself:

  > 6529 AI
  > Copyright 2026 The 6529 AI Authors
  >
  > This product is licensed under the Apache License, Version 2.0 (LICENSE).
  > The license grants no right to use 6529's names, logos or other marks,
  > among them the 6529 glyph in crates/ai-web/static/assets/glyph-6529.svg
  > that the page carries.

  The rest of the NOTICE covers code copied from the 6529 validator, libp2p-noise, fonts, Rust crates and separately licensed programs (llama.cpp, Kubo, gVisor, the Linux guest and others). None of that is in the registry files the importer reads. The NOTICE also says model files are separate works under the licenses the registry records.

### What OMI redistributes, and what Apache-2.0 asks for
- OMI never redistributes 6529's files. It publishes listing records derived from them: names, file paths, sizes, SHA-256 values, IPFS CIDs, license ids and the upstream Hugging Face repository and revision, plus content text written by the importer. Most of these are facts (hashes, sizes, identifiers) that the importer also checks against Hugging Face; the selection and names come from the registry. The same derived records are committed in catalog/initial and catalog/review.
- Whether such records are a "Derivative Work" of the registry under Apache-2.0 is uncertain; we treat them as one to be safe.
- Section 4(a) (a copy of the License) and 4(c) (keep copyright and attribution notices): each 6529 listing names the source and its license in its content ("Metadata: 6529-ai registry at commit ... (Apache-2.0)") and carries `["imported_from", "6529", key, URL]`, where the URL is the manifest file in the 6529-ai repository at the pinned commit, which sits next to the LICENSE and NOTICE at the same commit. The license text is at https://raw.githubusercontent.com/6529-Collections/6529-ai/5a0306b044325c64c99ede1ef91cc6f9a9cb38ae/LICENSE and https://www.apache.org/licenses/LICENSE-2.0.
- Section 4(b) (mark changed files): we distribute no modified copy of any 6529 file. The listings are new records, and their content says they are imported by omi-import-archive and are not a statement by 6529.
- Section 4(d) (NOTICE): it applies only to the notices that "pertain to any part of the Derivative Works", and it is met by a readable copy of them in a NOTICE file, or "within the Source form or documentation, if provided along with the Derivative Works", or in a display the work generates. Only the first paragraph above pertains to the registry data. This file is documentation distributed with catalog/ and with the importer, and quotes that paragraph in full, so section 4(d) is met here. A separate root NOTICE file is not required, and none was added.
- Section 6 (trademarks): the listings use the name "6529" only to say where the record came from, which section 6 allows ("reasonable and customary use in describing the origin of the Work"). No logos or glyphs are copied.
- Operators who republish 6529-derived listings in another form (a file dump, a mirror of catalog/) should keep this file or the quoted notice with it.
- The importer's fingerprint of a 6529 listing includes the registry commit in its content and imported_from URL. Scheduled ingestion compares `content_identity` instead, so a new registry commit with the same files does not republish anything.

## OpenFace
- Data source: https://openface.co/api/v1/snapshot/catalog.jsonl (487 lines on 2026-12-11; 425 models, 62 datasets).
- Software (github.com/openface-ai/openface) is MIT. The site says "MIT-licensed ... anyone can mirror it" and calls itself a "public metadata catalog", but the Terms of Use (https://openface.co/terms.html) state no explicit license for the catalog data. robots.txt allows all.
- Treated as unclear: initial-dataset records take license, files and hashes from the upstream publisher via the public Hugging Face API, and take only the BitTorrent infohashes (identifiers, reproducible under OpenFace's published canonical packing spec) from OpenFace. Records relying on OpenFace's compilation alone go to review.
- OpenFace's own text (the `summary` field and any description) is not copied into listings. Listing content is written by the importer from the repository id, revision, file count and where the facts were checked.
- Witness attestations are Ed25519 signatures over a SHA-256 of Go json.Marshal output (pkg/manifest/manifest.go CanonicalDigest). They are not verified by the importer (no Ed25519 in the Python standard library) and are relayed as labels with result "unknown", never as publisher signatures.

### Recheck on 2026-12-12
- https://openface.co/terms.html ("Terms of Use & Software Disclaimer", "Last Updated: December 2026", page SHA-256 93d14163e45725da49eca92bbf8ed622e07e0e54cc50897c88289c5494234d22): still no license for the catalog data. It licenses the protocol specification and software under MIT, says every indexed model and dataset stays under its upstream license and that users must check those terms before redistributing, asks users "not to abuse or flood API endpoints", and calls OpenFace "a public editorial index (similar to a bibliography or open catalog)". Nothing grants reuse of the compilation or its text.
- The catalog URL sends a weak ETag and `Cache-Control: public, max-age=60`, so the scheduled check uses a conditional GET and an unchanged catalog costs one small request.
- Conclusion unchanged: OpenFace stays review-only. Scheduled ingestion refuses to auto-publish OpenFace records whatever the settings say. Nobody at OpenFace was contacted for this recheck.

### Resolved on 2026-12-13 (superseding the review-only conclusion above)
- Terms page unchanged (same SHA-256 93d14163...). robots.txt (https://openface.co/robots.txt) still `Allow: /` for every user agent.
- The home page (https://openface.co/) says the archive is "MIT-licensed, non-commercial, zero central storage, anyone can mirror it" and offers "Run an Independent Mirror: Sync the complete catalog JSONL and .torrent index on any small VPS", with the `openface-api --upstream-mirror https://openface.co` command. Reading catalog.jsonl is the use OpenFace documents and invites.
- What OMI takes from OpenFace is facts, not its compilation or text: the repository id and revision that name a package, and the BitTorrent infohashes, which are identifiers anyone can recompute under OpenFace's published packing spec. License, file list, sizes and hashes are confirmed with the Hugging Face API at the pinned revision; a record that cannot be confirmed is deferred, not published. OpenFace's summaries and descriptions are still never copied. Facts are not protected by copyright, and OMI reproduces neither the selection nor the arrangement of the catalog as such.
- Decision: OpenFace records go through the same admission rules as every other source (catalog/ADMISSION.md) and publish automatically in publish mode. Its entry in `NO_AUTO_PUBLISH` is retired. Requests stay within the request budget and at least one second apart, honouring "not to abuse or flood API endpoints".
- Not needed for this, but still welcome: an explicit data license (for example CC0 or ODC-By) on catalog.jsonl.

## Pirate Face (checked 2026-12-12)
- Site: https://pirateface.co/ . A distribution source (an index of torrents of Hugging Face repositories, with Hugging Face as web seed), not a publisher. Separate from OpenFace.
- Terms of Use (https://pirateface.co/terms, last updated 2026-09-18): "an index of publicly available, open-weight AI models" that "provides source metadata, checksums, and torrent or magnet links". No license or permission for reuse of the metadata or its compilation is stated, and none is refused. Users must check each model license; "License information displayed by the Service does not replace the original license terms".
- Listing policy (https://pirateface.co/policy, updated 2026-10-16): only licenses that let anyone redistribute; every torrent tied to a repository and revision whose file checksums must match Hugging Face; "A torrent may contain only some of the model's files"; licenses with terms are listed but their magnet appears only after signing in and accepting the terms. Takedown policy: https://pirateface.co/takedown (2026-09-05).
- robots.txt (https://pirateface.co/robots.txt): `Allow: /`, `Disallow: /admin`, `/settings`, `/api` for every user agent. Under RFC 9309 longest-match rules /api is disallowed for automated clients, even though the agent guide (https://pirateface.co/skill.md) documents `/api/torrents?repo=<repo>` for its own `pf` tool. The public search page `/s/<query>` (plain text: repo, size, seeds, magnet; `X-Robots-Tag: noindex`) is allowed.
- Bulk enumeration: none supported. The sitemap (https://pirateface.co/sitemap.xml) lists site pages only; the RSS feed `/api/feeds/new-torrents.xml` (documented in the community seeding skill) holds the 50 newest torrents with at most one seeder and sits under /api; `/s/<query>` returns at most about 25 matches per query and hides accept-first packages. Search does not enumerate the catalog.
- Fields of `/api/torrents?repo=<repo>[&quant=<id>]` (repo id is case-sensitive): repoId, revision (40-hex), source ("community"), status ("approved"), files (path and SHA-256 only, no sizes; non-LFS files are SHA-256 too, so they compare with Hugging Face only after fetching them), hf, quant and quants (each quant: id, revision, files; no infohash, which needs one more request with `&quant=`), infohash (v1), magnet (btih v1 and btmh v2, Pirate Face trackers and a Pirate Face web seed URL that names the revision), torrent. No license field; licenses come from Hugging Face. `/api/licenses` lists 78 licenses with `acceptFirst` (25 are accept-first: Llama, Gemma, Qwen research/community, GLM-5.3, Kimi, OpenRAIL family and others).
- Gating signal: for an accept-first license the answer has `"magnet": null`, no infohash, a `terms` object (id, name, version, termsUrl) and an error telling the client to add `accept_terms=<license>` with an account key. Example checked: moonshotai/Kimi-K3.1-Pro. The importer never accepts terms, never signs in and never uses infohashes reposted elsewhere for such packages; they are held for review.
- Decision: Pirate Face is review-only. `source_pirateface.AUTO_PUBLISH_PERMITTED = False`, every record carries a review reason, and `omi ingest` refuses auto-publication for it. While robots.txt disallows /api the importer does not call /api; it checks leads against the public search page and holds them for review, because without the torrent's file list the package cannot be identified. Locators taken: btih and btmh only (no trackers, no web seed). Upstream facts: Hugging Face API at the pinned revision. Nobody at Pirate Face was contacted.
- Recheck on 2026-12-13: robots.txt unchanged. The sitemap index (https://pirateface.co/sitemap-index.xml, 38 sitemaps; robots.txt allows them) lists model pages, about 10,000 per sitemap, so the catalog can now be enumerated without /api. It does not give a compliant path to the data OMI needs: each model page is a script shell that loads its torrents, file lists and infohashes from /api, which stays disallowed. Enumerating names alone would only add records that are then rejected (`robots-disallowed`), so the importer does not use the sitemap. The terms still state no reuse terms for the metadata.
- Decision on 2026-12-13: Pirate Face is off by default (`OMI_INGEST_SOURCES` defaults to `6529 openface`) and stays in `NO_AUTO_PUBLISH`. If an operator turns it on, the importer still never calls /api; leads it cannot confirm are rejected with the reason `robots-disallowed` (not queued for a human) and checked again on every run, so they are admitted by the same rules as soon as Pirate Face allows /api and clarifies its terms. Until the terms are clarified, records that meet every other rule wait in the review queue.
- To widen coverage: ask Pirate Face (@ThePirateFace on X, the contact its terms name) for permission for automated reads of /api/torrents (or a robots.txt Allow for it), a bulk catalog feed, and a reuse license for the metadata (for example CC0 or ODC-By).

### Audit of the 11 magnets from the X post (issue #3), 2026-12-12
Looked up once each, by hand, with the importer's User-Agent (about 30 Pirate Face requests and 14 Hugging Face API requests; no account, no terms accepted, no torrent or weights fetched). None of the 11 is in catalog/initial, catalog/review or the OpenFace catalog of 2026-12-12 (831 lines). All 11 infohashes are in Pirate Face's public metadata; none is behind accept-first terms; every LFS SHA-256 Pirate Face lists matches Hugging Face at the revision it names. None is eligible for publication: Pirate Face is review-only, and each has further reasons below.

| Lead | Pirate Face package (revision) | HF license | Outcome and reasons |
|---|---|---|---|
| Qwen4-35B-A3B cf0e8bad... | Qwen/Qwen4-35B-A3B quant 1a71150a (c06f0c19d941) | Apache-2.0 | held: earlier revision (Pirate Face's current torrent is 085314b1... at c93e56b88723); 20 non-LFS files not compared |
| Qwen4-35B-A3B FP8 00db7363... | Qwen/Qwen4-35B-A3B-FP8 (7e689cc8aa16) | Apache-2.0 | held: quantization of hf:Qwen/Qwen4-35B-A3B; 20 non-LFS files not compared |
| UD-Q4_K_XL 1b5b00e5... | unsloth/Qwen4-35B-A3B-GGUF quant 4a741725 (3260a77d6f04) | Apache-2.0 | held: partial package (10 of 70 files: UD-Q4_K_XL plus MTP); earlier revision; quantization; not in /s/ search |
| oQ4e-MTP 6032c4ea... | mlx-community/Qwen4-35B-A3B-oQ4e-mtp (1818a053e7a7) | Apache-2.0 | held: no license file in the torrent; quantization; 14 non-LFS files not compared |
| IQ8R-RTN 4c80936e... | StillDeadcode/qwen4-35b-a3b-iq8r-rtn (7e3f4bfd8a54) | Apache-2.0 | held: Hub says finetune of Qwen/Qwen4-35B-A3B while the name says quantization; attribution unverified |
| MiniMax H3 Turbo 517d4136... | lightx2v/Minimax-h3-Turbo (3ec17a324ced) | Apache-2.0 | held: derivative of MiniMaxAI/MiniMax-H3, whose license is "minimax-h3-community-license-agreement" (other); no license file in the torrent |
| MiniMax H3 FL2VA dd860c6f... | joeygambino/MiniMax-H3-comfy-native-fl2va (d24400b69702) | Apache-2.0 | held: quantization of MiniMaxAI/MiniMax-H3 (MiniMax community license); no license file; no v2 hash |
| MiniMax M3.1 Flash CMF 0e647c76... | infosave/MiniMax-M3.1-Flash-cmf (28d82195265c) | Apache-2.0 | held: quantization of MiniMaxAI/MiniMax-M3.1-Flash ("minimax-community", other); no license file |
| Inkling 2 Mini e9e45fb0... | thinkingmachines/Inkling-2-Mini (8ff1118af280) | not readable | held: that revision returns 404 from the Hugging Face API (current main is 5703cc202c34, Apache-2.0); no sizes, package cannot be identified |
| DeepSeek V4.1 Flash 0e9914b1... | deepseek-ai/DeepSeek-V4.1-Flash (dba1be0a40aa) | MIT | held: only the source policy and 35 non-LFS files not compared; no v2 hash. Strongest candidate after Pirate Face terms are clarified |
| GLM-5.3-Flash d6ce0fe5... | zai-org/GLM-5.3-Flash (eb9eb208eb0d) | MIT | held: only the source policy and 8 non-LFS files not compared. Candidate after terms are clarified |

The derivative packages declare Apache-2.0 on Hugging Face while their MiniMax base models use MiniMax's own licenses; a declared license on a derivative is not taken as evidence of the right to redistribute it.

## NostrFace (checked 2026-12-13)
- Site https://nostrface.co, relay wss://relay.nostrface.co (also relay2.nostrface.co and two .onion relays, listed in its NIP-05 file). A distribution index of signed kind 2003 events (NIP-35 style) with BitTorrent v1+v2 locators; not a publisher. Software: https://github.com/nostrface/nostrface (MIT, commit 8441f55d checked).
- Indexer key abab7fb1838a7aa61cedb1398107651aba219b79c5835eb0c70b58a676d46742: confirmed by the relay's NIP-11 pubkey, NIP-05 `_@nostrface.co` (https://nostrface.co/.well-known/nostr.json) and the same file in the repository.
- Terms of Use (https://nostrface.co/terms): MIT for the web app, `nf` CLI and relay software; no hosting of weights; "Publishers are solely responsible for the metadata they sign and broadcast"; each model stays under its upstream license; takedown notices to @nostrface on X. No license or permission for reusing or republishing the signed catalog is stated, and none is refused. The MIT license is for software and is not taken as a grant for the catalog or for any weights.
- robots.txt: nostrface.co allows every agent; the relay host has none (426). llms.txt lists machine-readable endpoints (/api/stats.json, /api/catalog.json, the relays) without terms.
- Provenance: most model events say they were imported from OpenFace (resolved terms; OMI reads OpenFace directly, so these are duplicates) or from Pirate Face (unresolved terms; robots.txt disallows its API). OMI rejects the Pirate Face ones (`relayed-restricted`) so that NostrFace is never a way around Pirate Face's restrictions.
- Decision: off by default, read only, every record held automatically (`source-permission`) until NostrFace grants reuse in writing; then the operator sets `OMI_NOSTRFACE_PERMISSION=granted`. What OMI would take: identifiers only (repository, revision, v1/v2 infohash, file paths, sizes, sha256 tags), each checked against Hugging Face; never descriptions, trackers or web seeds. Draft request: [outreach/nostrface.md](outreach/nostrface.md) (not sent). Nobody at NostrFace was contacted.

## Hugging Face
- Facts used: file paths, sizes, LFS SHA-256, git blob SHA-1 and declared license at a pinned revision, from the public API without a token. These are factual identifiers; model cards themselves are not copied.

## Current recommendation

Use the 2026-12-19 public-metadata policy in [ADMISSION.md](ADMISSION.md). Pirate Face,
NostrFace, Bit Face and direct Hugging Face variants are eligible after their factual checks.
The old outreach drafts remain unsent history. More explicit source data licenses are welcome
but are not prerequisites for indexing public factual identifiers under the owner's policy.

## Other sources checked

- Bit Face and the supplied Aesoteric magnet are implemented and checked; Atomic Chat has
  direct Hub listings. Swarm Finder is a research reference for further source coverage.
  Findings and exact identifiers: [SOURCE-LEADS.md](SOURCE-LEADS.md).
- Ollama registry manifests (registry.ollama.ai): layer digests are SHA-256 of the files; reuse terms for bulk metadata not checked.
- Academic Torrents: robots.txt allows browse and details pages; terms for bulk metadata reuse not checked.
