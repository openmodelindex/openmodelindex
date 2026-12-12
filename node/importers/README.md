# Archive importers

`omi_import_archive.py` reads public metadata published by model archives and by the upstream
publisher's host, and writes unsigned OMI 0.2 event templates (JSONL) that `omi publish` signs.
It needs Python 3.8 or newer and its standard library only, and reuses `node/lib/omi_validate.py`
for every template it writes.

It never downloads model weights, never signs, never publishes and never connects to a relay.

Supported sources:

| Source | What is read | Package locator |
|---|---|---|
| OpenFace (`openface`) | `https://openface.co/api/v1/snapshot/catalog.jsonl` | BitTorrent v1 infohash (`x`, kind 2003) and v2 (`i btmh:`) |
| 6529 AI (`6529`) | GitHub `6529-Collections/6529-ai` at a pinned commit: `pins/registry/index.json`, `pins/registry/manifests/<entry>.json`, `pins/ipfs.tsv` | IPFS folder CID (`i ipfs:`, kind 7864) |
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
  URLs are fetched. Cached responses are reused unless `--refresh`.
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
| title | repo id (plus subset) | manifest name, format, quantization, entry name |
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
| base_model | none | `hf:<repo>@<rev>` for entries 6529 converted |

Trackers and web seeds are not copied (SCHEMA.md section 3). Datasets are rejected (OMI lists models).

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
- `--existing EVENTS --author PK`: a key already on the node by that author with the same
  fingerprint is skipped; with a different fingerprint a correction is emitted with
  `["e", old_id, "", "supersedes"]`. Listings by other authors are independent statements and are
  never superseded.
- `--state FILE`: records emitted by earlier runs. Unchanged ones are skipped (`--all` re-emits
  them); a changed one is emitted as a correction only if its earlier event id is known, otherwise
  it is skipped with a note asking for `--existing`.
- The same author listing the same locator under a different key is skipped.

## Classification

`initial` needs a license in the permissive list (`PERMISSIVE` in importer_common.py: Apache-2.0,
MIT, BSD, ISC, Unlicense, CC0-1.0, CC-BY-4.0, Zlib, BSL-1.0), the archive's license agreeing with
Hugging Face, 6529 license class `permissive`, an ungated upstream repository, files not converted
by the archive, and a complete upstream comparison. Anything else goes to `review` with reasons.
A permissive license string is never taken as permission to redistribute; it only selects records.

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
- Hugging Face alone gives facts but no package-level locator, so it is a cross-check, not a source
  of listings.
