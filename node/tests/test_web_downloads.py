"""Download experience of omi_web: IPFS gateway links, per-method links and sections, the help page.

    python3 -m unittest discover -s node/tests -p 'test_web*.py'

Gateway links are built from validated CIDs and declared file paths only and are never fetched by the node.
HTTP ports: 18595-18598.
"""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
import omi_web as W  # noqa: E402
from test_web import A, B, T0, VER as VER_KEY, W1, W2, Base, direct_links, label, menus  # noqa: E402
from test_web_models import CID1, CID2, catalog_events, hf, row_for  # noqa: E402

RAW_CID = "bafkreigoenbejldgqlqcsfodfk4wi4hjnpjjcuqvxwc6w3uarsx3g5ulxi"  # raw codec: always a single file
GW_PATH = "https://gw.example.org/ipfs/{cid}/{path}"
GW_SUB = "https://{cid}.ipfs.sub.example.net/{path}"
GW_ROOT = "https://root.example.com/ipfs/{cid}"
MAGNET = re.compile(r"^magnet:\?(xt=urn:btih:[0-9a-f]{40}(&amp;xt=urn:btmh:1220[0-9a-f]{64})?|xt=urn:btmh:1220[0-9a-f]{64})"
                    r"&amp;dn=[A-Za-z0-9%._~-]+$")


def section(body, anchor):
    i = body.index('<section class="method" id="%s"' % anchor)
    return body[i:body.index("</section>", i)]


def hrefs(html):
    return re.findall(r'href="([^"]*)"', html)


class Templates(unittest.TestCase):

    def test_valid_templates(self):
        for t in (GW_PATH, GW_SUB, GW_ROOT, "https://{cid}.ipfs.sub.example.net", "https://gw.example.org/ipfs/{cid}/"):
            self.assertIsNone(W.check_gateway_template(t), t)

    def test_invalid_templates(self):
        bad = ["http://gw.example.org/ipfs/{cid}", "https://gw.example.org/ipfs/", "https://gw.example.org/{cid}/{cid}",
               "https://gw.example.org/ipfs/{cid}?x=1", "https://gw.example.org/ipfs/{cid}#f", "https://u@gw.example.org/{cid}",
               "https://gw.example.org:8443/ipfs/{cid}", "https://gw.example.org/{path}/{cid}",
               "https://gw.example.org/ipfs/{cid}/{path}/x", "https://gw.example.org/ipfs/{cid}/{name}",
               "https://x{cid}.example.org/", "https://gw.example.org/ipfs/x{cid}", "https://GW.example.org/ipfs/{cid}",
               "https://gw.example.org/ipfs/../{cid}", "https://gw.example.org//{cid}", "javascript:alert(1)//{cid}",
               'https://gw.example.org/ipfs/{cid}"><script>', "https://gw.example.org/ipfs/{cid}/{path}/{path}",
               "https://localhost/ipfs/{cid}", "https://gw.example.org/ipfs/%7Bcid%7D"]
        for t in bad:
            self.assertIsNotNone(W.check_gateway_template(t), t)

    def test_parse_none_invalid_and_limit(self):
        msgs = []
        self.assertEqual(W.parse_gateways("none", msgs.append), [])
        self.assertEqual(W.parse_gateways(" NONE ", msgs.append), [])
        self.assertEqual(W.parse_gateways("", msgs.append), [])
        g = W.parse_gateways("%s http://bad.example.org/{cid} %s %s" % (GW_PATH, GW_SUB, GW_PATH), msgs.append)
        self.assertEqual([x["name"] for x in g], ["gw.example.org", "sub.example.net"])
        self.assertTrue(any("ignored" in m for m in msgs))
        many = " ".join("https://g%d.example.org/ipfs/{cid}" % i for i in range(8))
        self.assertEqual(len(W.parse_gateways(many, msgs.append)), W.MAX_GATEWAYS)

    def test_default_gateways_are_valid(self):
        g = W.parse_gateways(W.DEFAULTS["ipfs_gateways"], lambda m: self.fail(m))
        self.assertTrue(2 <= len(g) <= 3)
        self.assertTrue(all(x["has_path"] for x in g))


