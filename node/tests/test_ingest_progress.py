"""Progress reports and graceful stopping of `omi ingest` (omi_progress.py, omi_ingest.py), offline.

    python3 -m unittest node/tests/test_ingest_progress.py

The reporter is tested directly with a fake clock (TTY, plain and off modes). The command tests
run `omi ingest ...` in a subprocess through ingest_stop_driver.py: the real command path with its
signal handling, the offline fixtures as sources and a JSONL file as the relay. Nothing goes to the
network and no relay process is started.
"""
import collections
import io
import json
import os
import pty
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
import omi_ingest as G  # noqa: E402
import omi_progress as P  # noqa: E402

DRIVER = os.path.join(HERE, "ingest_stop_driver.py")
RUN = ["run", "--mode", "publish", "--auto-publish", "6529"]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def reporter(mode, **kw):
    clock = Clock()
    out = io.StringIO()
    p = P.Progress("omi test", mode, interval=10, stream=out, clock=clock, wall=lambda: 0, width=200,
                   threaded=False, **kw)
    return p, out, clock


class Reporter(unittest.TestCase):
    def test_mode_detection(self):
        tty, pipe = mock.Mock(), io.StringIO()
        tty.isatty.return_value = True
        self.assertEqual(P.resolve_mode(env={}, stream=tty), "tty")
        self.assertEqual(P.resolve_mode(env={}, stream=pipe), "plain")
        self.assertEqual(P.resolve_mode(env={"OMI_PROGRESS": "plain"}, stream=tty), "plain")
        self.assertEqual(P.resolve_mode(env={"OMI_PROGRESS": "tty"}, stream=pipe), "tty")
        self.assertEqual(P.resolve_mode(env={"OMI_PROGRESS": "off"}, stream=tty), "off")
        self.assertEqual(P.resolve_mode(env={"OMI_PROGRESS": "bogus"}, stream=pipe), "plain")
        self.assertEqual(P.resolve_mode(quiet=True, env={"OMI_PROGRESS": "tty"}, stream=tty), "off")
        self.assertEqual(P.plain_interval({"OMI_PROGRESS_INTERVAL": "3"}), 3.0)
        self.assertEqual(P.plain_interval({}), 10.0)

    def test_tty_one_updating_line(self):
        p, out, clock = reporter("tty")
        p.requests = lambda: (5, 600)
        p.stage("classify", source="6529")
        first = out.getvalue()
        self.assertTrue(first.startswith("\r\x1b[2Komi test: source 6529, classify"), first)
        self.assertNotIn("\n", first)
        self.assertIn("requests 5/600", first)
        p.step()
        p.count("admitted")
        clock.t += 0.1
        p.tick()                                # under 0.25 s since the last draw: nothing new
        self.assertEqual(out.getvalue(), first)
        clock.t += 0.2
        p.tick()
        self.assertIn("records 1, requests 5/600, admitted 1", out.getvalue()[len(first):])
        p.source_done("1 records")
        self.assertIn("\r\x1b[2Komi test: source 6529 done in 0:00: 1 records\n", out.getvalue())
        p.finish("done")
        self.assertTrue(out.getvalue().endswith("\r\x1b[2Komi test: done (0:00)\n"), repr(out.getvalue()[-80:]))
        n = len(out.getvalue())
        p.tick()
        p.stage("more")
        self.assertEqual(len(out.getvalue()), n)    # nothing is drawn after finish

    def test_tty_line_fits_the_terminal(self):
        p, out, clock = reporter("tty")
        p.width = 40
        p.stage("check upstream with a very long stage name that does not fit", source="openface")
        line = out.getvalue().split("\r\x1b[2K")[-1]
        self.assertLessEqual(len(line), 39)
        self.assertTrue(line.endswith("..."))

    def test_plain_lines_rate_limited(self):
        p, out, clock = reporter("plain")
        p.stage("fetch index", source="6529")
        p.stage("classify")                     # every stage change is printed
        self.assertEqual(len(out.getvalue().splitlines()), 2)
        for _ in range(5):
            clock.t += 1
            p.step()
            p.tick()
        self.assertEqual(len(out.getvalue().splitlines()), 2)
        clock.t += 6
        p.tick()
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[2], "1970-01-01T00:00:00Z omi test: source 6529, classify, records 5, elapsed 0:11")
        self.assertNotIn("\r", out.getvalue())
        p.finish("done")
        self.assertEqual(out.getvalue().splitlines()[-1], "1970-01-01T00:00:00Z omi test: done (0:11)")

    def test_long_wait_is_named_without_secrets(self):
        p, out, clock = reporter("plain")
        p.stage("check upstream", source="6529")
        with p.waiting(P.describe_url("https://user:pw@huggingface.co/api/models/a/b?token=SECRET#x")):
            clock.t += 1
            self.assertNotIn("waiting", p.status_text())
            clock.t += 2
            text = p.status_text()
        self.assertIn("waiting 3s for huggingface.co/api/models/a/b", text)
        self.assertNotIn("SECRET", text)
        self.assertNotIn("pw", text)
        self.assertNotIn("waiting", p.status_text())

    def test_off_writes_nothing(self):
        p, out, clock = reporter("off")
        p.stage("classify", source="6529")
        p.step()
        p.tick()
        p.source_done("x")
        p.finish("done")
        self.assertEqual(out.getvalue(), "")

    def test_notes_keep_the_status_line(self):
        p, out, clock = reporter("tty")
        p.stage("classify", source="6529")
        p.note("HTTP 503, retrying")
        self.assertIn("\r\x1b[2KHTTP 503, retrying\n\r\x1b[2Komi test: source 6529, classify", out.getvalue())

    def test_background_thread_heartbeat(self):
        out = io.StringIO()
        p = P.Progress("omi test", "plain", interval=0.5, stream=out).start()
        p.stage("classify", source="6529")
        time.sleep(1.8)
        p.finish("done")
        self.assertGreaterEqual(len(out.getvalue().splitlines()), 3)
        self.assertTrue(all(" omi test: " in line for line in out.getvalue().splitlines()))


