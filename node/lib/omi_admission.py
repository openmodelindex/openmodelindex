"""Objective admission rules for automated catalog ingestion (Python 3.8+ standard library only).

catalog/ADMISSION.md explains every rule in plain language. In short, a listing indexes public
factual metadata (name, publisher, the license as declared upstream, sizes, hashes and locators
the upstream itself publishes). It never hosts or redistributes weights. Admission therefore
depends on whether that metadata is verifiable, accurate and safe to display, never on how
permissive the weights' license is, and the same rules apply to every source:

- reject: invalid or unsafe data, conflicting or unverifiable identity, duplicates, and what a
  source's robots.txt or terms forbid us to collect. Nothing is stored; the record is checked
  again on every run, so a record that becomes valid is admitted then.
- defer: required evidence is missing (an upstream comparison that is not complete yet, an
  upstream answer that cannot be read now, the request budget). The reason and a next-retry
  time are stored; later runs retry automatically with backoff and admit once the evidence
  appears. No human is involved.
- review: only a genuine permission question a human must answer (a source whose terms for
  collecting its metadata are unresolved, or an importer reason these rules do not know).
- admit: everything else. Cautions without an objective basis (a restrictive or unrecognized
  license, no license file in the package, a derivative or converted package) are recorded as
  notes and never block admission.

Each reason has a code. RULES maps the code to its audit class (a, b, c or d, as in
catalog/ADMISSION.md), its action and the rule in plain words.
"""

import ast
import re
import time

REJECT, DEFER, REVIEW, ADMIT = "reject", "defer", "review", "admit"
STRENGTH = {ADMIT: 0, REVIEW: 1, DEFER: 2, REJECT: 3}

# Backoff for deferred records: 50 minutes, doubling per attempt, at most 7 days. Deferrals caused by
# the request budget or a network failure are retried on the next run without backoff.
BACKOFF_BASE = 3000
BACKOFF_CAP = 7 * 86400
NO_BACKOFF = {"budget", "source-permission"}
MAX_DEFERRED = 50000

