"""Offline tests for importer identity, source policy and fresh-pointer fetching.

    python3 -m unittest discover -s node/tests -p 'test_import*.py'

Uses the saved responses in node/importers/tests/fixtures/cache. Every network
call goes to a local fake (FakeOpener); nothing leaves the machine.
"""
import copy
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
import source_6529 as K  # noqa: E402
import source_hf as HF  # noqa: E402
import source_openface as OF  # noqa: E402

CACHE = os.path.join(IMP, "tests", "fixtures", "cache")
COMMIT = "83078487ae701445d746e5cdd9f479d600efa459"
BUMPED = "1" * 40
K_FILES = [K.INDEX, K.TSV] + [K.MANIFEST % n for n in ("vibevoice-1.5b", "whisper-tiny-safetensors", "lfm3-1.7b")]


def put(cache, url, data, fetched_at=1797000000, extra=None):
    d, body, meta = C.Fetcher(cache)._paths(url)
    os.makedirs(d, exist_ok=True)
    with open(body, "wb") as fh:
        fh.write(data)
    info = {"url": url, "fetched_at": fetched_at, "sha256": C.sha256_hex(data), "bytes": len(data)}
    info.update(extra or {})
    with open(meta, "w", encoding="utf-8") as fh:
        json.dump(info, fh)


def bumped_cache(tmp):
    """Copy the fixture cache and add the same 6529 registry files under a second commit."""
    cache = os.path.join(tmp, "cache")
    shutil.copytree(CACHE, cache)
    f = C.Fetcher(cache, offline=True)
    for path in K_FILES:
        put(cache, K.raw_url(BUMPED, path), f.get(K.raw_url(COMMIT, path)))
    info = f.get_json(K.COMMIT_API % (K.REPO, COMMIT))
    info["sha"] = BUMPED
    info["commit"]["committer"]["date"] = "2026-12-12T01:00:00Z"
    put(cache, K.COMMIT_API % (K.REPO, BUMPED), json.dumps(info).encode())
    return cache


def listing_6529(cache, commit, name="vibevoice-1.5b"):
    f = C.Fetcher(cache, offline=True)
    sha, when = K.resolve_commit(f, commit)
    reg = K.Registry(f, sha, when)
    e = next(x for x in reg.entries() if x["name"] == name)
    t, _ = C.build_listing(K.convert(reg, e))
    t["created_at"] = when
    return t


class ContentIdentity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.cache = bumped_cache(cls.tmp)
        cls.a = listing_6529(cls.cache, COMMIT)
        cls.b = listing_6529(cls.cache, BUMPED)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_commit_bump_keeps_identity(self):
        self.assertNotEqual(self.a["content"], self.b["content"])
        self.assertNotEqual(C.fingerprint(self.a), C.fingerprint(self.b))
        self.assertEqual(C.content_identity(self.a), C.content_identity(self.b))

    def test_6529_attribution_kept(self):
        imp = [x for x in self.a["tags"] if x[0] == "imported_from"]
        self.assertEqual(imp[0][1], "6529")
        self.assertEqual(imp[0][3], K.raw_url(COMMIT, K.MANIFEST % "vibevoice-1.5b"))
        self.assertIn("Metadata: 6529-ai registry at commit %s (Apache-2.0)" % COMMIT[:12], self.a["content"])
        self.assertIn("this is not a statement by 6529", self.a["content"])

    def test_prose_and_provenance_ignored(self):
        t = copy.deepcopy(self.a)
        t["content"] = "different prose"
        t["created_at"] = 1
        for x in t["tags"]:
            if x[0] == "imported_from":
                x[3] = "https://example.org/other"
            if x[0] == "title":
                x[1] = "Another title"
        t["tags"].append(["e", "f" * 64, "", "supersedes"])
        self.assertEqual(C.content_identity(t), C.content_identity(self.a))

    def test_signed_event_same_as_template(self):
        ev = dict(copy.deepcopy(self.a), id="e" * 64, pubkey="a" * 64, sig="0" * 128)
        self.assertEqual(C.content_identity(ev), C.content_identity(self.a))

    def test_file_order_and_role_ignored(self):
        t = copy.deepcopy(self.a)
        files = [x for x in t["tags"] if x[0] == "file"]
        rest = [x for x in t["tags"] if x[0] != "file"]
        for x in files:
            if len(x) > 4:
                x[4] = "other"
        t["tags"] = rest + list(reversed(files))
        self.assertEqual(C.content_identity(t), C.content_identity(self.a))

    def test_redundant_sha256_index_ignored(self):
        t = copy.deepcopy(self.a)
        self.assertTrue(any(x[0] == "i" and x[1].startswith("sha256:") for x in t["tags"]))
        t["tags"] = [x for x in t["tags"] if not (x[0] == "i" and x[1].startswith("sha256:"))]
        self.assertEqual(C.content_identity(t), C.content_identity(self.a))

    def _changed(self, fn):
        t = copy.deepcopy(self.a)
        fn(t)
        self.assertNotEqual(C.content_identity(t), C.content_identity(self.a))

    def _file(self, t):
        return next(x for x in t["tags"] if x[0] == "file")

    def test_file_hash_change(self):
        self._changed(lambda t: self._file(t).__setitem__(3, "0" * 64))

    def test_file_size_change(self):
        self._changed(lambda t: self._file(t).__setitem__(2, str(int(self._file(t)[2]) + 1)))

    def test_file_path_change(self):
        self._changed(lambda t: self._file(t).__setitem__(1, "renamed/" + self._file(t)[1]))

    def test_file_added(self):
        self._changed(lambda t: t["tags"].append(["file", "extra.txt", "1", "1" * 64]))

    def test_locator_change(self):
        def fn(t):
            for x in t["tags"]:
                if x[0] == "i" and x[1].startswith("ipfs:"):
                    x[1] = "ipfs:bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"
        self._changed(fn)

    def test_torrent_locator_added(self):
        self._changed(lambda t: t["tags"].append(["x", "a" * 40]))

    def test_license_change(self):
        def fn(t):
            for x in t["tags"]:
                if x[0] == "license":
                    x[1] = "MIT" if x[1] != "MIT" else "Apache-2.0"
        self._changed(fn)

    def test_import_key_change(self):
        def fn(t):
            for x in t["tags"]:
                if x[0] == "imported_from":
                    x[2] = x[2].replace("@", "@0")
        self._changed(fn)

    def test_kind_change(self):
        self._changed(lambda t: t.__setitem__("kind", 2003))


