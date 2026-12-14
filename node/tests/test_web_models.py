"""Model-centric grouping in omi_web (issue #2): one search result per model, model pages, Get via links.

    python3 -m unittest discover -s node/tests -p 'test_web*.py'

Real regression cases come from catalog/initial/listings.jsonl (the 27 seed records, given test ids and
fake signatures like test_web.py). Synthetic cases cover identical packages, same name from different
publishers, ambiguous variants, malicious locators and withdrawn packages. HTTP ports: 18591-18594.
"""
import json
import os
import re
import sys
import unittest
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
import omi_web as W  # noqa: E402
from test_web import A, B, VER, T0, W1, W2, Base, direct_links, label, menus, mk  # noqa: E402

# A copy ships with the node package (the release tarball has no catalog/); the repository copy is
# the source and must stay identical (checked below when it is present).
CATALOG = os.path.join(HERE, "fixtures", "web", "catalog-initial-listings.jsonl")
REPO_CATALOG = os.path.join(REPO, "catalog", "initial", "listings.jsonl")
PAIRS = {"hf/facebook/dinov2-small": "dinov2-small", "hf/qwen/qwen3-tts-12hz-1.7b-customvoice": "Qwen3-TTS-12Hz-1.7B-CustomVoice",
         "hf/facebookai/roberta-base": "roberta-base", "hf/microsoft/vibevoice-1.5b": "VibeVoice-1.5B",
         "hf/google/vit-base-patch16-224": "vit-base-patch16-224"}
CID1 = "bafybeic742i3t7thpgfpr2aej7ln2ga64dapc62tbhl665rg66npdjzjty"
CID2 = "bafybeidmhdaoh23qj4qswhxvofzf4ecdoiwktyoiu6yx2nwzz52kstapua"


def catalog_events():
    out = []
    with open(CATALOG, encoding="utf-8") as fh:
        for line in fh:
            t = json.loads(line)
            ev = mk(t["kind"], [x for x in t["tags"] if x != ["t", "omi-v0.2"]], t["content"], A, t["created_at"])
            out.append(ev)
    return out


def hf(repo, title, kind=7864, rev="1" * 40, files=None, extra=None, pubkey=A, created_at=T0, x=None,
       fmt="safetensors", size=None, publisher=None, content="desc"):
    files = files if files is not None else [["file", "model.safetensors", "1000", W1, "weights"],
                                             ["file", "config.json", "10", "3" * 64, "config"]]
    total = sum(int(f[2]) for f in files) if files else 1000
    tags = [["title", title], ["publisher", publisher or repo.split("/")[0]],
            ["r", "https://huggingface.co/%s/tree/%s" % (repo, rev)], ["revision", rev], ["license", "Apache-2.0"],
            ["license_url", "https://example.invalid/LICENSE"], ["format", fmt], ["size", size or str(total)]]
    tags += files + ([["files_complete", "true"]] if files else [])
    if kind == 2003:
        tags.append(["x", x or "1" * 40])
    elif not any(t[0] in ("i", "download") for t in (extra or [])):
        tags.append(["download", "https://example.invalid/%s.tar" % repo])
    return mk(kind, tags + (extra or []), content, pubkey, created_at)


def row_for(body, gid):
    m = re.search(r'<tr><td class="modelname"><a href="/model/%s"[ >].*?</tr>' % re.escape(gid), body, re.S)
    return m.group(0) if m else None


