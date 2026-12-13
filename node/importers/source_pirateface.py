"""Pirate Face (https://pirateface.co) to OMI records: an optional third, review-only source.

Pirate Face is a distribution source (an index of torrents of Hugging Face model repositories), not
a publisher. Titles are the upstream publisher/model id; Pirate Face is recorded only in the
imported_from tag (archive "pirateface") and in the generated content.

What Pirate Face offers, as checked on 2026-12-12 (catalog/LICENSING.md has the details and URLs):

- No supported bulk enumeration. There is no catalog dump; the sitemap lists site pages only; the
  RSS feed (/api/feeds/new-torrents.xml) holds the 50 newest torrents with at most one seeder. So
  discovery here is a BOUNDED, OPERATOR-CONFIGURED list: lead infohashes (LEADS, the issue #3 list by
  default), exact repository ids, and search queries. It is never treated as the whole catalog.
- Public lookups: /s/<query> (plain text search results: repo, size, seeds, magnet) and the
  documented /api/torrents?repo=<repo>[&quant=<id>] (JSON: repoId, revision, files with path and
  sha256 but no sizes, quants, infohash, magnet; for accept-first licenses magnet is null and a
  "terms" object is returned). Packages with accept-first terms are held for review: the importer
  never accepts terms, never signs in, and never uses an infohash taken from anywhere else.
- robots.txt disallows /api for every user agent. The importer always obeys robots.txt (there is
  no switch to ignore it, and redirects are checked against it too), so it does not call /api
  while that rule stands; it checks leads against the public search page and holds them for review, because
  without the torrent's file list the package cannot be identified.
- No metadata reuse license is stated (Terms of Use 2026-09-18). Records therefore always carry a
  review reason, and AUTO_PUBLISH_PERMITTED is False.

Upstream facts (file sizes, LFS SHA-256, license, base model relations) come from the Hugging Face
API at the revision Pirate Face names. Locators are the v1 infohash and v2 multihash from Pirate
Face's public magnet; trackers and web seeds in that magnet are not copied. Availability is never
asserted. No weights are downloaded and no torrent is fetched.
"""

import json
import os
import re
import urllib.parse

import importer_common as C
import source_hf as HF
from importer_common import HEX40, HEX64, HF_REPO, ImportError_, V

ARCHIVE = "pirateface"
SITE = "https://pirateface.co"
ROBOTS_URL = SITE + "/robots.txt"
SEARCH_URL = SITE + "/s/%s"
TORRENTS_URL = SITE + "/api/torrents?repo=%s"
TERMS_URL = SITE + "/terms"

AUTO_PUBLISH_PERMITTED = False
SOURCE_POLICY_REASON = ("Pirate Face states no reuse license for its metadata (Terms of Use, 2026-09-18); "
                        "Pirate Face records are review-only")
ROBOTS_REASON = ("Pirate Face robots.txt disallows /api for automated clients, so the torrent's file list "
                 "was not fetched and the package cannot be identified")

# Upstream files that Pirate Face torrents commonly leave out and that do not change the package.
IGNORED_UPSTREAM = (".gitattributes",)
IGNORED_UPSTREAM_PREFIXES = (".eval_results/",)