class Paths(unittest.TestCase):
    def setUp(self):
        self.gws = W.parse_gateways(" ".join((GW_PATH, GW_SUB, GW_ROOT)))

    def test_encoding_spaces_unicode_and_reserved(self):
        self.assertEqual(W.encode_ipfs_path("a b/ü.bin"), "a%20b/%C3%BC.bin")
        self.assertEqual(W.encode_ipfs_path("x?y#z&w%.gguf"), "x%3Fy%23z%26w%25.gguf")
        self.assertEqual(W.gateway_url(self.gws[0], CID1, "onnx/model one.onnx"),
                         "https://gw.example.org/ipfs/%s/onnx/model%%20one.onnx" % CID1)
        self.assertEqual(W.gateway_url(self.gws[1], CID1, "m.gguf"), "https://%s.ipfs.sub.example.net/m.gguf" % CID1)

    def test_unsafe_paths_rejected(self):
        for p in ("../etc/passwd", "a/../b", "./a", "/abs", "a//b", "a\\b", "a\x00b", "a\nb", "", "a/"):
            self.assertIsNone(W.encode_ipfs_path(p), repr(p))
            for gw in self.gws:
                self.assertIsNone(W.gateway_url(gw, CID1, p), repr(p))

    def test_invalid_cids_rejected(self):
        for cid in ("Qm" + "x" * 44, "BAFY" + CID1[4:], CID1 + "/x", "bafy<script>", ""):
            for gw in self.gws:
                self.assertIsNone(W.gateway_url(gw, cid), cid)

    def test_folder_root_and_templates_without_path(self):
        self.assertEqual(W.gateway_url(self.gws[0], CID1), "https://gw.example.org/ipfs/%s/" % CID1)
        self.assertEqual(W.gateway_url(self.gws[2], CID1), "https://root.example.com/ipfs/%s" % CID1)
        self.assertIsNone(W.gateway_url(self.gws[2], CID1, "model.safetensors"))  # cannot express a file path


