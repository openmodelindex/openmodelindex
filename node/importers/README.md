# Archive importers

`omi_import_archive.py` reads public metadata published by model archives and by the upstream
publisher's host, and writes unsigned OMI 0.2 event templates (JSONL) that `omi publish` signs.
It needs Python 3.8 or newer and its standard library only, and reuses `node/lib/omi_validate.py`
for every template it writes.

It never downloads model weights, never signs and never publishes. Only the NostrFace source reads
a relay, read only (it cannot send EVENT); nothing here writes to any relay.

Supported sources:

| Source | What is read | Package locator |
|---|---|---|
| OpenFace (`openface`) | `https://openface.co/api/v1/snapshot/catalog.jsonl` | BitTorrent v1 infohash (`x`, kind 2003) and v2 (`i btmh:`) |
| 6529 AI (`6529`) | GitHub `6529-Collections/6529-ai` at a pinned commit: `pins/registry/index.json`, `pins/registry/manifests/<entry>.json`, `pins/ipfs.tsv` | IPFS folder CID (`i ipfs:`, kind 7864) |
| Pirate Face (`pirateface`) | public `/s/<query>` and `/api/torrents?repo=<repo>[&quant=<id>]`, bounded by configured discovery inputs | BitTorrent v1 and v2 |
| NostrFace (`nostrface`) | signed public kind 2003/5 events, read only, with signature and upstream checks | BitTorrent v1 and v2 |
| Bit Face (`bitface`) | paginated `https://api.bitface.co/api/v1/models` and per-id file manifests | BitTorrent v1 and v2 (v1 currently required) |
| Hugging Face (`huggingface`) | recent GGUF feed plus supplied/operator repos; pinned public API file identities | HTTPS for complete single-file GGUF/Basalt variants |
| Hugging Face (cross-check only) | `https://huggingface.co/api/models/<repo>/revision/<rev>?blobs=true`, and optionally non-LFS files up to 10 MiB | none (no single package URL) |

Licensing of each source's metadata: see `catalog/LICENSING.md`.

## Quick start

```sh
I=node/importers/omi_import_archive.py
python3 -I $I fetch --source openface --selection catalog/selection.json --hf --hf-small-files
python3 -I $I fetch --source 6529 --selection catalog/selection.json --hf
python3 -I $I convert --source openface --source 6529 --selection catalog/selection.json \
    --hf-small-files --offline --out out/ --state out/state.json
python3 -I $I validate out/initial.jsonl out/review.jsonl
omi publish out/initial.jsonl
omi search --json --limit 100000 > events.json
python3 -I $I labels --claims out/claims.jsonl --events events.json --author "$(omi key show | grep -oE '[0-9a-f]{64}')" --out labels.jsonl
omi publish labels.jsonl
```

The cache defaults to `~/.cache/omi-import` (`--cache` or `OMI_IMPORT_CACHE`).

## Subcommands

- `fetch --source S` downloads source metadata into the cache. `--hf` also fetches the Hugging
  Face API answer for every selected record (and for each source repository a 6529 manifest names);
  `--hf-small-files` also fetches non-LFS files of at most 10 MiB (configs, tokenizers, model cards)
  so their SHA-256 can be computed after their git blob SHA-1 matches the API. LFS files are never
  fetched. Requests to one host are at least `--rate` seconds apart (default 1.0); 429 and 5xx
  answers are retried with backoff and `Retry-After`. Responses over 64 MiB are refused; only https
  URLs are fetched. `--timeout` sets the per-request timeout (default 60 s) and `--max-requests N`
  stops with an error after N network requests. Responses at a full commit or revision sha are
  cached as immutable and reused unless `--refresh`. Mutable source pointers are revalidated on every fetch, including the OpenFace catalog with a conditional GET (`If-None-Match` / `If-Modified-Since`,
  so an unchanged catalog costs one small request), and the 6529-ai `main` branch with one GitHub
  API request. Bit Face pages, the Hub recent feed and repository heads use conditional GETs too.
