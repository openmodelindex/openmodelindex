"""Tests for omi_web (search interface) using a projection built from JSONL events.

    python3 -m unittest discover -s node/tests -p 'test_web*.py'

No external tools needed. Events here have real NIP-01 ids but fake signatures:
omi_web relies on strfry for signature checks and re-validates only the OMI
profile, so these tests exercise indexing, rendering and escaping. The strfry
integration lives in test_web_strfry.py. HTTP ports: 18581-18589.
"""
import hashlib
import http.client
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
import omi_web as W  # noqa: E402

A = "a" * 64          # listing author
B = "b" * 64          # someone else
VER = "c" * 64        # a verifier
T0 = 1797000000
W1 = "1" * 64         # weight digests
W2 = "2" * 64


def mk(kind, tags, content="", pubkey=A, created_at=T0):
    tags = [["t", "omi-v0.2"]] + tags
    ser = json.dumps([0, pubkey, created_at, kind, tags, content], ensure_ascii=False, separators=(",", ":"))
    eid = hashlib.sha256(ser.encode("utf-8")).hexdigest()
    return {"id": eid, "pubkey": pubkey, "created_at": created_at, "kind": kind, "tags": tags,
            "content": content, "sig": "f" * 128}


def listing(title, kind=2003, pubkey=A, created_at=T0, extra=None, x="1" * 40, content="desc",
            fmt="safetensors", license="Apache-2.0", publisher="Example Lab", size="1000"):
    tags = [["title", title], ["publisher", publisher], ["r", "https://example.invalid/"],
            ["revision", "v1"], ["license", license], ["license_url", "https://example.invalid/LICENSE"],
            ["format", fmt], ["size", size]]
    if kind == 2003:
        tags.append(["x", x])
    return mk(kind, tags + (extra or []), content, pubkey, created_at)


def label(claim, targets, pubkey=B, result="confirmed", content="", extra=None, created_at=T0 + 100):
    tags = [["L", "org.openmodelindex"], ["l", claim, "org.openmodelindex"]] + [["e", t] for t in targets] + \
        [["result", result], ["observed_at", str(created_at)], ["method", "manual check"]]
    return mk(1985, tags + (extra or []), content, pubkey, created_at)


HOSTILE = '<script>alert("t")</script>'
HOSTILE_ATTR = '"><img src=x onerror=alert(1)>'


class Base(unittest.TestCase):
    port = 18581
    brand = None
    cfg_extra = {}

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="omi-web-test-")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(self.home, "state"))
        os.makedirs(os.path.join(self.home, "snapshots"))
        with open(os.path.join(self.home, "omi.conf"), "w") as fh:
            fh.write("[node]\nname = test-node\nbind = 127.0.0.1\nport = 18599\n")
        with open(os.path.join(self.home, "deny-ids.txt"), "w") as fh:
            fh.write("# none\n")
        self.events_path = os.path.join(self.tmp, "events.jsonl")
        self.events = []
        self.server = None

    def tearDown(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, events):
        self.events = list(events)
        with open(self.events_path, "w", encoding="utf-8") as fh:
            for ev in self.events:
                fh.write(json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + "\n")

    def start(self, events, **cfg):
        self.write(events)
        over = {"port": self.port, "page_size": 10, "access_log": "false"}
        over.update(self.cfg_extra)
        over.update(cfg)
        self.cfg = W.load_config(self.home, self.brand, over)
        self.server, self.proj = W.build(self.cfg, W.FileSource(self.events_path))
        self.proj.refresh()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def get(self, path, method="GET"):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, dict(r.headers), r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read().decode("utf-8")

    def api(self, path):
        st, _, body = self.get(path)
        self.assertEqual(st, 200, body[:300])
        return json.loads(body)


def get_cell(html):
    """The Get cell(s) of result rows."""
    return "".join(re.findall(r'<td class="getvia">(.*?)</td></tr>', html, re.S))


def direct_links(html):
    """Links a result row opens at once: Get cell links outside any menu."""
    return re.findall(r'<a class="get" href="([^"]+)"', re.sub(r"<details.*?</details>", "", get_cell(html), flags=re.S))


def menus(html):
    """The row menus of the Get cells: (summary text without markup and sizes, panel html)."""
    out = []
    for summary, panel in re.findall(r'<details class="getmenu[^"]*"><summary[^>]*>(.*?)</summary>(.*?)</details>',
                                     get_cell(html), re.S):
        text = re.sub(r"<[^>]+>", "", re.sub(r'<span class="visually-hidden">.*?</span>', "", summary)).strip()
        out.append((re.sub(r" [0-9][^\u25be]*(?= \u25be)", "", text), panel))  # the method, without its sizes
    return out


def section_of(body, anchor):
    i = body.index('id="%s"' % anchor)
    return body[i:body.index("</section>", i)]


