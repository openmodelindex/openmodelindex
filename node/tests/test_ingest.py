"""Tests for `omi ingest` (node/lib/omi_ingest.py), offline.

    python3 -m unittest node/tests/test_ingest.py
    OMI_STRFRY=/path/strfry OMI_NAK=/path/nak python3 -m unittest node/tests/test_ingest.py   # + real relay

Source data are the fake fixtures in node/tests/fixtures/ingest (a fake 6529-ai registry at two
commits, a fake OpenFace catalog, fake Hugging Face API answers), served by FixtureWeb through the
importers' Fetcher (an injected opener). Nothing goes to the network. Most tests use an in-memory
relay; RealRelay uses strfry and nak (skipped when they cannot be found), relay ports 18640-18642.
"""
import argparse
import contextlib
import copy
import email.message
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = os.path.join(HERE, "..")
FIX = os.path.join(HERE, "fixtures", "ingest")
sys.path.insert(0, os.path.join(NODE, "lib"))
import omi_cli as CLI  # noqa: E402
import omi_ingest as G  # noqa: E402
import omi_validate as V  # noqa: E402

COMMIT_A = "15544915f1aac8134777b28c185c72c8145593d9"
COMMIT_B = "47c9c01d2e30da2c14bab233e9d609441042e800"
PK = "ab" * 32
OTHER = "cd" * 32
STRFRY = os.environ.get("OMI_STRFRY") or shutil.which("strfry")
NAK = os.environ.get("OMI_NAK") or shutil.which("nak")


def _read(*parts):
    with open(os.path.join(FIX, *parts), "rb") as fh:
        return fh.read()


class Resp:
    def __init__(self, data, headers):
        self.data, self.headers, self.status = data, headers, 200

    def read(self, n=-1):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _headers(d):
    m = email.message.Message()
    for k, v in d.items():
        m[k] = v
    return m


class FixtureWeb:
    """urlopen stand-in serving the fixtures. commit: what commits/main answers. fail: {regex: "503"|"timeout"}."""

    def __init__(self, commit=COMMIT_A):
        self.commit = commit
        self.fail = {}
        self.log = []

    def body(self, url):
        m = re.match(r"^https://api\.github\.com/repos/6529-Collections/6529-ai/commits/([0-9a-z]+)$", url)
        if m:
            return _read("6529", "commits", (self.commit if m.group(1) == "main" else m.group(1)) + ".json")
        m = re.match(r"^https://raw\.githubusercontent\.com/6529-Collections/6529-ai/([0-9a-f]{40})/(.+)$", url)
        if m:
            sha, path = m.groups()
            if path in ("pins/registry/index.json", "pins/ipfs.tsv"):
                return _read("6529", sha, os.path.basename(path))
            if path.startswith("pins/registry/manifests/"):
                return _read("6529", "manifests", os.path.basename(path))
            if path in ("LICENSE", "NOTICE", "pins/README.md"):
                return _read("6529", os.path.basename(path))
        m = re.match(r"^https://huggingface\.co/api/models/([^/]+)/([^/]+)/revision/([0-9a-f]{40})\?blobs=true$", url)
        if m:
            return _read("hf", "%s__%s@%s.json" % m.groups())
        if url == "https://openface.co/api/v1/snapshot/catalog.jsonl":
            return _read("openface", "catalog.jsonl")
        raise FileNotFoundError(url)

    def __call__(self, req, timeout=None):
        url = req.full_url
        self.log.append(url)
        for pat, kind in self.fail.items():
            if re.search(pat, url):
                if kind == "timeout":
                    raise socket.timeout("timed out")
                raise urllib.error.HTTPError(url, int(kind), "fixture failure", _headers({}), None)
        try:
            data = self.body(url)
        except (FileNotFoundError, OSError):
            raise urllib.error.HTTPError(url, 404, "not found", _headers({}), None)
        etag = '"%s"' % G.hashlib.sha256(data).hexdigest()[:16]
        if req.get_header("If-none-match") == etag:
            raise urllib.error.HTTPError(url, 304, "not modified", _headers({"ETag": etag}), None)
        return Resp(data, _headers({"ETag": etag, "Content-Length": str(len(data))}))


class FakeRelay:
    """In-memory relay: ids are unique, like strfry. fail_after: publish calls that succeed before failures."""

    def __init__(self):
        self.store = {}
        self.calls = 0
        self.fail_after = None
        self.running = True

    def events(self):
        return list(self.store.values())

    def present(self, ids):
        return {i for i in ids if i in self.store}

    def ready(self):
        return self.running

    def publish(self, ev):
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise OSError("connection reset (simulated)")
        if ev["id"] in self.store:
            return False, "duplicate: have this event"
        self.store[ev["id"]] = ev
        return True, ""

    def listings(self):
        return [e for e in self.store.values() if e["kind"] in (V.KIND_TORRENT, V.KIND_LISTING)]

    def labels(self):
        return [e for e in self.store.values() if e["kind"] == V.KIND_LABEL]


class FakeSigner:
    def __init__(self, pubkey=PK, allowed=True):
        self.pk, self.allowed, self.signed = pubkey, allowed, 0

    def pubkey(self):
        return self.pk

    def sign(self, tmpl):
        if not self.allowed:
            raise AssertionError("signing is not allowed in this test")
        self.signed += 1
        ev = copy.deepcopy(tmpl)
        ev["pubkey"] = self.pk
        ev["id"] = G.event_id(self.pk, ev)
        ev["sig"] = "0" * 128
        return ev