class FakeResponse:
    def __init__(self, status, body, headers):
        self.status, self._body, self.headers = status, body, headers

    def read(self, n=-1):
        return self._body if n < 0 else self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    """Stands in for urllib.request.urlopen. routes: url -> list of (status, body, headers), used in order."""

    def __init__(self, routes):
        self.routes = {k: list(v) for k, v in routes.items()}
        self.calls = []

    def __call__(self, req, timeout=None):
        url = req.full_url
        self.calls.append((url, dict(req.header_items()), timeout))
        queue = self.routes.get(url)
        if not queue:
            raise urllib.error.URLError("no route for %s" % url)
        status, body, headers = queue.pop(0) if len(queue) > 1 else queue[0]
        if status == "timeout":
            raise OSError("timed out")
        if status >= 300:
            raise urllib.error.HTTPError(url, status, "status %d" % status, headers, None)
        return FakeResponse(status, body, headers)


def header(calls, i, name):
    return {k.lower(): v for k, v in calls[i][1].items()}.get(name.lower())


class FetcherFresh(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cache = os.path.join(self.tmp, "cache")
        self.sleeps = []
        p = mock.patch.object(C.time, "sleep", self.sleeps.append)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp)

    def fetcher(self, routes, **kw):
        op = FakeOpener(routes)
        kw.setdefault("min_interval", 0)
        return C.Fetcher(self.cache, opener=op, **kw), op

    def test_openface_conditional_get_unchanged(self):
        url = OF.CATALOG_URL
        body = b'{"manifest": {}}\n'
        f, op = self.fetcher({url: [(200, body, {"ETag": 'W/"abc"', "Last-Modified": "Sat, 12 Dec 2026 10:00:00 GMT"}),
                                    (304, b"", {"ETag": 'W/"abc"'})]})
        data, meta, changed = OF.fetch_fresh(f)
        self.assertEqual((data, changed), (body, True))
        self.assertEqual(meta["etag"], 'W/"abc"')
        self.assertIsNone(header(op.calls, 0, "If-None-Match"))
        data, meta, changed = OF.fetch_fresh(f)
        self.assertEqual((data, changed), (body, False))
        self.assertEqual(header(op.calls, 1, "If-None-Match"), 'W/"abc"')
        self.assertEqual(header(op.calls, 1, "If-Modified-Since"), "Sat, 12 Dec 2026 10:00:00 GMT")
        self.assertEqual((f.requests, f.not_modified), (2, 1))
        self.assertIn("checked_at", f.cached_meta(url))

    def test_openface_changed_body(self):
        url = OF.CATALOG_URL
        f, op = self.fetcher({url: [(200, b"one\n", {"ETag": '"1"'}), (200, b"two\n", {"ETag": '"2"'}),
                                    (200, b"two\n", {})]})
        self.assertTrue(OF.fetch_fresh(f)[2])
        data, meta, changed = OF.fetch_fresh(f)
        self.assertEqual((data, changed, meta["etag"]), (b"two\n", True, '"2"'))
        # A server that ignores validators: same body again is not a change.
        self.assertFalse(OF.fetch_fresh(f)[2])

    def test_fresh_offline_uses_cache(self):
        f, _ = self.fetcher({OF.CATALOG_URL: [(200, b"x\n", {})]})
        OF.fetch_fresh(f)
        off = C.Fetcher(self.cache, offline=True)
        self.assertEqual(OF.fetch_fresh(off), (b"x\n", off.cached_meta(OF.CATALOG_URL), False))
        with self.assertRaisesRegex(C.ImportError_, "offline"):
            C.Fetcher(os.path.join(self.tmp, "empty"), offline=True).get_fresh(OF.CATALOG_URL)

    def test_get_is_immutable_cache(self):
        url = K.raw_url(COMMIT, K.INDEX)
        f, op = self.fetcher({url: [(200, b"{}", {})]})
        f.get(url)
        f.get(url)
        self.assertEqual((f.requests, f.cache_hits, len(op.calls)), (1, 1, 1))

    def test_latest_commit_one_request_and_pins(self):
        api = K.COMMIT_API % (K.REPO, "main")
        old = C.Fetcher(CACHE, offline=True).get(K.COMMIT_API % (K.REPO, COMMIT))
        new = json.loads(old)
        new["sha"] = BUMPED
        new["commit"]["committer"]["date"] = "2026-12-12T14:55:49Z"
        f, op = self.fetcher({api: [(200, old, {"ETag": '"a"'}), (200, json.dumps(new).encode(), {"ETag": '"b"'}),
                                    (304, b"", {})]})
        when0 = C.iso_to_unix(json.loads(old)["commit"]["committer"]["date"])
        self.assertEqual(K.latest_commit(f), (COMMIT, when0))
        self.assertEqual(f.requests, 1)
        # resolve_commit at the full sha is served from the cache: no request.
        K.resolve_commit(f, COMMIT)
        self.assertEqual(f.requests, 1)
        sha, when = K.latest_commit(f)
        self.assertEqual((sha, when), (BUMPED, C.iso_to_unix("2026-12-12T14:55:49Z")))
        self.assertEqual(header(op.calls, 1, "If-None-Match"), '"a"')
        self.assertEqual(K.latest_commit(f)[0], BUMPED)
        self.assertEqual((f.requests, f.not_modified), (3, 1))
        # resolve_commit("main") revalidates too (it used to trust the cache forever).
        self.assertEqual(K.resolve_commit(f, "main")[0], BUMPED)
        self.assertEqual(f.requests, 4)

    def test_commit_answer_for_wrong_sha_rejected(self):
        api = K.COMMIT_API % (K.REPO, BUMPED)
        f, _ = self.fetcher({api: [(200, json.dumps({"sha": "2" * 40}).encode(), {})]})
        with self.assertRaisesRegex(C.ImportError_, "answered for commit"):
            K.resolve_commit(f, BUMPED)

    def test_request_budget(self):
        urls = [K.raw_url(COMMIT, "f%d" % i) for i in range(3)]
        f, op = self.fetcher({u: [(200, b"x", {})] for u in urls}, max_requests=2)
        f.get(urls[0])
        f.get(urls[1])
        f.get(urls[0])  # cache hit, no request
        with self.assertRaisesRegex(C.ImportError_, "request budget of 2"):
            f.get(urls[2])
        self.assertEqual(len(op.calls), 2)

    def test_budget_counts_retries(self):
        url = OF.CATALOG_URL
        f, op = self.fetcher({url: [(503, b"", {"Retry-After": "0"})]}, max_requests=3, retries=10)
        with self.assertRaisesRegex(C.ImportError_, "request budget of 3"):
            f.get_fresh(url)
        self.assertEqual(len(op.calls), 3)

    def test_retry_after_and_backoff(self):
        url = OF.CATALOG_URL
        f, op = self.fetcher({url: [(429, b"", {"Retry-After": "7"}), (503, b"", {}), (200, b"ok", {})]})
        self.assertEqual(f.get_fresh(url)[0], b"ok")
        self.assertEqual(self.sleeps, [7.0, 4.0])
        self.assertEqual(f.requests, 3)

    def test_retry_after_http_date(self):
        self.assertEqual(C._retry_after("Wed, 21 Oct 2015 07:28:00 GMT"), 0.0)
        self.assertEqual(C._retry_after("12"), 12.0)
        self.assertIsNone(C._retry_after("soon"))

    def test_gives_up_after_retries(self):
        url = OF.CATALOG_URL
        f, op = self.fetcher({url: [("timeout", b"", {})]}, retries=2)
        with self.assertRaisesRegex(C.ImportError_, "fetch failed"):
            f.get_fresh(url)
        self.assertEqual(len(op.calls), 3)

    def test_timeout_passed_and_limits_kept(self):
        url = OF.CATALOG_URL
        f, op = self.fetcher({url: [(200, b"x" * 20, {})]}, timeout=7, max_bytes=10)
        with self.assertRaisesRegex(C.ImportError_, "exceeds 10 bytes"):
            f.get_fresh(url)
        self.assertEqual(op.calls[0][2], 7)
        f, _ = self.fetcher({url: [(200, b"x", {"Content-Length": "999"})]}, max_bytes=10)
        with self.assertRaisesRegex(C.ImportError_, "too large"):
            f.get_fresh(url)
        with self.assertRaisesRegex(C.ImportError_, "refusing URL"):
            f.get_fresh("http://openface.co/api/v1/snapshot/catalog.jsonl")

    def test_404_is_not_retried(self):
        url = OF.CATALOG_URL
        f, op = self.fetcher({url: [(404, b"", {})]})
        with self.assertRaisesRegex(C.ImportError_, "HTTP 404"):
            f.get_fresh(url)
        self.assertEqual(len(op.calls), 1)


