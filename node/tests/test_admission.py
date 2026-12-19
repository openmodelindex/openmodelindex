"""Tests for the objective admission rules (node/lib/omi_admission.py, catalog/ADMISSION.md) and
`omi ingest reconcile`, offline.

    python3 -m unittest node/tests/test_admission.py

Every class of reason is covered (a: rejected, b: deferred and retried, c: admitted with a note,
d: a question for a human), and so are the transition defer -> evidence appears -> admit, that
reconcile never approves in bulk, that it is idempotent, its checks of published listings, and
that public Pirate Face records can publish after upstream checks. Fixtures are the fake sources
of test_ingest.py and the recorded Pirate Face answers of test_import_pirateface.py; nothing goes
to the network.
"""
import copy
import hashlib
import json
import os
import re
import shutil
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_ingest as T  # noqa: E402

G, V = T.G, T.V
A = G.A
ALPHA_HF = r"acme/alpha-1b/revision"
BETA_HF = r"acme/beta-7b/revision"
OPEN_HF = r"acme/open-model/revision"
CATALOG = "https://openface.co/api/v1/snapshot/catalog.jsonl"


class PatchWeb(T.FixtureWeb):
    """FixtureWeb whose JSON answers can be changed: patches {url regex: fn(obj) -> obj}; extra {url: bytes}."""

    def __init__(self, patches=None, extra=None, catalog=None):
        T.FixtureWeb.__init__(self)
        self.patches = patches or {}
        self.extra = extra or {}
        self.catalog = catalog

    def body(self, url):
        if url in self.extra:
            return self.extra[url]
        data = T.FixtureWeb.body(self, url)
        if url == CATALOG and self.catalog:
            lines = [json.loads(l) for l in data.decode().splitlines() if l.strip()]
            return ("\n".join(json.dumps(self.catalog(l)) for l in lines) + "\n").encode()
        for rx, fn in self.patches.items():
            if re.search(rx, url):
                data = json.dumps(fn(json.loads(data))).encode()
        return data


def gated(info):
    info["gated"] = "manual"
    return info


def hf_license(value):
    def fn(info):
        info["cardData"] = {"license": value} if value else {}
        info["tags"] = ["license:" + value] if value else []
        return info
    return fn


class Rules(unittest.TestCase):
    def test_every_code_has_a_class_an_action_and_a_rule(self):
        for code, (cls, act, text) in A.RULES.items():
            self.assertIn(cls, "abcd", code)
            self.assertIn(act, A.STRENGTH, code)
            self.assertTrue(text and "—" not in text, code)   # plain language, no em dash
        # The class decides the action: (a) reject, (b) defer, (c) admit, (d) review.
        expect = {"a": A.REJECT, "b": A.DEFER, "c": A.ADMIT, "d": A.REVIEW}
        for code, (cls, act, _) in A.RULES.items():
            self.assertEqual(act, expect[cls], code)

    def test_strongest_action_wins(self):
        self.assertEqual(A.decide([]), A.ADMIT)
        self.assertEqual(A.decide(["license-restrictive", "no-license-file"]), A.ADMIT)
        self.assertEqual(A.decide(["license-restrictive", "source-review-only"]), A.REVIEW)
        self.assertEqual(A.decide(["source-review-only", "origin-unverified"]), A.DEFER)
        self.assertEqual(A.decide(["origin-unverified", "locator-conflict"]), A.REJECT)
        self.assertEqual(A.decide(["a-code-nobody-knows"]), A.REVIEW)          # unknown: a human decides

    def test_importer_texts(self):
        C = G.imp()["C"]

        class Rec:
            license_known = False
        known = Rec()
        known.license_known = True
        self.assertEqual(A.code_for_review("6529 license LicenseRef-6529-X differs from Hugging Face 'other'", Rec(), C),
                         "license-archive-differs")
        self.assertEqual(A.code_for_review("6529 license Apache-2.0 differs from Hugging Face 'other'", known, C),
                         "license-conflict")
        self.assertEqual(A.code_for_review("6529 license LicenseRef-6529-X differs from Hugging Face 'mit'", Rec(), C),
                         "license-conflict")
        self.assertEqual(A.code_for_review("OpenFace license 'mit' differs from Hugging Face 'apache-2.0'"),
                         "license-archive-differs")
        for text, code in [
                ("6529 license class 'conditional': conditions apply", "license-terms"),
                ("license X is not in the importer's permissive list", "license-restrictive"),
                ("Hugging Face repository is gated (manual); access terms apply upstream", "upstream-gated"),
                ("upstream comparison incomplete: 1 of 2 files compared by SHA-256", "hash-incomplete"),
                ("upstream check incomplete: HTTP 404 for https://huggingface.co/x", "upstream-incomplete"),
                ("upstream repository has 3 file(s) at this revision that the torrent does not list",
                 "partial-package"),
                ("the torrent contains no license file", "no-license-file"),
                ("contradictory hash: SHA-256 from Pirate Face differs", "contradictory"),
                ("something new an importer says", "importer-review")]:
            self.assertEqual(A.code_for_review(text), code, text)
        for text, hold, code in [
                ("held for review: found by search 'q'; Pirate Face robots.txt disallows /api for automated clients",
                 True, "robots-disallowed"),
                ("held for review: accept-first license llama (https://x): ...", True, "access-restricted"),
                ("held for review: upstream revision abc of a/b cannot be read from the Hugging Face API", True,
                 "upstream-unreadable"),
                ("held for review: something else", True, "held-other"),
                ("repo_type 'dataset': OMI lists models, not datasets", False, "not-a-model"),
                ("IPFS folder x holds 3 file(s) outside this entry", False, "no-package-locator"),
                ("manifest bytes do not match the index's manifestSha256", False, "invalid-data")]:
            self.assertEqual(A.code_for_reject(text, hold), code, text)

    def test_backoff(self):
        self.assertEqual(A.backoff(5, "budget"), 0)
        self.assertEqual(A.backoff(1, "origin-unverified"), A.BACKOFF_BASE)
        self.assertEqual(A.backoff(2, "origin-unverified"), 2 * A.BACKOFF_BASE)
        self.assertEqual(A.backoff(40, "origin-unverified"), A.BACKOFF_CAP)


