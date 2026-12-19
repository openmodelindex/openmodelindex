# Additional source leads

Checked 2026-12-18, updated 2026-12-19. These are discovery findings and unsigned templates,
not published OMI listings. The original
pilot selection remains in `selection.json`; later leads do not replace those records.

## Bit Face

Supplied source: https://bitface.co/ . Its FAQ describes a model torrent index, with Hugging
Face as the upstream reference. It provides model discovery and torrent distribution rather
than publishing the models itself. Treat it separately from OpenFace and Pirate Face.

Read-only inspection of the site's JavaScript as text identified the production API:

- Enumeration: `https://api.bitface.co/api/v1/models?page=1&page_size=100` returned
  `success: true`, `data.total: 82`, and 82 `data.items`. Pagination fields are `page` and
  `page_size`; a future importer must follow pagination rather than assume a single page.
- Detail: `https://api.bitface.co/api/v1/models/112` returned the repository
  `deepseek-ai/DeepSeek-V4.1-Flash-1214`, declared license `mit`, and `current_version` with
  revision `1589ebaad349c28fa53ee02584ff0b48c1728522`, 85 files and 510,311,320,090 bytes.
  Each file has `path`, `size_bytes`, and `sha256`; the sizes sum to the declared total.
- `current_version.torrents` contains separate `type: v1` and `type: v2` entries, each with
  a magnet and a torrent-file URL. The sample v1 hash is
  `c68bc4bc779798acb42f2a7075d8a231c4c16d33`; its v2 multihash is
  `1220a69c7330405791aac2ec15a2ad494f1a8e6538d37b623cca7d2f6d73274a13ac`.
  Separate torrents must be treated as separate locators; their presence in one model record
  does not establish a hybrid torrent or verified package equivalence.
- Fields also include `release_date`, `committed_at`, `summary`, and seeding statistics.
  None was verified against upstream. Do not use mirror observation/commit times as model
  publication dates, copy descriptions, or turn seeder counts into availability claims.

Access and reuse remain unresolved: `https://bitface.co/robots.txt` and `/terms` returned
the same app shell as the homepage, not a robots policy or terms document.
`https://api.bitface.co/robots.txt` returned `{"message":"Not Found","success":false}`.
No metadata reuse grant was found in the inspected app or English FAQ. This is not evidence
of a refusal or of permission. The app names `support@bitface.co` as its contact; no message
was sent.

Status on 2026-12-19: `source_bitface.py` implements the paginated catalog and pinned upstream
comparison, enabled by default when ingestion is on. The owner policy indexes public factual
metadata without waiting for a catalog reuse grant. Counts, paths, hashes, sizes, upstream
revisions and locators are validated. A v1 locator is currently required; supplied v2 identifiers
are retained. A live four-file MiniCPM sample was compared with its pinned Hub manifest and
small text-file hashes. No weights or torrent payloads were downloaded. The 82-record catalog
response above contained no Aesoteric repository.

Evidence digests (SHA-256 of the responses read, not model or torrent verification):

| Response | SHA-256 |
|---|---|
| Enumeration above | `5b77aa7a59391bd4333c77de11fb63c4505398b81ca37859f7d4dcbbf0b0b1ca` |
| Detail 112 | `b79bcda1cae42ff9c1e0f9a2772d5e410acecfa6bbcec5f933d7072dfef1aaec` |

## Aesoteric model magnet

Supplied post: https://x.com/AesotericLabs/status/2134008267651293661 . X's direct response
did not expose the post text, so it was read through
`https://api.fxtwitter.com/AesotericLabs/status/2134008267651293661` and independently
matched against the allowed public search page
`https://pirateface.co/s/DeepSeek-V4.1-Flash-1214`.