# The 11 discovery leads of issue #3 (from a post on X). They are leads, not metadata: every one is
# looked up in Pirate Face's public metadata and checked upstream before anything is made of it.
# "repo" and "quant" were resolved through https://pirateface.co/s/<query> and
# /api/torrents?repo=<repo> on 2026-12-12; the importer verifies them again on every run.
LEADS = [
    {"label": "Qwen4-35B-A3B", "btih": "cf0e8badfd27dedc8df2fff7c4c2699a7ceb67c5", "query": "Qwen4-35B-A3B",
     "repo": "Qwen/Qwen4-35B-A3B", "quant": "1a71150a220703834a92f67cecd6ed28"},
    {"label": "Qwen4-35B-A3B FP8", "btih": "00db73630ec36dd5b370cd2bdf8ded1c2aa89a5f", "query": "Qwen4-35B-A3B",
     "repo": "Qwen/Qwen4-35B-A3B-FP8"},
    {"label": "Qwen4-35B-A3B UD-Q4_K_XL (Unsloth GGUF)", "btih": "1b5b00e56814fdcbf01ef0823cf410dac6725d8b",
     "query": "Qwen4-35B-A3B", "repo": "unsloth/Qwen4-35B-A3B-GGUF", "quant": "4a7417253a0de22a7e01b1e48b022315"},
    {"label": "Qwen4-35B-A3B oQ4e-MTP (MLX)", "btih": "6032c4eafa7dfac2f4cbf19be201640d81d46bf9",
     "query": "Qwen4-35B-A3B", "repo": "mlx-community/Qwen4-35B-A3B-oQ4e-mtp"},
    {"label": "Qwen4-35B-A3B IQ8R-RTN (StillDeadcode)", "btih": "4c80936ed91208e6475347d4575e30722ad2b837",
     "query": "Qwen4-35B-A3B", "repo": "StillDeadcode/qwen4-35b-a3b-iq8r-rtn"},
    {"label": "MiniMax H3 Turbo (LightX2V LoRA)", "btih": "517d413627b151c12dbe27b9191b6e8d1bb29cc3",
     "query": "MiniMax-H3", "repo": "lightx2v/Minimax-h3-Turbo"},
    {"label": "MiniMax H3 FL2VA (ComfyUI quant pack)", "btih": "dd860c6f9c32c3c6ee8da1f24757747f304df140",
     "query": "MiniMax-H3", "repo": "joeygambino/MiniMax-H3-comfy-native-fl2va"},
    {"label": "MiniMax M3.1 Flash (infosave CMF quant pack)", "btih": "0e647c7622c5f27b7fc1cc080bc59a7f6bcb2d02",
     "query": "MiniMax-M3.1", "repo": "infosave/MiniMax-M3.1-Flash-cmf"},
    {"label": "Inkling 2 Mini", "btih": "e9e45fb00d9f78d14b1f479d097a30db8e655404", "query": "Inkling-2",
     "repo": "thinkingmachines/Inkling-2-Mini"},
    {"label": "DeepSeek V4.1 Flash", "btih": "0e9914b1f1546cea4b100c0b1df8f24eff656ee9",
     "query": "DeepSeek-V4.1-Flash", "repo": "deepseek-ai/DeepSeek-V4.1-Flash"},
    {"label": "GLM-5.3-Flash", "btih": "d6ce0fe52e7d15a933d6e8f27e5f07291fc1c9fa", "query": "GLM-5.3-Flash",
     "repo": "zai-org/GLM-5.3-Flash"},
]

QUANT_ID = re.compile(r"^[0-9a-f]{16,64}$")
SEARCH_LINE = re.compile(r"^(?P<repo>\S+)\s+(?P<size>.+?)\s+(?P<seeds>\d+) seeds\s+(?P<magnet>magnet:\?\S+)\s*$")
WS_REV = re.compile(r"/api/ws/[^/]+/[^/]+/([0-9a-f]{40})/?$")


class HoldForReview(ImportError_):
    """Not convertible from public authorized metadata; the message says why. Held, never published."""


def torrents_url(repo, quant=None):
    url = TORRENTS_URL % urllib.parse.quote(repo, safe="/")
    if quant:
        url += "&quant=" + urllib.parse.quote(quant, safe="")
    return url


def search_url(query):
    return SEARCH_URL % urllib.parse.quote(query, safe="")


# ---------------------------------------------------------------- parsing

class Robots:
    """robots.txt rules with RFC 9309 matching: the longest matching rule wins, Allow wins a tie.

    (urllib.robotparser applies the first matching line instead, which reads Pirate Face's
    "Allow: /" before "Disallow: /api" as permission for /api.) Groups for our product token
    ("omi-import-archive") take precedence over the "*" group.
    """

    def __init__(self, text):
        groups, agents, rules, in_rules = [], [], [], False
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            k, v = (x.strip() for x in line.split(":", 1))
            k = k.lower()
            if k == "user-agent":
                if in_rules:
                    groups.append((agents, rules))
                    agents, rules, in_rules = [], [], False
                agents.append(v.lower())
            elif k in ("allow", "disallow"):
                in_rules = True
                if v:
                    rules.append((k == "allow", v))
        if agents:
            groups.append((agents, rules))
        token = C.IMPORTER.lower()
        mine = [r for a, r in groups if any(x != "*" and x == token for x in a)]
        star = [r for a, r in groups if "*" in a]
        self.rules = [x for g in (mine or star) for x in g]

    @staticmethod
    def _match(pattern, path):
        rx = "^" + "".join(".*" if c == "*" else re.escape(c) for c in pattern.rstrip("$"))
        return re.match(rx + ("$" if pattern.endswith("$") else ""), path) is not None

    def can_fetch(self, url):
        sp = urllib.parse.urlsplit(url)
        path = (sp.path or "/") + ("?" + sp.query if sp.query else "")
        best = None
        for allow, pat in self.rules:
            if self._match(pat, path):
                cand = (len(pat), allow)
                if best is None or cand > best:
                    best = cand
        return True if best is None else best[1]


