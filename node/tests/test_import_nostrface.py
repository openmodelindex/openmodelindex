"""Tests for the NostrFace source (node/importers/source_nostrface.py, nostr_read.py) through `omi ingest`.

    OMI_NAK=/path/nak python3 -m unittest node/tests/test_import_nostrface.py

Offline. Source events are signed here with nak and test keys (skipped when nak cannot be found) and
served by FakeNostrRelay, which answers REQ like relay.nostrface.co (newest first, since/until
inclusive, limit). Hugging Face answers come from FakeHF. Nothing goes to the network and nothing is
written to any relay but the in-memory one of the test.
"""
import contextlib
import copy
import email.message
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = os.path.join(HERE, "..")
sys.path.insert(0, os.path.join(NODE, "lib"))
import omi_cli as CLI  # noqa: E402
import omi_ingest as G  # noqa: E402
import omi_validate as V  # noqa: E402

G.imp()
import nostr_read as NR  # noqa: E402
import source_nostrface as NF  # noqa: E402

try:
    NAK = CLI.find_tool("nak")
except CLI.OmiError:
    NAK = None

SEC_A = "11" * 32        # the configured indexer in these tests
SEC_B = "22" * 32        # a second configured author
SEC_X = "33" * 32        # an author outside the policy
NODE_PK = "ab" * 32
T0 = 1797000000
ROOT_A = "e1" * 32       # BEP-52 pieces roots in the fixtures
HF_CREATED = "2024-05-01T10:00:00.000Z"


def pubkey(sec):
    return CLI.pubkey_of(sec)


def sign(sec, kind, tags, content="", created_at=T0):
    return CLI.sign_template({"kind": kind, "tags": tags, "content": content, "created_at": created_at}, sec)


def sha(n):
    return ("%02x" % n) * 32


def btmh_of(x):
    return (x * 2)[:64]


def model_tags(repo, rev, x, files, btmh=None, shas=True, extra=(), size=None, license="apache-2.0"):
    """NostrFace-style tags. files: [(path, size, sha256 or None, pieces root or None)]."""
    tags = [["title", repo.split("/")[1]], ["t", repo.split("/")[1]], ["d", repo], ["x", x]]
    if btmh:
        tags.append(["i", "btmh:1220" + btmh])
    tags += [["type", "model"], ["revision", rev], ["upstream", "https://huggingface.co/" + repo],
             ["format", "safetensors"], ["size", str(size if size is not None else sum(f[1] for f in files))],
             ["tracker", "udp://tracker.example.org:6969/announce"], ["license", license], ["params", "7B"]]
    for p, n, d, root in files:
        tags.append(["file", p, str(n)] + ([root] if root else []))
        if shas and d:
            tags.append(["sha256", p, d])
    tags.append(["webseed", "https://huggingface.co/%s/resolve/%s/" % (repo, rev), "flat"])
    return tags + [list(t) for t in extra]


class FakeNostrRelay:
    """REQ answered like relay.nostrface.co: matching events newest first, limit applied after sorting."""

    def __init__(self, events=()):
        self.events = list(events)
        self.ignore_authors = False
        self.on_req = None
        self.forged_first = []      # (event) copies served before the real events, whatever the filter
        self.reqs = []
        self.connections = 0

    def __call__(self, url, deadline):
        self.connections += 1
        relay = self

        class Conn:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def req(self, flt, max_events, **kw):
                relay.reqs.append(dict(flt))
                if relay.on_req:
                    relay.on_req(len(relay.reqs))
                out = []
                for e in sorted(relay.events, key=lambda e: -e["created_at"]):
                    if flt.get("kinds") and e["kind"] not in flt["kinds"]:
                        continue
                    if flt.get("authors") and e["pubkey"] not in flt["authors"] and not relay.ignore_authors:
                        continue
                    if "since" in flt and e["created_at"] < flt["since"]:
                        continue
                    if "until" in flt and e["created_at"] > flt["until"]:
                        continue
                    out.append((json.dumps(e, separators=(",", ":"), ensure_ascii=False), e))
                    if len(out) >= flt.get("limit", 10 ** 9):
                        break
                out = [(json.dumps(e, separators=(",", ":")), e) for e in relay.forged_first] + out
                return {"events": out[:max_events], "oversized": 0, "over_cap": max(0, len(out) - max_events),
                        "notices": []}

        return Conn()


class Resp:
    def __init__(self, data):
        self.data, self.status = data, 200
        self.headers = email.message.Message()
        self.headers["Content-Length"] = str(len(data))

    def read(self, n=-1):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeHF:
    """Hugging Face API answers built from {(repo, rev): {"files": {path: (size, sha256)}, "license", "gated"}}.
    Every file is an LFS file (its SHA-256 is in the API answer). robots.txt of the relay host answers 426."""

    def __init__(self):
        self.repos = {}
        self.log = []

    def add(self, repo, rev, files, license="apache-2.0", gated=False, created=HF_CREATED):
        self.repos[(repo, rev)] = {"files": files, "license": license, "gated": gated, "created": created}

    def __call__(self, req, timeout=None):
        url = req.full_url
        self.log.append(url)
        if url.endswith("/robots.txt"):
            raise urllib.error.HTTPError(url, 426, "Upgrade Required", email.message.Message(), None)
        for (repo, rev), r in self.repos.items():
            if url == "https://huggingface.co/api/models/%s/revision/%s?blobs=true" % (repo, rev):
                body = {"id": repo, "sha": rev, "gated": r["gated"], "createdAt": r["created"],
                        "cardData": {"license": r["license"]}, "tags": [],
                        "siblings": [{"rfilename": p, "size": n, "blobId": "0" * 40, "lfs": {"sha256": d, "size": n}}
                                     for p, (n, d) in r["files"].items()]}
                return Resp(json.dumps(body).encode())
        raise urllib.error.HTTPError(url, 404, "not found", email.message.Message(), None)