class Escaping(Base):
    port = 18581

    def test_hostile_fields_are_escaped(self):
        bad = listing(HOSTILE, publisher=HOSTILE_ATTR, content="</pre><script>x()</script>\nline2",
                      extra=[["file", "dir/<b>x</b>.bin", "1000", W1, "weights<i>"],
                             ["quantization", HOSTILE_ATTR],
                             ["download", 'https://example.invalid/a"onmouseover="alert(1)']])
        lab = label("security_warning", [bad["id"]], content=HOSTILE,
                    extra=[["evidence", 'https://example.invalid/"><script>e()</script>']])
        self.start([bad, lab])
        pages = ["/", "/search?q=script", "/browse", "/listing/" + bad["id"], "/search?q=" + urllib.request.quote(HOSTILE),
                 "/search?publisher=" + urllib.request.quote(HOSTILE_ATTR), "/about"]
        for p in pages:
            st, hdr, body = self.get(p)
            self.assertEqual(st, 200, p)
            self.assertEqual(body.count("<script"), 1, "only our own script tag on " + p)
            self.assertIn('<script src="/static/copy.js"></script>', body)
            self.assertNotIn("<img", body)
            self.assertNotIn("<b>x</b>", body)
            self.assertNotIn('"onmouseover', body)
            self.assertNotIn('<i>', body)
        st, _, body = self.get("/listing/" + bad["id"])
        self.assertIn("&lt;script&gt;alert(&quot;t&quot;)&lt;/script&gt;", body)
        self.assertIn("&quot;&gt;&lt;img src=x onerror=alert(1)&gt;", body)
        # the HTTPS download is linked with its quote escaped inside the attribute
        self.assertIn('href="https://example.invalid/a&quot;onmouseover=&quot;alert(1)"', body)

    def test_api_json_is_ascii_and_escapes(self):
        bad = listing(HOSTILE)
        self.start([bad])
        st, hdr, body = self.get("/api/search?q=alert")
        self.assertEqual(hdr["Content-Type"], "application/json")
        self.assertNotIn("<", body)
        data = json.loads(body)
        self.assertEqual(data["results"][0]["title"], HOSTILE)

    def test_invalid_events_are_not_indexed(self):
        js = listing("JS license", extra=[])
        js["tags"] = [t if t[0] != "license_url" else ["license_url", "javascript:alert(1)"] for t in js["tags"]]
        bidi = listing("evil‮exe.txt")
        old = listing("Old marker")
        old["tags"][0] = ["t", "omi-v0.1"]
        good = listing("Good model")
        self.start([js, bidi, old, good])
        d = self.api("/api/search")
        self.assertEqual([r["title"] for r in d["results"]], ["Good model"])
        for ev in (js, bidi, old):
            self.assertEqual(self.get("/listing/" + ev["id"])[0], 404)

    def test_clean_makes_bidi_visible(self):
        self.assertEqual(W.clean("a‮b\x00c"), "a\\u202eb\\u0000c")
        self.assertEqual(W.h("<⁦>"), "&lt;\\u2066&gt;")

    def test_fts_syntax_is_neutralized(self):
        self.start([listing("Alpha model")])
        for q in ['"', 'NEAR(a b)', '*', 'title:alpha', 'a OR', "-x", "(((", "x" * 1000, "^"]:
            st, _, body = self.get("/search?q=" + urllib.request.quote(q))
            self.assertEqual(st, 200, q)
        self.assertEqual(self.api("/api/search?q=alph")["total"], 1)
        self.assertEqual(len(self.api("/api/search?q=" + "y" * 1000)["query"]), W.MAX_QUERY)


