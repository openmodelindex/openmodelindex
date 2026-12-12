"""Failure and recovery tests against a real strfry relay (loopback only).

    OMI_STRFRY=/path/strfry OMI_NAK=/path/nak OMI_TEST_PORT=18150 \\
        python3 -m unittest discover -s node/tests/security -p 'test_*.py'

Skipped when strfry or nak are not available. Each test starts its own relays in
a temporary directory and stops them afterwards. Covered: policy plugin crash
(fail closed), relay killed during import (no hang, no false success), peer
killed during sync, concurrent sync sessions, start on a busy port, stale pid
file, reproducible exports, and (macOS, opt-in OMI_TEST_DISKFULL=1) a full disk.
"""
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = os.path.abspath(os.path.join(HERE, "..", ".."))
OMI = [sys.executable, os.path.join(NODE, "bin", "omi")]
STRFRY = os.environ.get("OMI_STRFRY") or shutil.which("strfry")
NAK = os.environ.get("OMI_NAK") or shutil.which("nak")
BASE = int(os.environ.get("OMI_TEST_PORT", "18150"))
FIXTURES = os.path.join(NODE, "fixtures", "events.jsonl")


def free_port(start):
    for p in range(start, start + 40):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    raise RuntimeError("no free port")


@unittest.skipUnless(STRFRY and NAK, "needs strfry and nak (OMI_STRFRY, OMI_NAK)")
class RelayFailures(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="omi-relayfail-")
        self.env = dict(os.environ, OMI_STRFRY=STRFRY, OMI_NAK=NAK)
        self.homes = []
        self.next_port = BASE

    def tearDown(self):
        for h in self.homes:
            self.omi(h, "stop")
        shutil.rmtree(self.tmp, ignore_errors=True)

    def omi(self, home, *args, input=None, timeout=300):
        return subprocess.run(OMI + ["--home", home] + list(args), capture_output=True, text=True, env=self.env,
                              input=input, timeout=timeout, stdin=None if input is not None else subprocess.DEVNULL)

    def node(self, name, start=True):
        home = os.path.join(self.tmp, name)
        port = free_port(self.next_port)
        self.next_port = port + 1
        r = self.omi(home, "init", "--port", str(port))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.homes.append(home)
        if start:
            r = self.omi(home, "start")
            self.assertEqual(r.returncode, 0, r.stderr)
        return home, "ws://127.0.0.1:%d" % port

    def events(self, n, seed=1):
        gen = os.environ.get("OMI_GEN_EVENTS")
        path = os.path.join(self.tmp, "ev-%d-%d.jsonl" % (n, seed))
        if gen:
            with open(path, "w") as fh:
                subprocess.run([gen, "-n", str(n), "-profile", "v0.2", "-seed", str(seed)], stdout=fh, check=True)
            return path
        self.skipTest("set OMI_GEN_EVENTS to the gen-events binary for bulk tests")

    def count(self, home):
        r = subprocess.run([STRFRY, "--config=" + os.path.join(home, "strfry.conf"), "scan", "--count", "{}"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        return int(r.stdout.strip().split()[-1])

    def test_policy_plugin_crash_fails_closed(self):
        home, url = self.node("A")
        plugin = os.path.join(home, "policy-plugin.sh")
        good = open(plugin).read()
        for body in ("#!/bin/sh\nread line\nkill -9 $$\n", "#!/bin/sh\nexit 3\n",
                     '#!/bin/sh\nwhile read l; do echo \'{"id":"x","action":"accept"}\'; done\n'):
            with open(plugin, "w") as fh:
                fh.write(body)
            time.sleep(1.1)  # strfry notices the plugin changed by its mtime
            line = open(FIXTURES).readline()
            r = subprocess.run([STRFRY, "--config=" + os.path.join(home, "strfry.conf"), "upload", url],
                               input=line, capture_output=True, text=True, timeout=30)
            self.assertIn("Sent 1 events, 0 accepted", r.stdout + r.stderr, body)
        self.assertEqual(self.count(home), 0, "a broken plugin admitted an event")
        with open(plugin, "w") as fh:
            fh.write(good)
        time.sleep(1.1)
        r = subprocess.run([STRFRY, "--config=" + os.path.join(home, "strfry.conf"), "upload", url],
                           input=open(FIXTURES).readline(), capture_output=True, text=True, timeout=30)
        self.assertIn("1 accepted", r.stdout + r.stderr, "relay did not recover after the plugin was fixed")

    def test_start_refuses_busy_port_and_ignores_stale_pid(self):
        a, url = self.node("A")
        b = os.path.join(self.tmp, "B")
        self.omi(b, "init", "--port", url.rsplit(":", 1)[1])
        self.homes.append(b)
        r = self.omi(b, "start")
        self.assertEqual(r.returncode, 1)
        self.assertIn("already in use", r.stderr)
        with open(os.path.join(b, "state", "relay.pid"), "w") as fh:
            fh.write(str(os.getpid()))  # stale: a live process that is not B's relay
        self.assertIn("stopped", self.omi(b, "status").stdout)
        self.assertIn("not running", self.omi(b, "stop").stdout)

    def test_relay_killed_during_import_fails_fast(self):
        home, _ = self.node("A")
        path = self.events(20000)
        proc = subprocess.Popen(OMI + ["--home", home, "import", path], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, env=self.env, stdin=subprocess.DEVNULL)
        deadline = time.time() + 60
        while time.time() < deadline and self.count(home) < 500:
            time.sleep(0.5)
        pid = int(open(os.path.join(home, "state", "relay.pid")).read())
        os.kill(pid, signal.SIGKILL)
        t = time.time()
        out, _ = proc.communicate(timeout=120)
        self.assertLess(time.time() - t, 30, "import kept waiting after the relay died")
        self.assertEqual(proc.returncode, 1, out)
        self.assertIn("relay stopped", out)
        self.assertNotIn("import complete", out)
        # The database recovers after a hard kill, and a repeated import completes.
        self.assertEqual(self.omi(home, "start").returncode, 0)
        r = self.omi(home, "import", path, timeout=600)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.count(home), 20000)

    def test_peer_killed_mid_sync_is_not_success(self):
        a, url_a = self.node("A")
        b, _ = self.node("B")
        path = self.events(20000, seed=2)
        self.assertEqual(self.omi(a, "import", path, timeout=600).returncode, 0)
        proc = subprocess.Popen(OMI + ["--home", b, "sync", "--peer", url_a, "--json"], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, env=self.env, stdin=subprocess.DEVNULL)
        deadline = time.time() + 60
        while time.time() < deadline and self.count(b) < 200:
            time.sleep(0.2)
        os.kill(int(open(os.path.join(a, "state", "relay.pid")).read()), signal.SIGKILL)
        out, _ = proc.communicate(timeout=120)
        self.assertEqual(proc.returncode, 2, out)
        self.assertNotIn('"status": "complete', out)
        self.assertLess(self.count(b), 20000)

    def test_concurrent_sync_refused(self):
        a, url_a = self.node("A")
        b, _ = self.node("B")
        self.omi(b, "peer", "add", url_a)
        lock = os.path.join(b, "state", "sync.lock")
        holder = subprocess.Popen([sys.executable, "-c",
                                   "import fcntl,os,sys,time;fd=os.open(sys.argv[1],os.O_RDWR|os.O_CREAT);"
                                   "fcntl.flock(fd,fcntl.LOCK_EX);os.write(fd,b'4242');print('locked',flush=True);time.sleep(30)",
                                   lock], stdout=subprocess.PIPE, text=True)
        try:
            holder.stdout.readline()
            r = self.omi(b, "sync")
            self.assertEqual(r.returncode, 1)
            self.assertIn("already running", r.stderr)
        finally:
            holder.kill()
            holder.wait()
        self.assertEqual(self.omi(b, "sync").returncode, 0)

    def test_two_nodes_export_identical_snapshots(self):
        a, url_a = self.node("A")
        b, _ = self.node("B")
        with open(FIXTURES) as fh:
            lines = [l for l in fh if '"content":"duplicate key"' not in l]
        fwd, rev = os.path.join(self.tmp, "f.jsonl"), os.path.join(self.tmp, "r.jsonl")
        open(fwd, "w").writelines(lines)
        open(rev, "w").writelines(reversed(lines))  # different insertion order
        self.omi(a, "import", fwd)
        self.omi(b, "import", rev)
        outs = []
        for h in (a, b):
            out = os.path.join(self.tmp, "snap-" + os.path.basename(h))
            self.assertEqual(self.omi(h, "export", "--gzip", "--out", out).returncode, 0)
            snap = [f for f in os.listdir(out) if f.endswith(".gz")][0]
            outs.append(open(os.path.join(out, snap), "rb").read())
        self.assertEqual(outs[0], outs[1], "same event set, different snapshot bytes")

    @unittest.skipUnless(sys.platform == "darwin" and os.environ.get("OMI_TEST_DISKFULL") == "1",
                         "opt-in macOS disk image test (OMI_TEST_DISKFULL=1)")
    def test_disk_full(self):
        mnt = os.path.join(self.tmp, "mnt")
        img = os.path.join(self.tmp, "small.dmg")
        os.makedirs(mnt)
        subprocess.run(["hdiutil", "create", "-size", "40m", "-fs", "HFS+", "-volname", "omifull", "-layout", "NONE", img],
                       check=True, capture_output=True)
        subprocess.run(["hdiutil", "attach", "-nobrowse", "-mountpoint", mnt, img], check=True, capture_output=True)
        try:
            home = os.path.join(mnt, "n")
            port = free_port(self.next_port)
            self.omi(home, "init", "--port", str(port))
            subprocess.run(["sed", "-i", "", "s/^min_free_bytes = .*/min_free_bytes = 1048576/", os.path.join(home, "omi.conf")])
            self.homes.append(home)
            self.assertEqual(self.omi(home, "start").returncode, 0)
            r = self.omi(home, "import", self.events(20000, seed=3), timeout=600)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("disk space", r.stderr + r.stdout)
            self.assertEqual(self.omi(home, "import", FIXTURES).returncode, 2)  # mixed fixtures: PARTIAL
            with open(os.path.join(mnt, "filler"), "wb") as fh:
                fh.write(b"\0" * (int(shutil.disk_usage(mnt).free) - (512 << 10)))
            r = self.omi(home, "export", "--out", os.path.join(mnt, "snap"))
            self.assertEqual(r.returncode, 1)
            self.assertNotIn("Traceback", r.stderr)
            self.assertEqual([f for f in os.listdir(os.path.join(mnt, "snap")) if "partial" in f], [])
            self.assertEqual(self.omi(home, "doctor").returncode, 2)
        finally:
            self.omi(os.path.join(mnt, "n"), "stop")
            subprocess.run(["hdiutil", "detach", mnt], capture_output=True)


if __name__ == "__main__":
    unittest.main()