class Classes(T.Base):
    """One record per class, through a whole run."""

    def test_a_license_conflict_is_rejected_not_queued(self):
        self.web = PatchWeb({ALPHA_HF: hf_license("mit")})
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        self.assertFalse(any("alpha-1b" in k for k in self.listing_keys()))
        self.assertFalse(any("alpha-1b" in k for k in self.queue()))
        self.assertFalse(any("alpha-1b" in k for k in self.state().get("deferred", {})))
        rj = [r for r in sm["rejected"] if "alpha-1b" in r["id"]]
        self.assertEqual(rj[0]["code"], "license-conflict")

    def test_a_gated_upstream_is_rejected(self):
        self.web = PatchWeb({BETA_HF: gated})
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        self.assertFalse(any("beta-7b" in k for k in self.listing_keys()))
        self.assertEqual(sm["outcomes"]["reject"].get("upstream-gated"), 1)

    def test_b_defer_then_evidence_appears_then_admit(self):
        """Missing evidence (the upstream answer cannot be read) defers the record with its reason and a
        next-retry time; runs before that time do not ask again; once it is due and the evidence is there,
        the record is admitted and published, with nobody involved."""
        self.web.fail = {ALPHA_HF: "404"}
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        self.assertFalse(any("alpha-1b" in k for k in self.listing_keys()))
        [(key, d)] = [(k, d) for k, d in self.state()["deferred"].items() if "alpha-1b" in k]
        self.assertEqual(d["code"], "upstream-incomplete")
        self.assertEqual(d["attempts"], 1)
        self.assertGreater(d["next_retry"], d["last_tried"])
        self.assertNotIn(key, self.queue())                     # not a question for a human
        asked = len([u for u in self.web.log if re.search(ALPHA_HF, u)])
        self.web.fail = {}                                      # the evidence is there now
        code, sm = self.run_ingest()                            # ...but the retry is not due yet
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(len([u for u in self.web.log if re.search(ALPHA_HF, u)]), asked)
        self.assertEqual(self.state()["deferred"][key]["attempts"], 1)
        self.assertFalse(any("alpha-1b" in k for k in self.listing_keys()))
        code, out = self.cli("deferred")
        self.assertIn("next retry after", out)
        st = self.state()
        st["deferred"][key]["next_retry"] = 0                   # time passes
        G.write_json(os.path.join(self.home, "ingest", "state.json"), st)
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        self.assertIn(key, self.listing_keys())
        self.assertNotIn(key, self.state()["deferred"])

    def test_b_repeated_missing_evidence_backs_off(self):
        self.web.fail = {ALPHA_HF: "404"}
        self.run_ingest()
        for expect in (2, 3):
            st = self.state()
            key = [k for k in st["deferred"] if "alpha-1b" in k][0]
            st["deferred"][key]["next_retry"] = 0
            G.write_json(os.path.join(self.home, "ingest", "state.json"), st)
            self.run_ingest()
            d = self.state()["deferred"][key]
            self.assertEqual(d["attempts"], expect)
            self.assertEqual(d["next_retry"] - d["last_tried"], A.backoff(expect, d["code"]))

    def test_b_budget_deferral_is_retried_next_run(self):
        code, sm = self.run_ingest(mode="review", max_requests=3)
        st = self.state().get("deferred", {})
        self.assertTrue(st)
        for d in st.values():
            self.assertEqual(d["code"], "budget")
            self.assertLessEqual(d["next_retry"], d["last_tried"])

    def test_c_unknown_license_is_shown_as_unknown_and_admitted(self):
        self.web = PatchWeb({OPEN_HF: hf_license(None)})
        code, sm = self.run_ingest(auto=G.ALL)
        self.assertEqual(code, 0, sm["errors"])
        [of] = [e for e in self.relay.listings() if "open-model" in G.import_key(e)]
        self.assertEqual(V.tag_value(of, "license"), "NOASSERTION")

    def test_d_only_permission_questions_reach_the_queue(self):
        with mock.patch.dict(G.NO_AUTO_PUBLISH, {"openface": "test: terms unresolved"}):
            code, sm = self.run_ingest(auto=G.ALL)
        self.assertEqual(code, 0, sm["errors"])
        human = [e for e in self.queue().values() if e["class"] in ("review", "approved")]
        self.assertEqual(len(human), 1)
        self.assertEqual([r["code"] for r in human[0]["reasons"]], ["source-review-only"])
        for e in self.queue().values():
            for r in e["reasons"]:
                self.assertNotEqual(A.action(r["code"]), A.REJECT)

    def test_small_upstream_files_are_compared_but_weights_never_fetched(self):
        cfg = b'{"model_type": "tiny"}\n'
        tiny = b"\x00" * 10

        def sha(b):
            return hashlib.sha256(b).hexdigest()

        def blob(b):
            return hashlib.sha1(b"blob %d\x00" % len(b) + b).hexdigest()

        def catalog(line):
            m = line.get("manifest")
            if isinstance(m, dict) and m.get("repo_id") == "acme/open-model":
                m["files"] += [{"path": "config.json", "size_bytes": len(cfg), "sha256": sha(cfg)},
                               {"path": "tiny.bin", "size_bytes": len(tiny), "sha256": sha(tiny)}]
                m["total_size_bytes"] += len(cfg) + len(tiny)
            return line

        def hf(info):
            info["siblings"] += [{"rfilename": "config.json", "size": len(cfg), "blobId": blob(cfg)},
                                 {"rfilename": "tiny.bin", "size": len(tiny), "blobId": blob(tiny)}]
            return info
        rev = "0316613118698736c7a48f50958cfe09782294f5"
        base = "https://huggingface.co/acme/open-model/resolve/%s/" % rev
        self.web = PatchWeb({OPEN_HF: hf}, extra={base + "config.json": cfg, base + "tiny.bin": tiny},
                            catalog=catalog)
        code, sm = self.run_ingest(auto=G.ALL)
        self.assertEqual(code, 0, sm["errors"])
        self.assertIn(base + "config.json", self.web.log)
        self.assertNotIn(base + "tiny.bin", self.web.log)            # a weights file is never downloaded
        [d] = [d for k, d in self.state()["deferred"].items() if "open-model" in k]
        self.assertEqual(d["code"], "hash-incomplete")                # so it cannot be verified: deferred