- `convert` turns cached metadata into `OUT/initial.jsonl`, `OUT/review.jsonl`, `OUT/claims.jsonl`
  and `OUT/summary.json` (counts, every rejection with its reason, review reasons, notes and related
  packages). `--dry-run` prints the summary and writes nothing. `--offline` never touches the network.
- `validate FILE...` checks templates with `omi_validate` (template mode) plus importer rules: an
  `imported_from` tag on every listing, no `package_equivalence` or `publisher_confirmation` label,
  and room left for the signature fields under 64 KiB.
- `diff --templates F --existing EVENTS` reports new, unchanged, changed (would supersede) and
  listings present on the node but no longer produced from the source.
- `labels --claims OUT/claims.jsonl --events EVENTS` writes kind 1985 label templates whose `e`
  target is the published listing found by its `imported_from` key. `--existing` skips labels the
  node already holds.

`EVENTS` is either `omi search --json --limit N` output (a JSON array) or JSONL from
`strfry scan`, `strfry export` or `nak req`.

## Record mapping

Every listing carries `["imported_from", archive, key, source_url]`. The key is
`<upstream id>@<revision>#<locator>`, for example
`hf:microsoft/VibeVoice-1.5B@c00898d...#btih:d249...` or `6529:vibevoice-1.5b@c00898d...#ipfs:bafy...`.

| OMI tag | OpenFace | 6529 AI |
|---|---|---|
| title | repo id (plus subset) | upstream repo id, plus quantization (and format for a 6529 conversion) unless the repo id already says it; never the archive name |
| publisher | Hugging Face namespace | manifest `publisher`, else namespace |
| r, revision | `https://huggingface.co/<repo>/tree/<rev>`, commit | source repository of the weight files at its revision |
| license | Hugging Face license at the revision mapped to SPDX (OpenFace's value is compared, a difference sends the record to review) | manifest `license.spdx`, or `LicenseRef-6529-<name>` for a named license |
| license_url | LICENSE file at the revision, else README.md | the package's license file at its source, else `license.url`, else README.md |
| format, quantization, architecture | from weight file extensions | manifest fields |
| size | `total_size_bytes` | index `totalBytes` |
| x, i btmh | `infohash_v1`, `1220` + `infohash_v2` | none |
| i ipfs | none | `filesCid`, only if the ipfs.tsv folder holds exactly the entry's files |
| manifest | an omi-manifest-0.2 file only when needed (below) | `manifestSha256`, `ipfs://<manifestCid>` (both checked against the manifest bytes) |
| file | path, size, sha256, role (importer heuristic, see `role_for_path`) | path, bytes, sha256, role from the manifest |
| i sha256 | each weight file digest | each weight file digest |
| base_model | `hf:<base repo>` when the Hugging Face API at the pinned revision states it (below) | `hf:<repo>@<rev>` for entries 6529 converted; otherwise `hf:<base repo>` as for OpenFace |

Trackers and web seeds are not copied (SCHEMA.md section 3). Datasets are rejected (OMI lists models).

Titles name the upstream publisher and model (`Qwen/Qwen3-0.6B-GGUF Q8_0`). The archive is a
distribution source, not a publisher: it is recorded only in `imported_from` and the content.
Listings signed before this change kept titles such as `Qwen3-0.6B GGUF Q8_0 (6529 AI entry
qwen3-0.6b)`; `convert --existing` now proposes corrections for them because the fingerprint
covers the title. Do not publish those corrections just to change a title: the web view handles
old titles for display, and scheduled ingestion compares `content_identity`, which ignores titles.

Lineage (`base_model`) is recorded only from explicit evidence, never from names or titles:
a 6529 conversion records the repository and revision it was converted from
(`hf:<repo>@<rev>`); otherwise the Hugging Face API answer at the pinned revision of the
package's own repository must carry the relation tag `base_model:quantized:<repo>`, or, for a
package that is itself quantized (GGUF or a quantization tag) and has no other relation tag, a
single `cardData.base_model`. That gives `["base_model", "hf:<repo>"]` with no revision,
because the Hub does not state one. Fine-tunes, adapters and merges are not recorded: they are
different models. `base_model` is an existing optional tag (SCHEMA.md); no new tag is used.

Listing content is written by the importer. For OpenFace it names the repository, revision, file
count and where the facts were checked; OpenFace's own text (the `summary` field and any
description) is never copied, because the catalog has no stated reuse license
(`catalog/LICENSING.md`). For 6529 it names the registry entry, the upstream repository and
revision, and the registry commit with its license (Apache-2.0).