class Cancelling(unittest.TestCase):
    def test_check_and_interruptible(self):
        c = P.Cancel()
        c.check()
        c.request(signal.SIGINT)                # outside an interruptible wait: remembered only
        self.assertEqual(c.code, 130)
        with self.assertRaises(P.Stopped) as cm:
            c.check()
        self.assertEqual(cm.exception.code, 130)
        self.assertFalse(issubclass(P.Stopped, Exception))   # `except Exception` does not swallow it

    def test_request_inside_a_wait_abandons_it(self):
        c = P.Cancel()
        with self.assertRaises(P.Stopped):
            with c.interruptible():
                c.request(signal.SIGINT)
                self.fail("not reached")

    def test_stop_message(self):
        self.assertEqual(P.stopped_message(1), "Stopped. 1 record saved; run again to continue.")
        self.assertEqual(P.stopped_message(7), "Stopped. 7 records saved; run again to continue.")


class AtomicWrites(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="omi-atomic-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def check_writer(self, write):
        path = os.path.join(self.tmp, "state.json")
        write(path, b'{"old": 1}\n')
        for exc in (OSError("disk full"), KeyboardInterrupt(), P.Stopped(signal.SIGINT)):
            with mock.patch("os.fsync", side_effect=exc):
                with self.assertRaises(type(exc)):
                    write(path, b'{"new": 2}\n')
            with open(path, "rb") as fh:
                self.assertEqual(fh.read(), b'{"old": 1}\n')
            self.assertEqual(os.listdir(self.tmp), ["state.json"])   # no temporary file left behind

    def test_engine_write_atomic(self):
        self.check_writer(G.write_atomic)

    def test_importer_write_atomic(self):
        self.check_writer(G.imp()["C"]._write_atomic)

    def test_cache_prune_removes_leftover_temporary_files(self):
        d = os.path.join(self.tmp, "cache", "host")
        os.makedirs(d)
        open(os.path.join(d, "x.body.tmp.123"), "w").close()
        G.prune_cache(os.path.join(self.tmp, "cache"), 1 << 20)
        self.assertEqual(os.listdir(d), [])


def store_view(path):
    """Listings by import key and labels by (listing key, claim, locator), with their counts."""
    evs = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            evs = [json.loads(line) for line in fh if line.strip()]
    ids = collections.Counter(e["id"] for e in evs)
    keys = {}
    for e in evs:
        if e["kind"] != G.V.KIND_LABEL:
            keys[e["id"]] = G.import_key(e)
    listings = collections.Counter(keys.values())
    labels = collections.Counter()
    for e in evs:
        if e["kind"] == G.V.KIND_LABEL:
            labels[(keys.get(G.V.tag_value(e, "e")), G.V.tag_value(e, "l"), G.V.tag_value(e, "locator"))] += 1
    return ids, listings, labels


class Commands(unittest.TestCase):
    """`omi ingest` in a subprocess: progress on stderr, JSON on stdout, stopping and resuming."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="omi-ingest-stop-")
        ref = os.path.join(cls.tmp, "ref")
        r = cls.drive(ref, RUN)
        assert r.returncode == 0, r.stderr
        cls.ref = store_view(os.path.join(ref, "store.jsonl"))
        assert sum(cls.ref[1].values()) >= 2 and sum(cls.ref[2].values()) >= 2, cls.ref

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def env(cls, **kw):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("OMI_INGEST", "OMI_PROGRESS", "DRIVER_"))}
        env.update(OMI_INGEST_SOURCES="6529 openface", OMI_PROGRESS="plain", OMI_PROGRESS_INTERVAL="1")
        env.update(kw)
        return env

    @classmethod
    def drive(cls, d, args, popen=False, **env):
        cmd = [sys.executable, DRIVER, os.path.join(d, "node"), os.path.join(d, "store.jsonl")] + list(args)
        os.makedirs(d, exist_ok=True)
        if popen:
            return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, env=cls.env(**env))
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120,
                              env=cls.env(**env))

    def fresh(self, name):
        d = os.path.join(self.tmp, name)
        shutil.rmtree(d, ignore_errors=True)
        return d

    def assert_state_files_valid(self, d):
        ing = os.path.join(d, "node", "ingest")
        for f in ("state.json", "queue.json"):
            p = os.path.join(ing, f)
            if os.path.exists(p):
                with open(p, encoding="utf-8") as fh:
                    json.load(fh)
        for root, _, files in os.walk(ing):
            for f in files:
                if f.endswith(".json") and ".tmp." not in f:
                    with open(os.path.join(root, f), encoding="utf-8") as fh:
                        json.load(fh)

    def assert_complete_without_duplicates(self, d):
        ids, listings, labels = store_view(os.path.join(d, "store.jsonl"))
        self.assertTrue(all(n == 1 for n in ids.values()), ids)
        self.assertEqual(listings, self.ref[1])       # every listing once, none lost
        self.assertEqual(labels, self.ref[2])         # every label once, none lost
        self.assertEqual(os.listdir(os.path.join(d, "node", "ingest", "staged")), [])

    def stop_and_resume(self, name, kill_at, sig="INT", twice=False):
        d = self.fresh(name)
        r = self.drive(d, RUN, DRIVER_KILL_AT=kill_at, DRIVER_KILL_SIG=sig, DRIVER_KILL_TWICE="1" if twice else "")
        want = 130 if sig == "INT" else 143
        self.assertEqual(r.returncode, want, "%s: %s" % (kill_at, r.stderr))
        if twice:
            self.assertIn("again: stopping now", r.stderr)
        else:
            self.assertRegex(r.stderr, r"Stopped\. \d+ records? saved; run again to continue\.")
            self.assertIn("SIG%s received: stopping after the current step" % sig, r.stderr)
        self.assert_state_files_valid(d)
        r = self.drive(d, RUN)
        self.assertEqual(r.returncode, 0, "%s resume: %s" % (kill_at, r.stderr))
        self.assert_complete_without_duplicates(d)
        r = self.drive(d, RUN)                        # a third run adds nothing
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_complete_without_duplicates(d)
        return d

    def test_stop_at_each_stage_and_resume(self):
        for i, stage in enumerate(["read local relay", "fetch index", "classify", "check upstream", "stage batch",
                                   "publish", "publish:1", "publish:3", "read back"]):
            with self.subTest(stage=stage):
                self.stop_and_resume("stage%d" % i, stage)

    def test_sigterm_exits_143(self):
        self.stop_and_resume("term", "check upstream", sig="TERM")

    def test_second_ctrl_c_exits_at_once(self):
        for i, stage in enumerate(["classify", "publish:2"]):
            with self.subTest(stage=stage):
                self.stop_and_resume("twice%d" % i, stage, twice=True)

    def test_finished_sources_are_kept(self):
        d = self.fresh("kept")
        # Stop while the second source (openface) is read: 6529's results are saved.
        p = self.drive(d, RUN + ["--json"], popen=True, DRIVER_SLOW="0.3")
        err = ""
        deadline = time.time() + 60
        while time.time() < deadline:
            line = p.stderr.readline()
            err += line
            if "source openface, classify" in line:
                break
        p.send_signal(signal.SIGINT)
        out, rest = p.communicate(timeout=30)
        err += rest
        self.assertEqual(p.returncode, 130, err)
        sm = json.loads(out)
        self.assertEqual(sm["stopped"], "SIGINT")
        self.assertEqual(sm["saved_records"], sm["source_status"]["6529"]["records"])
        self.assertTrue(sm["source_status"]["openface"].get("stopped"))
        state = G.load_json(os.path.join(d, "node", "ingest", "state.json"), {})
        self.assertIn("6529", state["sources"])
        self.assertNotIn("openface", state["sources"])
        self.assertIn("Stopped. %d records saved" % sm["saved_records"], err)

    def test_ctrl_c_during_a_slow_run_stops_promptly(self):
        d = self.fresh("prompt")
        p = self.drive(d, RUN, popen=True, DRIVER_SLOW="5")
        line = p.stderr.readline()
        self.assertIn("omi ingest run:", line)
        time.sleep(0.5)
        t0 = time.time()
        p.send_signal(signal.SIGINT)
        out, err = p.communicate(timeout=30)
        self.assertLess(time.time() - t0, 4)      # the 5 s pause is abandoned at once
        self.assertEqual(p.returncode, 130, err)
        self.assertIn("Stopped.", err)

    def test_json_stdout_is_pure_and_progress_goes_to_stderr(self):
        d = self.fresh("json")
        r = self.drive(d, RUN + ["--json"])
        self.assertEqual(r.returncode, 0, r.stderr)
        sm = json.loads(r.stdout)                  # nothing but the JSON document
        self.assertTrue(sm["ok"])
        self.assertIn("omi ingest run: source 6529, classify", r.stderr)
        self.assertIn("omi ingest run: done: published", r.stderr)
        for line in r.stderr.splitlines():
            self.assertRegex(line, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ omi ingest run: ")
        r = self.drive(d, ["reconcile", "--json"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("published", json.loads(r.stdout))
        self.assertIn("omi ingest reconcile: reconcile", r.stderr)
        r = self.drive(d, ["labels", "--json"])
        self.assertEqual(r.returncode, 0, r.stderr)
        json.loads(r.stdout)

    def test_quiet_and_off(self):
        d = self.fresh("quiet")
        r = self.drive(d, RUN + ["--json", "--quiet"])
        self.assertEqual(r.returncode, 0, r.stderr)
        json.loads(r.stdout)
        self.assertEqual(r.stderr, "")
        r = self.drive(d, ["run", "--mode", "review", "--json"], OMI_PROGRESS="off")
        self.assertEqual(r.stderr, "")
        json.loads(r.stdout)

    def test_terminal_gets_one_updating_line(self):
        d = self.fresh("tty")
        os.makedirs(d)
        master, slave = pty.openpty()
        env = self.env(OMI_PROGRESS="auto", DRIVER_SLOW="0.05")
        p = subprocess.Popen([sys.executable, DRIVER, os.path.join(d, "node"), os.path.join(d, "store.jsonl")] + RUN,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=slave, env=env)
        os.close(slave)
        buf = b""
        while True:
            r, _, _ = select.select([master], [], [], 1)
            if r:
                try:
                    chunk = os.read(master, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
            elif p.poll() is not None:
                break
        out = p.communicate(timeout=30)[0].decode()
        os.close(master)
        self.assertEqual(p.returncode, 0)
        text = buf.decode()
        self.assertIn("\r\x1b[2Komi ingest run: source 6529, classify", text)
        self.assertIn("omi ingest run: source 6529 done in", text)
        self.assertTrue(text.endswith("\n"), repr(text[-60:]))
        self.assertNotRegex(text, r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ omi ingest")   # no plain lines on a TTY
        self.assertIn("publish run ok", out)

    def test_lock_second_run_exits_waits_or_stops_the_first(self):
        d = self.fresh("lock")
        r = self.drive(d, ["run", "--mode", "review", "--quiet"])    # node directory exists
        self.assertEqual(r.returncode, 0, r.stderr)
        first = self.drive(d, RUN, popen=True, DRIVER_SLOW="0.5")
        try:
            self.assertIn("omi ingest run:", first.stderr.readline())
            r = self.drive(d, ["run", "--mode", "review"])
            self.assertEqual(r.returncode, 3)
            self.assertIn("another ingest run is in progress (pid %d, started " % first.pid, r.stderr)
            self.assertIn("--wait", r.stderr)
            waiter = self.drive(d, ["run", "--mode", "review", "--wait", "--json"], popen=True)
            time.sleep(1.5)
            self.assertIsNone(waiter.poll())       # still waiting for the lock
            r = self.drive(d, ["stop", "--timeout", "30"])
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("stopped", r.stdout)
            self.assertEqual(first.wait(30), 130)
            self.assertIn("Stopped.", first.stderr.read())
            out, err = waiter.communicate(timeout=60)
            self.assertEqual(waiter.returncode, 0, err)
            self.assertIn("waiting for another ingest run to finish (pid %d" % first.pid, err)
            self.assertTrue(json.loads(out)["ok"])
        finally:
            for proc in (first,):
                if proc.poll() is None:
                    proc.kill()
                proc.communicate()
        r = self.drive(d, ["stop"])
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "no ingest run is in progress"))
        r = self.drive(d, RUN)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_complete_without_duplicates(d)

    def test_reconcile_and_labels_stop(self):
        d = self.fresh("recon")
        r = self.drive(d, ["reconcile", "--apply", "--mode", "publish", "--json"], DRIVER_KILL_AT="check upstream")
        self.assertEqual(r.returncode, 130, r.stderr)
        self.assertEqual(json.loads(r.stdout)["stopped"], "SIGINT")
        self.assertIn("Stopped.", r.stderr)
        r = self.drive(d, ["labels", "--publish"], DRIVER_KILL_AT="classify", DRIVER_KILL_SIG="TERM")
        self.assertEqual(r.returncode, 143, r.stderr)
        self.assertIn("Stopped.", r.stderr)
        r = self.drive(d, RUN)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_complete_without_duplicates(d)


STRFRY = os.environ.get("OMI_STRFRY") or shutil.which("strfry")
NAK = os.environ.get("OMI_NAK") or shutil.which("nak")


@unittest.skipUnless(STRFRY and NAK, "strfry and nak are required (set OMI_STRFRY and OMI_NAK)")
class RealRelayStop(unittest.TestCase):
    """Ctrl+C in the middle of publishing to a real strfry relay, then a second run: every event once."""
    PORT = 22110

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="omi-ingest-stop-relay-")
        self.home = os.path.join(self.tmp, "node")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("OMI_INGEST", "OMI_PROGRESS"))}
        self.env.update(OMI_STRFRY=STRFRY, OMI_NAK=NAK, OMI_INGEST_SOURCES="6529 openface",
                        OMI_PROGRESS="plain", OMI_PROGRESS_INTERVAL="0.5")
        self.omi("init", "--name", "stop-test", "--port", str(self.PORT))
        self.omi("key", "new")
        self.omi("start")
        # Fill the import cache from the fixtures (review mode, nothing published); runs below are --offline.
        sys.path.insert(0, HERE)
        import test_ingest as T
        node = G.CLI.Node(self.home)
        s = G.Settings(mode="review", sources=("6529", "openface"), auto_publish=())
        f = G.make_fetcher(node.p("ingest", "cache"), opener=T.FixtureWeb(), retries=0, min_interval=0)
        with mock.patch("sys.stderr", io.StringIO()):
            code, sm = G.Ingest(node, s, fetcher=f).run()
        self.assertEqual(code, 0, sm["errors"])

    def tearDown(self):
        self.omi("stop", check=False)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def omi(self, *args, check=True, popen=False, **env):
        cmd = [sys.executable, os.path.join(HERE, "..", "bin", "omi"), "--home", self.home] + list(args)
        e = dict(self.env, **env)
        if popen:
            return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    text=True, env=e)
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, env=e, timeout=180)
        if check and r.returncode != 0:
            raise AssertionError("omi %s failed (%d): %s %s" % (args, r.returncode, r.stdout, r.stderr))
        return r

    def events(self):
        r = subprocess.run([STRFRY, "--config=" + os.path.join(self.home, "strfry.conf"), "scan", "{}"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        return [json.loads(line) for line in r.stdout.splitlines() if line.startswith("{")]

    def test_ctrl_c_mid_publish_then_resume(self):
        run = ["ingest", "run", "--mode", "publish", "--auto-publish", "6529", "--offline"]
        p = self.omi(*run, popen=True, OMI_TEST_SLOW="0.7", PYTHONPATH=os.path.join(HERE, "slow_hook"))
        err = ""
        deadline = time.time() + 120
        while time.time() < deadline:
            line = p.stderr.readline()
            if not line:
                break
            err += line
            if "published 1" in line:
                break
        p.send_signal(signal.SIGINT)
        out, rest = p.communicate(timeout=60)
        err += rest
        self.assertEqual(p.returncode, 130, err)
        self.assertIn("Stopped.", err)
        partial = self.events()
        self.assertGreaterEqual(len(partial), 1, err)
        staged = os.listdir(os.path.join(self.home, "ingest", "staged"))
        self.assertEqual(len(staged), 1, err)     # the interrupted batch is kept for the next run
        r = self.omi(*(run + ["--json"]))
        sm = json.loads(r.stdout)
        self.assertTrue(sm["ok"], sm)
        evs = self.events()
        ids = [e["id"] for e in evs]
        self.assertEqual(len(ids), len(set(ids)))
        keys = [G.import_key(e) for e in evs if e["kind"] != G.V.KIND_LABEL]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(len(keys), 2)
        self.assertTrue({e["id"] for e in partial} <= set(ids))
        self.assertEqual(os.listdir(os.path.join(self.home, "ingest", "staged")), [])
        r = self.omi(*run)
        self.assertEqual(sorted(e["id"] for e in self.events()), sorted(ids))   # nothing added twice


if __name__ == "__main__":
    unittest.main()
