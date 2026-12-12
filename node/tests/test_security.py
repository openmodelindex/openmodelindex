"""Security and reliability regression tests that need no relay.

    python3 -m unittest discover -s node/tests -p 'test_*.py'

strfry is replaced by a small fake (written into a temporary directory) whose
output is scripted per test, so that sync and export parsing can be tested
against incomplete, hostile or unexpected output. Tests that need a real relay
live in tests/security/ and are run separately.
"""
import argparse
import base64
import gzip
import io
import json
import os
import random
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
import omi_validate as V  # noqa: E402
import omi_cli as C  # noqa: E402

FIX = os.path.join(HERE, "..", "fixtures")

FAKE_STRFRY = r'''#!/usr/bin/env python3
import json, os, sys, time
conf = [a for a in sys.argv[1:] if a.startswith("--config=")][0][len("--config="):]
args = [a for a in sys.argv[1:] if not a.startswith("--config=")]
with open(os.path.join(os.path.dirname(conf), "fake.json")) as fh:
    plan = json.load(fh)
key = args[0]
if key == "sync" and "--print-missing" in args:
    key = "missing"
step = plan.get(key, {})
calls = os.path.join(os.path.dirname(conf), "calls-" + key)
n = int(open(calls).read()) if os.path.exists(calls) else 0
open(calls, "w").write(str(n + 1))
if isinstance(step, list):
    step = step[min(n, len(step) - 1)]
time.sleep(step.get("sleep", 0))
for line in step.get("stdout", []):
    sys.stdout.write(line + "\n")
for line in step.get("stderr", []):
    sys.stderr.write(line + "\n")
if step.get("big"):
    sys.stderr.write("x" * step["big"] + "\n")
sys.stdout.flush(); sys.stderr.flush()
sys.exit(step.get("rc", 0))
'''

ID = lambda c: c * 64  # noqa: E731
LOG = "2026-12-12 10:00:00.000 (   0.010s) [main thread     ]INFO| "
OK_SYNC = [LOG + "Connected to ws://127.0.0.1:1 (127.0.0.1)", LOG + "Set reconcile complete. Have 0 need 2",
           "2026-12-12 10:00:00.000 (   0.010s) [Writer          ]INFO| Writer: added: 2 dups: 0 replaced: 0 deleted: 0",
           "2026-12-12 10:00:00.000 (   0.010s) [Writer          ]INFO| Writer: added: 0 dups: 0 replaced: 0 deleted: 0"]
OK_MISSING = [LOG + "Set reconcile complete. Have 0 need 0"]


class FakeNode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="omi-sec-")
        self.home = os.path.join(self.tmp, "home")
        fake = os.path.join(self.tmp, "strfry")
        with open(fake, "w") as fh:
            fh.write(FAKE_STRFRY.replace("/usr/bin/env python3", sys.executable))
        os.chmod(fake, 0o755)
        self.env = mock.patch.dict(os.environ, {"OMI_STRFRY": fake})
        self.env.start()
        self.quiet = mock.patch("sys.stdout", new_callable=io.StringIO)
        self.quiet.start()
        C.cmd_init(C.Node(self.home), argparse.Namespace(name="t", bind="127.0.0.1", port=18190))
        self.node = C.Node(self.home)

    def tearDown(self):
        self.quiet.stop()
        self.env.stop()
        C._stopping.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def plan(self, **kw):
        for f in os.listdir(self.home):
            if f.startswith("calls-"):
                os.remove(os.path.join(self.home, f))
        with open(os.path.join(self.home, "fake.json"), "w") as fh:
            json.dump(kw, fh)