def make_home(root, allow=""):
    home = os.path.join(root, "node")
    os.makedirs(home)
    with open(os.path.join(home, "omi.conf"), "w") as fh:
        fh.write("[node]\nname = ingest-test\nport = 18649\n")
    with open(os.path.join(home, "policy.conf"), "w") as fh:
        fh.write("[policy]\nallow_authors = %s\nblock_authors =\ndeny_ids_file = deny-ids.txt\n" % allow)
    with open(os.path.join(home, "deny-ids.txt"), "w") as fh:
        fh.write("# removed\n")
    return home


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="omi-ingest-test-")
        self.home = make_home(self.tmp)
        self.node = CLI.Node(self.home)
        self.web = FixtureWeb()
        self.relay = FakeRelay()
        self.signer = FakeSigner()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_ingest(self, mode="publish", auto=("6529",), sources=("6529", "openface"), only_approved=False,
                   labels_only=False, **kw):
        kw.setdefault("min_interval", 0)
        kw.setdefault("retries", 0)
        s = G.Settings(mode=mode, sources=sources, auto_publish=auto, **kw)
        f = G.make_fetcher(os.path.join(self.home, "ingest", "cache"), offline=s.offline,
                           max_requests=s.max_requests, timeout=5, retries=s.retries, min_interval=0, opener=self.web)
        with contextlib.redirect_stderr(io.StringIO()):
            return G.Ingest(self.node, s, fetcher=f, relay=self.relay, signer=self.signer).run(only_approved,
                                                                                               labels_only)

    def queue(self):
        return G.load_json(os.path.join(self.home, "ingest", "queue.json"), {}).get("items", {})

    def state(self):
        return G.load_json(os.path.join(self.home, "ingest", "state.json"), {})

    def staged(self):
        d = os.path.join(self.home, "ingest", "staged")
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def key_of(self, name):
        for k in self.queue():
            if name in k:
                return k
        raise AssertionError("%s not queued: %s" % (name, list(self.queue())))

    def listing_keys(self):
        return sorted(G.import_key(e) for e in self.relay.listings())

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = G.main(self.node, list(argv))
        return code, out.getvalue() + err.getvalue()


