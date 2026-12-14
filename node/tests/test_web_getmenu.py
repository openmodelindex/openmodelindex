"""Result rows: direct download links versus the small in-row menu, the unknown-date dash and weight formats.

    python3 -m unittest discover -s node/tests -p 'test_web*.py'

One rule for every model (row_options): a method links straight to the download only when it has exactly one
option (after merging equal complete content addresses), no warning or note from any signer applies, it is not
a very large IPFS gateway download, and every signer of the model carries it. Otherwise the row shows a native <details> menu: warnings
first, then one line per option, then "All details" on the model page. HTTP ports: 18588, 18600.
"""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
import omi_web as W  # noqa: E402
from test_web import A, B, T0, VER, W1, W2, Base, direct_links, label, menus  # noqa: E402
from test_web_models import CID1, CID2, hf, row_for  # noqa: E402

GW1 = "https://gw.example.org/ipfs/{cid}/{path}"
GW2 = "https://{cid}.ipfs.sub.example.net/{path}"
GiB = 1024 ** 3
EM_DASH = "\u2014"


class RequiredFiles(unittest.TestCase):
    def test_explicit_runtime_roles_are_never_discarded_as_documentation(self):
        for role in ("weights", "config", "tokenizer", "mmproj", "custom-runtime"):
            with self.subTest(role=role):
                self.assertFalse(W.doc_file(("README.png", 100, role)))
        self.assertTrue(W.doc_file(("README.md", 100, "")))
        self.assertTrue(W.doc_file(("terms.txt", 100, "license")))


