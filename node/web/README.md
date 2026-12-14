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
| `/` | search box, the Get filter (All, Magnet, IPFS, Torrent file, Direct as plain links, `?get=`), and Latest models: models by upstream publication date, newest first |
| `/search?q=...` | one result per model (see Model grouping). Full-text search on model name, title, publisher, description and other fields; filters `format`, `license`, `quantization`, `get` (one of `magnet`, `ipfs`, `torrent` (an HTTPS `.torrent` file), `https` (a direct download that is not a `.torrent` file); the Get links below the search bar), `mech` (`magnet` = `v1` or `v2`, `v1`, `v2`, `ipfs`, `https`, any of; kept for links and the API), `author` (hex pubkey), `publisher`, `sort` (relevance by default; `recent` = Newest, `size`, `title`), `show=all`, `page`. A 64-hex query matches an event id, author, any declared file or manifest sha256; 40-hex an infohash; `btmh:1220...` a v2 hash; a pasted magnet link, `ipfs://` URI or CID its listing. |
| `/browse` | facet counts and all models, newest first by publication date, paginated |
| `/model/<id>` | one model: name, one line of key facts (publisher, packages, size, license, format), then the download options per package (warnings above them), then details per package (full links, revision, license, files, signed listings). `<id>` is `<host prefix>/<owner>/<name>` (for example `hf/...`), `u/<sha256 of the normalised upstream URL>` or `id/<event id>` |
| `/listing/<id>` | detail: fields, locators, files, claims, withdrawal, supersession, related and claimed-interchangeable packages, raw event |
| `/snapshot` | "Download the index": newest `omi export` in `<home>/snapshots`, with verify and import instructions; files served from `/snapshot/files/<name>` |
| `/connect` | relay address, `omi peer add`, Nostr kinds, JSON API |
| `/about` | node name, public relay URL (if configured), NIP-11 from the local relay, counts, peer count, how to read the site, a link to Why open weights matter (`why_url`) |
| `/help/download` | "How to download a model": which method to try first, one short section per method (Magnet, IPFS in the browser, IPFS app, Torrent file, Direct), sizes and very large files, and how to check a download. Linked from every download area and the footer; `/help` redirects here |
| `/run` | why to run a node, a link to the setup guide (`guide_url`), this node as a starting peer |
| `/support` | the operator's donation addresses, only when `donate_enabled` is on and at least one address is valid; otherwise a redirect to `/run` |
| `/api/models`, `/api/model/<id>` | model-level search and model pages as JSON |
| `/api/search`, `/api/listing/<id>`, `/api/about` | record-level JSON, one entry per signed listing (unchanged) |

## Publication dates and order

- A listing's date is its signed `["published", unix_seconds, basis]` tag (SCHEMA.md section 2), read by
  `omi_validate.published_at()`: absent, repeated, malformed, or later than the event's `created_at` or the
  current time by more than 900 seconds means unknown. `created_at` (signing time) and indexing time are never
  used as a publication date or as a fallback for ordering.