RULES = {
    # (a) genuinely disqualifying: rejected, checked again on every run
    "invalid-data": ("a", REJECT, "the source record is malformed, unsafe or internally inconsistent"),
    "not-a-model": ("a", REJECT, "OMI lists models; datasets and other kinds are not listed"),
    "no-package-locator": ("a", REJECT, "no locator identifies exactly this package (for example an IPFS folder "
                                        "shared with other packages)"),
    "contradictory": ("a", REJECT, "the source's files or hashes contradict the upstream publisher"),
    "sizes-inconsistent": ("a", REJECT, "the file sizes do not add up to the package size the source states"),
    "license-conflict": ("a", REJECT, "the source names a license that differs from the one the upstream "
                                      "publisher declares, so the license cannot be shown accurately"),
    "upstream-gated": ("a", REJECT, "the upstream publisher gates access behind accepting terms; OMI does not "
                                    "list ungated copies of gated repositories"),
    "access-restricted": ("a", REJECT, "the source withholds the locator until an account accepts terms; OMI "
                                       "never signs in or accepts terms"),
    "robots-disallowed": ("a", REJECT, "the source's robots.txt forbids the request this record needs; OMI "
                                       "always obeys robots.txt (checked again every run)"),
    "unverifiable-lead": ("a", REJECT, "the lead cannot be matched to the source's public metadata"),
    "no-upstream": ("a", REJECT, "the source names no upstream repository to verify the files against"),
    "locator-mismatch": ("a", REJECT, "the locator the lead gives differs from the one the source publishes"),
    "locator-conflict": ("a", REJECT, "the same locator is already listed with a different file list "
                                      "(contradictory records)"),
    "duplicate-files": ("a", REJECT, "the same file set is already listed under another identity"),
    "duplicate-in-run": ("a", REJECT, "another record in this run has the same package identity"),
    "duplicate-key": ("a", REJECT, "the source lists the same import key twice"),
    "superseded-identity": ("a", REJECT, "this exact package was already replaced by a newer listing on this node"),
    "relayed-restricted": ("a", REJECT, "the record relays another source whose terms OMI has not resolved; a relay "
                                        "is never used to work around a source's restrictions"),
    "source-withdrawn": ("a", REJECT, "the source's own author withdrew the statement (NIP-09 deletion); a listing "
                                      "this node derived earlier stays as history and is checked like any other"),
    # (b) incomplete but fixable: deferred with a stored reason, retried automatically
    "origin-unverified": ("b", DEFER, "the comparison with the upstream publisher has not confirmed every file yet"),
    "hash-incomplete": ("b", DEFER, "some files are not compared by SHA-256 yet"),
    "upstream-incomplete": ("b", DEFER, "the upstream check could not be completed"),
    "upstream-unchecked": ("b", DEFER, "the upstream facts were not checked"),
    "upstream-unreadable": ("b", DEFER, "the upstream revision cannot be read now"),
    "hash-missing": ("b", DEFER, "a file has no SHA-256 or size"),
    "license-missing": ("b", DEFER, "no license statement could be read"),
    "source-pending": ("b", DEFER, "the source has not approved this entry yet"),
    "held-other": ("b", DEFER, "the source could not confirm this lead now"),
    "budget": ("b", DEFER, "the request budget or a network failure stopped the check; tried again next run"),
    "source-permission": ("b", DEFER, "the source has not granted permission to reuse its catalog; held "
                                      "automatically for the whole source and checked again every run, until the "
                                      "operator records the grant (catalog/ADMISSION.md)"),
    # (c) cautions without an objective basis: recorded as notes, never block admission
    "license-restrictive": ("c", ADMIT, "the license is shown as declared; its terms are not a reason to hold"),
    "license-terms": ("c", ADMIT, "the archive's license conditions are shown through the declared license"),
    "license-archive-differs": ("c", ADMIT, "the archive names the license differently; the listing shows the "
                                            "upstream publisher's license"),
    "no-license-file": ("c", ADMIT, "no license file in the package; OMI does not redistribute weights, so this "
                                    "is not needed to index public metadata"),
    "converted": ("c", ADMIT, "a converted package, listed as converted with its base model"),
    "partial-package": ("c", ADMIT, "the package holds some of the upstream files; the listing states its own "
                                    "file list"),
    "file-list-partial": ("c", ADMIT, "the full file list does not fit one event; the listing says so "
                                      "(files_complete false)"),
    "derivative": ("c", ADMIT, "a derivative of another model; the base model's license is its publisher's matter"),
    "earlier-revision": ("c", ADMIT, "an earlier upstream revision; the listing names its revision"),
    "correction": ("c", ADMIT, "the source record changed; the new listing supersedes this node's own listing"),
    "other-author-listed": ("c", ADMIT, "another author lists this import key; this node lists its own record"),
    "lineage": ("c", ADMIT, "the upstream states the base model; a corrected listing supersedes this node's own"),
    "published-date": ("c", ADMIT, "the upstream documents a publication date; a corrected listing supersedes "
                                   "this node's own"),
    "source-not-auto-publish": ("c", ADMIT, "eligible, but the operator limited OMI_INGEST_AUTO_PUBLISH"),
    "review-mode": ("c", ADMIT, "eligible; review mode never publishes"),
    "source-terms": ("c", ADMIT, "the source-level rule applies (see source-review-only)"),
    # (d) a true permission question for a human
    "source-review-only": ("d", REVIEW, "the terms for collecting this source's metadata are unresolved; a human "
                                        "decides (catalog/ADMISSION.md)"),
    "importer-review": ("d", REVIEW, "an importer reason these rules do not know; a human decides"),
}