class Semantics(Base):
    port = 18582

    def test_withdrawal_same_author_only(self):
        a = listing("Withdrawn one")
        b = listing("Kept one", x="2" * 40)
        w_self = label("withdrawn", [a["id"]], pubkey=A, content="license problem")
        w_other = label("withdrawn", [b["id"]], pubkey=B, content="I do not like it")
        self.start([a, b, w_self, w_other])
        titles = [r["title"] for r in self.api("/api/search")["results"]]
        self.assertEqual(titles, ["Kept one"])
        d = self.api("/api/search?show=all")
        self.assertEqual(sorted(r["title"] for r in d["results"]), ["Kept one", "Withdrawn one"])
        self.assertEqual(self.api("/api/search")["hidden_withdrawn_or_superseded"], 1)
        _, _, body = self.get("/listing/" + a["id"])
        self.assertIn("Withdrawn by its author", body)
        self.assertIn("license problem", body)
        _, _, body = self.get("/listing/" + b["id"])
        self.assertNotIn("Withdrawn by its author", body)
        self.assertIn("not by the listing author: no effect", body)
        _, _, body = self.get("/search")
        self.assertIn("1 withdrawn or replaced model hidden", body)

    def test_withdrawn_listing_offers_no_working_links(self):
        a = listing("Gone", kind=7864, extra=[["i", "ipfs:bafybeic742i3t7thpgfpr2aej7ln2ga64dapc62tbhl665rg66npdjzjty"],
                                              ["download", "https://dl.example.invalid/gone.tar"]])
        old = listing("Old", x="8" * 40)
        new = listing("New", x="9" * 40, created_at=T0 + 10, extra=[["e", old["id"], "", "supersedes"]])
        w = label("withdrawn", [a["id"]], pubkey=A, content="bad files")
        self.start([a, old, new, w])
        for eid, loc in ((a["id"], "ipfs://"), (a["id"], "https://dl.example.invalid/gone.tar"), (old["id"], "magnet:?")):
            _, _, body = self.get("/listing/" + eid)
            self.assertNotIn('href="' + loc, body)
            self.assertNotIn('class="copy"', body)
            self.assertIn("<summary>Show the old links (not offered)</summary>", body)
        self.assertIn('href="magnet:?xt=urn:btih:' + "9" * 40, self.get("/listing/" + new["id"])[2])

    def test_supersession_same_author_only(self):
        old = listing("Model v1", created_at=T0)
        new = listing("Model v2", created_at=T0 + 10, x="2" * 40, extra=[["e", old["id"], "", "supersedes"]])
        other = listing("Victim", x="3" * 40)
        hijack = listing("Hijack", pubkey=B, x="4" * 40, extra=[["e", other["id"], "", "supersedes"]])
        missing = listing("Points nowhere", x="5" * 40, extra=[["e", "9" * 64, "", "supersedes"]])
        self.start([old, new, other, hijack, missing])
        titles = sorted(r["title"] for r in self.api("/api/search")["results"])
        self.assertEqual(titles, ["Hijack", "Model v2", "Points nowhere", "Victim"])
        _, _, body = self.get("/listing/" + old["id"])
        self.assertIn("Replaced by its author", body)
        self.assertIn("/listing/" + new["id"], body)
        _, _, body = self.get("/listing/" + new["id"])
        self.assertIn("(same author)", body)
        _, _, body = self.get("/listing/" + hijack["id"])
        self.assertIn("by a different author: ignored", body)
        _, _, body = self.get("/listing/" + other["id"])
        self.assertNotIn("Replaced by its author", body)
        self.assertIn("they are ignored", body)
        _, _, body = self.get("/listing/" + missing["id"])
        self.assertIn("not on this node", body)

    def test_related_versus_interchangeable(self):
        files = [["file", "model.safetensors", "1000", W1, "weights"], ["file", "config.json", "10", "3" * 64, "config"]]
        p1 = listing("Pkg torrent", size="1010", extra=files + [["files_complete", "true"]])
        p2 = listing("Pkg ipfs", kind=7864, size="1010",
                     extra=files + [["files_complete", "true"], ["i", "ipfs:bafybeidmhdaoh23qj4qswhxvofzf4ecdoiwktyoiu6yx2nwzz52kstapua"]])
        p3 = listing("Pkg other config", x="7" * 40, pubkey=B,
                     extra=[["file", "model.safetensors", "1000", W1, "weights"], ["file", "config.json", "11", "4" * 64, "config"]])
        p4 = listing("Unrelated", x="8" * 40, extra=[["file", "w.bin", "1000", W2, "weights"]])
        self.start([p1, p2, p3, p4])
        d = self.api("/api/listing/" + p1["id"])
        rel = {r["title"]: r["relation"] for r in d["related"]}
        self.assertEqual(rel, {"Pkg ipfs": "matching declared package", "Pkg other config": "related package"})
        self.assertEqual(d["equivalence"], [])
        _, _, body = self.get("/listing/" + p1["id"])
        self.assertIn("No package equivalence claims", body)
        self.assertIn("Related is not interchangeable", body)
        # now an equivalence claim by an untrusted signer, then by a trusted one
        eq = label("package_equivalence", [p1["id"], p2["id"]], pubkey=VER)
        self.server.shutdown()
        self.server.server_close()
        self.server = None
        self.port += 0
        self.start([p1, p2, p3, p4, eq])
        d = self.api("/api/listing/" + p1["id"])
        self.assertEqual(len(d["equivalence"]), 1)
        self.assertFalse(d["equivalence"][0]["verifier_trusted_by_operator"])
        _, _, body = self.get("/listing/" + p1["id"])
        self.assertIn("claims this listing and", body)
        self.assertIn("not on this node&#x27;s trusted verifier list", body)
        self.assertIn(VER[:12], body)
        _, _, body3 = self.get("/listing/" + p3["id"])
        self.assertIn("No package equivalence claims", body3)

    def test_trusted_verifier(self):
        p1 = listing("One")
        p2 = listing("Two", x="2" * 40)
        eq = label("package_equivalence", [p1["id"], p2["id"]], pubkey=VER)
        self.start([p1, p2, eq], trusted_verifiers=VER)
        d = self.api("/api/listing/" + p2["id"])
        self.assertTrue(d["equivalence"][0]["verifier_trusted_by_operator"])
        _, _, body = self.get("/listing/" + p2["id"])
        self.assertIn("Verified by trusted signer", body)

    def test_security_warning_prominent(self):
        a = listing("Risky")
        warn = label("security_warning", [a["id"]], content="pickle payload in model.bin")
        rej = label("origin_match", [a["id"]], result="rejected", pubkey=VER)
        self.start([a, warn, rej])
        _, _, body = self.get("/listing/" + a["id"])
        self.assertIn('role="alert"><strong>Security warning (1).', body)
        self.assertIn("pickle payload in model.bin", body)
        self.assertIn("not a finding by this node", body)
        self.assertLess(body.index("Security warning (1)"), body.index('<h2 id="downloads">'))
        _, _, results = self.get("/search")
        self.assertIn('<span class="mark">warning</span>', results)
        self.assertEqual(direct_links(results), [])  # a warned option is never one click away
        (label_, panel), = menus(results)
        self.assertEqual(label_, "Magnet \u25be")
        self.assertLess(panel.index("pickle payload"), panel.index('href="magnet:'))
        self.assertLess(panel.index('class="menuwarn"'), panel.index("<a "))
        self.assertNotIn('class="alert', results)
        d = self.api("/api/listing/" + a["id"])
        self.assertEqual(sorted(l["claim"] for l in d["labels"]), ["origin_match", "security_warning"])

    def test_detail_fields_and_locators(self):
        a = listing("Hybrid", size="1500000000", extra=[
            ["i", "btmh:1220" + "2" * 64], ["file", "m.gguf", "1500000000", W1, "weights"], ["quantization", "Q4_K_M"],
            ["download", "https://dl.example.invalid/m.gguf"]])
        self.start([a])
        _, _, body = self.get("/listing/" + a["id"])
        self.assertIn("1.5 GB", body)
        # the signed magnet link unchanged, plus a display name (dn) added for the BitTorrent app
        self.assertIn('href="magnet:?xt=urn:btih:' + "1" * 40 + "&amp;xt=urn:btmh:1220" + "2" * 64 + '&amp;dn=Hybrid"', body)
        self.assertIn("BitTorrent v1 + BitTorrent v2 magnet", body)
        self.assertLess(body.index('<h2 id="downloads">'), body.index('<table class="facts">'))
        _, _, search = self.get("/search?q=Hybrid")
        # one plain option per method: the row links straight to it (canonical magnet with a display name)
        self.assertEqual(direct_links(search), ["magnet:?xt=urn:btih:" + "1" * 40 + "&amp;xt=urn:btmh:1220" + "2" * 64 +
                                                "&amp;dn=Hybrid", "https://dl.example.invalid/m.gguf"])
        self.assertIn('href="/model/id/%s"' % a["id"], search)  # the name still opens the model page
        # a magnet link is never called a torrent file (the Get filter below the search bar names every method)
        self.assertNotIn(">Torrent", search[search.index('<main'):])
        model = self.get("/model/id/" + a["id"])[2]
        self.assertIn('title="BitTorrent v1 + BitTorrent v2 magnet link: opens your BitTorrent app">Magnet<span class="visually-hidden">'
                      ' for Hybrid</span></a>', model)
        self.assertIn('title="Direct HTTPS download from the website named in the listing">Direct<span class="visually-hidden"> for Hybrid</span></a>', model)
        self.assertIn('<a href="https://example.invalid/" rel="nofollow noopener noreferrer">https://example.invalid/</a>', body)
        self.assertIn('rel="nofollow noopener noreferrer">https://dl.example.invalid/m.gguf</a>', body)
        self.assertIn("Partial or unconfirmed file list", body)
        self.assertIn(W1, body)
        self.assertIn("npub1", body)
        self.assertIn('data-copy="magnet:?xt=urn:btih:', body)
        self.assertNotIn("tr=", body)  # no trackers added

    def test_ipfs_package_download_and_search_label(self):
        cid = "bafybeic742i3t7thpgfpr2aej7ln2ga64dapc62tbhl665rg66npdjzjty"
        a = listing("IPFS package", kind=7864, extra=[["i", "ipfs:" + cid]])
        self.start([a])
        _, _, body = self.get("/listing/" + a["id"])
        self.assertIn('href="ipfs://' + cid + '"', body)
        self.assertIn('data-copy="' + cid + '"', body)
        self.assertLess(body.index('<h2 id="downloads">'), body.index('<table class="facts">'))
        _, _, search = self.get("/search?q=IPFS")
        # one option: straight to the first configured gateway, the other ways one click away in a small menu
        gw = self.cfg["gateways"][0]["template"].replace("{cid}", cid).replace("{path}", "")
        self.assertEqual(direct_links(search), [gw])
        (_, panel), = menus(search)
        self.assertIn('href="ipfs://%s"' % cid, panel)
        self.assertIn('href="/model/id/%s#get-ipfs">All details' % a["id"], panel)

    def test_torrent_file_label_only_for_torrent_urls(self):
        a = listing("Two links", kind=7864, extra=[["download", "https://dl.example.invalid/pkg.torrent"],
                                                   ["download", "https://dl.example.invalid/pkg.tar"]])
        b = listing("Magnet only", x="7" * 40)
        self.start([a, b])
        _, _, search = self.get("/search")
        self.assertIn('href="https://dl.example.invalid/pkg.torrent" rel="nofollow noopener noreferrer" title="Downloads a .torrent '
                      'file from dl.example.invalid; open it in your BitTorrent app, 1.0 KB">Torrent file 1.0 KB<', search)
        self.assertIn('href="https://dl.example.invalid/pkg.tar" rel="nofollow noopener noreferrer" title="Direct HTTPS download '
                      'from dl.example.invalid, the website named in the listing, 1.0 KB">Direct 1.0 KB<', search)
        self.assertEqual(search[search.index('<main'):].count(">Torrent file 1.0 KB<"), 1)
        self.assertIn('href="magnet:?xt=urn:btih:%s&amp;dn=Magnet%%20only" title="Magnet link: opens your BitTorrent app, 1.0 KB">Magnet 1.0 KB<'
                      % ("7" * 40), search)
        model = self.get("/model/id/" + a["id"])[2]
        self.assertIn('href="https://dl.example.invalid/pkg.torrent" rel="nofollow noopener noreferrer" title="Download a .torrent file, '
                      'then open it in your BitTorrent app">Torrent file<span class="visually-hidden"> for Two links</span></a>', model)
        self.assertIn('href="https://dl.example.invalid/pkg.tar" rel="nofollow noopener noreferrer" title="Direct HTTPS download from '
                      'the website named in the listing">Direct<span class="visually-hidden"> for Two links</span></a>', model)
        self.assertNotIn(".torrent", section_of(model, "get-magnet") if 'id="get-magnet"' in model else "")

    def test_author_note_is_neutral_and_third_party_warning_is_not(self):
        a = listing("Pickled", x="7" * 40)
        own = label("security_warning", [a["id"]], pubkey=A, content="Package declares pickle-capable files")
        self.start([a, own])
        _, _, body = self.get("/listing/" + a["id"])
        self.assertIn('<p class="note">Note from the signer: <span class="pre"><bdi>Package declares pickle-capable files', body)
        self.assertNotIn('role="alert"', body)
        _, _, results = self.get("/search")
        self.assertNotIn('class="mark"', results)
        self.assertEqual(direct_links(results), [])  # any security claim, even the signer's own note, needs a menu
        (_, panel), = menus(results)
        self.assertNotIn('class="menuwarn"', panel)  # a routine note is not a third-party warning
        self.assertLess(panel.index("Note from the signer"), panel.index('href="magnet:'))

    def test_npub(self):
        self.assertEqual(W.npub("79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"),
                         "npub10xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqpkge6d")