class Corrections(T.Base):
    """A correction of this node's own listing (publication date, base model) goes through every admission
    rule a new record does. Only a clean correction is published automatically."""

    def setUp(self):
        T.Base.setUp(self)
        import test_published as P
        self.P = P
        self.web = P.DatedWeb()
        with P.importer_reads(None):
            code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        [self.old] = [l for l in self.relay.listings() if "alpha-1b" in G.import_key(l)]
        self.assertIsNone(V.published_at(self.old))
        self.P.Backfill.state_reset_checked(self)
        self.n = len(self.relay.listings())

    def corrected(self):
        return [l for l in self.relay.listings() if "alpha-1b" in G.import_key(l) and l["id"] != self.old["id"]]

    def alpha(self):
        return self.queue().get(G.import_key(self.old))

    def test_clean_date_correction_is_published_automatically(self):
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        [new] = self.corrected()
        self.assertIn(["e", self.old["id"], "", "supersedes"], new["tags"])
        self.assertEqual(V.published_at(new), 1745725208)

    def test_correction_from_a_review_only_source_waits_for_a_human(self):
        with mock.patch.dict(G.NO_AUTO_PUBLISH, {"6529": "test: terms unresolved"}):
            code, sm = self.run_ingest()
            self.assertEqual(code, 0, sm["errors"])
            self.assertEqual(self.corrected(), [])
            e = self.alpha()
            self.assertEqual(e["class"], "review")
            self.assertEqual({r["code"] for r in e["reasons"]} >= {"published-date", "source-review-only"}, True)
            code, out = self.cli("approve", e["key"])
            self.assertEqual(code, 0, out)
            self.P.Backfill.state_reset_checked(self)
            code, sm = self.run_ingest()
            self.assertEqual(code, 0, sm["errors"])
            self.assertEqual(len(self.corrected()), 1)               # the matching approval counts

    def test_correction_whose_record_now_fails_admission_is_not_published(self):
        class Gated(self.P.DatedWeb):
            def body(self_, url):
                data = self.P.DatedWeb.body(self_, url)
                if re.search(ALPHA_HF, url):
                    data = json.dumps(gated(json.loads(data))).encode()
                return data
        self.web = Gated()
        shutil.rmtree(os.path.join(self.home, "ingest", "cache"))   # read the upstream again
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(self.corrected(), [])
        self.assertIsNone(self.alpha())
        self.assertIn(self.old["id"], {l["id"] for l in self.relay.listings()})   # nothing withdrawn

    def test_correction_with_a_locator_conflict_is_not_published(self):
        other = {k: copy.deepcopy(self.old[k]) for k in ("kind", "content", "tags", "created_at")}
        for t in other["tags"]:
            if t[0] == "file" and t[1] == "config.json":
                t[3] = "0" * 64
            if t[0] == "imported_from":
                t[2] = "6529:someone-else@x"
        ev = T.FakeSigner("b" * 64).sign(other)
        self.relay.store[ev["id"]] = ev
        code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(self.corrected(), [])
        self.assertTrue(any(r.get("code") == "locator-conflict" for r in sm["rejected"]), sm["rejected"])

    def test_correction_with_an_unsafe_field_is_not_published(self):
        C = G.imp()["C"]
        orig = C.build_listing

        def build(rec, *a, **kw):
            tmpl, info = orig(rec, *a, **kw)
            if "alpha-1b" in rec.key:
                tmpl["tags"] = [["license_url", "javascript:alert(1)"] if t[0] == "license_url" else t
                                for t in tmpl["tags"]]
            return tmpl, info
        with mock.patch.object(C, "build_listing", build):
            code, sm = self.run_ingest()
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(self.corrected(), [])
        self.assertTrue(any(r.get("code") == "invalid-data" and "alpha-1b" in r["id"] for r in sm["rejected"]))

    def test_base_model_correction_needs_the_matching_approval(self):
        C = G.imp()["C"]
        orig = C.build_listing
        base = {"v": "hf:example/alpha-base"}

        def build(rec, *a, **kw):
            tmpl, info = orig(rec, *a, **kw)
            if "alpha-1b" in rec.key:
                tmpl["tags"].insert(1, ["quantization", "Q8_0"])
                tmpl["tags"].insert(1, ["base_model", base["v"]])
            return tmpl, info
        with mock.patch.object(C, "build_listing", build), \
                mock.patch.dict(G.NO_AUTO_PUBLISH, {"6529": "test: terms unresolved"}):
            self.run_ingest(mode="review")
            e = self.alpha()
            self.assertIn("lineage", [r["code"] for r in e["reasons"]])
            code, out = self.cli("approve", e["key"])
            self.assertEqual(code, 0, out)
            base["v"] = "hf:example/another-base"                 # the upstream now states something else
            st = self.state()
            st.pop("lineage_checked", None)
            st.pop("published_checked", None)
            G.write_json(os.path.join(self.home, "ingest", "state.json"), st)
            code, sm = self.run_ingest()
            self.assertEqual(code, 0, sm["errors"])
            self.assertEqual(self.corrected(), [])                # the approval was for another base model
            self.assertEqual(self.alpha()["class"], "review")


