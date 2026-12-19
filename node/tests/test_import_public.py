"""Public Bit Face and direct Hub imports: offline identity, admission and publication checks."""
import copy
import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_import_pirateface as P
import test_ingest as T
import source_bitface as BF
import source_huggingface as HUB
import omi_admission as A

C, HF, PF, V = P.C, P.HF, P.PF, P.V
REPO = "aesoteric/DeepSeek-V4.1-Flash-1214-Uncensored-STQ-2.7bpw-Basalt"
REV = "a7ad9bbd1001841e23cb8b311dba6e9c22550624"
LEAD = next(ld for ld in PF.LEADS if ld["repo"] == REPO)


def response(obj):
    return 200, json.dumps(obj).encode()


def overrides():
    op = P.FixtureOpener()
    upstream = json.loads(op.body(HF.info_url(REPO, REV))[1])
    answer = P.pf_answer(op, REPO)
    sizes = {f["rfilename"]: f["size"] for f in upstream["siblings"]}
    detail = {"id": 1, "repo_id": REPO, "license": "mit", "current_version": {
        "revision": REV, "file_count": len(answer["files"]),
        "size_bytes": sum(sizes[f["path"]] for f in answer["files"]),
        "files": [dict(f, size_bytes=sizes[f["path"]]) for f in answer["files"]],
        "bt_link": answer["magnet"], "torrents": []}}
    return {BF.API + "?page=1&page_size=100": response({"success": True, "data": {
                "total": 1, "page": 1, "items": [{"id": 1, "repo_id": REPO}]}}),
            BF.API + "/1": response({"success": True, "data": detail}),
            HUB.RECENT_URL: response([]),
            "https://huggingface.co/api/models/" + REPO: response({"sha": REV})}, upstream, detail


class BitFace(P.Base):
    def test_catalog_and_complete_upstream_comparison(self):
        ov, _, _ = overrides()
        f, op = self.fetcher(ov)
        body, meta, _ = BF.fetch_fresh(f)
        self.assertEqual(meta["sha256"], C.sha256_hex(body))
        [result] = list(BF.gather(f, small_files=True))
        self.assertEqual(result[0], "ok")
        rec = result[1]
        self.assertEqual(rec.archive, "bitface")
        self.assertNotIn("Pirate Face", json.dumps(rec.claims) + rec.content)
        self.assertEqual(rec.x, LEAD["btih"])
        self.assertEqual(A.decide([A.code_for_review(r, rec, C) for r in rec.review_reasons]), A.ADMIT)
        template, _ = C.build_listing(rec)
        self.assertEqual(V.validate_event(template, template=True), [])
        self.assertFalse(any(url.endswith((".basalt", ".npz", ".torrent")) for url in op.calls))

    def test_follows_pages_and_rejects_duplicate_ids(self):
        ov, _, _ = overrides()
        first = {"success": True, "data": {"total": 2, "items": [{"id": 1, "repo_id": REPO}]}}
        second = {"success": True, "data": {"total": 2, "items": [{"id": 2, "repo_id": "acme/second"}]}}
        ov[BF.API + "?page=1&page_size=100"] = response(first)
        ov[BF.API + "?page=2&page_size=100"] = response(second)
        f, _ = self.fetcher(ov)
        BF.fetch_fresh(f)
        self.assertEqual(len(f._omi_bitface_items), 2)
        second["data"]["items"][0]["id"] = 1
        ov[BF.API + "?page=2&page_size=100"] = response(second)
        f, _ = self.fetcher(ov, refresh=True)
        with self.assertRaisesRegex(C.ImportError_, "duplicate"):
            BF.fetch_fresh(f)

    def test_empty_page_does_not_silently_truncate(self):
        ov, _, _ = overrides()
        ov[BF.API + "?page=1&page_size=100"] = response({"success": True, "data": {"total": 1, "items": []}})
        f, _ = self.fetcher(ov)
        with self.assertRaisesRegex(C.ImportError_, "incomplete"):
            BF.fetch_fresh(f)

    def test_detail_must_match_identity_and_file_sizes(self):
        for change, text in [(lambda d: d.update(repo_id="acme/wrong"), "identity"),
                             (lambda d: d["current_version"].update(size_bytes=1), "add up"),
                             (lambda d: d["current_version"]["files"][0].update(path="../bad"), "unsafe")]:
            ov, _, detail = overrides()
            change(detail)
            ov[BF.API + "/1"] = response({"success": True, "data": detail})
            f, _ = self.fetcher(ov, refresh=True)
            [(kind, held)] = list(BF.gather(f, small_files=True))
            self.assertEqual(kind, "reject")
            self.assertIn(text, held["reason"])


