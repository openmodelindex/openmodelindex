"""omi: command-line operator tool for an OMI pilot node (draft 0.2).

The node is unmodified strfry plus OMI configuration, the omi-policy plugin and
this wrapper. Replication uses `strfry sync --dir both` (NIP-77); signing and
signature checks use `nak`. Python standard library only.
"""

import argparse
import concurrent.futures
import configparser
import gzip
import hashlib
import ipaddress
import json
import os
import random
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import omi_validate as V  # noqa: E402

VERSION = "0.2.0-pilot"
LIB = os.path.dirname(os.path.realpath(__file__))
DEFAULT_HOME = os.environ.get("OMI_HOME") or os.path.join(os.path.expanduser("~"), ".omi")
SNAPSHOT_FORMAT = "omi-snapshot-0.2"
KINDS_FILTER = {"kinds": sorted(V.KINDS)}

DEFAULT_CONF = """\
# OMI node configuration (pilot draft 0.2). Edit, then run `omi config` or restart.
[node]
name = {name}
# Loopback by default. Put a TLS reverse proxy in front for peers on other hosts.
bind = {bind}
port = {port}

[sync]
# Seconds between rounds when running `omi sync --loop`, plus random jitter.
interval = 300
jitter = 60
# Per-peer limit for one sync attempt, and seconds without activity before abort.
timeout = 300
idle_timeout = 60
# Peers synchronized at the same time.
concurrency = 2
# Upper bound for exponential backoff after failures, in seconds.
max_backoff = 3600
# Transfer passes per peer before unexplained differences are reported as partial
# (events can arrive from another peer while this one is syncing).
max_passes = 3

[limits]
# Snapshot import bounds (uncompressed).
max_import_bytes = 4294967296
max_import_events = 5000000
"""

DEFAULT_POLICY = """\
# Local admission policy for this node. Changes apply to the next event; no restart needed.
# Events must also pass the OMI 0.2 profile checks, which are not configurable here.
[policy]
# If non-empty, only these authors (64-hex pubkeys, space separated) are accepted.
allow_authors =
# Authors never accepted by this node.
block_authors =
# Event ids this node's operator removed; used by `omi remove`. One id per line.
deny_ids_file = deny-ids.txt
"""


# ---------------------------------------------------------------- utilities

class OmiError(Exception):
    pass


def die(msg, code=1):
    print("omi: " + msg, file=sys.stderr)
    sys.exit(code)


def find_tool(name):
    env = os.environ.get("OMI_" + name.upper())
    if env:
        return env
    here = os.path.join(os.path.dirname(os.path.dirname(LIB)), "bin", name)  # <prefix>/lib/omi -> <prefix>/bin
    if os.path.isfile(here) and os.access(here, os.X_OK):
        return here
    found = shutil.which(name)
    if not found:
        raise OmiError("cannot find %s; run install.sh or set OMI_%s" % (name, name.upper()))
    return found