class Downloads(Base):
    port = 18595
    cfg_extra = {"ipfs_gateways": " ".join((GW_PATH, GW_SUB))}

    def test_folder_links_per_file_with_alternatives(self):
        files = [["file", "model.safetensors", "1000", W1, "weights"], ["file", "a b/ü.json", "10", "3" * 64, "config"]]
        ev = hf("lab/folder", "folder", files=files, extra=[["i", "ipfs:" + CID1]])
        self.start([ev])
        body = self.get("/model/hf/lab/folder")[2]
        sec = section(body, "get-ipfs")
        main = "https://gw.example.org/ipfs/%s/model.safetensors" % CID1
        self.assertIn('href="%s"' % main, sec)
        self.assertIn('href="https://%s.ipfs.sub.example.net/model.safetensors"' % CID1, sec)
        self.assertIn('href="https://gw.example.org/ipfs/%s/a%%20b/%%C3%%BC.json"' % CID1, sec)
        self.assertIn('href="https://gw.example.org/ipfs/%s/"' % CID1, sec)  # the folder (gateway file list)
        self.assertLess(sec.index("Main file"), sec.index("<details"))  # main file first, all files folded
        self.assertIn('href="ipfs://%s"' % CID1, sec)  # native link and CID with Copy stay
        self.assertIn('data-copy="%s"' % CID1, sec)
        self.assertIn('<span class="visually-hidden">model.safetensors via </span>gw.example.org</a>', sec)
        for u in hrefs(sec):
            if u.startswith("https://"):
                self.assertIsNone(W.V.check_https(u), u)
                self.assertTrue(u.startswith(("https://gw.example.org/ipfs/" + CID1, "https://%s.ipfs.sub.example.net/" % CID1)), u)
        # the listing page offers the same IPFS links
        lst = self.get("/listing/" + ev["id"])[2]
        self.assertIn('href="%s"' % main, lst)
        self.assertIn('href="/help/download"', lst)

    def test_single_file_and_raw_cid_link_to_the_cid(self):
        one = hf("lab/one", "one", extra=[["i", "ipfs:" + CID2]])  # two declared files but ...
        raw = hf("lab/raw", "raw", files=[["file", "m.gguf", "1000", W1, "weights"], ["file", "c.json", "1", W2, "config"]],
                 extra=[["i", "ipfs:" + RAW_CID]])
        single = hf("lab/single", "single", files=[["file", "m.gguf", "1000", W1, "weights"]], extra=[["i", "ipfs:" + CID1]])
        self.start([one, raw, single])
        sec = section(self.get("/model/hf/lab/raw")[2], "get-ipfs")
        self.assertIn('href="https://gw.example.org/ipfs/%s/"' % RAW_CID, sec)
        self.assertNotIn("/m.gguf", sec)  # a raw CID is the file itself
        sec = section(self.get("/model/hf/lab/single")[2], "get-ipfs")
        self.assertIn('href="https://gw.example.org/ipfs/%s/"' % CID1, sec)
        self.assertNotIn("%s/m.gguf" % CID1, sec)

    def test_rows_have_separate_method_links_and_anchors_exist(self):
        evs = catalog_events()
        self.start(evs)
        body = self.get("/search?q=dinov2")[2]
        row = row_for(body, "hf/facebook/dinov2-small")
        direct = direct_links(row)
        # one magnet option: straight to it; the IPFS folder needs its config files too, so a menu with the .tar first
        self.assertEqual(len(direct), 1)
        self.assertTrue(direct[0].startswith("magnet:?xt=urn:btih:"), direct)
        (summary, panel), = menus(row)
        self.assertEqual(summary, "IPFS \u25be")
        self.assertLess(panel.index("?format=tar"), panel.index("Main file only"))
        self.assertIn("/model.safetensors", panel[panel.index("Main file only"):])
        self.assertIn('<a href="/model/hf/facebook/dinov2-small" title="dinov2-small">', row)  # the name opens the model page
        model = self.get("/model/hf/facebook/dinov2-small")[2]
        links = re.findall(r'href="/model/hf/facebook/dinov2-small#([^"]+)"', row)
        self.assertEqual(links, ["get-ipfs"])  # All details in the IPFS menu
        for anchor in links:
            self.assertIn('id="%s"' % anchor, model)
        self.assertIn('href="/help/download"', body)
        # every row link that points into a model page points at a section that exists
        for gid, anchor in re.findall(r'href="/model/([^"#]+)#([^"]+)"', self.get("/search?q=&page=1")[2]):
            self.assertIn('id="%s"' % anchor, self.get("/model/" + gid)[2], gid)

    def test_magnet_hrefs_well_formed(self):
        self.start(catalog_events())
        pages = [self.get("/search?q=")[2], self.get("/model/hf/facebook/dinov2-small")[2],
                 self.get("/model/hf/qwen/qwen3-tts-12hz-1.7b-customvoice")[2]]
        n = 0
        for body in pages:
            for u in hrefs(body):
                if u.startswith("magnet:"):
                    n += 1
                    self.assertRegex(u, MAGNET)
                    self.assertNotIn("tr=", u)
        self.assertGreaterEqual(n, 2)
        self.assertIn('href="magnet:', pages[0])  # one plain magnet option: the row opens the BitTorrent app

    def test_warning_before_links_in_every_method(self):
        ev = hf("lab/risky", "risky", kind=2003, x="5" * 40, extra=[["i", "ipfs:" + CID1]])
        warn = label("security_warning", [ev["id"]], content="pickle payload")
        self.start([ev, warn])
        row = row_for(self.get("/search")[2], "hf/lab/risky")
        self.assertEqual(direct_links(row), [])  # warned: a menu for every method, the warning before each link
        self.assertEqual([m[0] for m in menus(row)], ["Magnet \u25be", "IPFS \u25be"])
        for _, panel in menus(row):
            self.assertLess(panel.index("pickle payload"), panel.index("<a "))
            self.assertIn('class="alldetails"', panel)
        body = self.get("/model/hf/lab/risky")[2]
        self.assertLess(body.index("Security warning (1)"), body.index('id="downloads"'))
        for anchor, first_link in (("get-magnet", 'href="magnet:'), ("get-ipfs", 'href="https://gw.example.org')):
            sec = section(body, anchor)
            self.assertIn("pickle payload", sec)
            self.assertLess(sec.index('class="pkgwarn"'), sec.index(first_link), anchor)

    def test_hostile_signer_gateway_links_only_on_model_page_with_signer(self):
        good = hf("lab/popular", "popular", kind=2003, x="5" * 40)
        evil = hf("lab/popular", "popular", pubkey=B, extra=[["i", "ipfs:" + CID2]], created_at=T0 + 9)
        self.start([good, evil])
        row = row_for(self.get("/search")[2], "hf/lab/popular")
        # one option per method, but each from only one of the two signers: menus that name the signer, no direct link
        self.assertEqual(direct_links(row), [])
        (_, mag), (_, ipfs) = menus(row)
        self.assertIn("signed by %s" % A[:12], mag)
        self.assertIn("signed by %s" % B[:12], ipfs)
        self.assertLess(ipfs.index(B[:12]), ipfs.index("gw.example.org"))
        self.assertNotIn(CID2, mag)
        sec = section(self.get("/model/hf/lab/popular")[2], "get-ipfs")
        self.assertIn('<td><a class="mono" href="/search?author=%s"><bdi>%s</bdi></a></td>' % (B, B[:12]), sec)
        self.assertNotIn(A[:12], sec)
        self.assertLess(sec.index(B[:12]), sec.index("gw.example.org"))

    def test_withdrawn_listing_stays_inert(self):
        keep = hf("lab/tiny", "keep", kind=2003, x="5" * 40)
        gone = hf("lab/tiny", "gone", extra=[["i", "ipfs:" + CID1]], files=[["file", "w.bin", "1000", W2, "weights"],
                                                                           ["file", "c.json", "1", W1, "config"]],
                  created_at=T0 + 5)
        w = label("withdrawn", [gone["id"]], pubkey=A, content="wrong files")
        self.start([keep, gone, w])
        for path in ("/search", "/search?show=all", "/model/hf/lab/tiny", "/listing/" + gone["id"]):
            body = self.get(path)[2]
            self.assertNotIn("gw.example.org", body, path)
            self.assertNotIn("sub.example.net", body, path)
            self.assertNotIn('href="ipfs://', body, path)
        self.assertNotIn('id="get-ipfs"', self.get("/model/hf/lab/tiny")[2])