def robots(fetcher):
    """Robots rules for pirateface.co (revalidated each run; one small request)."""
    data, _, _ = fetcher.get_fresh(ROBOTS_URL, max_bytes=256 * 1024)
    return Robots(data.decode("utf-8", errors="replace"))


def api_allowed(rp):
    return rp.can_fetch(SITE + "/api/torrents?repo=x/y")


def parse_magnet(magnet):
    """(btih v1 or None, btmh "1220..." or None, revision from the web seed or None). Trackers are dropped."""
    if not isinstance(magnet, str) or not magnet.startswith("magnet:?"):
        return None, None, None
    q = urllib.parse.parse_qs(magnet[len("magnet:?"):])
    v1 = v2 = rev = None
    for xt in q.get("xt", []):
        xt = xt.lower()
        if xt.startswith("urn:btih:") and HEX40.match(xt[9:]):
            v1 = xt[9:]
        elif xt.startswith("urn:btmh:1220") and HEX64.match(xt[13:]):
            v2 = xt[9:]
    for ws in q.get("ws", []):
        m = WS_REV.search(urllib.parse.urlsplit(ws).path)
        if m:
            rev = m.group(1)
    return v1, v2, rev


def parse_search(text):
    """Rows of a /s/<query> answer: [{"repo", "btih", "btmh", "revision", "seeds"}]. Bad lines are skipped."""
    out = []
    for line in text.splitlines():
        m = SEARCH_LINE.match(line.strip())
        if not m or not HF_REPO.match(m.group("repo")):
            continue
        v1, v2, rev = parse_magnet(m.group("magnet"))
        if not v1 and not v2:
            continue
        out.append({"repo": m.group("repo"), "btih": v1, "btmh": v2, "revision": rev,
                    "seeds": int(m.group("seeds"))})
    return out


def _answer_files(ans):
    files, seen = [], set()
    raw = ans.get("files")
    if not isinstance(raw, list) or not raw:
        raise ImportError_("Pirate Face answer has no file list")
    for f in raw:
        p, d = (f or {}).get("path"), (f or {}).get("sha256")
        if not isinstance(p, str) or V.check_file_path(p):
            raise ImportError_("unsafe or invalid file path %r" % (p if isinstance(p, str) else "")[:80])
        if p in seen:
            raise ImportError_("duplicate file path %r" % p[:80])
        seen.add(p)
        if not isinstance(d, str) or not HEX64.match(d):
            raise ImportError_("missing or invalid sha256 for %r" % p[:80])
        files.append({"path": p, "sha256": d})
    return files


def check_answer(ans):
    """Validate one /api/torrents answer. Returns (repo, revision, btih, btmh). Raises Hold/ImportError_."""
    if not isinstance(ans, dict):
        raise ImportError_("Pirate Face answer is not a JSON object")
    repo, rev = ans.get("repoId"), ans.get("revision")
    if not isinstance(repo, str) or not HF_REPO.match(repo):
        raise ImportError_("invalid repoId %r" % repo)
    if not isinstance(rev, str) or not HEX40.match(rev):
        raise ImportError_("revision is not a 40-hex git commit")
    terms = ans.get("terms")
    if ans.get("magnet") is None and isinstance(terms, dict):
        raise HoldForReview("accept-first license %s (%s): Pirate Face withholds the magnet until a signed-in "
                            "account accepts the terms; the importer never accepts terms and does not use "
                            "infohashes reposted elsewhere" % (str(terms.get("id"))[:64], str(terms.get("termsUrl"))[:200]))
    if ans.get("status") != "approved":
        raise HoldForReview("Pirate Face listing status is %r, not approved" % ans.get("status"))
    if ans.get("hf") is not True:
        raise HoldForReview("Pirate Face says the files are not on Hugging Face; no upstream to check against")
    v1, v2, _ = parse_magnet(ans.get("magnet"))
    ih = ans.get("infohash")
    if not isinstance(ih, str) or not HEX40.match(ih):
        raise ImportError_("missing or invalid infohash")
    if v1 and v1 != ih:
        raise ImportError_("infohash %s differs from the magnet's btih %s" % (ih, v1))
    return repo, rev, ih, v2