class SearchFeatures(Base):
    port = 18583

    def corpus(self):
        evs = []
        for i in range(25):
            # "recent" orders by the upstream publication date, never by created_at (the signing time)
            evs.append(listing("Llama variant %02d" % i, created_at=T0 - i, x="%040x" % (i + 1),
                               fmt="gguf" if i % 2 else "safetensors", license="MIT" if i % 3 == 0 else "Apache-2.0",
                               extra=([["quantization", "Q8_0"]] if i % 5 == 0 else []) +
                               [["published", str(T0 - 86400 * 30 + i)]]))
        evs.append(listing("Mistral ipfs", kind=7864, publisher="Other Lab",
                           extra=[["i", "ipfs:bafybeidmhdaoh23qj4qswhxvofzf4ecdoiwktyoiu6yx2nwzz52kstapua"],
                                  ["file", "w.safetensors", "1000", W2, "weights"]]))
        evs.append(listing("Https only", kind=7864, extra=[["download", "https://example.invalid/x.tar"]]))
        evs.append(listing("V2 only", kind=7864, extra=[["i", "btmh:1220" + "9" * 64]]))
        return evs

    def test_filters_pagination_and_hex_lookup(self):
        evs = self.corpus()
        self.start(evs)
        self.assertEqual(self.api("/api/search?q=llama")["total"], 25)
        self.assertEqual(self.api("/api/search?q=llama&format=gguf")["total"], 12)
        self.assertEqual(self.api("/api/search?license=MIT")["total"], 9)
        self.assertEqual(self.api("/api/search?quantization=Q8_0")["total"], 5)
        self.assertEqual([r["title"] for r in self.api("/api/search?mech=ipfs")["results"]], ["Mistral ipfs"])
        self.assertEqual([r["title"] for r in self.api("/api/search?mech=https")["results"]], ["Https only"])
        self.assertEqual([r["title"] for r in self.api("/api/search?mech=v2")["results"]], ["V2 only"])
        self.assertEqual(self.api("/api/search?mech=v1")["total"], 25)
        self.assertEqual(self.api("/api/search?mech=ipfs&mech=https")["total"], 2)
        self.assertEqual(self.api("/api/search?q=other+lab")["results"][0]["title"], "Mistral ipfs")
        self.assertEqual(self.api("/api/search?q=sha256:" + W2)["results"][0]["title"], "Mistral ipfs")
        self.assertEqual(self.api("/api/search?q=" + "%040x" % 3)["results"][0]["title"], "Llama variant 02")
        self.assertEqual(self.api("/api/search?q=" + evs[4]["id"])["results"][0]["title"], "Llama variant 04")
        self.assertEqual(self.api("/api/search?q=btmh:1220" + "9" * 64)["results"][0]["title"], "V2 only")
        self.assertEqual(self.api("/api/search?author=" + B)["total"], 0)
        p1 = self.api("/api/search?q=llama&sort=recent")
        p3 = self.api("/api/search?q=llama&sort=recent&page=3")
        self.assertEqual(len(p1["results"]), 10)
        self.assertEqual(len(p3["results"]), 5)
        self.assertEqual(p1["results"][0]["title"], "Llama variant 24")
        _, _, body = self.get("/search?q=llama&sort=recent")
        self.assertIn("Page 1 of 3", body)
        self.assertIn('href="/search?q=llama&amp;sort=recent&amp;page=2"', body)
        _, _, body = self.get("/browse?page=2")
        self.assertIn("Page 2 of 3", body)
        self.assertIn("<h2>Format</h2>", body)
        self.assertEqual(self.get("/search?page=99999")[0], 200)
        self.assertEqual(self.get("/search?page=abc")[0], 200)

    def test_without_js_forms_work(self):
        self.start(self.corpus())
        _, _, body = self.get("/search?q=llama")
        self.assertIn('<form class="filters" action="/search" method="get">', body)
        self.assertIn('<label for="q"', body)
        self.assertIn('<button type="submit">Apply</button>', body)
        _, _, body = self.get("/listing/" + self.events[0]["id"])
        self.assertIn('<code class="copytext">magnet:?', body)  # copyable without JS
        self.assertIn('class="copy" data-copy=', body)
        self.assertIn(" hidden>Copy</button>", body)  # buttons only appear with JS