class Node:
    def __init__(self, home):
        self.home = os.path.abspath(home)
        self.conf_path = os.path.join(self.home, "omi.conf")
        self.cp = configparser.ConfigParser()
        if os.path.exists(self.conf_path):
            self.cp.read(self.conf_path)

    # paths
    def p(self, *parts):
        return os.path.join(self.home, *parts)

    @property
    def exists(self):
        return os.path.exists(self.conf_path)

    def require(self):
        if not self.exists:
            raise OmiError("no node at %s; run `omi init` (or pass --home)" % self.home)

    def get(self, sec, key, fallback=None, cast=str):
        try:
            return cast(self.cp.get(sec, key))
        except (configparser.Error, ValueError):
            return fallback

    @property
    def port(self):
        return self.get("node", "port", 7777, int)

    @property
    def bind(self):
        return self.get("node", "bind", "127.0.0.1")

    @property
    def local_url(self):
        host = "127.0.0.1" if self.bind in ("0.0.0.0", "", "127.0.0.1") else self.bind
        if ":" in host:
            host = "[%s]" % host
        return "ws://%s:%d" % (host, self.port)

    def strfry(self, *args, **kw):
        cmd = [find_tool("strfry"), "--config=" + self.p("strfry.conf")] + list(args)
        return subprocess.run(cmd, capture_output=True, text=True, **kw)

    # peers
    def peers(self):
        try:
            with open(self.p("peers.txt"), encoding="utf-8") as fh:
                return [l.strip() for l in fh if l.strip() and not l.lstrip().startswith("#")]
        except OSError:
            return []

    def write_peers(self, peers):
        _atomic_write(self.p("peers.txt"), "# One peer WebSocket URL per line.\n" + "".join(u + "\n" for u in peers))

    # state
    def load_state(self):
        try:
            with open(self.p("state", "peers.json"), encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            return {}

    def save_state(self, state):
        _atomic_write(self.p("state", "peers.json"), json.dumps(state, indent=1, sort_keys=True))

    def pid(self):
        try:
            with open(self.p("state", "relay.pid")) as fh:
                pid = int(fh.read().strip())
            os.kill(pid, 0)
            return pid
        except (OSError, ValueError):
            return None


def _atomic_write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _conf_str(s):
    if '"' in s or "\\" in s or "\n" in s:
        raise OmiError("value %r contains characters not allowed in strfry config" % s)
    return '"%s"' % s


def render_strfry_conf(node):
    """strfry configuration: upstream defaults plus OMI operator-profile overrides."""
    plugin = node.p("policy-plugin.sh")
    plugin_cmd = plugin if " " not in plugin else shlex.quote(plugin)
    return """\
# Generated by `omi config` from omi.conf. Do not edit; changes are overwritten.
# Values not listed use strfry's built-in defaults (pinned commit, see node/VERSIONS).
db = {db}

dbParams {{
    # 64 GiB address space; LMDB only uses what it needs.
    mapsize = 68719476736
}}

events {{
    # OPERATOR-PROFILE: retain valid historical events (upstream default drops > 3 years).
    rejectEventsOlderThanSeconds = 3153600000
    # Bounded future skew.
    rejectEventsNewerThanSeconds = 900
    rejectEphemeralEventsOlderThanSeconds = 60
    ephemeralEventsLifetimeSeconds = 300
    maxEventSize = 65536
    maxNumTags = 256
    maxTagValSize = 4096
}}

relay {{
    bind = {bind}
    port = {port}
    nofiles = 4096
    realIpHeader = ""
    info {{
        name = {name}
        description = "Open Model Index node (pilot draft 0.2). Limits: event 65536 bytes, 256 tags, tag value 4096 bytes, short labels 256 bytes, created_at at most 900 s in the future, no lower bound."
        nips = "[1,11,77]"
    }}
    maxWebsocketPayloadSize = 131072
    autoPingSeconds = 55
    writePolicy {{
        plugin = {plugin}
        timeoutSeconds = 10
    }}
    negentropy {{
        enabled = true
        # A filtered sync over this many events fails with NEG-ERR (never truncates).
        maxSyncEvents = 1000000
    }}
}}
""".format(db=_conf_str(node.p("db") + "/"), bind=_conf_str(node.bind), port=int(node.port),
           name=_conf_str(node.get("node", "name", "omi-node")), plugin=_conf_str(plugin_cmd))


def write_runtime_files(node):
    plugin = "#!/bin/sh\n# Generated by omi. Runs the OMI write-policy plugin for strfry.\nOMI_HOME=%s\nexport OMI_HOME\nexec %s %s\n" % (
        shlex.quote(node.home), shlex.quote(sys.executable), shlex.quote(os.path.join(LIB, "omi-policy")))
    _atomic_write(node.p("policy-plugin.sh"), plugin, 0o755)
    _atomic_write(node.p("strfry.conf"), render_strfry_conf(node))


# ---------------------------------------------------------------- init / config / keys

def cmd_init(node, a):
    if node.exists:
        raise OmiError("%s already contains a node; refusing to overwrite" % node.home)
    if os.path.isdir(node.home) and os.listdir(node.home):
        raise OmiError("%s is not empty; choose an empty or new directory" % node.home)
    for d in ("", "db", "logs", "state", "keys", "snapshots"):
        os.makedirs(node.p(d), exist_ok=True)
    os.chmod(node.home, 0o700)
    os.chmod(node.p("keys"), 0o700)
    _atomic_write(node.conf_path, DEFAULT_CONF.format(name=a.name, bind=a.bind, port=a.port))
    _atomic_write(node.p("policy.conf"), DEFAULT_POLICY)
    _atomic_write(node.p("deny-ids.txt"), "# Event ids removed by this operator (one per line).\n")
    node.cp.read(node.conf_path)
    node.write_peers([])
    write_runtime_files(node)
    print("Initialized OMI node in %s (relay %s)" % (node.home, node.local_url))
    print("Next: `omi start`, then `omi peer add <url>` and `omi sync`.")


def cmd_config(node, a):
    node.require()
    write_runtime_files(node)
    print("Wrote %s" % node.p("strfry.conf"))
    if node.pid():
        print("Restart the relay to apply: omi stop && omi start")


def key_path(node):
    return node.p("keys", "author.key")


def read_key(node):
    try:
        with open(key_path(node)) as fh:
            k = fh.read().strip()
    except OSError:
        raise OmiError("no author key; run `omi key new` (or `omi key import`)")
    if not V.HEX64.match(k):
        raise OmiError("author key file is not 64 lowercase hex")
    return k


def nak(*args, input=None, env_key=None, timeout=60):
    env = dict(os.environ)
    env.pop("NOSTR_SECRET_KEY", None)
    if env_key:
        env["NOSTR_SECRET_KEY"] = env_key
    return subprocess.run([find_tool("nak")] + list(args), input=input if input is not None else "",
                          capture_output=True, text=True, env=env, timeout=timeout)


def pubkey_of(sec):
    # The secret goes to nak on stdin, never on the command line (visible to other users).
    r = nak("key", "public", input=sec + "\n")
    pk = r.stdout.strip()
    if r.returncode != 0 or not V.HEX64.match(pk):
        raise OmiError("nak key public failed: " + r.stderr.strip())
    return pk


def author_pubkey(node):
    """Public key of the author key, from keys/author.pub (written at key creation)."""
    try:
        with open(node.p("keys", "author.pub")) as fh:
            pk = fh.read().strip()
        if V.HEX64.match(pk):
            return pk
    except OSError:
        pass
    pk = pubkey_of(read_key(node))
    _atomic_write(node.p("keys", "author.pub"), pk + "\n")
    return pk


def cmd_key(node, a):
    node.require()
    path = key_path(node)
    if a.action == "new":
        if os.path.exists(path):
            raise OmiError("author key already exists at %s; refusing to overwrite" % path)
        r = nak("key", "generate")
        sec = r.stdout.strip()
        if r.returncode != 0 or not V.HEX64.match(sec):
            raise OmiError("nak key generate failed")
        _atomic_write(path, sec + "\n", 0o600)
        _atomic_write(node.p("keys", "author.pub"), pubkey_of(sec) + "\n")
        print("author pubkey: " + author_pubkey(node))
    elif a.action == "import":
        if os.path.exists(path):
            raise OmiError("author key already exists at %s; refusing to overwrite" % path)
        sec = sys.stdin.readline().strip().lower()
        if not V.HEX64.match(sec):
            raise OmiError("expected a 64-hex secret key on stdin")
        _atomic_write(path, sec + "\n", 0o600)
        _atomic_write(node.p("keys", "author.pub"), pubkey_of(sec) + "\n")
        print("author pubkey: " + author_pubkey(node))
    else:
        print(author_pubkey(node))


# ---------------------------------------------------------------- relay process

def relay_info(node, timeout=3):
    req = urllib.request.Request(node.local_url.replace("ws://", "http://"), headers={"Accept": "application/nostr+json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(65536).decode("utf-8"))


def _rotate(path, keep_bytes=10 * 1024 * 1024):
    if os.path.exists(path) and os.path.getsize(path) > keep_bytes:
        os.replace(path, path + ".1")


def cmd_start(node, a):
    node.require()
    write_runtime_files(node)
    if node.pid():
        print("relay already running (pid %d) on %s" % (node.pid(), node.local_url))
        return
    cmd = [find_tool("strfry"), "--config=" + node.p("strfry.conf"), "relay"]
    if a.foreground:
        with open(node.p("state", "relay.pid"), "w") as fh:
            fh.write(str(os.getpid()))
        os.execv(cmd[0], cmd)
    log = node.p("logs", "relay.log")
    _rotate(log)
    with open(log, "a") as out:
        proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                start_new_session=True)
    with open(node.p("state", "relay.pid"), "w") as fh:
        fh.write(str(proc.pid))
    for _ in range(50):
        if proc.poll() is not None:
            raise OmiError("relay exited (code %s); see %s" % (proc.returncode, log))
        try:
            relay_info(node, timeout=0.5)
            print("relay started (pid %d) on %s" % (proc.pid, node.local_url))
            return
        except Exception:
            time.sleep(0.2)
    raise OmiError("relay did not answer on %s; see %s" % (node.local_url, log))


def cmd_stop(node, a):
    node.require()
    pid = node.pid()
    if not pid:
        print("relay not running")
        return
    os.kill(pid, signal.SIGTERM)
    for _ in range(50):
        try:
            os.kill(pid, 0)
            time.sleep(0.1)
        except OSError:
            break
    else:
        os.kill(pid, signal.SIGKILL)
    try:
        os.remove(node.p("state", "relay.pid"))
    except OSError:
        pass
    print("relay stopped")


def count_events(node):
    r = node.strfry("scan", "--count", json.dumps(KINDS_FILTER))
    m = re.findall(r"(\d+)\s*$", r.stdout.strip())
    return int(m[-1]) if m else None


def cmd_status(node, a):
    node.require()
    pid = node.pid()
    out = {"home": node.home, "relay": node.local_url, "running": bool(pid), "pid": pid,
           "events": count_events(node), "peers": {}}
    if pid:
        try:
            info = relay_info(node)
            out["nip11"] = {"name": info.get("name"), "supported_nips": info.get("supported_nips"),
                            "version": info.get("version")}
        except Exception as e:
            out["nip11_error"] = str(e)
    state = node.load_state()
    for u in node.peers():
        out["peers"][u] = state.get(u, {"last_status": "never synced"})
    try:
        out["author"] = author_pubkey(node)
    except OmiError:
        out["author"] = None
    if a.json:
        print(json.dumps(out, indent=1))
        return
    print("node:    %s" % out["home"])
    print("relay:   %s  %s" % (out["relay"], "running (pid %d)" % pid if pid else "stopped"))
    print("events:  %s" % out["events"])
    print("author:  %s" % (out["author"] or "(none; `omi key new` to publish)"))
    if not out["peers"]:
        print("peers:   (none)")
    for u, st in out["peers"].items():
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st["last_attempt"])) if st.get("last_attempt") else "-"
        print("peer:    %s  %s  (last attempt %s%s)" % (u, st.get("last_status"), when,
              ", %d consecutive failures" % st["failures"] if st.get("failures") else ""))


