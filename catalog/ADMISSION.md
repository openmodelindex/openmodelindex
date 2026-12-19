# Admission rules for automatic import (updated 2026-12-19)

OMI is a search index. A listing states public facts about a model package: its name, who
publishes it, the license as the publisher declares it, file names, sizes, hashes and where
copies can be found. OMI does not host, mirror or redistribute model weights, and the importer
never downloads them. So whether a record is admitted depends only on whether its metadata is
verifiable, accurate and safe to show. It never depends on the license of the weights: a
restrictive, conditional, unknown or missing license is shown exactly as declared (`NOASSERTION`
when the publisher declares none), and anyone using the weights must follow it.

The same rules apply to every source. They are code, in `node/lib/omi_admission.py`; this file
explains them. `omi ingest reconcile` applies them to everything an earlier version queued,
held, deferred or rejected, and to this node's own published listings.


Owner policy, 2026-12-19: index public factual metadata by default. Pirate Face's robots.txt
and absent catalog reuse terms no longer hold records. NostrFace's public signed metadata and
Bit Face's public API are eligible too. Hugging Face also supplies direct revision-pinned
single-file GGUF/Basalt downloads. Actual access barriers, invalid identities, contradictory
hashes and incomplete evidence still have their existing outcomes. Collection stays bounded
and rate limited. Earlier queue measurements below describe the old policy, not the defaults.

## The four outcomes

| Class | Outcome | What happens |
|---|---|---|
| (a) disqualifying | rejected | Never published. Not stored: every run reads the source again, so a record that becomes valid is admitted then. |
| (b) incomplete | deferred | The reason and a next retry time are stored. Runs before that time do not ask again; after it, the record is checked again. Backoff: 50 minutes, doubling per attempt, at most 7 days. A record deferred only because the run's request budget ran out is retried on the next run. |
| (c) caution | admitted | The fact is recorded as a note in the run summary and shown in the listing where it is a fact (license, conversion, partial package). It never holds a record back. |
| (d) permission | review | Only a question a human must answer. The review queue holds nothing else. |

When a record has several reasons, the strongest wins: rejected, then deferred, then review,
then admitted. A code the rules do not know goes to review, so a new importer message can never
publish something by accident. `omi ingest approve` only answers a review question; it cannot
override a rejection or a deferral.

## Rules

Class (a), rejected:

| Code | Rule |
|---|---|
| invalid-data | The record fails the listing schema (`omi validate`) or the source's own integrity checks. |
| not-a-model | The upstream repository is a dataset or space, not a model. |
| no-package-locator | No locator identifies exactly this package, for example an IPFS folder shared with other entries. |
| contradictory | Two sources give different hashes for the same file. |
| sizes-inconsistent | The declared total size does not match the files. |
| license-conflict | The source and the upstream publisher name two different known licenses. |
| upstream-gated | The upstream publisher requires sign-in or acceptance before showing the files. OMI does not bypass access controls. |
| access-restricted | The source shows the package only after accepting terms. |
| robots-disallowed | Historical reason, retained for old summaries; no longer emitted for Pirate Face. |
| unverifiable-lead | A lead that names no package the source can confirm. |
| no-upstream | The upstream repository or revision does not exist. |
| locator-mismatch | A locator does not match the files it claims to point to. |
| locator-conflict | Another current listing gives the same locator different files. |
| duplicate-files | Another current listing already lists exactly these files. |
| duplicate-in-run | The same package appears twice in one run; the first is kept. |
| duplicate-key | The source lists the same key twice with different content. |
| superseded-identity | A newer record from the same source replaces this one. |
| relayed-restricted | An explicit operator restriction on a relayed source. Public Pirate Face records are no longer restricted. |
| source-withdrawn | The source's own author withdrew the statement (a NIP-09 deletion by the same key). A listing this node made from it earlier stays as history. |

Unsafe URLs are refused by schema validation (only `https` and the listed locator schemes pass),
so they are `invalid-data`. Records a node operator removed or withdrew are never published again.

Class (b), deferred and retried:

| Code | Rule |
|---|---|
| origin-unverified | The upstream facts were not checked yet (first pass, or the upstream did not answer). |
| hash-incomplete | Not every file has been compared by SHA-256 with the upstream yet. Small non-LFS files (at most 10 MiB, never weights) are fetched once to compare them. |
| upstream-incomplete | The upstream answered with an error (404, 5xx, timeout). |
| upstream-unchecked | The source record has not been compared with the upstream yet. |
| upstream-unreadable | The upstream revision cannot be read from its API right now. |
| hash-missing | A file has no SHA-256 anywhere yet. |
| license-missing | The source record has no license field yet. |
| source-pending | The source has not finished checking the package. |
| held-other | The importer held the record for another reason it could not decide. |
| budget | The run's request budget ran out before this record. |
| source-permission | An explicit source-level operator hold. For NostrFace, `OMI_NOSTRFACE_PERMISSION=hold` pauses publication; empty or `granted` allows ordinary admission. |

Class (c), admitted with a note: `license-restrictive`, `license-terms` (conditional or
accept-first license, shown as declared), `license-archive-differs` (the source uses its own
name for the same license), `no-license-file` (no license file in the package; the declared
license is shown), `converted` and `partial-package` (shown in the listing), `file-list-partial`,
`derivative`, `lineage` (base model stated), `earlier-revision`, `correction` (a newer record
of the same package; it supersedes this node's own listing), `published-date`,
`other-author-listed` (another signer lists it too), `source-terms` (the terms of a resolved
source, cited below), and the settings notes `review-mode` and `source-not-auto-publish`.

Class (d), review: `source-review-only` (the source's terms for collecting its metadata are
unresolved) and `importer-review` (an importer message the rules do not know yet).

## Audit of the queue before these rules

Reproduced on 2026-12-13 with the released v0.2.5 code against the real sources, review mode,
on a disposable local relay: 1,343 records queued for a human, 318 rejected, 25 already listed.
A record can have several reasons, so the counts overlap.

| Old reason | Records | Class | Rule now |
|---|---|---|---|
| upstream-check: small files not compared (OpenFace) | 1,004 | (b) | hash-incomplete: small files are now fetched and compared automatically; retried |
| upstream-check: other texts (6529) | 26 | (c) or (a) | license-archive-differs, or license-conflict when both licenses are known |
| source-review-only (OpenFace) | 1,004 | (c) | retired: OpenFace terms resolved (below) |
| no-license-file | 729 | (c) | note; the declared license is shown |
| license (restrictive, conditional or `other`) | 330 | (c) | license-restrictive or license-terms; shown as declared |
| source-not-auto-publish (6529) | 174 | (c) | setting only; publish mode now admits every resolved source by default |
| held (Pirate Face) | 163 | (a) | robots-disallowed; Pirate Face is off by default |
| incomplete-files | 11 | (b) | hash-missing, or file-list-partial (c) |
| lineage | 2 | (c) | lineage correction, automatic |
| published-date (added after v0.2.5) | not in v0.2.5 | (c) | date correction, automatic |
| conversion | 1 | (c) | converted, shown |
| same-files-listed | 1 | (a) | duplicate-files or locator-conflict |
| rejected: dataset | 119 | (a) | not-a-model |
| rejected: shared IPFS folder | 111 | (a) | no-package-locator |
| rejected: no license in the OpenFace record | 84 | (b) | was rejected; now checked with the upstream, NOASSERTION if none |
| rejected: revision not a git commit | 2 | (a) | invalid-data |
| rejected: no license on Hugging Face | 2 | (c) | was rejected; now admitted as NOASSERTION |

Of the 1,343 queued records, none needed a human under the new rules: the only class (d)
reason left is `source-review-only` for Pirate Face, and Pirate Face leads cannot pass
robots.txt.

## The same records under these rules

`omi ingest reconcile` (a dry run) on the same node, the same day, with the default sources
(`6529 openface`) and the normal budget of 600 requests per source and run. Two passes were made;
each wrote nothing, signed nothing and approved nothing (queue and state files byte-identical
afterwards).

| The 1,343 queued records | After pass 1 | After pass 2 |
|---|---|---|
| admitted (would publish) | 215 | 236 |
| deferred: request budget, retried next run | 959 | 937 |
| deferred: upstream answered 404 | 1 | 1 |
| rejected: license-conflict | 4 | 4 |
| dropped: Pirate Face is not enabled | 163 | 163 |
| no longer offered by the source | 1 | 2 |
| left for a human | 0 | 0 |

All records the sources offer (1,528 after pass 2): 247 admitted, 1,041 deferred (1,040 budget),
236 rejected (119 not-a-model, 111 no-package-locator, 4 license-conflict, 2 invalid-data),
4 unchanged. The 27 listings already published: 18 fine, 9 to be superseded by a correction
(publication date or base model); none invalid, none withdrawn.

The budget deferrals are OpenFace records waiting for their small upstream files to be compared
(about 20,000 files over the catalog, each fetched once and cached for good). At 600 requests
an hour a node clears that backlog in roughly 35 to 50 hours with nobody involved; a higher
`OMI_INGEST_MAX_REQUESTS` for the first days shortens it. Each fetch stays at least one second
apart per site.

## Sources and their terms

- `6529` (on by default): the registry files are Apache-2.0. See LICENSING.md.
- `openface` (on by default): resolved on 2026-12-13. robots.txt allows every agent; the home
  page invites anyone to "Sync the complete catalog JSONL" as an independent mirror; the terms
  (page SHA-256 93d14163...) call it "a public editorial index (similar to a bibliography or open
  catalog)" and ask clients not to flood its endpoints. OMI reads catalog.jsonl within its request
  budget, takes only identifiers (repository, revision, infohashes) and confirms every other
  fact with Hugging Face. OpenFace text is never copied. Details in LICENSING.md.