class FakeRelay:
    def __init__(self):
        self.store = {}

    def events(self):
        return list(self.store.values())

    def present(self, ids):
        return {i for i in ids if i in self.store}

    def ready(self):
        return True

    fail = False

    def publish(self, ev):
        if self.fail:
            return False, "error: test relay refuses writes"
        if ev["id"] in self.store:
            return False, "duplicate"
        self.store[ev["id"]] = ev
        return True, ""

    def listings(self):
        return [e for e in self.store.values() if e["kind"] in (V.KIND_TORRENT, V.KIND_LISTING)]


class FakeSigner:
    def __init__(self):
        self.signed = 0

    def pubkey(self):
        return NODE_PK

    def sign(self, tmpl):
        self.signed += 1
        ev = copy.deepcopy(tmpl)
        ev["pubkey"] = NODE_PK
        ev["id"] = G.event_id(NODE_PK, ev)
        ev["sig"] = "0" * 128
        return ev


REPO, REV, REV2 = "acme/nf-model", "a" * 40, "b" * 40
X1, X2 = "1" * 40, "2" * 40
FILES = [("config.json", 700, sha(1), None), ("model.safetensors", 5000000, sha(2), ROOT_A)]


@unittest.skipUnless(NAK, "nak not found (set OMI_NAK)")
class Base(unittest.TestCase):
    ENV = ("OMI_NOSTRFACE_PERMISSION", "OMI_NOSTRFACE_AUTHORS", "OMI_NOSTRFACE_PAGE", "OMI_NOSTRFACE_MAX_EVENTS",
           "OMI_NOSTRFACE_STORE", "OMI_NOSTRFACE_RELAY", "OMI_NOSTRFACE_MAX_MB")

    @classmethod
    def setUpClass(cls):
        cls.PK_A, cls.PK_B, cls.PK_X = pubkey(SEC_A), pubkey(SEC_B), pubkey(SEC_X)

    def setUp(self):
        self.saved = {k: os.environ.pop(k, None) for k in self.ENV}
        os.environ["OMI_NOSTRFACE_AUTHORS"] = self.PK_A
        self.tmp = tempfile.mkdtemp(prefix="omi-nf-test-")
        home = os.path.join(self.tmp, "node")
        os.makedirs(home)
        with open(os.path.join(home, "omi.conf"), "w") as fh:
            fh.write("[node]\nname = nf-test\nport = 18659\n")
        with open(os.path.join(home, "policy.conf"), "w") as fh:
            fh.write("[policy]\nallow_authors =\nblock_authors =\ndeny_ids_file = deny-ids.txt\n")
        open(os.path.join(home, "deny-ids.txt"), "w").close()
        self.home = home
        self.node = CLI.Node(home)
        self.nostr = FakeNostrRelay()
        self.hf = FakeHF()
        self.relay = FakeRelay()
        self.signer = FakeSigner()
        NF.CONNECT = self.nostr

    def tearDown(self):
        NF.CONNECT = None
        for k, v in self.saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_ingest(self, mode="review", sources=("nostrface",), offline=False, max_requests=600):
        s = G.Settings(mode=mode, sources=sources, auto_publish=G.ALL, offline=offline, max_requests=max_requests,
                       min_interval=0, retries=0)
        f = G.make_fetcher(os.path.join(self.home, "ingest", "cache"), offline=offline, max_requests=max_requests,
                           timeout=5, retries=0, min_interval=0, opener=self.hf)
        with contextlib.redirect_stderr(io.StringIO()):
            code, sm = G.Ingest(self.node, s, fetcher=f, relay=self.relay, signer=self.signer).run()
        self.assertEqual(code, 0, sm["errors"])
        return sm

    def items(self):
        state = G.load_json(os.path.join(self.home, "ingest", "state.json"), {})
        return state.get("deferred", {})

    def sync_last(self):
        return G.load_json(os.path.join(self.home, "ingest", "nostrface", "sync.json"), {}).get("last", {})

    def good_event(self, sec=SEC_A, created_at=T0, files=FILES, x=X1, rev=REV, **kw):
        return sign(sec, 2003, model_tags(REPO, rev, x, files, btmh=btmh_of(x), **kw), "Some prose by NostrFace.",
                    created_at)

    def reasons(self, sm):
        return sm["reasons"]