# ---------------------------------------------------------------- peers

def check_peer_url(url, allow_insecure):
    try:
        p = urllib.parse.urlsplit(url)
        p.port
    except ValueError as e:
        raise OmiError("invalid peer URL: %s" % e)
    if p.scheme not in ("ws", "wss") or not p.hostname or p.username or p.password or p.query or p.fragment:
        raise OmiError("peer URL must be ws:// or wss://host[:port][/path] without credentials, query or fragment")
    if V.has_control(url) or " " in url:
        raise OmiError("peer URL contains whitespace or control characters")
    if p.scheme == "ws" and not allow_insecure:
        host = p.hostname
        try:
            loop = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loop = host == "localhost"
        if not loop:
            raise OmiError("plain ws:// is only allowed for loopback peers; use wss:// (or --insecure for isolated test networks)")
    return url.rstrip("/") if p.path in ("", "/") else url


def cmd_peer(node, a):
    node.require()
    peers = node.peers()
    if a.action == "list":
        for u in peers:
            print(u)
        return
    url = check_peer_url(a.url, a.insecure)
    if a.action == "add":
        if url in peers:
            print("already configured: " + url)
            return
        if url in (node.local_url, node.local_url.replace("127.0.0.1", "localhost")):
            raise OmiError("refusing to add this node as its own peer")
        node.write_peers(peers + [url])
        print("added peer " + url)
    else:
        if url not in peers:
            raise OmiError("not a configured peer: " + url)
        node.write_peers([u for u in peers if u != url])
        st = node.load_state()
        st.pop(url, None)
        node.save_state(st)
        print("removed peer " + url)


# ---------------------------------------------------------------- sync

RE_RECONCILE = re.compile(r"Set reconcile complete\. Have (\d+) need (\d+)")
# Local refusals: the OMI policy plugin, or strfry's own checks (signature, id, timestamps).
RE_LOCAL_REJECT = re.compile(r"(?:write policy blocked event|Rejected event) ([0-9a-f]{64}): (.*)$")
RE_REMOTE_REJECT = re.compile(r"Unable to upload event ([0-9a-f]{64}): (.*)$")
RE_WRITER = re.compile(r"Writer: added: (\d+) dups: (\d+)")
RE_ERR = re.compile(r"\]\s*ERR\|\s*(.*)$")
RE_MISSING = re.compile(r"^(have|need),([0-9a-f]{64})\s*$")