- `pirateface` (on by default): public file lists and infohashes from its API, checked against
  Hugging Face at the stated revision. No source-level permission or robots gate. Actual
  accept-first responses remain `access-restricted`. Discovery uses supplied leads and bounded
  configured repository/search inputs; it is not a complete catalog enumeration.
- `bitface` (on by default): all pages of its public model catalog, then file manifests, sizes
  and v1/v2 locators checked against the pinned Hub revision. A v1 locator is currently required.
- `huggingface` (on by default): 50 recent GGUF repositories plus supplied and configured
  repositories (`OMI_HUGGINGFACE_REPOS`). Only complete single-file GGUF/Basalt downloads are
  emitted, pinned to a commit, path, size and LFS SHA-256. Projectors, adapters, imatrices and
  split shards are excluded. This is a bounded discovery window, not the entire Hub.
- `nostrface` (on by default): read-only signed discovery with the existing signature, author,
  resource and upstream checks. `OMI_NOSTRFACE_PERMISSION=hold` is an explicit operator pause;
  no grant is required for normal public-metadata indexing.

## NostrFace (checked 2026-12-13)

What was verified, read only (no event was sent to any relay):

- Relay: `wss://relay.nostrface.co`. NIP-11 (`Accept: application/nostr+json`): name "NostrFace
  Relay", pubkey `abab7fb1838a7aa61cedb1398107651aba219b79c5835eb0c70b58a676d46742`,
  supported_nips 1, 9, 11, 35, 56 (no NIP-77), version 0.2.0. Its source
  (`server/relay/src/index.ts` in github.com/nostrface/nostrface at 8441f55d) also serves
  `GET /snapshot.json` (a deduplicated view of up to 5,000 model events plus health events) and
  `/stats.json`; both answer on the live relay. The connector uses bounded REQ paging instead,
  because the snapshot leaves out deletions and other statements of the same torrent.
- Indexer key: the same key is the NIP-11 pubkey, NIP-05 `_@nostrface.co` (also `indexer` and
  `nostrface`) at https://nostrface.co/.well-known/nostr.json, and
  `apps/web/public/.well-known/nostr.json` in the repository. It is the only author accepted by
  default (`OMI_NOSTRFACE_AUTHORS`).
- robots.txt: https://nostrface.co/robots.txt allows every agent (`Allow: /`). The relay host
  answers 426 for /robots.txt (no robots.txt; under RFC 9309 no rules).
