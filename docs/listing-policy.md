# Public listing and redistribution policy

> **PROPOSAL. Not adopted.** This is a draft for the project owner to accept, change or
> reject. It is written as a policy a public OMI node could publish. Nothing in it is
> legal advice. Every node operator remains free to adopt a different policy for their own
> node; OMI's protocol does not enforce any of this.

**Current behavior:** automatic import uses the implemented
[metadata admission rules](../catalog/ADMISSION.md), not the redistribution-only criteria
proposed below. Those rules can admit restrictive or unknown model licenses. This document
is an optional editorial proposal, not a description of a network-wide or deployed policy.

Each section ends with **Decision needed** where a choice is open.

---

## 1. Scope

This proposal describes a policy a public OMI node could adopt for what it accepts, keeps
and displays. It does not cover other operators' nodes or claim to describe pirAItebay's
deployed policy. openmodelindex.org is a documentation website, not an index node.

An OMI node lists metadata only. It does not host, copy, seed or transmit model files.
That does not remove responsibility for what the listing points to, so the node lists only
what it would be comfortable pointing people to.

## 2. What may be listed

A listing is shown publicly when all of these hold:

1. **Redistribution is permitted.** The package's license, or written permission from the
   rights holder, allows anyone to redistribute the files. Examples that normally qualify:
   Apache-2.0, MIT, BSD, CC-BY-4.0, CC0, OpenRAIL-M variants that allow redistribution.
   Models whose license forbids redistribution, limits it to approved parties, or
   requires each user to accept terms with the publisher before downloading do not
   qualify, even if the weights are widely available.
2. **Evidence is linked.** `license_url` points to the license text or permission at the
   upstream source, for the exact revision listed.
3. **The record is valid** under the current OMI profile (enforced automatically).
4. **It points to a real package.** Placeholder or invented locators are removed.

"Open weights" alone is not permission. The license string in a record is a claim, not
proof; the node does not infer permission from it.

**Automatic catalog import (decided 2026-12-13).** For records the node's own scheduled import
publishes, admission depends on whether the metadata is verifiable, accurate and safe, not on
the weights' license: a listing indexes public facts and does not redistribute the files, and a
restrictive or unknown license is shown as declared. The rules and their reasons are in
[catalog/ADMISSION.md](../catalog/ADMISSION.md). The criteria above remain the proposal for
records from other authors.

**Decision needed:** (a) a list of licenses accepted without review, (b) how to treat
licenses with use restrictions but free redistribution (for example some RAIL and Llama-style
community licenses with attribution or size thresholds), (c) whether to require a
`redistribution_permission` label from a trusted reviewer before display, or accept the
listing author's claim and act on reports.

## 3. What is never listed

- Content that is illegal to distribute in the node's jurisdiction.
- Models or datasets whose purpose is to produce child sexual abuse material, or which are
  known to contain it. Such reports go to the relevant authorities as the law requires.
- Packages known to contain malware, where the listing is not clearly a warning about it.
- Records containing personal information about private individuals (in titles,
  descriptions, URLs or file names).
- Records whose main purpose is spam, advertising, or impersonating a publisher.

**Decision needed:** the node's legal jurisdiction, and the contact point for authorities.

## 4. Warnings and labels

- The node shows signed labels next to listings: security warnings, availability checks,
  origin checks, redistribution reviews, withdrawals. Each label shows who made it and how.
- The node never shows a "safe" badge. Every page that offers download links states that
  model files can contain executable code and that peer-to-peer downloads expose the
  downloader's IP address.
- The operator may decide whose labels to display prominently (for example reviewers the
  operator trusts), but does not hide labels it disagrees with unless they break this
  policy.
- A confirmed `security_warning` from a trusted reviewer moves the listing behind a
  visible warning rather than removing it, unless the package is malware (section 3).

**Decision needed:** whose labels count as trusted for display, and whether security
warnings hide download links or only add a warning.

## 5. Corrections and withdrawals by authors

- A correction (`supersedes`) by the same author replaces the old listing in default
  views; the old one stays reachable from the new one.
- A withdrawal by the listing's author removes it from default search results and marks it
  withdrawn on its own page. The record itself is kept, so history stays verifiable.
- Withdrawal labels from anyone other than the author have no effect beyond being shown.

## 6. Removal requests

Anyone may ask for a listing to be removed from this node. Requests go to a published
contact address and should include the event id and the reason.

| Request type | Handling |
|---|---|
| rights holder says redistribution is not permitted | check the license evidence; if the claim is credible, remove the listing (`omi remove`) and record the reason in `deny-ids.txt`. Tell the requester other nodes are independent |
| personal information | remove promptly, then review |
| illegal content | remove immediately; follow legal obligations |
| security problem | publish or display a `security_warning`; remove if it is malware |
| disagreement with a label or a listing's accuracy | usually no removal; suggest publishing a label or correction |

The node keeps a public log of removals: event id, date and category, without personal
details of the requester. Removals affect only this node; the node does not ask peers to
remove anything, but may tell operators it syncs with.

**Decision needed:** contact address, response times, whether to publish the removal log,
and whether to follow formal notice procedures (for example DMCA in the United States or
the EU Digital Services Act notice-and-action rules) and who handles them.

## 7. Who may publish to the node

Options, from most to least open:

1. accept any valid record from anyone (`allow_authors` empty) and moderate afterwards;
2. accept records from any author, but display only listings from reviewed authors;
3. accept only records from listed authors (`allow_authors` set), with a documented way to
   become one.

This proposal recommends **option 3 for the first public node**, because the pilot has no
rate limiting or review queue. Records from other authors still reach the network through
other nodes.

**Decision needed:** choose an option, and how an author gets added.

## 8. Operator discretion

The operator may refuse, remove or hide any record for reasons not listed here, and will
say so in the removal log where that does not create a legal or safety risk. Other node
operators make their own choices. No operator can compel another to list or delist
anything, and this node does not claim to be the authoritative OMI index.

## 9. Data the public node keeps about visitors

See [privacy-and-security.md](privacy-and-security.md). Proposed commitments: no accounts,
no analytics, no third-party scripts or assets, and server logs containing IP addresses
deleted within a short fixed period.

**Decision needed:** the retention period (proposal: 7 days or less).

## 10. Changes to this policy

The policy is versioned in this repository. Changes are made by commit, with the date, and
apply to future decisions.