class RealCatalog(Base):
    port = 18591

    def setUp(self):
        super().setUp()
        self.evs = catalog_events()
        self.start(self.evs)

    @unittest.skipUnless(os.path.exists(REPO_CATALOG), "repository catalog not present (installed package)")
    def test_fixture_copy_matches_repository_catalog(self):
        with open(CATALOG, "rb") as a, open(REPO_CATALOG, "rb") as b:
            self.assertEqual(a.read(), b.read(), "copy catalog/initial/listings.jsonl to node/tests/fixtures/web/")

    def test_catalog_records_are_valid_and_record_level_api_unchanged(self):
        self.assertEqual(len(self.evs), 27)
        d = self.api("/api/search?show=all")
        self.assertEqual(d["total"], 27)
        self.assertEqual(self.get("/listing/" + self.evs[0]["id"])[0], 200)
        self.assertEqual(self.api("/api/listing/" + self.evs[0]["id"])["event"]["id"], self.evs[0]["id"])

    def test_five_same_upstream_pairs_group_as_one_model_with_distinct_packages(self):
        d = self.api("/api/models?q=")
        self.assertEqual(d["total"], 22)  # 27 listings, 5 pairs
        for gid, name in PAIRS.items():
            m = self.api("/api/model/" + gid)
            self.assertEqual(m["name"], name, gid)
            self.assertEqual(m["listing_count"], 2, gid)
            self.assertEqual(len(m["packages"]), 2, gid)  # complete file sets differ
            for p in m["packages"]:
                self.assertFalse(p["interchangeable_listings"], gid)
            self.assertEqual(sorted(s["label"] for s in m["sources"]), ["6529", "openface"], gid)  # the signed archive id, shown as is
            _, _, body = self.get("/model/" + gid)
            self.assertIn("2 packages with different files. Each method lists the packages it offers.", body)
            self.assertNotIn("interchangeable on the basis", body)
            self.assertIn('id="downloads"', body)
            self.assertLess(body.index('id="downloads"'), body.index("<summary>Package details</summary>"))
            # the only copy buttons on the model page are the IPFS CIDs, inside the IPFS section
            self.assertEqual(body.count('class="copy"'), body[body.index('id="get-ipfs"'):].count('class="copy"'))
            for ev_id in (l["id"] for p in m["packages"] for l in p["listings"]):
                self.assertIn('href="/listing/%s"' % ev_id, body)
        # one result per model in search, recent and browse
        for path in ("/search?q=dinov2", "/"):
            _, _, body = self.get(path)
            self.assertEqual(body.count('href="/model/hf/facebook/dinov2-small"'), 1, path)
        # browse is ordered by publication date and paginated: once across all its pages
        self.assertEqual(sum(self.get("/browse?page=%d" % n)[2].count('href="/model/hf/facebook/dinov2-small"')
                             for n in (1, 2, 3)), 1)
        _, _, body = self.get("/search?q=dinov2")
        self.assertIn("1 model for", body)
        row = row_for(body, "hf/facebook/dinov2-small")
        self.assertNotIn("6529, openface", row)
        # One content address per method (the listings carry the same infohash and CID). Magnet: one direct link.
        # IPFS: the folder holds config files besides the weights, so a menu with the whole package as .tar first.
        direct = direct_links(row)
        self.assertEqual(len(direct), 1)
        self.assertTrue(direct[0].startswith("magnet:?xt=urn:btih:") and "&amp;dn=" in direct[0] and "tr=" not in direct[0])
        (summary, panel), = menus(row)
        self.assertEqual(summary, "IPFS \u25be")
        self.assertIn("bafybeigkvuv23ijea5qvjcdai74jwxiewuhqm4lr46lfngoaoveftuo5hm/?format=tar", panel)
        self.assertNotIn("\u00b7", row[:row.index('<td class="getvia">')])
        self.assertNotIn("several formats", row)
        self.assertIn('<td class="fmt" title="bin, safetensors">', row)  # derived from the declared weights files

    def test_latest_models_by_publication_date(self):
        res = []
        for n in (1, 2, 3):
            res += self.api("/api/models?sort=recent&page=%d" % n)["results"]
        dates = [r["published"] for r in res]
        self.assertEqual(len(dates), 22)
        known = [d for d in dates if d is not None]
        self.assertEqual(dates, known + [None] * (len(dates) - len(known)))  # unknown dates last
        self.assertEqual(known, sorted(known, reverse=True))                 # newest first
        unknown = [r["name"] for r in res[len(known):]]
        self.assertEqual(unknown, sorted(unknown, key=str.lower))             # then by name
        self.assertTrue(known and len(known) < len(dates))
        _, _, home = self.get("/")
        self.assertIn('<h2 class="section">Latest models', home)
        self.assertNotIn("Recently added", home)
        first = res[0]["id"]
        self.assertLess(home.index('href="/model/%s"' % first), home.index('href="/model/%s"' % res[1]["id"]))
        self.assertIn("Published <time", self.get("/model/" + first)[2])

    def test_qwen3_gguf_without_lineage_tag_stays_separate(self):
        a = self.api("/api/model/hf/qwen/qwen3-0.6b")
        b = self.api("/api/model/hf/qwen/qwen3-0.6b-gguf")
        self.assertEqual((a["listing_count"], b["listing_count"]), (1, 1))
        self.assertEqual(b["formats"], ["gguf"])
        self.assertEqual(b["lineage"], [])
        _, _, body = self.get("/search?q=qwen3-0.6b")
        self.assertIn('href="/model/hf/qwen/qwen3-0.6b"', body)
        self.assertIn('href="/model/hf/qwen/qwen3-0.6b-gguf"', body)

    def test_titles_and_attribution(self):
        # One rule for every listing: the signed title and the signed archive id are shown as they are signed.
        gguf = [e for e in self.evs if "Qwen3-0.6B-GGUF" in json.dumps(e)][0]
        _, _, body = self.get("/listing/" + gguf["id"])
        self.assertIn("<h1 dir=\"auto\">Qwen3-0.6B GGUF Q8_0 (6529 AI entry qwen3-0.6b)</h1>", body)
        self.assertIn("Mirror</th><td><bdi>6529", body)
        self.assertIn('href="/model/hf/qwen/qwen3-0.6b-gguf"', body)
        _, _, body = self.get("/model/hf/facebook/dinov2-small")
        self.assertIn('<a href="https://raw.githubusercontent.com/6529-Collections/6529-ai/', body)
        self.assertIn('<a href="https://openface.co/api/v1/snapshot/catalog.jsonl"', body)
        self.assertIn('<p class="factsline"><a href="/search?publisher=facebook"><bdi>facebook</bdi></a> · 2 packages', body)
        self.assertIn("Publisher also given as: Meta.", body)

    def test_search_matches_identifiers(self):
        dino = [e for e in self.evs if "dinov2-small" in json.dumps(e)]
        six = [e for e in dino if e["kind"] == 7864][0]
        config = [t[3] for t in six["tags"] if t[0] == "file" and t[1] == "config.json"][0]
        manifest = [t[1] for t in six["tags"] if t[0] == "manifest"][0]
        btmh = [t[1][5:] for e in dino for t in e["tags"] if t[0] == "i" and t[1].startswith("btmh:")][0]
        queries = [six["id"], config, manifest, "ipfs://bafybeigkvuv23ijea5qvjcdai74jwxiewuhqm4lr46lfngoaoveftuo5hm",
                   "bafybeigkvuv23ijea5qvjcdai74jwxiewuhqm4lr46lfngoaoveftuo5hm", "a99df88e254243633a55e5a54d6270d09b0d6fe8",
                   "magnet:?xt=urn:btih:a99df88e254243633a55e5a54d6270d09b0d6fe8&dn=x", "magnet:?xt=urn:btmh:" + btmh,
                   "facebook/dinov2-small", "6529:dinov2-small", "Meta dinov2"]
        for q in queries:
            d = self.api("/api/models?q=" + urllib.parse.quote(q))
            self.assertEqual([r["id"] for r in d["results"]], ["hf/facebook/dinov2-small"], q)

    def test_pagination_and_counts_are_on_models(self):
        seen = []
        for page in (1, 2, 3):
            d = self.api("/api/models?page=%d" % page)
            self.assertEqual(d["total"], 22)
            seen += [r["id"] for r in d["results"]]
        self.assertEqual(len(seen), 22)
        self.assertEqual(len(set(seen)), 22)
        _, _, body = self.get("/browse")
        self.assertIn("22, newest first.", body)
        self.assertIn("Page 1 of 3", body)
        _, _, body = self.get("/")
        self.assertIn("22 models on this node", body)
        # facet counts equal the number of results the filter gives
        for col, param in (("format", "format"), ("license", "license"), ("publisher", "publisher")):
            db = W.open_ro(self.cfg["search_db"], 5)
            try:
                rows = W.facets(db, col)
            finally:
                db.close()
            for r in rows:
                self.assertEqual(self.api("/api/models?%s" % urllib.parse.urlencode({param: r["v"]}))["total"], r["c"],
                                 (col, r["v"]))