class Classification(Base):
    def test_review_mode_never_signs(self):
        self.signer.allowed = False
        code, sm = self.run_ingest(mode="review")
        self.assertEqual(code, 0, sm["errors"])
        c = sm["counts"]
        self.assertEqual(c["new-eligible"], 3)   # alpha-1b, beta-7b (conditional license), OpenFace model
        self.assertEqual(c["review"], 0)         # nothing needs a human
        self.assertEqual(c["rejected"], 3)       # broken-entry, dataset, malformed line
        self.assertEqual(self.relay.store, {})
        self.assertEqual(self.staged(), [])
        q = self.queue()
        alpha = q[self.key_of("alpha-1b")]
        self.assertEqual(alpha["class"], "new-eligible")
        self.assertEqual([r["code"] for r in alpha["reasons"]], ["review-mode"])
        self.assertIsNone(sm["reasons"].get("source-review-only"))
        self.assertEqual(sm["queue"]["needs_human"], 0)

    def test_malformed_rejected_with_reason_run_succeeds(self):
        code, sm = self.run_ingest(mode="review")
        self.assertEqual(code, 0)
        reasons = {r["id"]: r["reason"] for r in sm["rejected"]}
        self.assertIn("manifestSha256", reasons["broken-entry"])
        self.assertTrue(any(k.startswith("line ") and "unparseable" in v for k, v in reasons.items()), reasons)
        self.assertTrue(any("dataset" in v for v in reasons.values()), reasons)
        self.assertTrue(os.path.exists(os.path.join(self.home, "ingest", "runs", sm["run_id"] + ".json")))

    def test_conditional_license_is_admitted_and_shown_as_declared(self):
        """A restrictive model license is displayed accurately, never a reason to hold (catalog/ADMISSION.md)."""
        code, sm = self.run_ingest(mode="review")
        beta = self.queue()[self.key_of("beta-7b")]
        self.assertEqual(beta["class"], "new-eligible")
        codes = {r["code"] for r in beta["reasons"]}
        self.assertIn("license-terms", codes)
        self.assertNotIn("license-conflict", codes)   # a named license and Hugging Face "other" agree
        self.assertTrue(any("conditional" in r["text"] for r in beta["reasons"]), beta["reasons"])
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        [lst] = [e for e in self.relay.listings() if "beta-7b" in G.import_key(e)]
        self.assertEqual(V.tag_value(lst, "license"), "LicenseRef-acme-community")

    def test_new_eligible_needs_publish_mode_and_allowed_source(self):
        code, sm = self.run_ingest(mode="publish", auto=())
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(self.relay.store, {})
        alpha = self.queue()[self.key_of("alpha-1b")]
        self.assertEqual([r["code"] for r in alpha["reasons"]], ["source-not-auto-publish"])
        self.assertEqual(alpha["class"], "new-eligible")   # eligible, not a question for a human
        code, sm = self.run_ingest(mode="publish", auto=("6529",))
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(len(self.relay.listings()), 2)
        self.assertTrue(all("alpha-1b" in k or "beta-7b" in k for k in self.listing_keys()))
        for k in self.listing_keys():
            self.assertNotIn(k, self.queue())

    def test_held_lead_is_deferred_never_queued_and_cannot_be_approved(self):
        """A lead the source could not confirm (issue #3: missing evidence) is deferred with its reason and
        retried automatically; it never reaches the review queue, is never published and cannot be approved."""
        import types
        from unittest import mock
        fake = types.ModuleType("source_pirateface")
        fake.fetch_fresh = lambda f: (b"leads", {"sha256": "ab" * 32}, True)
        IA = G.imp()["IA"]
        orig = IA.gather

        def gather(ns, f, sel):
            if ns.source == ["pirateface"]:
                yield "reject", {"source": "pirateface", "id": "lab/model-x@0123abcd", "hold": True,
                                 "reason": "gated: account and license acceptance required"}
                return
            yield from orig(ns, f, sel)
        with mock.patch.dict(sys.modules, {"source_pirateface": fake}), mock.patch.object(IA, "gather", gather):
            code, sm = self.run_ingest(sources=("pirateface",), auto=("6529", "pirateface"))
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(self.queue(), {})
        self.assertEqual(sm["counts"]["deferred"], 1)
        d = self.state()["deferred"]["lab/model-x@0123abcd"]
        self.assertEqual(d["code"], "held-other")
        self.assertGreater(d["next_retry"], d["last_tried"])
        self.assertEqual(self.relay.store, {})
        code, out = self.cli("approve", "lab/model-x@0123abcd")
        self.assertNotEqual(code, 0)
        self.assertIn("not in the review queue", out)
        # An entry left in an old queue by an earlier version still cannot be approved.
        q = {"version": 1, "items": {"lab/model-x@0123abcd": {"key": "lab/model-x@0123abcd", "id": "x", "held": True,
                                                               "source": "pirateface", "reasons": []}}}
        G.write_json(os.path.join(self.home, "ingest", "queue.json"), q)
        code, out = self.cli("approve", "lab/model-x@0123abcd")
        self.assertNotEqual(code, 0)
        self.assertIn("cannot be approved", out)

    def test_openface_auto_publishes_facts_only(self):
        """OpenFace's collection question is resolved (catalog/ADMISSION.md): its records go through the same
        rules as every source. Only identifiers come from OpenFace; its text is never copied (issue #1)."""
        code, sm = self.run_ingest(auto=G.ALL)
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(sm["auto_publish"], ["6529", "openface"])
        [of] = [e for e in self.relay.listings() if "open-model" in G.import_key(e)]
        self.assertEqual(V.tag_value(of, "license"), "Apache-2.0")   # from Hugging Face, not the catalog
        tmpl_contents = json.dumps(self.relay.events())
        self.assertNotIn("must not be copied", tmpl_contents)

    def test_review_only_source_never_auto_publishes(self):
        """A source whose collection terms are unresolved (Pirate Face) never publishes on its own, whatever
        OMI_INGEST_AUTO_PUBLISH says: records that meet every rule wait for a human."""
        from unittest import mock
        with mock.patch.dict(G.NO_AUTO_PUBLISH, {"openface": "test: terms unresolved"}):
            code, sm = self.run_ingest(auto=("6529", "openface"))
        self.assertEqual(code, 0, sm["errors"])
        self.assertTrue(any("openface" in w and "refused" in w for w in sm["warnings"]), sm["warnings"])
        self.assertFalse(any("open-model" in k for k in self.listing_keys()))
        of = self.queue()[self.key_of("open-model")]
        self.assertEqual(of["class"], "review")
        self.assertEqual([r["code"] for r in of["reasons"]], ["source-review-only"])
        self.assertEqual(sm["queue"]["needs_human"], 1)
        self.assertNotIn("pirateface", G.DEFAULT_SOURCES)
        self.assertIn("pirateface", G.NO_AUTO_PUBLISH)

    def test_published_listing_and_labels(self):
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        lsts = self.relay.listings()
        self.assertEqual(len(lsts), 2)
        for lst in lsts:
            self.assertEqual(V.validate_event(lst), [])
        labs = self.relay.labels()
        self.assertTrue(labs)
        for lab in labs:
            self.assertEqual(V.validate_event(lab), [])
            self.assertIn(V.tag_value(lab, "e"), {l["id"] for l in lsts})
            if V.tag_value(lab, "l") == "locator_availability":
                self.assertEqual(V.tag_value(lab, "result"), "unknown")
        self.assertEqual(sm["counts"]["published_listings"], 2)
        self.assertEqual(sm["counts"]["published_labels"], len(labs))

    def test_cross_source_same_package_is_not_listed_twice(self):
        # Another archive already listed the OpenFace torrent (same infohash and files, other import key).
        _, sm = self.run_ingest(mode="review", sources=("openface",))
        key = self.key_of("open-model")
        sys.path.insert(0, G.importers_dir())
        f = G.make_fetcher(os.path.join(self.home, "ingest", "cache"), offline=True, opener=self.web)
        IA = G.imp()["IA"]
        ns = argparse.Namespace(source=["openface"], openface_catalog=None, no_hf=False, hf_small_files=False,
                                commit=None, cache=None)
        rec = next(o for k, o in IA.gather(ns, f, None) if k == "ok")
        tmpl, _ = G.imp()["C"].build_listing(rec)
        for t in tmpl["tags"]:
            if t[0] == "imported_from":
                t[1], t[2] = "pirateface", "pirateface:" + t[2]
        tmpl["created_at"] = 1797000000
        ev = FakeSigner(OTHER).sign(tmpl)
        self.relay.store[ev["id"]] = ev
        code, sm = self.run_ingest(mode="review", sources=("openface",))
        self.assertEqual(code, 0, sm["errors"])
        self.assertNotIn(key, self.queue())
        self.assertEqual(sm["counts"]["unchanged"], 1)
        self.assertEqual(sm["reasons"].get("already-indexed"), 1)

    def test_settings(self):
        with self.assertRaises(G.IngestError):
            G.Settings.from_env({"OMI_INGEST": "yes"})
        with self.assertRaises(G.IngestError):
            G.Settings.from_env({"OMI_INGEST": "review", "OMI_INGEST_SOURCES": "6529 nowhere"})
        s = G.Settings.from_env({"OMI_INGEST": "publish", "OMI_INGEST_AUTO_PUBLISH": "openface pirateface 6529"})
        allowed, warnings = s.effective_auto()
        self.assertEqual(allowed, ["openface", "6529"])
        self.assertEqual(len(warnings), 1)                       # pirateface: refused
        self.assertIn("refused", warnings[0])
        d = G.Settings.from_env({})
        self.assertEqual(d.mode, "off")
        self.assertEqual(d.sources, ["6529", "openface"])        # Pirate Face is off by default
        self.assertEqual(d.effective_auto(), (["6529", "openface"], []))   # empty: every resolved source
        s = G.Settings.from_env({"OMI_INGEST_SOURCES": "6529 openface pirateface"})
        allowed, warnings = s.effective_auto()
        self.assertEqual(allowed, ["6529", "openface"])
        self.assertTrue(warnings and "pirateface" in warnings[0])
        self.assertEqual(G.Settings.from_env({"OMI_INGEST_AUTO_PUBLISH": "none"}).effective_auto(), ([], []))
        self.assertEqual(G.Settings.from_env({"OMI_INGEST_AUTO_PUBLISH": "all"}).auto_publish, G.ALL)
        code, sm = self.run_ingest(mode="off")
        self.assertEqual(code, 0)
        self.assertEqual(self.web.log, [])

    def test_missing_source_module_fails_cleanly(self):
        code, sm = self.run_ingest(mode="review", sources=("6529", "pirateface"))
        if "pirateface" in getattr(G.imp()["IA"], "SOURCES", ()):
            self.skipTest("pirateface importer present")
        self.assertEqual(code, 2)
        self.assertIsNone(sm["source_status"]["6529"]["error"])
        self.assertIn("pirateface", sm["source_status"])
        self.assertIn(self.key_of("alpha-1b"), self.queue())