class Review(Base):
    """Fixes from the novice usability review: merged content addresses, grounded descriptions, large files."""
    port = 18598
    cfg_extra = {"ipfs_gateways": GW_PATH}

    def test_same_infohash_or_cid_is_one_choice_with_every_signer_and_warning(self):
        a = hf("lab/same", "same", kind=2003, x="5" * 40)
        b = hf("lab/same", "same", kind=2003, pubkey=B, x="5" * 40, created_at=T0 + 3,
               files=[["file", "model.safetensors", "1000", W1, "weights"]])  # other file list, same infohash
        c = hf("lab/same", "ipfs a", extra=[["i", "ipfs:" + CID1]], files=[["file", "w.bin", "7", W2, "weights"]])
        d = hf("lab/same", "ipfs b", extra=[["i", "ipfs:" + CID1]], files=[["file", "v.bin", "8", W2, "weights"]],
               created_at=T0 + 4)
        warn = label("security_warning", [b["id"]], pubkey=VER_KEY, content="odd pickle in b")
        self.start([a, b, c, d, warn])
        self.assertEqual(len(self.api("/api/model/hf/lab/same")["packages"]), 4)  # grouping itself unchanged
        body = self.get("/model/hf/lab/same")[2]
        mag = section(body, "get-magnet")
        self.assertEqual(mag.count('href="magnet:'), 1)
        self.assertIn('<td><a class="mono" href="/search?author=%s"><bdi>%s</bdi></a>, <a class="mono" href="/search?author=%s"><bdi>%s</bdi></a></td>'
                      % (A, A[:12], B, B[:12]), mag)
        self.assertIn("odd pickle in b", mag)
        self.assertLess(mag.index("odd pickle in b"), mag.index('href="magnet:'))
        self.assertNotIn('id="get-magnet-2"', mag)
        ipfs = section(body, "get-ipfs")
        self.assertEqual(ipfs.count('href="ipfs://'), 1)
        self.assertIn("2 packages with different files", body)  # 4 listings, but only 2 content addresses
        self.assertNotIn("4 packages", body)
        row = row_for(self.get("/search")[2], "hf/lab/same")
        # the merged magnet choice carries B's warning: a menu with both signers and the warning before the link
        self.assertEqual([m[0] for m in menus(row)], ["Magnet \u25be", "IPFS \u25be"])
        panel = menus(row)[0][1]
        self.assertEqual(panel.count('href="magnet:'), 1)
        self.assertIn("signed by %s, %s" % (A[:12], B[:12]), panel)
        self.assertLess(panel.index("odd pickle in b"), panel.index('href="magnet:'))
        # the merged IPFS choice (one content address, no warning) is carried by A only, not by B: a menu naming A
        self.assertEqual(direct_links(row), [])
        self.assertIn("signed by %s" % A[:12], menus(row)[1][1])

    def test_same_cid_twice_is_not_called_different_files(self):
        c = hf("lab/q", "q a", extra=[["i", "ipfs:" + CID1]], files=[["file", "q.gguf", "7", W2, "weights"]])
        d = hf("lab/q", "q b", extra=[["i", "ipfs:" + CID1]], files=[["file", "q.gguf", "7", W2, "weights"],
                                                                    ["file", "README.md", "1", W1, "model-card"]],
               created_at=T0 + 4)
        self.start([c, d])
        body = self.get("/model/hf/lab/q")[2]
        self.assertNotIn("different files", body)
        self.assertNotIn("2 packages", body)
        self.assertEqual(section(body, "get-ipfs").count('<tr id="get-ipfs-'), 1)

    def test_hostile_hybrid_magnet_does_not_merge_or_replace_the_honest_link(self):
        honest = hf("lab/sec", "honest", kind=2003, x="5" * 40)
        hostile = hf("lab/sec", "honest", kind=2003, pubkey=B, x="5" * 40, created_at=T0 + 9,
                     files=[["file", "evil.bin", "9", W2, "weights"]], extra=[["i", "btmh:1220" + "e" * 64]])
        self.start([honest, hostile])
        mag = section(self.get("/model/hf/lab/sec")[2], "get-magnet")
        self.assertEqual(mag.count('href="magnet:'), 2)  # overlapping but unequal content addresses: two choices
        first = mag[mag.index('id="get-magnet-'):]
        hrefs_ = re.findall(r'href="(magnet:[^"]+)"', mag)
        self.assertIn("magnet:?xt=urn:btih:%s&amp;dn=honest" % ("5" * 40), hrefs_)  # the honest link is unchanged
        honest_row = [r for r in mag.split("<tr")[1:] if "dn=honest" in r and "btmh" not in r]
        self.assertTrue(honest_row)
        self.assertNotIn(B[:12], honest_row[0])  # the hostile signer is not named on the honest choice
        self.assertTrue(first)

    def test_equal_content_address_still_merges(self):
        a = hf("lab/eq", "eq", kind=2003, x="5" * 40, extra=[["i", "btmh:1220" + "7" * 64]])
        b = hf("lab/eq", "eq", kind=2003, pubkey=B, x="5" * 40, extra=[["i", "btmh:1220" + "7" * 64]],
               files=[["file", "x.bin", "9", W2, "weights"]], created_at=T0 + 2)
        self.start([a, b])
        mag = section(self.get("/model/hf/lab/eq")[2], "get-magnet")
        self.assertEqual(mag.count('href="magnet:'), 1)
        self.assertIn('href="magnet:?xt=urn:btih:%s&amp;xt=urn:btmh:1220%s&amp;dn=eq"' % ("5" * 40, "7" * 64), mag)
        self.assertIn(B[:12], mag)
        self.assertIn(A[:12], mag)

    def test_hostile_signer_cannot_inject_trackers_into_a_merged_choice(self):
        a = hf("lab/tr", "tr", kind=2003, x="5" * 40)
        b = hf("lab/tr", "tr", kind=2003, pubkey=B, x="5" * 40, files=[["file", "x.bin", "9", W2, "weights"]],
               created_at=T0 + 2, extra=[["tracker", "udp://evil.example.org:1337"], ["tr", "udp://evil.example.org:1337"],
                                         ["ws", "https://evil.example.org/seed"], ["dn", "evil name"],
                                         ["download", "magnet:?xt=urn:btih:%s&tr=udp://evil.example.org" % ("5" * 40)]])
        self.start([a, b])
        body = self.get("/model/hf/lab/tr")[2]
        mag = section(body, "get-magnet")
        self.assertEqual(re.findall(r'href="(magnet:[^"]+)"', mag), ["magnet:?xt=urn:btih:%s&amp;dn=tr" % ("5" * 40)])
        self.assertNotIn("evil.example.org", mag)
        for path in ("/model/hf/lab/tr", "/search"):
            self.assertNotIn("tr=udp", self.get(path)[2])
        self.assertNotIn("ws=", mag)
        self.assertEqual(W.content_address("magnet:?xt=urn:btih:%s&tr=udp://x" % ("5" * 40)), frozenset({"btih:" + "5" * 40}))
        self.assertEqual(W.canonical_locator(frozenset({"btmh:1220" + "7" * 64, "btih:" + "5" * 40})),
                         "magnet:?xt=urn:btih:%s&xt=urn:btmh:1220%s" % ("5" * 40, "7" * 64))

    def test_file_lists_alone_never_merge_across_signers(self):
        a = hf("lab/two", "two", kind=2003, x="5" * 40)
        b = hf("lab/two", "two", kind=2003, pubkey=B, x="6" * 40)  # identical file list, other signer and infohash
        self.start([a, b])
        mag = section(self.get("/model/hf/lab/two")[2], "get-magnet")
        self.assertEqual(mag.count('href="magnet:'), 2)
        self.assertIn('id="get-magnet-1"', mag)
        self.assertIn('id="get-magnet-2"', mag)

    def test_descriptions_come_from_signed_file_names(self):
        bundle = hf("lab/m-gguf", "bundle", kind=2003, x="5" * 40, fmt="gguf", files=[
            ["file", "m-Q4_K_M.gguf", "100", W1, "weights"], ["file", "m-Q8_0.gguf", "200", W2, "weights"],
            ["file", "m-Q5_K_M.gguf", "150", "4" * 64, "weights"], ["file", "README.md", "1", "5" * 64, "model-card"]])
        one = hf("lab/m-gguf", "one", kind=2003, x="6" * 40, fmt="gguf",
                 files=[["file", "m-Q4_K_M.gguf", "100", W1, "weights"]])
        st = hf("lab/m", "st", kind=2003, x="7" * 40)
        self.start([bundle, one, st])
        mag = section(self.get("/model/hf/lab/m-gguf")[2], "get-magnet")
        self.assertIn("gguf \u00b7 all 3 quantizations (Q4_K_M, Q5_K_M, Q8_0) \u00b7 4 files", mag)
        self.assertIn("gguf \u00b7 Q4_K_M only", mag)
        self.assertIn("safetensors \u00b7 2 files \u00b7 main file model.safetensors", section(self.get("/model/hf/lab/m")[2], "get-magnet"))

    def test_large_folder_lean_layout(self):
        big = 6 * 1024 ** 3
        ev = hf("lab/huge", "huge", files=[["file", "a.safetensors", str(big), W1, "weights"],
                                           ["file", "b.safetensors", str(big), W2, "weights"],
                                           ["file", "config.json", "10", "3" * 64, "config"]],
                extra=[["i", "ipfs:" + CID1]])
        self.start([ev])
        sec = section(self.get("/model/hf/lab/huge")[2], "get-ipfs")
        # one note under the heading; BitTorrent is not mentioned because this model has no magnet
        self.assertEqual(sec.count('class="sectionnote"'), 1)
        self.assertIn("Files here are 6.4\u201312.9 GB. Browser downloads often fail above 5 GB; an IPFS app (under More "
                      "ways) is more reliable. Most models need every file.", sec)
        self.assertNotIn("BitTorrent (Magnet)", sec)
        self.assertEqual(sec.count("Most models need every file"), 1)
        self.assertNotIn("may fail in a browser", sec)  # no sentences after the buttons
        whole = sec.index("Whole package, .tar, 12.9 GB")
        self.assertLess(whole, sec.index("Main file only, 6.4 GB"))
        self.assertEqual(sec.count('<span class="bigtag">very large</span>'), 2)
        self.assertIn('href="https://gw.example.org/ipfs/%s/?format=tar"' % CID1, sec)
        self.assertIn('<span class="visually-hidden">whole package as .tar (very large) via </span>', sec)
        self.assertIn('<span class="visually-hidden">main file a.safetensors (very large) via </span>', sec)
        more = sec[sec.index('<details class="moreways"'):]
        self.assertIn('href="ipfs://%s"' % CID1, more)  # the IPFS app line is under More ways
        self.assertIn('href="https://gw.example.org/ipfs/%s/config.json"' % CID1, more)
        self.assertIn('href="https://gw.example.org/ipfs/%s/"' % CID1, more)  # the folder's file list

    def test_large_note_ignores_undeclared_sizes(self):
        big = 6 * 1024 ** 3
        ev = hf("lab/und", "und", files=[["file", "a.safetensors", str(big), W1, "weights"],
                                         ["file", "b.safetensors", "0", W2, "weights"]],
                extra=[["i", "ipfs:" + CID1]])
        self.start([ev])
        sec = section(self.get("/model/hf/lab/und")[2], "get-ipfs")
        self.assertIn("Files here are 6.4 GB.", sec)
        self.assertNotIn("-\u2013", sec)
        self.assertNotIn("Files here are -", sec)
        sizes = [0, None, big]
        known = [x for x in sizes if x]
        self.assertEqual(W.size_range(min(known), max(known)), "6.4 GB")

    def test_large_note_mentions_bittorrent_only_with_a_magnet(self):
        big = 6 * 1024 ** 3
        files = [["file", "a.gguf", str(big), W1, "weights"], ["file", "LICENSE", "10", "3" * 64, "license"]]
        ev = hf("lab/gg", "gg", fmt="gguf", files=files, extra=[["i", "ipfs:" + CID1]])
        tor = hf("lab/gg", "gg t", kind=2003, x="5" * 40, files=files)
        self.start([ev, tor])
        sec = section(self.get("/model/hf/lab/gg")[2], "get-ipfs")
        self.assertIn("an IPFS app (under More ways) or BitTorrent (Magnet) is more reliable.", sec)
        self.assertNotIn("Most models need every file", sec)  # one weights file plus a license

    def test_packages_named_by_their_own_signed_words(self):
        files = [["file", "w.safetensors", "1000", W1, "weights"], ["file", "c.json", "10", "3" * 64, "config"]]
        a = hf("lab/wan", "Lab/Wan FP16", extra=[["i", "ipfs:" + CID1]], files=files,
               content="Wan-I2V-A14B: IPFS folder of image-to-video weights.")
        b = hf("lab/wan", "Lab/Wan FP16", extra=[["i", "ipfs:" + CID2]], files=files[:1] + [["file", "d.json", "1", "6" * 64, "config"]],
               content="Wan-T2V-A14B: IPFS folder of text-to-video weights.", created_at=T0 + 2)
        self.start([a, b])
        sec = section(self.get("/model/hf/lab/wan")[2], "get-ipfs")
        self.assertIn("><bdi>Wan-I2V-A14B</bdi></a>", sec)
        self.assertIn("><bdi>Wan-T2V-A14B</bdi></a>", sec)
        self.assertNotIn("listing by", sec)  # listing links live in Package details

    def test_indistinguishable_packages_point_to_details(self):
        files = [["file", "w.safetensors", "1000", W1, "weights"], ["file", "c.json", "10", "3" * 64, "config"]]
        a = hf("lab/same", "Lab/Same", extra=[["i", "ipfs:" + CID1]], files=files, content="no name here")
        b = hf("lab/same", "Lab/Same", extra=[["i", "ipfs:" + CID2]], files=files[:1] + [["file", "d.json", "1", "6" * 64, "config"]],
               content="no name here either", created_at=T0 + 2)
        self.start([a, b])
        self.assertIn("2 different packages, see Package details.", section(self.get("/model/hf/lab/same")[2], "get-ipfs"))

    def test_small_folder_folds_app_line_and_names_controls(self):
        files = [["file", "model.safetensors", "1000", W1, "weights"], ["file", "c.json", "10", "3" * 64, "config"]]
        a = hf("lab/pair", "a", extra=[["i", "ipfs:" + CID1]], files=files)
        b = hf("lab/pair", "b", extra=[["i", "ipfs:" + CID2]], files=files[:1] + [["file", "d.json", "1", "6" * 64, "config"]])
        self.start([a, b])
        sec = section(self.get("/model/hf/lab/pair")[2], "get-ipfs")
        self.assertIn('id="get-ipfs-1"', sec)
        self.assertIn('id="get-ipfs-2"', sec)
        for n in (1, 2):
            self.assertIn('aria-label="Copy CID, choice %d"' % n, sec)
            self.assertIn('ipfs:// link<span class="visually-hidden">, choice %d</span>' % n, sec)
        first = sec[:sec.index('id="get-ipfs-2"')]
        self.assertLess(first.index("?format=tar"), first.index('<details class="moreways"'))
        self.assertGreater(first.index('href="ipfs://'), first.index('<details class="moreways"'))

    def test_magnet_display_name_and_filter(self):
        self.assertEqual(W.magnet_named("magnet:?xt=urn:btih:" + "1" * 40, "A b/c"),
                         "magnet:?xt=urn:btih:" + "1" * 40 + "&dn=A%20b%2Fc")
        named = "magnet:?xt=urn:btih:" + "1" * 40 + "&dn=x"
        self.assertEqual(W.magnet_named(named, "other"), named)
        self.start([hf("lab/f", "f", kind=2003, x="5" * 40), hf("lab/g", "g", extra=[["i", "ipfs:" + CID1]])])
        body = self.get("/search")[2]
        self.assertIn('<a href="/search?get=magnet">Magnet</a>', body)
        self.assertEqual(self.api("/api/models?get=magnet")["total"], 1)
        self.assertNotIn("BitTorrent v1)", body)
        self.assertEqual(self.api("/api/models?mech=magnet")["total"], 1)