# ---------------------------------------------------------------- discovery

def _lead_id(ld):
    """Reject/hold id in the "<repo>@..." form omi_ingest selects by."""
    return "%s@btih:%s" % (ld.get("repo") or "lead:" + str(ld.get("label")), ld.get("btih"))


def default_queries():
    """Search queries: OMI_PIRATEFACE_QUERIES (space-separated) or the lead queries."""
    env = os.environ.get("OMI_PIRATEFACE_QUERIES")
    if env is not None:
        return [q for q in env.split() if q]
    out = []
    for ld in LEADS:
        if ld.get("query") and ld["query"] not in out:
            out.append(ld["query"])
    return out


def default_repos():
    """Exact repository ids: OMI_PIRATEFACE_REPOS (space-separated), default none."""
    return [r for r in os.environ.get("OMI_PIRATEFACE_REPOS", "").split() if HF_REPO.match(r)]


def fetch_fresh(fetcher, queries=None):
    """The mutable pointer: robots.txt plus the configured search pages. Returns (body, meta, changed).

    Pirate Face has no catalog document, so the pointer is the concatenation of these answers;
    meta["sha256"] changes when any of them changes. Each is revalidated with a conditional GET.
    """
    parts, changed = [], False
    data, _, ch = fetcher.get_fresh(ROBOTS_URL, max_bytes=256 * 1024)
    parts.append(data)
    changed |= ch
    for q in (default_queries() if queries is None else queries):
        data, _, ch = fetcher.get_fresh(search_url(q), max_bytes=4 * 1024 * 1024)
        parts.append(data)
        changed |= ch
    body = b"\n\0\n".join(parts)
    import time
    return body, {"sha256": C.sha256_hex(body), "bytes": len(body), "fetched_at": int(time.time())}, changed