class Reconcile(T.Base):
    def reconcile(self, apply=False, withdraw=False, mode="review", auto=G.ALL):
        s = G.Settings(mode=mode, sources=("6529", "openface"), auto_publish=auto, min_interval=0, retries=0)
        f = G.make_fetcher(os.path.join(self.home, "ingest", "cache"), offline=False, max_requests=600, timeout=5,
                           retries=0, min_interval=0, opener=self.web)
        with mock.patch("sys.stderr"):
            return G.reconcile(self.node, s, apply=apply, withdraw=withdraw, fetcher=f, relay=self.relay,
                               signer=self.signer)

    def old_queue(self):
        """A review queue as the previous version left it: every record needed a human."""
        self.run_ingest(mode="review")
        q = G.load_json(os.path.join(self.home, "ingest", "queue.json"), {})
        for e in q["items"].values():
            e["class"] = "review"
            e["reasons"] = [{"code": "license", "text": "old"}, {"code": "no-license-file", "text": "old"}]
        q["items"]["lab/model-x@btih:" + "ab" * 20] = {
            "key": "lab/model-x@btih:" + "ab" * 20, "id": "held1", "source": "pirateface", "class": "review",
            "held": True, "reasons": [{"code": "held", "text": "robots"}]}
        q["items"]["6529:gone@" + "0" * 40] = {"key": "6529:gone@" + "0" * 40, "id": "gone1", "source": "6529",
                                                "class": "review", "reasons": [{"code": "license", "text": "old"}]}
        G.write_json(os.path.join(self.home, "ingest", "queue.json"), q)
        st = self.state()
        st.pop("deferred", None)
        G.write_json(os.path.join(self.home, "ingest", "state.json"), st)
        shutil.rmtree(os.path.join(self.home, "ingest", "cache"))   # the sources are read again
        return q

    def files(self):
        out = {}
        for n in ("queue.json", "state.json"):
            with open(os.path.join(self.home, "ingest", n), "rb") as fh:
                out[n] = fh.read()
        return out

    def test_dry_run_writes_nothing_and_never_approves_in_bulk(self):
        self.old_queue()
        self.web = PatchWeb({BETA_HF: gated})       # one queued record is now objectively disqualified
        before = self.files()
        self.signer.allowed = False
        code, rep = self.reconcile()
        self.assertEqual(code, 0, rep["errors"])
        self.assertEqual(self.files(), before)      # nothing written
        self.assertEqual(self.relay.store, {})      # nothing published
        self.assertEqual(self.staged(), [])
        eq = rep["earlier_queue"]
        self.assertEqual(eq["admit"]["total"], 2)   # alpha-1b, open-model: they meet every rule
        self.assertEqual(eq["reject"]["by_reason"], {"upstream-gated": 1})
        self.assertEqual(eq["dropped"]["total"], 1)         # Pirate Face is not enabled
        self.assertEqual(eq["not-evaluated"]["total"], 1)   # the source no longer offers it
        self.assertNotIn("review", eq)
        self.assertFalse(any(d.get("decision") == "approved" for d in self.state().get("decisions", {}).values()))

    def test_apply_follows_the_rules_and_is_idempotent(self):
        self.old_queue()
        self.web = PatchWeb({BETA_HF: gated})
        code, rep = self.reconcile(apply=True, mode="publish")
        self.assertEqual(code, 0, rep["errors"])
        keys = self.listing_keys()
        self.assertEqual(len(keys), 2)
        self.assertFalse(any("beta-7b" in k for k in keys))         # rejected records are never published
        self.assertEqual(self.queue(), {})                           # nothing left for a human
        n, q, d = len(self.relay.store), self.queue(), self.state().get("deferred")
        code, rep2 = self.reconcile(apply=True, mode="publish")
        self.assertEqual(code, 0, rep2["errors"])
        self.assertEqual(len(self.relay.store), n)
        self.assertEqual(self.queue(), q)
        self.assertEqual(self.state().get("deferred"), d)
        self.assertEqual(rep2["records"]["unchanged"]["total"], 2)
        self.assertNotIn("admit", rep2["records"])
        code, rep3 = self.reconcile()
        self.assertEqual(rep3["records"], rep2["records"])
        self.assertEqual(rep3["published"], rep2["published"])

    def test_published_listings_checked_and_only_objectively_invalid_withdrawn(self):
        self.run_ingest(auto=G.ALL)
        [alpha] = [e for e in self.relay.listings() if "alpha-1b" in G.import_key(e)]

        def resign(tags_fn, dt):
            t = {k: copy.deepcopy(alpha[k]) for k in ("kind", "content", "tags", "created_at")}
            t["created_at"] += dt
            tags_fn(t["tags"])
            ev = self.signer.sign(t)
            self.relay.store[ev["id"]] = ev
            return ev
        dup = resign(lambda tags: None, 5)                           # same package, second listing

        def unsafe(tags):
            for t in tags:
                if t[0] == "license_url":
                    t[1] = "http://example.com/license"
                if t[0] == "imported_from":
                    t[2] = "6529:unsafe@x"
        bad = resign(unsafe, 6)

        def conflict(tags):
            for t in tags:
                if t[0] == "file" and t[1] == "config.json":
                    t[3] = "0" * 64
                if t[0] == "imported_from":
                    t[2] = "6529:other@x"
        other = resign(conflict, 7)
        code, rep = self.reconcile()
        self.assertEqual(code, 0, rep["errors"])
        v = {c["id"]: c["verdict"] for c in rep["published"]["listings"]}
        self.assertEqual(v.get(dup["id"]), "withdraw")
        self.assertEqual(v.get(bad["id"]), "withdraw")
        self.assertEqual(v.get(other["id"]), "human")
        self.assertNotIn(alpha["id"], v)                              # the first listing is fine
        self.assertFalse([e for e in self.relay.labels() if V.tag_value(e, "l") == "withdrawn"])  # dry run
        with self.assertRaises(G.IngestError):
            self.reconcile(withdraw=True)                             # needs --apply and publish mode
        code, rep = self.reconcile(apply=True, withdraw=True, mode="publish")
        self.assertEqual(code, 0, rep["errors"])
        self.assertEqual(sorted(rep["withdrawn"]), sorted([dup["id"], bad["id"]]))
        w = [e for e in self.relay.labels() if V.tag_value(e, "l") == "withdrawn"]
        self.assertEqual(len(w), 2)
        for e in w:
            self.assertEqual(V.validate_event(e), [])
            self.assertEqual(V.tag_value(e, "result"), "confirmed")
        code, rep = self.reconcile(apply=True, withdraw=True, mode="publish")
        self.assertEqual(rep["withdrawn"], [])                        # idempotent
        self.assertIn(alpha["id"], {e["id"] for e in self.relay.listings()})

    def test_cli_flags(self):
        code, out = self.cli("reconcile", "--withdraw-invalid")
        self.assertEqual(code, 2)
        self.assertIn("--apply", out)


