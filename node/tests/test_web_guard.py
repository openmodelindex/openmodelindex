"""Guard: the web UI code must not name anything from the catalog.

    python3 -m unittest discover -s node/tests -p 'test_web_guard.py'

Every archive or source name, publisher and model owner and name in catalog/ (and in its copy,
fixtures/web/catalog-initial-listings.jsonl) is collected from those files themselves, then searched for in
node/lib/omi_web.py and node/web/static/style.css outside comments and docstrings. No 64-hex literal (a listing
id or signer key) may appear there either. The pages must work for any catalog. The only exception is the
upstream host table, which names the repository hosts it knows. Skipped in the installed package, which has no
catalog/ folder.
"""
import glob
import io
import json
import os
import re
import tokenize
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
CATALOG = os.path.join(REPO, "catalog")
WEB = os.path.join(REPO, "node", "lib", "omi_web.py")
CSS = os.path.join(REPO, "node", "web", "static", "style.css")
sys.path.insert(0, os.path.join(REPO, "node", "lib"))
import omi_web as W  # noqa: E402
SIGNED_COPY = os.path.join(HERE, "fixtures", "web", "catalog-initial-listings.jsonl")  # the catalog as signed events
MIN_NAME = 4  # shorter names ("t5") are ordinary words or code fragments
REPO_URL = re.compile(r"^https://[^/]+/([^/]+)/([^/?#]+)")


def catalog_terms():
    """(kind, term) pairs taken from the catalog files."""
    terms = set()
    paths = glob.glob(os.path.join(CATALOG, "**", "*.jsonl"), recursive=True) + [SIGNED_COPY]
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                ev = json.loads(line)
                if ev.get("id"):
                    terms.add(("listing id", ev["id"]))
                if ev.get("pubkey"):
                    terms.add(("signer key", ev["pubkey"]))
                if isinstance(ev.get("key"), str) and ":" in ev["key"]:
                    terms.add(("source", ev["key"].split(":", 1)[0]))
                for t in ev.get("tags", []):
                    if len(t) > 1 and t[0] == "imported_from":
                        terms.add(("archive", t[1]))
                    if len(t) > 1 and t[0] == "r":
                        m = REPO_URL.match(t[1])
                        if m:
                            terms.add(("model owner", m.group(1)))
                            terms.add(("model name", m.group(2)))
                    if len(t) > 1 and t[0] == "publisher":
                        terms.add(("publisher", t[1]))
    for path in glob.glob(os.path.join(CATALOG, "*.json")):
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        for k in (data if isinstance(data, dict) else {}):
            if k not in ("comment", "counts", "importer", "notes", "rejected", "related_packages", "review_reasons",
                         "sources"):
                terms.add(("source", k))
        for k in (data.get("sources") or {}) if isinstance(data, dict) and isinstance(data.get("sources"), dict) else ():
            terms.add(("source", k))
    return {(k, t) for k, t in terms if isinstance(t, str) and (len(t) >= MIN_NAME or (k == "archive" and t))}


def python_code(path):
    """The source without comments and docstrings."""
    with open(path, encoding="utf-8") as fh:
        src = fh.read()
    out, prev = [], tokenize.INDENT
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type == tokenize.COMMENT:
            continue
        if tok.type == tokenize.STRING and prev in (tokenize.INDENT, tokenize.NEWLINE, tokenize.DEDENT, tokenize.NL):
            prev = tok.type
            continue  # a docstring or bare string statement
        if tok.type not in (tokenize.NL, tokenize.COMMENT):
            prev = tok.type
        elif tok.type == tokenize.NL:
            prev = tokenize.NL
        out.append(tok.string)
    return "\n".join(out)


def css_code(path):
    with open(path, encoding="utf-8") as fh:
        return re.sub(r"/\*.*?\*/", "", fh.read(), flags=re.S)


@unittest.skipUnless(os.path.isdir(CATALOG), "catalog/ not present (installed package)")
class NoCatalogNamesInCode(unittest.TestCase):

    def test_terms_were_found(self):
        kinds = {k for k, _ in catalog_terms()}
        for k in ("source", "archive", "model owner", "model name", "publisher"):
            self.assertIn(k, kinds)

    def test_no_event_ids_or_keys_in_code(self):
        # The catalog files are unsigned templates (ids and keys appear when a node signs them), so any 64-hex
        # literal in code would be a listing id, signer key or digest tied to particular data.
        for path, text in ((WEB, python_code(WEB)), (CSS, css_code(CSS))):
            self.assertEqual(re.findall(r"(?<![0-9a-fA-F])[0-9a-fA-F]{64}(?![0-9a-fA-F])", text), [], path)

    def test_web_code_names_nothing_from_the_catalog(self):
        # The one deliberate exception: the upstream host table names the repository hosts it knows.
        # A source id may equal the repository host's first label (e.g. huggingface).
        allowed = {x for u in W.UPSTREAM_HOSTS for x in (u["name"], u["host"], u["host"].split(".")[0])}
        code = {WEB: python_code(WEB), CSS: css_code(CSS)}
        found = []
        for kind, term in sorted(catalog_terms()):
            if term in allowed:
                continue
            pat = re.compile(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(term))
            for path, text in code.items():
                if pat.search(text):
                    found.append("%s %r in %s" % (kind, term, os.path.basename(path)))
        self.assertEqual(found, [])



class LicenseTextTest(unittest.TestCase):
    def test_noassertion_is_shown_as_unknown(self):
        self.assertEqual(W.license_text("NOASSERTION"), "unknown")
        self.assertEqual(W.license_text(""), "unknown")
        self.assertEqual(W.license_text(None), "unknown")
        self.assertEqual(W.license_text("apache-2.0"), "apache-2.0")


if __name__ == "__main__":
    unittest.main()