class HttpBehaviour(Base):
    port = 18584

    def test_headers_methods_and_errors(self):
        self.start([listing("One")])
        st, hdr, body = self.get("/")
        self.assertEqual(st, 200)
        self.assertIn("default-src 'none'", hdr["Content-Security-Policy"])
        self.assertNotIn("unsafe-inline", hdr["Content-Security-Policy"])
        self.assertEqual(hdr["X-Content-Type-Options"], "nosniff")
        self.assertEqual(hdr["Referrer-Policy"], "no-referrer")
        self.assertNotIn("Python", hdr.get("Server", ""))
        self.assertNotIn("style=", body)
        self.assertNotIn("onclick", body)
        st, hdr, body = self.get("/", method="HEAD")
        self.assertEqual((st, body), (200, ""))
        for m in ("POST", "PUT", "DELETE", "OPTIONS", "PATCH"):
            st, hdr, _ = self.get("/search", method=m)
            self.assertEqual(st, 405, m)
            self.assertEqual(hdr["Allow"], "GET, HEAD")
        self.assertEqual(self.get("/listing/xyz")[0], 404)
        self.assertEqual(self.get("/listing/" + "0" * 64)[0], 404)
        self.assertEqual(self.get("/api/listing/" + "0" * 64)[0], 404)
        self.assertEqual(self.get("/" + "a" * 3000)[0], 414)
        self.assertEqual(self.get("/search?" + "&".join("a%d=1" % i for i in range(60)))[0], 400)
        self.assertEqual(self.get("/static/../omi_web.py")[0], 404)
        self.assertEqual(self.get("/static/style.css")[1]["Content-Type"], "text/css; charset=utf-8")

    def test_snapshot_serving_is_confined(self):
        snaps = os.path.join(self.home, "snapshots")
        name = "omi-snapshot-20261211T000000Z"
        with open(os.path.join(snaps, name + ".jsonl.gz"), "wb") as fh:
            fh.write(b"\x1f\x8bfake")
        with open(os.path.join(snaps, name + ".manifest.json"), "w") as fh:
            json.dump({"format": "omi-snapshot-0.2", "profile": "omi-v0.2", "events": 3, "bytes": 99, "sha256": "e" * 64,
                       "file": name + ".jsonl", "created_at": T0, "compressed": {"file": name + ".jsonl.gz", "encoding": "gzip"}}, fh)
        with open(os.path.join(self.home, "secret.txt"), "w") as fh:
            fh.write("secret")
        os.symlink(os.path.join(self.home, "secret.txt"), os.path.join(snaps, "omi-snapshot-20261212T000000Z.jsonl"))
        self.start([listing("One")])
        st, _, body = self.get("/snapshot")
        self.assertIn(name + ".jsonl.gz", body)
        self.assertIn("e" * 64, body)
        self.assertIn("gunzip -c", body)
        self.assertIn("omi import", body)
        st, hdr, _ = self.get("/snapshot/files/%s.manifest.json" % name)
        self.assertEqual(st, 200)
        self.assertIn("attachment", hdr["Content-Disposition"])
        req = urllib.request.urlopen("http://127.0.0.1:%d/snapshot/files/%s.jsonl.gz" % (self.port, name))
        self.assertEqual(req.read(), b"\x1f\x8bfake")
        for bad in ("../secret.txt", "..%2fsecret.txt", "%2e%2e/omi.conf", "omi-snapshot-20261212T000000Z.jsonl",
                    "/etc/passwd", "omi-snapshot-x.jsonl", "omi.conf"):
            self.assertEqual(self.get("/snapshot/files/" + bad)[0], 404, bad)

    def test_snapshot_absent(self):
        self.start([listing("One")])
        st, _, body = self.get("/snapshot")
        self.assertEqual(st, 200)
        self.assertIn("has not published a copy of its index", body)

    def test_about_without_relay(self):
        with open(os.path.join(self.home, "peers.txt"), "w") as fh:
            fh.write("# c\nwss://peer-one.example.invalid\nwss://peer-two.example.invalid\n")
        self.start([listing("One")], relay_url="wss://node.example.invalid")
        _, _, body = self.get("/about")
        self.assertIn("wss://node.example.invalid", body)
        self.assertIn("local relay not reachable", body)
        self.assertIn("<td>2</td>", body)
        self.assertNotIn("peer-one", body)
        self.assertIn('<a href="/run">Run a node</a>', body)
        self.assertNotIn("peer-one", self.get("/api/about")[2])

    def test_about_shows_peers_when_configured(self):
        with open(os.path.join(self.home, "peers.txt"), "w") as fh:
            fh.write("wss://peer-one.example.invalid\n")
        self.start([listing("One")], show_peers="true")
        self.assertIn("peer-one", self.get("/about")[2])

    def test_index_missing_returns_503(self):
        self.start([listing("One")])
        self.proj.db.close()
        self.proj.db = None
        self.proj._delete_files()
        st, _, body = self.get("/search")
        self.assertEqual(st, 503)
        self.assertEqual(self.get("/api/search")[0], 503)
        self.proj.refresh()
        self.assertEqual(self.api("/api/search")["total"], 1)


