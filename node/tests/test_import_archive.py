"""Offline tests for the archive importers (node/importers).

    python3 -m unittest discover -s node/tests -p 'test_import*.py'

Uses the saved responses in node/importers/tests/fixtures/cache (OpenFace
catalog lines, 6529-ai registry files, Hugging Face API answers and small
non-LFS files). No network access: every Fetcher runs offline.
"""
import contextlib
import copy
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
IMP = os.path.join(HERE, "..", "importers")
sys.path.insert(0, IMP)
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
import importer_common as C  # noqa: E402
import omi_import_archive as CLI  # noqa: E402
import omi_validate as V  # noqa: E402
import source_6529 as K  # noqa: E402
import source_openface as OF  # noqa: E402

CACHE = os.path.join(IMP, "tests", "fixtures", "cache")
COMMIT = "83078487ae701445d746e5cdd9f479d600efa459"
AUTHOR = "a" * 64
OTHER = "b" * 64


def fetcher():
    return C.Fetcher(CACHE, offline=True)


def catalog():
    data, meta = OF.fetch(fetcher())
    return {rec["manifest"]["repo_id"]: rec for _, rec, err in OF.parse_catalog(data) if not err}, meta


def registry():
    f = fetcher()
    sha, when = K.resolve_commit(f, COMMIT)
    return K.Registry(f, sha, when)


def entry(reg, name):
    return next(e for e in reg.entries() if e["name"] == name)


def tag(t, name):
    return [x for x in t["tags"] if x[0] == name]