def discover(fetcher, leads=None, repos=(), queries=(), max_repos=50, max_quants=20,
             include_quants=False):
    """Find candidates from the bounded discovery inputs.

    leads: list of {"label", "btih", "query", "repo", "quant" (optional)}; default LEADS.
    repos: exact Hugging Face repository ids to look up (their default package; with include_quants
           also each listed quant, at most max_quants per repo).
    queries: search terms for /s/<query>; every repository in the results is looked up (max_repos in all).
    Returns (candidates, holds, info). candidate: {"answer", "url", "meta", "lead", "newer"}.
    holds: [{"source", "id", "reason", "hold": True}]. info: {"api_allowed", "changed", "searched"}.
    Mutable pointers are revalidated (conditional GET); see Fetcher.get_fresh.
    """
    leads = LEADS if leads is None else leads
    rp = robots(fetcher)
    allowed = api_allowed(rp)
    # A redirect from an allowed page must not lead into a path robots.txt disallows.
    fetcher.redirect_guard = lambda u: (None if urllib.parse.urlsplit(u).hostname != urllib.parse.urlsplit(SITE).hostname
                                        or rp.can_fetch(u) else "robots.txt of pirateface.co disallows it")
    info = {"api_allowed": allowed, "changed": False, "searched": []}
    cands, holds = [], []

    def hold(ident, reason, btih=None):
        h = {"source": ARCHIVE, "id": ident, "reason": "held for review: " + reason, "hold": True}
        if btih:
            h["btih"] = btih
        holds.append(h)

    search_cache = {}

    def search(q):
        if q not in search_cache:
            data, _, changed = fetcher.get_fresh(search_url(q), max_bytes=4 * 1024 * 1024)
            info["changed"] |= changed
            info["searched"].append(q)
            search_cache[q] = parse_search(data.decode("utf-8", errors="replace"))
        return search_cache[q]

    answers = {}

    def lookup(repo, quant=None):
        url = torrents_url(repo, quant)
        if url not in answers:
            try:
                ans, meta, changed = fetcher.get_json_fresh(url, max_bytes=8 * 1024 * 1024)
            except ImportError_ as e:
                if "HTTP 404" in str(e):
                    answers[url] = (None, None)
                    return url, None, None
                raise
            info["changed"] |= changed
            answers[url] = (ans, meta)
        return (url,) + answers[url]

    if not allowed:
        for ld in leads:
            ident = _lead_id(ld)
            rows = search(ld["query"]) if ld.get("query") else []
            hit = [r for r in rows if r["btih"] == ld.get("btih")]
            where = ("listed in Pirate Face search for %r as %s" % (ld["query"], hit[0]["repo"]) if hit else
                     "not in the public search results for %r (search shows only some packages)" % ld.get("query"))
            hold(ident, "%s; %s" % (where, ROBOTS_REASON), ld.get("btih"))
        lead_hashes = {ld.get("btih") for ld in leads}
        for q in queries:
            for r in search(q)[:max_repos]:
                if r["btih"] in lead_hashes:
                    continue
                hold("%s@btih:%s" % (r["repo"], r["btih"]), "found by search %r; %s" % (q, ROBOTS_REASON), r["btih"])
        for repo in repos:
            hold(repo + "@", ROBOTS_REASON)
        return cands, holds, info

    seen_ids = set()

    def add(url, ans, meta, lead=None, newer=None):
        key = (ans.get("repoId"), ans.get("infohash"))
        if key in seen_ids:
            return
        seen_ids.add(key)
        cands.append({"answer": ans, "url": url, "meta": meta or {}, "lead": lead, "newer": newer})

    for ld in leads:
        ident = _lead_id(ld)
        repo = ld.get("repo")
        if not isinstance(repo, str) or not HF_REPO.match(repo):
            rows = search(ld["query"]) if ld.get("query") else []
            hit = [r for r in rows if r["btih"] == ld.get("btih")]
            if not hit:
                hold(ident, "no repository given and the infohash is not in the public search results", ld.get("btih"))
                continue
            repo = hit[0]["repo"]
        url, ans, meta = lookup(repo)
        if ans is None:
            hold(ident, "Pirate Face does not list %s" % repo, ld.get("btih"))
            continue
        if ans.get("magnet") is None and isinstance(ans.get("terms"), dict):
            add(url, ans, meta, ld)  # converted into a hold with the terms reason
            continue
        if ans.get("infohash") == ld.get("btih"):
            add(url, ans, meta, ld)
            continue
        quants = [q.get("quant") for q in ans.get("quants") or [] if isinstance(q, dict)]
        order = ([ld["quant"]] if ld.get("quant") in quants else []) + [q for q in quants if q != ld.get("quant")]
        found = False
        for qid in order[:max_quants]:
            if not isinstance(qid, str) or not QUANT_ID.match(qid) or qid == ans.get("quant"):
                continue
            qurl, qans, qmeta = lookup(repo, qid)
            if qans and qans.get("infohash") == ld.get("btih"):
                newer = ans.get("revision") if qans.get("revision") != ans.get("revision") else None
                add(qurl, qans, qmeta, ld, newer)
                found = True
                break
        if not found:
            hold(ident, "infohash not found in Pirate Face public metadata for %s (it lists btih %s at revision %s "
                        "and %d other package(s)); a hash from a social media post is not used" % (
                            repo, ans.get("infohash"), str(ans.get("revision"))[:12], max(0, len(quants) - 1)), ld.get("btih"))

    todo = list(repos)
    for q in queries:
        todo += [r["repo"] for r in search(q)]
    done = set()
    for repo in todo:
        if repo in done or not HF_REPO.match(repo or ""):
            continue
        if len(done) >= max_repos:
            hold(repo + "@", "over the per-run limit of %d repositories" % max_repos)
            continue
        done.add(repo)
        url, ans, meta = lookup(repo)
        if ans is None:
            hold(repo + "@", "Pirate Face does not list %s" % repo)
            continue
        add(url, ans, meta)
        if include_quants:
            for q in (ans.get("quants") or [])[:max_quants]:
                qid = q.get("quant") if isinstance(q, dict) else None
                if isinstance(qid, str) and QUANT_ID.match(qid) and qid != ans.get("quant"):
                    qurl, qans, qmeta = lookup(repo, qid)
                    if qans:
                        add(qurl, qans, qmeta)
    return cands, holds, info