class SourcePolicy(Base):
    def test_public_metadata_is_enabled_by_default(self):
        self.assertIn("nostrface", G.DEFAULT_SOURCES)
        self.assertIn("nostrface", G.Settings.from_env({}).sources)
        self.assertIn("nostrface", G.Settings.from_env({"OMI_INGEST_SOURCES": "6529 nostrface"}).sources)

    def test_public_records_do_not_need_a_permission_flag_or_robots_read(self):
        self.hf.add(REPO, REV, {p: (n, d) for p, n, d, _ in FILES})
        self.nostr.events = [self.good_event()]
        sm = self.run_ingest()
        self.assertEqual(sm["counts"]["new-eligible"], 1)
        self.assertFalse(any(url.endswith("/robots.txt") for url in self.hf.log))

    def test_explicit_source_list_is_respected(self):
        self.nostr.events = [self.good_event()]
        web = []
        s = G.Settings(mode="review", sources=("6529", "openface"), min_interval=0, retries=0, offline=True)
        f = G.make_fetcher(os.path.join(self.home, "ingest", "cache"), offline=True, timeout=5, retries=0,
                           min_interval=0, opener=lambda req, timeout=None: web.append(req.full_url))
        with contextlib.redirect_stderr(io.StringIO()):
            G.Ingest(self.node, s, fetcher=f, relay=self.relay, signer=self.signer).run()
        self.assertEqual(self.nostr.connections, 0)
        self.assertFalse(os.path.exists(os.path.join(self.home, "ingest", "nostrface")))

    def test_permission_hold_is_source_level_and_automatic(self):
        os.environ["OMI_NOSTRFACE_PERMISSION"] = "hold"
        self.hf.add(REPO, REV, {p: (n, d) for p, n, d, _ in FILES})
        self.nostr.events = [self.good_event()]
        sm = self.run_ingest()
        self.assertEqual(sm["counts"]["deferred"], 1)
        self.assertEqual(sm["counts"]["new-eligible"], 0)
        self.assertEqual(sm["queue"]["needs_human"], 0)      # never a per-record human queue
        self.assertEqual(sm["queue"]["size"], 0)
        d = list(self.items().values())
        self.assertEqual([e["code"] for e in d], ["source-permission"])
        self.assertTrue(any("held automatically" in w for w in sm["warnings"]), sm["warnings"])
        # approve cannot override it
        self.assertIn("source-permission", G.NOT_APPROVABLE)


    def run_raw(self, mode="publish"):
        s = G.Settings(mode=mode, sources=("nostrface",), auto_publish=G.ALL, min_interval=0, retries=0)
        f = G.make_fetcher(os.path.join(self.home, "ingest", "cache"), timeout=5, retries=0, min_interval=0,
                           opener=self.hf)
        with contextlib.redirect_stderr(io.StringIO()):
            return G.Ingest(self.node, s, fetcher=f, relay=self.relay, signer=self.signer).run()

    def staged_items(self):
        d = os.path.join(self.home, "ingest", "staged")
        out = []
        for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            out += G.load_json(os.path.join(d, name, "batch.json"), {}).get("items", [])
        return out

    def test_revoked_permission_keeps_staged_batches_unpublished(self):
        self.hf.add(REPO, REV, {p: (n, d) for p, n, d, _ in FILES})
        self.nostr.events = [self.good_event()]
        os.environ["OMI_NOSTRFACE_PERMISSION"] = "granted"
        self.relay.fail = True                       # staged, but the local relay refuses: the batch stays
        code, sm = self.run_raw()
        self.assertNotEqual(code, 0)
        self.assertEqual([it["source"] for it in self.staged_items()], ["nostrface"])
        # Permission revoked: the staged batch is not published, and it stays staged.
        os.environ["OMI_NOSTRFACE_PERMISSION"] = "hold"
        self.relay.fail = False
        code, sm = self.run_raw()
        self.assertEqual(self.relay.listings(), [])
        self.assertEqual(len(self.staged_items()), 1)
        self.assertTrue(any("is not published" in w for w in sm["warnings"]), sm["warnings"])
        # Granted again: published once.
        os.environ["OMI_NOSTRFACE_PERMISSION"] = "granted"
        code, sm = self.run_raw()
        self.assertEqual(code, 0, sm["errors"])
        self.assertEqual(len(self.relay.listings()), 1)
        self.assertEqual(self.staged_items(), [])