| Field | Observed value |
|---|---|
| Repository | `aesoteric/DeepSeek-V4.1-Flash-1214-Uncensored-STQ-2.7bpw-Basalt` |
| Revision in search and confirmed readable through the pinned HF API | `a7ad9bbd1001841e23cb8b311dba6e9c22550624` |
| v1 infohash in post and search | `c82ee0eefdc42b2b44661533a267bb8b2ee3a61b` |
| v2 multihash in post and search | `1220a60aecfbe51c1fc9a7e89414bc3891c35f23993c95c3728cf6fbc143e20b5e74` |
| Upstream declared license / gate | `mit` / `gated: false` |
| Upstream repository creation date | `2026-12-15T17:58:04.000Z` |
| Main `.basalt` file | `DeepSeek-V4.1-Flash-1214-STQ-2.7bpw-Basalt.basalt`, 407,031,028,871 bytes |
| Main file LFS SHA-256 declared by HF | `c0ae23e6aa0b83a43d3b3eefe7351d05fd598ba33c232eef32b07c02d6a1d395` |

Upstream metadata: `https://huggingface.co/api/models/aesoteric/DeepSeek-V4.1-Flash-1214-Uncensored-STQ-2.7bpw-Basalt/revision/a7ad9bbd1001841e23cb8b311dba6e9c22550624?blobs=true`.
The repository also lists `abliteration-edit.npz`, LICENSE, NOTICE, README.md and
.gitattributes. The torrent's complete file set has not been read or compared with these files.
The relay's rendered post text mangles its tracker URL; only the exact `xt` identifiers were
taken from it. Trackers and web seeds are not imported.

Status on 2026-12-19: appended to `source_pirateface.LEADS`, preserving all eleven original
leads. The public API returned five files at the same revision and both supplied locators.
All five declared file SHA-256 values match Hugging Face: two LFS digests from the pinned API,
and LICENSE, NOTICE and README.md computed after their sizes and git blob ids matched.
The package totals 407,031,087,964 bytes. The owner policy removes the old robots/source-terms
hold. An unsigned listing and claim specifications are in
`additions/aesoteric-2026-12-19/`; no listing was published and no model weights were fetched.
The only remaining note concerns derivative lineage and does not prevent metadata indexing.

## Atomic Chat / Hugging Face

Supplied post: https://x.com/atomic_chat_hq/status/2134064194043736527 . Read through the public
FxTwitter text endpoint, then checked directly against the Hub API. It links to
https://huggingface.co/AtomicChat/Muse-Glimmer-1.5-30B-Uncensored-GGUF .

Pinned revision: `be02fed9b4b2145d47068a2589e4cfcfef374b56`, declared Apache-2.0, ungated.
The repository supplies GGUF variants, an adapter and separate vision projectors. The Pirate
Face API returned `not listed` for this repository. The new `huggingface` source therefore
indexes supported complete single-file variants with commit-pinned HTTPS downloads. Adapters,
projectors and split shards are not presented as standalone models. File hashes and sizes
come from upstream LFS metadata; model bytes and the post's performance/refusal claims were
not tested. Unsigned listings are in `additions/huggingface-2026-12-19/`.

Hugging Face remains the verification layer for other archives and is now a discovery source:
50 recent GGUF repositories plus supplied/operator repos (`OMI_HUGGINGFACE_REPOS`), bounded to
100 repository candidates per run. This is not a complete Hub crawl. Multi-file model packages
still need a package-level archive locator; individual shards are never passed off as models.

## QCAI / Swarm Finder

Supplied post: https://x.com/_QCAI/status/2133888633434521784 . Traced to
https://swarm.qcai.uk/ and https://github.com/chloecaffeinexo/swarm-finder at commit
`fda8fcad5ef1f37df51df6d3199a366228f2a8a5` (README and adapters read as text, not executed).

Its current source inventory includes Pirate Face, OpenFace, NostrFace, Atomic Chat, AI
Seedbank, drforbin.ai, Model Registry, LibreAGI and Mistral; opentrackr supplies tracker reports.
Atomic Chat publisher magnet files are another discovery route worth retaining. OMI's new
Hub connector handles direct supported files independently of a torrent index. Other new
provider adapters and publisher-magnet ingestion are not implemented in this change. Private
or accept-first access is not bypassed. Swarm equality must be grounded in exact locator
identity; matching model names or file hashes alone do not establish identical torrents.

Use Swarm Finder as a source inventory and comparison reference. No tracker was contacted,
no peer counts were copied as verified availability, and no third-party source code was run.