- A model's date is the earliest known date among its visible listings, so a later copy, mirror or rediscovery
  of an old model is not new. Shown as "Published YYYY-MM-DD" on the model page and in a Published column on
  wide screens. An unknown date is "date unknown" on the model page and an en dash (with the hidden words "date
  unknown" for screen readers) in result rows; the narrow layout leaves it out, and the Published column is left
  out when no model in the result set has a known date.
- Latest models, Browse, the Get filter and the Newest sort all use one order: known dates newest first, then
  unknown dates, then by name. Search keeps relevance as its default, with the same date as the tiebreak.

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
  neutral note next to that package's download options. No warning is coloured red. In result rows any warning
  or note about an option turns that method into a menu that shows the warning before any link (see Get).
- Related packages share at least one declared weight digest (not transitive). "Matching declared package"
  means both complete file lists are identical. Neither is called interchangeable. Only a
  `package_equivalence` label makes that claim, and the page names its signer and whether the signer is in
  the operator's `trusted_verifiers` list.

## Model grouping

Search, recent and browse show one row per model. The grouping is derived by the node from tags inside each
signed listing; nothing is republished, and `/listing/<id>` and `/api/search` stay record-level.

- A listing whose `r` is a repository URL on a host in the upstream host table (`UPSTREAM_HOSTS` in
  `omi_web.py`; Hugging Face is the first entry) belongs to that repository's group, with that host's case rule
  (Hugging Face: owner and name compared case-insensitively). Each entry gives the host, the owner/name path
  pattern, the reference scheme (`hf:`), the case rule and the display name used in "Upstream: ... on <name>".
- Any other https `r` URL with a path groups with every listing whose `r` normalises to the same host and path
  (`u/<sha256>`): host lowercased; query, fragment, trailing slashes and `.git` removed; path case kept. The page
  shows "Upstream: <host/path> on <host>". An `r` without a path groups nothing.
- The claimed `publisher` text does not decide the group. Different repositories (so
  different publishers and different sizes) are different groups. Titles are never compared.
- If the listing contradicts itself (an `imported_from` `hf:` id naming another repository, or different full
  revisions in `r`, `revision` and `imported_from`), it is its own group.
- A quantized package joins its base model's group only when it has exactly one `base_model` tag naming a
  repository on the same host by the same owner, has a `quantization` tag or a quantized format (gguf, gptq, ...),
  and its repository name is the base name plus format suffixes only (`Qwen3-0.6B-GGUF`). Otherwise the
  `base_model` claim is shown as "derived from" and the package keeps its own group.
- Any other listing is its own group. Grouping is only a display convenience: for every host, listings by
  different signers never become one package.
- Inside a group, listings are one interchangeable package only when their complete declared file lists are
  identical, or a confirmed `package_equivalence` label by a `trusted_verifiers` key links them. Shared weight
  digests never do.
- Groups are formed before filtering: a model matches when any of its listings matches; counts, facets, sorting
  and pages are per model. Withdrawn and superseded listings never appear as download options.
- Result rows have six columns: Model, Publisher, Format, Size, Published, Get. Model takes the free width; the
  short columns have fixed widths and clip long values with the full value in a title. Format is the declared
  format, or for a `mixed` or missing format tag the weight formats derived from the declared file list (files
  with role `weights`, or every file when no roles are declared; the file extension, with `pth` as `pt`;
  README, LICENSE, config, tokenizer, text, JSON and similar files ignored; unknown extensions shown as they are,
  clipped). An en dash when nothing can be derived. The model and listing pages use the same rule; the Format
  facet and filter keep the declared tag (`mixed` is shown as "mixed formats").
- Download labels are the same everywhere: "Magnet" (a magnet link built from `x`/`btmh`; never called a
  torrent), "Torrent file" (an HTTPS `download` URL whose path ends in `.torrent`), "IPFS" (`ipfs://`) and
  "Direct" (any other HTTPS `download` URL).
- The Get column has one entry per method ("Magnet", "IPFS", "Torrent file", "Direct"), never one combined link.
  The model name opens the model page. One rule decides each entry (`row_options`): the options are the method's
  choices after merging equal complete content addresses (the same rule as the model page). The entry is a
  direct link only when there is exactly one option, no security warning or signer's note applies to it, it is
  not an IPFS gateway download over 5 GiB, every signer of the model carries it, and the group is not truncated
  (over 200 listings). For IPFS it also needs a package with exactly one file needed to run it (every declared
  file except documentation and licence texts; config, tokenizer and mmproj files count as needed) and the same
  declared file list in every listing that carries the CID. Direct links: the canonical magnet link (content
  address only, plus `dn`; no signer-supplied `tr` or `ws`), that one file on the first configured IPFS gateway
  (or the CID itself), or the validated HTTPS URL. Every link text and menu button shows its size ("Magnet 15.8
  GB", " · very large" above 5 GiB); the Size column keeps the model's range. A direct IPFS link has a small menu
  beside it with the other gateways and "IPFS app (if installed)". With `ipfs_gateways = none` IPFS links are
  native `ipfs://` links. The Get column header links to `/help/download`, whose "From the search results"
  section explains the column. After a magnet link is clicked, `copy.js` adds a line to that row: "Nothing
  happened? You need a BitTorrent app: How to download".
- Otherwise the entry is a menu: a native `<details>` that opens in place without a page load (click, Enter or
  Space; `copy.js` adds Escape, and a press outside an open menu closes it without activating what is underneath).
  Its panel floats over the rows below, anchored right on
  wide screens and spanning the row on narrow ones. A third-party warning puts a bordered note at the top of the
  panel, before every link. Then one line per option (first 10; the rest are counted and left to the model page):
  its grounded name, size, signers when the model has several, any warning or note, then its links (for an IPFS
  folder with several needed files: the whole package as `.tar` first, then "Main file only", per signer when
  the signers declare different file lists, with the largest declared size shown); last, "All
  details" opens that method's section of the model page.
- On the model page each method has its own section of choices, numbered from 1 within the section. Options are
  one choice only when their complete content addresses are equal (every BitTorrent `xt`, v1 and v2, or the CID);
  overlap is not enough, so a signer cannot pair someone else's v1 infohash with a v2 hash of its own. The link of
  a choice is rebuilt from that address alone (plus our `dn`), so no signer's other parameters stand in for
  another's. The choice names every signer and shows every warning or note any of their listings carries, before
  the link. Identical file lists alone never merge options across signers. "N packages with different files"
  counts packages after joining those with an equal content address.
- Each choice is described only from signed data: format, quantization (tag, or the quantizations found in .gguf
  file names: "all 6 quantizations (...)" or "Q4_K_M only"), file count and main file. When a section has several
  choices, each is named by the words of its own signed title (else the start of its description) that its
  siblings do not share; if that does not tell them apart, the section says "N different packages, see Package
  details". The listing links are in Package details.
- Several links of one listing for the same method (mirrors, several CIDs) are one package row: the first link
  as usual, then "Also: 2 · 3 · 4", the rest folded. Each number is built from its own validated locator; for
  IPFS it opens the main file (or the CID) on the first gateway, and every option is on the listing page.
- Every signed value shown as text (titles, publishers, formats, quantizations, licenses, file names, warnings,
  notes, filter labels, signer labels) is wrapped in `<bdi>`, and headings and descriptions that hold only one
  signed value get `dir="auto"`, so right-to-left text cannot reorder the words around it.
- The large-file note ignores undeclared sizes; if no size is known it says "Some files are very large."
- `node/tests/test_web_guard.py` fails if `omi_web.py` or `style.css` names an archive, source, publisher or
  model from `catalog/` outside comments, or holds a 64-hex literal. `node/tests/browser/overflow.mjs` checks for
  horizontal overflow on the synthetic pages at 320, 390, 600, 820, 1100, 1280 and 1920 px with the row menus
  open (`OMI_BROWSER_LAUNCHER=<module>` names a vetted launcher exporting `launchBrowser`; skipped without one).
  `node/tests/browser/interact.mjs` clicks the row links and menus on a running node (for example one started by
  `node/tests/browser/disposable_node.py`): external `magnet:` requests are seen through the DevTools protocol,
  every non-local request is answered locally with 204, so nothing is downloaded.
- The pages are data-driven: no model, publisher, archive or listing gets its own code or layout. Unknown formats,
  quantizations and archive ids are shown as signed, shortened with "..." where long. Any signed text may wrap
  anywhere. Lists longer than 10 (choices per method, links per listing, withdrawn listings) show the first 10 and
  fold the rest under "Show N more"; the per-file gateway list stops at 50 and points to the listing page. One
  markup for every width; only CSS changes with the viewport. `node/tests/test_web_synthetic.py` and
  `node/tests/fixtures/web/synthetic-extreme.jsonl` exercise this with synthetic extreme data.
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
- A UnixFS (dag-pb) CID whose listing declares more than one file is a folder. Visible: "Whole package, .tar,
  SIZE" (`?format=tar`, the declared total) and then "Main file only, SIZE" (the largest weights file). Under
  "More ways": every declared file, the folder's file list, and the native `ipfs://` link with the CID and a Copy
  button. Any other CID is linked as is. Each link is shown once per gateway, so the alternatives are visible.
- A link over 5 GiB gets a short "very large" tag beside its size and " (very large)" in its accessible name. The
  IPFS section then has one note under its heading: the size range, that browser downloads often fail above 5 GB
  and that an IPFS app (under More ways) is more reliable, naming BitTorrent only when the model has a magnet
  link. "Most models need every file." is added to that note only when a folder declares more than one weights
  file.
- Gateway links are ordinary navigations to the third-party gateway (`rel="nofollow noopener noreferrer"`).
  The node never fetches, checks or proxies them, and the CSP needs no change.
- Titles are shown exactly as signed. The archive id of `imported_from` is shown as signed, as the source, not the
  publisher.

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