class SyncOutputParsing(FakeNode):
    URL = "ws://127.0.0.1:18191"

    def test_complete(self):
        self.plan(sync={"stderr": OK_SYNC}, missing={"stderr": OK_MISSING})
        r = C.sync_peer(self.node, self.URL)
        self.assertEqual(r["status"], "complete", r)
        self.assertEqual((r["need"], r["added"]), (2, 2))

    def test_exit0_without_reconcile_line_is_failure(self):
        self.plan(sync={"stderr": [OK_SYNC[0], OK_SYNC[2]]}, missing={"stderr": OK_MISSING})
        r = C.sync_peer(self.node, self.URL)
        self.assertEqual(r["status"], "failed")
        self.assertIn("reconciliation", r["error"])

    def test_exit0_without_writer_flush_is_failure(self):
        self.plan(sync={"stderr": OK_SYNC[:2]}, missing={"stderr": OK_MISSING})
        r = C.sync_peer(self.node, self.URL)
        self.assertEqual(r["status"], "failed")
        self.assertIn("writer", r["error"])

    def test_neg_err_reported(self):
        self.plan(sync={"stderr": [OK_SYNC[0], LOG.replace("INFO", " ERR") + 'Got NEG-ERR response from relay: ["NEG-ERR","N","blocked: too many query results"]'], "rc": 1})
        r = C.sync_peer(self.node, self.URL)
        self.assertEqual(r["status"], "failed")
        self.assertIn("NEG-ERR", r["error"])

    def test_nonzero_exit_after_reconcile_is_not_success(self):
        self.plan(sync={"stderr": OK_SYNC[:2] + [LOG + "Websocket connection error"], "rc": 1})
        r = C.sync_peer(self.node, self.URL)
        self.assertNotIn("complete", r["status"])
        self.assertIn("Websocket connection error", r["error"])

    def test_unreachable_peer_error_text(self):
        self.plan(sync={"stderr": [LOG + "Attempting to connect to x", LOG + "Websocket connection error"], "rc": 1})
        r = C.sync_peer(self.node, self.URL)
        self.assertEqual(r["status"], "failed")
        self.assertIn("connection error", r["error"])

    def test_timeout_kills_and_fails(self):
        self.node.cp.set("sync", "timeout", "1")
        self.plan(sync={"sleep": 30, "stderr": OK_SYNC})
        t = time.time()
        r = C.sync_peer(self.node, self.URL)
        self.assertLess(time.time() - t, 10)
        self.assertEqual(r["status"], "failed")
        self.assertIn("timed out", r["error"])

    def test_disk_full_writes_are_partial(self):
        bad = LOG + "[1] write policy blocked event %s: Write error: mdb_txn_commit: MDB_MAP_FULL" % ID("a")
        self.plan(sync={"stderr": OK_SYNC + [bad]}, missing={"stderr": OK_MISSING})
        self.assertEqual(C.sync_peer(self.node, self.URL)["status"], "partial")

    def test_unexplained_difference_is_partial(self):
        self.plan(sync={"stderr": OK_SYNC}, missing={"stdout": ["need," + ID("b")], "stderr": OK_MISSING})
        r = C.sync_peer(self.node, self.URL)
        self.assertEqual(r["status"], "partial")

    def test_policy_difference(self):
        rej = LOG + "Unable to upload event %s: blocked: author not accepted" % ID("c")
        self.plan(sync={"stderr": OK_SYNC + [rej]}, missing={"stdout": ["have," + ID("c")], "stderr": OK_MISSING})
        self.assertEqual(C.sync_peer(self.node, self.URL)["status"], "complete-with-policy-differences")

    def test_huge_output_line_is_bounded(self):
        self.plan(sync={"stderr": OK_SYNC, "big": 20 << 20}, missing={"stderr": OK_MISSING})
        self.assertEqual(C.sync_peer(self.node, self.URL)["status"], "complete")

    def test_peer_url_cannot_inject_options(self):
        r = C.sync_peer(self.node, "--dir=down")
        self.assertEqual(r["status"], "failed")
        with self.assertRaises(C.OmiError):
            C.check_peer_url("--filter={}", False)
        with self.assertRaises(C.OmiError):
            C.check_peer_url("ws://127.0.0.1:1/\x1b[31m", False)