class Branding(Base):
    port = 18585
    brand = os.path.join(HERE, "..", "web", "brands", "piraitebay.conf")

    def test_brand_applies(self):
        self.start([listing("One")])
        _, _, body = self.get("/")
        self.assertIn("<title>Search - The pirAItebay</title>", body)
        self.assertIn('class="theme-pirate"', body)
        self.assertIn('An independent search engine powered by <a href="https://openmodelindex.org/"', body)
        self.assertIn('<a class="brand" href="/"><img class="wordmark" src="/static/piraitebay-wordmark.svg" alt="The pirAItebay"', body)
        status, headers, svg = self.get("/static/piraitebay-wordmark.svg")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/svg+xml")
        self.assertIn('<svg xmlns="http://www.w3.org/2000/svg"', svg)
        self.assertIn('fill="#fff"', svg)

    def test_default_brand_is_neutral(self):
        self.brand = None
        self.start([listing("One")])
        _, _, body = self.get("/")
        self.assertIn("Open Model Index node", body)
        self.assertNotIn("pirAItebay", body)
        self.assertNotIn("piraitebay-wordmark.svg", body)
        self.assertIn('class="theme-plain"', body)

    def test_brand_values_escaped_and_theme_checked(self):
        path = os.path.join(self.tmp, "b.conf")
        with open(path, "w") as fh:
            fh.write("[web]\ntitle = <b>Bad</b>\ntheme = x\" onload=\"y\nrelay_url = javascript:alert(1)\n")
        self.brand = path
        self.start([listing("One")])
        _, _, body = self.get("/about")
        self.assertIn("&lt;b&gt;Bad&lt;/b&gt;", body)
        self.assertIn('class="theme-plain"', body)
        self.assertNotIn("javascript:", body)