class Validation(Base):
    def test_forged_copy_does_not_hide_the_real_event(self):
        """A copy claiming the real event's id but altered (and dated far ahead) comes first: it is refused,
        the real event is still stored, and the forged date moves no paging window."""
        good = self.good_event()
        forged = dict(good, content="altered", created_at=T0 + 10 ** 6)
        self.nostr.forged_first = [forged]
        self.nostr.events = [good]
        self.run_ingest()
        last = self.sync_last()
        self.assertEqual(last["valid_signature"], 1, last)
        self.assertEqual(last["duplicates"], 0, last)
        p = os.path.join(self.home, "ingest", "nostrface", "events", good["id"][:2], good["id"] + ".json")
        self.assertTrue(os.path.exists(p))
        st = G.load_json(os.path.join(self.home, "ingest", "nostrface", "sync.json"), {})
        self.assertEqual(st["newest"], T0)
        # Second run: nothing new is stored and the forged date still moves nothing.
        self.run_ingest()
        self.assertEqual(self.sync_last()["stored"], 0)
        self.assertEqual(G.load_json(os.path.join(self.home, "ingest", "nostrface", "sync.json"), {})["newest"], T0)

    def test_forged_and_wrong_author_refused(self):
        good = self.good_event()
        bad_id = dict(self.good_event(created_at=T0 + 3, x="4" * 40), content="changed after signing")
        other = self.good_event(created_at=T0 + 1, x=X2)
        bad_sig = dict(other, sig=good["sig"])                     # a real signature, of another event
        wrong_author = self.good_event(sec=SEC_X, created_at=T0 + 2, x="3" * 40)
        self.nostr.events = [good, bad_id, bad_sig, wrong_author]
        self.nostr.ignore_authors = True                             # a relay that does not apply the filter
        self.run_ingest()
        last = self.sync_last()
        self.assertEqual(last["received"], 4)
        self.assertEqual(last["valid_signature"], 1)
        inv = last["invalid"]
        self.assertEqual(inv.get("the event id does not match its content (NIP-01)"), 1, inv)
        self.assertEqual(inv.get("the Schnorr signature does not verify (NIP-01)"), 1, inv)
        self.assertEqual(sum(v for k, v in inv.items() if "author policy" in k), 1, inv)
        stored = os.listdir(os.path.join(self.home, "ingest", "nostrface", "events"))
        self.assertEqual(len(stored), 1)

    def test_original_event_kept_unmodified(self):
        ev = self.good_event()
        self.nostr.events = [ev]
        self.run_ingest()
        p = os.path.join(self.home, "ingest", "nostrface", "events", ev["id"][:2], ev["id"] + ".json")
        with open(p) as fh:
            kept = json.loads(fh.read())
        self.assertEqual(kept, ev)
        self.assertTrue(CLI.nak_verify(kept))

    def test_resource_limits(self):
        files = [("f%03d.bin" % i, 10, sha(i % 200 + 1), None) for i in range(140)]   # 2 tags per file: > 256
        self.nostr.events = [sign(SEC_A, 2003, model_tags(REPO, REV, X1, files))]
        self.run_ingest()
        self.assertIn("more than 256 tags (SCHEMA.md section 6)", self.sync_last()["invalid"])

    def test_root_is_never_a_hash(self):
        files = [("model.safetensors", 5000000, None, ROOT_A)]     # no sha256 tag; only a pieces root
        self.hf.add(REPO, REV, {"model.safetensors": (5000000, ROOT_A)})   # even if the values happened to agree
        self.nostr.events = [self.good_event(files=files)]
        self.run_ingest()
        d = list(self.items().values())
        self.assertEqual(len(d), 1)
        self.assertIn(d[0]["code"], ("hash-incomplete", "hash-missing"))
        p = NF.parse(self.nostr.events[0])
        self.assertEqual(p["files"][0]["sha256"], "")
        rec = NF.convert(p, None, use_hf=False)
        tmpl, _ = G.imp()["C"].build_listing(rec)
        self.assertNotIn(ROOT_A, json.dumps(tmpl))
        self.assertEqual(V.tag_value(tmpl, "files_complete"), "false")

    def test_hash_equal_to_root_rejected_for_large_files(self):
        files = [("model.safetensors", 5000000, ROOT_A, ROOT_A)]
        self.nostr.events = [self.good_event(files=files)]
        sm = self.run_ingest()
        self.assertEqual(sm["counts"]["rejected"], 1)
        self.assertIn("root and hash confused", sm["rejected"][0]["reason"])

    def test_missing_fields_and_multiple_formats(self):
        ev_formats = sign(SEC_A, 2003, model_tags(REPO, REV, X1, FILES, extra=[["format", "gguf"]]))
        p = NF.parse(ev_formats)
        rec = NF.convert(p, None, use_hf=False)
        self.assertEqual(rec.format, "safetensors")              # computed from the files, one value
        for drop, why in (("d", "missing d"), ("revision", "40-hex"), ("size", "missing size"), ("x", "x is not")):
            tags = [t for t in model_tags(REPO, REV, X1, FILES) if t[0] != drop]
            with self.assertRaises(NF.ImportError_) as cm:
                NF.parse(sign(SEC_A, 2003, tags))
            self.assertIn(why, str(cm.exception))
        self.assertIsNone(V.tag_value(G.imp()["C"].build_listing(rec)[0], "params"))

    def test_trackers_webseeds_prose_and_dates(self):
        self.hf.add(REPO, REV, {p: (n, d) for p, n, d, _ in FILES})
        self.nostr.events = [self.good_event(created_at=T0)]
        os.environ["OMI_NOSTRFACE_PERMISSION"] = "granted"
        sm = self.run_ingest(mode="publish")
        self.assertEqual(sm["counts"]["published_listings"], 1, sm)
        ev = self.relay.listings()[0]
        names = {t[0] for t in ev["tags"]}
        self.assertFalse(names & {"tracker", "webseed", "download", "params", "category"}, names)
        self.assertNotIn("tracker.example.org", json.dumps(ev))
        self.assertNotIn("Some prose by NostrFace", ev["content"])
        self.assertEqual(V.tag_value(ev, "published"), str(G.imp()["C"].iso_to_unix(HF_CREATED)))
        self.assertNotEqual(V.tag_value(ev, "published"), str(T0))
        src = [t for t in ev["tags"] if t[0] == "source"]
        self.assertEqual(src, [["source", "nostrface", self.nostr.events[0]["id"], self.PK_A]])
        self.assertEqual(ev["pubkey"], NODE_PK)                     # OMI's own statement, not a re-signing
        self.assertEqual(V.tag_value(ev, "x"), X1)
        self.assertIn(["i", "btmh:1220" + btmh_of(X1)], ev["tags"])
        self.assertEqual([t[1] for t in ev["tags"] if t[0] == "imported_from"], ["nostrface"])
        self.assertEqual(V.validate_event(ev), [])
        # A repeat run publishes nothing new.
        sm2 = self.run_ingest(mode="publish")
        self.assertEqual(sm2["counts"]["published_listings"], 0)
        self.assertEqual(sm2["counts"]["unchanged"], 1)
        self.assertEqual(len(self.relay.listings()), 1)