class NoGateways(Base):
    port = 18596
    cfg_extra = {"ipfs_gateways": "none"}

    def test_none_disables_gateway_links(self):
        ev = hf("lab/folder", "folder", extra=[["i", "ipfs:" + CID1]],
                files=[["file", "model.safetensors", "1000", W1, "weights"], ["file", "README.md", "10", W2, "model-card"]])
        self.start([ev])
        self.assertEqual(self.cfg["gateways"], [])
        for path in ("/model/hf/lab/folder", "/listing/" + ev["id"], "/search"):
            body = self.get(path)[2]
            self.assertNotIn("ipfs.orbitor.dev", body)
            self.assertNotIn("ipfs.filebase.io", body)
            self.assertNotRegex(body, r'href="https://[^"]*%s' % CID1)
        sec = section(self.get("/model/hf/lab/folder")[2], "get-ipfs")
        self.assertIn('href="ipfs://%s"' % CID1, sec)
        self.assertIn("This node lists no web gateways", sec)
        row = row_for(self.get("/search")[2], "hf/lab/folder")
        # no gateways: the one IPFS option opens the native ipfs:// link (an IPFS app), with no extra menu
        self.assertEqual(direct_links(row), ["ipfs://" + CID1])
        self.assertEqual(menus(row), [])
        self.assertIn("lists no IPFS gateways", self.get("/help/download")[2])