class PirateFace(T.Base):
    """Public Pirate Face metadata is eligible without a source-level permission hold."""

    def setUp(self):
        T.Base.setUp(self)
        import test_import_pirateface as P
        self.P = P
        env = mock.patch.dict(os.environ, {"OMI_PIRATEFACE_QUERIES": "", "OMI_PIRATEFACE_REPOS": ""})
        env.start()
        self.addCleanup(env.stop)

    def run_pf(self, overrides=None):
        op = self.P.FixtureOpener(overrides)
        s = G.Settings(mode="publish", sources=("pirateface",), auto_publish=G.ALL, min_interval=0, retries=0)
        f = G.make_fetcher(os.path.join(self.home, "ingest", "cache"), max_requests=600, timeout=5, retries=0,
                           min_interval=0, opener=op)
        with mock.patch("sys.stderr"):
            code, sm = G.Ingest(self.node, s, fetcher=f, relay=self.relay, signer=self.signer).run()
        return code, sm, op

    def test_public_metadata_is_not_blocked_by_robots(self):
        code, sm, op = self.run_pf()
        self.assertEqual(code, 0, sm["errors"])
        self.assertTrue([u for u in op.calls if "/api/" in u], op.calls)
        self.assertNotIn("robots-disallowed", sm["outcomes"].get("reject", {}))
        self.assertEqual(self.queue(), {})
        self.assertTrue(any("aesoteric/" in G.import_key(ev) for ev in self.relay.listings()))

    def test_public_listing_and_labels_publish_once(self):
        code, sm, op = self.run_pf()
        self.assertEqual(code, 0, sm["errors"])
        listings = self.relay.listings()
        self.assertTrue(listings)
        self.assertTrue(self.relay.labels())
        self.assertEqual(self.queue(), {})
        self.assertNotIn("source-review-only", sm["outcomes"].get("review", {}))
        for ev in listings:
            self.assertEqual(V.validate_event(ev), [])
        code, again, _ = self.run_pf()
        self.assertEqual(code, 0, again["errors"])
        self.assertEqual(again["counts"]["published_listings"], 0)
        self.assertEqual(len(self.relay.listings()), len(listings))


if __name__ == "__main__":
    unittest.main()
