"""Download experience of omi_web: IPFS gateway links, per-method links and sections, the help page.

    python3 -m unittest discover -s node/tests -p 'test_web*.py'

Gateway links are built from validated CIDs and declared file paths only and are never fetched by the node.
HTTP ports: 18595-18597.
"""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
import omi_web as W  # noqa: E402
from test_web import A, B, T0, W1, W2, Base, label  # noqa: E402
from test_web_models import CID1, CID2, catalog_events, hf, row_for  # noqa: E402

RAW_CID = "bafkreigoenbejldgqlqcsfodfk4wi4hjnpjjcuqvxwc6w3uarsx3g5ulxi"  # raw codec: always a single file
GW_PATH = "https://gw.example.org/ipfs/{cid}/{path}"
GW_SUB = "https://{cid}.ipfs.sub.example.net/{path}"
GW_ROOT = "https://root.example.com/ipfs/{cid}"
MAGNET = re.compile(r"^magnet:\?xt=urn:btih:[0-9a-f]{40}(&amp;xt=urn:btmh:1220[0-9a-f]{64})?$|"
                    r"^magnet:\?xt=urn:btmh:1220[0-9a-f]{64}$")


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
        links = re.findall(r'<a class="(get|choose)" href="([^"]+)"', row)
        self.assertEqual([h for _, h in links], ["/model/hf/facebook/dinov2-small#get-magnet",
                                                 "/model/hf/facebook/dinov2-small#get-ipfs"])
        model = self.get("/model/hf/facebook/dinov2-small")[2]
        for _, href in links:
            self.assertIn('id="%s"' % href.split("#")[1], model)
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
        self.assertGreater(n, 3)

    def test_warning_before_links_in_every_method(self):
        ev = hf("lab/risky", "risky", kind=2003, x="5" * 40, extra=[["i", "ipfs:" + CID1]])
        warn = label("security_warning", [ev["id"]], content="pickle payload")
        self.start([ev, warn])
        row = row_for(self.get("/search")[2], "hf/lab/risky")
        self.assertNotIn("magnet:", row)
        self.assertIn('href="/model/hf/lab/risky#get-magnet" title="Read the security warning on the model page first"', row)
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
        self.assertNotIn("gw.example.org", row)
        self.assertNotIn("magnet:", row)
        self.assertIn('href="/model/hf/lab/popular#get-ipfs"', row)
        sec = section(self.get("/model/hf/lab/popular")[2], "get-ipfs")
        self.assertIn('<td><a class="mono" href="/search?author=%s">%s</a></td>' % (B, B[:12]), sec)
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


class NoGateways(Base):
    port = 18596
    cfg_extra = {"ipfs_gateways": "none"}

    def test_none_disables_gateway_links(self):
        ev = hf("lab/folder", "folder", extra=[["i", "ipfs:" + CID1]])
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
        # with nothing to choose, the row links straight to the native IPFS link again
        self.assertIn('href="ipfs://%s"' % CID1, row_for(self.get("/search")[2], "hf/lab/folder"))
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