class DirectHub(P.Base):
    def test_direct_file_has_pinned_locator_and_declared_identity(self):
        ov, _, _ = overrides()
        f, op = self.fetcher(ov)
        with mock.patch.object(HUB, "repos", return_value=[REPO]):
            [(kind, rec)] = list(HUB.gather(f))
        self.assertEqual(kind, "ok")
        self.assertEqual(rec.archive, "huggingface")
        self.assertEqual(len(rec.files), 1)
        self.assertIn("/resolve/" + REV + "/", rec.downloads[0])
        template, _ = C.build_listing(rec)
        self.assertEqual(V.validate_event(template, template=True), [])
        self.assertIsNone(rec.x)
        self.assertEqual(template["kind"], V.KIND_LISTING)
        self.assertFalse(any("/resolve/" in url for url in op.calls))

    def test_projectors_adapters_and_shards_are_not_standalone_models(self):
        ov, info, _ = overrides()
        original = info["siblings"][1]
        info["siblings"] = [dict(original, rfilename=name) for name in
                            ["mmproj-model.gguf", "model-LoRA.gguf", "imatrix.gguf",
                             "model-00001-of-00002.gguf", "model-Q4_K_M.gguf"]]
        ov[HF.info_url(REPO, REV)] = response(info)
        f, _ = self.fetcher(ov)
        with mock.patch.object(HUB, "repos", return_value=[REPO]):
            items = list(HUB.gather(f))
        self.assertEqual([rec.files[0]["path"] for k, rec in items if k == "ok"], ["model-Q4_K_M.gguf"])

    def test_unpinned_or_unsafe_metadata_is_not_listed(self):
        ov, info, _ = overrides()
        ov["https://huggingface.co/api/models/" + REPO] = response({"sha": "main"})
        f, _ = self.fetcher(ov)
        with mock.patch.object(HUB, "repos", return_value=[REPO]):
            self.assertEqual(list(HUB.gather(f))[0][0], "reject")
        ov, info, _ = overrides()
        info["siblings"][1]["rfilename"] = "../model.basalt"
        ov[HF.info_url(REPO, REV)] = response(info)
        f, _ = self.fetcher(ov, refresh=True)
        with mock.patch.object(HUB, "repos", return_value=[REPO]):
            self.assertIn("unsafe", list(HUB.gather(f))[0][1]["reason"])

    def test_gated_repository_stays_gated(self):
        ov, info, _ = overrides()
        info["gated"] = "manual"
        ov[HF.info_url(REPO, REV)] = response(info)
        f, _ = self.fetcher(ov)
        with mock.patch.object(HUB, "repos", return_value=[REPO]):
            [(_, rec)] = list(HUB.gather(f))
        self.assertEqual(A.decide([A.code_for_review(r, rec, C) for r in rec.review_reasons]), A.REJECT)


class Publication(T.Base):
    def test_new_sources_publish_valid_events_and_repeat_is_idempotent(self):
        ov, _, _ = overrides()
        op = P.FixtureOpener(ov)
        f = T.G.make_fetcher(os.path.join(self.home, "ingest", "cache"), min_interval=0, retries=0, opener=op)
        s = T.G.Settings(mode="publish", sources=("bitface", "huggingface"), min_interval=0, retries=0)
        with mock.patch.object(HUB, "repos", return_value=[REPO]), mock.patch("sys.stderr"):
            code, summary = T.G.Ingest(self.node, s, fetcher=f, relay=self.relay, signer=self.signer).run()
            self.assertEqual(code, 0, summary["errors"])
            self.assertEqual(len(self.relay.listings()), 2)
            for ev in self.relay.events():
                self.assertEqual(V.validate_event(ev), [])
            code, again = T.G.Ingest(self.node, s, fetcher=f, relay=self.relay, signer=self.signer).run()
        self.assertEqual(code, 0, again["errors"])
        self.assertEqual(again["counts"]["published_listings"], 0)
        self.assertEqual(len(self.relay.listings()), 2)


if __name__ == "__main__":
    unittest.main()
