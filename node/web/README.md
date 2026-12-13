# omi-web: search interface for an OMI node

A read-only web page and JSON API over one node's events. Python 3.8+ standard library only.
It never writes to the node, never fetches a URL found in an event, and hosts no model files.

```sh
omi-web --home ~/.omi                                   # http://127.0.0.1:8077/
omi-web --home ~/.omi --brand node/web/brands/piraitebay.conf --port 8077
omi-web --home ~/.omi --rebuild                         # rebuild the index once and exit
```

`node/bin/omi-web` finds `lib/` like `node/bin/omi`. The module exposes `omi_web.main(argv)`.
Static files are looked up in `$OMI_WEB_DIR`, `<lib>/../web` (checkout) or `<prefix>/share/omi/web` (installed).
strfry is found through `$OMI_STRFRY`, `<prefix>/bin/strfry` or `PATH`.

## Pages

| Path | What |
|---|---|
| `/` | search box and recently listed |
| `/search?q=...` | one result per model (see Model grouping). Full-text search on model name, title, publisher, description and other fields; filters `format`, `license`, `quantization`, `mech` (`magnet` = `v1` or `v2`, `v1`, `v2`, `ipfs`, `https`, any of), `author` (hex pubkey), `publisher`, `sort` (`recent`, `size`, `title`), `show=all`, `page`. A 64-hex query matches an event id, author, any declared file or manifest sha256; 40-hex an infohash; `btmh:1220...` a v2 hash; a pasted magnet link, `ipfs://` URI or CID its listing. |
| `/browse` | facet counts and all models, newest first, paginated |
| `/model/<id>` | one model: name, one line of key facts (publisher, packages, size, license, format), then the download options per package (warnings above them), then details per package (full links, revision, license, files, signed listings). `<id>` is `hf/<owner>/<name>` or `id/<event id>` |
| `/listing/<id>` | detail: fields, locators, files, claims, withdrawal, supersession, related and claimed-interchangeable packages, raw event |
| `/snapshot` | "Download the index": newest `omi export` in `<home>/snapshots`, with verify and import instructions; files served from `/snapshot/files/<name>` |
| `/connect` | relay address, `omi peer add`, Nostr kinds, JSON API |
| `/about` | node name, public relay URL (if configured), NIP-11 from the local relay, counts, peer count, how to read the site, a link to Why open weights matter (`why_url`) |
| `/help/download` | "How to download a model": which method to try first, one short section per method (Magnet, IPFS in the browser, IPFS app, Torrent file, Direct), sizes and very large files, and how to check a download. Linked from every download area and the footer; `/help` redirects here |
| `/run` | why to run a node, a link to the setup guide (`guide_url`), this node as a starting peer |
| `/support` | the operator's donation addresses, only when `donate_enabled` is on and at least one address is valid; otherwise a redirect to `/run` |
| `/api/models`, `/api/model/<id>` | model-level search and model pages as JSON |
| `/api/search`, `/api/listing/<id>`, `/api/about` | record-level JSON, one entry per signed listing (unchanged) |

## Display rules

- Every field is shown as a claim. Text is HTML-escaped; control and bidi characters are shown as `\uXXXX`.
- Links: magnet and `ipfs://` links are built only by `omi_validate.locators()`. HTTPS URLs from events
  (source, license evidence, download, label evidence) are shown as text and linked only if they pass
  `omi_validate.check_https`, with `rel="nofollow noopener noreferrer"`. Trackers are never added.
- Withdrawn: a `withdrawn`/`confirmed` label signed by the listing's own author. Withdrawals by others are
  listed as claims with "no effect".
- Superseded: another listing by the same author with `["e", id, "", "supersedes"]`. Cross-author
  supersession is shown as ignored.
- Withdrawn and superseded listings are hidden from search and browse by default (the page says how many,
  with a link to show them). Their detail pages stay reachable with a prominent notice.
- Security warnings (`security_warning`/`confirmed`) signed by anyone other than the listing's author are a
  bordered box above the download options on the model and listing pages, attributed to the signer (and marked
  when the signer is in `trusted_verifiers`), and a small neutral "warning" mark in result rows. Warnings the
  listing's own author signed about it (routine file-format cautions such as pickle-capable files) are a small
  neutral note next to that package's download options. No warning is coloured red, and result rows never show
  warning text. Any security warning sends the row's links to the model page instead of a direct download.