def _strfry_sync(node, url, extra, timeout, idle):
    cmd = ["sync", url, "--timeout=%d" % idle] + extra
    try:
        r = node.strfry(*cmd, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, "timed out after %ds" % timeout
    return r, None


def sync_peer(node, url):
    """One bidirectional sync with verification. Returns a result dict.

    A transfer pass is followed by a verification pass (--print-missing). Events that
    differ only because one side refused them are policy differences. Anything else is
    retried with another transfer pass: events can arrive locally from another peer
    while this one is syncing, and the peer stores uploads asynchronously. Only
    differences that survive max passes are reported as partial.
    """
    timeout = node.get("sync", "timeout", 300, int)
    idle = node.get("sync", "idle_timeout", 60, int)
    passes = max(1, node.get("sync", "max_passes", 3, int))
    t0 = time.time()
    res = {"peer": url, "started": int(t0), "added": 0, "dups": 0}
    local, remote = {}, {}
    for n in range(passes):
        r, err = _strfry_sync(node, url, ["--dir=both"], timeout, idle)
        if r is None or r.returncode != 0:
            errs = [] if r is None else [m.group(1).strip() for m in map(RE_ERR.search, (r.stdout + r.stderr).splitlines()) if m]
            res.update(status="failed" if n == 0 else "partial",
                       error=err or ("; ".join(errs[-2:]) or "strfry sync exited %d" % r.returncode))
            res["elapsed"] = round(time.time() - t0, 2)
            return res
        text = r.stdout + "\n" + r.stderr
        m = RE_RECONCILE.search(text)
        if not m:
            res.update(status="failed", error="no reconciliation result in strfry output")
            return res
        if n == 0:
            res["have"], res["need"] = int(m.group(1)), int(m.group(2))
        for w in RE_WRITER.finditer(text):  # one line per writer batch
            res["added"] += int(w.group(1))
            res["dups"] += int(w.group(2))
        local.update({m.group(1): m.group(2) for m in map(RE_LOCAL_REJECT.search, text.splitlines()) if m})
        remote.update({m.group(1): m.group(2) for m in map(RE_REMOTE_REJECT.search, text.splitlines()) if m})

        # Verification: which ids still differ, without transferring anything.
        unexplained = None
        for attempt in range(3):
            if attempt:
                time.sleep(0.5 * attempt)
            v, err = _strfry_sync(node, url, ["--print-missing"], timeout, idle)
            if v is None or v.returncode != 0:
                res.update(status="partial", error="verification pass failed: %s" % (err or "exit %d" % v.returncode))
                return res
            missing = {mm.group(2) for mm in map(RE_MISSING.match, v.stdout.splitlines()) if mm}
            unexplained = missing - set(local) - set(remote)
            if not unexplained:
                break
        if not unexplained:
            break
    res["passes"] = n + 1
    res["rejected_here"], res["rejected_by_peer"] = len(local), len(remote)
    res["still_different"] = len(missing)
    res["elapsed"] = round(time.time() - t0, 2)
    if unexplained:
        res.update(status="partial", error="%d events still differ after %d passes" % (len(unexplained), n + 1))
    elif missing:
        res["status"] = "complete-with-policy-differences"
    else:
        res["status"] = "complete"
    if local or remote:
        res["rejections"] = [{"id": i, "side": "here", "reason": r} for i, r in list(local.items())[:20]] + \
                            [{"id": i, "side": "peer", "reason": r} for i, r in list(remote.items())[:20]]
    return res


_state_lock = threading.Lock()


def _record(node, res):
    interval = node.get("sync", "interval", 300, int)
    max_backoff = node.get("sync", "max_backoff", 3600, int)
    with _state_lock:
        state = node.load_state()
        st = state.get(res["peer"], {})
        st["last_attempt"] = res["started"]
        st["last_status"] = res["status"]
        st["last_error"] = res.get("error")
        if res["status"].startswith("complete"):
            st["failures"] = 0
            st["last_success"] = res["started"]
            st["next_attempt"] = 0
        else:
            st["failures"] = st.get("failures", 0) + 1
            delay = min(max_backoff, interval * (2 ** (st["failures"] - 1)))
            st["next_attempt"] = int(time.time() + delay * random.uniform(0.5, 1.0))
        state[res["peer"]] = st
        node.save_state(state)
        _rotate(node.p("logs", "sync.log"))
        with open(node.p("logs", "sync.log"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(res, sort_keys=True) + "\n")


def sync_round(node, only=None, force=False, quiet=False):
    peers = [only] if only else node.peers()
    if not peers:
        if not quiet:
            print("no peers configured; `omi peer add <url>`")
        return []
    state = node.load_state()
    now = time.time()
    due = [u for u in peers if force or only or state.get(u, {}).get("next_attempt", 0) <= now]
    for u in peers:
        if u not in due and not quiet:
            print("%-40s skipped (backing off until %s)" % (u, time.strftime("%H:%M:%S", time.localtime(state[u]["next_attempt"]))))
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, node.get("sync", "concurrency", 2, int))) as ex:
        for res in ex.map(lambda u: sync_peer(node, u), due):
            _record(node, res)
            results.append(res)
            if not quiet:
                detail = "have %s need %s, added %s" % (res.get("have"), res.get("need"), res.get("added")) if "have" in res else ""
                if res.get("rejected_here") or res.get("rejected_by_peer"):
                    detail += ", rejected here %d / by peer %d" % (res["rejected_here"], res["rejected_by_peer"])
                print("%-40s %s %s%s" % (res["peer"], res["status"], detail, ("  (" + res["error"] + ")") if res.get("error") else ""))
    return results