class Dedup(Base):
    def test_two_runs_no_duplicates(self):
        code, sm1 = self.run_ingest()
        self.assertEqual(code, 0, sm1["errors"])
        n, calls = len(self.relay.store), self.relay.calls
        code, sm2 = self.run_ingest()
        self.assertEqual(code, 0, sm2["errors"])
        self.assertEqual(len(self.relay.store), n)
        self.assertEqual(self.relay.calls, calls)
        self.assertEqual(sm2["counts"]["published_listings"], 0)
        self.assertEqual(sm2["counts"]["unchanged"], 2)   # alpha-1b and beta-7b
        self.assertFalse(sm2["source_status"]["6529"]["changed"])
        self.assertFalse(sm2["source_status"]["openface"]["changed"])
        self.assertEqual(sm2["fetch"]["not_modified"], 2)   # both pointers answered 304

    def test_commit_bump_with_unchanged_content(self):
        self.run_ingest()
        [alpha] = [e for e in self.relay.listings() if "alpha-1b" in G.import_key(e)]
        self.web.commit = COMMIT_B
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        self.assertTrue(sm["source_status"]["6529"]["changed"])
        self.assertEqual(sm["counts"]["unchanged"], 2)       # alpha, beta: same identity at the new commit
        self.assertEqual(sm["counts"]["published_listings"], 1)  # gamma-2b is new
        keys = self.listing_keys()
        self.assertEqual(len(keys), 3)
        self.assertTrue(any("gamma-2b" in k for k in keys))
        for ev in self.relay.listings():
            self.assertFalse([t for t in ev["tags"] if t[0] == "e"], "no supersession")
        self.assertIn(alpha["id"], self.relay.store)
        # HF data for alpha was not fetched again (only new or changed entries are checked upstream).
        self.assertFalse([u for u in self.web.log[-20:] if "alpha-1b/revision" in u and self.web.log.count(u) > 1])

    def test_partial_publication_then_recovery(self):
        self.relay.fail_after = 2   # listing and first label accepted, then the connection fails
        code, sm = self.run_ingest()
        self.assertEqual(code, 2)
        self.assertTrue(any("failed" in e for e in sm["errors"]), sm["errors"])
        self.assertEqual(len(self.staged()), 1)
        self.assertEqual(len(self.relay.store), 2)
        self.relay.fail_after = None
        calls = self.relay.calls
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(self.staged(), [])
        self.assertEqual(len(self.relay.listings()), 2)
        n = len(self.relay.store)
        self.assertEqual(self.relay.calls - calls, n - 2)    # only the missing events were sent
        code, sm = self.run_ingest()
        self.assertEqual(len(self.relay.store), n)

    def test_stuck_batch_does_not_stop_discovery(self):
        self.relay.fail_after = 2
        self.run_ingest()
        self.assertEqual(len(self.staged()), 1)
        self.relay.fail_after = 0           # the relay now refuses everything
        code, sm = self.run_ingest()
        self.assertEqual(code, 2)
        self.assertTrue(any("earlier staged batch" in e for e in sm["errors"]), sm["errors"])
        self.assertIsNone(sm["source_status"]["6529"]["error"])     # sources were still checked
        self.assertIn(self.key_of("open-model"), self.queue())    # and the queue still updated
        self.assertEqual(len(self.staged()), 1)

    def test_lineage_correction_is_automatic_and_supersedes_once(self):
        """Issue #2: a quantized package this node listed without its base model. When the upstream states
        the base model, the correction is objective: review mode reports it, a publish run publishes a
        corrected listing that supersedes this node's own listing, once."""
        from unittest import mock
        self.run_ingest()
        [old] = [e for e in self.relay.listings() if "alpha-1b" in G.import_key(e)]
        n_listings = len(self.relay.listings())
        C = G.imp()["C"]
        orig = C.build_listing

        def build(rec, *a, **kw):
            tmpl, info = orig(rec, *a, **kw)
            if "alpha-1b" in rec.key:
                tmpl["tags"].insert(1, ["quantization", "Q8_0"])
                tmpl["tags"].insert(1, ["base_model", "hf:example/alpha-base"])
            return tmpl, info
        with mock.patch.object(C, "build_listing", build):
            self.signer.allowed = False
            code, sm = self.run_ingest(mode="review")
            self.assertEqual(code, 0, sm["errors"])
            e = self.queue()[self.key_of("alpha-1b")]
            self.assertEqual(e["class"], "new-eligible")                    # not a question for a human
            self.assertIn("lineage", [r["code"] for r in e["reasons"]])
            self.assertEqual(len(self.relay.listings()), n_listings)        # review mode publishes nothing
            self.signer.allowed = True
            code, sm = self.run_ingest()
            self.assertEqual(code, 0, sm["errors"])
            new = [l for l in self.relay.listings() if "alpha-1b" in G.import_key(l) and l["id"] != old["id"]]
            self.assertEqual(len(new), 1)
            self.assertEqual(V.tag_value(new[0], "base_model"), "hf:example/alpha-base")
            self.assertIn(["e", old["id"], "", "supersedes"], new[0]["tags"])
            n = len(self.relay.store)
            code, sm = self.run_ingest()
            self.assertEqual(code, 0, sm["errors"])
            self.assertEqual(len(self.relay.store), n)                      # no second correction

    def test_withdrawn_id_never_republished(self):
        self.run_ingest()
        [alpha] = [e for e in self.relay.listings() if "alpha-1b" in G.import_key(e)]
        w = {"kind": 1985, "content": "withdrawn", "created_at": alpha["created_at"] + 5, "tags": [
            ["t", "omi-v0.2"], ["L", "org.openmodelindex"], ["l", "withdrawn", "org.openmodelindex"],
            ["e", alpha["id"]], ["result", "confirmed"], ["observed_at", "1797000000"], ["method", "author decision"]]}
        ev = self.signer.sign(w)
        self.relay.store[ev["id"]] = ev
        n = len(self.relay.store)
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(sm["counts"]["denied"], 1)
        self.assertEqual(len(self.relay.store), n)

    def test_removed_id_never_republished(self):
        self.run_ingest()
        removed = self.relay.listings()
        for i in [i for i, e in self.relay.store.items()]:
            del self.relay.store[i]          # `omi remove` deletes and adds the id to deny-ids.txt
        with open(os.path.join(self.home, "deny-ids.txt"), "a") as fh:
            for ev in removed:
                fh.write(ev["id"] + "  # test\n")
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(sm["counts"]["denied"], len(removed))
        self.assertEqual(self.relay.listings(), [])

    def test_change_to_own_listing_is_superseded_automatically(self):
        """The source's record changed (same import key, different package identity) and the new record
        meets every rule: a publish run supersedes this node's own listing; no human is needed."""
        self.run_ingest()
        [alpha] = [e for e in self.relay.listings() if "alpha-1b" in G.import_key(e)]
        # Our earlier listing for the same import key with a different file list: a change.
        tmpl = {k: copy.deepcopy(alpha[k]) for k in ("kind", "content", "tags", "created_at")}
        for t in tmpl["tags"]:
            if t[0] == "file" and t[1] == "config.json":
                t[2] = str(int(t[2]) + 1)
        tmpl["created_at"] += 10
        del self.relay.store[alpha["id"]]
        ev = self.signer.sign(tmpl)
        self.relay.store[ev["id"]] = ev
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        self.assertNotIn(self.listing_keys()[0], self.queue())
        new = [l for l in self.relay.listings() if "alpha-1b" in G.import_key(l) and l["id"] != ev["id"]]
        self.assertEqual(len(new), 1)
        self.assertIn(["e", ev["id"], "", "supersedes"], new[0]["tags"])
        self.assertEqual(sm["reasons"].get("correction"), 1)


