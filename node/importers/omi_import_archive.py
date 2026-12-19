#!/usr/bin/env python3
"""Import public model-archive metadata into unsigned OMI 0.2 templates.

    omi_import_archive.py fetch    --source openface|6529|pirateface [--hf] [--selection F | --only X ...]
    omi_import_archive.py convert  --source openface --source 6529 --out DIR [--existing EVENTS --author PK]
    omi_import_archive.py validate FILE.jsonl ...
    omi_import_archive.py diff     --templates FILE.jsonl --existing EVENTS [--author PK]
    omi_import_archive.py labels   --claims claims.jsonl --events SIGNED --out labels.jsonl [--author PK]

Templates are signed and published with `omi publish FILE`. Nothing here signs,
publishes, downloads model weights or talks to a relay. See README.md.
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import importer_common as C  # noqa: E402
import source_6529 as K  # noqa: E402
import source_hf as HF  # noqa: E402
import source_openface as OF  # noqa: E402
import source_pirateface as PF  # noqa: E402
import source_nostrface as NF  # noqa: E402
import source_bitface as BF  # noqa: E402
import source_huggingface as HUB  # noqa: E402
from importer_common import ImportError_, V  # noqa: E402

DEFAULT_CACHE = os.environ.get("OMI_IMPORT_CACHE") or os.path.join(os.path.expanduser("~"), ".cache", "omi-import")
SOURCES = ("openface", "6529", "pirateface", "nostrface", "bitface", "huggingface")


def die(msg, code=1):
    print("omi-import-archive: " + msg, file=sys.stderr)
    sys.exit(code)


def load_selection(a):
    """{source: set(ids)} or None when everything is selected."""
    sel = None
    if a.selection:
        with open(a.selection, encoding="utf-8") as fh:
            doc = json.load(fh)
        sel = {s: set(doc.get(s) or []) for s in SOURCES}
    if a.only:
        sel = sel or {s: set() for s in SOURCES}
        for x in a.only:
            for s in SOURCES:
                sel[s].add(x)
    return sel


def selected(sel, source, ident):
    return sel is None or ident in sel.get(source, set())


def fetcher_for(a, offline=False):
    return C.Fetcher(a.cache, min_interval=a.rate, offline=offline or a.offline, refresh=getattr(a, "refresh", False),
                     timeout=a.timeout, max_requests=a.max_requests)


def write_jsonl(path, items):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for it in items:
            fh.write(C.compact(it) + "\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------- fetch

def latest_6529_path(cache):
    return os.path.join(cache, "6529-commit.json")


def cmd_fetch(a):
    f = fetcher_for(a)
    sel = load_selection(a)
    src = a.source
    if src == "openface":
        data, meta, changed = OF.fetch_fresh(f)
        print("openface catalog: %d bytes, sha256 %s (%s)" % (len(data), meta.get("sha256"),
                                                            "changed" if changed else "unchanged"))
        if a.hf:
            for _, rec, err in OF.parse_catalog(data):
                if err or rec["manifest"].get("repo_type") != "model":
                    continue
                m = rec["manifest"]
                if not selected(sel, "openface", m.get("repo_id")):
                    continue
                try:
                    info = HF.fetch_info(f, m["repo_id"], m["revision"])
                    if a.hf_small_files:
                        _, probs = HF.small_file_hashes(f, m["repo_id"], m["revision"], HF.files_of(info))
                        for p in probs:
                            print("  %s: %s" % (m["repo_id"], p))
                except ImportError_ as e:
                    print("  hf: %s" % e)
    elif src in ("bitface", "huggingface"):
        mod = BF if src == "bitface" else HUB
        data, meta, changed = mod.fetch_fresh(f)
        print("%s catalog: %d bytes, sha256 %s (%s)" % (
            src, len(data), meta.get("sha256"), "changed" if changed else "unchanged"))
        only = sel.get(src) if sel is not None else None
        kw = {"small_files": a.hf_small_files} if src == "bitface" else {}
        for kind, item in mod.gather(f, selection=only, **kw):
            if kind == "reject":
                print("  %s: %s" % (item["id"], item["reason"][:200]))
    elif src == "pirateface":
        data, meta, changed = PF.fetch_fresh(f)
        print("pirateface public search pages: %d bytes, sha256 %s (%s)" % (
            len(data), meta.get("sha256"), "changed" if changed else "unchanged"))
        n = 0
        for kind, item in PF.gather(f, small_files=a.hf_small_files):
            n += 1
            if kind == "reject":
                print("  %s: %s" % (item["id"], item["reason"][:200]))
        print("pirateface items: %d" % n)
    elif src == "6529":
        only = sel.get("6529") if sel else None
        sha, when = K.fetch(f, a.commit, only)
        K.resolve_commit(f, sha)  # cached under the full sha by latest_commit; no extra request
        os.makedirs(a.cache, exist_ok=True)
        C._write_atomic(latest_6529_path(a.cache), json.dumps({"commit": sha, "time": when}).encode("utf-8"))
        print("6529-ai registry at commit %s" % sha)
        if a.hf:
            reg = K.Registry(f, sha, when)
            for e in reg.entries():
                if not selected(sel, "6529", e.get("name")):
                    continue
                try:
                    man = json.loads(f.get(K.raw_url(sha, K.MANIFEST % e["name"])).decode("utf-8"))
                except (ImportError_, ValueError) as ex:
                    print("  %s: %s" % (e.get("name"), ex))
                    continue
                for s in sorted({(x["source"]["repo"], x["source"]["revision"]) for x in man.get("files", [])
                                 if isinstance(x.get("source"), dict) and "repo" in x["source"]}):
                    try:
                        HF.fetch_info(f, *s)
                    except ImportError_ as ex:
                        print("  hf: %s" % ex)
    print("requests: %d, cache hits: %d, not modified: %d, cache: %s" % (f.requests, f.cache_hits, f.not_modified,
                                                                         a.cache))


# ---------------------------------------------------------------- convert

def gather(a, fetcher, sel):
    """Yield ("ok", Record) or ("reject", dict) for every selected source record."""
    for src in a.source:
        if src == "openface":
            if a.openface_catalog:
                with open(a.openface_catalog, "rb") as fh:
                    data = fh.read()
                meta = {"sha256": C.sha256_hex(data), "fetched_at": None}
            else:
                data, meta = OF.fetch(fetcher)
            for line, rec, err in OF.parse_catalog(data):
                if err:
                    yield "reject", {"source": "openface", "id": "line %d" % line, "reason": err}
                    continue
                m = rec["manifest"]
                if not selected(sel, "openface", m.get("repo_id")):
                    continue
                ident = "%s@%s" % (m.get("repo_id"), str(m.get("revision"))[:12])
                try:
                    yield "ok", OF.convert(rec, meta, fetcher, use_hf=not a.no_hf, small_files=a.hf_small_files)
                except ImportError_ as e:
                    yield "reject", {"source": "openface", "id": ident, "reason": str(e)}
        elif src == "6529":
            commit = a.commit
            if not commit:
                p = latest_6529_path(a.cache)
                if not os.path.exists(p):
                    die("no 6529 commit: run fetch --source 6529 first or pass --commit")
                with open(p, encoding="utf-8") as fh:
                    commit = json.load(fh)["commit"]
            sha, when = K.resolve_commit(fetcher, commit)
            reg = K.Registry(fetcher, sha, when)
            for e in sorted(reg.entries(), key=lambda e: str(e.get("name"))):
                if not selected(sel, "6529", e.get("name")):
                    continue
                try:
                    yield "ok", K.convert(reg, e, use_hf=not a.no_hf)
                except ImportError_ as ex:
                    yield "reject", {"source": "6529", "id": str(e.get("name")), "reason": str(ex)}
        elif src in ("bitface", "huggingface"):
            mod = BF if src == "bitface" else HUB
            only = sel.get(src) if sel is not None else None
            kw = {"small_files": getattr(a, "hf_small_files", False)} if src == "bitface" else {}
            yield from mod.gather(fetcher, selection=only, **kw)
        elif src == "pirateface":
            # Bounded public discovery (leads, OMI_PIRATEFACE_REPOS, OMI_PIRATEFACE_QUERIES).
            # Upstream facts at the pinned revision are always needed (Pirate Face gives no sizes), so
            # --no-hf does not apply; those answers are immutable and cached.
            only = sel.get("pirateface") if sel is not None else None
            for item in PF.gather(fetcher, small_files=getattr(a, "hf_small_files", False), selection=only):
                yield item
        elif src == "nostrface":
            # Off by default and read-only: records come from the evidence store that `omi ingest` fills from
            # the relay (source_nostrface.fetch_fresh); every record is checked upstream like the others.
            only = sel.get("nostrface") if sel is not None else None
            for item in NF.gather(fetcher, use_hf=not a.no_hf, small_files=getattr(a, "hf_small_files", False),
                                  selection=only):
                yield item


def created_at_for(a, rec, prev_created=None):
    if a.created_at == "source":
        t = rec.created_at
    elif a.created_at == "now":
        import time
        t = int(time.time())
    else:
        t = int(a.created_at)
    if prev_created is not None and t <= prev_created:
        t = prev_created + 1
    return t


def related_packages(records, node):
    """Listings that share declared weight digests. Never package equivalence (SCHEMA.md section 4)."""
    by_digest = {}
    for r in records:
        for f in r.files:
            if f.get("role") == "weights" and f.get("sha256") and f["size"] >= 1024 * 1024:
                by_digest.setdefault(f["sha256"], set()).add(("run", r.key))
    if node:
        for d, evs in node.digests.items():
            if d in by_digest:
                for eid, title, key in evs:
                    by_digest[d].add(("node", key or eid))
    groups = {}
    for d, members in by_digest.items():
        if len(members) > 1:
            groups.setdefault(tuple(sorted(members)), []).append(d)
    out = []
    for members, ds in sorted(groups.items()):
        sets = {}
        for r in records:
            if ("run", r.key) in members:
                sets[r.key] = frozenset((f["path"], f["size"], f["sha256"]) for f in r.files) \
                    if r.size_matches_files and all(f.get("sha256") for f in r.files) else None
        complete = [s for s in sets.values() if s is not None]
        same = len(complete) == len(members) and len(set(complete)) == 1
        out.append({"members": ["%s:%s" % m for m in members], "shared_weight_digests": len(ds),
                    "state": "matching declared package (claims only)" if same else "related package"})
    return out


def cmd_convert(a):
    if not a.source:
        die("give at least one --source")
    fetcher = fetcher_for(a, offline=a.offline)
    sel = load_selection(a)
    node = None
    if a.existing:
        node = C.NodeIndex(C.read_events(a.existing), author=a.author)
    state = C.State(None if a.dry_run else a.state)
    if a.dry_run and a.state and os.path.exists(a.state):
        state = C.State(a.state)
        state.path = None  # read only

    records, rejected = [], []
    for kind, item in gather(a, fetcher, sel):
        (records if kind == "ok" else rejected).append(item)
    records.sort(key=lambda r: r.key)

    out = {"initial": [], "review": []}
    claims, reasons, notes = [], [], []
    counts = {"selected": len(records) + len(rejected), "rejected": len(rejected), "new": 0, "corrections": 0,
              "unchanged_in_node": 0, "unchanged_since_last_run": 0, "skipped": 0, "initial": 0, "review": 0,
              "partial_file_lists": 0, "manifests_written": 0}
    seen_keys = set()
    manifest_dir = os.path.join(a.out, "manifests") if a.out else None
    for r in records:
        if r.key in seen_keys:
            rejected.append({"source": r.archive, "id": r.key, "reason": "duplicate import key in this run"})
            counts["rejected"] += 1
            continue
        seen_keys.add(r.key)
        if node:
            # A rediscovered package keeps the earliest publication date already stated on the node.
            r.published = C.earliest_published(r.published, C.event_published(node.latest(r.key)))
        try:
            tmpl, info = C.build_listing(r, None if a.dry_run else manifest_dir, a.manifest_base_url)
        except ImportError_ as e:
            rejected.append({"source": r.archive, "id": r.key, "reason": str(e)})
            counts["rejected"] += 1
            continue
        problems = V.validate_event(tmpl, template=True)
        if problems:
            rejected.append({"source": r.archive, "id": r.key, "reason": "invalid template: " + "; ".join(problems)})
            counts["rejected"] += 1
            continue
        if info["files_inline"] < info["files_total"]:
            counts["partial_file_lists"] += 1
            notes.append({"id": r.key, "note": "file list partial inline (%d of %d)%s" % (
                info["files_inline"], info["files_total"],
                "; manifest written" if info["manifest_written"] else "; no manifest published")})
        if info["manifest_written"]:
            counts["manifests_written"] += 1
        fp = C.fingerprint(tmpl)
        prev_ev = node.latest(r.key) if node else None
        st = state.get(r.key)
        supersede, prev_created = None, None
        # Same author already listed this locator under another key: do not add a second listing.
        clash = None
        if node and a.author:
            for loc in V.locators(tmpl):
                k = node.locators.get((a.author, loc))
                if k and k != r.key:
                    clash = k
        if clash:
            counts["skipped"] += 1
            notes.append({"id": r.key, "note": "skipped: locator already listed by this author under %s" % clash})
            continue
        if prev_ev is not None:
            if C.fingerprint(prev_ev) == fp:
                counts["unchanged_in_node"] += 1
                state.put(r.key, fingerprint=fp, archive=r.archive, event_id=prev_ev["id"],
                          author=prev_ev.get("pubkey"), created_at=prev_ev.get("created_at"), status="published")
                continue
            if not a.author or prev_ev.get("pubkey") != a.author:
                counts["skipped"] += 1
                notes.append({"id": r.key, "note": "changed upstream, but the node's listing is by another author "
                                                   "or --author was not given; no correction emitted"})
                continue
            supersede, prev_created = prev_ev["id"], prev_ev.get("created_at", 0)
        elif st is not None and not a.all:
            if st.get("fingerprint") == fp:
                counts["unchanged_since_last_run"] += 1
                continue
            if st.get("event_id") and (not a.author or st.get("author") == a.author):
                supersede, prev_created = st["event_id"], st.get("created_at", 0)
            else:
                counts["skipped"] += 1
                notes.append({"id": r.key, "note": "changed since the last run, but the earlier event id is unknown; "
                                                   "rerun with --existing EVENTS --author PUBKEY to emit a correction"})
                continue
        if supersede:
            tmpl["tags"].insert(len(tmpl["tags"]) - 1, ["e", supersede, "", "supersedes"])
            counts["corrections"] += 1
        else:
            counts["new"] += 1
        tmpl["created_at"] = created_at_for(a, r, prev_created)
        problems = V.validate_event(tmpl, template=True)
        if problems:
            rejected.append({"source": r.archive, "id": r.key, "reason": "invalid template: " + "; ".join(problems)})
            counts["rejected"] += 1
            continue
        out[r.cls].append(tmpl)
        counts[r.cls] += 1
        if r.review_reasons:
            reasons.append({"id": r.key, "title": r.title, "license": r.license, "reasons": r.review_reasons})
        for n in r.notes:
            notes.append({"id": r.key, "note": n})
        claims.append({"key": r.key, "class": r.cls, "claims": r.claims})
        state.put(r.key, fingerprint=fp, archive=r.archive, created_at=tmpl["created_at"], status="emitted")

    summary = {"importer": "%s %s" % (C.IMPORTER, C.IMPORTER_VERSION), "sources": a.source,
               "counts": counts, "rejected": sorted(rejected, key=lambda x: (x["source"], x["id"])),
               "review_reasons": reasons, "notes": notes,
               "related_packages": related_packages(records, node),
               "fetch": {"requests": fetcher.requests, "cache_hits": fetcher.cache_hits}}
    print_summary(summary)
    if a.dry_run:
        return
    os.makedirs(a.out, exist_ok=True)
    write_jsonl(os.path.join(a.out, "initial.jsonl"), out["initial"])
    write_jsonl(os.path.join(a.out, "review.jsonl"), out["review"])
    write_jsonl(os.path.join(a.out, "claims.jsonl"), claims)
    with open(os.path.join(a.out, "summary.json"), "w", encoding="utf-8") as fh:
        summary = dict(summary)
        summary.pop("fetch")  # keep the file deterministic
        json.dump(summary, fh, indent=1, sort_keys=True, ensure_ascii=False)
        fh.write("\n")
    state.save()


def print_summary(s):
    c = s["counts"]
    print("selected %(selected)d: initial %(initial)d, review %(review)d, rejected %(rejected)d" % c)
    print("new %(new)d, corrections %(corrections)d, unchanged in node %(unchanged_in_node)d, unchanged since last "
          "run %(unchanged_since_last_run)d, skipped %(skipped)d, partial file lists %(partial_file_lists)d" % c)
    for rj in s["rejected"][:50]:
        print("  rejected %s %s: %s" % (rj["source"], rj["id"], rj["reason"][:300]))
    if len(s["rejected"]) > 50:
        print("  ... %d more rejections (see summary.json)" % (len(s["rejected"]) - 50))
    for rr in s["review_reasons"][:50]:
        print("  review %s: %s" % (rr["id"], "; ".join(rr["reasons"])[:300]))
    for g in s["related_packages"][:20]:
        print("  %s (%d shared weight digests): %s" % (g["state"], g["shared_weight_digests"], ", ".join(g["members"])))
    if "fetch" in s:
        print("fetch requests %(requests)d, cache hits %(cache_hits)d" % s["fetch"])


# ---------------------------------------------------------------- validate

def check_template(t):
    problems = V.validate_event(t, template=True)
    if t.get("kind") == V.KIND_LABEL:
        if V.tag_value(t, "l") == "package_equivalence":
            problems.append("importer output must never contain package_equivalence labels")
        if V.tag_value(t, "l") == "publisher_confirmation":
            problems.append("importer output must never contain publisher_confirmation labels")
    else:
        if not C.import_key(t):
            problems.append("listing has no imported_from tag")
        if V.tag_value(t, "files_complete") == "true" and V.tag_value(t, "manifest") is None:
            pass
    size = len(C.compact(t).encode("utf-8"))
    if size > C.TEMPLATE_BYTES:
        problems.append("template is %d bytes; with signature fields it may exceed %d" % (size, V.LIMITS["event_bytes"]))
    return problems


def cmd_validate(a):
    bad = n = 0
    for path in a.files:
        with open(path, encoding="utf-8") as fh:
            for i, line in enumerate(fh, 1):
                if not line.strip():
                    continue
                n += 1
                try:
                    t = V.parse_event_json(line.strip())
                    problems = check_template(t)
                except ValueError as e:
                    problems = [str(e)]
                if problems:
                    bad += 1
                    print("%s:%d: INVALID: %s" % (path, i, "; ".join(problems)[:2000]))
    print("%d checked, %d invalid" % (n, bad))
    if bad:
        sys.exit(2)


# ---------------------------------------------------------------- diff

def cmd_diff(a):
    node = C.NodeIndex(C.read_events(a.existing), author=a.author)
    tmpls = []
    for path in a.templates:
        with open(path, encoding="utf-8") as fh:
            tmpls += [json.loads(l) for l in fh if l.strip()]
    res = {"new": [], "unchanged": [], "changed": [], "only_in_node": []}
    keys = set()
    for t in tmpls:
        k = C.import_key(t)
        if not k:
            continue
        keys.add(k[1])
        prev = node.latest(k[1])
        if prev is None:
            res["new"].append(k[1])
        elif C.fingerprint(prev) == C.fingerprint(t):
            res["unchanged"].append(k[1])
        else:
            res["changed"].append(k[1] + " (would supersede %s)" % prev["id"][:12])
    superseded = node.superseded_ids()
    for k, evs in sorted(node.listings.items()):
        if k not in keys and any(e["id"] not in superseded and (not a.author or e.get("pubkey") == a.author)
                                 for e in evs):
            res["only_in_node"].append(k)
    for name in ("new", "changed", "unchanged", "only_in_node"):
        print("%s: %d" % (name, len(res[name])))
        if a.verbose or name in ("changed", "only_in_node"):
            for k in res[name]:
                print("  " + k)
    if a.json:
        print(json.dumps(res, indent=1))


# ---------------------------------------------------------------- labels

def cmd_labels(a):
    events = C.read_events(a.events)
    targets = {}
    for ev in events:
        if ev.get("kind") not in (V.KIND_TORRENT, V.KIND_LISTING):
            continue
        if a.author and ev.get("pubkey") != a.author:
            continue
        k = C.import_key(ev)
        if k:
            prev = targets.get(k[1])
            if prev is None or (ev.get("created_at", 0), ev["id"]) > (prev.get("created_at", 0), prev["id"]):
                targets[k[1]] = ev
    have = C.NodeIndex(C.read_events(a.existing)).labels if a.existing else set()
    allowed = set(a.claim) if a.claim else None
    out, missing, dup = [], 0, 0
    with open(a.claims, encoding="utf-8") as fh:
        specs = [json.loads(l) for l in fh if l.strip()]
    for spec in sorted(specs, key=lambda s: s["key"]):
        ev = targets.get(spec["key"])
        if ev is None:
            missing += 1
            continue
        for c in spec["claims"]:
            if allowed and c["claim"] not in allowed:
                continue
            if c["claim"] in ("package_equivalence", "publisher_confirmation"):
                continue  # never produced by the importer
            if (a.author, ev["id"], c["claim"], c["method"], c.get("locator")) in have:
                dup += 1
                continue
            obs = int(c.get("observed_at") or ev.get("created_at", 0))
            t = C.label_template(ev["id"], c["claim"], c["result"], c["method"], obs, c.get("content", ""),
                                 c.get("locator"), [e for e in c.get("evidence", []) if e],
                                 created_at=max(obs, ev.get("created_at", 0)))
            problems = V.validate_event(t, template=True)
            if problems:
                print("label for %s not written: %s" % (spec["key"], "; ".join(problems)), file=sys.stderr)
                continue
            out.append(t)
    write_jsonl(a.out, out)
    print("labels written: %d, already present: %d, claims without a published listing: %d" % (len(out), dup, missing))


# ---------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(prog="omi_import_archive.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(s, sources=True):
        s.add_argument("--cache", default=DEFAULT_CACHE, help="cache directory (default %(default)s)")
        s.add_argument("--rate", type=float, default=1.0, help="minimum seconds between requests to one host")
        s.add_argument("--offline", action="store_true", help="use only cached responses")
        s.add_argument("--selection", help="JSON file {\"openface\": [repo ids], \"6529\": [entry names]}")
        s.add_argument("--only", action="append", help="restrict to this repo id or entry name (repeatable)")
        s.add_argument("--commit", help="6529-ai commit (default: main when fetching, last fetched when converting)")
        s.add_argument("--timeout", type=float, default=60, help="per-request timeout in seconds (default 60)")
        s.add_argument("--max-requests", type=int, help="stop with an error after this many network requests")

    s = sub.add_parser("fetch", help="fetch and cache archive metadata (never weights)")
    common(s)
    s.add_argument("--source", choices=SOURCES, required=True)
    s.add_argument("--hf", action="store_true", help="also fetch Hugging Face API data for selected records")
    s.add_argument("--hf-small-files", action="store_true",
                   help="also fetch non-LFS files up to 10 MiB to compute their SHA-256 (never LFS/weights)")
    s.add_argument("--refresh", action="store_true", help="refetch even if cached")
    s.set_defaults(fn=cmd_fetch)

    s = sub.add_parser("convert", help="convert cached metadata into unsigned templates")
    common(s)
    s.add_argument("--source", action="append", choices=SOURCES)
    s.add_argument("--openface-catalog", help="read this catalog.jsonl instead of the cached download")
    s.add_argument("--out", help="output directory")
    s.add_argument("--dry-run", action="store_true", help="print the summary only; write nothing")
    s.add_argument("--no-hf", action="store_true", help="do not use Hugging Face data (records go to review)")
    s.add_argument("--hf-small-files", action="store_true", help="use cached small-file hashes (see fetch)")
    s.add_argument("--existing", help="signed events already on the node: `omi search --json` output or JSONL")
    s.add_argument("--author", help="hex pubkey that will sign (needed for corrections)")
    s.add_argument("--state", help="state file from earlier runs")
    s.add_argument("--all", action="store_true", help="emit records unchanged since the last run too")
    s.add_argument("--manifest-base-url", help="https base URL where OUT/manifests/<sha256>.json will be served")
    s.add_argument("--created-at", default="source", help="source (default), now, or a unix time")
    s.set_defaults(fn=cmd_convert)

    s = sub.add_parser("validate", help="check templates against OMI 0.2 and importer rules")
    s.add_argument("files", nargs="+")
    s.set_defaults(fn=cmd_validate)

    s = sub.add_parser("diff", help="compare templates with what a node holds")
    s.add_argument("--templates", action="append", required=True)
    s.add_argument("--existing", required=True)
    s.add_argument("--author")
    s.add_argument("--json", action="store_true")
    s.add_argument("-v", "--verbose", action="store_true")
    s.set_defaults(fn=cmd_diff)

    s = sub.add_parser("labels", help="label templates for published listings from claims.jsonl")
    s.add_argument("--claims", required=True)
    s.add_argument("--events", required=True, help="signed listings (omi search --json output, or JSONL)")
    s.add_argument("--existing", help="events already on the node, to skip labels published before")
    s.add_argument("--author", help="only target listings signed by this pubkey")
    s.add_argument("--claim", action="append", help="only these claims (repeatable)")
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_labels)

    a = ap.parse_args(argv)
    if a.cmd == "convert" and not a.dry_run and not a.out:
        die("convert needs --out (or --dry-run)")
    if getattr(a, "manifest_base_url", None) and V.check_https(a.manifest_base_url):
        die("--manifest-base-url must be an https URL")
    if getattr(a, "author", None) and not C.HEX64.match(a.author):
        die("--author must be a 64 hex pubkey")
    a.fn(a)


if __name__ == "__main__":
    main()