## Attribution (6529 AI)

The 6529-ai registry is Apache-2.0. Every 6529 listing names the source in its content
("Metadata: 6529-ai registry at commit ... (Apache-2.0)") and carries
`["imported_from", "6529", key, URL]`, whose URL is the manifest file at the pinned commit in the
6529-ai repository, next to its LICENSE and NOTICE. The part of the 6529-ai NOTICE that applies
to the registry data is quoted in `catalog/LICENSING.md`, with the reasoning for why no separate
NOTICE file is needed. Keep that file with any copy of `catalog/` or other bulk export of
6529-derived listings. Do not remove the attribution sentence from the content template.

## Archive attestations

Nothing an archive says is presented as a publisher signature. The importer never emits
`publisher_confirmation` or `package_equivalence`. Claims go to `claims.jsonl` and become labels
signed by the importer's own key only through `labels`:

| What the archive says | Label | Result | Method text states |
|---|---|---|---|
| OpenFace: witness Ed25519 attestations, `verified_witnesses`, `verified_org` | origin_match | unknown | witness ids, keys and times, the catalog's verification fields, and that the importer verified neither the signatures nor the files nor the torrent |
| 6529: folder CID listed in the registry, pinned on its origin after SHA-256 and size matched Hugging Face | locator_availability (`locator ipfs://CID`) | unknown | the registry commit and that availability was not tested |
| 6529: manifest names Hugging Face sources | origin_match | unknown | relayed claim, used only when the importer's own check could not be completed |
| Importer's own comparison with the Hugging Face API at the pinned revision | origin_match | confirmed | exactly which files were compared and how (LFS SHA-256, git blob SHA-1, or SHA-256 of fetched small files), and that torrent pieces, infohashes, IPFS content and weights were not checked |
| OpenFace audit status `caution_pickle`, or pickle-capable file names | security_warning | confirmed | that only the declared file names were checked |

OpenFace witness signatures are Ed25519 over a SHA-256 of Go `json.Marshal` output; the standard
library has no Ed25519, so they are relayed, not verified. Seeder counts are volatile and are not
imported.

## Packages: related versus equivalent

A listing describes one concrete file set. Shared weight digests between listings are reported in
`summary.json` as `related package`. Only identical complete inline file sets (path, size, sha256)
are reported as `matching declared package (claims only)`, and even then no label is written.
6529 entries that share an IPFS folder with other entries (for example one model in two formats)
are rejected: the folder is a different package and no CID identifies the entry alone.

## Large manifests

Templates must stay under 64 KiB (less 400 bytes for signature fields) and 256 tags. If the full
file list does not fit, weight files are listed inline first, `files_complete` is `false`, and the
content says how many files are listed and where the complete list is. With
`--manifest-base-url https://...` the importer writes `OUT/manifests/<sha256>.json` in
omi-manifest-0.2 form (RFC 8785 canonical JSON) and adds `["manifest", sha256, url]`; the operator
must publish that file at the URL. Nothing is truncated without that note.

## Deduplication, corrections and created_at

- `created_at` policy: by default the source record's own time (OpenFace manifest `created_at`,
  6529 commit time), so the same template always signs to the same event id with the same key and
  republishing is a no-op on the relay. `--created-at now` or a unix time overrides it. A
  correction gets at least the superseded event's `created_at + 1`.
- Fingerprint: SHA-256 of canonical JSON of kind, content and tags without the supersedes tag.
  For 6529 listings it includes commit-specific provenance (the registry commit in the content
  and in the `imported_from` URL), so with `convert --existing` a new registry commit turns every
  6529 listing into a correction. That is intended for manual runs and is left as is; scheduled
  ingestion uses `content_identity` instead (below).
