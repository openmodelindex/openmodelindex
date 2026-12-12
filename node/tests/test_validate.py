"""Unit tests for omi_validate against the signed fixtures.

    python3 -m unittest discover -s node/tests -p 'test_*.py'

Requires `nak` on PATH (or OMI_NAK) for the signature-layer cases.
"""
import json
import os
import shutil
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
import omi_validate as V  # noqa: E402

FIX = os.path.join(HERE, "..", "fixtures")
NAK = os.environ.get("OMI_NAK") or shutil.which("nak")


def load():
    with open(os.path.join(FIX, "expected.json"), encoding="utf-8") as fh:
        exp = json.load(fh)
    with open(os.path.join(FIX, "events.jsonl"), encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    return list(zip(exp["names"], lines)), exp["cases"]


def nak_ok(line):
    r = subprocess.run([NAK, "verify"], input=line + "\n", capture_output=True, text=True)
    return r.returncode == 0 and not r.stderr.strip()


class Fixtures(unittest.TestCase):
    def test_every_fixture(self):
        pairs, cases = load()
        self.assertGreaterEqual(len(pairs), 50)
        for name, line in pairs:
            c = cases[name]
            with self.subTest(name):
                if c["layer"] == "json":
                    with self.assertRaises(ValueError):
                        V.parse_event_json(line)
                    continue
                ev = V.parse_event_json(line)
                self.assertEqual(ev["id"], c["id"])
                problems = V.validate_event(ev)
                if c["valid"] or c["layer"] in ("signature", "relay"):
                    self.assertEqual(problems, [], "unexpected profile problems")
                else:
                    self.assertTrue(problems, "profile accepted an invalid fixture")
                    self.assertTrue(any(c["reason"] in p for p in problems), "reason %r not in %r" % (c["reason"], problems))
                if NAK and c["layer"] != "json":
                    self.assertEqual(nak_ok(line), c["layer"] != "signature", "signature check disagrees")

    def test_valid_fixture_count(self):
        _, cases = load()
        kinds = {}
        pairs, _ = load()
        for name, line in pairs:
            if cases[name]["valid"]:
                k = json.loads(line)["kind"]
                kinds[k] = kinds.get(k, 0) + 1
        self.assertTrue(kinds.get(2003) and kinds.get(7864) and kinds.get(1985), kinds)


class Primitives(unittest.TestCase):
    def test_cid(self):
        self.assertEqual(V.parse_cid("bafybeidmhdaoh23qj4qswhxvofzf4ecdoiwktyoiu6yx2nwzz52kstapua")[1], 0x12)
        self.assertEqual(V.parse_cid("bafkreid73rkfjtrh7bwhxhc6zg4ls3gvglqkjqexvgm2clv4r4kkh6r6wa")[0], 0x55)
        for bad in ("QmYwAPJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWnPbdG", "BAFYBEIDMHDAOH23QJ4QSWHXVOFZF4ECDOIWKTYOIU6YX2NWZZ52KSTAPUA",
                    "bafybeidmhdaoh23qj4qswhxvofzf4ecdoiwktyoiu6yx2nwzz52kstapu", "zdj7W", "b" + "a" * 60):
            with self.assertRaises(ValueError, msg=bad):
                V.parse_cid(bad)

    def test_cidv0_normalization(self):
        # Example pair from the IPFS documentation (docs.ipfs.tech, "Content addressing").
        self.assertEqual(V.cidv0_to_v1("QmbWqxBEKC3P8tqsKc98xmWNzrzDtRLMiMPL8wBuTGsMnR"),
                         "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi")
        with self.assertRaises(ValueError):
            V.cidv0_to_v1("QmNotAValidCid")

    def test_https(self):
        self.assertIsNone(V.check_https("https://example.org/a?b=c"))
        for bad in ("http://example.org", "https://", "https://u@example.org", "https://example.org/\x00",
                    "https://example.org/a b", "file:///etc/passwd", "https://example.org:99999/"):
            self.assertIsNotNone(V.check_https(bad), bad)

    def test_paths(self):
        self.assertIsNone(V.check_file_path("dir/model.safetensors"))
        for bad in ("/abs", "a/../b", "a\\b", "a//b", "./a", "a/\x01"):
            self.assertIsNotNone(V.check_file_path(bad), bad)

    def test_strict_json(self):
        with self.assertRaises(ValueError):
            V.parse_event_json('{"a":1,"a":2}')
        with self.assertRaises(ValueError):
            V.parse_event_json('{"a":NaN}')
        with self.assertRaises(ValueError):
            V.parse_event_json("x" * (70 * 1024))

    def test_template_mode(self):
        tmpl = {"kind": 7864, "content": "", "tags": [["t", "omi-v0.2"], ["title", "t"], ["publisher", "p"],
                ["r", "https://e.invalid/"], ["revision", "1"], ["license", "MIT"], ["license_url", "https://e.invalid/l"],
                ["format", "gguf"], ["size", "1"], ["download", "https://e.invalid/f"]]}
        self.assertEqual(V.validate_event(tmpl, template=True), [])
        self.assertTrue(any("missing field" in p for p in V.validate_event(dict(tmpl, created_at=1))))

    def test_locators_never_include_untrusted_params(self):
        ev = {"kind": 2003, "tags": [["x", "1" * 40], ["tracker", "udp://evil:1"], ["i", "btmh:1220" + "2" * 64],
                                     ["i", "ipfs:bafybeidmhdaoh23qj4qswhxvofzf4ecdoiwktyoiu6yx2nwzz52kstapua"],
                                     ["download", "javascript:alert(1)"]]}
        locs = V.locators(ev)
        self.assertEqual(locs[0], "magnet:?xt=urn:btih:" + "1" * 40 + "&xt=urn:btmh:1220" + "2" * 64)
        self.assertEqual(len(locs), 2)
        self.assertNotIn("evil", " ".join(locs))


if __name__ == "__main__":
    unittest.main()