def cmd_sync(node, a):
    node.require()
    if not node.pid():
        print("warning: local relay is not running; peers cannot sync with this node until `omi start`", file=sys.stderr)
    if not a.loop:
        res = sync_round(node, only=a.peer, force=a.force)
        if a.json:
            print(json.dumps(res, indent=1))
        if any(not r["status"].startswith("complete") for r in res):
            sys.exit(2)
        return
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    while not stop.is_set():
        node.cp.read(node.conf_path)
        sync_round(node, quiet=a.quiet)
        wait = node.get("sync", "interval", 300, int) + random.uniform(0, node.get("sync", "jitter", 60, int))
        stop.wait(wait)


# ---------------------------------------------------------------- publish / validate

def read_events_file(path):
    """Yield (lineno, text) for a JSON file holding one object, or JSONL."""
    data = sys.stdin.read() if path == "-" else open(path, encoding="utf-8").read()
    stripped = data.strip()
    if stripped.startswith("{") and "\n{" not in stripped:
        yield 1, stripped
        return
    for i, line in enumerate(data.splitlines(), 1):
        if line.strip():
            yield i, line


def sign_template(tmpl, sec):
    if not isinstance(tmpl, dict):
        raise OmiError("template is not an object")
    for f in ("id", "sig", "pubkey"):
        if f in tmpl:
            raise OmiError("template must not contain %r; omi signs it with the node's author key" % f)
    tmpl = dict(tmpl)
    tmpl.setdefault("content", "")
    tmpl.setdefault("tags", [])
    tmpl.setdefault("created_at", int(time.time()))
    r = nak("event", input=json.dumps(tmpl), env_key=sec)
    if r.returncode != 0:
        raise OmiError("nak could not sign: " + r.stderr.strip())
    ev = V.parse_event_json(r.stdout.strip().splitlines()[-1])
    for f in ("kind", "content", "tags", "created_at"):
        if ev.get(f) != tmpl[f]:
            raise OmiError("signed event differs from template in %r" % f)
    return ev


def nak_verify(ev):
    r = nak("verify", input=json.dumps(ev, ensure_ascii=False, separators=(",", ":")))
    return r.returncode == 0 and not r.stderr.strip()


def nak_verify_many(lines):
    """Verify many serialized events with one nak process; return the set of failing line indexes."""
    if not lines:
        return set()
    r = nak("verify", input="".join(l if l.endswith("\n") else l + "\n" for l in lines), timeout=3600)
    if r.returncode == 0 and not r.stderr.strip():
        return set()
    return {i for i, l in enumerate(lines) if not nak_verify(json.loads(l))}


def publish_local(node, ev):
    r = nak("event", node.local_url, input=json.dumps(ev, ensure_ascii=False, separators=(",", ":")))
    msg = (r.stderr + r.stdout).strip()
    ok = "success" in msg and "failed" not in msg
    reason = ""
    m = re.search(r"failed: msg: (.*)", msg)
    if m:
        reason = m.group(1).strip()
    elif not ok:
        reason = msg.splitlines()[-1] if msg else "unknown failure"
    return ok, reason


def normalize_template(tmpl):
    """Publication-time normalization required by SCHEMA.md: ipfs CIDv0 becomes CIDv1 base32."""
    for t in tmpl.get("tags", []):
        if isinstance(t, list) and len(t) >= 2 and t[0] == "i" and isinstance(t[1], str) and t[1].startswith("ipfs:Qm"):
            try:
                t[1] = "ipfs:" + V.cidv0_to_v1(t[1][5:])
            except ValueError:
                pass  # left as is; validation reports it


def cmd_publish(node, a):
    node.require()
    sec = read_key(node)
    if not a.dry_run and not node.pid():
        raise OmiError("relay not running; `omi start` first")
    failures = 0
    for lineno, text in read_events_file(a.file):
        try:
            tmpl = V.parse_event_json(text)
            normalize_template(tmpl)
            problems = V.validate_event(tmpl, template=True)
            if problems:
                raise OmiError("; ".join(problems))
            ev = sign_template(tmpl, sec)
            problems = V.validate_event(ev)
            if problems:
                raise OmiError("; ".join(problems))
            if a.dry_run:
                print(json.dumps(ev, ensure_ascii=False, separators=(",", ":")))
                continue
            ok, reason = publish_local(node, ev)
            if not ok:
                raise OmiError("relay rejected: " + reason)
            print("published %s (kind %d)" % (ev["id"], ev["kind"]))
        except (OmiError, ValueError) as e:
            failures += 1
            print("line %d: not published: %s" % (lineno, safe(e, 2000)), file=sys.stderr)
    if failures:
        sys.exit(2)


def cmd_validate(node, a):
    bad = 0
    n = 0
    for lineno, text in read_events_file(a.file):
        n += 1
        try:
            ev = V.parse_event_json(text)
            problems = V.validate_event(ev, template=a.template)
            if not a.template and not problems and not nak_verify(ev):
                problems = ["NIP-01 id or signature does not verify"]
        except ValueError as e:
            problems = [str(e)]
        if problems:
            bad += 1
            print("line %d: INVALID: %s" % (lineno, safe("; ".join(problems), 2000)))
        elif a.verbose:
            print("line %d: ok" % lineno)
    print("%d checked, %d invalid" % (n, bad))
    if bad:
        sys.exit(2)


# ---------------------------------------------------------------- search / show

def scan(node, filt=None):
    r = node.strfry("scan", json.dumps(filt or KINDS_FILTER))
    for line in r.stdout.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                yield json.loads(line)
            except ValueError:
                pass


def safe(text, limit=200):
    """Make untrusted text safe for a terminal: escape control, C1 and bidi characters."""
    out = []
    for ch in str(text)[:limit]:
        o = ord(ch)
        if o < 0x20 or 0x7f <= o <= 0x9f or ch in V.BIDI:
            out.append("\\u%04x" % o)
        else:
            out.append(ch)
    return "".join(out)


def human_size(v):
    if not v or not v.isdigit():
        return "-"
    n = float(v)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1000