class Translation(Base):
    def test_dataset_and_relayed_pirate_face(self):
        self.hf.add(REPO, REV, {p: (n, d) for p, n, d, _ in FILES})
        ds = sign(SEC_A, 2003, [t if t[0] != "type" else ["type", "dataset"] for t in model_tags(REPO, REV, X1, FILES)])
        pf = sign(SEC_A, 2003, model_tags(REPO, REV, X2, FILES, extra=[["category", "pirateface"]]),
                  "Imported from PirateFace torrent index.", T0 + 1)
        ds2 = sign(SEC_A, 2003, [["type", "dataset"] if t[0] == "type" else
                                 ["upstream", "https://huggingface.co/datasets/" + REPO] if t[0] == "upstream" else t
                                 for t in model_tags(REPO, REV, "5" * 40, FILES)], "", T0 + 2)
        self.assertEqual(NF.parse(ds2)["type"], "dataset")
        self.nostr.events = [ds, pf]
        sm = self.run_ingest()
        self.assertEqual(sm["reasons"].get("not-a-model"), 1, sm["reasons"])
        self.assertNotIn("relayed-restricted", sm["reasons"])
        self.assertEqual(sm["counts"]["rejected"], 1)
        self.assertEqual(sm["counts"]["new-eligible"], 1)

    def test_gated_upstream_rejected(self):
        self.hf.add(REPO, REV, {p: (n, d) for p, n, d, _ in FILES}, gated="manual")
        self.nostr.events = [self.good_event()]
        sm = self.run_ingest()
        self.assertEqual(sm["reasons"].get("upstream-gated"), 1, sm["reasons"])
        self.assertEqual(sm["counts"]["rejected"], 1)

    def test_contradicting_upstream_rejected(self):
        self.hf.add(REPO, REV, {"config.json": (700, sha(9)), "model.safetensors": (5000000, sha(2))})
        self.nostr.events = [self.good_event()]
        sm = self.run_ingest()
        self.assertEqual(sm["reasons"].get("contradictory"), 1, sm["reasons"])

    def test_stale_revision_is_an_earlier_revision(self):
        self.hf.add(REPO, REV, {p: (n, d) for p, n, d, _ in FILES})
        self.hf.add(REPO, REV2, {p: (n, d) for p, n, d, _ in FILES})
        self.nostr.events = [self.good_event(created_at=T0), self.good_event(created_at=T0 + 50, x=X2, rev=REV2)]
        os.environ["OMI_NOSTRFACE_PERMISSION"] = "granted"
        sm = self.run_ingest()
        self.assertEqual(sm["reasons"].get("earlier-revision"), 1, sm["reasons"])
        self.assertEqual(sm["counts"]["new-eligible"], 2)

    def test_conflicting_file_lists_from_one_author(self):
        other = [("config.json", 701, sha(1), None), ("model.safetensors", 5000000, sha(2), ROOT_A)]
        self.nostr.events = [self.good_event(created_at=T0), self.good_event(created_at=T0 + 5, files=other)]
        sm = self.run_ingest()
        self.assertEqual(sm["reasons"].get("contradictory"), 1, sm["reasons"])
        self.assertEqual(sm["counts"]["deferred"], 0)

    def test_republished_same_torrent_is_not_a_conflict(self):
        self.hf.add(REPO, REV, {p: (n, d) for p, n, d, _ in FILES})
        self.nostr.events = [self.good_event(created_at=T0, shas=False), self.good_event(created_at=T0 + 5)]
        os.environ["OMI_NOSTRFACE_PERMISSION"] = "granted"
        sm = self.run_ingest()
        self.assertEqual(sm["counts"]["new-eligible"], 1, sm)