# Codes of earlier versions, kept so old queue and summary files can be read.
LEGACY = {"license": "license-restrictive", "no-license-file": "no-license-file", "upstream-check": "origin-unverified",
          "incomplete-files": "hash-missing", "changes-existing": "correction", "locator-listed": "locator-conflict",
          "same-files-listed": "duplicate-files", "held": "held-other", "gated": "upstream-gated",
          "conversion": "converted", "deferred": "budget"}


def rule(code):
    return RULES.get(code) or RULES.get(LEGACY.get(code, "")) or RULES["importer-review"]


def action(code):
    return rule(code)[1]


def decide(codes):
    """The strongest action among the codes (reject > defer > review > admit)."""
    out = ADMIT
    for c in codes:
        a = action(c)
        if STRENGTH[a] > STRENGTH[out]:
            out = a
    return out


# ---------------------------------------------------------------- importer texts to codes

# Review reasons from the importers (Record.review). Order matters: the first match wins.
REVIEW_TEXT = [
    (r"license class", "license-terms"),
    (r"not in the importer's permissive list|conditional or unknown license|not a permissive", "license-restrictive"),
    (r"^converted by", "converted"),
    (r"gated", "upstream-gated"),
    (r"^upstream check incomplete", "upstream-incomplete"),
    (r"^upstream facts not checked", "upstream-unchecked"),
    (r"^upstream comparison incomplete", "hash-incomplete"),
    (r"^upstream repository has \d+ file|^partial package", "partial-package"),
    (r"^contradictory", "contradictory"),
    (r"contains no license file", "no-license-file"),
    (r"^derived from", "derivative"),
    (r"earlier revision", "earlier-revision"),
    (r"states no reuse license", "source-terms"),
]

LICENSE_DIFF = re.compile(r"^(?P<who>\S+) license (?P<theirs>.+?) differs from Hugging Face (?P<hf>.+)$")


def _hf_license(raw, C):
    try:
        v = ast.literal_eval(raw)
    except (ValueError, SyntaxError):
        v = raw
    return C.license_from_hf(v) if C is not None else None


def code_for_review(text, rec=None, C=None):
    """Code for one importer review reason. rec and C (importer_common) refine license differences."""
    t = str(text)
    m = LICENSE_DIFF.match(t)
    if m:
        if m.group("who") != "6529":
            return "license-archive-differs"   # the listing carries the upstream publisher's license
        hf = _hf_license(m.group("hf"), C)
        ours_known = bool(rec is not None and rec.license_known)
        hf_known = bool(hf and hf[1])
        # Two different custom licenses (a named license and Hugging Face "other") do not contradict each
        # other; a recognized license on either side that the other side does not state does.
        return "license-conflict" if (ours_known or hf_known) else "license-archive-differs"
    for rx, code in REVIEW_TEXT:
        if re.search(rx, t, re.I):
            return code
    return "importer-review"


# Rejections and holds from the importers (the "reject" items of gather()).
REJECT_TEXT = [
    (r"relays .+, whose terms", "relayed-restricted"),
    (r"\(NIP-09 deletion", "source-withdrawn"),
    (r"robots\.txt\b.*disallow|disallows it", "robots-disallowed"),
    (r"accept-first license|accepts the terms|accept_terms", "access-restricted"),
    (r"listing status is", "source-pending"),
    (r"not on Hugging Face; no upstream", "no-upstream"),
    (r"lead infohash .* does not match|infohash .* differs from the magnet", "locator-mismatch"),
    (r"cannot be read from the Hugging Face API", "upstream-unreadable"),
    (r"no license declared|no license in the", "license-missing"),
    (r"not in the public search results|does not list|infohash not found|no repository given", "unverifiable-lead"),
    (r"over the per-run limit|request budget", "budget"),
    (r"repo_type|is not a model", "not-a-model"),
    (r"outside this entry|no package-level|not the \(directory\) row", "no-package-locator"),
    (r"disagrees with Hugging Face|contradictory", "contradictory"),
    (r"duplicate import key", "duplicate-key"),
    (r"sizes do not add up", "sizes-inconsistent"),
]