- Related packages share at least one declared weight digest (not transitive). "Matching declared package"
  means both complete file lists are identical. Neither is called interchangeable. Only a
  `package_equivalence` label makes that claim, and the page names its signer and whether the signer is in
  the operator's `trusted_verifiers` list.

## Model grouping

Search, recent and browse show one row per model. The grouping is derived by the node from tags inside each
signed listing; nothing is republished, and `/listing/<id>` and `/api/search` stay record-level.

- A listing whose `r` is a Hugging Face model URL belongs to that repository's group (owner and name compared
  case-insensitively). The claimed `publisher` text does not decide the group. Different repositories (so
  different publishers and different sizes) are different groups. Titles are never compared.
- If the listing contradicts itself (an `imported_from` `hf:` id naming another repository, or different full
  revisions in `r`, `revision` and `imported_from`), it is its own group.
- A quantized package joins its base model's group only when it has exactly one `base_model` tag naming a
  Hugging Face repository by the same owner, has a `quantization` tag or a quantized format (gguf, gptq, ...),
  and its repository name is the base name plus format suffixes only (`Qwen3-0.6B-GGUF`). Otherwise the
  `base_model` claim is shown as "derived from" and the package keeps its own group.
- Any other listing is its own group.
- Inside a group, listings are one interchangeable package only when their complete declared file lists are
  identical, or a confirmed `package_equivalence` label by a `trusted_verifiers` key links them. Shared weight
  digests never do.
- Groups are formed before filtering: a model matches when any of its listings matches; counts, facets, sorting
  and pages are per model. Withdrawn and superseded listings never appear as download options.
- Result rows have five columns: Model, Publisher, Format, Size, Get. No CIDs, hashes or keys appear in rows.
- Download labels are the same everywhere: "Magnet" (a magnet link built from `x`/`btmh`; never called a
  torrent), "Torrent file" (an HTTPS `download` URL whose path ends in `.torrent`), "IPFS" (`ipfs://`) and
  "Direct" (any other HTTPS `download` URL).
- The Get column has one link per method ("Magnet", "IPFS", "Torrent file", "Direct"), never one combined link.
  Each opens that method's section of the model page (`#get-magnet`, `#get-torrent`, `#get-ipfs`, `#get-direct`),
  so no row link starts a download or opens an app: the visitor always sees the explanation, the choice and any
  warning first.
- On the model page each method has its own section of choices, numbered from 1 within the section. Options with
  a common content address (the same BitTorrent infohash, v1 or v2, or the same IPFS CID) are one choice, because
  the address is the content; the choice names every signer and shows every warning or note any of their listings
  carries, before the link. Identical file lists alone never merge options across signers. "N packages with
  different files" counts packages after joining those that share a content address.
- Each choice is described only from signed data: format, quantization (tag, or the quantizations found in .gguf
  file names: "all 6 quantizations (...)" or "Q4_K_M only"), file count and main file.
- Magnet links without a display name get `&dn=` and the URL-encoded display title at render time; the hashes and
  other parameters are unchanged and no trackers are added. Every download area says "Links are not
  checked by this node. If one fails, try another gateway or method." and links to `/help/download`.

## IPFS gateway links

`ipfs_gateways` (`OMI_WEB_IPFS_GATEWAYS`): space-separated HTTPS URL templates, at most 5, or `none`; empty means the default.
Default `https://ipfs.orbitor.dev/ipfs/{cid}/{path} https://ipfs.filebase.io/ipfs/{cid}/{path}`; the research
behind it is in `docs/ipfs-gateways.md`. A template has exactly one `{cid}` (a whole path segment, or the first
host label for subdomain gateways) and optionally `{path}` at the end; no query, port, credentials or other
placeholders. Invalid templates are ignored with a warning.

- Links are built only from validated CIDs (CIDv1 base32) and declared file paths that pass the file-path check;
  each path segment is percent-encoded. Subdomain templates are skipped for CIDs longer than a DNS label.
- A UnixFS (dag-pb) CID whose listing declares more than one file is a folder. Visible: the main file (largest
  weights file) with "Most models need every file in this package", and the whole folder as one tar file
  (`?format=tar`) with its declared total size. Under "More ways": every declared file, the folder's file list,
  and the native `ipfs://` link with the CID and a Copy button. Any other CID is linked as is. Each link is shown
  once per gateway, so the alternatives are visible.
