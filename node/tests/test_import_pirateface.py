"""Offline tests for the Pirate Face importer (issue #3).

    python3 -m unittest discover -s node/tests -p 'test_import_pirateface.py'

Fixtures in node/importers/tests/fixtures/pirateface are public metadata answers recorded on
2026-12-12, plus one public search row on 2026-12-18: pirateface.co robots.txt, /s/<query>,
/api/torrents?repo=..., and Hugging Face model API at pinned revisions. They are trimmed to the
fields the importer reads. Nothing here touches the network: every request goes to FixtureOpener.
"""
import copy
import email.message
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
IMP = os.path.join(HERE, "..", "importers")
sys.path.insert(0, IMP)
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
import importer_common as C  # noqa: E402
import omi_import_archive as IA  # noqa: E402
import omi_validate as V  # noqa: E402
import source_hf as HF  # noqa: E402
import source_pirateface as PF  # noqa: E402

FIX = os.path.join(IMP, "tests", "fixtures", "pirateface")
ALLOW_ROBOTS = b"User-Agent: *\nAllow: /\n"
LEAD = {l["btih"]: l for l in PF.LEADS}


class Resp:
    def __init__(self, status, body, ctype):
        self.status = status
        self._body = body
        self.headers = email.message.Message()
        self.headers["Content-Type"] = ctype
        self.headers["Content-Length"] = str(len(body))

    def read(self, n=-1):
        return self._body if n < 0 else self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FixtureOpener:
    """Serves the recorded answers from index.json; overrides: url -> (status, bytes)."""

    def __init__(self, overrides=None):
        with open(os.path.join(FIX, "index.json"), encoding="utf-8") as fh:
            self.index = json.load(fh)
        self.overrides = overrides or {}
        self.calls = []

    def body(self, url):
        e = self.index[url]
        with open(os.path.join(FIX, e["file"]), "rb") as fh:
            return e["status"], fh.read(), e["content_type"]

    def __call__(self, req, timeout=None):
        url = req.full_url
        self.calls.append(url)
        if url in self.overrides:
            status, body = self.overrides[url]
            ctype = "application/json"
        elif url in self.index:
            status, body, ctype = self.body(url)
        else:
            raise urllib.error.HTTPError(url, 404, "not found", email.message.Message(), None)
        if status >= 300:
            raise urllib.error.HTTPError(url, status, "status %d" % status, email.message.Message(), None)
        return Resp(status, body, ctype)