class TakePart(Base):
    port = 18586

    def tearDown(self):
        for k in list(os.environ):
            if k.startswith("OMI_WEB_"):
                del os.environ[k]
        super().tearDown()

    def test_links_on_every_page(self):
        self.start([listing("One")])
        for path in ("/", "/browse", "/about", "/snapshot", "/run", "/connect"):
            st, _, body = self.get(path)
            self.assertEqual(st, 200, path)
            for text in ('href="/browse"', 'href="/snapshot"', 'href="/connect"', 'href="/about"', 'href="/run"',
                         "Source code", '<a href="https://openmodelindex.org/" rel="noopener noreferrer">Open Model Index</a>'):
                self.assertIn(text, body, path)
            self.assertNotIn('href="/support"', body, path)  # donations are off

    def test_powered_by_link_is_always_shown_and_escaped(self):
        self.start([listing("One")], tagline="<i>My</i> index", docs_url="https://docs.example.org/")
        _, _, body = self.get("/")
        self.assertIn('&lt;i&gt;My&lt;/i&gt; index. Powered by <a href="https://docs.example.org/"', body)
        self.assertNotIn("<i>My</i>", body)

    def test_footer_omi_placeholder_and_empty_relay_sections(self):
        self.start([listing("One")], footer="<b>x</b> is an {omi} node")
        _, _, body = self.get("/")
        self.assertIn('&lt;b&gt;x&lt;/b&gt; is an <a href="https://openmodelindex.org/" rel="noopener noreferrer">Open Model Index</a> node', body)
        _, _, run = self.get("/run")
        self.assertNotIn("Start from this node", run)
        _, _, con = self.get("/connect")
        self.assertNotIn("Relay address", con)
        self.assertNotIn("relay_url", con)

    def test_about_links_why_open_weights(self):
        self.start([listing("One")])
        self.assertIn('href="https://openmodelindex.org/why-open-weights.html"', self.get("/about")[2])

    def test_run_page_links_to_the_guide_instead_of_repeating_it(self):
        self.start([listing("One")], guide_url="https://guide.example.org/run")
        _, _, run = self.get("/run")
        self.assertIn('href="https://guide.example.org/run"', run)
        self.assertNotIn("docker compose", run)
        self.assertNotIn("hostinger", run.lower())
        self.assertNotIn("donation", run)

    def test_support_without_donations_points_to_run(self):
        self.start([listing("One")])
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/support")
        resp = conn.getresponse()
        self.assertEqual((resp.status, resp.getheader("Location")), (302, "/run"))
        conn.close()
        _, _, body = self.get("/support")
        self.assertIn("<h1>Run a node</h1>", body)

    def test_donations_off_by_default_and_never_preset(self):
        self.start([listing("One")])
        _, _, body = self.get("/support")
        self.assertNotIn("Donate to this node", body)
        self.assertNotIn("<svg", body)
        for name in os.listdir(os.path.join(ROOT, "web", "brands")):
            with open(os.path.join(ROOT, "web", "brands", name)) as fh:
                text = fh.read()
            self.assertNotRegex(text, r"(?m)^\s*donate_(addresses|enabled)\s*=\s*\S", name)

    def test_enabled_without_valid_addresses_shows_none(self):
        self.start([listing("One")], donate_enabled="true", donate_addresses="Bitcoin | Bitcoin | bc1qnotreal")
        _, _, body = self.get("/support")
        self.assertNotIn("Donate to this node", body)

    def test_donations_validated_escaped_with_network_and_qr(self):
        btc = "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"
        evm = "0x52908400098527886E0F7030069857D2E4169EE7"
        self.start([listing("One")], donate_enabled="true",
                   donate_addresses="Bitcoin | Bitcoin | %s\nUSDC | Base | %s\n<script> | x | y\n"
                                    "Monero | Monero | \"><img src=x>\nOld style: %s" % (btc, evm, btc),
                   donate_text="<b>thanks</b>")
        st, _, body = self.get("/support")
        self.assertEqual(st, 200)
        self.assertIn(btc, body)
        self.assertIn("USDC <span class=\"network\">on Base</span>", body)
        self.assertIn("Send only USDC on the Base network", body)
        self.assertEqual(body.count("<svg class=\"qr\""), 2)
        self.assertNotIn("<script>", body)
        self.assertNotIn("<img", body)
        self.assertIn("&lt;b&gt;thanks&lt;/b&gt;", body)
        self.assertLess(body.index("run a node of your own"), body.index("Donate to this node"))
        self.assertLess(body.index('href="https://openmodelindex.org/run-a-node.html"'), body.index("Donate to this node"))
        self.assertIn('href="/support">Support this node</a>', body)
        _, _, run = self.get("/run")
        self.assertLess(run.index("most useful way to help"), run.index('href="/support"'))


    def test_environment_configuration(self):
        os.environ["OMI_WEB_RELAY_URL"] = "wss://node.example.org"
        os.environ["OMI_WEB_SOURCE_URL"] = "javascript:alert(1)"
        os.environ["OMI_WEB_PORT"] = "1"  # listen settings are not taken from OMI_WEB_*
        self.start([listing("One")])
        self.assertEqual(self.cfg["port"], str(self.port))
        _, _, body = self.get("/connect")
        self.assertIn("omi peer add wss://node.example.org", body)
        self.assertNotIn("javascript:", body)

    def test_api_snapshot(self):
        self.start([listing("One")])
        st, _, body = self.get("/api/snapshot")
        self.assertEqual(st, 404)
        self.assertIn("not published", body)

    def test_brand_by_name(self):
        os.environ["OMI_WEB_BRAND"] = "piraitebay"
        self.start([listing("One")])
        _, _, body = self.get("/")
        self.assertIn("pirAItebay", body)

    def test_unknown_brand_name_refused(self):
        os.environ["OMI_WEB_BRAND"] = "../../etc"
        with self.assertRaises(SystemExit):
            W.load_config(self.home)