class Dedup(Base):
    def existing(self, files, source="openface"):
        """A listing of the same torrent already on the node, imported from OpenFace."""
        tags = [["t", "omi-v0.2"], ["t", "model"], ["title", REPO], ["publisher", "acme"],
                ["r", "https://huggingface.co/%s/tree/%s" % (REPO, REV)], ["revision", REV],
                ["license", "Apache-2.0"], ["license_url", "https://huggingface.co/%s/tree/%s" % (REPO, REV)],
                ["format", "safetensors"], ["size", str(sum(f[1] for f in files))], ["files_complete", "true"],
                ["x", X1], ["i", "btmh:1220" + btmh_of(X1)]]
        tags += [["file", p, str(n), d, "other"] for p, n, d, _ in files]
        tags.append(["imported_from", source, "hf:%s@%s#btih:%s" % (REPO, REV, X1),
                     "https://openface.co/api/v1/snapshot/catalog.jsonl"])
        ev = FakeSigner().sign({"kind": 2003, "tags": tags, "content": "", "created_at": T0 - 100})
        self.relay.store[ev["id"]] = ev

    def test_duplicate_infohash_same_files_is_already_indexed(self):
        self.existing(FILES)
        self.hf.add(REPO, REV, {p: (n, d) for p, n, d, _ in FILES})
        self.nostr.events = [self.good_event()]
        os.environ["OMI_NOSTRFACE_PERMISSION"] = "granted"
        sm = self.run_ingest(mode="publish")
        self.assertEqual(sm["counts"]["unchanged"], 1, sm)
        self.assertEqual(sm["reasons"].get("already-indexed"), 1)
        self.assertEqual(sm["counts"]["published_listings"], 0)

    def test_duplicate_infohash_other_files_is_a_conflict(self):
        self.existing([("config.json", 700, sha(1), None)])
        self.hf.add(REPO, REV, {p: (n, d) for p, n, d, _ in FILES})
        self.nostr.events = [self.good_event()]
        os.environ["OMI_NOSTRFACE_PERMISSION"] = "granted"
        sm = self.run_ingest(mode="publish")
        self.assertEqual(sm["reasons"].get("locator-conflict"), 1, sm["reasons"])
        self.assertEqual(sm["counts"]["published_listings"], 0)

    def test_same_name_other_torrent_is_not_merged(self):
        self.existing(FILES)
        self.hf.add(REPO, REV, {p: (n, d) for p, n, d, _ in FILES})
        self.nostr.events = [self.good_event(x=X2)]               # same repo and files, another torrent
        os.environ["OMI_NOSTRFACE_PERMISSION"] = "granted"
        sm = self.run_ingest()
        self.assertNotEqual(sm["counts"]["unchanged"], 1)
        self.assertEqual(sm["reasons"].get("duplicate-files"), 1, sm["reasons"])   # same file set: never listed twice

    def test_signer_isolation_and_deletions(self):
        os.environ["OMI_NOSTRFACE_AUTHORS"] = "%s %s" % (self.PK_A, self.PK_B)
        self.hf.add(REPO, REV, {p: (n, d) for p, n, d, _ in FILES})
        a = self.good_event(sec=SEC_A, created_at=T0)
        b = self.good_event(sec=SEC_B, created_at=T0 + 1)          # the same torrent from a second author
        third = sign(SEC_B, 5, [["e", a["id"]]], "", T0 + 2)         # B deleting A's event: ignored
        stranger = sign(SEC_X, 5, [["e", a["id"]]], "", T0 + 3)      # not in the policy: refused
        self.nostr.events = [a, b, third, stranger]
        os.environ["OMI_NOSTRFACE_PERMISSION"] = "granted"
        sm = self.run_ingest(mode="publish")
        self.assertEqual(sm["counts"]["published_listings"], 1, sm)
        ev = self.relay.listings()[0]
        self.assertEqual([t for t in ev["tags"] if t[0] == "source"], [["source", "nostrface", a["id"], self.PK_A]])
        self.assertEqual(sm["reasons"].get("already-indexed"), 1)   # B's statement: same package, not merged
        # A withdraws its own event: the record is rejected as source-withdrawn; the listing stays (history).
        self.nostr.events.append(sign(SEC_A, 5, [["e", a["id"]]], "", T0 + 10))
        sm = self.run_ingest(mode="publish")
        self.assertEqual(sm["reasons"].get("source-withdrawn"), 1, sm["reasons"])
        self.assertEqual(len(self.relay.listings()), 1)            # nothing erased, nothing merged
        self.assertIn(ev["id"], self.relay.store)
        self.assertEqual(sm["reasons"].get("already-indexed"), 1)   # B's statement: the package is still listed
        # Reconcile (dry run) keeps the derived listing: it was accurate for its revision; nothing is withdrawn.
        s = G.Settings(mode="review", sources=("nostrface",), min_interval=0, retries=0, offline=True)
        f = G.make_fetcher(os.path.join(self.home, "ingest", "cache"), offline=True, timeout=5, retries=0,
                           min_interval=0, opener=self.hf)
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            code, rep = G.reconcile(self.node, s, fetcher=f, relay=self.relay, signer=self.signer)
        self.assertEqual(code, 0)
        self.assertNotIn("withdraw", rep["published"]["verdicts"])
        self.assertEqual(len(self.relay.listings()), 1)