- Content identity (`content_identity(tmpl)` in importer_common.py): SHA-256 of canonical JSON of
  the kind, the `imported_from` archive and key (upstream id, upstream revision, locator), the
  sorted file list as (path, size, sha256), the package locators (`x`, and `i` btih/btmh/ipfs/sha256;
  `i sha256` tags that only repeat a file digest are ignored) and the license tag. Content, titles,
  roles, `created_at`, the source URL and supersedes tags are ignored, so a 6529 registry commit
  bump with unchanged files keeps the identity, while any change to a file hash, size, path, a
  locator or the license gives a new one. It works on templates and signed events alike.
- `--existing EVENTS --author PK`: a key already on the node by that author with the same
  fingerprint is skipped; with a different fingerprint a correction is emitted with
  `["e", old_id, "", "supersedes"]`. Listings by other authors are independent statements and are
  never superseded.
- `--state FILE`: records emitted by earlier runs. Unchanged ones are skipped (`--all` re-emits
  them); a changed one is emitted as a correction only if its earlier event id is known, otherwise
  it is skipped with a note asking for `--existing`.
- The same author listing the same locator under a different key is skipped.

## Publication dates

`["published", unix_seconds, basis]` (SCHEMA.md section 2) records when the upstream publisher first
published the model, never when it was imported, mirrored, rediscovered or signed (`created_at`).

| Source | Date used | Basis |
|---|---|---|
| OpenFace | Hugging Face `createdAt` of the upstream repository, from the API answer at the pinned revision | `huggingface:createdAt` |
| 6529 | the same, for the repository the weight files come from (the registry documents no publication date; its commit time is when 6529 pinned the files) | `huggingface:createdAt` |
| Pirate Face | the same (its pages give no publication date) | `huggingface:createdAt` |
| NostrFace | the same; the NostrFace event's `created_at` is never used | `huggingface:createdAt` |

`lastModified` is the last commit and is never used. The Hub began storing creation dates on
2022-03-02 and older repositories carry a date from that day, so any `createdAt` before
2022-03-03T00:00:00Z is unknown. Without a documented date the tag is left out: unknown stays
unknown. No extra request is made; the date comes from the answer the upstream check already fetches.
A rediscovered package never gets a newer date: `convert --existing` keeps the earliest date already
on the node, and scheduled ingestion corrections keep the superseded listing's date when it is
earlier. When this node's own listing has no date and the upstream documents one, `omi ingest run` makes a
corrected listing (reason `published-date`, the same flow as a missing base model). A correction is
objective, so a publish run publishes it automatically and it supersedes the old listing once.

## Classification

`initial` needs a license in the permissive list (`PERMISSIVE` in importer_common.py: Apache-2.0,
MIT, BSD, ISC, Unlicense, CC0-1.0, CC-BY-4.0, Zlib, BSL-1.0), the archive's license agreeing with
Hugging Face, 6529 license class `permissive`, an ungated upstream repository, files not converted
by the archive, and a complete upstream comparison. Anything else goes to `review` with reasons.
A permissive license string is never taken as permission to redistribute; it only selects records.

Scheduled ingestion (`omi ingest`) does not use this split. It maps every importer reason to the
objective admission rules of [catalog/ADMISSION.md](../../catalog/ADMISSION.md) (code in
node/lib/omi_admission.py): rejected, deferred and retried, admitted with the license shown as
declared, or, only for a genuine permission question, the review queue.

## Pirate Face

`source_pirateface.py` reads public metadata by default under the owner's 2026-12-19 policy.
A robots.txt rule or absent metadata reuse license is not a source-level hold. Discovery stays
bounded: all original eleven issue #3 leads plus the Aesoteric lead, exact repositories in
`OMI_PIRATEFACE_REPOS`, and queries in `OMI_PIRATEFACE_QUERIES`. Every locator is looked up in
public source metadata and every declared file is compared with its pinned Hub revision.
Actual accept-first responses are rejected as `access-restricted`; missing evidence is deferred
and retried. No account or terms are accepted. Only btih/btmh locators are copied, never trackers,
web seeds or descriptions. `lead_report()` reports outcomes. See [source leads](../../catalog/SOURCE-LEADS.md).

## Bit Face and direct Hugging Face