class Donations(unittest.TestCase):
    def parse(self, text):
        warnings = []
        return W.parse_donations({"donate_addresses": text}, warnings.append), warnings

    def test_known_good_addresses(self):
        good = ["Bitcoin | Bitcoin | bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4",
                "Bitcoin | Bitcoin | bc1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vqzk5jj0",
                "Bitcoin | Bitcoin | 1BvBMSEYstWetqTFn5Au4m4GFg7xJaNVN2",
                "Bitcoin | Bitcoin | 3J98t1WpEZ73CNmQviecrnyiWrnqRhWNLy",
                "ETH | Ethereum | 0x52908400098527886E0F7030069857D2E4169EE7",
                "XMR | Monero | 4AdUndXHHZ6cfufTMvppY6JwXNouMBzSkbLYfpAV5Usx3skxNgYeYTRj5UzqtReoS44qo9mtmXCqY45DJ852K5Jv2684Rge",
                "SOL | Solana | 11111111111111111111111111111111"]
        out, warnings = self.parse("; ".join(good))
        self.assertEqual(len(out), len(good), warnings)
        self.assertEqual(warnings, [])

    def test_typos_and_old_format_rejected(self):
        bad = ["Bitcoin | Bitcoin | bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t5",   # checksum
               "Bitcoin | Bitcoin | 1BvBMSEYstWetqTFn5Au4m4GFg7xJaNVN3",           # checksum
               "ETH | Ethereum | 0x52908400098527886E0F7030069857D2E4169EE",       # length
               "Bitcoin: bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4",              # no network
               "Coin | Some Chain | has space"]
        out, warnings = self.parse("\n".join(bad))
        self.assertEqual(out, [])
        self.assertEqual(len(warnings), len(bad))

    def test_unknown_network_gets_generic_check(self):
        out, _ = self.parse("TOKEN | Example Chain | exampleaddress123456")
        self.assertEqual(out, [{"asset": "TOKEN", "network": "Example Chain", "address": "exampleaddress123456"}])


class ProjectionRefresh(Base):
    port = 18586

    def test_incremental_removal_deny_and_rebuild(self):
        a = listing("First", created_at=int(time.time()) - 10)
        self.start([a], reconcile_seconds=3600)
        self.assertEqual(self.api("/api/search")["total"], 1)
        # same-second event and an old-timestamp event (as from sync)
        b = listing("Second same second", created_at=a["created_at"], x="2" * 40)
        c = listing("Historical", created_at=1400000000, x="3" * 40)
        self.write([a, b, c])
        what = self.proj.refresh()
        self.assertIn("count differs", what)  # the historical one is found by the count check
        self.assertEqual(self.api("/api/search")["total"], 3)
        self.assertIn("incremental (+0)", self.proj.refresh())
        # removal from the store
        self.write([a, c])
        self.assertIn("count differs", self.proj.refresh())
        self.assertEqual(sorted(r["title"] for r in self.api("/api/search")["results"]), ["First", "Historical"])
        # operator deny list hides an event still present in the store
        with open(os.path.join(self.home, "deny-ids.txt"), "a") as fh:
            fh.write(c["id"] + "  # removed\n")
        self.assertTrue(self.proj.refresh().startswith("full"))
        self.assertEqual([r["title"] for r in self.api("/api/search")["results"]], ["First"])
        self.assertIn("incremental (+0)", self.proj.refresh())
        # deny entry removed again: event comes back
        with open(os.path.join(self.home, "deny-ids.txt"), "w") as fh:
            fh.write("# none\n")
        self.proj.refresh()
        self.assertEqual(self.api("/api/search")["total"], 2)
        # projection deleted while running: rebuilt on next refresh
        self.proj._delete_files()
        self.proj.refresh()
        self.assertEqual(self.api("/api/search")["total"], 2)

    def test_label_arriving_before_target(self):
        a = listing("Later listing", created_at=int(time.time()) - 5)
        w = label("withdrawn", [a["id"]], pubkey=A, created_at=int(time.time()) - 5)
        self.start([w])
        self.assertEqual(self.api("/api/search")["total"], 0)
        self.write([w, a])
        self.proj.refresh()
        d = self.api("/api/search?show=all")
        self.assertTrue(d["results"][0]["withdrawn"])


if __name__ == "__main__":
    unittest.main()