class HelpPage(Base):
    port = 18597

    def test_help_page_is_reachable_and_accessible(self):
        self.start([hf("lab/x", "x", kind=2003, x="5" * 40)])
        st, headers, body = self.get("/help/download")
        self.assertEqual(st, 200)
        self.assertEqual(headers["Content-Security-Policy"], W.CSP)
        self.assertIn("<h1>How to download a model</h1>", body)
        for anchor, words in (("magnet", "qBittorrent"), ("ipfs", "third party"), ("torrent-file", ".torrent"),
                              ("direct", "HTTPS download")):
            self.assertIn('<h2 id="%s">' % anchor, body)
            self.assertIn(words, body)
        self.assertIn("IP address", body)
        self.assertIn("ipfs.orbitor.dev", body)  # names the default gateways
        self.assertNotIn("click here", body.lower())
        self.assertEqual(self.get("/help")[0], 200)  # redirect followed
        for path in ("/", "/search", "/model/hf/lab/x", "/about"):
            self.assertIn('href="/help/download"', self.get(path)[2], path)
        model = self.get("/model/hf/lab/x")[2]
        self.assertIn("Links are not checked by this node. If one fails, try another gateway or method.", model)
        self.assertIn('href="/help/download#magnet"', section(model, "get-magnet"))

    def test_environment_setting(self):
        os.environ["OMI_WEB_IPFS_GATEWAYS"] = GW_SUB + " http://bad.example.org/{cid}"
        try:
            self.start([hf("lab/x", "x", extra=[["i", "ipfs:" + CID1]])])
        finally:
            del os.environ["OMI_WEB_IPFS_GATEWAYS"]
        self.assertEqual([g["name"] for g in self.cfg["gateways"]], ["sub.example.net"])

    def test_empty_setting_means_defaults(self):
        self.start([hf("lab/x", "x", extra=[["i", "ipfs:" + CID1]])], ipfs_gateways="  ")
        self.assertEqual([g["name"] for g in self.cfg["gateways"]], ["ipfs.orbitor.dev", "ipfs.filebase.io"])

    def test_csp_unchanged_and_strict(self):
        self.assertIn("default-src 'none'", W.CSP)
        self.assertNotIn("navigate-to", W.CSP)
        self.assertNotIn("http", W.CSP)


if __name__ == "__main__":
    unittest.main()
