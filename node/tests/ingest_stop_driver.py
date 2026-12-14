"""Run `omi ingest ...` (omi_ingest.main, the real command path with its signal handling) against
the offline fixtures, for the stopping and progress tests in test_ingest_progress.py.

    python3 ingest_stop_driver.py HOME STORE [omi ingest arguments...]

HOME is a node directory (created when missing). STORE is a JSONL file standing in for the local
relay: events are kept across runs and, like strfry, an event id is stored once. Source data come
from the fixtures through test_ingest.FixtureWeb; the author key is test_ingest.FakeSigner's.
Nothing goes to the network.

Test controls (environment):
  DRIVER_KILL_AT     stage name: the process sends itself a signal when that progress stage starts;
                     publish:N: after the Nth event is stored
  DRIVER_KILL_SIG    INT (default) or TERM
  DRIVER_KILL_TWICE  1: send the signal a second time once the first has been seen (forced exit)
  DRIVER_COMMIT      6529 fixture commit that commits/main answers (default COMMIT_A)
  DRIVER_SLOW        seconds to pause at every safe point (sets Ingest._slow)
"""
import json
import os
import signal
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_ingest as T  # noqa: E402  (puts node/lib on sys.path)

G, P, CLI = T.G, T.G.P, T.CLI

home, store = sys.argv[1], sys.argv[2]
argv = sys.argv[3:]
if not os.path.exists(os.path.join(home, "omi.conf")):
    os.makedirs(os.path.dirname(os.path.abspath(home)), exist_ok=True)
    made = T.make_home(os.path.dirname(os.path.abspath(home)))
    if os.path.abspath(made) != os.path.abspath(home):
        os.rename(made, home)

kill_at = os.environ.get("DRIVER_KILL_AT", "")
kill_sig = signal.SIGTERM if os.environ.get("DRIVER_KILL_SIG") == "TERM" else signal.SIGINT
twice = os.environ.get("DRIVER_KILL_TWICE") == "1"
fired = []


def fire():
    if fired:
        return
    fired.append(1)
    os.kill(os.getpid(), kill_sig)
    if twice:
        while not P.CANCEL.requested:   # the handler runs between bytecodes
            pass
        os.kill(os.getpid(), kill_sig)


class FileRelay:
    def __init__(self, node):
        self.node = node

    def events(self):
        out = {}
        if os.path.exists(store):
            with open(store, encoding="utf-8") as fh:
                for line in fh:
                    if line.strip():
                        ev = json.loads(line)
                        out.setdefault(ev["id"], ev)
        return list(out.values())

    def present(self, ids):
        have = {e["id"] for e in self.events()}
        return {i for i in ids if i in have}

    def ready(self):
        return True

    def publish(self, ev):
        if ev["id"] in self.present([ev["id"]]):
            return False, "duplicate: have this event"
        with open(store, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(ev, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        FileRelay.count += 1
        if kill_at.startswith("publish:") and FileRelay.count == int(kill_at.split(":")[1]):
            fire()
        return True, ""


FileRelay.count = 0
web = T.FixtureWeb(os.environ.get("DRIVER_COMMIT") or T.COMMIT_A)
_make_fetcher = G.make_fetcher


def make_fetcher(cache_dir, **kw):
    kw.update(opener=web, min_interval=0, retries=0)
    return _make_fetcher(cache_dir, **kw)


_stage = P.Progress.stage


def stage(self, name, total=None, source=None, unit="records"):
    _stage(self, name, total, source, unit)
    if kill_at and name == kill_at:
        fire()


G.Ingest._slow = float(os.environ.get("DRIVER_SLOW") or 0)
G.LocalRelay = FileRelay
G.Signer = lambda node: T.FakeSigner()
G.make_fetcher = make_fetcher
P.Progress.stage = stage
sys.exit(G.main(CLI.Node(home), argv))