- A link over 5 GiB (file or tar) is marked "Very large: may fail in a browser"; the IPFS app line then stays
  visible, with a pointer to the help page's large-files section.
- Gateway links are ordinary navigations to the third-party gateway (`rel="nofollow noopener noreferrer"`).
  The node never fetches, checks or proxies them, and the CSP needs no change.
- Displayed titles drop the old importer's "(6529 AI entry ...)" suffix; the signed title is shown on the
  listing page. Archives (`imported_from`: 6529 AI, OpenFace, Pirate Face) are shown as the source, not the publisher.

## Configuration

Settings come from, in order: built-in defaults, `<home>/omi.conf` (node name, relay port),
`<home>/web.conf`, the `--brand` file, then command-line flags. Files use a `[web]` section; see
`brands/default.conf` for the keys (`title`, `tagline`, `footer`, `theme` = plain|pirate|archive,
`relay_url`, `docs_url`, `guide_url`, `why_url`, `source_url`, `releases_url`, `donate_enabled`, `donate_addresses`,
`donate_text`, `ipfs_gateways`, `show_peers`, `trusted_verifiers`, `trust_forwarded`, `log_clients`, `access_log`,
`search_db`, `snapshot_dir`, `refresh_seconds`, `reconcile_seconds`, `query_timeout`, `page_size`,
`max_connections`). Any key can also be set as an environment variable
`OMI_WEB_<KEY>` (for example `OMI_WEB_DONATE_ENABLED=true`). Branding is optional; the default is the
neutral "Open Model Index node". `brands/piraitebay.conf` is one example.

Every page shows the tagline at the top followed by a link to Open Model Index (`docs_url`): write
`{omi}` in the tagline where the link should go, otherwise "Powered by Open Model Index" is added.
Donation entries are `ASSET | NETWORK | ADDRESS`, separated by `;` or newlines; they are off by
default, checked (checksums for Bitcoin and Litecoin, format for others) and never preset in a brand file.

## Search index (projection)

`<home>/state/search.db` (SQLite FTS5) is derived data. Delete it at any time; it is rebuilt.

- Every `refresh_seconds` (30): `strfry export --since=<last refresh - 960 s>`, insert unseen ids.
  Dedup by id makes same-second events safe.
- Then compare `strfry scan --count` (OMI kinds) with the projection. A difference (old-timestamp events
  arriving by sync or import, events removed with `omi remove`) triggers a full reconcile.
- A full reconcile also runs when `deny-ids.txt` changes, when the index is missing or from an older schema,
  and every `reconcile_seconds` (600) to catch an add and a removal that cancel out in the count.
- Full reconcile streams the whole export, adds missing events and deletes events that are gone.
  Ids in `deny-ids.txt` are never shown even if still present in strfry.
- Every event is re-checked with `omi_validate.validate_event` before indexing; failures are counted but
  never shown. Signatures are verified by strfry on every admission path and not re-checked here.

## Safety and limits

Binds 127.0.0.1 by default; put Caddy in front for TLS. GET and HEAD only (405 otherwise). Headers: strict
CSP (`default-src 'none'`, own CSS and JS only), `nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`.
Query text is cut to 256 characters and turned into quoted FTS terms (no FTS syntax from users), at most
200 pages, SQL work is aborted after `query_timeout` seconds, at most `max_connections` concurrent requests,
15 s socket timeout. No cookies, no tracking, no third-party assets; the access log has no client addresses
unless `log_clients = true` (`X-Forwarded-For` is used for that only with `trust_forwarded = true` and a
loopback peer). Snapshot downloads serve only regular files in the snapshot directory whose names match
`omi-snapshot-<UTC stamp>.{jsonl,jsonl.gz,manifest.json}`; symlinks are refused.

## Demo and tests

```sh
OMI_STRFRY=/path/strfry OMI_NAK=/path/nak sh node/web/demo.sh --brand node/web/brands/piraitebay.conf
python3 -m unittest node/tests/test_web.py                       # no tools needed
OMI_STRFRY=... OMI_NAK=... python3 -m unittest node/tests/test_web_strfry.py
```

The demo creates a temporary node, publishes `node/examples`, 48 synthetic listings, a withdrawal, a
supersession and third-party labels (signed by a second key and imported), exports a snapshot and starts
the UI on 127.0.0.1:18580. Screenshots from the demo are in `node/tests/web/screenshots/`.