class Operator(Base):
    def test_reject_is_honoured(self):
        self.run_ingest(mode="review")
        key = self.key_of("beta-7b")
        code, out = self.cli("reject", G.short_id(key), "--note", "not redistributable")
        self.assertEqual(code, 0, out)
        self.assertNotIn(key, self.queue())
        code, sm = self.run_ingest(mode="review")
        self.assertEqual(sm["counts"]["denied"], 1)
        self.assertNotIn(key, self.queue())
        self.assertEqual(sm["reasons"].get("operator-rejected"), 1)

    def test_approve_publishes_on_next_publish_run(self):
        """Approval is the exceptional path, for a review question (here: a source whose terms are unresolved)."""
        from unittest import mock
        with mock.patch.dict(G.NO_AUTO_PUBLISH, {"openface": "test: terms unresolved"}):
            self.run_ingest(mode="review")
            key = self.key_of("open-model")
            self.assertEqual(self.queue()[key]["class"], "review")
            code, out = self.cli("approve", key)
            self.assertEqual(code, 0, out)
            self.run_ingest(mode="review")
            self.assertEqual(self.relay.store, {})
            self.assertEqual(self.queue()[key]["decision"], "approved")
            code, sm = self.run_ingest(mode="publish", auto=())
            self.assertEqual(code, 0, sm["errors"])
            self.assertEqual(self.listing_keys(), [key])
        code, out = self.cli("approve", "nonexistent")
        self.assertEqual(code, 2)

    def test_review_and_status_commands(self):
        self.run_ingest(mode="review")
        code, out = self.cli("review", "--json")
        self.assertEqual(code, 0)
        doc = json.loads(out)
        self.assertEqual(doc["total"], 3)
        code, out = self.cli("review", "--reason", "license")
        self.assertIn("beta-7b", out)
        self.assertNotIn("alpha-1b", out)
        code, out = self.cli("status", "--json")
        st = json.loads(out)
        self.assertEqual(st["queue"]["size"], 3)
        self.assertEqual(len(st["runs"]), 1)
        code, out = self.cli("status")
        self.assertIn("review queue: 3", out)

    def test_allowlist_without_node_key(self):
        with open(os.path.join(self.home, "policy.conf"), "w") as fh:
            fh.write("[policy]\nallow_authors = %s\n" % OTHER)
        code, sm = self.run_ingest()
        self.assertEqual(code, 2)
        self.assertTrue(any("not in allow_authors" in e for e in sm["errors"]), sm["errors"])
        self.assertEqual(self.relay.store, {})
        self.assertEqual(self.signer.signed, 0)
        self.assertEqual(len(self.staged()), 1)
        code, sm = self.run_ingest()      # still refused, nothing staged twice
        self.assertEqual(code, 2)
        self.assertEqual(len(self.staged()), 1)
        with open(os.path.join(self.home, "policy.conf"), "w") as fh:
            fh.write("[policy]\nallow_authors = %s %s\n" % (OTHER, PK))
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(self.staged(), [])
        self.assertEqual(len(self.relay.listings()), 2)


class Failures(Base):
    def test_network_failures_keep_previous_state(self):
        code, _ = self.run_ingest(mode="review")
        self.assertEqual(code, 0)
        state, queue = self.state()["sources"], self.queue()
        self.web.commit = COMMIT_B
        self.web.fail = {r"commits/main": "503", r"catalog\.jsonl": "timeout"}
        code, sm = self.run_ingest(mode="review", retries=1)
        self.assertEqual(code, 2)
        self.assertEqual(len(sm["errors"]), 2)
        self.assertTrue(all("discovery failed" in e for e in sm["errors"]), sm["errors"])
        self.assertEqual(self.state()["sources"], state)
        self.assertEqual(set(self.queue()), set(queue))
        self.assertTrue(os.path.exists(os.path.join(self.home, "ingest", "runs", sm["run_id"] + ".json")))
        self.assertGreaterEqual(sm["fetch"]["failures"], 2)

    def test_upstream_timeout_defers_item(self):
        self.run_ingest()
        self.web.commit = COMMIT_B
        self.web.fail = {r"acme/gamma-2b/revision": "timeout"}
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(sm["counts"]["deferred"], 1)
        self.assertFalse(any("gamma" in k for k in self.queue()))
        self.web.fail = {}
        code, sm = self.run_ingest()
        self.assertEqual(sm["counts"]["published_listings"], 1)

    def test_request_budget(self):
        code, sm = self.run_ingest(mode="review", max_requests=3)
        self.assertTrue(sm["fetch"]["budget_reached"])
        self.assertLessEqual(sm["fetch"]["requests"], 3 * 2)     # per source: 6529 and openface
        # The first source using up its share does not starve the second one.
        self.assertTrue(any("openface.co" in u for u in self.web.log), self.web.log)

    def test_stale_lock_is_recovered(self):
        lock = os.path.join(self.home, "ingest", "lock")
        os.makedirs(os.path.dirname(lock))
        p = subprocess.run([sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True)
        with open(lock, "w") as fh:
            fh.write(p.stdout.strip())       # pid of a process that has exited
        code, sm = self.run_ingest(mode="review")
        self.assertEqual(code, 0, sm and sm["errors"])

    def test_live_lock_exits_3(self):
        lock = os.path.join(self.home, "ingest", "lock")
        os.makedirs(os.path.dirname(lock))
        holder = subprocess.Popen([sys.executable, "-c", "import fcntl,os,sys,time\n"
                                   "fd=os.open(sys.argv[1],os.O_RDWR|os.O_CREAT,0o600)\n"
                                   "fcntl.flock(fd,fcntl.LOCK_EX)\nprint('held',flush=True)\ntime.sleep(60)", lock],
                                  stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), "held")
            code, sm = self.run_ingest(mode="review")
            self.assertEqual(code, 3)
            self.assertIsNone(sm)
            code, out = self.cli("reject", "x")
            self.assertEqual(code, 3)
            self.assertIn("another ingest run is in progress", out)
        finally:
            holder.kill()
            holder.wait()
            holder.stdout.close()
        code, sm = self.run_ingest(mode="review")
        self.assertEqual(code, 0)

    def test_disk_bounds(self):
        for _ in range(4):
            self.run_ingest(mode="review", keep_runs=2, cache_max_bytes=4000, log_max_bytes=400, queue_max=2)
        ing = os.path.join(self.home, "ingest")
        self.assertEqual(len(os.listdir(os.path.join(ing, "runs"))), 2)
        self.assertLessEqual(CLI.dir_bytes(os.path.join(ing, "cache")), 4000)
        self.assertLessEqual(os.path.getsize(os.path.join(ing, "ingest.log")), 400)
        self.assertTrue(os.path.exists(os.path.join(ing, "ingest.log.1")))
        self.assertEqual(len(self.queue()), 2)
        mode = os.stat(os.path.join(ing, "queue.json")).st_mode & 0o777
        self.assertEqual(mode, 0o600)
        self.assertEqual(os.stat(ing).st_mode & 0o777, 0o700)