class Pagination(Base):
    def test_small_byte_budget_does_not_truncate_backfill(self):
        os.environ["OMI_NOSTRFACE_PAGE"] = "100"
        os.environ["OMI_NOSTRFACE_MAX_MB"] = "1"
        self.nostr.events = [sign(SEC_A, 2003, model_tags("acme/b%02d" % i, REV, "%040x" % (i + 1), FILES),
                                  "", T0 + i) for i in range(20)]
        self.run_ingest()
        last = self.sync_last()
        self.assertEqual(last["stored"], 20)
        self.assertTrue(last["complete"])
        self.assertTrue(all(r["limit"] <= 8 for r in self.nostr.reqs))

    def test_unverified_full_page_keeps_backfill_pending(self):
        os.environ["OMI_NOSTRFACE_PAGE"] = "5"
        bad = self.good_event()
        bad["sig"] = "0" * 128
        self.nostr.forged_first = [bad] * 5
        self.run_ingest()
        last = self.sync_last()
        self.assertFalse(last["complete"])
        self.assertEqual(last["stopped_by"], "page has no verified timestamps")
        self.nostr.forged_first = []
        self.nostr.events = [self.good_event()]
        self.run_ingest()
        self.assertEqual(self.sync_last()["stored"], 1)
        self.assertTrue(self.sync_last()["complete"])

    def test_same_second_cap_never_marks_omitted_events_complete(self):
        from unittest import mock
        os.environ["OMI_NOSTRFACE_PAGE"] = "2"
        self.nostr.events = [sign(SEC_A, 2003, model_tags("acme/dense%02d" % i, REV, "%040x" % (i + 1), FILES),
                                  "", T0) for i in range(6)]
        with mock.patch.object(NF, "SECOND_CAP", 4):
            self.run_ingest()
        self.assertFalse(self.sync_last()["complete"])
        self.assertEqual(self.sync_last()["stopped_by"], "same-second event cap")
        self.run_ingest()
        self.assertTrue(self.sync_last()["complete"])
        store = NF.Store(os.path.join(self.home, "ingest", "nostrface"))
        self.assertEqual(store.count(), 6)

    def test_same_second_pages_and_restart(self):
        os.environ["OMI_NOSTRFACE_PAGE"] = "5"
        os.environ["OMI_NOSTRFACE_MAX_EVENTS"] = "7"
        evs = []
        for i in range(25):
            ts = T0 + (100 if i < 12 else i)                      # 12 events in one second
            evs.append(sign(SEC_A, 2003, model_tags("acme/m%02d" % i, REV, "%040x" % (i + 1), FILES), "", ts))
        self.nostr.events = evs
        self.run_ingest()
        first = self.sync_last()
        self.assertFalse(first["complete"])
        self.assertLessEqual(first["stored"], 7 + 5 + 12)
        for _ in range(6):
            self.run_ingest()
        stored = sum(len(fs) for _, _, fs in os.walk(os.path.join(self.home, "ingest", "nostrface", "events")))
        self.assertEqual(stored, 25)
        self.assertTrue(self.sync_last()["complete"])
        # A late event (older created_at than the newest, inside the overlap) is found by the forward window.
        late = sign(SEC_A, 2003, model_tags("acme/late", REV, "f" * 40, FILES), "", T0 + 99)
        self.nostr.events.append(late)
        self.run_ingest()
        self.assertEqual(self.sync_last()["stored"], 1)
        self.run_ingest()
        self.assertEqual(self.sync_last()["stored"], 0)

    def test_stop_request_between_pages_saves_progress(self):
        import signal
        os.environ["OMI_NOSTRFACE_PAGE"] = "5"
        os.environ["OMI_NOSTRFACE_MAX_EVENTS"] = "100"
        self.nostr.events = [sign(SEC_A, 2003, model_tags("acme/s%02d" % i, REV, "%040x" % (i + 1), FILES), "",
                                  T0 + i) for i in range(20)]
        s = G.Settings(mode="review", sources=("nostrface",), auto_publish=G.ALL, min_interval=0, retries=0)
        f = G.make_fetcher(os.path.join(self.home, "ingest", "cache"), timeout=5, retries=0, min_interval=0,
                           opener=self.hf)
        eng = G.Ingest(self.node, s, fetcher=f, relay=self.relay, signer=self.signer)

        def stop_after_first(n):
            if n == 1:
                eng.cancel.requested = signal.SIGINT      # what the signal handler records
        self.nostr.on_req = stop_after_first
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                code, sm = eng.run()
        finally:
            eng.cancel.reset()                            # the stop flag is process-wide
        self.assertEqual(code, 130)
        self.assertEqual(len(self.nostr.reqs), 1)        # no page after the stop request
        last = self.sync_last()
        self.assertEqual(last["stopped_by"], "stop requested")
        self.assertEqual(last["stored"], 5)
        self.assertFalse(last["complete"])
        # The next run continues below the saved point and finishes.
        self.nostr.on_req = None
        self.run_ingest()
        stored = sum(len(fs) for _, _, fs in os.walk(os.path.join(self.home, "ingest", "nostrface", "events")))
        self.assertEqual(stored, 20)

    def test_offline_reads_only_the_store(self):
        self.nostr.events = [self.good_event()]
        self.run_ingest()
        n = self.nostr.connections
        self.run_ingest(offline=True)
        self.assertEqual(self.nostr.connections, n)


class ReadOnlyClient(unittest.TestCase):
    def test_client_cannot_write(self):
        c = NR.Connection.__new__(NR.Connection)
        for msg in (["EVENT", {}], ["AUTH", {}], ["COUNT", "x", {}]):
            with self.assertRaises(NR.RelayError):
                c.send(msg)

    def test_relay_url_policy(self):
        self.assertIsNone(NR.check_relay_url("wss://relay.nostrface.co"))
        for u in ("ws://relay.nostrface.co", "https://relay.nostrface.co", "wss://user:pw@relay.example",
                  "wss://relay.example/?q=1"):
            self.assertIsNotNone(NR.check_relay_url(u), u)

    def test_against_a_local_websocket_server(self):
        """The real client against a tiny local server (plain TCP via sock_factory): REQ to EOSE, oversized
        messages skipped, and only REQ and CLOSE ever sent."""
        import base64
        import hashlib
        import struct
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        got = []

        def frame(text):
            data = text.encode()
            n = len(data)
            hdr = bytes([0x81]) + (bytes([n]) if n < 126 else bytes([126]) + struct.pack(">H", n) if n < 65536
                                   else bytes([127]) + struct.pack(">Q", n))
            return hdr + data

        def serve():
            c, _ = srv.accept()
            buf = b""
            while b"\r\n\r\n" not in buf:
                buf += c.recv(4096)
            key = [ln.split(b":", 1)[1].strip() for ln in buf.split(b"\r\n") if ln.lower().startswith(b"sec-websocket-key")][0]
            acc = base64.b64encode(hashlib.sha1(key + NR.GUID.encode()).digest())
            c.sendall(b"HTTP/1.1 101 Switching\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: "
                      + acc + b"\r\n\r\n")
            while True:
                h = c.recv(2)
                if len(h) < 2:
                    break
                n = h[1] & 0x7F
                if n == 126:
                    n = struct.unpack(">H", c.recv(2))[0]
                mask = c.recv(4)
                data = b""
                while len(data) < n:
                    data += c.recv(n - len(data))
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
                if h[0] & 0x0F == 0x8:
                    break
                msg = json.loads(data)
                got.append(msg[0])
                if msg[0] == "REQ":
                    c.sendall(frame(json.dumps(["NOTICE", "hello"])))
                    c.sendall(frame(json.dumps(["EVENT", msg[1], {"id": "a" * 64, "created_at": 1}])))
                    c.sendall(frame(json.dumps(["EVENT", msg[1], {"id": "b" * 64, "pad": "x" * 3000}])))
                    c.sendall(frame(json.dumps(["EOSE", msg[1]])))
            c.close()

        t = threading.Thread(target=serve, daemon=True)
        t.start()
        conn = NR.Connection("wss://127.0.0.1:%d" % port, timeout=5, max_message=1000,
                             sock_factory=lambda h, p, to: socket.create_connection((h, p), timeout=to))
        with conn:
            res = conn.req({"kinds": [2003]}, 10)
        t.join(5)
        srv.close()
        self.assertEqual([e[1]["id"] for e in res["events"]], ["a" * 64])
        self.assertEqual(res["oversized"], 1)
        self.assertEqual(json.loads(res["events"][0][0])["id"], "a" * 64)
        self.assertEqual(set(got), {"REQ", "CLOSE"})