`source_bitface.py` follows all catalog pages and verifies each per-model file manifest with
Hugging Face; malformed identities, counts, sizes and hashes are rejected. The adapter reuses
the existing declared-manifest comparison without treating Bit Face as the model publisher.

`source_huggingface.py` reads a bounded recent GGUF feed and supplied/configured repositories
(`OMI_HUGGINGFACE_REPOS`). Each complete single-file GGUF/Basalt variant is a package with a
commit-pinned HTTPS locator and upstream LFS SHA-256 and size. It does not download model bytes
or manufacture torrents. Projectors, adapters, imatrices and split shards are excluded as
standalone models. Full multi-file repositories still need a package locator from another source.

## Functions for scheduled ingestion

`omi ingest` (node/lib/omi_ingest.py) calls these directly; all raise `ImportError_` on failure.

| Function | Returns | Network |
|---|---|---|
| `Fetcher(cache_dir, min_interval=1.0, offline=False, max_bytes=64 MiB, timeout=60, retries=4, refresh=False, max_requests=None, opener=None)` | fetcher; `.requests`, `.cache_hits`, `.not_modified`, `.stats()` | `max_requests` bounds requests including retries ("request budget of N requests for this run is used up"); `timeout` is per request; `opener` replaces `urllib.request.urlopen` in tests |
| `Fetcher.get(url)` / `get_json(url)` | body / parsed JSON | cache first (immutable URLs only) |
| `Fetcher.get_fresh(url)` / `get_json_fresh(url)` | `(body, meta, changed)` / `(obj, meta, changed)` | conditional GET with the cached ETag / Last-Modified; 304 returns the cached body with `changed=False`; offline returns the cache with `changed=False` |
| `source_openface.fetch_fresh(fetcher)` | `(data, meta, changed)` for catalog.jsonl | one request; `meta` has `sha256`, `fetched_at`, `checked_at`, `etag` |
| `source_pirateface.fetch_fresh(fetcher)` | `(body, meta, changed)`: configured public search pages | one conditional GET each |
| `source_6529.latest_commit(fetcher, ref="main")` | `(sha, committer_time_unix)` | one GitHub API request (revalidated, not trusted from cache); also caches the answer under the full sha |
| `source_6529.resolve_commit(fetcher, ref)` | `(sha, time)` | none for a cached full sha; a branch name goes through `latest_commit` |
| `content_identity(tmpl)` | hex SHA-256 | none |

`changed` compares with the copy cached before the call; a caller that keeps its own state should
also compare `meta["sha256"]` (catalog) or the commit sha with what its last successful run used.
Raw files at a full commit sha and Hugging Face API answers at a full revision sha are cached and
never refetched, so a run whose pointers did not move makes only the pointer requests, and HF data
is fetched only for records not seen before.

## Tests

```sh
python3 -m unittest discover -s node/tests -p 'test_import*.py'   # offline, fixtures in tests/fixtures
STRFRY_BINARY=... NAK_BINARY=... BASE_PORT=18400 bash node/importers/two_node_test.sh
```

`two_node_test.sh` publishes `catalog/initial` into a local node, adds the labels, reruns the
import against the node (no new records), republishes (no new events) and syncs to a second node
(identical event sets). It needs the fetch cache for the selection. `tests/make_fixtures.py`
rebuilds the fixture cache from a real cache.

## Other archives (notes, not implemented)

- Ollama library: `https://registry.ollama.ai/v2/library/<model>/manifests/<tag>` returns an OCI
  manifest whose model layer digest is the SHA-256 of the GGUF file bytes, plus a license layer. It
  could feed `file` and `i sha256` tags; there is no torrent or CID, only the registry as an HTTPS
  locator, and the registry's terms for bulk reuse were not checked.
- Academic Torrents: torrents with v1 infohashes and a browse category for models; robots.txt
  allows `/browse.php` and `/details/`. Listings lack per-file SHA-256, so imports would have
  `files_complete=false` unless matched against an upstream source.
- Hugging Face multi-file repositories have no single package locator. The direct source above
  indexes supported complete single-file variants, while other sources supply multi-file packages.
