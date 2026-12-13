# Admission rules for automatic import (2026-12-13)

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
| robots-disallowed | The source's robots.txt disallows the request the record needs. |
| unverifiable-lead | A lead that names no package the source can confirm. |
| no-upstream | The upstream repository or revision does not exist. |
| locator-mismatch | A locator does not match the files it claims to point to. |
| locator-conflict | Another current listing gives the same locator different files. |
| duplicate-files | Another current listing already lists exactly these files. |
| duplicate-in-run | The same package appears twice in one run; the first is kept. |
| duplicate-key | The source lists the same key twice with different content. |
| superseded-identity | A newer record from the same source replaces this one. |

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
- `pirateface` (off by default, never publishes on its own): robots.txt disallows `/api`, the
  only place its file lists and infohashes are published, and its terms state no reuse terms for
  its metadata. Its sitemap now lists model pages, but those pages load their data from `/api`,
  so there is no compliant path. With the source on, leads are rejected as `robots-disallowed`
  and checked again each run.

## Corrections of this node's own listings

A correction only adds a field the upstream documents to a listing this node signed: the base
model of a quantized package (`lineage`) or the publication date (`published-date`). The package
itself (`content_identity`) is identical. That is objective, so a publish run admits it under the
same rules as a new record and the corrected listing supersedes the old one, once. A date is only
added to a listing that has none and never replaced by a later one. If the source needs review,
the correction waits with it, and an approval then counts only for the same base model and date.

## Questions only the owner can answer

1. Pirate Face: ask Pirate Face (the contact its terms name, @ThePirateFace on X) "May an index
   read /api/torrents automatically, within a request budget, and may it republish the file
   paths, SHA-256 hashes and infohashes as facts under a license such as CC0 or ODC-By?" Until
   then Pirate Face stays off.
2. Gated upstream repositories: "Should OMI list packages whose upstream requires sign-in or
   accepting terms, using only facts visible without signing in?" Today they are rejected
   (`upstream-gated`); 0 records were affected in the reproduced queue.
3. Withdrawals: `omi ingest reconcile --apply --withdraw-invalid` withdraws this node's own
   listings that are objectively invalid. "Run it on pirAItebay after reading the dry-run
   report?" It is never run automatically.