class HostileRelay(unittest.TestCase):
    """The real client against hostile local servers (plain TCP via sock_factory): memory and bytes stay bounded."""
    GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

    @staticmethod
    def frame(op, data, fin=True, n=None):
        import struct
        n = len(data) if n is None else n
        h = bytes([(0x80 if fin else 0) | op])
        h += bytes([n]) if n < 126 else (bytes([126]) + struct.pack(">H", n) if n < 65536
                                         else bytes([127]) + struct.pack(">Q", n))
        return h + data

    def serve(self, behaviour):
        import base64
        import hashlib
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        self.addCleanup(srv.close)

        def run():
            c, _ = srv.accept()
            buf = b""
            while b"\r\n\r\n" not in buf:
                buf += c.recv(4096)
            key = [ln.split(b":", 1)[1].strip() for ln in buf.split(b"\r\n")
                   if ln.lower().startswith(b"sec-websocket-key")][0]
            acc = base64.b64encode(hashlib.sha1(key + self.GUID.encode()).digest())
            c.sendall(b"HTTP/1.1 101 OK\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: "
                      + acc + b"\r\n\r\n")
            c.recv(65536)   # the REQ
            try:
                behaviour(c)
            except OSError:
                pass
            finally:
                c.close()
        threading.Thread(target=run, daemon=True).start()
        port = srv.getsockname()[1]
        return NR.Connection("wss://relay.test", timeout=5, max_message=NF.MAX_MESSAGE,
                             sock_factory=lambda h, p, to: socket.create_connection(("127.0.0.1", port), timeout=to))

    def test_large_events_stop_at_the_byte_budget(self):
        big = json.dumps(["EVENT", "omi1", {"id": "x", "content": "a" * (NF.MAX_MESSAGE - 200)}]).encode()

        def flood(c):
            for _ in range(200):          # 25 MiB if read to the end
                c.sendall(self.frame(0x1, big))
        conn = self.serve(flood)
        with conn, self.assertRaises(NR.RelayError) as cm:
            conn.req({"kinds": [2003]}, 10, max_bytes=1 << 20)
        self.assertIn("byte budget", str(cm.exception))
        self.assertLess(conn.bytes_read, (1 << 20) + 65536 + 16)

    def test_giant_frame_stops_at_the_byte_budget(self):
        def giant(c):
            c.sendall(self.frame(0x1, b"", n=1 << 62))
            while True:
                c.sendall(b"a" * 65536)
        conn = self.serve(giant)
        with conn, self.assertRaises(NR.RelayError) as cm:
            conn.req({"kinds": [2003]}, 10, max_bytes=2 << 20)
        self.assertIn("byte budget", str(cm.exception))

    def test_kept_events_are_capped(self):
        def many(c):
            for i in range(30):
                c.sendall(self.frame(0x1, json.dumps(["EVENT", "omi1", {"id": "%064x" % i}]).encode()))
            c.sendall(self.frame(0x1, b'["EOSE","omi1"]'))
            c.recv(65536)
        conn = self.serve(many)
        with conn:
            res = conn.req({"kinds": [2003]}, 3, max_bytes=1 << 20)
        self.assertEqual(len(res["events"]), 3)
        self.assertEqual(res["over_cap"], 27)

    def test_interleaved_fragments_refused(self):
        def bad(c):
            c.sendall(self.frame(0x1, b'["NOTICE",', fin=False) + self.frame(0x1, b'"hi"]'))
            c.recv(65536)
        conn = self.serve(bad)
        with conn, self.assertRaises(NR.RelayError) as cm:
            conn.req({"kinds": [2003]}, 3)
        self.assertIn("interleaved", str(cm.exception))

    def test_stop_request_ends_a_silent_wait(self):
        import time
        def silent(c):
            time.sleep(8)
        conn = self.serve(silent)
        t0 = time.monotonic()
        flag = []
        threading.Timer(0.5, lambda: flag.append(1)).start()
        with conn, self.assertRaises(NR.RelayError) as cm:
            conn.req({"kinds": [2003]}, 3, stop=lambda: bool(flag))
        self.assertIn("stop requested", str(cm.exception))
        self.assertLess(time.monotonic() - t0, 3)

    def test_limits_fit_the_byte_budget(self):
        lim = NF.limits()
        self.assertLessEqual(lim["max_message"], 256 * 1024)
        self.assertLessEqual(NF.SECOND_CAP * lim["max_message"], lim["max_bytes"])
        self.assertLessEqual(min(lim["page"], 500) * lim["max_message"], lim["max_bytes"])


if __name__ == "__main__":
    unittest.main()
