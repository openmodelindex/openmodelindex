"""A disposable local OMI node for the browser interaction test: strfry relay, nak signing, omi-web.

    OMI_STRFRY=/path/strfry OMI_NAK=/path/nak python3 node/tests/browser/disposable_node.py RELAY_PORT HTTP_PORT

Creates a node in a temporary folder, starts its relay on 127.0.0.1:RELAY_PORT, publishes the seed catalog
(node/tests/fixtures/web/catalog-initial-listings.jsonl, signed with the node's key through `omi publish`) and the
synthetic extreme data (node/tests/fixtures/web/synthetic-extreme.jsonl, re-signed with nak by one throwaway key
per original signer, label targets remapped to the new ids), then serves omi-web with the pirAItebay branding on
127.0.0.1:HTTP_PORT. Prints "ready <http-url>" when the pages are built, and stops the relay and deletes the
folder on exit (Ctrl-C or SIGTERM). Nothing is sent anywhere but the local relay; the default IPFS gateways are only
written into links.
"""
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = os.path.abspath(os.path.join(HERE, "..", ".."))
FIXTURES = os.path.join(HERE, "..", "fixtures", "web")
STRFRY = os.environ.get("OMI_STRFRY") or shutil.which("strfry")
NAK = os.environ.get("OMI_NAK") or shutil.which("nak")


def main():
    relay_port, http_port = int(sys.argv[1]), int(sys.argv[2])
    if not (STRFRY and NAK):
        sys.exit("strfry and nak are required (set OMI_STRFRY and OMI_NAK)")
    tmp = tempfile.mkdtemp(prefix="omi-disposable-")
    home = os.path.join(tmp, "node")
    env = dict(os.environ, OMI_STRFRY=STRFRY, OMI_NAK=NAK)
    web = None

    def omi(*args, input=None):
        r = subprocess.run([sys.executable, os.path.join(NODE, "bin", "omi"), "--home", home] + list(args),
                           input=input or "", capture_output=True, text=True, env=env, timeout=120)
        if r.returncode != 0:
            raise RuntimeError("omi %s failed: %s %s" % (args, r.stdout, r.stderr))
        return r.stdout + r.stderr

    def stop(*_):
        if web and web.poll() is None:
            web.terminate()
        try:
            omi("stop")
        except Exception:
            pass
        shutil.rmtree(tmp, ignore_errors=True)
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        omi("init", "--name", "disposable-v027", "--port", str(relay_port))
        omi("key", "new")
        omi("start")
        relay = "ws://127.0.0.1:%d" % relay_port
        n, first = 0, None
        with open(os.path.join(FIXTURES, "catalog-initial-listings.jsonl"), encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    out = omi("publish", "-", input=line)
                    m = re.search(r"published ([0-9a-f]{64})", out)
                    if m:
                        n += 1
                        first = first or m.group(1)
        ids, signed = {}, 0
        with open(os.path.join(FIXTURES, "synthetic-extreme.jsonl"), encoding="utf-8") as fh:
            events = [json.loads(line) for line in fh if line.strip()]
        for ev in sorted(events, key=lambda e: e["kind"] == 1985):  # listings first, then labels about them
            sec = hashlib.sha256(b"omi disposable signer " + ev["pubkey"].encode()).hexdigest()
            tags = [[t[0], ids.get(t[1], t[1])] + t[2:] if t[0] == "e" and len(t) > 1 else t for t in ev["tags"]]
            base = {"kind": ev["kind"], "created_at": ev["created_at"], "tags": tags, "content": ev["content"]}
            r = subprocess.run([NAK, "event", "--sec", sec, relay], input=json.dumps(base), capture_output=True,
                               text=True, timeout=60)
            try:
                new = json.loads(r.stdout.strip().splitlines()[0])
            except (ValueError, IndexError):
                print("could not sign %s: %s" % (ev["id"][:12], r.stderr.strip()[:200]), file=sys.stderr)
                continue
            ids[ev["id"]] = new["id"]
            if "success" in r.stderr or "ok" in r.stderr.lower():
                signed += 1
        # One security warning by a throwaway verifier about the first seed listing, so a warned option of a real
        # catalog model appears in a row menu (the synthetic warnings are about packages past the first ten lines).
        if first:
            warn = {"kind": 1985, "content": "Test warning from the disposable node: shown before any link.",
                    "tags": [["t", "omi-v0.2"], ["L", "org.openmodelindex"], ["l", "security_warning", "org.openmodelindex"],
                             ["e", first], ["result", "confirmed"], ["observed_at", "1797000000"],
                             ["method", "manual check"]]}
            subprocess.run([NAK, "event", "--sec", hashlib.sha256(b"omi disposable verifier").hexdigest(), relay],
                           input=json.dumps(warn), capture_output=True, text=True, timeout=60)
        print("published %d catalog listings and %d synthetic events" % (n, signed), file=sys.stderr, flush=True)
        brand = os.path.join(NODE, "web", "brands", "piraitebay.conf")
        web = subprocess.Popen([sys.executable, os.path.join(NODE, "bin", "omi-web"), "--home", home, "--bind",
                                "127.0.0.1", "--port", str(http_port), "--brand", brand], env=env)
        import time
        import urllib.request
        for _ in range(120):
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/api/models" % http_port, timeout=5) as r:
                    if json.loads(r.read()).get("total", 0) > 0:
                        break
            except Exception:
                pass
            time.sleep(1)
        print("ready http://127.0.0.1:%d" % http_port, flush=True)
        web.wait()
    finally:
        stop()


if __name__ == "__main__":
    main()