def _h(s):
    return G.hashlib.sha256(s.encode()).hexdigest()


def _h1(s):
    return G.hashlib.sha1(s.encode()).hexdigest()


class SynthWeb(FixtureWeb):
    """A generated fake source set: n6529 permissive 6529 entries and nof OpenFace models, all with
    matching fake Hugging Face answers (the shape of the 27-listing seed catalog)."""

    COMMIT = _h1("synthetic-6529-commit")

    def __init__(self, n6529=24, nof=3):
        FixtureWeb.__init__(self, self.COMMIT)
        K = G.imp()["K"]
        raw = "https://raw.githubusercontent.com/6529-Collections/6529-ai/%s/" % self.COMMIT
        self.urls = {"https://api.github.com/repos/6529-Collections/6529-ai/commits/" + self.COMMIT: json.dumps(
            {"sha": self.COMMIT, "commit": {"committer": {"date": "2026-12-03T10:00:00Z"}}}).encode()}
        models, rows = [], ["model\tfile\tcid\tsha256\tbytes"]
        for i in range(n6529):
            name, repo = "synth-%02d" % i, "acme/synth-%02d" % i
            rev = _h1("rev:" + repo)
            files = [("config.json", 100 + i, False, None), ("model.safetensors", 3000000 + i, True, "weights"),
                     ("LICENSE", 1000 + i, False, "license")]
            man = {"schema": "6529.ai.manifest.v2", "name": "Synth %d" % i, "publisher": "acme",
                   "format": "safetensors", "license": {"spdx": "Apache-2.0", "class": "permissive"},
                   "files": [dict({"path": p, "bytes": n, "sha256": _h(name + p), "gitSha1": _h1(name + p),
                                   "source": {"repo": repo, "revision": rev, "path": p}},
                                  **({"role": r} if r else {})) for p, n, lfs, r in files]}
            mb = json.dumps(man, sort_keys=True).encode()
            self.urls[raw + "pins/registry/manifests/%s.json" % name] = mb
            folder = K.raw_block_cid(("folder:" + name).encode())
            models.append({"name": name, "kind": "model", "manifestSha256": G.hashlib.sha256(mb).hexdigest(),
                           "manifestCid": K.raw_block_cid(mb), "filesCid": folder,
                           "totalBytes": sum(f[1] for f in files)})
            rows.append("%s\t(directory)\t%s\t\t" % (name, folder))
            for p, n, lfs, r in files:
                rows.append("%s\t%s\t%s\t%s\t%d" % (name, p, K.raw_block_cid(p.encode() + name.encode()),
                                                    _h(name + p), n))
            self.urls["https://huggingface.co/api/models/%s/revision/%s?blobs=true" % (repo, rev)] = json.dumps(
                {"id": repo, "sha": rev, "cardData": {"license": "apache-2.0"}, "siblings": [
                    dict({"rfilename": p, "size": n, "blobId": _h1(name + p)},
                         **({"lfs": {"sha256": _h(name + p), "size": n}} if lfs else {})) for p, n, lfs, r in files]}
            ).encode()
        self.urls[raw + "pins/registry/index.json"] = json.dumps(
            {"schema": "6529.ai.registry-index.v1", "models": models}).encode()
        self.urls[raw + "pins/ipfs.tsv"] = ("\n".join(rows) + "\n").encode()
        for f in ("LICENSE", "NOTICE", "pins/README.md"):
            self.urls[raw + f] = _read("6529", os.path.basename(f))
        lines = []
        for i in range(nof):
            repo = "acme/of-model-%d" % i
            rev = _h1("rev:" + repo)
            files = [{"path": "model.safetensors", "size_bytes": 4000000 + i, "sha256": _h(repo + "w")},
                     {"path": "LICENSE", "size_bytes": 1200 + i, "sha256": _h(repo + "l")}]
            lines.append(json.dumps({"manifest": {
                "schema_version": "openface.manifest.v1", "repo_id": repo, "revision": rev, "repo_type": "model",
                "infohash_v1": _h1(repo + "v1"), "infohash_v2": _h(repo + "v2"),
                "total_size_bytes": sum(f["size_bytes"] for f in files), "files": files,
                "created_at": "2026-12-02T09:00:00Z", "license": "apache-2.0", "attestations": []}}))
            self.urls["https://huggingface.co/api/models/%s/revision/%s?blobs=true" % (repo, rev)] = json.dumps(
                {"id": repo, "sha": rev, "cardData": {"license": "apache-2.0"}, "siblings": [
                    {"rfilename": f["path"], "size": f["size_bytes"], "blobId": _h1(repo + f["path"]),
                     "lfs": {"sha256": f["sha256"], "size": f["size_bytes"]}} for f in files]}).encode()
        self.urls["https://openface.co/api/v1/snapshot/catalog.jsonl"] = ("\n".join(lines) + "\n").encode()

    def body(self, url):
        if url == "https://api.github.com/repos/6529-Collections/6529-ai/commits/main":
            return self.urls["https://api.github.com/repos/6529-Collections/6529-ai/commits/" + self.COMMIT]
        if url in self.urls:
            return self.urls[url]
        raise FileNotFoundError(url)