class Synthetic(Base):
    port = 18592

    def test_identical_complete_packages_are_interchangeable(self):
        t = hf("lab/tiny", "tiny torrent", kind=2003, x="5" * 40)
        i = hf("lab/tiny", "tiny ipfs", extra=[["i", "ipfs:" + CID1]], created_at=T0 + 1)
        self.start([t, i])
        m = self.api("/api/model/hf/lab/tiny")
        self.assertEqual(len(m["packages"]), 1)
        self.assertTrue(m["packages"][0]["interchangeable_listings"])
        self.assertEqual(m["packages"][0]["interchangeable_basis"], "identical complete declared file lists")
        _, _, body = self.get("/model/hf/lab/tiny")
        self.assertIn("interchangeable on the basis of identical complete declared file lists (claims by their signers, "
                      "not verified bytes)", body)
        row = row_for(self.get("/search")[2], "hf/lab/tiny")
        # one interchangeable package: one plain magnet option goes straight to it; the IPFS folder also holds a
        # config file, so its menu offers the whole package as .tar first and the main file only second
        self.assertEqual(direct_links(row), ["magnet:?xt=urn:btih:%s&amp;dn=tiny%%20torrent" % ("5" * 40)])
        (_, panel), = menus(row)
        self.assertLess(panel.index("https://ipfs.orbitor.dev/ipfs/%s/?format=tar" % CID1),
                        panel.index("https://ipfs.orbitor.dev/ipfs/%s/model.safetensors" % CID1))
        self.assertIn('href="ipfs://%s"' % CID1, panel)
        self.assertNotIn("distinct packages", row)

    def test_shared_weights_are_not_interchangeable(self):
        a = hf("lab/tiny", "a", kind=2003, x="5" * 40)
        b = hf("lab/tiny", "b", kind=2003, x="6" * 40, files=[["file", "model.safetensors", "1000", W1, "weights"],
                                                              ["file", "config.json", "11", "4" * 64, "config"]])
        self.start([a, b])
        m = self.api("/api/model/hf/lab/tiny")
        self.assertEqual(len(m["packages"]), 2)
        row = row_for(self.get("/search")[2], "hf/lab/tiny")
        # two magnet options: a menu in the row, one line each, named by their own titles, then All details
        self.assertEqual(direct_links(row), [])
        (summary, panel), = menus(row)
        self.assertEqual(summary, "Magnet \u25be")
        self.assertEqual(panel.count('href="magnet:'), 2)
        self.assertEqual(re.findall(r'<span class="optname"><bdi>([^<]*)</bdi>', panel), ["b", "a"])
        self.assertTrue(panel.rstrip().endswith('</ul><a class="alldetails" href="/model/hf/lab/tiny#get-magnet">All details'
                                                '<span class="visually-hidden"> about Magnet for <bdi>tiny</bdi></span></a></div>'))
        body = self.get("/model/hf/lab/tiny")[2]
        sec = body[body.index('<section class="method" id="get-magnet"'):]
        sec = sec[:sec.index("</section>")]
        self.assertIn('id="get-magnet-1"', sec)
        self.assertIn('id="get-magnet-2"', sec)
        self.assertEqual(sec.count('href="magnet:'), 2)

    def test_same_name_different_publishers_stay_separate(self):
        a = hf("alice/tiny", "tiny", publisher="Example Lab")
        b = hf("bob/tiny", "tiny", publisher="Example Lab", files=[["file", "w.bin", "1000", W2, "weights"]])
        c = mk(7864, [["title", "tiny"], ["publisher", "Example Lab"], ["r", "https://example.invalid/tiny"],
                      ["revision", "v1"], ["license", "MIT"], ["license_url", "https://example.invalid/L"],
                      ["format", "safetensors"], ["size", "5"], ["i", "ipfs:" + CID2]])
        d = mk(7864, [t for t in c["tags"][1:]], "other", B)
        self.start([a, b, c, d])
        # c and d share a generic upstream URL: one model, but each signer's listing stays its own package
        self.assertEqual(self.api("/api/models")["total"], 3)
        ids = sorted(r["id"] for r in self.api("/api/models")["results"])
        self.assertEqual(ids[:2], ["hf/alice/tiny", "hf/bob/tiny"])
        generic = [r for r in self.api("/api/models")["results"] if r["id"].startswith("u/")][0]
        self.assertEqual(len(generic["packages"]), 2)

    def test_generic_upstream_host_groups_by_normalised_url(self):
        def gen(r, pub=A, files=None, created_at=T0):
            return mk(7864, [["title", "t"], ["publisher", "Some Lab"], ["r", r], ["revision", "v1"], ["license", "MIT"],
                             ["license_url", "https://example.invalid/L"], ["format", "safetensors"], ["size", "5"],
                             ["download", "https://dl.example.org/%d.bin" % created_at]] + (files or []), "", pub, created_at)
        a = gen("https://Git.Example.ORG/Lab/Model-X.git/")
        b = gen("https://git.example.org/Lab/Model-X?tab=readme#top", pub=B, created_at=T0 + 1)
        c = gen("https://git.example.org/lab/model-x", created_at=T0 + 2)  # path case is kept: another repository
        d = gen("https://git.example.org/", created_at=T0 + 3)  # no path: its own model
        self.start([a, b, c, d])
        res = self.api("/api/models")["results"]
        self.assertEqual(len(res), 3)
        g = [r for r in res if r["upstream_repository"] == "git.example.org/Lab/Model-X"][0]
        self.assertTrue(g["id"].startswith("u/"))
        self.assertEqual(g["name"], "Model-X")
        self.assertEqual(len(g["packages"]), 2)  # different signers never merge
        body = self.get("/model/" + g["id"])[2]
        self.assertIn('Upstream: <bdi class="mono">git.example.org/Lab/Model-X</bdi> on <bdi>git.example.org</bdi>.', body)
        self.assertIn('href="/model/%s#get-direct"' % g["id"], self.get("/search?q=Model-X")[2])  # rows link to sections

    def test_lineage_variant_joins_base_but_is_a_distinct_package(self):
        base = hf("Qwen/Qwen3-0.6B", "Qwen/Qwen3-0.6B", kind=2003, x="7" * 40)
        gguf = hf("Qwen/Qwen3-0.6B-GGUF", "Qwen3-0.6B GGUF Q8_0", fmt="gguf",
                  files=[["file", "Qwen3-0.6B-Q8_0.gguf", "500", W2, "weights"]],
                  extra=[["quantization", "Q8_0"], ["base_model", "hf:Qwen/Qwen3-0.6B"], ["i", "ipfs:" + CID1]])
        self.start([base, gguf])
        d = self.api("/api/models")
        self.assertEqual([r["id"] for r in d["results"]], ["hf/qwen/qwen3-0.6b"])
        m = d["results"][0]
        self.assertEqual(m["name"], "Qwen3-0.6B")
        self.assertEqual(len(m["packages"]), 2)
        self.assertFalse(any(p["interchangeable_listings"] for p in m["packages"]))
        _, _, body = self.get("/model/hf/qwen/qwen3-0.6b")
        self.assertIn("Includes converted or quantized versions", body)
        self.assertIn("hf:Qwen/Qwen3-0.6B", body)
        self.assertEqual(self.get("/model/hf/qwen/qwen3-0.6b-gguf")[0], 404)

    def test_ambiguous_variants_stay_separate(self):
        base = hf("Qwen/Qwen3-0.6B", "base", kind=2003, x="7" * 40)
        q = [["quantization", "Q4_K_M"]]
        other_owner = hf("unsloth/Qwen3-0.6B-GGUF", "u", fmt="gguf", extra=q + [["base_model", "hf:Qwen/Qwen3-0.6B"]])
        finetune = hf("Qwen/Qwen3-0.6B-Coder-GGUF", "c", fmt="gguf", extra=q + [["base_model", "hf:Qwen/Qwen3-0.6B"]])
        two_bases = hf("Qwen/Qwen3-0.6B-GGUF", "t", fmt="gguf",
                       extra=q + [["base_model", "hf:Qwen/Qwen3-0.6B"], ["base_model", "hf:Qwen/Qwen3-1.7B"]])
        not_quant = hf("Qwen/Qwen3-0.6B-MLX", "n", extra=[["base_model", "hf:Qwen/Qwen3-0.6B"]])
        mismatch = hf("Qwen/Qwen3-0.6B", "m", extra=[["imported_from", "x", "hf:Other/model@" + "1" * 40 + "#btih:0",
                                                      "https://example.invalid/c"]])
        badrev = hf("Qwen/Qwen3-0.6B", "r", extra=[["imported_from", "x", "hf:Qwen/Qwen3-0.6B@" + "2" * 40,
                                                    "https://example.invalid/c"]])
        reserved = mk(7864, [["title", "d"], ["publisher", "x"], ["r", "https://huggingface.co/datasets/Qwen/Qwen3-0.6B"],
                             ["revision", "v1"], ["license", "MIT"], ["license_url", "https://example.invalid/L"],
                             ["format", "safetensors"], ["size", "5"], ["download", "https://example.invalid/d"]])
        self.start([base, other_owner, finetune, two_bases, not_quant, mismatch, badrev, reserved])
        ids = sorted(r["id"] for r in self.api("/api/models?page_size=50")["results"])
        self.assertIn("hf/qwen/qwen3-0.6b", ids)
        for gid in ("hf/unsloth/qwen3-0.6b-gguf", "hf/qwen/qwen3-0.6b-coder-gguf", "hf/qwen/qwen3-0.6b-gguf",
                    "hf/qwen/qwen3-0.6b-mlx", "id/" + mismatch["id"], "id/" + badrev["id"], "id/" + reserved["id"]):
            self.assertIn(gid, ids)
        self.assertEqual(self.api("/api/model/hf/qwen/qwen3-0.6b")["listing_count"], 1)
        _, _, body = self.get("/model/hf/unsloth/qwen3-0.6b-gguf")
        self.assertIn('Derived from (claimed by the listing, not grouped): <a href="/model/hf/qwen/qwen3-0.6b">', body)

    def test_malicious_locators_are_rejected_or_not_linked(self):
        js = hf("lab/evil", "js", extra=[["download", "javascript:alert(1)"]])
        badcid = hf("lab/evil", "cid", extra=[["i", "ipfs:Qm" + "x" * 44]])
        http = hf("lab/evil", "http", extra=[["download", "http://example.invalid/m.bin"]])
        quote = hf("lab/evil", "quote", extra=[["download", 'https://example.invalid/a"onmouseover="alert(1)']])
        self.start([js, badcid, http, quote])
        for ev in (js, badcid, http):
            self.assertEqual(self.get("/listing/" + ev["id"])[0], 404)
        _, _, body = self.get("/search")
        self.assertNotIn("javascript:", body)
        self.assertNotIn("http://example.invalid", body)
        self.assertNotIn('"onmouseover', body)
        self.assertIn('href="https://example.invalid/a&quot;onmouseover=&quot;alert(1)"', self.get("/model/hf/lab/evil")[2])
        self.assertEqual(self.api("/api/model/hf/lab/evil")["listing_count"], 1)
        self.assertEqual(self.get("/model/hf/lab/../../etc")[0], 404)
        self.assertEqual(self.get("/model/id/xyz")[0], 404)
        self.assertEqual(self.get("/model/hf/nobody/nothing")[0], 404)

    def test_withdrawn_package_is_never_a_download_link(self):
        keep = hf("lab/tiny", "keep", kind=2003, x="5" * 40)
        gone = hf("lab/tiny", "gone", extra=[["i", "ipfs:" + CID1]], files=[["file", "w.bin", "1000", W2, "weights"]],
                  created_at=T0 + 5)
        w = label("withdrawn", [gone["id"]], pubkey=A, content="wrong files")
        lone = hf("lab/lone", "lone", extra=[["i", "ipfs:" + CID2]])
        w2 = label("withdrawn", [lone["id"]], pubkey=A)
        self.start([keep, gone, w, lone, w2])
        _, _, search = self.get("/search")
        self.assertNotIn(CID1, search)
        self.assertNotIn(CID2, search)
        self.assertNotIn('href="/model/hf/lab/lone"', search)
        self.assertIn("1 withdrawn or replaced model hidden", search)
        _, _, body = self.get("/model/hf/lab/tiny")
        self.assertNotIn("ipfs://" + CID1, body)
        self.assertIn('<h2 id="hidden">Withdrawn or replaced</h2>', body)
        self.assertIn('href="/listing/%s"' % gone["id"], body)
        m = self.api("/api/model/hf/lab/tiny")
        self.assertNotIn(CID1, json.dumps(m["packages"]))
        _, _, body = self.get("/model/hf/lab/lone")
        self.assertIn("Every listing of this model is withdrawn or replaced", body)
        self.assertNotIn('href="ipfs://', body)
        _, _, shown = self.get("/search?show=all")
        self.assertIn('href="/model/hf/lab/lone"', shown)
        self.assertIn('<span class="mark">withdrawn</span>', row_for(shown, "hf/lab/lone"))
        self.assertNotIn(CID2, shown)

    def test_security_warning_shown_before_downloads(self):
        a = hf("lab/risky", "risky", kind=2003, x="5" * 40)
        warn = label("security_warning", [a["id"]], content="pickle payload")
        self.start([a, warn])
        _, _, body = self.get("/model/hf/lab/risky")
        self.assertIn("pickle payload", body)
        self.assertLess(body.index("Security warning (1)"), body.index('id="downloads"'))
        results = self.get("/search")[2]
        self.assertIn('<span class="mark">warning</span>', results)
        self.assertEqual(direct_links(results), [])
        (_, panel), = menus(results)
        self.assertLess(panel.index("pickle payload"), panel.index('href="magnet:'))

    def test_equivalence_label_only_from_trusted_verifier_merges(self):
        a = hf("lab/tiny", "a", kind=2003, x="5" * 40)
        b = hf("lab/tiny", "b", extra=[["i", "ipfs:" + CID1]], files=[["file", "w.bin", "1010", W2, "weights"]])
        eq = label("package_equivalence", [a["id"], b["id"]], pubkey=VER)
        self.start([a, b, eq])
        self.assertEqual(len(self.api("/api/model/hf/lab/tiny")["packages"]), 2)
        self.assertIn("not a trusted verifier", self.get("/model/hf/lab/tiny")[2])
        self.server.shutdown()
        self.server.server_close()
        self.server = None
        self.start([a, b, eq], trusted_verifiers=VER)
        p = self.api("/api/model/hf/lab/tiny")["packages"]
        self.assertEqual(len(p), 1)
        self.assertEqual(p[0]["interchangeable_basis"], "package equivalence label by a verifier this operator trusts")