def pf_answer(op, repo, quant=None):
    return json.loads(op.body(PF.torrents_url(repo, quant))[1])


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        p = mock.patch.object(C.time, "sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)
        env = mock.patch.dict(os.environ, {"OMI_PIRATEFACE_QUERIES": "", "OMI_PIRATEFACE_REPOS": ""})
        env.start()
        self.addCleanup(env.stop)

    def fetcher(self, overrides=None, allow=True, **kw):
        ov = dict(overrides or {})
        if allow:
            ov.setdefault(PF.ROBOTS_URL, (200, ALLOW_ROBOTS))
        op = FixtureOpener(ov)
        kw.setdefault("min_interval", 0)
        return C.Fetcher(os.path.join(self.tmp, "cache"), opener=op, **kw), op

    def run_leads(self, overrides=None, leads=None, **kw):
        f, op = self.fetcher(overrides)
        items = list(PF.gather(f, leads=leads, repos=[], queries=[], **kw))
        return items, op, f


class Parsing(unittest.TestCase):
    def test_search_rows(self):
        with open(os.path.join(FIX, "search", "Qwen4-35B-A3B.txt"), encoding="utf-8") as fh:
            rows = PF.parse_search(fh.read())
        fp8 = [r for r in rows if r["repo"] == "Qwen/Qwen4-35B-A3B-FP8"][0]
        self.assertEqual(fp8["btih"], "00db73630ec36dd5b370cd2bdf8ded1c2aa89a5f")
        self.assertTrue(fp8["btmh"].startswith("1220") and len(fp8["btmh"]) == 68)
        self.assertEqual(fp8["revision"], "7e689cc8aa1658cac9c3186dacd502852f312385")

    def test_no_match_page(self):
        with open(os.path.join(FIX, "search", "cf0e8badfd27dedc8df2fff7c4c2699a7ceb67c5.txt"), encoding="utf-8") as fh:
            self.assertEqual(PF.parse_search(fh.read()), [])

    def test_magnet_drops_trackers(self):
        v1, v2, rev = PF.parse_magnet("magnet:?xt=urn:btih:" + "a" * 40 + "&tr=udp%3A%2F%2Fx%3A1&ws=https%3A%2F%2F"
                                      "pirateface.co%2Fapi%2Fws%2Fo%2Fm%2F" + "b" * 40 + "%2F")
        self.assertEqual((v1, v2, rev), ("a" * 40, None, "b" * 40))

    def test_recorded_robots_disallow_api(self):
        with open(os.path.join(FIX, "robots.txt"), encoding="utf-8") as fh:
            rp = PF.Robots(fh.read())
        self.assertFalse(PF.api_allowed(rp))
        self.assertTrue(rp.can_fetch(PF.search_url("Qwen4-35B-A3B")))
        self.assertFalse(rp.can_fetch(PF.SITE + "/admin/x"))
        self.assertTrue(PF.api_allowed(PF.Robots("User-Agent: *\nAllow: /\n")))
        self.assertTrue(PF.api_allowed(PF.Robots("User-agent: *\nDisallow: /api\n\nUser-agent: omi-import-archive\n"
                                                 "Allow: /api/torrents\n")))


class RobotsAgentMatch(unittest.TestCase):
    def test_group_for_other_agent_whose_name_is_a_substring_does_not_apply(self):
        # "import" and "omi" are substrings of our token; their groups are not ours.
        rp = PF.Robots("User-agent: *\nDisallow: /api\n\nUser-agent: import\nAllow: /\n\nUser-agent: omi\nAllow: /\n")
        self.assertFalse(PF.api_allowed(rp))
        rp = PF.Robots("User-agent: *\nDisallow: /api\n\nUser-agent: OMI-Import-Archive\nAllow: /\n")
        self.assertTrue(PF.api_allowed(rp))


class PublicMetadata(Base):
    def test_public_api_is_used_without_a_robots_gate(self):
        f, op = self.fetcher(allow=False)
        items = list(PF.gather(f, repos=[], queries=[]))
        self.assertTrue([u for u in op.calls if "/api/" in u])
        self.assertNotIn(PF.ROBOTS_URL, op.calls)
        self.assertEqual(len([r for k, r in items if k == "ok"]), 11)
        rows = {r["btih"]: r for r in PF.lead_report(items)}
        self.assertEqual(len(rows), 12)
        self.assertFalse(any("robots.txt" in reason for row in rows.values() for reason in row["reasons"]))

    def test_aesoteric_is_admitted_after_complete_upstream_comparison(self):
        import omi_admission as A
        lead = LEAD["c82ee0eefdc42b2b44661533a267bb8b2ee3a61b"]
        f, op = self.fetcher(allow=False)
        items = list(PF.gather(f, leads=[lead], repos=[], queries=[], small_files=True))
        self.assertEqual([k for k, _ in items], ["ok"])
        rec = items[0][1]
        self.assertEqual(rec.btmh, lead["btmh"])
        self.assertEqual(rec.revision, "a7ad9bbd1001841e23cb8b311dba6e9c22550624")
        self.assertEqual(A.decide([A.code_for_review(r, rec, C) for r in rec.review_reasons]), A.ADMIT)
        self.assertTrue(any(c["claim"] == "origin_match" and c["result"] == "confirmed" for c in rec.claims))
        self.assertEqual(next(f["role"] for f in rec.files if f["path"].endswith(".basalt")), "weights")
        self.assertFalse(any(url.endswith((".basalt", ".npz")) for url in op.calls))
        rows = PF.parse_search(op.body(PF.search_url(lead["query"]))[1].decode())
        match = next(row for row in rows if row["btih"] == lead["btih"])
        self.assertEqual(match["repo"], lead["repo"])
        self.assertEqual(match["btmh"], lead["btmh"])
        self.assertEqual(match["revision"], "a7ad9bbd1001841e23cb8b311dba6e9c22550624")

    def test_fetch_fresh_pointer(self):
        f, op = self.fetcher(allow=False)
        body, meta, changed = PF.fetch_fresh(f, queries=["Inkling-2"])
        self.assertTrue(changed)
        self.assertEqual(meta["sha256"], C.sha256_hex(body))
        body2, meta2, changed2 = PF.fetch_fresh(f, queries=["Inkling-2"])
        self.assertFalse(changed2)
        self.assertEqual(meta["sha256"], meta2["sha256"])


class Leads(Base):
    """Original issue #3 leads and the later Aesoteric lead against recorded public answers."""

    @classmethod
    def setUpClass(cls):
        pass

    def setUp(self):
        super().setUp()
        self.items, self.op, self.f = self.run_leads()
        self.ok = {r.x: r for k, r in self.items if k == "ok"}
        self.rej = {it.get("btih"): it for k, it in self.items if k == "reject"}

    def test_every_lead_has_an_outcome(self):
        rows = PF.lead_report(self.items)
        self.assertEqual([r["btih"] for r in rows], [l["btih"] for l in PF.LEADS])
        self.assertEqual(len(self.ok), 11)
        self.assertNotIn("eligible", [r["status"] for r in rows])

    def test_inkling_revision_missing_upstream_is_held(self):
        it = self.rej["e9e45fb00d9f78d14b1f479d097a30db8e655404"]
        self.assertTrue(it["hold"])
        self.assertIn("cannot be read from the Hugging Face API", it["reason"])

    def test_records_are_grounded(self):
        for x, r in self.ok.items():
            self.assertIn(x, LEAD)
            self.assertEqual(r.archive, "pirateface")
            self.assertEqual(r.upstream_id, "hf:" + LEAD[x]["repo"])
            self.assertTrue(r.title.startswith(LEAD[x]["repo"]))
            self.assertNotIn("Pirate Face", r.title)
            self.assertEqual(r.cls, "review")
            self.assertFalse(any("reuse license" in reason for reason in r.review_reasons))
            self.assertEqual(r.downloads, [])
            tmpl, _ = C.build_listing(r)
            self.assertEqual(V.validate_event(tmpl, template=True), [])
            tags = [t[0] for t in tmpl["tags"]]
            self.assertNotIn("tr", tags)
            self.assertFalse(any("tracker" in json.dumps(t) or "/api/ws/" in json.dumps(t) for t in tmpl["tags"]))
            imp = [t for t in tmpl["tags"] if t[0] == "imported_from"][0]
            self.assertEqual(imp[1], "pirateface")
            self.assertTrue(imp[3].startswith(PF.SITE + "/api/torrents?repo="))
            self.assertFalse([c for c in r.claims if c["claim"] in ("availability", "package_equivalence")])

    def test_older_revision_lead(self):
        r = self.ok["cf0e8badfd27dedc8df2fff7c4c2699a7ceb67c5"]
        self.assertEqual(r.revision, "c06f0c19d9411aba77f8d5948f69ae825c7161cb")
        self.assertTrue(any("earlier revision" in x for x in r.review_reasons))
        self.assertTrue(r.btmh.startswith("1220"))

    def test_quant_subset_is_partial(self):
        r = self.ok["1b5b00e56814fdcbf01ef0823cf410dac6725d8b"]
        self.assertTrue(any("partial package" in x for x in r.review_reasons))
        self.assertIn("UD-Q4_K_XL", r.title)
        self.assertEqual(r.base_models, ["hf:Qwen/Qwen4-35B-A3B"])
        self.assertEqual(r.format, "gguf")

    def test_derivatives_need_review(self):
        for x in ("517d413627b151c12dbe27b9191b6e8d1bb29cc3", "dd860c6f9c32c3c6ee8da1f24757747f304df140",
                  "0e647c7622c5f27b7fc1cc080bc59a7f6bcb2d02", "4c80936ed91208e6475347d4575e30722ad2b837"):
            self.assertTrue(any(x_.startswith("derived from") for x_ in self.ok[x].review_reasons), x)

    def test_no_license_file(self):
        r = self.ok["6032c4eafa7dfac2f4cbf19be201640d81d46bf9"]
        self.assertIn("the torrent contains no license file", r.review_reasons)

    def test_lfs_hashes_match(self):
        r = self.ok["0e9914b1f1546cea4b100c0b1df8f24eff656ee9"]
        self.assertEqual(r.license, "MIT")
        self.assertFalse(any("contradictory" in x for x in r.review_reasons))
        self.assertTrue(any("comparison incomplete: 52 of 87" in x for x in r.review_reasons))
        self.assertTrue(r.size_matches_files)


class Cases(Base):
    REPO = "deepseek-ai/DeepSeek-V4.1-Flash"
    REV = "dba1be0a40aa45a94ad051997016db3960a90277"
    BTIH = "0e9914b1f1546cea4b100c0b1df8f24eff656ee9"

    def one(self, overrides, lead=None):
        ld = lead or dict(LEAD[self.BTIH])
        items, op, f = self.run_leads(overrides, leads=[ld])
        return items, op

    def hf(self, op):
        return json.loads(op.body(HF.info_url(self.REPO, self.REV))[1])

    def test_gated_terms_are_held_and_reposted_hash_unused(self):
        lead = {"label": "Kimi K3.1 Pro (reposted)", "btih": "ab" * 20, "repo": "moonshotai/Kimi-K3.1-Pro"}
        items, op = self.one({}, lead)
        self.assertEqual(len(items), 1)
        kind, it = items[0]
        self.assertEqual(kind, "reject")
        self.assertTrue(it["hold"])
        self.assertIn("accept-first license kimi-k3.1-pro", it["reason"])
        self.assertFalse([u for u in op.calls if "accept_terms" in u])

    def test_conditional_license(self):
        op = FixtureOpener()
        info = self.hf(op)
        info["cardData"]["license"] = "other"
        info["tags"] = [t for t in info["tags"] if not t.startswith("license:")]
        items, _ = self.one({HF.info_url(self.REPO, self.REV): (200, json.dumps(info).encode())})
        r = items[0][1]
        self.assertEqual(r.license, "LicenseRef-hf-other")
        self.assertTrue(any(x.startswith("conditional or unknown license") for x in r.review_reasons))

    def test_contradictory_hash(self):
        op = FixtureOpener()
        ans = pf_answer(op, self.REPO)
        lfs = [s["rfilename"] for s in self.hf(op)["siblings"] if s.get("lfs")]
        for f in ans["files"]:
            if f["path"] == lfs[0]:
                f["sha256"] = "0" * 64
        items, _ = self.one({PF.torrents_url(self.REPO): (200, json.dumps(ans).encode())})
        r = items[0][1]
        self.assertTrue(any(x.startswith("contradictory hash") for x in r.review_reasons))
        self.assertEqual([c["result"] for c in r.claims if c["claim"] == "origin_match"], ["unknown"])

    def test_malformed(self):
        op = FixtureOpener()
        for mutate, why in ((lambda a: a.update(revision="abc"), "40-hex"),
                            (lambda a: a.update(infohash="zz"), "invalid infohash"),
                            (lambda a: a["files"].append({"path": "../etc/passwd", "sha256": "0" * 64}), "unsafe"),
                            (lambda a: a.update(files=[]), "no file list")):
            ans = pf_answer(op, self.REPO)
            mutate(ans)
            f, _ = self.fetcher({PF.torrents_url(self.REPO): (200, json.dumps(ans).encode())})
            items = list(PF.gather(f, leads=[], repos=[self.REPO], queries=[]))
            kind, it = items[0]
            self.assertEqual(kind, "reject")
            self.assertIn(why, it["reason"])
            self.assertFalse(it.get("hold"))
        items, _ = self.one({PF.torrents_url(self.REPO): (200, b"not json")})
        self.assertEqual(items[0][0], "reject")

    def test_not_found(self):
        items, _ = self.one({}, {"label": "unknown hash", "btih": "f" * 40, "repo": self.REPO})
        kind, it = items[0]
        self.assertTrue(it["hold"])
        self.assertIn("infohash not found in Pirate Face public metadata", it["reason"])
        items, _ = self.one({}, {"label": "unlisted", "btih": "e" * 40, "repo": "example-org/not-on-pirateface"})
        self.assertIn("does not list", items[0][1]["reason"])

    def test_request_budget(self):
        f, op = self.fetcher(max_requests=2)
        items = list(PF.gather(f, repos=[], queries=[]))
        self.assertEqual(items[-1][0], "reject")
        self.assertIn("request budget", items[-1][1]["reason"])

    def test_dedup_against_openface_same_infohash(self):
        items, _ = self.one({})
        tmpl, _ = C.build_listing(items[0][1])
        of = copy.deepcopy(tmpl)
        of["tags"] = [t for t in of["tags"] if t[0] != "imported_from"] + [
            ["imported_from", "openface", "hf:%s@%s#btih:%s" % (self.REPO, self.REV, self.BTIH),
             "https://openface.co/api/v1/snapshot/catalog.jsonl"]]
        of.update(id="1" * 64, pubkey="2" * 64, created_at=1, sig="3" * 128)
        node = C.NodeIndex([of])
        self.assertEqual(PF.duplicates(tmpl, node), ["hf:%s@%s#btih:%s" % (self.REPO, self.REV, self.BTIH)])
        self.assertNotEqual(C.content_identity(tmpl), C.content_identity(of))
        rows = {r["btih"]: r for r in PF.lead_report(items, node)}
        self.assertEqual(rows[self.BTIH]["status"], "already indexed")

    def test_selection_and_ids(self):
        f, op = self.fetcher()
        items = list(PF.gather(f, repos=[], queries=[], selection={"zai-org/GLM-5.3-Flash"}))
        self.assertEqual([r.upstream_id for k, r in items if k == "ok"], ["hf:zai-org/GLM-5.3-Flash"])
        self.assertTrue(all("@" in it["id"] for k, it in items if k == "reject"))

    def test_archive_gather_wiring(self):
        f, op = self.fetcher(allow=False)
        import argparse
        a = argparse.Namespace(source=["pirateface"], no_hf=True, hf_small_files=False, cache=self.tmp)
        items = list(IA.gather(a, f, None))
        self.assertIn("pirateface", IA.SOURCES)
        self.assertTrue(any(k == "ok" for k, it in items))
        self.assertTrue(any("/api/torrents" in url for url in op.calls))

    def test_auto_publish_permitted(self):
        self.assertTrue(PF.AUTO_PUBLISH_PERMITTED)


if __name__ == "__main__":
    unittest.main()