def code_for_reject(text, hold=False):
    t = str(text)
    for rx, code in REJECT_TEXT:
        if re.search(rx, t, re.I):
            return code
    return "held-other" if hold else "invalid-data"


# ---------------------------------------------------------------- deferred records

def backoff(attempts, code):
    if code in NO_BACKOFF:
        return 0
    return min(BACKOFF_CAP, BACKOFF_BASE * (2 ** max(0, attempts - 1)))


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(ts or 0)))


def deferred_store(state):
    d = state.get("deferred")
    if not isinstance(d, dict):
        d = state["deferred"] = {}
    return d


def waiting(state, key, now):
    """The stored deferral of key when its next retry is still in the future, else None."""
    e = deferred_store(state).get(key)
    if not e or int(e.get("next_retry") or 0) <= now:
        return None
    return {"code": e.get("code") or "held-other",
            "text": "%s; next automatic retry after %s" % (str(e.get("text") or "")[:300], iso(e["next_retry"]))}


def update_deferred(state, src, items, now):
    """Record this run's deferred items of one source (reason, attempts, next retry); forget the
    source's other entries (admitted, rejected, queued or no longer offered)."""
    store = deferred_store(state)
    seen = set()
    for it in items:
        if it.cls != "deferred":
            continue
        seen.add(it.key)
        if getattr(it, "waiting", False):
            continue
        r = (it.reasons or [{"code": "budget", "text": ""}])[0]
        code = r.get("code") or "budget"
        if code in LEGACY:
            code = LEGACY[code]
        e = store.get(it.key) or {"first_seen": now, "attempts": 0}
        if code not in NO_BACKOFF:
            e["attempts"] = int(e.get("attempts") or 0) + 1
        e.update({"source": src, "code": code, "text": str(r.get("text") or "")[:500], "last_tried": now,
                  "next_retry": now + backoff(e.get("attempts") or 1, code), "identity": it.identity,
                  "class": rule(code)[0]})
        store[it.key] = e
    for k in [k for k, e in store.items() if e.get("source") == src and k not in seen]:
        del store[k]
    if len(store) > MAX_DEFERRED:
        for k in sorted(store, key=lambda k: store[k].get("last_tried", 0))[:len(store) - MAX_DEFERRED]:
            del store[k]


def deferred_stats(state):
    by_code = {}
    for e in deferred_store(state).values():
        by_code[e.get("code")] = by_code.get(e.get("code"), 0) + 1
    return {"size": sum(by_code.values()), "by_reason": by_code}


# ---------------------------------------------------------------- reconcile

OUTCOME = {"new-eligible": "admit", "approved": "admit", "staged": "admit", "deferred": "defer",
           "rejected": "reject", "review": "review", "unchanged": "unchanged", "denied": "denied"}


def item_outcome(it):
    """(outcome, main code) of one classified item."""
    out = OUTCOME.get(it.cls, it.cls)
    codes = [r.get("code") for r in it.reasons or []]
    if out == "admit":
        if "source-not-auto-publish" in codes:
            return out, "eligible, source not in OMI_INGEST_AUTO_PUBLISH"
        if it.cls == "approved":
            return out, "approved by the operator"
        if any(c in codes for c in ("correction", "lineage", "published-date")):
            return out, "publish (supersedes this node's own listing)"
        return out, "publish"
    want = {"defer": DEFER, "reject": REJECT, "review": REVIEW}.get(out)
    main = next((c for c in codes if want and action(c) == want), None) or (codes[0] if codes else None)
    return out, main


