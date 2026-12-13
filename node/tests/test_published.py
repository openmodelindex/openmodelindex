"""Upstream publication dates: the optional ["published", unix_seconds, basis] tag (SCHEMA.md section 2).

    python3 -m unittest discover -s node/tests -p 'test_published.py'

Covers parsing and unknown handling in omi_validate, the Hugging Face createdAt rule in source_hf, the importer's
tag and earliest-date helpers, and the ingest backfill: a listing this node published without a date gets a
corrected, superseding listing through the normal review and approval flow, never a newer date. No network: the
ingest tests reuse test_ingest's fixture web and in-memory relay.
"""
import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
sys.path.insert(0, os.path.join(HERE, "..", "importers"))
import omi_validate as V  # noqa: E402
import importer_common as C  # noqa: E402
import source_hf as HF  # noqa: E402
import test_ingest as TI  # noqa: E402
import omi_ingest as G  # noqa: E402

T0 = 1797000000


def ev(*published, created_at=T0):
    tags = [["t", V.PROFILE_MARKER], ["title", "x"]] + [list(p) for p in published]
    return {"kind": V.KIND_LISTING, "created_at": created_at, "tags": tags, "content": ""}


class Parsing(unittest.TestCase):
    def test_known_dates(self):
        self.assertEqual(V.published_at(ev(["published", "1745725208", "huggingface:createdAt"])), 1745725208)
        self.assertEqual(V.published_basis(ev(["published", "1745725208", "huggingface:createdAt"])),
                         "huggingface:createdAt")
        self.assertEqual(V.published_at(ev(["published", "1"])), 1)  # ancient but well formed
        self.assertEqual(V.published_basis(ev(["published", "1"])), "")

    def test_unknown_dates(self):
        for tags in ([], [["published"]], [["published", ""]], [["published", "0"]], [["published", "-5"]],
                     [["published", "0123"]], [["published", "2025-04-29"]], [["published", "1.5"]],
                     [["published", "9" * 20]], [["published", "1745725208"], ["published", "1745725208"]]):
            self.assertIsNone(V.published_at(ev(*tags)), tags)
        self.assertIsNone(V.published_at({"tags": "nonsense"}))
        self.assertIsNone(V.published_at("nonsense"))

    def test_future_beyond_skew_is_unknown(self):
        self.assertEqual(V.published_at(ev(["published", str(T0 + V.SKEW)])), T0 + V.SKEW)
        self.assertIsNone(V.published_at(ev(["published", str(T0 + V.SKEW + 1)])))  # after signing
        self.assertIsNone(V.published_at(ev(["published", str(T0)], created_at=T0 + 10 ** 9), now=T0 - V.SKEW - 1))

    def test_templates_reject_malformed_signed_events_stay_valid(self):
        base = TI.G.imp()["C"]
        rec = C.Record("6529", "k", "https://example.invalid/m")
        rec.title, rec.publisher, rec.r, rec.revision = "t", "p", "https://example.invalid/r", "1"
        rec.license, rec.license_url, rec.size = "MIT", "https://example.invalid/l", 10
        rec.downloads = ["https://dl.example.invalid/w.bin"]
        rec.published = (1745725208, "huggingface:createdAt")
        tmpl, _ = base.build_listing(rec)
        self.assertIn(["published", "1745725208", "huggingface:createdAt"], tmpl["tags"])
        names = [t[0] for t in tmpl["tags"]]
        self.assertLess(names.index("published"), names.index("files_complete"))
        self.assertEqual(V.validate_event(tmpl, template=True), [])
        bad = json.loads(json.dumps(tmpl))
        bad["tags"] = [t if t[0] != "published" else ["published", "2025-04-29"] for t in bad["tags"]]
        self.assertTrue(any("published" in p for p in V.validate_event(bad, template=True)))
        dup = json.loads(json.dumps(tmpl))
        dup["tags"].append(["published", "1"])
        self.assertTrue(any("published" in p for p in V.validate_event(dup, template=True)))
        signed = dict(bad, created_at=T0, id="a" * 64, pubkey="b" * 64, sig="c" * 128)
        self.assertEqual(V.validate_event(signed), [])  # old and other readers keep the listing
        self.assertIsNone(V.published_at(signed))
        rec.published = None
        tmpl, _ = base.build_listing(rec)
        self.assertNotIn("published", [t[0] for t in tmpl["tags"]])  # unknown stays unknown