class Redirects(unittest.TestCase):
    """Redirects get the same checks as the first URL (https only), plus a source's guard."""

    def setUp(self):
        self.f = C.Fetcher(tempfile.mkdtemp(prefix="omi-redir-"))
        self.h = C._SafeRedirect(self.f)
        import urllib.request
        self.req = urllib.request.Request("https://example.org/a")

    def test_plain_http_target_refused(self):
        with self.assertRaises(C.ImportError_):
            self.h.redirect_request(self.req, None, 302, "Found", {}, "http://example.org/b")

    def test_guard_refuses(self):
        self.f.redirect_guard = lambda u: "disallowed" if "/api" in u else None
        with self.assertRaises(C.ImportError_):
            self.h.redirect_request(self.req, None, 302, "Found", {}, "https://example.org/api/x")
        self.assertIsNotNone(self.h.redirect_request(self.req, None, 302, "Found", {}, "https://example.org/b"))


class OpenFaceContent(unittest.TestCase):
    def catalog(self):
        data, meta = OF.fetch(C.Fetcher(CACHE, offline=True))
        return {rec["manifest"]["repo_id"]: rec for _, rec, err in OF.parse_catalog(data) if not err}, meta

    def test_summary_not_copied(self):
        cat, meta = self.catalog()
        for small in (True, False):
            rec = copy.deepcopy(cat["microsoft/VibeVoice-1.5B"])
            base = OF.convert(copy.deepcopy(rec), meta, C.Fetcher(CACHE, offline=True), small_files=small)
            rec["manifest"]["summary"] = "OPENFACE SUMMARY TEXT that must not be copied."
            r = OF.convert(rec, meta, C.Fetcher(CACHE, offline=True), small_files=small)
            self.assertNotIn("OPENFACE SUMMARY", r.content)
            t, _ = C.build_listing(r)
            self.assertNotIn("OPENFACE SUMMARY", C.compact(t))
            # Same listing, same classification, as without a summary.
            self.assertEqual(C.fingerprint(t), C.fingerprint(C.build_listing(base)[0]))
            self.assertEqual((r.cls, r.review_reasons), (base.cls, base.review_reasons))

    def test_content_from_checked_facts(self):
        cat, meta = self.catalog()
        rec = cat["microsoft/VibeVoice-1.5B"]
        m = rec["manifest"]
        r = OF.convert(copy.deepcopy(rec), meta, C.Fetcher(CACHE, offline=True), small_files=True)
        self.assertTrue(r.content.startswith("%s at revision %s:" % (m["repo_id"], m["revision"][:12])))
        self.assertIn("(%d files)" % len(m["files"]), r.content)
        self.assertIn("Upstream facts: Hugging Face API at this revision", r.content)
        r = OF.convert(copy.deepcopy(rec), meta, C.Fetcher(CACHE, offline=True), use_hf=False)
        self.assertIn("not checked upstream", r.content)
        self.assertEqual(r.cls, "review")


