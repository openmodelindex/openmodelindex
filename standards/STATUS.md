# OMI standards status

Status of each open standards question for the OMI event profile (SCHEMA.md pilot draft 0.2). Written 2026-12-11 by the standards workstream. Nothing here has been submitted upstream or published anywhere. Upstream texts are drafts in [drafts/](drafts/).

Each finding is marked **Blocking** (must be settled before OMI events go to relays or clients that OMI does not run) or **Deferrable** (OMI can run a public network of its own relays without it). "Verified" means a local run or a line-by-line reading of current source; "Source" means a primary document; "Assumption" is a judgement.

## Sources and snapshot dates

| Source | Revision read | Date of revision |
|---|---|---|
| github.com/nostr-protocol/nips (README kind table, NIP-01, 09, 32, 35, 62, 66, 67, 73, 77, 94) | master `f6a79e4` | 2026-12-11 |
| github.com/nostr-protocol/registry-of-kinds `schema.yaml` and all open PRs (#3, #12 to #20) | master `204f47c` | 2026-11-02 |
| BEP 9 (magnet, `urn:btmh`), BEP 52 (BitTorrent v2) | bittorrent.org | last modified 2017 |
| dtan (`src/nostr-torrent.ts`, `torrent-tag.tsx`, `hooks/swarm.ts`, `related-torrents.tsx`) | github.com/v0l/dtan `7d7c78c` | 2026-11-20 |
| noStrudel (`src/helpers/nostr/torrents.ts`, torrent views) | github.com/hzrd149/nostrudel `c42f656` | 2026-12-08 |
| applesauce (`packages/common/src/helpers/torrent.ts`) | github.com/hzrd149/applesauce `e9e8cf7` | 2026-10-16 |
| Lighthouse (`internal/nostr/events.go`, `internal/indexer/indexer.go`, `internal/relay/discovery.go`) | github.com/jblemee/lighthouse `667ef28` | 2026-03-05 |
| fiatjaf.com/nostr (khatru, nip77) | pyramid.fiatjaf.com nostrlib master `26892fc` (= Go proxy latest) | 2026-11-09 |
| nostream (`src/handlers/neg-open-message-handler.ts`) | github.com/Cameri/nostream master | 2026-12-11 |
| rust-nostr local relay (`nostr-sdk/src/local_relay/local/inner.rs`), chorus (`src/nostr.rs`), rnostr (`relay/src/session.rs`), nostr-rs-relay README | GitHub master | 2026-12-11 |
| IPIP-0499 UnixFS CID profiles | github.com/ipfs/specs | 2026-03-05 |

Local evidence is under [compat/](compat/) and in the experiment logs quoted below (strfry pinned `e96f967`, nak v0.22.3, khatru `26892fc`, macOS arm64).

## Summary

| # | Question | Finding in one line | Blocking? |
|---|---|---|---|
| 1 | Kind 7864 | Unclaimed today; a separate non-torrent kind is still the right call; do not make `x` optional in 2003 | Blocking only for publishing 7864 to relays OMI does not run |
| 2 | NIP-35 and v2-only | NIP-35 is v1-only by text; hybrid works today; pure v2 needs an amendment that dtan would have to follow | Deferrable |
| 3 | NIP-32 labels | Current usage conforms; withdrawals are invisible to generic clients; refusing NIP-09 is allowed (it is a SHOULD) | Deferrable (one legal item, see 3.4) |
| 4 | `btmh:` `ipfs:` `sha256:` prefixes | No collision with NIP-35 or NIP-73; NIP-73 has hash precedent (blockchain tx ids) but no content-hash entry | Deferrable; register before calling the grammar stable |
| 5 | NIP-66 peer discovery | Possible with self-published kind 30166 and a `t` tag; must stay suggestion-only | Deferrable |
| 6 | NIP-35 clients | dtan, noStrudel and Lighthouse show OMI 2003 listings correctly; they ignore labels and supersedes | Not blocking; two small profile recommendations |
| 7 | Other relay implementations | strfry, nostream, rust-nostr fail loudly; khatru still truncates silently on master; an OMI-side guard fixes it | Blocking for certifying khatru only |
| 8 | Portable snapshots | Export is reproducible only if sorted by (created_at, id) and gzip mtime is fixed | Deferrable; small export change recommended |

## 1. Kind 7864 and whether a new kind is needed

**Finding: 7864 is free.** It is absent from the NIPs README kind table (master `f6a79e4`, 2026-12-11) and from registry-of-kinds `schema.yaml` (`204f47c`, 2026-11-02). None of the open registry PRs (#3, #12 to #20) add it, and a GitHub code and PR search for "7864" in nostr-protocol repositories returned nothing [Source, 2026-12-11]. It is in the NIP-01 regular range (1000 to 9999), so relays store it and never replace it [Source: NIP-01 lines 94 to 99]. The neighbourhood of 2003/2004 (2005 to 2021) is also free, should upstream reviewers prefer a number next to NIP-35.

**Finding: extending kind 2003 to allow a missing `x` would break the most-used client and gain nothing elsewhere.** Ported parsing rules, run on the signed fixtures (`python3 -I standards/compat/client_views.py`, output in [compat/client-views.txt](compat/client-views.txt)) [Verified by source port]:

| Client | Kind 2003 without `x` (IPFS-only, v2-only or HTTPS-only) |
|---|---|
| dtan (`NostrTorrent.fromEvent`, `magnetLink`) | Listed as a torrent with a magnet that has no `xt` (`magnet:?dn=...&tr=<dtan default trackers>`), so a broken download button |
| noStrudel (`validateTorrent`) and applesauce (`isValidTorrent`, 40-hex check) | Hidden |
| Lighthouse (`indexer.go` "Skipping event without info hash") | Not indexed |

NIP-35's text defines `x` as the "V1 BitTorrent Info Hash" and describes 2003 as an index "to construct the magnet link" [Source]. An IPFS-only or HTTPS-only package is not a torrent, so placing it in 2003 is a semantic stretch as well as a display bug. NIPs acceptance criterion 4 ("no more than one way of doing the same thing") argues against a second torrent kind, not against a kind for non-torrent packages [Source: README "Criteria for acceptance"].

Existing kinds that were considered and do not fit a multi-file package: NIP-94 kind 1063 (one file, `url` and `m` expected) and NIP-82 kind 3063 (one software file, required `m`, `version` and platform `f`) [Source: registry `schema.yaml`].

**Recommendation.**
1. Keep kind 2003 exactly as SCHEMA.md 0.2 has it: v1 or hybrid only, `x` required.
2. Keep a separate regular kind for packages without a v1 infohash, and keep the number 7864 to avoid churn. Define it generically ("content-addressed package listing", same tags as NIP-35 plus locator `i` prefixes) so it is useful outside OMI; OMI stays a profile on top via the `omi-v0.2` marker. Draft: [drafts/kind-7864-package-listing.md](drafts/kind-7864-package-listing.md).
3. Register 7864 through a registry-of-kinds PR once the OMI node and one other consumer (the search UI counts as a client) implement it. The registry's bar is low ("Any reasonable event definition can be added") [Source: registry README]. A NIP PR is optional and needs two clients and one relay under the README criteria.
4. Until registration: never publish 7864 to relays OMI does not operate (unchanged from SCHEMA.md).

**Blocking?** Blocking for publishing 7864 events on unrelated public relays. Not blocking for a public network of OMI-run relays, which accept only OMI kinds anyway.

## 2. NIP-35 compatibility and BitTorrent v2

**Findings.**
- NIP-35 is v1-only by text and by every implementation read: dtan accepts `x` only if it matches `^[0-9a-fA-F]{40}$`; applesauce `isTorrentInfoHash` is `/^[0-9a-f]{40}$/i`; Lighthouse's magnet parser accepts 40-hex or 32-char base32 [Verified by source reading].
- v2 was raised during the NIP-35 review (nips PR #1175, jb55, 2024-05-08: "what about v2?"; fiatjaf: "Is anyone using v2?"; jb55 also suggested per-file sha256 in `file` tags). The PR merged 2024-05-22 without v2 [Source].
- BEP 9 defines the v2 magnet as `xt=urn:btmh:<tagged-info-hash>`, the multihash-formatted hex infohash (`1220` + 64 hex for SHA-256), and allows `btih` and `btmh` in one magnet for a hybrid torrent [Source]. OMI's `["i","btmh:1220..."]` value is exactly that string, so a client can build `urn:btmh:` without conversion.
- Hybrid listings work today: all three clients build a working v1 magnet from `x` and ignore the `btmh` `i` tag (dtan shows it as a search chip) [Verified by source port]. The v2 swarm is still reached because a hybrid torrent's v1 and v2 peers share a swarm.
- Open nips PR #2574 "NIP-NT: Torrent Discovery Proposal" (opened 2026-12-07) uses addressable kind 30600 and puts a 64-hex SHA-256 hash of a non-standard (ZION) info dictionary in `x`. It is not BEP 52 and does not touch kind 2003, but it shows that "64-hex in `x`" is already being used with a different meaning. OMI must not put v2 hashes in `x` [Source].
- Other related threads: issue #1864 (Metalink as a multi-protocol alternative, open since 2025-04), PR #1745 (replace kind 2004 comments with NIP-22, open). Neither affects OMI listings [Source].

**Recommendation.** Propose a small, backwards-compatible NIP-35 amendment: optional `["i","btmh:<multihash hex>"]` on hybrid torrents, optional fourth `file` element with the raw file SHA-256, and a lowercase rule for `x`. A second, separately discussable part would let a 2003 event carry only `btmh` (pure v2) with the rule that clients unable to build a v2 magnet hide it. Draft: [drafts/nip-35-amendment.md](drafts/nip-35-amendment.md). Until such an amendment is merged and dtan follows it, v2-only packages stay in kind 7864. Pure v2 torrents are rare; recommend hybrid torrents when OMI tooling ever creates torrents.

**Blocking?** Deferrable. Hybrid and v1 listings are interoperable now.

## 3. NIP-32 labels for attestations and withdrawals

**Findings** [Source: NIP-32 at `f6a79e4`].
- OMI's form conforms: `["L","org.openmodelindex"]` with `["l", claim, "org.openmodelindex"]` (the `l` mark must match an `L` value), and an `e` target. NIP-32 recommends reverse domain notation for namespaces; openmodelindex.org is registered (whois creation 2026-12-11, Hover/Tucows), so the namespace is appropriate.
- Extra tags (`result`, `observed_at`, `method`, `evidence`, `locator`) are not defined by NIP-32 but nothing forbids them; the explanation belongs in `content`, as OMI already says.
- NIP-32 says a relay hint SHOULD be included on `e` tags. OMI makes it optional. Recommend SHOULD in the profile text too (no validator change needed).
- OMI restricts each label to one target (two for `package_equivalence`). NIP-32 allows many. A profile restriction is fine.
- Kind 1985 is regular, so labels are retained and replicated by NIP-77 like listings [Source: NIP-01].
- Generic NIP-35 clients do not read kind 1985 at all (none of dtan, noStrudel, Lighthouse queries it) [Verified by source reading]. A `withdrawn` label therefore hides nothing outside OMI-aware software. Nor do they honour `["e", id, "", "supersedes"]`; both the old and the corrected listing appear.

**NIP-09 interaction.** NIP-09 says relays SHOULD delete events referenced by a kind 5 from the same author [Source, NIP-09 line 31]. Refusing kind 5 is therefore permitted. Accepting kind 5 as a statement while not deleting is not possible with unmodified strfry, which applies deletions on ingest, so the OMI choice (refuse kind 5, use a `withdrawn` label) stands. Consequence to document for users: a withdrawal is honoured by OMI nodes and UIs only.

**3.4 NIP-62 (Request to Vanish).** NIP-62 kind 62 says relays that implement it MUST fully delete a pubkey's events when their URL is tagged, and notes it is legally binding in some jurisdictions [Source: NIP-62]. NIP-62 is optional and OMI's policy rejects kind 62 like any unrelated kind, so OMI relays never see such requests. This is a legal and policy question (erasure requests for personal data), not a protocol one. Recommend: public-node operators handle erasure requests through a documented contact path and local blocklists; consider later whether to accept kind 62 addressed to the node's own URL as a trigger for a local operator action that is never replicated. Flag for the public-launch legal review.

**Blocking?** Deferrable. 3.4 belongs to the legal review that already gates public launch.

## 4. `btmh:`, `ipfs:`, `sha256:` prefixes versus NIP-73

**Findings** [Source: NIP-35, NIP-73, NIP-94 at `f6a79e4`].
- Two NIPs use `["i", "<prefix>:<id>"]`: NIP-35 "tag prefixes" (`tcat`, `newznab`, `tmdb`, `ttvdb`, `imdb`, `mal`, `anilist`) and NIP-73 external content IDs (URLs, `isbn`, `geo`, `osm:way|node|relation`, `iso3166`, `isan`, `doi`, `#hashtag`, `podcast:guid`, `podcast:item:guid`, `podcast:publisher:guid`, `<blockchain>:[chainId:]tx|address`). NIP-73 adds a `k` tag naming the id type; NIP-35 does not.
- None of `btmh`, `ipfs`, `sha256` exists in either list, and no open nips PR proposes them. Open NIP-73 PRs add other id types (Namecoin #2353, Wikidata #2150, git permalinks #1859, podcast medium #2468, NIP references #2102), so extending NIP-73 is an active, accepted pattern [Source, 2026-12-11].
- Precedent for hashes: NIP-73 already has hex hash identifiers (`bitcoin:tx:<txid, hex, lowercase>`, `ethereum:<chain>:tx:<hash>`). NIP-94 uses `x` for a file's SHA-256 and a bare `["i", <torrent infohash>]` with no prefix. Because OMI values are always prefixed, `#i` queries cannot collide with NIP-94's bare infohash values.
- Small ambiguity: NIP-73's URL type is an unprefixed full URL. `ipfs:<cid>` is syntactically a URI with scheme `ipfs`, but it is not the `ipfs://<cid>` URL form, so the two are distinguishable by the `//`. Keep `ipfs:` (no slashes) and say so explicitly.
- Local relays index any `i` value: strfry and khatru answered `#i` queries on all three prefixes (research/CLAUDE-TESTS.md) [Verified earlier].

**Recommendation.** Keep the three prefixes and their grammar (lowercase hex; CIDv1 base32 for `ipfs:`). Propose them to NIP-73 as a "content hashes" group (`sha256:<hex>`, `btmh:<multihash hex>`, `ipfs:<CIDv1 base32>`, and optionally `btih:<40 hex>`), with `k` values equal to the prefix. That gives one registry for prefixes and lets NIP-22 comments target a file hash. Draft: [drafts/nip-73-content-hashes.md](drafts/nip-73-content-hashes.md). OMI listings do not need `k` tags; adding them later is harmless.

**Blocking?** Deferrable for running OMI relays. Settle (accepted, or rejected with OMI keeping its own grammar) before declaring the tag grammar stable (SCHEMA.md section 7).

## 5. NIP-66 for optional peer discovery

**Findings** [Source: NIP-66 at `f6a79e4`, last changed 2026-05-28].
- Kind 30166 (addressable) describes a relay; `d` is the relay URL; indexed single-letter tags include `N` (supported NIPs), `k` (accepted kinds, `!` for refused), `t` (topic), `R` (requirements), `n` (network). Kind 10166 announces a monitor. The NIP says clients MUST NOT require 30166 data and SHOULD NOT trust a single source.
- Open PRs #2241 (restructure tags, add `W` and NIP-32 `l` labels) and #2257 (relay "attributes") would add more filterable fields; both are additive [Source].
- Lighthouse already uses kind 30166 for relay-to-relay discovery, but with non-NIP-66 tags (`r`, `name`, `nip`) and JSON content [Verified by source reading]. Any OMI query for 30166 will see such events and must filter.
- Open PR #2314 proposes a self-declared relay manifest (kind 10100) with a retention horizon, which would suit OMI's "retain history" requirement if it lands [Source].

**Smallest safe design** (OMI-internal, optional, not an upstream proposal): a node operator may publish one self-description of their own relay as kind 30166 with `d` = their public `wss://` URL, `["N","77"]`, `["k","2003"]`, `["k","7864"]`, `["k","1985"]`, `["t","omi-v0.2"]`. Discovery is an explicit operator command that queries already-configured peers for `{"kinds":[30166],"#t":["omi-v0.2"]}`, checks each candidate's NIP-11 document and a bounded test query, and prints suggestions. It never adds peers automatically, never connects to discovered URLs during normal sync, and ignores events without the OMI topic. Storing 30166 would require OMI relays to accept that one kind with a size cap. Details: [drafts/omi-peer-discovery-nip66.md](drafts/omi-peer-discovery-nip66.md).

**Blocking?** Deferrable. Explicit peer lists already work; this is a convenience.

## 6. Existing NIP-35 clients and OMI kind 2003 events

**Findings** (port of each client's parser applied to the signed fixtures; [compat/client-views.txt](compat/client-views.txt)) [Verified by source port, not by running the clients]:
- Valid OMI 2003 listings (v1 or hybrid) display correctly in dtan, noStrudel and Lighthouse: title, size, files, working v1 magnet. The 4-element `file` tag is read as name and size. Lighthouse reads OMI's `["size", bytes]` as total size.
- dtan shows unknown `i` and `t` tags as search chips without the prefix (`#omi-v0.2`, `#1220...`, `#<sha256>`). Without a `tcat` tag dtan uses the first three `t` tags as the category path, so OMI listings would be filed under `omi-v0.2`.
- dtan and noStrudel insert their own default public tracker lists into the magnet when an event has no `tracker` tags. dtan.xyz also asks its own server to scrape trackers for swarm statistics of displayed infohashes. OMI's "do not contact trackers automatically" rule therefore holds for OMI software only.
- None of the clients reads kind 1985 labels or the `supersedes` link (see 3).
- Kind 7864 is never requested by any of them (all filter `kinds: [2003]`).
- No client code was executed and nothing was published to any public relay.

**Recommendations** (profile guidance, no validator change): include `["i","tcat:ai,model,<task>"]` on every 2003 listing so generic clients file it sensibly; document that third-party torrent clients will add public trackers and ignore withdrawals.

**Blocking?** Not blocking.

## 7. Independent relay implementations and NIP-77

**NIP-77 text.** A relay that will not process a query too large SHOULD answer `NEG-ERR` with reason prefix `blocked` ("Relays can optionally reject queries that would require them to process too many records") [Source: NIP-77 lines 62 to 65]. Silent partial answers are not described as an option. NIP-67 (merged 2026-06-06) adds an optional EOSE `finish`/`more` hint for ordinary REQ paging, which helps OMI's REQ-based checks but does not apply to NIP-77 [Source].

| Implementation | NIP-77 | Behaviour when the matching set exceeds its cap | Evidence |
|---|---|---|---|
| strfry `e96f967` | yes | full-database sync uses a precomputed tree, no cap; filtered sync over `maxSyncEvents` returns `NEG-ERR blocked: too many query results` | Verified (research/experiments/claude/results/limits.txt L3) |
| khatru (fiatjaf.com/nostr master `26892fc`, 2026-11-09) | yes | caps the session at `maxQueryLimit × 20` and reconciles the truncated set as if complete | Verified again today, see below |
| nostream (master 2026-12-11) | yes | queries `maxEventsPerSession + 1`; if exceeded returns `NEG-ERR blocked: this query is too big` | Source reading |
| rust-nostr local relay (nostr-sdk) | yes | sentinel item ("One sentinel item distinguishes an exact fit from a truncated oversized query"); default 50,000 items | Source reading |
| chorus | yes (config `enable_negentropy`) | loads all events matching the filter subject to its scraping rules; no cap seen | Source reading only |
| rnostr | handles NEG-* messages (extension; "reconciliation unsupported" when off) | not determined | Source reading only |
| nostr-rs-relay | not supported (no NIP-77 in README or code) | n/a | Source reading |

**Khatru truncation, measured.** The cap was introduced in commit `91548fa` (2025-12-01, "set max negentropy limit to 20x the default max limit"). `khatru/relay.go` `UseEventstore` still sets `maxLimit = maxQueryLimit * 20` for negentropy sessions and `startNegentropySession` builds the vector from that truncated query. Commits since (session limits `2f08fd1` 2026-10-24, input guards 2026-10-16) did not change this. Master HEAD equals the version pinned in research, so it is **not fixed upstream** as of 2026-12-11.

Rerun today with a minimal khatru build (scratch experiment, ports 18601 to 18602, 150 synthetic 0.2 events):

```
baseline: khatru -limit 5 (cap 100); strfry sync --dir down: exit=0, strfry holds 100 of 150
    Set reconcile complete. Have 0 need 100
guarded: same, plus OnRequest count guard: exit=1, strfry holds 0 of 150
    Got NEG-ERR response from relay: ["NEG-ERR","N","blocked: too many query results (150 > 100)"]
guarded, -limit 10 (cap 200): exit=0, strfry holds 150 of 150
nak sync khatru(limit 5) -> strfry: exit=0, strfry holds 100 of 150        (silent)
nak sync khatru(limit 5, guard) -> strfry: exit=1, holds 0 of 150
    relay returned a NEG-ERR: blocked: too many query results (150 > 100)
```

The guard is eleven lines in the embedding program: an `OnRequest` hook that, when `khatru.IsNegentropySession(ctx)` is true, calls the store's `CountEvents(filter)` and rejects with `blocked:` if the count exceeds the cap. It needs no change to khatru. Caveats: counting costs an extra index scan, and an event written between the count and the query could still be dropped; the proper fix is upstream (query cap+1 and fail, as nostream and rust-nostr do). Source and script: [compat/khatru-guard/](compat/khatru-guard/). Draft issue text: [drafts/khatru-negentropy-truncation-issue.md](drafts/khatru-negentropy-truncation-issue.md). The upstream repository is hosted on a NIP-34 git server (pyramid.fiatjaf.com), so the issue would be filed as a NIP-34 issue event, not on GitHub; the archived github.com/fiatjaf/khatru is not the place.

OMI's own sync uses `strfry sync --dir=both` with no filter (node/lib/omi_cli.py), which sends `{}`; against a khatru peer that filter is capped like any other.

**Blocking?** Blocking only for listing khatru (or anything built on it, such as Haven) as an OMI-compatible implementation. Not blocking for strfry-based nodes. A future Go node can ship the guard from day one.

## 8. Portable index snapshots over BitTorrent and IPFS

**Findings** [Verified locally, ports 18611 to 18613].
- `strfry export` iterates the created_at index (`cmd_export.cpp`, `dbi_Event__created_at`) and re-serializes every event in its own key order, so the same event set exported from three nodes, filled in different orders and with differently formatted input JSON, gave byte-identical files when all timestamps were distinct (300 events: raw SHA-256 `7be41c91...` on all three).
- With same-second events the order follows insertion order: 20 events with one timestamp, published in opposite orders to two nodes, gave different raw export hashes in each of two runs. Sorting lines by (created_at, id) made them identical every time. Hashes differ between runs because the test key is random; see [compat/snapshot-repro/results.txt](compat/snapshot-repro/results.txt).
- `omi export --gzip` uses Python's `gzip.open`, which writes the current time into the gzip header. Two compressions of the same input differed; with `mtime=0` they were equal.
- The snapshot manifest contains `created_at`, so it is never reproducible; that is fine as long as the content identity is the JSONL hash.
- IPFS CIDs depend on chunking and DAG layout; IPIP-0499 (2026-03-05) defines a `unixfs-v1-2025` profile (1 MiB chunks, CIDv1, raw leaves, balanced layout) that makes CIDs reproducible across implementations [Source].
- BitTorrent infohashes depend only on the info dictionary (name, piece length, file layout, piece hashes). A single-file torrent with a fixed name rule and fixed piece length is reproducible with any BEP 52-compliant tool.

**Recommendation.** Canonical snapshot content = uncompressed JSONL, one strfry-serialized event per line, sorted by (created_at, id), newline-terminated. Identity = SHA-256 of that file. Distribute it as a single-file hybrid torrent named `omi-snapshot-0.2-<first 16 hex of sha256>.jsonl` with a fixed piece length rule, and/or on IPFS with the `unixfs-v1-2025` profile. Announce it, if at all, as an ordinary OMI kind 2003 listing with a reserved category (`["t","omi-snapshot"]`), so OMI nodes replicate the pointer with no new kind and NIP-35 clients show a working torrent. Importers never trust the snapshot beyond transport: every event still passes signature and policy checks. Details and an example event: [drafts/snapshot-distribution.md](drafts/snapshot-distribution.md). The export changes (sort, gzip mtime) are requested from the owner of `node/lib/omi_cli.py`; the profile additions are in [proposed-schema-changes.md](proposed-schema-changes.md).

**Blocking?** Deferrable. Current snapshots restore correctly; only cross-node reproducibility is affected.

## What is verified and what is not

- Verified by local runs today: khatru truncation and the OnRequest guard (strfry and nak as clients); strfry export determinism and the same-second exception; gzip header non-determinism.
- Verified by porting parser code (not by running the clients): dtan, noStrudel/applesauce, Lighthouse behaviour.
- Source reading only: nostream, rust-nostr, chorus, rnostr, nostr-rs-relay NIP-77 behaviour.
- Not done: running any third-party client in a browser; any upstream contact; any public relay publication; BitTorrent or IPFS tooling runs for snapshot hashes (no client was installed).