# ---------------------------------------------------------------- conversion

def _license_url(repo, rev, paths):
    lic = sorted(p for p in paths if "/" not in p and p.lower().startswith(("license", "licence")))
    if lic:
        return C.hf_url(repo, rev, lic[0])
    if "README.md" in paths:
        return C.hf_url(repo, rev, "README.md")
    return C.hf_url(repo, rev)


def _hub_relations(info, repo):
    out = []
    for t in info.get("tags") or []:
        if isinstance(t, str) and t.startswith("base_model:") and t.count(":") == 2:
            _, rel, base = t.split(":", 2)
            if HF_REPO.match(base) and base != repo:
                out.append((rel, base))
    return out


def convert(cand, fetcher, small_files=False):
    """Return a Record for one candidate. Raises HoldForReview or ImportError_ with the reason."""
    ans, url = cand["answer"], cand["url"]
    repo, rev, v1, v2 = check_answer(ans)
    declared = _answer_files(ans)
    lead = cand.get("lead")
    if lead and lead.get("btih") and lead["btih"] != v1:
        raise HoldForReview("lead infohash %s does not match Pirate Face's %s" % (lead["btih"], v1))
    try:
        info = HF.fetch_info(fetcher, repo, rev)
    except ImportError_ as e:
        raise HoldForReview("upstream revision %s of %s cannot be read from the Hugging Face API (%s); Pirate "
                            "Face gives no file sizes, so the package identity cannot be checked" % (
                                rev[:12], repo, str(e)[:160]))
    up = HF.files_of(info)
    small = {}
    notes = []
    if small_files:
        wanted = {f["path"] for f in declared}
        small, notes = HF.small_file_hashes(fetcher, repo, rev, {p: u for p, u in up.items() if p in wanted})

    key = "hf:%s@%s#btih:%s" % (repo, rev, v1)
    r = C.Record(ARCHIVE, key, url)
    r.upstream_id = "hf:" + repo
    r.revision = rev
    r.r = C.hf_url(repo, rev)
    r.x = v1
    r.btmh = v2
    r.notes += notes
    r.review(SOURCE_POLICY_REASON)

    files, mismatches, missing = [], [], []
    by_sha = 0
    for f in declared:
        u = up.get(f["path"])
        if u is None:
            missing.append(f["path"])
            continue
        if not isinstance(u.get("size"), int):
            missing.append(f["path"])
            continue
        up_sha = u["sha256"] or small.get(f["path"])
        if up_sha:
            if up_sha != f["sha256"]:
                mismatches.append(f["path"])
            else:
                by_sha += 1
        files.append({"path": f["path"], "size": u["size"], "sha256": f["sha256"], "role": C.role_for_path(f["path"])})
    if missing:
        r.review("contradictory metadata: %d file(s) Pirate Face lists are not in Hugging Face %s at %s (%s)" % (
            len(missing), repo, rev[:12], ", ".join(missing[:3])))
        files += [{"path": p, "size": 0, "sha256": next(f["sha256"] for f in declared if f["path"] == p),
                   "role": C.role_for_path(p)} for p in missing]
    if mismatches:
        r.review("contradictory hash: SHA-256 from Pirate Face differs from Hugging Face for %d file(s) (%s)" % (
            len(mismatches), ", ".join(mismatches[:3])))
    if by_sha < len(declared):
        r.review("upstream comparison incomplete: %d of %d files compared by SHA-256 (non-LFS files need the "
                 "small-file check)" % (by_sha, len(declared)))
    paths = {f["path"] for f in declared}
    extra = sorted(p for p in up if p not in paths and p not in IGNORED_UPSTREAM
                   and not p.startswith(IGNORED_UPSTREAM_PREFIXES))
    if extra:
        r.review("partial package: the torrent lists %d of %d upstream files at this revision" % (
            len(declared), len(declared) + len(extra)))
    r.files = files
    r.size = sum(f["size"] for f in files)
    r.size_matches_files = not missing and r.size > 0
    if r.size <= 0:
        raise ImportError_("package size is zero")
    r.format = C.package_format(files)

    # No license declared upstream is shown as such (SPDX NOASSERTION).
    lic = HF.license_of(info) or ("NOASSERTION", False, None)
    r.license, r.license_known = lic[0], lic[1]
    if r.license not in C.PERMISSIVE:
        r.review("conditional or unknown license: %s is not in the importer's permissive list" % r.license)
    if info.get("gated"):
        r.review("Hugging Face repository is gated (%s); access terms apply upstream" % info.get("gated"))
    if not any(C.role_for_path(p) == "license" for p in paths):
        r.review("the torrent contains no license file")
    r.license_url = _license_url(repo, rev, set(up))
    r.publisher = repo.split("/")[0]
    r.base_models = HF.quantized_from(info, repo, r.format == "gguf")
    # Publication date: the upstream repository's createdAt (Pirate Face pages give no publication date;
    # lastModified, used below as the observation time, is the last commit and never a publication date).
    r.published = HF.published_of(info)
    rels = _hub_relations(info, repo)
    if rels:
        r.review("derived from %s; the base model's own license and the right to redistribute a derivative "
                 "were not checked" % ", ".join("hf:%s (%s)" % (b, rel) for rel, b in rels[:3]))
    if cand.get("newer"):
        r.review("Pirate Face now lists revision %s for this repository; this package is an earlier revision" % (
            cand["newer"][:12]))
    r.created_at = C.iso_to_unix(info.get("lastModified")) or int(cand.get("meta", {}).get("fetched_at") or 0)
    if not r.created_at:
        raise ImportError_("no observation time")

    subset = None
    if ans.get("quant") and len(ans.get("quants") or []) > 1:
        dirs = sorted({f["path"].split("/", 1)[0] for f in files if f["role"] == "weights" and "/" in f["path"]})
        subset = ", ".join(dirs[:4]) if dirs else None
    r.title = repo if not subset else "%s (files: %s)" % (repo, subset)
    if V.utf8_len(r.title) > V.LIMITS["short"]:
        raise ImportError_("title longer than 256 bytes")
    r.content = ("%s at revision %s: BitTorrent package of %d file(s) of the Hugging Face repository, listed by "
                 "Pirate Face. Upstream facts: Hugging Face API at this revision. Locators: Pirate Face public "
                 "metadata (trackers and web seeds not copied). Availability not checked. Imported by %s; this is "
                 "not a statement by Pirate Face or by %s." % (repo, rev[:12], len(files), C.IMPORTER, r.publisher))
    r.facts["upstream"] = "Hugging Face API %s" % HF.info_url(repo, rev)
    r.facts["locators"] = url

    pf_meta = cand.get("meta") or {}
    obs = pf_meta.get("fetched_at") or r.created_at
    ev = [(url, pf_meta.get("sha256"))] if pf_meta.get("sha256") else [(url,)]
    if by_sha == len(declared) and not mismatches and not missing:
        hf_meta = fetcher.cached_meta(HF.info_url(repo, rev)) or {}
        r.claims.append({
            "claim": "origin_match", "result": "confirmed", "observed_at": hf_meta.get("fetched_at") or obs,
            "method": ("Declared-manifest comparison by the importer: each of the %d files Pirate Face lists for "
                       "this torrent (path and SHA-256) equals the file of the same path at Hugging Face %s revision "
                       "%s (SHA-256 from the API for LFS files, computed from fetched small non-LFS files after "
                       "their git blob SHA-1 matched). Torrent pieces and infohashes were not checked; no weights "
                       "were downloaded." % (len(declared), repo, rev)),
            "content": "File list of this listing matches the upstream repository revision by declared hashes.",
            "evidence": [tuple(x for x in (HF.info_url(repo, rev), hf_meta.get("sha256")) if x)]})
    else:
        r.claims.append({
            "claim": "origin_match", "result": "unknown", "observed_at": obs,
            "method": ("Relays a Pirate Face statement without fully checking it: Pirate Face says this torrent packs "
                       "Hugging Face %s at revision %s with the listed SHA-256 values. %d of %d were matched against "
                       "the Hugging Face API; the torrent was not downloaded." % (repo, rev, by_sha, len(declared))),
            "content": "Archive claim relayed, not verified by the importer. Not a publisher signature.",
            "evidence": ev})
    pickles = sorted(f["path"] for f in files if f["path"].lower().endswith(C.PICKLE_EXT))
    if pickles:
        r.claims.append({
            "claim": "security_warning", "result": "confirmed", "observed_at": obs,
            "method": ("Declared file list check by the importer: %d file(s) use formats that can carry Python "
                       "pickle code (%s). File contents were not inspected." % (
                           len(pickles), ", ".join(pickles[:5]) + (" ..." if len(pickles) > 5 else ""))),
            "content": "Package declares pickle-capable files; loading them can run code."})
    return r