def run_cli(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        CLI.main(list(argv))
    return out.getvalue()


def sign_fake(t, pubkey=AUTHOR, n=0):
    """A stand-in for a signed event: the importer only reads ids, pubkeys and tags."""
    ev = copy.deepcopy(t)
    ev["pubkey"] = pubkey
    ev["id"] = C.sha256_hex((C.compact(t) + pubkey + str(n)).encode())
    ev["sig"] = "0" * 128
    ev.setdefault("created_at", 1797000000)
    return ev


CONVERT = ["convert", "--source", "openface", "--source", "6529", "--cache", CACHE, "--offline",
           "--commit", COMMIT, "--hf-small-files"]


class OpenFace(unittest.TestCase):
    def test_model_with_upstream_check(self):
        cat, meta = catalog()
        r = OF.convert(cat["microsoft/VibeVoice-1.5B"], meta, fetcher(), small_files=True)
        self.assertEqual(r.cls, "initial", r.review_reasons)
        self.assertEqual(r.license, "MIT")
        t, info = C.build_listing(r)
        self.assertEqual(V.validate_event(t, template=True), [])
        self.assertEqual(t["kind"], 2003)
        self.assertEqual(len(tag(t, "x")), 1)
        self.assertTrue(any(x[1].startswith("btmh:1220") for x in tag(t, "i")))
        self.assertEqual(tag(t, "files_complete")[0][1], "true")
        self.assertTrue(all(len(x) == 5 and len(x[3]) == 64 for x in tag(t, "file")))
        self.assertEqual(info["files_inline"], info["files_total"])
        om = [c for c in r.claims if c["claim"] == "origin_match"]
        self.assertEqual([c["result"] for c in om], ["confirmed"])
        self.assertIn("Torrent pieces and infohashes were not checked", om[0]["method"])
        # Trackers and web seeds are never copied into the listing.
        self.assertNotIn("tracker", C.compact(t))
        self.assertNotIn("openface.co/ws", C.compact(t))

    def test_without_small_files_goes_to_review_and_relays_claim(self):
        cat, meta = catalog()
        r = OF.convert(cat["microsoft/VibeVoice-1.5B"], meta, fetcher(), small_files=False)
        self.assertEqual(r.cls, "review")
        self.assertTrue(any("comparison incomplete" in x for x in r.review_reasons))
        om = [c for c in r.claims if c["claim"] == "origin_match"][0]
        self.assertEqual(om["result"], "unknown")
        self.assertIn("did not verify the Ed25519 signatures", om["method"])

    def test_without_hf_metadata_is_review(self):
        cat, meta = catalog()
        r = OF.convert(cat["microsoft/VibeVoice-1.5B"], meta, fetcher(), use_hf=False)
        self.assertEqual(r.cls, "review")
        self.assertTrue(any("reuse terms are not stated" in x for x in r.review_reasons))

    def test_conditional_license_is_review(self):
        cat, meta = catalog()
        r = OF.convert(cat["unsloth/Llama-3.2-1B"], meta, fetcher(), small_files=True)
        self.assertEqual(r.cls, "review")
        self.assertTrue(r.license.startswith("LicenseRef-"))

    def test_dataset_rejected(self):
        cat, meta = catalog()
        with self.assertRaisesRegex(C.ImportError_, "datasets"):
            OF.convert(cat["allenai/ai2_arc"], meta, fetcher())

    def test_upstream_mismatch_rejected(self):
        cat, meta = catalog()
        rec = copy.deepcopy(cat["microsoft/VibeVoice-1.5B"])
        f = next(x for x in rec["manifest"]["files"] if x["path"].endswith(".safetensors"))
        f["sha256"] = "0" * 64
        with self.assertRaisesRegex(C.ImportError_, "disagrees with Hugging Face"):
            OF.convert(rec, meta, fetcher())

    def test_unsafe_path_rejected(self):
        cat, meta = catalog()
        rec = copy.deepcopy(cat["microsoft/VibeVoice-1.5B"])
        rec["manifest"]["files"][0]["path"] = "../etc/passwd"
        with self.assertRaisesRegex(C.ImportError_, "unsafe"):
            OF.convert(rec, meta, fetcher())


class Registry6529(unittest.TestCase):
    def test_exact_folder_entry(self):
        reg = registry()
        r = K.convert(reg, entry(reg, "vibevoice-1.5b"))
        self.assertEqual(r.cls, "initial", r.review_reasons)
        t, _ = C.build_listing(r)
        self.assertEqual(V.validate_event(t, template=True), [])
        self.assertEqual(t["kind"], 7864)
        self.assertEqual(tag(t, "x"), [])
        self.assertTrue(tag(t, "manifest")[0][2].startswith("ipfs://bafkrei"))
        self.assertEqual(tag(t, "files_complete")[0][1], "true")
        claims = {c["claim"]: c for c in r.claims}
        self.assertEqual(claims["locator_availability"]["result"], "unknown")
        self.assertTrue(claims["locator_availability"]["locator"].startswith("ipfs://"))
        self.assertEqual(claims["origin_match"]["result"], "confirmed")

    def test_shared_folder_rejected(self):
        reg = registry()
        with self.assertRaisesRegex(C.ImportError_, "no package-level CID"):
            K.convert(reg, entry(reg, "whisper-tiny-safetensors"))

    def test_conditional_license_review(self):
        reg = registry()
        r = K.convert(reg, entry(reg, "lfm3-1.7b"))
        self.assertEqual(r.cls, "review")
        self.assertTrue(any("conditional" in x for x in r.review_reasons))

    def test_manifest_digest_checked(self):
        reg = registry()
        e = dict(entry(reg, "vibevoice-1.5b"), manifestSha256="1" * 64)
        with self.assertRaisesRegex(C.ImportError_, "manifestSha256"):
            K.convert(reg, e)
        e = dict(entry(reg, "vibevoice-1.5b"), manifestCid="bafkreiaaaa")
        with self.assertRaisesRegex(C.ImportError_, "manifestCid"):
            K.convert(reg, e)

    def test_raw_block_cid(self):
        self.assertEqual(K.raw_block_cid(b""), "bafkreihdwdcefgh4dqkjv67uzcmw7ojee6xedzdetojuzjevtenxquvyku")


class Limits(unittest.TestCase):
    def big_record(self, n=3000):
        r = C.Record("openface", "hf:x/y@%s#btih:%s" % ("1" * 40, "2" * 40), "https://example.invalid/catalog")
        r.title, r.publisher, r.revision = "x/y", "x", "1" * 40
        r.r = "https://huggingface.co/x/y/tree/" + "1" * 40
        r.license, r.license_url = "MIT", "https://huggingface.co/x/y/blob/%s/README.md" % ("1" * 40)
        r.x, r.btmh = "2" * 40, "1220" + "3" * 64
        r.files = [{"path": "shard/part-%05d.safetensors" % i, "size": 1000, "sha256": "%064x" % i,
                    "role": "weights" if i % 10 == 0 else "other"} for i in range(n)]
        r.size, r.size_matches_files = 1000 * n, True
        r.content = "synthetic"
        return r

    def test_partial_inline_list_is_marked(self):
        t, info = C.build_listing(self.big_record())
        self.assertEqual(V.validate_event(t, template=True), [])
        self.assertLess(info["files_inline"], info["files_total"])
        self.assertEqual(tag(t, "files_complete")[0][1], "false")
        self.assertIn("File list is partial", t["content"])
        self.assertLessEqual(len(t["tags"]), V.LIMITS["tags"])
        self.assertLessEqual(len(C.compact(t).encode()), C.TEMPLATE_BYTES)

    def test_manifest_written_and_referenced(self):
        d = tempfile.mkdtemp()
        try:
            t, info = C.build_listing(self.big_record(), d, "https://example.invalid/manifests")
            self.assertEqual(V.validate_event(t, template=True), [])
            m = tag(t, "manifest")[0]
            with open(info["manifest_written"], "rb") as fh:
                body = fh.read()
            self.assertEqual(C.sha256_hex(body), m[1])
            doc = json.loads(body)
            self.assertEqual(doc["format"], "omi-manifest-0.2")
            self.assertEqual(len(doc["files"]), 3000)
            self.assertEqual(body, C.canonical_json(doc))
            self.assertEqual(tag(t, "files_complete")[0][1], "false")
        finally:
            shutil.rmtree(d)

    def test_small_record_complete_inline(self):
        t, info = C.build_listing(self.big_record(5))
        self.assertEqual(tag(t, "files_complete")[0][1], "true")
        self.assertEqual(V.validate_event(t, template=True), [])


class Pipeline(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d)

    def out(self, name):
        return os.path.join(self.d, name)

    def lines(self, path):
        with open(path, encoding="utf-8") as fh:
            return [json.loads(x) for x in fh if x.strip()]

    def summary(self, d):
        with open(os.path.join(d, "summary.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def test_convert_classifies_and_is_deterministic(self):
        run_cli(*CONVERT, "--out", self.out("a"))
        run_cli(*CONVERT, "--out", self.out("b"))
        for f in ("initial.jsonl", "review.jsonl", "claims.jsonl", "summary.json"):
            with open(os.path.join(self.out("a"), f), "rb") as x, open(os.path.join(self.out("b"), f), "rb") as y:
                self.assertEqual(x.read(), y.read(), f)
        s = self.summary(self.out("a"))
        self.assertEqual(s["counts"]["initial"], 2)  # VibeVoice from each archive
        self.assertEqual(s["counts"]["review"], 2)   # Llama 3.2 (OpenFace), lfm3 (6529)
        reasons = {x["id"]: x["reason"] for x in s["rejected"]}
        self.assertTrue(any("datasets" in v for v in reasons.values()))
        self.assertTrue(any("unparseable" in v for v in reasons.values()))
        self.assertTrue(any("no package-level CID" in v for v in reasons.values()))
        # Two archives, same weights, different file sets: related, never equivalent.
        rel = s["related_packages"]
        self.assertEqual([g["state"] for g in rel], ["related package"])
        out = self.lines(os.path.join(self.out("a"), "initial.jsonl"))
        self.assertEqual(sorted(t["kind"] for t in out), [2003, 7864])
        for t in out + self.lines(os.path.join(self.out("a"), "review.jsonl")):
            self.assertEqual(CLI.check_template(t), [])
            self.assertIsInstance(t["created_at"], int)

    def test_state_prevents_duplicates_across_runs(self):
        st = self.out("state.json")
        run_cli(*CONVERT, "--out", self.out("a"), "--state", st)
        run_cli(*CONVERT, "--out", self.out("b"), "--state", st)
        s = self.summary(self.out("b"))
        self.assertEqual(s["counts"]["new"], 0)
        self.assertEqual(s["counts"]["unchanged_since_last_run"], 4)
        self.assertEqual(self.lines(os.path.join(self.out("b"), "initial.jsonl")), [])

    def node_events(self, mutate=None, pubkey=AUTHOR):
        run_cli(*CONVERT, "--out", self.out("a"))
        evs = []
        for n, t in enumerate(self.lines(os.path.join(self.out("a"), "initial.jsonl"))):
            if mutate:
                mutate(t)
            evs.append(sign_fake(t, pubkey, n))
        path = self.out("node.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(evs, fh)  # same shape as `omi search --json`
        return path, evs

    def test_existing_node_unchanged(self):
        path, _ = self.node_events()
        run_cli(*CONVERT, "--out", self.out("b"), "--existing", path, "--author", AUTHOR)
        s = self.summary(self.out("b"))
        self.assertEqual(s["counts"]["unchanged_in_node"], 2)
        self.assertEqual(s["counts"]["new"], 2)  # the review records were not on the node

    def test_correction_supersedes_same_author(self):
        def old(t):
            t["content"] = "older description"
        path, evs = self.node_events(old)
        run_cli(*CONVERT, "--out", self.out("b"), "--existing", path, "--author", AUTHOR)
        s = self.summary(self.out("b"))
        self.assertEqual(s["counts"]["corrections"], 2)
        out = self.lines(os.path.join(self.out("b"), "initial.jsonl"))
        ids = {e["id"]: e for e in evs}
        for t in out:
            sup = [x for x in t["tags"] if x[0] == "e" and x[3:] == ["supersedes"]]
            self.assertEqual(len(sup), 1)
            self.assertIn(sup[0][1], ids)
            self.assertGreater(t["created_at"], ids[sup[0][1]]["created_at"] - 1)
            self.assertEqual(V.validate_event(t, template=True), [])

    def test_no_correction_for_other_author(self):
        def old(t):
            t["content"] = "older description"
        path, _ = self.node_events(old, pubkey=OTHER)
        run_cli(*CONVERT, "--out", self.out("b"), "--existing", path, "--author", AUTHOR)
        s = self.summary(self.out("b"))
        # Another author's listing is an independent statement: ours is new, never a correction of theirs.
        self.assertEqual(s["counts"]["corrections"], 0)
        self.assertEqual(s["counts"]["new"], 4)
        for t in self.lines(os.path.join(self.out("b"), "initial.jsonl")):
            self.assertFalse([x for x in t["tags"] if x[0] == "e"])

    def test_labels_resolve_targets_and_dedupe(self):
        path, evs = self.node_events()
        claims = os.path.join(self.out("a"), "claims.jsonl")
        run_cli("labels", "--claims", claims, "--events", path, "--author", AUTHOR, "--out", self.out("l.jsonl"))
        labels = self.lines(self.out("l.jsonl"))
        self.assertGreaterEqual(len(labels), 3)
        targets = {e["id"] for e in evs}
        for t in labels:
            self.assertEqual(V.validate_event(t, template=True), [])
            self.assertIn(V.tag_value(t, "e"), targets)
            self.assertNotIn(V.tag_value(t, "l"), ("package_equivalence", "publisher_confirmation"))
        # Once published, a second run emits nothing.
        signed = evs + [sign_fake(t, AUTHOR, 100 + i) for i, t in enumerate(labels)]
        with open(self.out("node2.json"), "w", encoding="utf-8") as fh:
            json.dump(signed, fh)
        run_cli("labels", "--claims", claims, "--events", self.out("node2.json"), "--existing",
                self.out("node2.json"), "--author", AUTHOR, "--out", self.out("l2.jsonl"))
        self.assertEqual(self.lines(self.out("l2.jsonl")), [])

    def test_validate_rejects_equivalence_labels(self):
        t = C.label_template("c" * 64, "package_equivalence", "confirmed", "m", 1, "")
        t["tags"].append(["e", "d" * 64])
        self.assertTrue(any("package_equivalence" in p for p in CLI.check_template(t)))

    def test_diff(self):
        path, _ = self.node_events()
        out = run_cli("diff", "--templates", os.path.join(self.out("a"), "initial.jsonl"),
                      "--templates", os.path.join(self.out("a"), "review.jsonl"), "--existing", path)
        self.assertIn("new: 2", out)
        self.assertIn("unchanged: 2", out)


class Helpers(unittest.TestCase):
    def test_license_mapping(self):
        self.assertEqual(C.license_from_hf("apache-2.0"), ("Apache-2.0", True))
        self.assertEqual(C.license_from_hf("llama3.2"), ("LicenseRef-hf-llama3.2", False))
        self.assertIsNone(C.license_from_hf("unknown"))
        self.assertEqual(C.license_from_spdx("mit"), ("MIT", True))

    def test_roles(self):
        self.assertEqual(C.role_for_path("model-00001-of-00002.safetensors"), "weights")
        self.assertEqual(C.role_for_path("tokenizer.json"), "tokenizer")
        self.assertEqual(C.role_for_path("config.json"), "config")
        self.assertEqual(C.role_for_path("LICENSE"), "license")
        self.assertEqual(C.role_for_path("README.md"), "model-card")

    def test_fingerprint_ignores_supersedes_and_created_at(self):
        t = {"kind": 7864, "content": "x", "tags": [["t", "omi-v0.2"]], "created_at": 1}
        u = copy.deepcopy(t)
        u["created_at"] = 2
        u["tags"].append(["e", "e" * 64, "", "supersedes"])
        self.assertEqual(C.fingerprint(t), C.fingerprint(u))

    def test_fetcher_refuses_http_and_offline_miss(self):
        f = fetcher()
        with self.assertRaises(C.ImportError_):
            f.get("http://example.invalid/x")
        with self.assertRaisesRegex(C.ImportError_, "offline"):
            f.get("https://example.invalid/not-cached")


if __name__ == "__main__":
    unittest.main()