class HostileSigner(Base):
    port = 18594

    def test_other_signer_cannot_join_package_or_get_a_one_click_link(self):
        good = hf("lab/popular", "popular", kind=2003, x="5" * 40)
        # same repository and an identical complete file list, but a different signer and its own locators
        evil_ipfs = hf("lab/popular", "popular", pubkey=B, extra=[["i", "ipfs:" + CID2]], created_at=T0 + 9)
        evil_tor = hf("lab/popular", "popular", kind=2003, pubkey=B, x="6" * 40, created_at=T0 + 9)
        self.start([good, evil_ipfs, evil_tor])
        m = self.api("/api/model/hf/lab/popular")
        self.assertEqual(m["listing_count"], 3)
        packs = [sorted(l["pubkey"] for l in p["listings"]) for p in m["packages"]]
        self.assertIn([A], packs)  # A's package is never merged with B's
        self.assertNotIn(sorted([A, B]), [sorted(set(x)) for x in packs])
        _, _, search = self.get("/search")
        row = row_for(search, "hf/lab/popular")
        self.assertEqual(direct_links(row), [])  # no option is carried by both signers: menus that name each signer
        (_, mag), (_, ipfs) = menus(row)
        self.assertEqual(re.findall(r"signed by ([0-9a-f]+)", mag), [B[:12], A[:12]])
        self.assertEqual(re.findall(r"signed by ([0-9a-f]+)", ipfs), [B[:12]])
        self.assertNotIn(CID2, mag)
        self.assertIn('href="/model/hf/lab/popular"', row)
        self.assertIn('<span class="mark">2 signers</span>', row)
        self.assertNotIn("varies by signer", row)
        _, _, page = self.get("/model/hf/lab/popular")
        self.assertIn("Listed by 2 different signers", page)
        for key in (A, B):  # every package in the download table names its signer
            self.assertIn('<td><a class="mono" href="/search?author=%s"><bdi>%s</bdi></a></td>' % (key, key[:12]),
                          page[page.index('id="downloads"'):page.index("<summary>Package details</summary>")])
        self.assertLess(page.index("Listed by 2 different signers"), page.index('id="downloads"'))

    def test_only_one_option_from_other_signer_still_not_one_click(self):
        good = hf("lab/popular", "popular", kind=2003, x="5" * 40)
        evil = hf("lab/popular", "popular", pubkey=B, extra=[["i", "ipfs:" + CID2]],
                  files=[["file", "w.bin", "9", W2, "weights"]])
        self.start([good, evil])
        row = row_for(self.get("/search")[2], "hf/lab/popular")
        self.assertEqual(direct_links(row), [])  # each method's only option is carried by one of the two signers
        self.assertEqual([m[0] for m in menus(row)], ["Magnet \u25be", "IPFS \u25be"])
        self.assertIn("signed by %s" % B[:12], menus(row)[1][1])
        self.assertIn('<span class="mark">2 signers</span>', row)

    def test_trusted_label_merges_across_signers(self):
        a = hf("lab/popular", "a", kind=2003, x="5" * 40)
        b = hf("lab/popular", "b", pubkey=B, extra=[["i", "ipfs:" + CID2]])
        eq = label("package_equivalence", [a["id"], b["id"]], pubkey=VER)
        self.start([a, b, eq])
        self.assertEqual(len(self.api("/api/model/hf/lab/popular")["packages"]), 2)
        self.server.shutdown()
        self.server.server_close()
        self.server = None
        self.start([a, b, eq], trusted_verifiers=VER)
        p = self.api("/api/model/hf/lab/popular")["packages"]
        self.assertEqual(len(p), 1)
        self.assertEqual(p[0]["interchangeable_basis"], "package equivalence label by a verifier this operator trusts")
        # merged packages, but each locator is still carried by one signer only: menus, never a plain row link
        self.assertEqual(direct_links(row_for(self.get("/search")[2], "hf/lab/popular")), [])