def gather(fetcher, leads=None, repos=None, queries=None, small_files=False, max_repos=50,
           max_quants=20, include_quants=False, selection=None):
    """Yield ("ok", Record) or ("reject", dict) like omi_import_archive.gather. Holds carry "hold": True.

    repos/queries default to default_repos()/default_queries(). selection: set of repo ids to keep, or None.
    Reject ids have the form "<repo>@..."; "btih" is set when the infohash is known.
    """
    repos = default_repos() if repos is None else repos
    queries = default_queries() if queries is None else queries

    def keep(ident):
        return selection is None or str(ident).split("@", 1)[0] in selection
    try:
        cands, holds, _ = discover(fetcher, leads, repos, queries, max_repos, max_quants,
                                   include_quants)
    except ImportError_ as e:
        yield "reject", {"source": ARCHIVE, "id": "discovery", "reason": str(e)}
        return
    for h in holds:
        if keep(h["id"]):
            yield "reject", h
    for c in cands:
        ans = c["answer"]
        ident = "%s@%s" % (ans.get("repoId"), str(ans.get("revision"))[:12])
        if not keep(ident):
            continue
        extra = {"btih": ans["infohash"]} if isinstance(ans.get("infohash"), str) else {}
        try:
            yield "ok", convert(c, fetcher, small_files)
        except HoldForReview as e:
            yield "reject", dict({"source": ARCHIVE, "id": ident, "reason": "held for review: %s" % e, "hold": True},
                                 **extra)
        except ImportError_ as e:
            yield "reject", dict({"source": ARCHIVE, "id": ident, "reason": str(e)}, **extra)