def seed_listings(web, cache, signer, store, other_signer=None, other_match=None):
    """Sign every source record as a listing, without labels (like the initial catalog publication).
    Records whose key contains other_match are signed by other_signer. Returns {listing id: claims}
    for the listings signed by signer."""
    I = G.imp()
    f = G.make_fetcher(cache, opener=web, min_interval=0, retries=0)
    out = {}
    for src in ("6529", "openface"):
        ns = argparse.Namespace(source=[src], openface_catalog=None, no_hf=False, hf_small_files=False,
                                commit=SynthWeb.COMMIT if src == "6529" else None, cache=cache)
        for kind, rec in I["IA"].gather(ns, f, None):
            assert kind == "ok", rec
            tmpl, _ = I["C"].build_listing(rec)
            CLI.normalize_template(tmpl)
            tmpl["created_at"] = rec.created_at
            theirs = other_match and other_match in rec.key
            ev = (other_signer if theirs else signer).sign(tmpl)
            store[ev["id"]] = ev
            if not theirs:
                out[ev["id"]] = G.applicable_claims(rec.claims)
    return out


class Labels(Base):
    def setUp(self):
        Base.setUp(self)
        # 27 listings signed by this node's key (24 from 6529, 3 from OpenFace) and one more signed by
        # another author, all without labels.
        self.web = SynthWeb(n6529=25, nof=3)
        self.claims = seed_listings(self.web, os.path.join(self.tmp, "seed-cache"), self.signer, self.relay.store,
                                    FakeSigner(OTHER), "synth-24@")
        self.assertEqual(len(self.claims), 27)
        self.assertEqual(len(self.relay.listings()), 28)
        self.other_id = [e["id"] for e in self.relay.listings() if e["pubkey"] == OTHER][0]
        self.expected = sum(len(c) for c in self.claims.values())

    def test_seed_node_without_labels_gets_them_once(self):
        self.assertEqual(self.relay.labels(), [])
        self.signer.allowed = False
        code, sm = self.run_ingest(mode="review")
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(sm["labels"]["missing"], self.expected)
        self.assertEqual(sm["labels"]["listings"], 27)
        self.assertTrue(any("labels missing" in w for w in sm["warnings"]))
        self.assertEqual(self.relay.labels(), [])
        self.signer.allowed = True
        code, sm = self.run_ingest(mode="publish", auto=())
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(sm["counts"]["published_labels"], self.expected)
        self.assertEqual(sm["counts"]["published_listings"], 0)
        labs = self.relay.labels()
        self.assertEqual(len(labs), self.expected)
        for lab in labs:
            self.assertEqual(V.validate_event(lab), [])
            target = V.tag_value(lab, "e")
            self.assertIn(target, self.claims)
            self.assertNotEqual(target, self.other_id)
            if V.tag_value(lab, "l") in ("locator_availability", "redistribution_permission"):
                self.assertEqual(V.tag_value(lab, "result"), "unknown")
        n = len(self.relay.store)
        code, sm = self.run_ingest(mode="publish", auto=())
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(sm["counts"]["published_labels"], 0)
        self.assertEqual(sm["labels"]["missing"], 0)
        self.assertEqual(len(self.relay.store), n)
        self.assertEqual(self.staged(), [])

    def test_backfill_is_retry_safe(self):
        self.relay.fail_after = 10
        code, sm = self.run_ingest(mode="publish", auto=())
        self.assertEqual(code, 2)
        self.assertEqual(len(self.staged()), 1)
        self.assertEqual(len(self.relay.labels()), 10)
        self.relay.fail_after = None
        calls = self.relay.calls
        code, sm = self.run_ingest(mode="publish", auto=())
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(self.staged(), [])
        self.assertEqual(len(self.relay.labels()), self.expected)
        self.assertEqual(self.relay.calls - calls, self.expected - 10)

    def test_existing_statement_is_not_duplicated(self):
        target = sorted(self.claims)[0]
        c = self.claims[target][0]
        t = G.imp()["C"].label_template(target, c["claim"], "unknown", "an earlier, differently worded method",
                                        1797000000, "earlier", c.get("locator"), created_at=1797000000)
        ev = self.signer.sign(t)
        self.relay.store[ev["id"]] = ev
        code, sm = self.run_ingest(mode="publish", auto=())
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(sm["counts"]["published_labels"], self.expected - 1)

    def test_labels_command_reports_and_never_stages_listings(self):
        code, sm = self.run_ingest(mode="publish", auto=("6529",), labels_only=True)
        self.assertEqual(code, 0, sm["errors"])
        self.assertTrue(sm["labels_only"])
        self.assertEqual(sm["counts"]["published_labels"], self.expected)
        self.assertEqual(self.queue(), {})