class SyntheticPaging(Base):
    port = 18593

    def test_grouping_before_pagination(self):
        evs = []
        for i in range(25):
            evs.append(hf("lab/m%02d" % i, "m%02d torrent" % i, kind=2003, x="%040x" % (i + 1), created_at=T0 + i))
            evs.append(hf("lab/m%02d" % i, "m%02d ipfs" % i, extra=[["i", "ipfs:" + CID1]], created_at=T0 + 100 - i,
                          files=[["file", "w.bin", "7", W2, "weights"]]))
        self.start(evs)
        self.assertEqual(self.api("/api/search")["total"], 50)  # record level unchanged
        seen = []
        for page in (1, 2, 3):
            d = self.api("/api/models?sort=recent&page=%d" % page)
            self.assertEqual(d["total"], 25)
            seen += [r["id"] for r in d["results"]]
        self.assertEqual(len(set(seen)), 25)
        self.assertEqual(seen[0], "hf/lab/m00")  # newest listing of the group decides "recent"
        self.assertEqual(self.api("/api/models?q=m07")["total"], 1)
        self.assertEqual(self.api("/api/models?mech=ipfs")["total"], 25)
        self.assertEqual(self.api("/api/models?format=safetensors")["total"], 25)
        _, _, body = self.get("/search?sort=title")
        self.assertIn("Page 1 of 3", body)
        self.assertIn("(25)", body)
        self.assertLess(body.index("/model/hf/lab/m00"), body.index("/model/hf/lab/m01"))


if __name__ == "__main__":
    unittest.main()