class UpstreamDates(unittest.TestCase):
    def test_hugging_face_created_at(self):
        self.assertEqual(HF.published_of({"createdAt": "2025-04-27T03:40:08.000Z", "lastModified": "2026-01-01T00:00:00Z"}),
                         (1745725208, "huggingface:createdAt"))
        # lastModified is the last commit, never a publication date
        self.assertIsNone(HF.published_of({"lastModified": "2025-04-27T03:40:08.000Z"}))
        # the day the Hub began storing creation dates: the repository is older, its date unknown
        for v in ("2022-03-02T23:29:04.000Z", "2022-03-02T23:29:05.000Z", "2021-01-01T00:00:00Z"):
            self.assertIsNone(HF.published_of({"createdAt": v}), v)
        self.assertIsNotNone(HF.published_of({"createdAt": "2022-03-03T00:00:00Z"}))
        for v in (None, "", "yesterday", 12):
            self.assertIsNone(HF.published_of({"createdAt": v}), v)
        self.assertIsNone(HF.published_of(None))

    def test_earliest_date_wins(self):
        old, new = (1600000000, "a"), (1700000000, "b")
        self.assertEqual(C.earliest_published(new, old), old)
        self.assertEqual(C.earliest_published(None, new, None), new)
        self.assertIsNone(C.earliest_published(None, None))
        self.assertEqual(C.event_published(ev(["published", "1600000000", "a"])), old)
        self.assertIsNone(C.event_published(ev(["published", "x"])))
        self.assertIsNone(C.event_published(None))

    def test_correction_keeps_the_earlier_date(self):
        t = {"tags": [["title", "x"], ["published", "1700000000", "b"], ["files_complete", "false"]]}
        G.keep_earliest_published(t, {"published": 1600000000, "published_basis": "a"})
        self.assertEqual([x for x in t["tags"] if x[0] == "published"], [["published", "1600000000", "a"]])
        t = {"tags": [["title", "x"], ["files_complete", "false"]]}
        G.keep_earliest_published(t, {"published": 1600000000, "published_basis": ""})
        self.assertEqual(t["tags"][1], ["published", "1600000000"])
        t = {"tags": [["title", "x"], ["published", "1500000000"]]}
        G.keep_earliest_published(t, {"published": 1600000000})
        self.assertEqual(t["tags"][1], ["published", "1500000000"])  # already earlier: unchanged
        t = {"tags": [["title", "x"]]}
        G.keep_earliest_published(t, {"published": None})
        self.assertEqual(t["tags"], [["title", "x"]])


CREATED = "2025-04-27T03:40:08.000Z"


class DatedWeb(TI.FixtureWeb):
    """The fixture web, with createdAt in every Hugging Face answer (as the Hub sends it)."""

    def body(self, url):
        data = super().body(url)
        if "/api/models/" in url:
            d = json.loads(data.decode("utf-8"))
            d["createdAt"] = CREATED
            data = json.dumps(d).encode("utf-8")
        return data


def importer_reads(value):
    """What the importer takes from an answer: None imitates an importer that predates published dates."""
    return mock.patch.object(HF, "published_of", lambda info: value)


class Backfill(TI.Base):
    def setUp(self):
        super().setUp()
        self.web = DatedWeb()

    def test_listing_without_date_gets_an_automatic_correction_once(self):
        """A documented upstream date is an objective correction (catalog/ADMISSION.md, class c): review mode
        reports it, a publish run supersedes this node's own listing, once, with nobody involved."""
        with importer_reads(None):
            code, sm = self.run_ingest()
            self.assertEqual(code, 0, sm["errors"])
            [old] = [l for l in self.relay.listings() if "alpha-1b" in G.import_key(l)]
            self.assertIsNone(V.published_at(old))
            listed = self.relay.listings()
            # Rediscovery without a documented date changes nothing.
            code, sm = self.run_ingest()
            self.assertEqual(code, 0, sm["errors"])
            self.assertEqual(self.relay.listings(), listed)
        self.state_reset_checked()
        code, sm = self.run_ingest(mode="review")
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(self.relay.listings(), listed)  # review mode publishes nothing
        e = self.queue()[G.import_key(old)]
        self.assertEqual(e["class"], "new-eligible")
        self.assertIn("published-date", [r["code"] for r in e["reasons"]])
        self.assertTrue(any("2025-04-27" in r["text"] for r in e["reasons"]))
        self.state_reset_checked()
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        new = [l for l in self.relay.listings() if l["id"] != old["id"] and "alpha-1b" in G.import_key(l)]
        self.assertEqual(len(new), 1)
        self.assertEqual(V.published_at(new[0]), 1745725208)
        self.assertEqual(V.published_basis(new[0]), "huggingface:createdAt")
        self.assertIn(["e", old["id"], "", "supersedes"], new[0]["tags"])
        self.assertGreater(new[0]["created_at"], old["created_at"])
        self.assertEqual(G.content_identity(new[0]), G.content_identity(old))  # the same package
        n = len(self.relay.store)
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(len(self.relay.store), n)  # no second correction
        with importer_reads((1780000000, "huggingface:createdAt")):  # a later upstream date (re-created repository)
            code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(len(self.relay.store), n)  # a dated listing is never refreshed to a newer date

    def test_unknown_upstream_date_is_checked_once(self):
        with importer_reads(None):
            code, sm = self.run_ingest()
            self.assertEqual(code, 0, sm["errors"])
            self.state_reset_checked()
            code, sm = self.run_ingest()
            self.assertEqual(code, 0, sm["errors"])
        self.assertTrue(self.state().get("published_checked"))
        self.assertFalse(any(any(r["code"] == "published-date" for r in e["reasons"]) for e in self.queue().values()))

    def state_reset_checked(self):
        st = self.state()
        st.pop("published_checked", None)
        G.write_json(os.path.join(self.home, "ingest", "state.json"), st)


if __name__ == "__main__":
    unittest.main()