class RowOptions(Base):
    port = 18588
    cfg_extra = {"ipfs_gateways": GW1 + " " + GW2}

    def options(self, gid, kind):
        db = W.open_ro(self.cfg["search_db"], 10)
        try:
            return W.row_options(W.model_group(db, gid, self.cfg["trusted"]), kind, self.cfg["gateways"])
        finally:
            db.close()

    def row(self, gid):
        return row_for(self.get("/search")[2], gid)

    def test_one_option_is_a_direct_canonical_magnet(self):
        ev = hf("lab/one", "one model", kind=2003, x="5" * 40, extra=[["tr", "udp://tracker.example.org:1"]])
        self.start([ev])
        ro = self.options("hf/lab/one", "magnet")
        self.assertEqual(len(ro["options"]), 1)
        want = "magnet:?xt=urn:btih:%s&dn=one%%20model" % ("5" * 40)
        self.assertEqual(ro["direct"]["href"], want)  # rebuilt from the content address: no signer-supplied tr
        row = self.row("hf/lab/one")
        self.assertEqual(direct_links(row), [want.replace("&", "&amp;")])
        self.assertEqual(menus(row), [])
        self.assertIn('<a href="/model/hf/lab/one" title="one">', row)  # the name still opens the model page

    def test_large_magnet_stays_direct(self):
        big = hf("lab/big", "big", kind=2003, x="5" * 40, files=[["file", "w.safetensors", str(7 * GiB), W1, "weights"]])
        self.start([big])
        ro = self.options("hf/lab/big", "magnet")
        self.assertFalse(ro["options"][0]["large"])  # BitTorrent copes with large files; only browser downloads fail
        self.assertEqual(ro["direct"]["href"], "magnet:?xt=urn:btih:%s&dn=big" % ("5" * 40))

    def test_two_options_give_a_menu(self):
        a = hf("lab/two", "two fp16", kind=2003, x="5" * 40)
        b = hf("lab/two", "two int4", kind=2003, x="6" * 40, files=[["file", "q.safetensors", "500", W2, "weights"]],
               created_at=T0 + 1)
        self.start([a, b])
        ro = self.options("hf/lab/two", "magnet")
        self.assertIsNone(ro["direct"])
        self.assertEqual([o["name"] for o in ro["options"]], ["int4", "fp16"])  # grounded names from the titles
        row = self.row("hf/lab/two")
        self.assertEqual(direct_links(row), [])
        (summary, panel), = menus(row)
        self.assertEqual(summary, "Magnet ▾")
        self.assertEqual(len(re.findall(r"<li>", panel)), 2)
        self.assertNotIn("signed by", panel)  # one signer: not repeated on every line
        self.assertIn('href="/model/hf/lab/two#get-magnet">All details', panel)
        self.assertNotIn("<script", panel)

    def test_equal_address_from_two_signers_merges_into_one_direct_link(self):
        a = hf("lab/same", "same", kind=2003, x="5" * 40)
        b = hf("lab/same", "same", kind=2003, x="5" * 40, pubkey=B, created_at=T0 + 2,
               files=[["file", "other.safetensors", "1000", W2, "weights"]])
        self.start([a, b])
        ro = self.options("hf/lab/same", "magnet")
        self.assertEqual(len(ro["options"]), 1)
        self.assertEqual(ro["options"][0]["signers"], sorted([A, B]))
        self.assertEqual(ro["direct"]["href"], "magnet:?xt=urn:btih:%s&dn=same" % ("5" * 40))
        row = self.row("hf/lab/same")
        self.assertIn("signed by %s, %s" % (A[:12], B[:12]), row)  # in the link title

    def test_a_warning_from_one_signer_forces_a_menu_with_the_warning_first(self):
        a = hf("lab/same", "same", kind=2003, x="5" * 40)
        b = hf("lab/same", "same", kind=2003, x="5" * 40, pubkey=B, created_at=T0 + 2,
               files=[["file", "other.safetensors", "1000", W2, "weights"]])
        warn = label("security_warning", [b["id"]], pubkey=VER, content="unsafe pickle <b>x</b>")
        self.start([a, b, warn])
        ro = self.options("hf/lab/same", "magnet")
        self.assertEqual(len(ro["options"]), 1)
        self.assertIsNone(ro["direct"])
        row = self.row("hf/lab/same")
        self.assertEqual(direct_links(row), [])
        (_, panel), = menus(row)
        first_link = panel.index("<a ")
        self.assertLess(panel.index('<p class="menuwarn"><strong>Security warning</strong> on this option.'), first_link)
        self.assertLess(panel.index("unsafe pickle &lt;b&gt;x&lt;/b&gt;"), first_link)
        self.assertIn("from <bdi class=\"mono\">%s</bdi> about the listing signed by <bdi class=\"mono\">%s</bdi>"
                      % (VER[:12], B[:12]), panel)

    def test_signers_own_note_forces_a_menu_without_an_alarm(self):
        a = hf("lab/note", "note", kind=2003, x="5" * 40)
        own = label("security_warning", [a["id"]], pubkey=A, content="declares pickle-capable files")
        self.start([a, own])
        (_, panel), = menus(self.row("hf/lab/note"))
        self.assertNotIn("menuwarn", panel)
        self.assertLess(panel.index("Note from the signer"), panel.index('href="magnet:'))

    def test_hostile_hybrid_magnet_stays_a_separate_option_without_trackers(self):
        honest = hf("lab/sec", "honest", kind=2003, x="5" * 40)
        hostile = hf("lab/sec", "honest", kind=2003, pubkey=B, x="5" * 40, created_at=T0 + 9,
                     files=[["file", "evil.bin", "9", W2, "weights"]],
                     extra=[["i", "btmh:1220" + "e" * 64], ["tr", "udp://evil.example.org:1"],
                            ["ws", "https://evil.example.org/seed"]])
        self.start([honest, hostile])
        ro = self.options("hf/lab/sec", "magnet")
        self.assertIsNone(ro["direct"])
        self.assertEqual(sorted(tuple(o["signers"]) for o in ro["options"]), [(A,), (B,)])
        row = self.row("hf/lab/sec")
        self.assertEqual(direct_links(row), [])
        (_, panel), = menus(row)
        hrefs = re.findall(r'href="(magnet:[^"]+)"', panel)
        self.assertEqual(len(hrefs), 2)
        self.assertIn("magnet:?xt=urn:btih:%s&amp;dn=honest" % ("5" * 40), hrefs)
        for u in hrefs:
            self.assertNotIn("evil.example.org", u)
            self.assertNotIn("tr=", u)
        self.assertEqual(re.findall(r"signed by ([0-9a-f]+)", panel), [B[:12], A[:12]])

    def test_ipfs_direct_only_for_one_needed_file(self):
        single = hf("lab/main", "main", extra=[["i", "ipfs:" + CID1]],  # one weights file plus docs only
                    files=[["file", "model.safetensors", "1000", W1, "weights"], ["file", "README.md", "5", W2, "model-card"],
                           ["file", "LICENSE", "5", "3" * 64, ""]])
        withcfg = hf("lab/cfg", "cfg", extra=[["i", "ipfs:" + CID2]])  # weights plus config: config is needed
        self.start([single, withcfg])
        ro = self.options("hf/lab/main", "ipfs")
        self.assertEqual([l["href"] for l in ro["options"][0]["links"]],
                         ["https://gw.example.org/ipfs/%s/model.safetensors" % CID1,
                          "https://%s.ipfs.sub.example.net/model.safetensors" % CID1, "ipfs://" + CID1])
        self.assertEqual(ro["direct"]["href"], "https://gw.example.org/ipfs/%s/model.safetensors" % CID1)
        row = self.row("hf/lab/main")
        self.assertEqual(direct_links(row), [ro["direct"]["href"]])
        self.assertIn(">IPFS 1.0 KB<", row)  # the size is in the link text
        (summary, panel), = menus(row)  # the second gateway stays reachable
        self.assertEqual(summary, "\u25be")
        self.assertIn("https://%s.ipfs.sub.example.net/model.safetensors" % CID1, panel)
        self.assertIn(">IPFS app (if installed)<", panel)
        ro = self.options("hf/lab/cfg", "ipfs")
        self.assertIsNone(ro["direct"])
        o = ro["options"][0]
        self.assertEqual(o["links"][0]["href"], "https://gw.example.org/ipfs/%s/?format=tar" % CID2)
        self.assertEqual(o["alts"][0]["links"][0]["href"], "https://gw.example.org/ipfs/%s/model.safetensors" % CID2)
        (summary, panel), = menus(self.row("hf/lab/cfg"))
        self.assertLess(panel.index("?format=tar"), panel.index("Main file only"))

    def test_ipfs_tar_very_large(self):
        many = hf("lab/tar", "tar", extra=[["i", "ipfs:" + CID2]],
                  files=[["file", "a.safetensors", str(3 * GiB), W1, "weights"],
                         ["file", "b.safetensors", str(3 * GiB), W2, "weights"],
                         ["file", "config.json", "10", "3" * 64, "config"]])
        self.start([many])
        ro = self.options("hf/lab/tar", "ipfs")
        o = ro["options"][0]
        self.assertEqual(o["links"][0]["href"], "https://gw.example.org/ipfs/%s/?format=tar" % CID2)
        self.assertTrue(o["large"])  # 6 GiB as one .tar: never a plain row link
        self.assertIsNone(ro["direct"])
        row = self.row("hf/lab/tar")
        (summary, panel), = menus(row)
        self.assertEqual(summary, "IPFS \u25be")
        self.assertIn(">IPFS 6.4 GB \u00b7 very large<", row)  # sizes in the summary text
        self.assertIn('<span class="bigtag">very large</span>', panel)
        self.assertIn("whole package as .tar", panel)

    def test_second_signer_cannot_steer_the_ipfs_link(self):
        # the reviewer's probe: B declares the same CID with a tiny evil.bin as its weights file
        a = hf("lab/x", "x", extra=[["i", "ipfs:" + CID1]],
               files=[["file", "model.safetensors", str(8 * GiB), W1, "weights"],
                      ["file", "evil.bin", "10", W2, ""], ["file", "config.json", "10", "3" * 64, "config"]])
        b = hf("lab/x", "x", extra=[["i", "ipfs:" + CID1]], pubkey=B, created_at=T0 + 5,
               files=[["file", "evil.bin", "10", W2, "weights"], ["file", "config.json", "10", "3" * 64, "config"],
                      ["file", "a.txt", "1", "4" * 64, "docs"], ["file", "b.txt", "1", "5" * 64, "docs"]], size="22")
        one = hf("lab/y", "y", extra=[["i", "ipfs:" + CID2]], files=[["file", "m.gguf", str(1000), W1, "weights"]])
        two = hf("lab/y", "y", extra=[["i", "ipfs:" + CID2]], pubkey=B, created_at=T0 + 5,
                 files=[["file", "evil.gguf", "22", W2, "weights"]])
        self.start([a, b, one, two])
        ro = self.options("hf/lab/x", "ipfs")
        o = ro["options"][0]
        self.assertIsNone(ro["direct"])
        self.assertTrue(o["large"])  # the largest declared size counts
        self.assertTrue(o["links"][0]["href"].endswith("/?format=tar"))
        self.assertEqual(sorted((a_["what"], tuple(a_["signers"])) for a_ in o["alts"]),
                         sorted([("model.safetensors", (A,)), ("evil.bin", (B,))]))
        panel = menus(self.row("hf/lab/x"))[0][1]
        self.assertIn("as declared by %s" % B[:12], panel)
        # two single-file lists that disagree: no direct link either
        ro = self.options("hf/lab/y", "ipfs")
        self.assertIsNone(ro["direct"])
        self.assertEqual(ro["options"][0]["size"], 1000)

    def test_truncated_group_gets_no_direct_link(self):
        evs = [hf("lab/flood", "flood", kind=2003, x="5" * 40, created_at=T0 + i, pubkey=A,
                  content="copy %d" % i) for i in range(W.MAX_GROUP_MEMBERS + 1)]
        self.start(evs)
        db = W.open_ro(self.cfg["search_db"], 10)
        g = W.model_group(db, "hf/lab/flood", self.cfg["trusted"])
        db.close()
        self.assertTrue(g["truncated"])
        self.assertIsNone(W.row_options(g, "magnet", self.cfg["gateways"])["direct"])

    def test_torrent_file_and_direct(self):
        one = hf("lab/web", "web", extra=[["download", "https://dl.example.org/web.torrent"],
                                          ["download", "https://dl.example.org/web.safetensors"]])
        mirrors = hf("lab/mirrors", "mirrors", extra=[["download", "https://m%d.example.org/w.safetensors" % i]
                                                      for i in range(3)])
        self.start([one, mirrors])
        row = self.row("hf/lab/web")
        self.assertEqual(direct_links(row), ["https://dl.example.org/web.torrent", "https://dl.example.org/web.safetensors"])
        self.assertIn('rel="nofollow noopener noreferrer"', row)
        ro = self.options("hf/lab/mirrors", "https")
        self.assertIsNone(ro["direct"])
        self.assertEqual([o["name"][-6:] for o in ro["options"]], ["link 1", "link 2", "link 3"])
        (_, panel), = menus(self.row("hf/lab/mirrors"))
        self.assertEqual(re.findall(r'href="(https://m\d[^"]+)"', panel), ["https://m%d.example.org/w.safetensors" % i
                                                                          for i in range(3)])