@unittest.skipUnless(STRFRY and NAK, "strfry and nak are required (set OMI_STRFRY and OMI_NAK)")
class RealRelay(unittest.TestCase):
    PORT_A, PORT_B, PORT_C = 18640, 18641, 18642

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="omi-ingest-relay-")
        cls.env = dict(os.environ, OMI_STRFRY=STRFRY, OMI_NAK=NAK)
        for k in [k for k in cls.env if k.startswith("OMI_INGEST")]:
            del cls.env[k]
        cls.env["OMI_INGEST_SOURCES"] = "6529 openface"  # the fixture sources; pirateface has its own tests
        os.environ["OMI_STRFRY"], os.environ["OMI_NAK"] = STRFRY, NAK
        cls.omi("A", "init", "--name", "ingest-a", "--port", str(cls.PORT_A))
        cls.omi("A", "key", "new")
        cls.omi("A", "start")

    @classmethod
    def tearDownClass(cls):
        for h in ("A", "B", "C"):
            cls.omi(h, "stop", check=False)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def omi(cls, home, *args, check=True):
        r = subprocess.run([sys.executable, os.path.join(NODE, "bin", "omi"), "--home", os.path.join(cls.tmp, home)]
                           + list(args), capture_output=True, text=True, env=cls.env, timeout=180,
                           stdin=subprocess.DEVNULL)
        if check and r.returncode != 0:
            raise AssertionError("omi %s failed (%d): %s %s" % (args, r.returncode, r.stdout, r.stderr))
        return r

    def ids(self, home):
        r = subprocess.run([STRFRY, "--config=" + os.path.join(self.tmp, home, "strfry.conf"), "scan", "{}"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        return sorted(json.loads(l)["id"] for l in r.stdout.splitlines() if l.startswith("{"))

    def engine_run(self, web, relay=None, mode="publish", home="A"):
        node = CLI.Node(os.path.join(self.tmp, home))
        s = G.Settings(mode=mode, sources=["6529", "openface"], auto_publish=["6529"], retries=0, min_interval=0)
        f = G.make_fetcher(node.p("ingest", "cache"), max_requests=600, timeout=5, retries=0, min_interval=0,
                           opener=web)
        relay = relay or G.LocalRelay(node)
        with contextlib.redirect_stderr(io.StringIO()):
            return G.Ingest(node, s, fetcher=f, relay=relay).run()

    def test_publish_readback_recovery_export_and_sync(self):
        web = FixtureWeb(COMMIT_A)
        node = CLI.Node(os.path.join(self.tmp, "A"))

        class Flaky(G.LocalRelay):
            calls = 0

            def publish(self, ev):
                Flaky.calls += 1
                if Flaky.calls == 2:
                    raise OSError("simulated failure mid-batch")
                return G.LocalRelay.publish(self, ev)

        code, sm = self.engine_run(web, Flaky(node))
        self.assertEqual(code, 2, sm["errors"])
        self.assertEqual(len(self.ids("A")), 1)
        code, sm = self.engine_run(web)
        self.assertEqual(code, 0, sm["errors"])
        after = self.ids("A")
        self.assertGreater(len(after), 1)
        self.assertEqual(sm["counts"]["published_listings"], 1)  # beta-7b; alpha-1b was already accepted
        code, sm = self.engine_run(web)
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(self.ids("A"), after)                   # two runs, no duplicates

        # The CLI, offline from the cache: commit bump publishes gamma-2b only.
        web.commit = COMMIT_B
        self.engine_run(web, mode="review")                      # fills the cache for COMMIT_B
        r = self.omi("A", "ingest", "run", "--mode", "publish", "--auto-publish", "6529", "--offline", "--json")
        sm = json.loads(r.stdout)
        self.assertEqual(sm["counts"]["published_listings"], 1, sm)
        new_ids = [p["id"] for p in sm["published"]]
        all_ids = self.ids("A")
        self.assertTrue(set(new_ids) <= set(all_ids))
        r = self.omi("A", "ingest", "status")
        self.assertIn("publish ok", r.stdout)

        # Snapshot propagation: export holds the new events; a second node syncing receives them.
        out = os.path.join(self.tmp, "export")
        self.omi("A", "export", "--out", out)
        snap = [f for f in os.listdir(out) if f.endswith(".jsonl")][0]
        with open(os.path.join(out, snap)) as fh:
            exported = {json.loads(l)["id"] for l in fh if l.strip()}
        self.assertEqual(exported, set(all_ids))
        self.omi("B", "init", "--name", "ingest-b", "--port", str(self.PORT_B))
        self.omi("B", "start")
        self.omi("B", "peer", "add", "ws://127.0.0.1:%d" % self.PORT_A)
        r = self.omi("B", "sync", "--force", "--json")
        self.assertEqual(json.loads(r.stdout)[0]["status"], "complete")  # stdout is JSON only
        self.assertEqual(self.ids("B"), all_ids)

    def test_labels_cli_backfill(self):
        self.omi("C", "init", "--name", "ingest-c", "--port", str(self.PORT_C))
        self.omi("C", "key", "new")
        self.omi("C", "start")
        web = FixtureWeb(COMMIT_A)
        I = G.imp()
        f = G.make_fetcher(os.path.join(self.tmp, "seed-cache"), opener=web, min_interval=0, retries=0)
        ns = argparse.Namespace(source=["6529"], openface_catalog=None, no_hf=False, hf_small_files=False,
                                commit=COMMIT_A, cache=None)
        rec = next(r for k, r in I["IA"].gather(ns, f, None) if k == "ok" and "alpha-1b" in r.key)
        tmpl, _ = I["C"].build_listing(rec)
        tmpl["created_at"] = rec.created_at
        r = subprocess.run([sys.executable, os.path.join(NODE, "bin", "omi"), "--home", os.path.join(self.tmp, "C"),
                            "publish", "-"], input=json.dumps(tmpl), capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        n = len(G.applicable_claims(rec.claims))
        code, sm = self.engine_run(web, mode="review", home="C")   # fills C's cache; reports only
        self.assertEqual(sm["labels"]["missing"], n, sm)
        self.assertEqual(len(self.ids("C")), 1)
        r = self.omi("C", "ingest", "labels", "--offline", "--json")
        self.assertEqual(json.loads(r.stdout)["labels"]["missing"], n)
        r = self.omi("C", "ingest", "labels", "--publish", "--offline")
        self.assertIn("published %d" % n, r.stdout)
        self.assertEqual(len(self.ids("C")), 1 + n)
        r = self.omi("C", "ingest", "labels", "--publish", "--offline")
        self.assertIn("published 0", r.stdout)
        self.assertEqual(len(self.ids("C")), 1 + n)

    def test_cli_lock_exit_3(self):
        lock = os.path.join(self.tmp, "A", "ingest", "lock")
        os.makedirs(os.path.dirname(lock), exist_ok=True)
        holder = subprocess.Popen([sys.executable, "-c", "import fcntl,os,sys,time\n"
                                   "fd=os.open(sys.argv[1],os.O_RDWR|os.O_CREAT,0o600)\n"
                                   "fcntl.flock(fd,fcntl.LOCK_EX)\nprint('held',flush=True)\ntime.sleep(60)", lock],
                                  stdout=subprocess.PIPE, text=True)
        try:
            holder.stdout.readline()
            r = self.omi("A", "ingest", "run", "--mode", "review", "--offline", check=False)
            self.assertEqual(r.returncode, 3)
            self.assertIn("another ingest run is in progress", r.stderr)
        finally:
            holder.kill()
            holder.wait()
            holder.stdout.close()


if __name__ == "__main__":
    unittest.main()