class TitlesAndLineage(unittest.TestCase):
    def registry(self):
        f = C.Fetcher(CACHE, offline=True)
        sha, when = K.resolve_commit(f, COMMIT)
        return K.Registry(f, sha, when)

    def convert(self, name):
        reg = self.registry()
        return K.convert(reg, next(e for e in reg.entries() if e["name"] == name))

    def test_6529_title_has_no_archive_suffix(self):
        for name, want in (("vibevoice-1.5b", "microsoft/VibeVoice-1.5B"),
                           ("lfm3-1.7b", "LiquidAI/LFM3-1.7B-GGUF Q8_0")):
            r = self.convert(name)
            self.assertEqual(r.title, want)
            t, _ = C.build_listing(r)
            title = [x[1] for x in t["tags"] if x[0] == "title"][0]
            self.assertNotIn("6529", title)
            self.assertEqual([x[1] for x in t["tags"] if x[0] == "imported_from"], ["6529"])

    def test_package_title(self):
        self.assertEqual(C.package_title("Qwen/Qwen3-0.6B-GGUF", "gguf", "Q8_0"), "Qwen/Qwen3-0.6B-GGUF Q8_0")
        self.assertEqual(C.package_title("Qwen/Qwen3-0.6B", "gguf", "Q8_0", converted=True), "Qwen/Qwen3-0.6B GGUF Q8_0")
        self.assertEqual(C.package_title("org/model-Q4_K_M-GGUF", "gguf", "Q4_K_M"), "org/model-Q4_K_M-GGUF")
        self.assertEqual(C.package_title("org/model", "safetensors"), "org/model")

    def test_6529_gguf_lineage_from_hub_relation(self):
        r = self.convert("lfm3-1.7b")
        # cardData lists LFM3-1.7B and LFM3-1.7B-NVFP4; only the explicit quantized relation counts.
        self.assertEqual(r.base_models, ["hf:LiquidAI/LFM3-1.7B"])
        t, _ = C.build_listing(r)
        self.assertEqual([x for x in t["tags"] if x[0] == "base_model"], [["base_model", "hf:LiquidAI/LFM3-1.7B"]])
        self.assertEqual(C.V.validate_event(t, template=True), [])

    def test_no_lineage_without_evidence(self):
        self.assertEqual(self.convert("vibevoice-1.5b").base_models, [])

    def test_openface_finetune_not_recorded(self):
        data, meta = OF.fetch(C.Fetcher(CACHE, offline=True))
        cat = {rec["manifest"]["repo_id"]: rec for _, rec, err in OF.parse_catalog(data) if not err}
        r = OF.convert(cat["unsloth/Llama-3.2-1B"], meta, C.Fetcher(CACHE, offline=True), small_files=True)
        self.assertEqual(r.base_models, [])  # the Hub says finetune, not quantized

    def test_quantized_from_rules(self):
        q = HF.quantized_from
        self.assertEqual(q({"tags": ["base_model:Qwen/Qwen3-0.6B", "base_model:quantized:Qwen/Qwen3-0.6B"]},
                           "Qwen/Qwen3-0.6B-GGUF", True), ["hf:Qwen/Qwen3-0.6B"])
        # cardData only: used for a quantized package, ignored otherwise.
        self.assertEqual(q({"cardData": {"base_model": "org/base"}}, "org/base-GGUF", True), ["hf:org/base"])
        self.assertEqual(q({"cardData": {"base_model": "org/base"}}, "org/tuned", False), [])
        self.assertEqual(q({"cardData": {"base_model": ["a/b", "c/d"]}}, "org/x-GGUF", True), [])
        self.assertEqual(q({"cardData": {"base_model": "org/base"}, "tags": ["base_model:finetune:org/base"]},
                           "org/x-GGUF", True), [])
        self.assertEqual(q({"cardData": {"base_model": "org/x"}}, "org/x", True), [])
        self.assertEqual(q({"cardData": {"base_model": "not a repo id"}}, "org/x-GGUF", True), [])
        self.assertEqual(q({}, "org/x-GGUF", True), [])

    def test_identity_ignores_title_and_lineage(self):
        t, _ = C.build_listing(self.convert("lfm3-1.7b"))
        u = copy.deepcopy(t)
        u["tags"] = [x for x in u["tags"] if x[0] != "base_model"]
        for x in u["tags"]:
            if x[0] == "title":
                x[1] = "LFM3-1.7B GGUF Q8_0 (6529 AI entry lfm3-1.7b)"
        u["content"] += " Lineage note."
        self.assertEqual(C.content_identity(u), C.content_identity(t))


if __name__ == "__main__":
    unittest.main()
