"""Tests for reproducible snapshot publishing (omi_snapshot.py). No network, no external tools.

Torrent vectors were produced with libtorrent 2.1.3 (create_torrent, hybrid v1+v2, 1 MiB pieces)
on files whose bytes are bytes(range(256)) repeated and cut to the given length.
"""
import gzip
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
import omi_snapshot as S  # noqa: E402
import omi_validate as V  # noqa: E402

LIBTORRENT_VECTORS = [
    (1, "3476bcf2f4d38c4fb2f5ee9c3870a71e21555fcd", "1220d41415a7bf880a33e14b25cc283d0e12bca022c24743585e0874e948707ed14f"),
    (16385, "e0ef7d9df9dd15cbdef8ca275cc15cbfb90ad3b7", "12208f229cb2dbf53619e184bdabb1751490876d7ee85eaedb7ca81a8753adaae0c1"),
    (1048576, "d403b9f2f00f93ebd34953718ce3e9b79e639523", "1220dbfb45b6a1061d3c1e9ba78745c068953264a211cf48a09476808f206291a837"),
    (1048577, "2abdc81787c40a4055ae7ba0c191cf5da785edbd", "12206ddcd56657d482f1679f985af4b992afa6a8586ae31caaba9711ce78269f7653"),
    (3158073, "11bfd6ef3bb35ff6499fe17b30f6f16f16257dce", "1220f661669bc8b27b951264dd454c1605a007cbe0233901a1117dbc298aaf532d74"),
]
NAMES = {1: "v1.det", 16385: "v2.det", 1048576: "v3.det", 1048577: "v4.det", 3158073: "v5.det"}


def det_bytes(n):
    data = bytes(range(256))
    return (data * (n // 256 + 1))[:n]


class Torrent(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="omi-snap-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_matches_libtorrent(self):
        for size, btih, btmh in LIBTORRENT_VECTORS:
            with self.subTest(size=size):
                path = os.path.join(self.tmp, NAMES[size])
                with open(path, "wb") as fh:
                    fh.write(det_bytes(size))
                _, got1, got2 = S.hybrid_torrent(path, NAMES[size], 1 << 20)
                self.assertEqual(got1, btih)
                self.assertEqual(got2, btmh)

    def test_deterministic_and_minimal(self):
        path = os.path.join(self.tmp, "x.jsonl")
        with open(path, "wb") as fh:
            fh.write(det_bytes(2_000_000))
        a = S.hybrid_torrent(path, "x.jsonl")
        b = S.hybrid_torrent(path, "x.jsonl")
        self.assertEqual(a, b)
        for key in (b"creation date", b"created by", b"announce", b"url-list", b"private", b"source"):
            self.assertNotIn(key, a[0])

    def test_bencode(self):
        self.assertEqual(S.bencode({"b": 1, "a": [b"x", "y"]}), b"d1:al1:x1:ye1:bi1ee")
        with self.assertRaises(TypeError):
            S.bencode(True)


class Publish(unittest.TestCase):
    EVENTS = [{"id": "%064x" % i, "created_at": 1797000000 + (i // 3), "kind": 2003} for i in range(50)]

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="omi-snap-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake_export(self, tmp):
        import hashlib
        body = "".join(json.dumps(e, separators=(",", ":")) + "\n" for e in self.EVENTS).encode()
        path = os.path.join(tmp, "omi-snapshot-x.jsonl")
        with open(path, "wb") as fh:
            fh.write(body)
        return path, {"format": "omi-snapshot-0.2", "profile": "omi-v0.2", "events": len(self.EVENTS),
                      "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(), "order": "created_at,id",
                      "file": "omi-snapshot-x.jsonl", "created_at": 1797000000}

    def run_publish(self, out, **kw):
        return S.publish(self.fake_export, out, "test-node", log=lambda *a: None, **kw)

    def test_two_publishes_are_byte_identical(self):
        a, b = os.path.join(self.tmp, "a"), os.path.join(self.tmp, "b")
        ma, fa = self.run_publish(a, torrent=True, announce_url="https://node.example.org/snapshot")
        mb, fb = self.run_publish(b, torrent=True, announce_url="https://node.example.org/snapshot")
        self.assertEqual([os.path.basename(f) for f in fa], [os.path.basename(f) for f in fb])
        for f in fa:
            name = os.path.basename(f)
            if name.endswith(".manifest.json") or name == "SHA256SUMS":
                continue  # manifest carries created_at by design; SHA256SUMS lists it
            with open(f, "rb") as x, open(os.path.join(b, name), "rb") as y:
                self.assertEqual(x.read(), y.read(), name)
        self.assertEqual(ma["btih"], mb["btih"])
        self.assertTrue(ma["file"].startswith("omi-snapshot-0.2-" + ma["sha256"][:16]))

    def test_gzip_copy_has_no_timestamp_and_matches(self):
        m, files = self.run_publish(os.path.join(self.tmp, "a"))
        gz = [f for f in files if f.endswith(".gz")][0]
        with open(gz, "rb") as fh:
            head = fh.read(10)
        self.assertEqual(head[4:8], b"\0\0\0\0")  # MTIME field is zero
        self.assertEqual(S.sha256_file(gz), m["compressed"]["sha256"])
        with gzip.open(gz, "rb") as fh:
            import hashlib
            self.assertEqual(hashlib.sha256(fh.read()).hexdigest(), m["sha256"])

    def test_sha256sums_cover_every_file(self):
        out = os.path.join(self.tmp, "a")
        _, files = self.run_publish(out, torrent=True)
        with open(os.path.join(out, "SHA256SUMS")) as fh:
            listed = dict(reversed(l.split()) for l in fh if l.strip())
        for f in files:
            if os.path.basename(f) != "SHA256SUMS":
                self.assertEqual(listed[os.path.basename(f)], S.sha256_file(f))

    def test_announcement_template_is_valid_omi(self):
        out = os.path.join(self.tmp, "a")
        m, files = self.run_publish(out, torrent=True, announce_url="https://node.example.org/snapshot")
        tmpl = [f for f in files if f.endswith("announce-template.json")][0]
        with open(tmpl) as fh:
            t = json.load(fh)
        self.assertEqual(V.validate_event(t, template=True), [])
        self.assertEqual(t["kind"], 2003)
        self.assertIn(["x", m["btih"]], t["tags"])
        self.assertIn(["t", "omi-snapshot"], t["tags"])

    def test_announcement_without_torrent_uses_7864(self):
        out = os.path.join(self.tmp, "a")
        _, files = self.run_publish(out, announce_url="https://node.example.org/snapshot")
        with open([f for f in files if f.endswith("announce-template.json")][0]) as fh:
            t = json.load(fh)
        self.assertEqual(t["kind"], V.KIND_LISTING)
        self.assertEqual(V.validate_event(t, template=True), [])

    def test_refuses_non_canonical_export(self):
        def bad(tmp):
            p, m = self.fake_export(tmp)
            m["order"] = "insertion"
            return p, m
        with self.assertRaises(S.SnapshotError):
            S.publish(bad, os.path.join(self.tmp, "a"), "n", log=lambda *a: None)

    def test_optional_tools_report_clearly_when_missing(self):
        old = os.environ.get("PATH")
        os.environ["PATH"] = self.tmp
        try:
            for kw in ({"ipfs": True}, {"ots": True}, {"github_release": "snap-1"}):
                with self.subTest(kw=kw), self.assertRaises(S.SnapshotError):
                    self.run_publish(os.path.join(self.tmp, "c%d" % len(kw)), **kw)
        finally:
            os.environ["PATH"] = old


if __name__ == "__main__":
    unittest.main()