def _summary(ev):
    t = lambda n: V.tag_value(ev, n) or "-"  # noqa: E731
    size_s = human_size(V.tag_value(ev, "size"))
    return "%s  [%s]  %s  %s  license %s  %s  by %s  %s" % (
        ev["id"][:12], ev["kind"], safe(t("title")), safe(t("format")), safe(t("license")), size_s, ev["pubkey"][:8],
        time.strftime("%Y-%m-%d", time.gmtime(ev["created_at"])))


def cmd_search(node, a):
    node.require()
    terms = [w.lower() for w in a.terms]
    listings, labels = [], {}
    for ev in scan(node):
        if ev["kind"] == V.KIND_LABEL:
            for t in ev["tags"]:
                if t[0] == "e" and len(t) > 1:
                    labels.setdefault(t[1], []).append(ev)
            continue
        if a.sha256 and a.sha256 not in V.weight_digests(ev) and \
                not any(t[0] == "file" and len(t) > 3 and t[3] == a.sha256 for t in ev["tags"]):
            continue
        if a.author and ev["pubkey"] != a.author:
            continue
        hay = " ".join([ev.get("content", "")] + [" ".join(t[1:2]) for t in ev["tags"]]).lower()
        if all(w in hay for w in terms):
            title = (V.tag_value(ev, "title") or "").lower()
            score = sum(3 if w in title else 1 for w in terms)
            listings.append((score, ev["created_at"], ev))
    listings.sort(key=lambda x: (-x[0], -x[1]))
    if a.json:
        print(json.dumps([e for _, _, e in listings[:a.limit]], indent=1))
        return
    for _, _, ev in listings[:a.limit]:
        print(_summary(ev))
        for loc in V.locators(ev):
            print("    " + loc)
        for lab in labels.get(ev["id"], []):
            print("    label: %s=%s by %s" % (safe(V.tag_value(lab, "l")), safe(V.tag_value(lab, "result")), lab["pubkey"][:8]))
    print("%d result(s)" % min(len(listings), a.limit) + (" of %d" % len(listings) if len(listings) > a.limit else ""))


def cmd_show(node, a):
    node.require()
    target = None
    events = list(scan(node))
    for ev in events:
        if ev["id"] == a.id or (len(a.id) >= 8 and ev["id"].startswith(a.id)):
            target = ev
            break
    if not target:
        raise OmiError("no event %s on this node" % a.id)
    print(json.dumps(target, indent=1, ensure_ascii=True))  # ASCII escapes keep untrusted text inert
    if target["kind"] == V.KIND_LABEL:
        return
    print("\nlocators (constructed from validated identifiers; nothing is fetched):")
    for loc in V.locators(target):
        print("  " + loc)
    print("\nlabels about this listing:")
    for ev in events:
        if ev["kind"] == V.KIND_LABEL and any(t[0] == "e" and len(t) > 1 and t[1] == target["id"] for t in ev["tags"]):
            claim, result = V.tag_value(ev, "l"), V.tag_value(ev, "result")
            note = ""
            if claim == "withdrawn" and ev["pubkey"] != target["pubkey"]:
                note = "  (not by the listing author: no effect)"
            print("  %s=%s by %s, method: %s%s" % (safe(claim), safe(result), ev["pubkey"][:8], safe(V.tag_value(ev, "method")), note))
    mine_w, mine_f = V.weight_digests(target), V.file_tuples(target)
    print("\nrelated listings (shared declared weight digests; not equivalence):")
    for ev in events:
        if ev["id"] == target["id"] or ev["kind"] == V.KIND_LABEL:
            continue
        shared = mine_w & V.weight_digests(ev)
        if shared:
            other_f = V.file_tuples(ev)
            state = "matching declared package (complete manifests identical)" if mine_f and other_f and mine_f == other_f else \
                "related package (%d shared weight digest(s))" % len(shared)
            print("  %s  %s" % (_summary(ev), state))
    sup = [t[1] for t in target["tags"] if t[0] == "e" and len(t) >= 4 and t[3] == "supersedes"]
    for s in sup:
        prev = next((e for e in events if e["id"] == s), None)
        if prev is None:
            print("\nsupersedes %s (not on this node yet)" % s[:12])
        elif prev["pubkey"] != target["pubkey"]:
            print("\nclaims to supersede %s by a different author: ignored" % s[:12])
        else:
            print("\nsupersedes %s" % s[:12])


# ---------------------------------------------------------------- snapshots

