#!/usr/bin/env python3
"""Offline checks for the generated documentation site (Python standard library)."""
import importlib.util
from html.parser import HTMLParser
from pathlib import Path
import unittest
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

DOCS = Path(__file__).resolve().parent
SITE = DOCS / "site"
spec = importlib.util.spec_from_file_location("build_site", DOCS / "build-site.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.ids = set()
        self.links = []
        self.resources = []
        self.nav = []
        self.in_nav = False
        self.h1s = 0
        self.scripts = 0
        self.images = []
        self.feed(path.read_text())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.add(attrs["id"])
        if tag == "nav":
            self.in_nav = True
        if tag == "a":
            self.links.append(attrs.get("href", ""))
            if self.in_nav:
                self.nav.append(attrs)
        if tag == "h1":
            self.h1s += 1
        if tag == "script":
            self.scripts += 1
        if tag == "img":
            self.images.append(attrs)
        if "src" in attrs:
            self.resources.append(attrs["src"])
        if tag == "link" and attrs.get("rel") == "stylesheet":
            self.resources.append(attrs["href"])

    def handle_endtag(self, tag):
        if tag == "nav":
            self.in_nav = False


class SiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pages = {p: Page(p) for p in SITE.rglob("*.html")}

    def test_all_registered_pages_exist(self):
        for src, out, _ in build.PAGES:
            self.assertTrue((Path(build.ROOT) / src).is_file(), src)
            self.assertIn(SITE / out, self.pages)

    def test_local_links_and_fragments(self):
        for path, page in self.pages.items():
            for href in page.links + page.resources:
                with self.subTest(page=path.name, href=href):
                    url = urlsplit(href)
                    if url.scheme or url.netloc:
                        continue
                    target = (path.parent / unquote(url.path)).resolve() if url.path else path
                    if target.is_dir():
                        target /= "index.html"
                    self.assertTrue(target.is_relative_to(SITE), href)
                    self.assertTrue(target.is_file(), href)
                    if url.fragment and target in self.pages:
                        self.assertIn(unquote(url.fragment), self.pages[target].ids)

    def test_navigation_and_accessibility(self):
        for path, page in self.pages.items():
            with self.subTest(page=path.name):
                self.assertEqual(page.h1s, 1)
                self.assertIn("main", page.ids)
                self.assertEqual(len(page.nav), 7)
                self.assertEqual(sum(a.get("aria-current") == "page" for a in page.nav), 1)
                self.assertTrue(all(img.get("alt") for img in page.images))
        self.assertEqual([m[2] for m in build.MENU],
                         ["Home", "Search", "How it works", "FAQ", "Run a node",
                          "Documentation", "Source code"])

    def test_support_link_in_every_footer(self):
        for path in self.pages:
            with self.subTest(page=path.name):
                footer = path.read_text().split("<footer>", 1)[1].split("</footer>", 1)[0]
                self.assertIn('<a href="https://piraitebay.com/support">Support</a>', footer)
                self.assertIn("OMI has no central donation address.", footer)

    def test_no_scripts_or_external_resources(self):
        for path, page in self.pages.items():
            self.assertEqual(page.scripts, 0, path)
            self.assertTrue(all(not urlsplit(r).scheme and not r.startswith("//")
                                for r in page.resources), path)

    def test_diagrams_are_accessible_local_svg(self):
        ns = "{http://www.w3.org/2000/svg}"
        for name in ("centralized-discovery.svg", "decentralized-discovery.svg"):
            path = DOCS / "images" / name
            root = ET.parse(path).getroot()
            self.assertIn("viewBox", root.attrib)
            self.assertIsNotNone(root.find(ns + "title"))
            self.assertIsNotNone(root.find(ns + "desc"))
            self.assertEqual((SITE / "images" / name).read_bytes(), path.read_bytes())
            self.assertIsNone(root.find(".//" + ns + "script"))
            # The compact comparison depicts discovery connections, not file
            # transfers. File delivery is explicitly explained in the description
            # and surrounding page, rather than routed through an index.
            self.assertEqual(root.get("role"), "img")
            self.assertEqual(root.get("aria-labelledby"), "title desc")
            self.assertEqual(root.find(ns + "title").get("id"), "title")
            self.assertEqual(root.find(ns + "desc").get("id"), "desc")
            description = root.find(ns + "desc").text.lower()
            self.assertIn("sources", description)
            labels = ["".join(t.itertext()) for t in root.findall(ns + "text")]
            self.assertEqual(labels.count("User"), 3)
            self.assertIn("BitTorrent", labels)
            self.assertIn("IPFS", labels)
            paths = root.findall(ns + "path")
            self.assertFalse(any(p.get("class") == "transfer" for p in paths))
            references = [p for p in paths if p.get("class") == "reference"]
            self.assertEqual(len(references), 2)
            syncs = [p for p in paths if p.get("class") == "sync"]
            if name == "decentralized-discovery.svg":
                self.assertIn("https", description)
                self.assertIn("download directly", description)
                self.assertEqual(labels.count("Local index"), 3)
                self.assertIn("HTTPS", labels)
                self.assertEqual(len(syncs), 1)
                self.assertEqual(syncs[0].get("d").count("M"), 3)
                self.assertIn("stroke-dasharray", root.find(ns + "style").text)
                self.assertIn("Exchange signed metadata", labels)
            else:
                self.assertIn("not through the index", description)
                self.assertIn("Centralized index", labels)
                self.assertIn("Single point of failure", labels)
                self.assertIn("Filecoin", labels)
                self.assertEqual(len(syncs), 0)
        page = self.pages[SITE / "how-it-works.html"]
        self.assertEqual(len(page.images), 2)
        self.assertTrue(all(img.get("class") == "diagram" for img in page.images))
        self.assertIn("not through an OMI node", (SITE / "how-it-works.html").read_text())

    def test_consolidated_explainer_redirect(self):
        redirects = (SITE / "_redirects").read_text()
        self.assertIn("/what-is-omi.html /how-it-works.html 301", redirects)
        self.assertFalse((SITE / "what-is-omi.html").exists())
        self.assertEqual(build.Linker(build.PAGES)("docs/why-open-weights.md",
                         "what-is-omi.md#open-weight-and-open-source-models"),
                         "how-it-works.html#open-weight-and-open-source-models")

    def test_faq_covers_required_questions(self):
        questions = (
            "What is the difference between decentralized storage and decentralized indexing?",
            "Why not just use IPFS or Filecoin?",
            "Why doesn't OMI host model files?",
            "Is OMI a replacement for Hugging Face?",
            "Is pirAItebay the official index?",
            "What happens if pirAItebay or openmodelindex.org disappears?",
            "Can someone remove a model from the network?",
            "Does OMI guarantee that indexed models remain downloadable?",
            "Does OMI verify that models are safe?",
            "Does indexing a model mean its license permits redistribution?",
            "Who decides what gets indexed?",
            "Why Nostr?",
            "Does OMI require cryptocurrency?",
            "How much does running a node cost?",
            "How can I contribute?",
            "How can I financially support OMI?",
        )
        page = self.pages[SITE / "faq.html"]
        for question in questions:
            self.assertIn(build.slug(question), page.ids)
        self.assertEqual((DOCS / "faq.md").read_text().count("\n## "), len(questions))

    def test_stylesheet_and_agent_guide_have_sources(self):
        for src, out in build.RAW_FILES + build.ASSET_FILES:
            self.assertEqual((Path(build.ROOT) / src).read_bytes(),
                             (SITE / out).read_bytes())


if __name__ == "__main__":
    unittest.main()
