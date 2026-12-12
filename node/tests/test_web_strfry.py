"""omi_web against a real node: strfry relay, nak signing, omi CLI.

    OMI_STRFRY=/path/strfry OMI_NAK=/path/nak python3 -m unittest node/tests/test_web_strfry.py

Skipped when strfry or nak cannot be found (OMI_STRFRY/OMI_NAK or PATH).
Relay port 18590, HTTP port 18587.
"""
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = os.path.join(HERE, "..")
sys.path.insert(0, os.path.join(NODE, "lib"))
import omi_web as W  # noqa: E402

STRFRY = os.environ.get("OMI_STRFRY") or shutil.which("strfry")
NAK = os.environ.get("OMI_NAK") or shutil.which("nak")
RELAY_PORT = 18590
HTTP_PORT = 18587


@unittest.skipUnless(STRFRY and NAK, "strfry and nak are required (set OMI_STRFRY and OMI_NAK)")
class RealNode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="omi-web-strfry-")
        cls.home = os.path.join(cls.tmp, "node")
        cls.env = dict(os.environ, OMI_STRFRY=STRFRY, OMI_NAK=NAK)
        cls.omi("init", "--name", "web-test-node", "--port", str(RELAY_PORT))
        cls.omi("key", "new")
        cls.omi("start")

    @classmethod
    def tearDownClass(cls):
        try:
            cls.omi("stop")
        finally:
            shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def omi(cls, *args, input=None, check=True):
        r = subprocess.run([sys.executable, os.path.join(NODE, "bin", "omi"), "--home", cls.home] + list(args),
                           input=input or "", capture_output=True, text=True, env=cls.env, timeout=120)
        if check and r.returncode != 0:
            raise AssertionError("omi %s failed: %s %s" % (args, r.stdout, r.stderr))
        return r.stdout + r.stderr

    def publish(self, tmpl):
        out = self.omi("publish", "-", input=json.dumps(tmpl))
        m = re.search(r"published ([0-9a-f]{64})", out)
        self.assertTrue(m, out)
        return m.group(1)

    def get(self, path):
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d%s" % (HTTP_PORT, path), timeout=10) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_end_to_end(self):
        ids = []
        for name in ("listing-torrent.json", "listing-ipfs.json"):
            with open(os.path.join(NODE, "examples", name), encoding="utf-8") as fh:
                ids.append(self.publish(json.load(fh)))
        with open(os.path.join(NODE, "examples", "listing-torrent.json"), encoding="utf-8") as fh:
            hostile = json.load(fh)
        for t in hostile["tags"]:
            if t[0] == "title":
                t[1] = '<script>alert("x")</script> hostile'
            if t[0] == "x":
                t[1] = "9" * 40
        hostile_id = self.publish(hostile)
        withdraw = {"kind": 1985, "content": "withdrawn in test", "tags": [
            ["t", "omi-v0.2"], ["L", "org.openmodelindex"], ["l", "withdrawn", "org.openmodelindex"], ["e", ids[0]],
            ["result", "confirmed"], ["observed_at", "1797000000"], ["method", "author decision"]]}
        self.publish(withdraw)

        cfg = W.load_config(self.home, None, {"port": HTTP_PORT, "access_log": "false", "reconcile_seconds": 3600})
        server, proj = W.build(cfg)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            self.assertTrue(proj.refresh().startswith("full"))
            data = json.loads(self.get("/api/search?show=all")[1])
            self.assertEqual(data["total"], 3)
            data = json.loads(self.get("/api/search")[1])
            self.assertEqual(sorted(r["id"] for r in data["results"]), sorted([ids[1], hostile_id]))
            st, body = self.get("/listing/" + ids[0])
            self.assertIn(b"Withdrawn by its author", body)
            st, body = self.get("/listing/" + hostile_id)
            self.assertEqual(body.count(b"<script"), 1)
            self.assertIn(b"&lt;script&gt;", body)
            # related: both examples declare the same weight digest; no equivalence claim exists
            d = json.loads(self.get("/api/listing/" + ids[1])[1])
            self.assertIn(ids[0], [r["id"] for r in d["related"]])
            self.assertEqual(d["equivalence"], [])
            # NIP-11 from the running relay
            st, body = self.get("/about")
            self.assertIn(b"web-test-node", body)
            self.assertIn(b"Supported NIPs", body)
            # new event: incremental pass
            more = dict(hostile)
            more["tags"] = [t if t[0] != "x" else ["x", "8" * 40] for t in hostile["tags"]]
            new_id = self.publish(more)
            self.assertIn("incremental (+1)", proj.refresh())
            self.assertEqual(self.get("/listing/" + new_id)[0], 200)
            # operator removal
            self.omi("remove", hostile_id, "--reason", "test")
            proj.refresh()
            self.assertEqual(self.get("/listing/" + hostile_id)[0], 404)
            self.assertIn("incremental (+0)", proj.refresh())
            # snapshot published by the node and served by the web app
            self.omi("export", "--gzip")
            st, body = self.get("/snapshot")
            self.assertEqual(st, 200)
            names = re.findall(rb'/snapshot/files/(omi-snapshot-[0-9TZ]+\.(?:jsonl\.gz|manifest\.json))"', body)
            self.assertEqual(len(set(names)), 2, body[:2000])
            files = {n.decode(): self.get("/snapshot/files/" + n.decode())[1] for n in set(names)}
            manifest = json.loads(next(v for k, v in files.items() if k.endswith(".json")))
            raw = gzip.decompress(next(v for k, v in files.items() if k.endswith(".gz")))
            self.assertEqual(hashlib.sha256(raw).hexdigest(), manifest["sha256"])
            self.assertEqual(len(raw.splitlines()), manifest["events"])
        finally:
            server.shutdown()
            server.server_close()
            proj.stop()

    def test_rebuild_command(self):
        r = subprocess.run([sys.executable, os.path.join(NODE, "bin", "omi-web"), "--home", self.home, "--rebuild",
                            "--search-db", os.path.join(self.tmp, "rebuild.db")],
                           capture_output=True, text=True, env=self.env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("full", r.stdout)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "rebuild.db")))


if __name__ == "__main__":
    unittest.main()