- Terms (https://nostrface.co/terms, `apps/web/src/pages/Terms.tsx`): the software is MIT;
  NostrFace hosts no weights; publishers are responsible for the metadata they sign; takedown
  notices go to @nostrface on X. Nothing grants or refuses reuse or republication of the signed
  catalog. The MIT license covers the code, not the catalog.
- Content: in a sample of the newest events, about 80% are datasets, and nearly every model event
  says it was imported from OpenFace or from Pirate Face (category tag, content, trackers).

Historical permission status: the source was off and held before 2026-12-19. The current owner
policy above enables public factual indexing; only an explicit operator hold pauses it.
The question to ask NostrFace (draft in [outreach/nostrface.md](outreach/nostrface.md), not sent):
"May OMI read your signed kind 2003 catalog from relay.nostrface.co automatically, within a small
request budget, and republish the identifiers (repository, revision, infohashes, file paths, sizes
and sha256 tags) in its own signed listings that credit your event, and under what terms?"

How records are translated (node/importers/source_nostrface.py): the original event's id, Schnorr
signature, author and SCHEMA.md resource limits are checked first and the event is kept unchanged
under `ingest/nostrface/events`. The fourth item of a NostrFace file tag is a BEP-52 pieces root and
is never used as a SHA-256; only sha256 tags give file hashes, and nothing missing is filled in.
Datasets are `not-a-model`; public records relayed from Pirate Face receive ordinary upstream checks;
trackers, web seeds, params and prose are not copied; the publication date is Hugging Face
createdAt, never the NostrFace created_at. Every record then goes through the same upstream checks
and rules as OpenFace. Deduplication is by torrent locator and file set against every listing on
the node, so a NostrFace copy of a package OMI already lists is `already-indexed`, and the same
locator with other files is `locator-conflict`. The OMI listing is signed by the node and cites
the original as `["source", "nostrface", <event id>, <author>]`.

Dry run on 2026-12-13, review mode, on a disposable node holding a read-only copy of the 1,079
events on wss://piraitebay.com. Two runs read 324 distinct NostrFace events (cap 300, then 50 new
events per run); run 2 also ran `openface`, so NostrFace copies of OpenFace packages met the OpenFace
records of the same run.

| NostrFace events and records | Run 1 (nostrface only) | Run 2 (openface + nostrface) |
|---|---|---|
| events received (with page overlap) / distinct | 700 / 320 | 800 / 353 |
| valid id, signature, author and limits (stored) | 291 | 324 in the store |
| refused before parsing: over 64 KiB or 256 tags | 29 | 29 |
| datasets excluded (`not-a-model`) | 92 (then counted as `invalid-data`, fixed) | 92 |
| relayed from Pirate Face (`relayed-restricted`) | 29 | 29 |
| duplicate of an OMI source (`already-indexed`: same locator and files) | 0 | 203 |
| incomplete (deferred: hash or upstream) | 110 (request budget) | 0 |
| held only for source permission | 60 | 0 |
| NostrFace-only models eligible once permission is granted | 0 | 0 |

Every model in the window that is not from Pirate Face is an OpenFace torrent (170 of 170 in run 1
are in the OpenFace catalog; none is on piraitebay.com yet), so with OpenFace in the same run all
203 are duplicates and nothing new would come from NostrFace. No NIP-09 deletion by the indexer was
in the window. The relay also holds kind 2003 events by other keys (5 of 400 newest, model events
with no relay tag); the author policy does not accept them, and widening it is not proposed.

## Corrections of this node's own listings

A correction only adds a field the upstream documents to a listing this node signed: the base
model of a quantized package (`lineage`) or the publication date (`published-date`). The package
itself (`content_identity`) is identical. That is objective, so a publish run admits it under the
same rules as a new record and the corrected listing supersedes the old one, once. A date is only
added to a listing that has none and never replaced by a later one. If the source needs review,
the correction waits with it, and an approval then counts only for the same base model and date.

## Questions only the owner can answer

1. Pirate Face: resolved by the owner on 2026-12-19. Public factual metadata is indexed by
   default; the old permission question no longer blocks it.
2. Gated upstream repositories: "Should OMI list packages whose upstream requires sign-in or
   accepting terms, using only facts visible without signing in?" Today they are rejected
   (`upstream-gated`); 0 records were affected in the reproduced queue.
3. Withdrawals: `omi ingest reconcile --apply --withdraw-invalid` withdraws this node's own
   listings that are objectively invalid. "Run it on pirAItebay after reading the dry-run
   report?" It is never run automatically.
4. NostrFace: public factual metadata is enabled by the 2026-12-19 owner policy. The old
   outreach draft is retained as history and was not sent.