def duplicates(tmpl, node):
    """Import keys of listings on the node (any author, any archive) that share a package locator with tmpl."""
    locs = set(V.locators(tmpl))
    out = set()
    for (_, loc), k in node.locators.items():
        if loc in locs:
            out.add(k)
    return sorted(out)


def lead_report(items, node=None):
    """Per-lead outcome rows for the operator: [{"label", "btih", "status", "reasons"}].

    status: "already indexed" (the node lists the infohash), "eligible" (the only review reason is the
    source policy), "held for review", or "rejected".
    """
    rows = []
    by_btih = {}
    for kind, it in items:
        if kind == "ok":
            by_btih[it.x] = ("ok", it)
        elif it.get("btih"):
            by_btih[it["btih"]] = ("reject", it)
    for ld in LEADS:
        got = by_btih.get(ld["btih"])
        indexed = node is not None and any("urn:btih:" + ld["btih"] in loc for (_, loc) in node.locators)
        if indexed:
            rows.append({"label": ld["label"], "btih": ld["btih"], "status": "already indexed", "reasons": []})
        elif got is None:
            rows.append({"label": ld["label"], "btih": ld["btih"], "status": "held for review",
                         "reasons": ["no outcome in this run"]})
        elif got[0] == "ok":
            rec = got[1]
            rs = [x for x in rec.review_reasons if x != SOURCE_POLICY_REASON]
            rows.append({"label": ld["label"], "btih": ld["btih"], "status": "held for review" if rs else "eligible",
                         "reasons": rec.review_reasons})
        else:
            rows.append({"label": ld["label"], "btih": ld["btih"],
                         "status": "held for review" if got[1].get("hold") else "rejected",
                         "reasons": [got[1]["reason"]]})
    return rows


def main(argv=None):
    """Print the per-lead report from cached answers: python3 source_pirateface.py CACHE [--online]."""
    import argparse
    ap = argparse.ArgumentParser(description=main.__doc__)
    ap.add_argument("cache")
    ap.add_argument("--online", action="store_true")
    ap.add_argument("--max-requests", type=int, default=60)
    a = ap.parse_args(argv)
    f = C.Fetcher(a.cache, min_interval=2.0, offline=not a.online, max_requests=a.max_requests, timeout=30)
    items = list(gather(f, queries=[]))
    print(json.dumps(lead_report(items), indent=1))
    print(json.dumps(f.stats()))


if __name__ == "__main__":
    main()
