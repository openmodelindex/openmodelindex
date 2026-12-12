"""Offline tests for importer identity, source policy and fresh-pointer fetching.

    python3 -m unittest discover -s node/tests -p 'test_import*.py'

Uses the saved responses in node/importers/tests/fixtures/cache. Every network
call goes to a local fake (FakeOpener); nothing leaves the machine.
"""
import copy
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
IMP = os.path.join(HERE, "..", "importers")
sys.path.insert(0, IMP)
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
import importer_common as C  # noqa: E402
import source_6529 as K  # noqa: E402

CACHE = os.path.join(IMP, "tests", "fixtures", "cache")
COMMIT = "83078487ae701445d746e5cdd9f479d600efa459"
BUMPED = "1" * 40
K_FILES = [K.INDEX, K.TSV] + [K.MANIFEST % n for n in ("vibevoice-1.5b", "whisper-tiny-safetensors", "lfm3-1.7b")]


def put(cache, url, data, fetched_at=1797000000, extra=None):
    d, body, meta = C.Fetcher(cache)._paths(url)
    os.makedirs(d, exist_ok=True)
    with open(body, "wb") as fh:
        fh.write(data)
    info = {"url": url, "fetched_at": fetched_at, "sha256": C.sha256_hex(data), "bytes": len(data)}
    info.update(extra or {})
    with open(meta, "w", encoding="utf-8") as fh:
        json.dump(info, fh)


def bumped_cache(tmp):
    """Copy the fixture cache and add the same 6529 registry files under a second commit."""
    cache = os.path.join(tmp, "cache")
    shutil.copytree(CACHE, cache)
    f = C.Fetcher(cache, offline=True)
    for path in K_FILES:
        put(cache, K.raw_url(BUMPED, path), f.get(K.raw_url(COMMIT, path)))
    info = f.get_json(K.COMMIT_API % (K.REPO, COMMIT))
    info["sha"] = BUMPED
    info["commit"]["committer"]["date"] = "2026-12-12T01:00:00Z"
    put(cache, K.COMMIT_API % (K.REPO, BUMPED), json.dumps(info).encode())
    return cache


def listing_6529(cache, commit, name="vibevoice-1.5b"):
    f = C.Fetcher(cache, offline=True)
    sha, when = K.resolve_commit(f, commit)
    reg = K.Registry(f, sha, when)
    e = next(x for x in reg.entries() if x["name"] == name)
    t, _ = C.build_listing(K.convert(reg, e))
    t["created_at"] = when
    return t


class ContentIdentity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.cache = bumped_cache(cls.tmp)
        cls.a = listing_6529(cls.cache, COMMIT)
        cls.b = listing_6529(cls.cache, BUMPED)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_commit_bump_keeps_identity(self):
        self.assertNotEqual(self.a["content"], self.b["content"])
        self.assertNotEqual(C.fingerprint(self.a), C.fingerprint(self.b))
        self.assertEqual(C.content_identity(self.a), C.content_identity(self.b))

    def test_prose_and_provenance_ignored(self):
        t = copy.deepcopy(self.a)
        t["content"] = "different prose"
        t["created_at"] = 1
        for x in t["tags"]:
            if x[0] == "imported_from":
                x[3] = "https://example.org/other"
            if x[0] == "title":
                x[1] = "Another title"
        t["tags"].append(["e", "f" * 64, "", "supersedes"])
        self.assertEqual(C.content_identity(t), C.content_identity(self.a))

    def test_signed_event_same_as_template(self):
        ev = dict(copy.deepcopy(self.a), id="e" * 64, pubkey="a" * 64, sig="0" * 128)
        self.assertEqual(C.content_identity(ev), C.content_identity(self.a))

    def test_file_order_and_role_ignored(self):
        t = copy.deepcopy(self.a)
        files = [x for x in t["tags"] if x[0] == "file"]
        rest = [x for x in t["tags"] if x[0] != "file"]
        for x in files:
            if len(x) > 4:
                x[4] = "other"
        t["tags"] = rest + list(reversed(files))
        self.assertEqual(C.content_identity(t), C.content_identity(self.a))

    def test_redundant_sha256_index_ignored(self):
        t = copy.deepcopy(self.a)
        self.assertTrue(any(x[0] == "i" and x[1].startswith("sha256:") for x in t["tags"]))
        t["tags"] = [x for x in t["tags"] if not (x[0] == "i" and x[1].startswith("sha256:"))]
        self.assertEqual(C.content_identity(t), C.content_identity(self.a))

    def _changed(self, fn):
        t = copy.deepcopy(self.a)
        fn(t)
        self.assertNotEqual(C.content_identity(t), C.content_identity(self.a))

    def _file(self, t):
        return next(x for x in t["tags"] if x[0] == "file")

    def test_file_hash_change(self):
        self._changed(lambda t: self._file(t).__setitem__(3, "0" * 64))

    def test_file_size_change(self):
        self._changed(lambda t: self._file(t).__setitem__(2, str(int(self._file(t)[2]) + 1)))

    def test_file_path_change(self):
        self._changed(lambda t: self._file(t).__setitem__(1, "renamed/" + self._file(t)[1]))

    def test_file_added(self):
        self._changed(lambda t: t["tags"].append(["file", "extra.txt", "1", "1" * 64]))

    def test_locator_change(self):
        def fn(t):
            for x in t["tags"]:
                if x[0] == "i" and x[1].startswith("ipfs:"):
                    x[1] = "ipfs:bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"
        self._changed(fn)

    def test_torrent_locator_added(self):
        self._changed(lambda t: t["tags"].append(["x", "a" * 40]))

    def test_license_change(self):
        def fn(t):
            for x in t["tags"]:
                if x[0] == "license":
                    x[1] = "MIT" if x[1] != "MIT" else "Apache-2.0"
        self._changed(fn)

    def test_import_key_change(self):
        def fn(t):
            for x in t["tags"]:
                if x[0] == "imported_from":
                    x[2] = x[2].replace("@", "@0")
        self._changed(fn)

    def test_kind_change(self):
        self._changed(lambda t: t.__setitem__("kind", 2003))


if __name__ == "__main__":
    unittest.main()