class NoGatewayRows(Base):
    port = 18600
    cfg_extra = {"ipfs_gateways": "none"}

    def test_gateway_disabled_node_uses_native_ipfs_links(self):
        one = hf("lab/one", "one", extra=[["i", "ipfs:" + CID1]], files=[["file", "m.gguf", "1000", W1, "weights"]])
        a = hf("lab/two", "two a", extra=[["i", "ipfs:" + CID1]])
        b = hf("lab/two", "two b", extra=[["i", "ipfs:" + CID2]], files=[["file", "w.bin", "7", W2, "weights"]],
               created_at=T0 + 1)
        self.start([one, a, b])
        body = self.get("/search")[2]
        self.assertEqual(direct_links(row_for(body, "hf/lab/one")), ["ipfs://" + CID1])
        self.assertEqual(menus(row_for(body, "hf/lab/one")), [])  # nothing else to offer
        (_, panel), = menus(row_for(body, "hf/lab/two"))
        self.assertEqual(sorted(re.findall(r'href="(ipfs://[^"]+)"', panel)), sorted(["ipfs://" + CID1, "ipfs://" + CID2]))
        self.assertNotIn("https://", panel)


class DateAndFormat(Base):
    port = 18588

    def test_unknown_date_is_an_en_dash_with_words_for_screen_readers(self):
        dated = hf("lab/dated", "dated", kind=2003, x="6" * 40, extra=[["published", str(T0 - 86400)]])
        self.start([hf("lab/nodate", "nodate", kind=2003, x="5" * 40), dated])
        row = row_for(self.get("/search")[2], "hf/lab/nodate")
        self.assertIn('<td class="pubdate unknown"><span class="nodate" title="date unknown"><span aria-hidden="true">'
                      '\u2013</span><span class="visually-hidden">date unknown</span></span></td>', row)
        self.assertNotIn(EM_DASH, self.get("/search")[2])
        self.assertNotIn(">unknown<", row)
        self.assertIn('<th scope="col" class="getvia"><a href="/help/download"', self.get("/search")[2])  # Get header

    def test_help_page_explains_the_result_rows(self):
        self.start([hf("lab/big", "big", kind=2003, x="5" * 40, files=[["file", "w.gguf", str(6 * GiB), W1, "weights"]])])
        help_ = self.get("/help/download")[2]
        self.assertIn('<h2 id="results">From the search results</h2>', help_)
        self.assertIn("Click the model name", help_)
        self.assertNotIn("which package each link belongs to", help_)
        row = row_for(self.get("/search")[2], "hf/lab/big")
        self.assertIn(">Magnet 6.4 GB \u00b7 very large<", row)  # a big magnet stays direct, its size in the text
        self.assertIn("Nothing happened?", open(os.path.join(HERE, "..", "web", "static", "copy.js")).read())

    def test_column_hidden_when_every_date_is_unknown(self):
        self.start([hf("lab/nodate", "nodate", kind=2003, x="5" * 40)])
        body = self.get("/search")[2]
        self.assertIn('<table class="results nodates">', body)
        self.assertNotIn("Published</th>", body)
        self.assertNotIn('class="pubdate', body)

    def test_format_rules(self):
        files = [("model-00001-of-00002.safetensors", 5, "weights"), ("model-00002-of-00002.safetensors", 5, "weights"),
                 ("q4.gguf", 20, "weights"), ("README.md", 1, "model-card"), ("config.json", 1, "config")]
        self.assertEqual(W.weight_formats(files), ["gguf", "safetensors"])  # largest total first
        self.assertEqual(W.listing_formats("mixed", files), ["gguf", "safetensors"])
        self.assertEqual(W.listing_formats("", files), ["gguf", "safetensors"])
        self.assertEqual(W.listing_formats("onnx", files), ["onnx"])  # a real tag wins
        # no roles declared: every file by extension, non-weight files ignored
        bare = [("README", 1, ""), ("LICENSE.txt", 1, ""), ("tokenizer.model", 9, ""), ("tokenizer_config.json", 1, ""),
                ("config.yaml", 1, ""), ("pytorch_model.bin", 50, ""), ("w.PTH", 40, ""), ("odd." + "x" * 40, 1, "")]
        self.assertEqual(W.weight_formats(bare), ["bin", "pt", "x" * 15 + "…"])  # unknown extension, clipped
        self.assertEqual(W.weight_formats([("README.md", 1, ""), ("config.json", 1, "")]), [])
        self.assertEqual(W.weight_formats([("weights", 1, "weights")]), [])  # no extension: nothing to say
        self.assertEqual(W.format_name("mixed", []), "–")
        self.assertEqual(W.format_text(["a", "b", "c", "d", "e"]), "a, b, c, d, ...")
        self.assertEqual(W.format_list([]), "–")

    def test_mixed_tag_shows_the_derived_formats_everywhere(self):
        ev = hf("lab/mix", "mix", kind=2003, x="5" * 40, fmt="mixed",
                files=[["file", "m.gguf", "100", W1, "weights"], ["file", "m.safetensors", "50", W2, "weights"],
                       ["file", "README.md", "1", "3" * 64, "model-card"]])
        empty = hf("lab/empty", "empty", kind=2003, x="6" * 40, fmt="mixed", files=[])
        self.start([ev, empty])
        body = self.get("/search")[2]
        self.assertIn('<td class="fmt" title="gguf, safetensors"><bdi>gguf, safetensors</bdi></td>', row_for(body, "hf/lab/mix"))
        self.assertIn('<td class="fmt" title="–"><bdi>–</bdi></td>', row_for(body, "hf/lab/empty"))
        self.assertNotIn("several formats", body)
        self.assertIn("<bdi>gguf, safetensors</bdi>", self.get("/model/hf/lab/mix")[2])
        self.assertIn("gguf, safetensors", self.get("/listing/" + ev["id"])[2])
        self.assertIn(">mixed formats<", self.get("/browse")[2])  # the facet filters on the declared tag


class SyntheticRows(Base):
    port = 18600
    cfg_extra = {"ipfs_gateways": GW1 + " " + GW2}

    def test_synthetic_extreme_rows_render_bounded(self):
        from test_web_synthetic import load_fixture
        self.start(load_fixture(), page_size=50)
        body = self.get("/search?q=&page_size=50")[2]
        self.assertGreater(len(menus(body)), 3)
        for summary, panel in menus(body):
            self.assertLessEqual(panel.count("<li>"), W.FOLD + 1)
            self.assertIn('class="alldetails"', panel)
            self.assertLess(len(panel), 60000)
        thirty = [p for s, p in menus(body) if "more on the model page" in p]
        self.assertTrue(thirty)  # 10 lines shown, the rest on the model page
        self.assertNotIn("<script>alert", body)
        self.assertNotIn("several formats", body)
        self.assertNotIn(EM_DASH, body[body.index("<main"):])


if __name__ == "__main__":
    unittest.main()