def cmd_export(node, a):
    node.require()
    out_dir = os.path.abspath(a.out or node.p("snapshots"))
    os.makedirs(out_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    base = os.path.join(out_dir, "omi-snapshot-%s" % stamp)
    jsonl = base + ".jsonl"
    cmd = [find_tool("strfry"), "--config=" + node.p("strfry.conf"), "export"]
    h, n, size = hashlib.sha256(), 0, 0
    tmp = jsonl + ".partial"
    with open(tmp, "wb") as out:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        for line in proc.stdout:
            if not line.strip():
                continue
            out.write(line)
            h.update(line)
            n += 1
            size += len(line)
        if proc.wait() != 0:
            os.remove(tmp)
            raise OmiError("strfry export failed")
    os.replace(tmp, jsonl)
    manifest = {"format": SNAPSHOT_FORMAT, "profile": V.PROFILE_MARKER, "events": n, "bytes": size,
                "sha256": h.hexdigest(), "file": os.path.basename(jsonl), "created_at": int(time.time())}
    if a.gzip:
        with open(jsonl, "rb") as src, gzip.open(jsonl + ".gz", "wb") as dst:
            shutil.copyfileobj(src, dst)
        os.remove(jsonl)
        manifest["compressed"] = {"file": os.path.basename(jsonl) + ".gz", "encoding": "gzip"}
    _atomic_write(base + ".manifest.json", json.dumps(manifest, indent=1) + "\n")
    print("exported %d events" % n)
    print("snapshot: %s" % (jsonl + (".gz" if a.gzip else "")))
    print("manifest: %s" % (base + ".manifest.json"))


def _open_snapshot(path, max_bytes):
    raw = open(path, "rb")
    if raw.read(2) == b"\x1f\x8b":
        raw.seek(0)
        stream = gzip.GzipFile(fileobj=raw)
    else:
        raw.seek(0)
        stream = raw
    read = 0
    limit = V.LIMITS["event_bytes"] + 2
    while True:
        line = stream.readline(limit)  # bounded: a huge line cannot be materialized
        if not line:
            return
        if len(line) >= limit and not line.endswith(b"\n"):
            raise OmiError("snapshot line longer than %d bytes; refusing" % V.LIMITS["event_bytes"])
        read += len(line)
        if read > max_bytes:
            raise OmiError("snapshot exceeds max_import_bytes (%d); raise it in omi.conf if intended" % max_bytes)
        yield line


def cmd_import(node, a):
    node.require()
    if not node.pid():
        raise OmiError("relay not running; `omi start` first (import goes through normal admission)")
    max_bytes = node.get("limits", "max_import_bytes", 4 << 30, int)
    max_events = node.get("limits", "max_import_events", 5000000, int)
    manifest = None
    if a.manifest:
        with open(a.manifest, encoding="utf-8") as fh:
            manifest = V.parse_event_json(fh.read(), max_bytes=1 << 20)
        if manifest.get("format") != SNAPSHOT_FORMAT:
            raise OmiError("unknown snapshot format %r" % manifest.get("format"))

    # Pass 1: integrity, strict parsing, profile validation, signature verification.
    h, size, n, staged, invalid = hashlib.sha256(), 0, 0, [], []
    work = tempfile.mkdtemp(prefix="omi-import-", dir=node.p("state"))
    staged_path = os.path.join(work, "staged.jsonl")
    try:
        with open(staged_path, "w", encoding="utf-8") as out:
            for line in _open_snapshot(a.file, max_bytes):
                h.update(line)
                size += len(line)
                if not line.strip():
                    continue
                n += 1
                if n > max_events:
                    raise OmiError("snapshot exceeds max_import_events (%d)" % max_events)
                try:
                    ev = V.parse_event_json(line)
                    problems = V.validate_event(ev)
                    if problems:
                        raise ValueError("; ".join(problems))
                    out.write(json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + "\n")
                    staged.append(ev["id"])
                except ValueError as e:
                    invalid.append((n, str(e)[:200]))
        if manifest:
            if manifest.get("sha256") != h.hexdigest() or manifest.get("bytes") != size or manifest.get("events") != n:
                raise OmiError("snapshot does not match its manifest (sha256/bytes/events); nothing imported")
            print("manifest verified: %d events, %d bytes, sha256 %s" % (n, size, h.hexdigest()[:16]))
        else:
            print("no manifest supplied: integrity of the file as a whole is not checked")
        # Signatures: one batch nak verify (the relay verifies again on upload).
        with open(staged_path, encoding="utf-8") as fh:
            staged_lines = fh.readlines()
        bad_sig = [staged[i] for i in sorted(nak_verify_many(staged_lines))]
        if bad_sig:
            keep = [l for l in open(staged_path, encoding="utf-8") if json.loads(l)["id"] not in set(bad_sig)]
            with open(staged_path, "w", encoding="utf-8") as fh:
                fh.writelines(keep)
            staged_lines = keep
            invalid += [(0, "bad id/signature %s" % i[:12]) for i in bad_sig]
        # Pass 2: normal relay admission (signature, profile, local policy) via WebSocket upload.
        # strfry upload waits for an OK per event; a relay that answers with a NOTICE
        # instead would stall it, so bound the time generously by input size.
        limit = 120 + len(staged_lines) // 50
        with open(staged_path, encoding="utf-8") as fh:
            try:
                r = subprocess.run([find_tool("strfry"), "--config=" + node.p("strfry.conf"), "upload", node.local_url],
                                   stdin=fh, capture_output=True, text=True, timeout=limit)
            except subprocess.TimeoutExpired:
                raise OmiError("upload to local relay did not finish within %ds; nothing is reported as imported" % limit)
        text = r.stdout + r.stderr
        rejected = re.findall(r'Event not written: \["OK","([0-9a-f]{64})",false,"(.*?)"\]', text)
        # strfry upload prints cumulative totals after each batch; the last line is the total.
        batches = re.findall(r"Sent (\d+) events, (\d+) accepted", text)
        sent = (int(batches[-1][0]), int(batches[-1][1])) if batches else None
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("lines read: %d, invalid before upload: %d, uploaded: %s, accepted (new or already present): %s, rejected by policy: %d" % (
        n, len(invalid), sent[0] if sent else "?", sent[1] if sent else "?", len(rejected)))
    for lineno, why in invalid[:20]:
        print("  invalid line %d: %s" % (lineno, safe(why)))
    for i, why in rejected[:20]:
        print("  rejected %s: %s" % (i[:12], safe(why)))
    if r.returncode != 0 or not sent:
        raise OmiError("upload to local relay failed")
    if sent[0] != len(staged_lines) or sent[1] + len(rejected) != sent[0]:
        raise OmiError("upload incomplete: staged %d, sent %d, accepted %d, rejected %d"
                       % (len(staged_lines), sent[0], sent[1], len(rejected)))
    if invalid or rejected:
        print("import PARTIAL: some events were not admitted (listed above)")
        sys.exit(2)
    print("import complete")


# ---------------------------------------------------------------- remove

def cmd_remove(node, a):
    node.require()
    if not V.HEX64.match(a.id):
        raise OmiError("give the full 64-hex event id")
    path = node.p("deny-ids.txt")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(a.id + ("  # " + a.reason.replace("\n", " ") if a.reason else "") + "\n")
    r = node.strfry("delete", "--filter=" + json.dumps({"ids": [a.id]}))
    if r.returncode != 0:
        raise OmiError("strfry delete failed: " + r.stderr.strip()[-300:])
    print("removed %s locally and added it to deny-ids.txt (other nodes are not affected)" % a.id)


# ---------------------------------------------------------------- doctor

def cmd_doctor(node, a):
    node.require()
    checks = []

    def check(name, ok, detail=""):
        checks.append(ok)
        print("%s  %s%s" % ("ok  " if ok else "FAIL", name, ("  (" + detail + ")") if detail else ""))

    for tool in ("strfry", "nak"):
        try:
            find_tool(tool)
            check("%s found" % tool, True, find_tool(tool))
        except OmiError as e:
            check("%s found" % tool, False, str(e))
    conf = open(node.p("strfry.conf")).read() if os.path.exists(node.p("strfry.conf")) else ""
    check("historical events retained", "rejectEventsOlderThanSeconds = 3153600000" in conf)
    check("policy plugin configured", "policy-plugin.sh" in conf)
    check("bound to loopback", node.bind in ("127.0.0.1", "::1", "localhost"), node.bind)
    mode = os.stat(node.p("keys")).st_mode & 0o777
    check("keys directory private", mode == 0o700, oct(mode))
    if os.path.exists(key_path(node)):
        check("author key private", os.stat(key_path(node)).st_mode & 0o777 == 0o600)
    for u in node.peers():
        check("peer uses wss", u.startswith("wss://") or "127.0.0.1" in u or "localhost" in u, u)
    if node.pid():
        try:
            info = relay_info(node)
            check("relay answers NIP-11", True, "nips %s" % info.get("supported_nips"))
        except Exception as e:
            check("relay answers NIP-11", False, str(e))
    if not all(checks):
        sys.exit(2)


# ---------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(prog="omi", description="Operate an Open Model Index node (pilot draft 0.2).")
    ap.add_argument("--home", default=DEFAULT_HOME, help="node directory (default $OMI_HOME or ~/.omi)")
    ap.add_argument("--version", action="version", version="omi " + VERSION)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="create a new node directory")
    s.add_argument("--name", default="omi-node")
    s.add_argument("--bind", default="127.0.0.1")
    s.add_argument("--port", type=int, default=7777)
    s.set_defaults(fn=cmd_init)
    sub.add_parser("config", help="regenerate strfry.conf from omi.conf").set_defaults(fn=cmd_config)
    s = sub.add_parser("key", help="author key: new, import (hex on stdin) or show")
    s.add_argument("action", choices=["new", "import", "show"])
    s.set_defaults(fn=cmd_key)
    s = sub.add_parser("start", help="start the relay")
    s.add_argument("--foreground", action="store_true", help="run in the foreground (for systemd)")
    s.set_defaults(fn=cmd_start)
    sub.add_parser("stop", help="stop the relay").set_defaults(fn=cmd_stop)
    s = sub.add_parser("status", help="relay, event count, peers and last sync results")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status)
    s = sub.add_parser("peer", help="manage peers")
    s.add_argument("action", choices=["add", "remove", "list"])
    s.add_argument("url", nargs="?")
    s.add_argument("--insecure", action="store_true", help="allow ws:// to non-loopback hosts (isolated test networks only)")
    s.set_defaults(fn=cmd_peer)
    s = sub.add_parser("sync", help="bidirectional NIP-77 sync with peers")
    s.add_argument("--peer", help="sync only this URL (need not be configured)")
    s.add_argument("--force", action="store_true", help="ignore backoff")
    s.add_argument("--loop", action="store_true", help="keep syncing every interval (+jitter)")
    s.add_argument("--quiet", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_sync)
    s = sub.add_parser("publish", help="sign templates with the author key and publish to this node")
    s.add_argument("file", help="JSON or JSONL file of unsigned event templates, or - for stdin")
    s.add_argument("--dry-run", action="store_true", help="sign and validate, print, do not publish")
    s.set_defaults(fn=cmd_publish)
    s = sub.add_parser("validate", help="check events (or templates) against the OMI 0.2 profile")
    s.add_argument("file")
    s.add_argument("--template", action="store_true", help="input is unsigned templates")
    s.add_argument("-v", "--verbose", action="store_true")
    s.set_defaults(fn=cmd_validate)
    s = sub.add_parser("search", help="search local listings")
    s.add_argument("terms", nargs="*")
    s.add_argument("--sha256", help="listings declaring this file digest")
    s.add_argument("--author", help="hex pubkey")
    s.add_argument("--limit", type=int, default=20)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_search)
    s = sub.add_parser("show", help="show one event with labels and related listings")
    s.add_argument("id")
    s.set_defaults(fn=cmd_show)
    s = sub.add_parser("export", help="write a snapshot (JSONL) and its manifest")
    s.add_argument("--out", help="directory (default <home>/snapshots)")
    s.add_argument("--gzip", action="store_true")
    s.set_defaults(fn=cmd_export)
    s = sub.add_parser("import", help="verify and import a snapshot through normal admission")
    s.add_argument("file")
    s.add_argument("--manifest", help="manifest to verify the snapshot against")
    s.set_defaults(fn=cmd_import)
    s = sub.add_parser("remove", help="remove an event locally and never re-admit it")
    s.add_argument("id")
    s.add_argument("--reason", default="")
    s.set_defaults(fn=cmd_remove)
    sub.add_parser("doctor", help="check installation and configuration").set_defaults(fn=cmd_doctor)

    a = ap.parse_args(argv)
    if a.cmd == "peer" and a.action != "list" and not a.url:
        ap.error("peer %s needs a URL" % a.action)
    node = Node(a.home)
    try:
        a.fn(node, a)
    except OmiError as e:
        die(str(e))
    except KeyboardInterrupt:
        die("interrupted", 130)


if __name__ == "__main__":
    main()