def published_checks(events, pubkey, items_by_key, validate, check_url, fileset, identity, locators, import_key,
                     kinds=(2003, 7864), label_kind=1985):
    """Objective checks of this node's own current listings. Returns a list of
    {"id", "key", "verdict", "reasons"} where verdict is one of
      ok, superseded-next-run (the source changed; the next run publishes a superseding correction),
      not-offered (the source no longer offers it; still accurate for its revision, kept),
      withdraw (objectively invalid: fails validation, unsafe URL, duplicate of another own listing),
      human (contradicts another own listing about the same locator; a person must choose)."""
    mine = [e for e in events if isinstance(e, dict) and e.get("pubkey") == pubkey and e.get("kind") in kinds]
    labels = [e for e in events if isinstance(e, dict) and e.get("kind") == label_kind]
    gone = set()
    for lab in labels:
        if lab.get("pubkey") != pubkey:
            continue
        tags = [t for t in lab.get("tags", []) if isinstance(t, list) and t]
        claim = next((t[1] for t in tags if t[0] == "l" and len(t) > 1), None)
        res = next((t[1] for t in tags if t[0] == "result" and len(t) > 1), None)
        if claim == "withdrawn" and res == "confirmed":
            gone |= {t[1] for t in tags if t[0] == "e" and len(t) > 1}
    for e in mine:
        for t in e.get("tags", []):
            if isinstance(t, list) and len(t) >= 4 and t[0] == "e" and t[3] == "supersedes":
                gone.add(t[1])
    current = sorted((e for e in mine if e.get("id") not in gone), key=lambda e: (e.get("created_at", 0), e["id"]))
    out, first_ident, by_loc = [], {}, {}
    for ev in current:
        reasons, verdict = [], "ok"
        problems = validate(ev)
        if problems:
            verdict = "withdraw"
            reasons.append("fails validation: %s" % "; ".join(problems)[:300])
        for t in ev.get("tags", []):
            if isinstance(t, list) and len(t) > 1 and t[0] in ("r", "license_url", "download"):
                why = check_url(t[1])
                if why:
                    verdict = "withdraw"
                    reasons.append("unsafe %s URL: %s" % (t[0], why))
        ident = identity(ev)
        fs = fileset(ev)
        if ident in first_ident:
            verdict = "withdraw"
            reasons.append("duplicate of this node's listing %s (same package identity)" % first_ident[ident][:16])
        else:
            first_ident[ident] = ev["id"]
        for loc in sorted(locators(ev)):
            for other_id, other_fs in by_loc.get(loc, []):
                if fs and other_fs == fs and verdict != "withdraw":
                    verdict = "withdraw"
                    reasons.append("duplicate of this node's listing %s (same locator and files)" % other_id[:16])
                elif fs != other_fs and verdict == "ok":
                    verdict = "human"
                    reasons.append("locator %s is also listed by this node as %s with a different file list"
                                   % (loc[:80], other_id[:16]))
            by_loc.setdefault(loc, []).append((ev["id"], fs))
        key = import_key(ev)
        if verdict == "ok":
            it = items_by_key.get(key) if key else None
            if it is None:
                verdict = "not-offered" if key else "ok"
                if key:
                    reasons.append("the source did not offer this record in this pass (no longer listed, or its "
                                   "source was not checked)")
            elif it.cls != "unchanged":
                o, code = item_outcome(it)
                if o == "admit" and it.prev is not None and it.prev.get("id") == ev["id"]:
                    verdict = "superseded-next-run"
                    reasons.append("the source changed this record (%s); a publish run supersedes it" % code)
                elif o in ("reject", "defer", "review"):
                    reasons.append("the source's current record would be %s (%s); this listing stays, as it was "
                                   "accurate for its revision" % (o, code))
        out.append({"id": ev["id"], "key": key, "verdict": verdict, "reasons": reasons})
    return out


def withdrawal_template(label_template, target, reason, now):
    return label_template(target, "withdrawn", "confirmed", "omi ingest reconcile: objectively invalid listing (%s)"
                          % reason[:300], now, "Withdrawn by this node's operator through `omi ingest reconcile "
                          "--apply --withdraw-invalid`: %s" % reason[:600], created_at=now)