class Locks(FakeNode):
    def test_second_sync_refused(self):
        lock = self.node.p("state", "sync.lock")
        with C.file_lock(lock, "another `omi sync`"):
            code = ("import sys; sys.path.insert(0, %r); import omi_cli as C\n"
                    "try:\n    C.file_lock(%r, 'x').__enter__()\nexcept C.OmiError as e:\n    print('refused', e)\n"
                    % (os.path.join(HERE, "..", "lib"), lock))
            out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout
        self.assertIn("refused", out)
        self.assertIn(str(os.getpid()), out)
        with C.file_lock(lock, "again"):  # released after use
            pass

    def test_stale_pid_file_is_ignored(self):
        with open(self.node.p("state", "relay.pid"), "w") as fh:
            fh.write(str(os.getpid()))  # a live process that is not this node's strfry
        self.assertIsNone(self.node.pid())


class Keys(FakeNode):
    def test_key_created_exclusively_and_private(self):
        path = self.node.p("keys", "author.key")
        C._create_new(path, ID("1") + "\n", 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with self.assertRaises(C.OmiError):
            C._create_new(path, ID("2") + "\n", 0o600)
        self.assertEqual(open(path).read().strip(), ID("1"))
        self.assertEqual([f for f in os.listdir(self.node.p("keys")) if f.startswith(".tmp")], [])

    def test_child_env_has_no_secrets(self):
        with mock.patch.dict(os.environ, {"NOSTR_SECRET_KEY": "s", "AWS_SECRET_ACCESS_KEY": "s", "HTTPS_PROXY": "x"}):
            env = C.child_env()
        self.assertFalse({"NOSTR_SECRET_KEY", "AWS_SECRET_ACCESS_KEY", "HTTPS_PROXY"} & set(env))
        self.assertIn("PATH", env)

    def test_home_and_logs_private(self):
        self.assertEqual(stat.S_IMODE(os.stat(self.home).st_mode), 0o700)
        for d in ("keys", "logs", "state"):
            self.assertEqual(stat.S_IMODE(os.stat(self.node.p(d)).st_mode) & 0o077, 0, d)


class Logs(FakeNode):
    def write_log(self, text):
        with open(self.node.p("logs", "relay.log"), "a") as fh:
            fh.write(text)

    def test_retention(self):
        day = 86400
        t0 = time.time()
        C.maintain_logs(self.node, now=t0)  # no log yet: starts the clock
        self.write_log("Connect from 192.0.2.1\n")
        C.maintain_logs(self.node, now=t0 + 1 * day)
        self.assertIn("192.0.2.1", open(self.node.p("logs", "relay.log")).read())
        C.maintain_logs(self.node, now=t0 + 4 * day)  # half of 7 days passed: rotate
        self.assertEqual(open(self.node.p("logs", "relay.log")).read(), "")
        self.assertIn("192.0.2.1", open(self.node.p("logs", "relay.log.1")).read())
        self.write_log("Connect from 192.0.2.2\n")
        C.maintain_logs(self.node, now=t0 + 7.6 * day)  # next rotation drops the oldest
        self.assertNotIn("192.0.2.1", open(self.node.p("logs", "relay.log.1")).read())
        C.maintain_logs(self.node, now=t0 + 30 * day)  # long gap: everything is past retention
        self.assertFalse(os.path.exists(self.node.p("logs", "relay.log.1")))
        self.assertEqual(open(self.node.p("logs", "relay.log")).read(), "")

    def test_size_rotation_and_zero_retention(self):
        self.node.cp.set("logs", "max_bytes", "10")
        C.maintain_logs(self.node)
        self.write_log("y" * 100)
        C.maintain_logs(self.node)
        self.assertTrue(os.path.exists(self.node.p("logs", "relay.log.1")))
        self.node.cp.set("logs", "retention_days", "0")
        C.maintain_logs(self.node)
        self.assertFalse(os.path.exists(self.node.p("logs", "relay.log.1")))


def _events(n, same_second=False):
    out = []
    for i in range(n):
        ts = 1700000000 if same_second else 1700000000 + i // 3
        eid = "%064x" % random.Random(i).getrandbits(256)
        out.append(json.dumps({"id": eid, "pubkey": ID("e"), "created_at": ts, "kind": 2003, "tags": [], "content": "",
                               "sig": "0" * 128}, separators=(",", ":")))
    return out


class Snapshots(FakeNode):
    def export(self, gz):
        out = tempfile.mkdtemp(dir=self.tmp)
        C.cmd_export(self.node, argparse.Namespace(out=out, gzip=gz))
        files = os.listdir(out)
        snap = [f for f in files if not f.endswith(".manifest.json")][0]
        with open(os.path.join(out, snap), "rb") as fh:
            data = fh.read()
        with open(os.path.join(out, [f for f in files if f.endswith(".manifest.json")][0])) as fh:
            man = json.load(fh)
        return data, man

    def test_reproducible_export(self):
        evs = _events(50)
        # strfry walks its created_at index; ties come out in insertion order, which differs between nodes.
        a = sorted(evs, key=lambda l: (json.loads(l)["created_at"], l[::-1]))
        b = sorted(evs, key=lambda l: (json.loads(l)["created_at"], l))
        for gz in (False, True):
            self.plan(export={"stdout": a})
            d1, m1 = self.export(gz)
            self.plan(export={"stdout": b})
            d2, m2 = self.export(gz)
            self.assertEqual(d1, d2, "two exports of the same event set differ (gzip=%s)" % gz)
            self.assertEqual(m1["sha256"], m2["sha256"])
            self.assertEqual(m1["order"], "created_at,id")
        lines = gzip.decompress(d1).decode().splitlines()
        keys = [(json.loads(l)["created_at"], json.loads(l)["id"]) for l in lines]
        self.assertEqual(keys, sorted(keys))

    def test_canonical_order_spills_large_runs(self):
        evs = [l.encode() + b"\n" for l in _events(300, same_second=True)]
        random.Random(1).shuffle(evs)
        got = list(C.canonical_order(iter(evs), self.tmp, run_limit=2000))
        self.assertEqual(got, sorted(evs, key=lambda l: json.loads(l)["id"]))
        with self.assertRaises(C.OmiError):
            list(C.canonical_order(iter([evs[0].replace(b"1700000000", b"1700000005"), evs[1]]), self.tmp))

    def test_export_refuses_when_disk_low(self):
        self.plan(export={"stdout": _events(5)})
        with mock.patch.object(C, "free_bytes", return_value=100):
            with self.assertRaises(C.OmiError) as cm:
                C.cmd_export(self.node, argparse.Namespace(out=os.path.join(self.tmp, "s2"), gzip=False))
        self.assertIn("disk space", str(cm.exception))
        self.assertEqual(os.listdir(os.path.join(self.tmp, "s2")), [])

    def test_export_failure_leaves_no_partial(self):
        self.plan(export={"stdout": _events(5), "rc": 1})
        out = os.path.join(self.tmp, "s3")
        with self.assertRaises(C.OmiError):
            C.cmd_export(self.node, argparse.Namespace(out=out, gzip=True))
        self.assertEqual(os.listdir(out), [])

    def test_exclusive_create_does_not_follow_symlink(self):
        victim = os.path.join(self.tmp, "victim")
        open(victim, "w").write("keep")
        link = os.path.join(self.tmp, "link")
        os.symlink(victim, link)
        with self.assertRaises(OSError):
            C._exclusive(link)
        self.assertEqual(open(victim).read(), "keep")

    def test_gzip_bomb_refused_while_streaming(self):
        p = os.path.join(self.tmp, "bomb.gz")
        with gzip.open(p, "wb") as fh:
            for _ in range(64):
                fh.write(b"\n" * (1 << 20))
        with self.assertRaises(C.OmiError) as cm:
            for _ in C._open_snapshot(p, 1 << 40, max_ratio=50):
                pass
        self.assertIn("expands", str(cm.exception))

    def test_truncated_gzip_is_clean_error(self):
        p = os.path.join(self.tmp, "t.gz")
        data = gzip.compress(("\n".join(_events(200)) + "\n").encode())
        open(p, "wb").write(data[:len(data) // 2])
        with self.assertRaises(C.OmiError):
            list(C._open_snapshot(p, 1 << 40))

    def test_max_bytes_enforced_while_streaming(self):
        p = os.path.join(self.tmp, "s.jsonl")
        open(p, "w").write("\n".join(_events(100)) + "\n")
        with self.assertRaises(C.OmiError):
            for _ in C._open_snapshot(p, 5000):
                pass

    def test_manifest_types_strict(self):
        p = os.path.join(self.tmp, "m.json")
        for bad in ({"format": C.SNAPSHOT_FORMAT, "events": True, "bytes": 1, "sha256": ID("a")},
                    {"format": C.SNAPSHOT_FORMAT, "events": 1, "bytes": "1", "sha256": ID("a")},
                    {"format": "other"}):
            open(p, "w").write(json.dumps(bad))
            with self.assertRaises((C.OmiError, ValueError)):
                C._read_manifest(p)
        open(p, "w").write(" " * (2 << 20))
        with self.assertRaises(ValueError):
            C._read_manifest(p)

    def test_signature_bisection(self):
        lines = ["%d\n" % i for i in range(1000)]
        bad = {3, 500, 999}
        calls = []

        def fake(chunk):
            calls.append(len(chunk))
            return not any(int(l) in bad for l in chunk)

        with mock.patch.object(C, "_nak_verify_text", side_effect=fake):
            self.assertEqual(C.nak_verify_many(lines), bad)
        self.assertLess(len(calls), 80)


class InputFiles(unittest.TestCase):
    def test_large_jsonl_streams_and_bounds_lines(self):
        tmp = tempfile.mkdtemp()
        try:
            p = os.path.join(tmp, "in.jsonl")
            with open(p, "wb") as fh:
                for l in _events(6000):
                    fh.write(l.encode() + b"\n")
                fh.write(b"x" * (200 * 1024) + b"\n")
                fh.write(_events(1)[0].encode() + b"\n")
            items = list(C.read_events_file(p))
            self.assertEqual(len(items), 6002)
            self.assertLessEqual(len(items[6000][1]), C.MAX_LINE)
            with self.assertRaises(ValueError):
                V.parse_event_json(items[6000][1])
            V.parse_event_json(items[6001][1])
        finally:
            shutil.rmtree(tmp)


class CidVectors(unittest.TestCase):
    def test_vectors(self):
        with open(os.path.join(FIX, "cid-vectors.json"), encoding="utf-8") as fh:
            vectors = json.load(fh)["vectors"]
        self.assertGreaterEqual(len(vectors), 25)
        for v in vectors:
            with self.subTest(v["note"]):
                if v["omi_valid"]:
                    self.assertEqual(list(V.parse_cid(v["cid"])), [v["codec"], v["multihash"], v["digest_len"]])
                else:
                    with self.assertRaises(ValueError):
                        V.parse_cid(v["cid"])

    def test_v0_conversion_vectors(self):
        self.assertEqual(V.cidv0_to_v1("QmdfTbBqBPQ7VNxZEYEj14VmRuZBkqFbiwReogJgS1zR1n"),
                         "bafybeihdwdcefgh4dqkjv67uzcmw7ojee6xedzdetojuzjevtenxquvyku")
        with self.assertRaises(ValueError):
            V.cidv0_to_v1("Qm" + "z" * 44)  # decodes to more than 34 bytes


def _valid_events():
    with open(os.path.join(FIX, "events.jsonl"), encoding="utf-8") as fh:
        return [json.loads(l) for l in fh if '"content":"duplicate key"' not in l]


HOSTILE = [None, True, False, 0, -1, 2 ** 64, 1e308, float("inf"), "", "x" * 5000, "\ud800", "\u202e", "\x1b[2J",
           "\u0000", "e\u0301", "\uffff", "\U0001f600", [], {}, [[]], [1, 2], {"a": [1]}, ["\ud83d"], ["t"], ["e", ID("a")]]


class Fuzz(unittest.TestCase):
    """Random mutations of the signed fixtures. validate_event must never raise;
    parse_event_json may only raise ValueError. OMI_FUZZ_N raises the count."""

    def test_structural_mutations(self):
        rnd = random.Random(int(os.environ.get("OMI_FUZZ_SEED", "7")))
        base = _valid_events()
        for _ in range(int(os.environ.get("OMI_FUZZ_N", "4000"))):
            ev = json.loads(json.dumps(rnd.choice(base)))
            for _ in range(rnd.randint(1, 4)):
                k = rnd.randrange(6)
                if k == 0:
                    ev[rnd.choice(list(ev) + ["extra"])] = rnd.choice(HOSTILE)
                elif k == 1 and isinstance(ev.get("tags"), list) and ev["tags"]:
                    i = rnd.randrange(len(ev["tags"]))
                    ev["tags"][i] = rnd.choice(HOSTILE)
                elif k == 2 and isinstance(ev.get("tags"), list) and ev["tags"] and isinstance(ev["tags"][0], list):
                    t = rnd.choice([t for t in ev["tags"] if isinstance(t, list)] or [[]])
                    if t:
                        t[rnd.randrange(len(t))] = rnd.choice(HOSTILE)
                elif k == 3 and isinstance(ev.get("tags"), list):
                    ev["tags"].append([rnd.choice(["i", "file", "x", "e", "l", "L", "download", "manifest", "size"])] +
                                      [rnd.choice([s for s in HOSTILE if isinstance(s, str)]) for _ in range(rnd.randint(0, 5))])
                elif k == 4:
                    ev.pop(rnd.choice(list(ev)), None)
                elif k == 5 and isinstance(ev.get("tags"), list):
                    rnd.shuffle(ev["tags"])
            for template in (False, True):
                r = V.validate_event(ev, template=template)
                self.assertIsInstance(r, list)
            V.locators(ev)
            V.file_tuples(ev)
            V.weight_digests(ev)
            V.tag_value(ev, "title")
            try:
                text = json.dumps(ev)
            except ValueError:
                continue
            try:
                V.parse_event_json(text)
            except ValueError:
                pass

    def test_byte_mutations(self):
        rnd = random.Random(11)
        with open(os.path.join(FIX, "events.jsonl"), "rb") as fh:
            lines = fh.read().splitlines()
        for _ in range(int(os.environ.get("OMI_FUZZ_N", "4000"))):
            b = bytearray(rnd.choice(lines))
            for _ in range(rnd.randint(1, 8)):
                i = rnd.randrange(len(b))
                b[i] = rnd.choice(b'{}[]",:\\0 \xff\xc3' + bytes([rnd.getrandbits(8)]))
            try:
                ev = V.parse_event_json(bytes(b))
            except ValueError:
                continue
            self.assertIsInstance(V.validate_event(ev), list)

    def test_hostile_shapes(self):
        deep = "[" * 100000 + "]" * 100000
        for text in (deep, '{"a":' + deep + "}", '{"tags":[[[["x"]]]]}', "1" * 60000, '{"kind":1e999}',
                     '{"kind":' + "9" * 5000 + "}", b"\xff\xfe", "\"\\ud800\"", '{"id":"\\ud800"}'):
            try:
                ev = V.parse_event_json(text)
            except ValueError:
                continue
            self.assertIsInstance(V.validate_event(ev), list)
        ev = _valid_events()[0]
        for field, value in (("created_at", 2 ** 63), ("created_at", -1), ("sig", "zz"), ("content", "a\ud800b"),
                             ("tags", ev["tags"] + [["title2", "\udfff"]])):
            bad = dict(ev, **{field: value})
            self.assertTrue(V.validate_event(bad), field)


if __name__ == "__main__":
    unittest.main()
