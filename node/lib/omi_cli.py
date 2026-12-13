"""omi: command-line operator tool for an OMI pilot node (draft 0.2).

The node is unmodified strfry plus OMI configuration, the omi-policy plugin and
this wrapper. Replication uses `strfry sync --dir both` (NIP-77); signing and
signature checks use `nak`. Python standard library only.

Resource rules followed throughout: input files and subprocess output are read
as bounded streams, never whole into memory; child processes get a minimal
environment; files that may be predictable or shared are created exclusively.
"""

import argparse
import concurrent.futures
import configparser
import contextlib
import errno
import fcntl
import getpass
import gzip
import hashlib
import heapq
import ipaddress
import json
import os
import random
import re
import shlex
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zlib

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import omi_validate as V  # noqa: E402

VERSION = "0.2.6"
LIB = os.path.dirname(os.path.realpath(__file__))
DEFAULT_HOME = os.environ.get("OMI_HOME") or os.path.join(os.path.expanduser("~"), ".omi")
SNAPSHOT_FORMAT = "omi-snapshot-0.2"
KINDS_FILTER = {"kinds": sorted(V.KINDS)}
LISTING_FILTER = {"kinds": [V.KIND_TORRENT, V.KIND_LISTING]}
MAX_LINE = V.LIMITS["event_bytes"] + 2   # one serialized event plus newline
MAX_LOG_LINE = 16384                     # longest strfry output line kept (rest is discarded)
MAX_TRACKED_IDS = 1000000                # per sync session, for explaining differences
GIB = 1 << 30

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
# strfry's sync client does not verify TLS certificates, so omi checks each wss://
# peer's certificate and hostname first and refuses the sync if the check fails.
# Extra CA certificates (PEM) to trust in addition to the system store, e.g. a
# private CA for a test network. Empty: system store only.
ca_file =

[limits]
# Snapshot import bounds (uncompressed).
max_import_bytes = 4294967296
max_import_events = 5000000
# Largest accepted ratio of uncompressed to compressed size for gzip snapshots.
max_gzip_ratio = 50
# Imports and exports stop, and `omi doctor` fails, when free disk space on the
# node's file system would fall below this many bytes.
min_free_bytes = 1073741824

[logs]
# strfry's relay log records the IP address of every connection and cannot be
# told not to. omi keeps it at most this many days (rotated on `omi start` and
# every sync round). 0 = do not keep a relay log at all.
retention_days = 7
# The relay log is also rotated when it grows beyond this size.
max_bytes = 10485760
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

# Environment passed to strfry (and through it to the policy plugin). Nothing
# else from the operator's environment reaches long-running children: no keys,
# tokens or proxy settings.
CHILD_ENV_KEEP = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "LC_MESSAGES", "TZ", "TMPDIR", "USER", "LOGNAME")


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


def child_env():
    return {k: v for k, v in os.environ.items() if k in CHILD_ENV_KEEP or k.startswith("LC_")}


def free_bytes(path):
    """Free space available to this user on the file system holding path."""
    return shutil.disk_usage(path).free


def dir_bytes(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def human_bytes(n):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0


def bounded_lines(stream, limit=MAX_LOG_LINE):
    """Yield lines (bytes, without newline) from a binary stream; overlong lines are cut at limit."""
    while True:
        line = stream.readline(limit)
        if not line:
            return
        if not line.endswith(b"\n") and len(line) >= limit:
            while True:  # discard the rest of an overlong line
                rest = stream.readline(limit)
                if not rest or rest.endswith(b"\n"):
                    break
        yield line.rstrip(b"\r\n")


def run_streaming(cmd, on_line, timeout, env=None, stdin=subprocess.DEVNULL, check=None, procs=None):
    """Run cmd, feeding each output line (stdout and stderr merged, decoded) to on_line.

    Memory stays bounded by on_line. Returns (returncode, reason) where reason is
    None, "timeout" or the string returned by check(), a callable polled every
    second that may ask for the process to be stopped (for example when the
    relay it talks to has died or nothing has been printed for too long).
    """
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=stdin,
                            env=env if env is not None else child_env())
    if procs is not None:
        procs.add(proc)
    reason = []
    deadline = time.time() + timeout

    def watchdog():
        while proc.poll() is None:
            why = "timeout" if time.time() > deadline else (check() if check else None)
            if why:
                reason.append(why)
                proc.kill()
                return
            time.sleep(1 if check else 0.2)

    w = threading.Thread(target=watchdog, daemon=True)
    w.start()
    try:
        for raw in bounded_lines(proc.stdout):
            on_line(raw.decode("utf-8", "replace"))
        rc = proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdout.close()
        if procs is not None:
            procs.discard(proc)
    w.join(2)
    return rc, (reason[0] if reason else None)


@contextlib.contextmanager
def file_lock(path, what):
    """Exclusive advisory lock (flock) on path; raises OmiError if another process holds it."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                raise
            try:
                holder = os.pread(fd, 32, 0).decode("ascii", "replace").strip()
            except OSError:
                holder = ""
            raise OmiError("%s is already running for this node%s" % (what, " (pid %s)" % holder if holder.isdigit() else ""))
        os.ftruncate(fd, 0)
        os.pwrite(fd, str(os.getpid()).encode(), 0)
        yield
    finally:
        os.close(fd)  # closing releases the lock


def _process_cmdline(pid):
    """Command line of pid, or None if it cannot be determined on this system."""
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as fh:
            return fh.read().replace(b"\0", b" ").decode("utf-8", "replace")
    except OSError:
        pass
    try:
        r = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=5,
                           env=child_env())
        if r.returncode == 0:
            return r.stdout.strip()
        return ""
    except (OSError, subprocess.SubprocessError):
        return None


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
        host = "127.0.0.1" if self.bind in ("0.0.0.0", "", "127.0.0.1") else ("::1" if self.bind == "::" else self.bind)
        if ":" in host:
            host = "[%s]" % host
        return "ws://%s:%d" % (host, self.port)

    @property
    def min_free(self):
        return max(0, self.get("limits", "min_free_bytes", GIB, int))

    def strfry_cmd(self, *args):
        return [find_tool("strfry"), "--config=" + self.p("strfry.conf")] + list(args)

    def strfry(self, *args, **kw):
        return subprocess.run(self.strfry_cmd(*args), capture_output=True, text=True, env=child_env(),
                              stdin=subprocess.DEVNULL, **kw)

    # peers
    def peers(self):
        try:
            with open(self.p("peers.txt"), encoding="utf-8", errors="replace") as fh:
                return [l.strip() for l in fh if l.strip() and not l.lstrip().startswith("#")]
        except OSError:
            return []

    def write_peers(self, peers):
        _atomic_write(self.p("peers.txt"), "# One peer WebSocket URL per line.\n" + "".join(u + "\n" for u in peers))

    # state
    def load_state(self):
        try:
            with open(self.p("state", "peers.json"), encoding="utf-8") as fh:
                st = json.load(fh)
            return st if isinstance(st, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_state(self, state):
        _atomic_write(self.p("state", "peers.json"), json.dumps(state, indent=1, sort_keys=True))

    def pid(self):
        """pid of this node's running relay, or None. A stale pid file (process gone, or the
        pid reused by an unrelated process after a crash or reboot) is ignored."""
        try:
            with open(self.p("state", "relay.pid")) as fh:
                pid = int(fh.read().strip())
            if pid <= 0:
                return None
            os.kill(pid, 0)
        except (OSError, ValueError):
            return None
        cmd = _process_cmdline(pid)
        if cmd is None:  # cannot inspect processes here; trust the pid file
            return pid
        if "strfry" in cmd and self.p("strfry.conf") in cmd:
            return pid
        return None


def _atomic_write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def _create_new(path, text, mode):
    """Create path with text, failing if it exists. Written privately first, then linked
    into place, so the file never exists with partial content or wider permissions."""
    d = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-")  # mode 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        try:
            os.link(tmp, path)
        except FileExistsError:
            raise OmiError("%s already exists; refusing to overwrite" % path)
    finally:
        with contextlib.suppress(OSError):
            os.remove(tmp)


def _conf_str(s):
    if not isinstance(s, str) or '"' in s or "\\" in s or V.has_control(s) or "$" in s:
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
    # 64 GiB address space; LMDB only uses what it needs. When the disk fills,
    # strfry refuses writes ("Write error") and keeps serving reads.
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
        description = "Open Model Index node (draft 0.2). Limits: event 65536 bytes, 256 tags, tag value 4096 bytes, short labels 256 bytes, created_at at most 900 s in the future, no lower bound."
        nips = "[1,11,77]"
    }}
    maxWebsocketPayloadSize = 131072
    autoPingSeconds = 55
    writePolicy {{
        # If the plugin crashes, hangs or answers wrongly, strfry rejects the event
        # ("error: internal error") and restarts the plugin for the next one.
        plugin = {plugin}
        timeoutSeconds = 10
    }}
    logging {{
        # Keep event contents out of the relay log.
        dumpInAll = false
        dumpInEvents = false
        dumpInReqs = false
    }}
    negentropy {{
        enabled = true
        # A filtered sync over this many events fails with NEG-ERR (never truncates).
        maxSyncEvents = 1000000
    }}
}}
""".format(db=_conf_str(node.p("db") + "/"), bind=_conf_str(node.bind), port=_port(node.port),
           name=_conf_str(node.get("node", "name", "omi-node")), plugin=_conf_str(plugin_cmd))


def _port(p):
    try:
        p = int(p)
    except (TypeError, ValueError):
        raise OmiError("port must be an integer")
    if not 0 < p < 65536:
        raise OmiError("port must be between 1 and 65535")
    return p


def write_runtime_files(node):
    plugin = "#!/bin/sh\n# Generated by omi. Runs the OMI write-policy plugin for strfry.\nOMI_HOME=%s\nexport OMI_HOME\nexec %s %s\n" % (
        shlex.quote(node.home), shlex.quote(sys.executable), shlex.quote(os.path.join(LIB, "omi-policy")))
    conf = render_strfry_conf(node)  # validate everything before writing anything
    _atomic_write(node.p("policy-plugin.sh"), plugin, 0o755)
    _atomic_write(node.p("strfry.conf"), conf)


# ---------------------------------------------------------------- init / config / keys

def _check_home_safe(home):
    """The node directory must belong to this user and must not be writable by others."""
    st = os.stat(home)
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        raise OmiError("%s is owned by another user; refusing to use it" % home)
    return st


def cmd_init(node, a):
    if node.exists:
        raise OmiError("%s already contains a node; refusing to overwrite" % node.home)
    if os.path.lexists(node.home) and not os.path.isdir(node.home):
        raise OmiError("%s exists and is not a directory" % node.home)
    if os.path.isdir(node.home):
        if os.listdir(node.home):
            raise OmiError("%s is not empty; choose an empty or new directory" % node.home)
        _check_home_safe(node.home)
    _port(a.port)
    _conf_str(a.name)
    _conf_str(a.bind)
    if "\n" in a.name or "\n" in a.bind:
        raise OmiError("name and bind must be single-line values")
    # Validate peers before creating anything, so a typo leaves no half-made node.
    peers = []
    for u in getattr(a, "peer", None) or []:
        u = check_peer_url(u, False)
        if u not in peers:
            peers.append(u)
    old = os.umask(0o077)
    try:
        for d in ("", "db", "logs", "state", "keys", "snapshots"):
            os.makedirs(node.p(d), exist_ok=True)
    finally:
        os.umask(old)
    os.chmod(node.home, 0o700)
    os.chmod(node.p("keys"), 0o700)
    _atomic_write(node.conf_path, DEFAULT_CONF.format(name=a.name, bind=a.bind, port=a.port))
    _atomic_write(node.p("policy.conf"), DEFAULT_POLICY)
    _atomic_write(node.p("deny-ids.txt"), "# Event ids removed by this operator (one per line).\n")
    node.cp.read(node.conf_path)
    peers = [u for u in peers if u not in (node.local_url, node.local_url.replace("127.0.0.1", "localhost"))]
    node.write_peers(peers)
    write_runtime_files(node)
    print("Initialized OMI node in %s (relay %s)" % (node.home, node.local_url))
    for u in peers:
        print("added peer " + u)
    if a.bind not in ("127.0.0.1", "::1", "localhost"):
        print("warning: the relay listens on %s, not only loopback. Anyone who can reach this address can "
              "connect without TLS; prefer 127.0.0.1 behind a TLS reverse proxy." % a.bind, file=sys.stderr)
    print("Next: `omi start`, then `omi sync`." if peers else "Next: `omi start`, then `omi peer add <url>` and `omi sync`.")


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
            k = fh.read(200).strip()
    except OSError:
        raise OmiError("no author key; run `omi key new` (or `omi key import`)")
    if not V.HEX64.match(k):
        raise OmiError("author key file is not 64 lowercase hex")
    return k


def nak(*args, input=None, env_key=None, timeout=60):
    # nak gets the operator's environment minus any secret key, so that the only
    # key it can use is the one passed here explicitly (signing only).
    env = dict(os.environ)
    env.pop("NOSTR_SECRET_KEY", None)
    if env_key:
        env["NOSTR_SECRET_KEY"] = env_key
    try:
        return subprocess.run([find_tool("nak")] + list(args), input=input if input is not None else "",
                              capture_output=True, text=True, env=env, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise OmiError("nak %s did not finish within %ds" % (args[0] if args else "", timeout))


def pubkey_of(sec):
    # The secret goes to nak on stdin, never on the command line (visible to other users).
    r = nak("key", "public", input=sec + "\n")
    pk = r.stdout.strip()
    if r.returncode != 0 or not V.HEX64.match(pk):
        raise OmiError("nak key public failed")
    return pk


def author_pubkey(node):
    """Public key of the author key, from keys/author.pub (written at key creation)."""
    try:
        with open(node.p("keys", "author.pub")) as fh:
            pk = fh.read(200).strip()
        if V.HEX64.match(pk):
            return pk
    except OSError:
        pass
    pk = pubkey_of(read_key(node))
    _atomic_write(node.p("keys", "author.pub"), pk + "\n")
    return pk


def _store_key(node, sec):
    os.makedirs(node.p("keys"), mode=0o700, exist_ok=True)
    os.chmod(node.p("keys"), 0o700)
    pub = pubkey_of(sec)
    _create_new(key_path(node), sec + "\n", 0o600)
    _atomic_write(node.p("keys", "author.pub"), pub + "\n")
    print("author pubkey: " + pub)


def cmd_key(node, a):
    node.require()
    path = key_path(node)
    if a.action in ("new", "import") and os.path.exists(path):
        raise OmiError("author key already exists at %s; refusing to overwrite" % path)
    if a.action == "new":
        r = nak("key", "generate")
        sec = r.stdout.strip()
        if r.returncode != 0 or not V.HEX64.match(sec):
            raise OmiError("nak key generate failed")
        _store_key(node, sec)
    elif a.action == "import":
        if sys.stdin.isatty():
            sec = getpass.getpass("64-hex secret key (not echoed): ")
        else:
            sec = sys.stdin.readline(200)
        sec = sec.strip().lower()
        if sec.startswith("nsec1"):
            r = nak("decode", input=sec + "\n")  # stdin, never argv
            sec = r.stdout.strip().lower() if r.returncode == 0 else ""
        if not V.HEX64.match(sec):
            raise OmiError("expected a 64-hex or nsec1 secret key on stdin")
        _store_key(node, sec)
    else:
        print(author_pubkey(node))


# ---------------------------------------------------------------- relay process and logs

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kw):
        return None


def relay_info(node, timeout=3):
    """NIP-11 document of this node's own relay. Never follows redirects or proxies."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    req = urllib.request.Request(node.local_url.replace("ws://", "http://"), headers={"Accept": "application/nostr+json"})
    with opener.open(req, timeout=timeout) as resp:
        return V.parse_event_json(resp.read(65536), max_bytes=65536)


def _rotate(path, keep_bytes=10 * 1024 * 1024):
    if os.path.exists(path) and os.path.getsize(path) > keep_bytes:
        os.replace(path, path + ".1")


def maintain_logs(node, now=None):
    """Apply [logs] retention to relay.log, which holds client IP addresses.

    strfry keeps relay.log open in append mode, so rotation copies it to relay.log.1
    and truncates it in place. Rotation happens every retention/2 days (or when the
    file exceeds max_bytes) and relay.log.1 is replaced at each rotation, so no line
    is kept longer than retention_days, provided this runs at least every retention/2
    days (`omi sync --loop` calls it every round; `omi start` and `omi doctor` too).
    """
    now = time.time() if now is None else now
    days = node.get("logs", "retention_days", 7.0, float)
    max_bytes = node.get("logs", "max_bytes", 10 * 1024 * 1024, int)
    log, old = node.p("logs", "relay.log"), node.p("logs", "relay.log.1")
    stamp = node.p("state", "relay-log-rotated")
    if days <= 0:
        for p in (log, old):
            if os.path.exists(p):
                with open(p, "r+b") as fh:
                    fh.truncate(0)
                if p == old:
                    os.remove(p)
        return
    try:
        last = os.stat(stamp).st_mtime
    except OSError:
        last = None
    period = days * 86400 / 2.0
    if not os.path.exists(log):
        if last is None:
            _touch(stamp, now)
        return
    if last is None or now - last >= 2 * period:
        # Unknown or too old: everything may be past retention. Discard both.
        with open(log, "r+b") as fh:
            fh.truncate(0)
        with contextlib.suppress(OSError):
            os.remove(old)
        _touch(stamp, now)
    elif now - last >= period or os.path.getsize(log) > max_bytes:
        tmp = old + ".tmp"
        with open(log, "r+b") as src, open(tmp, "wb") as dst:
            shutil.copyfileobj(src, dst)
            src.truncate(0)
        os.chmod(tmp, 0o600)
        os.replace(tmp, old)
        _touch(stamp, now)


def _touch(path, t):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a"):
        pass
    os.utime(path, (t, t))


def cmd_start(node, a):
    node.require()
    with file_lock(node.p("state", "relay.lock"), "omi start/stop"):
        write_runtime_files(node)
        pid = node.pid()
        if pid:
            print("relay already running (pid %d) on %s" % (pid, node.local_url))
            return
        maintain_logs(node)
        if _port_in_use(node):
            raise OmiError("port %d is already in use on %s (another relay or program); choose another port in omi.conf"
                           % (node.port, node.local_url))
        cmd = node.strfry_cmd("relay")
        env = child_env()
        if a.foreground:
            _atomic_write(node.p("state", "relay.pid"), str(os.getpid()))
            os.execve(cmd[0], cmd, env)
        log = node.p("logs", "relay.log")
        keep_log = node.get("logs", "retention_days", 7.0, float) > 0
        out = open(log, "ab") if keep_log else open(os.devnull, "wb")
        if keep_log:
            os.chmod(log, 0o600)
        with out:
            proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                    start_new_session=True, env=env)
        _atomic_write(node.p("state", "relay.pid"), str(proc.pid))
        for _ in range(50):
            if proc.poll() is not None:
                with contextlib.suppress(OSError):
                    os.remove(node.p("state", "relay.pid"))
                raise OmiError("relay exited (code %s); see %s" % (proc.returncode, log))
            try:
                relay_info(node, timeout=0.5)
                time.sleep(0.3)
                if proc.poll() is not None:  # something else answered; ours failed to listen
                    with contextlib.suppress(OSError):
                        os.remove(node.p("state", "relay.pid"))
                    raise OmiError("relay exited (code %s); see %s" % (proc.returncode, log))
                print("relay started (pid %d) on %s" % (proc.pid, node.local_url))
                return
            except OmiError:
                raise
            except Exception:
                time.sleep(0.2)
        raise OmiError("relay did not answer on %s; see %s" % (node.local_url, log))


def _port_in_use(node):
    import socket
    host = node.local_url.split("//", 1)[1].rsplit(":", 1)[0].strip("[]")
    try:
        with socket.create_connection((host, node.port), timeout=0.5):
            return True
    except OSError:
        return False


def cmd_stop(node, a):
    node.require()
    with file_lock(node.p("state", "relay.lock"), "omi start/stop"):
        pid = node.pid()
        if not pid:
            with contextlib.suppress(OSError):
                os.remove(node.p("state", "relay.pid"))  # stale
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
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)
        with contextlib.suppress(OSError):
            os.remove(node.p("state", "relay.pid"))
        print("relay stopped")


def count_events(node):
    try:
        r = node.strfry("scan", "--count", json.dumps(KINDS_FILTER), timeout=600)
    except (OSError, OmiError, subprocess.TimeoutExpired):
        return None
    m = re.findall(r"(\d+)\s*$", r.stdout.strip())
    return int(m[-1]) if m and r.returncode == 0 else None


def cmd_status(node, a):
    node.require()
    pid = node.pid()
    out = {"home": node.home, "relay": node.local_url, "running": bool(pid), "pid": pid,
           "events": count_events(node), "peers": {}}
    try:
        out["free_bytes"] = free_bytes(node.home)
    except OSError:
        out["free_bytes"] = None
    if pid:
        try:
            info = relay_info(node)
            out["nip11"] = {"name": info.get("name"), "supported_nips": info.get("supported_nips"),
                            "version": info.get("version")}
        except Exception as e:
            out["nip11_error"] = str(e)[:200]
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
    if out["free_bytes"] is not None:
        low = out["free_bytes"] < node.min_free
        print("disk:    %s free%s" % (human_bytes(out["free_bytes"]), "  LOW (below min_free_bytes)" if low else ""))
    if not out["peers"]:
        print("peers:   (none)")
    for u, st in out["peers"].items():
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st["last_attempt"])) if st.get("last_attempt") else "-"
        print("peer:    %s  %s  (last attempt %s%s)" % (safe(u), st.get("last_status"), when,
              ", %d consecutive failures" % st["failures"] if st.get("failures") else ""))


# ---------------------------------------------------------------- peers

def _is_loopback(host):
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def check_peer_url(url, allow_insecure):
    """Validate an operator-supplied peer URL; return its normalized form.

    Peers are explicit operator configuration and never come from events. Private
    and LAN addresses are allowed on purpose (pilot networks often use them);
    plain ws:// is limited to loopback unless --insecure is given.
    """
    if not isinstance(url, str) or len(url) > 2048 or not url.isprintable() or V.has_control(url) or " " in url:
        raise OmiError("peer URL contains whitespace or control characters, or is too long")
    try:
        p = urllib.parse.urlsplit(url)
        p.port
    except ValueError as e:
        raise OmiError("invalid peer URL: %s" % e)
    if p.scheme not in ("ws", "wss") or not p.hostname or p.username or p.password or p.query or p.fragment \
            or "@" in p.netloc or "\\" in url:
        raise OmiError("peer URL must be ws:// or wss://host[:port][/path] without credentials, query or fragment")
    if p.scheme == "ws" and not allow_insecure and not _is_loopback(p.hostname):
        raise OmiError("plain ws:// is only allowed for loopback peers; use wss:// (or --insecure for isolated test networks)")
    return url.rstrip("/") if p.path in ("", "/") else url


def cmd_peer(node, a):
    node.require()
    peers = node.peers()
    if a.action == "list":
        for u in peers:
            print(safe(u, 2048))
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
        with _state_lock:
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
RE_NEG_ERR = re.compile(r"NEG-ERR")
RE_WRITE_ERROR = re.compile(r"Write error|MDB_|No space left", re.I)
# strfry reports connection problems at INFO/WARN level; surface them as the failure reason.
RE_CONN = re.compile(r"\|\s*(Websocket connection error.*|.*(?:TLS|SSL|certificate|handshake|resolve|refused|timed out).*)$", re.I)

_active = set()          # running strfry sync processes, killed when the loop is told to stop
_stopping = threading.Event()


class SyncOutput:
    """Bounded parser for one `strfry sync` run. Keeps counters and at most
    MAX_TRACKED_IDS ids per category; never the raw output."""

    def __init__(self, local, remote):
        self.reconcile = None
        self.writer_lines = 0
        self.added = self.dups = 0
        self.local, self.remote = local, remote
        self.errors = []
        self.neg_err = False
        self.write_errors = 0
        self.missing = set()
        self.overflow = False

    def _track(self, d, key, why):
        if key in d:
            return
        if len(d) >= MAX_TRACKED_IDS:
            self.overflow = True
            return
        d[key] = why[:300] if len(d) < 20 else ""

    def line(self, text):
        m = RE_MISSING.match(text)
        if m:
            if len(self.missing) >= MAX_TRACKED_IDS:
                self.overflow = True
            else:
                self.missing.add(m.group(2))
            return
        m = RE_RECONCILE.search(text)
        if m and self.reconcile is None:
            self.reconcile = (int(m.group(1)), int(m.group(2)))
        m = RE_WRITER.search(text)
        if m:
            self.writer_lines += 1
            self.added += int(m.group(1))
            self.dups += int(m.group(2))
        m = RE_LOCAL_REJECT.search(text)
        if m:
            self._track(self.local, m.group(1), m.group(2))
            if RE_WRITE_ERROR.search(m.group(2)):
                self.write_errors += 1
        m = RE_REMOTE_REJECT.search(text)
        if m:
            self._track(self.remote, m.group(1), m.group(2))
        if RE_NEG_ERR.search(text):
            self.neg_err = True
        m = RE_CONN.search(text)
        if m and not RE_ERR.search(text) and len(self.errors) < 5:
            self.errors.append(safe(m.group(1).strip(), 300))
        m = RE_ERR.search(text)
        if m:
            if RE_WRITE_ERROR.search(m.group(1)):
                self.write_errors += 1
            if len(self.errors) < 5:
                self.errors.append(safe(m.group(1).strip(), 300))


def _strfry_sync(node, url, extra, timeout, idle, out):
    cmd = node.strfry_cmd("sync", url, "--timeout=%d" % max(1, idle)) + extra
    if _stopping.is_set():
        return None, "interrupted"
    rc, why = run_streaming(cmd, out.line, timeout, procs=_active)
    if why == "timeout":
        return None, "timed out after %ds" % timeout
    if _stopping.is_set():
        return None, "interrupted"
    return rc, None


def check_peer_tls(node, url, timeout=15):
    """Verify a wss:// peer's certificate chain and hostname with Python's ssl module.

    strfry's TLS client accepts any certificate, so without this a network attacker
    could impersonate a peer (withhold events, observe traffic). Event integrity does
    not depend on it: every event is signature-checked. The check and strfry's own
    connection are separate, so this narrows the window rather than closing it; the
    real fix is certificate verification in strfry.
    """
    u = urllib.parse.urlsplit(url)
    if u.scheme != "wss":
        return
    ctx = ssl.create_default_context()
    ca = (node.get("sync", "ca_file", "", str) or "").strip()
    if ca:
        path = ca if os.path.isabs(ca) else node.p(ca)
        try:
            ctx.load_verify_locations(cafile=path)
        except (OSError, ssl.SSLError) as e:
            raise OmiError("cannot load [sync] ca_file %s: %s" % (path, e))
    try:
        with socket.create_connection((u.hostname, u.port or 443), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=u.hostname):
                pass
    except ssl.SSLCertVerificationError as e:
        raise OmiError("TLS certificate check failed for %s: %s" % (url, e.verify_message or e))
    except (OSError, ssl.SSLError) as e:
        raise OmiError("cannot connect to %s for the TLS check: %s" % (url, e))


def sync_peer(node, url):
    """One bidirectional sync with verification. Returns a result dict.

    A transfer pass is followed by a verification pass (--print-missing). Events that
    differ only because one side refused them are policy differences. Anything else is
    retried with another transfer pass: events can arrive locally from another peer
    while this one is syncing, and the peer stores uploads asynchronously. Only
    differences that survive max passes are reported as partial.

    Success requires positive evidence from strfry, not only exit status 0: the
    reconciliation line and the final writer flush must both appear.
    """
    timeout = node.get("sync", "timeout", 300, int)
    idle = node.get("sync", "idle_timeout", 60, int)
    passes = max(1, node.get("sync", "max_passes", 3, int))
    t0 = time.time()
    res = {"peer": url, "started": int(t0), "added": 0, "dups": 0}

    def done(**kw):
        res.update(kw)
        res["elapsed"] = round(time.time() - t0, 2)
        return res

    try:
        check_peer_url(url, allow_insecure=True)  # syntax only; ws:// policy was applied when added
        check_peer_tls(node, url)
    except OmiError as e:
        return done(status="failed", error=str(e))
    local, remote = {}, {}
    missing, unexplained, n = set(), set(), 0
    for n in range(passes):
        out = SyncOutput(local, remote)
        rc, err = _strfry_sync(node, url, ["--dir=both"], timeout, idle, out)
        res["added"] += out.added
        res["dups"] += out.dups
        if err or rc != 0:
            why = err or ("peer refused reconciliation (NEG-ERR)" if out.neg_err else
                          "; ".join(out.errors[-2:]) or "strfry sync exited %s" % rc)
            return done(status="failed" if n == 0 and not out.added else "partial", error=why)
        if out.reconcile is None:
            return done(status="failed", error="strfry sync exited 0 without a reconciliation result")
        if out.writer_lines == 0:
            return done(status="failed", error="strfry sync exited 0 without flushing its writer")
        if out.write_errors:
            return done(status="partial", error="local database refused %d writes (disk full?)" % out.write_errors)
        if n == 0:
            res["have"], res["need"] = out.reconcile
        if out.overflow:
            return done(status="partial", error="more than %d differing or rejected events in one session" % MAX_TRACKED_IDS)

        # Verification: which ids still differ, without transferring anything.
        for attempt in range(3):
            if attempt:
                time.sleep(0.5 * attempt)
            v = SyncOutput({}, {})
            rc, err = _strfry_sync(node, url, ["--print-missing"], timeout, idle, v)
            if err or rc != 0 or v.reconcile is None:
                return done(status="partial", error="verification pass failed: %s" % (
                    err or ("NEG-ERR" if v.neg_err else "exit %s" % rc if rc else "no reconciliation result")))
            if v.overflow:
                return done(status="partial", error="more than %d events still differ" % MAX_TRACKED_IDS)
            missing = v.missing
            unexplained = {i for i in missing if i not in local and i not in remote}
            if not unexplained:
                break
        if not unexplained:
            break
    res["passes"] = n + 1
    res["rejected_here"], res["rejected_by_peer"] = len(local), len(remote)
    res["still_different"] = len(missing)
    if local or remote:
        res["rejections"] = [{"id": i, "side": "here", "reason": r} for i, r in list(local.items())[:20]] + \
                            [{"id": i, "side": "peer", "reason": r} for i, r in list(remote.items())[:20]]
    if unexplained:
        return done(status="partial", error="%d events still differ after %d passes" % (len(unexplained), n + 1))
    return done(status="complete-with-policy-differences" if missing else "complete")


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
            delay = min(max_backoff, interval * (2 ** min(st["failures"] - 1, 30)))
            st["next_attempt"] = int(time.time() + delay * random.uniform(0.5, 1.0))
        state[res["peer"]] = st
        node.save_state(state)
        _rotate(node.p("logs", "sync.log"))
        with open(node.p("logs", "sync.log"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(res, sort_keys=True) + "\n")


def sync_round(node, only=None, force=False, quiet=False, progress=None):
    """One sync with every due peer. progress: an omi_progress.Progress for stderr status lines."""
    peers = [only] if only else node.peers()
    if not peers:
        if not quiet:
            print("no peers configured; `omi peer add <url>`")
        return []
    with contextlib.suppress(OSError):
        maintain_logs(node)
    state = node.load_state()
    now = time.time()
    due = [u for u in peers if force or only or state.get(u, {}).get("next_attempt", 0) <= now]
    for u in peers:
        if u not in due and not quiet:
            print("%-40s skipped (backing off until %s)" % (safe(u, 120), time.strftime("%H:%M:%S", time.localtime(state[u]["next_attempt"]))))
    results = []
    if progress is not None and due:
        progress.stage("syncing with %d peer%s" % (len(due), "" if len(due) == 1 else "s"), total=len(due),
                       unit="peers")
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, node.get("sync", "concurrency", 2, int))) as ex:
        for res in ex.map(lambda u: sync_peer(node, u), due):
            if _stopping.is_set():
                continue  # interrupted by shutdown: not a peer failure, do not back off
            _record(node, res)
            results.append(res)
            if progress is not None:
                progress.step()
                progress.clear()
            if not quiet:
                detail = "have %s need %s, added %s" % (res.get("have"), res.get("need"), res.get("added")) if "have" in res else ""
                if res.get("rejected_here") or res.get("rejected_by_peer"):
                    detail += ", rejected here %d / by peer %d" % (res["rejected_here"], res["rejected_by_peer"])
                print("%-40s %s %s%s" % (safe(res["peer"], 120), res["status"], detail,
                                         ("  (" + safe(res["error"], 300) + ")") if res.get("error") else ""))
    return results


def cmd_sync(node, a):
    node.require()
    if a.peer:
        a.peer = check_peer_url(a.peer, a.insecure)
    if not node.pid():
        print("warning: local relay is not running; peers cannot sync with this node until `omi start`", file=sys.stderr)
    lock = node.p("state", "sync.lock")
    if not a.loop:
        progress = None
        try:
            import omi_progress
            progress = omi_progress.make("omi sync", quiet=a.quiet).start()
        except ImportError:   # an older installation without omi_progress.py
            pass
        try:
            with file_lock(lock, "another `omi sync`"):
                res = sync_round(node, only=a.peer, force=a.force, quiet=a.quiet or a.json, progress=progress)
        finally:
            if progress is not None:
                progress.finish()
        if a.json:
            print(json.dumps(res, indent=1))
        if any(not r["status"].startswith("complete") for r in res):
            sys.exit(2)
        return
    stop = threading.Event()

    def on_signal(*_):
        stop.set()
        _stopping.set()
        for p in list(_active):
            with contextlib.suppress(OSError):
                p.kill()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    while not stop.is_set():
        node.cp.read(node.conf_path)
        try:
            with file_lock(lock, "another `omi sync`"):
                sync_round(node, quiet=a.quiet)
        except OmiError as e:
            print("omi: round skipped: %s" % e, file=sys.stderr)
        wait = node.get("sync", "interval", 300, int) + random.uniform(0, node.get("sync", "jitter", 60, int))
        stop.wait(wait)


# ---------------------------------------------------------------- publish / validate

def _open_input(path):
    return sys.stdin.buffer if path == "-" else open(path, "rb")


def read_events_file(path, whole_limit=1 << 20):
    """Yield (lineno, text) for a JSON file holding one object, or JSONL.

    A file up to whole_limit bytes may hold one pretty-printed object. Larger input
    is read as JSONL, one bounded line at a time; a line longer than an event is
    yielded truncated so that parsing reports it as oversized.
    """
    fh = _open_input(path)
    try:
        head = fh.read(whole_limit + 1)
        if len(head) <= whole_limit:
            stripped = head.strip()
            if stripped.startswith(b"{") and b"\n{" not in stripped:
                yield 1, stripped
                return
            for i, line in enumerate(head.splitlines(), 1):
                if line.strip():
                    yield i, line[:MAX_LINE]
            return
        import io
        stream = io.BufferedReader(_Chain(head, fh))
        i = 0
        while True:
            line = stream.readline(MAX_LINE)
            if not line:
                return
            i += 1
            if not line.endswith(b"\n") and len(line) >= MAX_LINE:
                while True:
                    rest = stream.readline(MAX_LINE)
                    if not rest or rest.endswith(b"\n"):
                        break
            if line.strip():
                yield i, line
    finally:
        if fh is not sys.stdin.buffer:
            fh.close()


class _Chain:
    """Minimal raw stream: bytes already read, then the rest of a file."""

    def __init__(self, head, fh):
        self.head, self.fh = head, fh

    def readable(self):
        return True

    def readinto(self, b):
        if self.head:
            n = min(len(b), len(self.head))
            b[:n] = self.head[:n]
            self.head = self.head[n:]
            return n
        data = self.fh.read(len(b))
        b[:len(data)] = data
        return len(data)

    @property
    def closed(self):
        return False

    def close(self):
        pass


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
    if r.returncode != 0 or not r.stdout.strip():
        raise OmiError("nak could not sign: " + safe(r.stderr.strip(), 300))
    ev = V.parse_event_json(r.stdout.strip().splitlines()[-1])
    for f in ("kind", "content", "tags", "created_at"):
        if ev.get(f) != tmpl[f]:
            raise OmiError("signed event differs from template in %r" % f)
    return ev


def nak_verify(ev):
    r = nak("verify", input=json.dumps(ev, ensure_ascii=False, separators=(",", ":")))
    return r.returncode == 0 and not r.stderr.strip()


def _nak_verify_text(lines):
    r = nak("verify", input="".join(lines), timeout=600)
    return r.returncode == 0 and not r.stderr.strip()


def nak_verify_many(lines):
    """Indexes of lines (each one serialized event ending in a newline) whose id or
    signature does not verify. One nak process for the whole list when all are good;
    bisection finds the bad ones otherwise (nak does not say which line failed)."""
    bad = set()

    def check(lo, hi):
        if lo >= hi or _nak_verify_text(lines[lo:hi]):
            return
        if hi - lo == 1:
            bad.add(lo)
            return
        mid = (lo + hi) // 2
        check(lo, mid)
        check(mid, hi)

    check(0, len(lines))
    return bad


def verify_file(src_path, dst_path, chunk_bytes=4 << 20):
    """Copy events whose signatures verify from src to dst, reading bounded chunks.
    Returns (kept, bad_ids)."""
    kept, bad_ids = 0, []
    with open(src_path, "rb") as src, open(dst_path, "wb") as dst:
        while True:
            chunk, size = [], 0
            while size < chunk_bytes:
                line = src.readline(MAX_LINE * 2)
                if not line:
                    break
                chunk.append(line.decode("utf-8"))
                size += len(line)
            if not chunk:
                break
            bad = nak_verify_many(chunk)
            for i, line in enumerate(chunk):
                if i in bad:
                    try:
                        bad_ids.append(json.loads(line).get("id", "?"))
                    except ValueError:
                        bad_ids.append("?")
                else:
                    dst.write(line.encode("utf-8"))
                    kept += 1
    return kept, bad_ids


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
    tags = tmpl.get("tags")
    if not isinstance(tags, list):
        return
    for t in tags:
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
    """Stream events matching filt from the local database, one at a time.

    Raises OmiError if strfry fails, so that an error is never shown as "no results".
    """
    proc = subprocess.Popen(node.strfry_cmd("scan", json.dumps(filt or KINDS_FILTER)), stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, env=child_env())
    try:
        for raw in bounded_lines(proc.stdout, MAX_LINE * 2):
            if raw.startswith(b"{"):
                try:
                    ev = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(ev, dict) and V.HEX64.match(str(ev.get("id", ""))):
                    yield ev
        rc = proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdout.close()
    if rc != 0:
        raise OmiError("strfry scan failed (exit %d); is the database readable?" % rc)


def safe(text, limit=200):
    """Make untrusted text safe for a terminal: escape control, C1 and bidi characters."""
    out = []
    for ch in str(text)[:limit]:
        o = ord(ch)
        if o < 0x20 or 0x7f <= o <= 0x9f or ch in V.BIDI or 0xd800 <= o <= 0xdfff:
            out.append("\\u%04x" % o)
        else:
            out.append(ch)
    return "".join(out)


def human_size(v):
    if not v or not v.isdigit() or len(v) > 20:
        return "-"
    n = float(v)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1000


def _summary(ev):
    t = lambda n: V.tag_value(ev, n) or "-"  # noqa: E731
    size_s = human_size(V.tag_value(ev, "size"))
    ts = ev.get("created_at") if isinstance(ev.get("created_at"), int) else 0
    try:
        day = time.strftime("%Y-%m-%d", time.gmtime(ts))
    except (OverflowError, OSError, ValueError):
        day = "?"
    return "%s  [%s]  %s  %s  license %s  %s  by %s  %s" % (
        safe(ev["id"][:12]), safe(ev.get("kind")), safe(t("title")), safe(t("format")), safe(t("license")), size_s,
        safe(str(ev.get("pubkey", ""))[:8]), day)


def _labels_for(node, ids):
    """Labels whose e tag targets one of ids (bounded by the number of ids asked for)."""
    out = {}
    ids = sorted(ids)
    for i in range(0, len(ids), 500):
        for lab in scan(node, {"kinds": [V.KIND_LABEL], "#e": ids[i:i + 500]}):
            for t in V._tags(lab):
                if t[0] == "e" and len(t) > 1 and t[1] in ids:
                    out.setdefault(t[1], []).append(lab)
    return out


def _successors(node, authors):
    """{listing id: [ids of same-author listings that supersede it]} for the given {id: pubkey}."""
    out = {}
    ids = sorted(authors)
    for i in range(0, len(ids), 500):
        for ev in scan(node, dict(LISTING_FILTER, **{"#e": ids[i:i + 500]})):
            for t in V._tags(ev):
                if t[0] == "e" and len(t) >= 4 and t[3] == "supersedes" and t[1] in authors \
                        and ev.get("pubkey") == authors[t[1]]:
                    out.setdefault(t[1], []).append(ev["id"])
    return out


def cmd_search(node, a):
    node.require()
    if a.limit < 1:
        raise OmiError("--limit must be at least 1")
    terms = [w.lower() for w in a.terms]
    top, total, seq = [], 0, 0   # heap of the best a.limit matches; memory bounded by --limit
    for ev in scan(node, LISTING_FILTER):
        if a.sha256 and a.sha256 not in V.weight_digests(ev) and \
                not any(t[0] == "file" and len(t) > 3 and t[3] == a.sha256 for t in V._tags(ev)):
            continue
        if a.author and ev.get("pubkey") != a.author:
            continue
        content = ev.get("content") if isinstance(ev.get("content"), str) else ""
        hay = " ".join([content] + [" ".join(t[1:2]) for t in V._tags(ev)]).lower()
        if all(w in hay for w in terms):
            title = (V.tag_value(ev, "title") or "").lower()
            score = sum(3 if w in title else 1 for w in terms)
            created = ev.get("created_at") if isinstance(ev.get("created_at"), int) else 0
            total += 1
            seq += 1
            item = (score, created, -seq, ev)
            if len(top) < a.limit:
                heapq.heappush(top, item)
            elif item[:3] > top[0][:3]:
                heapq.heapreplace(top, item)
    best = [it[3] for it in sorted(top, key=lambda x: x[:3], reverse=True)]
    if a.json:
        print(json.dumps(best, indent=1))
        return
    ids = {ev["id"] for ev in best}
    labels = _labels_for(node, ids)
    successors = _successors(node, {ev["id"]: ev.get("pubkey") for ev in best})
    for ev in best:
        print(_summary(ev))
        # SCHEMA.md section 5: a withdrawal or correction counts only from the listing's own author.
        if any(V.tag_value(lab, "l") == "withdrawn" and V.tag_value(lab, "result") == "confirmed"
               and lab.get("pubkey") == ev.get("pubkey") for lab in labels.get(ev["id"], [])):
            print("    WITHDRAWN by its author")
        for nxt in successors.get(ev["id"], []):
            print("    superseded by %s (same author)" % nxt[:12])
        for loc in V.locators(ev):
            print("    " + safe(loc, 4200))
        for lab in labels.get(ev["id"], []):
            note = ""
            if V.tag_value(lab, "l") == "withdrawn" and lab.get("pubkey") != ev.get("pubkey"):
                note = " (not by the listing author: no effect)"
            print("    label: %s=%s by %s%s" % (safe(V.tag_value(lab, "l")), safe(V.tag_value(lab, "result")),
                                             safe(lab["pubkey"][:8]), note))
    print("%d result(s)" % len(best) + (" of %d" % total if total > len(best) else ""))


def cmd_show(node, a):
    node.require()
    want = a.id.lower()
    if not re.match(r"^[0-9a-f]{8,64}$", want):
        raise OmiError("give an event id (at least 8 hex characters)")
    target = None
    if len(want) == 64:
        target = next(scan(node, {"ids": [want]}), None)
    else:
        for ev in scan(node):
            if ev["id"].startswith(want):
                target = ev
                break
    if not target:
        raise OmiError("no event %s on this node" % a.id)
    print(json.dumps(target, indent=1, ensure_ascii=True))  # ASCII escapes keep untrusted text inert
    if target.get("kind") == V.KIND_LABEL:
        return
    print("\nlocators (constructed from validated identifiers; nothing is fetched):")
    for loc in V.locators(target):
        print("  " + safe(loc, 4200))
    print("\nlabels about this listing:")
    for ev in _labels_for(node, {target["id"]}).get(target["id"], []):
        claim, result = V.tag_value(ev, "l"), V.tag_value(ev, "result")
        note = ""
        if claim == "withdrawn" and ev.get("pubkey") != target.get("pubkey"):
            note = "  (not by the listing author: no effect)"
        print("  %s=%s by %s, method: %s%s" % (safe(claim), safe(result), safe(ev["pubkey"][:8]), safe(V.tag_value(ev, "method")), note))
    mine_w, mine_f = V.weight_digests(target), V.file_tuples(target)
    print("\nrelated listings (shared declared weight digests; not equivalence):")
    shown = 0
    if mine_w:
        for ev in scan(node, LISTING_FILTER):
            if ev["id"] == target["id"]:
                continue
            shared = mine_w & V.weight_digests(ev)
            if shared:
                shown += 1
                if shown > 100:
                    print("  ... more than 100 related listings; use `omi search --sha256`")
                    break
                other_f = V.file_tuples(ev)
                state = "matching declared package (complete manifests identical)" if mine_f and other_f and mine_f == other_f else \
                    "related package (%d shared weight digest(s))" % len(shared)
                print("  %s  %s" % (_summary(ev), state))
    sup = [t[1] for t in V._tags(target) if t[0] == "e" and len(t) >= 4 and t[3] == "supersedes" and V.HEX64.match(t[1])]
    for s in sup:
        prev = next(scan(node, {"ids": [s]}), None)
        if prev is None:
            print("\nsupersedes %s (not on this node yet)" % s[:12])
        elif prev.get("pubkey") != target.get("pubkey"):
            print("\nclaims to supersede %s by a different author: ignored" % s[:12])
        else:
            print("\nsupersedes %s" % s[:12])


# ---------------------------------------------------------------- snapshots

def _need_space(node, path, need, what):
    free = free_bytes(path)
    if free - need < node.min_free:
        raise OmiError("not enough disk space for %s: about %s needed, %s free, and min_free_bytes (%s) must remain"
                       % (what, human_bytes(need), human_bytes(free), human_bytes(node.min_free)))


def _exclusive(path, mode=0o644):
    """Open a new file for writing; fails instead of following a planted symlink or overwriting."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    return os.fdopen(os.open(path, flags, mode), "wb")


def canonical_order(lines, spill_dir, run_limit=32 << 20):
    """Yield event lines ordered by (created_at, id), given input already ordered by
    created_at (strfry export walks its created_at index). Only one run of equal
    timestamps is held at a time; a run larger than run_limit bytes is spilled to a
    temporary file and only its (id, offset, length) keys stay in memory."""
    run_ts, run, run_bytes, spill = None, [], 0, None

    def flush():
        nonlocal run, run_bytes, spill
        if spill is None:
            for _, line in sorted(run, key=lambda x: x[0]):
                yield line
        else:
            spill.flush()
            for _, off, ln in sorted(run, key=lambda x: x[0]):
                spill.seek(off)
                yield spill.read(ln)
            spill.close()
            spill = None
        run, run_bytes = [], 0

    for line in lines:
        if not line.strip():
            continue
        if not line.endswith(b"\n"):
            line += b"\n"
        try:
            ev = json.loads(line)
            ts, eid = ev["created_at"], ev["id"]
            if not isinstance(ts, int) or not isinstance(eid, str):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise OmiError("strfry export produced an unparseable line")
        if run_ts is not None and ts < run_ts:
            raise OmiError("strfry export is not in created_at order; cannot write a canonical snapshot")
        if ts != run_ts:
            yield from flush()
            run_ts = ts
        if spill is None and run_bytes + len(line) > run_limit:
            spill = tempfile.TemporaryFile(dir=spill_dir)
            moved = []
            for k, l in run:
                moved.append((k, spill.tell(), len(l)))
                spill.write(l)
            run = moved
        if spill is None:
            run.append((eid, line))
        else:
            spill.seek(0, 2)
            run.append((eid, spill.tell(), len(line)))
            spill.write(line)
        run_bytes += len(line)
    yield from flush()


def cmd_export(node, a):
    node.require()
    out_dir = os.path.abspath(a.out or node.p("snapshots"))
    os.makedirs(out_dir, exist_ok=True)
    if not os.path.isdir(out_dir):
        raise OmiError("%s is not a directory" % out_dir)
    estimate = dir_bytes(node.p("db"))  # upper bound for the JSONL size in practice
    _need_space(node, out_dir, estimate // (3 if a.gzip else 1), "the export")
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    for k in range(100):
        base = os.path.join(out_dir, "omi-snapshot-%s%s" % (stamp, "-%d" % k if k else ""))
        if not any(os.path.lexists(base + s) for s in (".jsonl", ".jsonl.gz", ".manifest.json")):
            break
    jsonl = base + ".jsonl"
    final = jsonl + (".gz" if a.gzip else "")
    tmp = final + ".partial"
    h, n, size = hashlib.sha256(), 0, 0
    proc = None
    try:
        raw = _exclusive(tmp)
        with raw:
            out = gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") if a.gzip else raw
            with out if a.gzip else contextlib.nullcontext(out):
                proc = subprocess.Popen(node.strfry_cmd("export"), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        stdin=subprocess.DEVNULL, env=child_env())
                checked = 0
                src = iter(lambda: proc.stdout.readline(MAX_LINE * 2), b"")
                for line in canonical_order(src, out_dir):
                    out.write(line)
                    h.update(line)
                    n += 1
                    size += len(line)
                    if size - checked > 16 << 20:  # re-check free space every 16 MiB
                        checked = size
                        _need_space(node, out_dir, 0, "the export")
                if proc.wait() != 0:
                    raise OmiError("strfry export failed (exit %d)" % proc.returncode)
            raw.flush()
            os.fsync(raw.fileno())
        os.replace(tmp, final)
    except BaseException:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait()
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise
    finally:
        if proc is not None:
            proc.stdout.close()
    manifest = {"format": SNAPSHOT_FORMAT, "profile": V.PROFILE_MARKER, "events": n, "bytes": size,
                "sha256": h.hexdigest(), "order": "created_at,id", "file": os.path.basename(jsonl),
                "created_at": int(time.time())}
    if a.gzip:
        manifest["compressed"] = {"file": os.path.basename(final), "encoding": "gzip"}
    _atomic_write(base + ".manifest.json", json.dumps(manifest, indent=1) + "\n")
    print("exported %d events" % n)
    print("snapshot: %s" % final)
    print("manifest: %s" % (base + ".manifest.json"))


def _open_snapshot(path, max_bytes, max_ratio=50):
    """Yield the lines of a (possibly gzipped) snapshot, enforcing limits while streaming:
    line length, total uncompressed bytes and the gzip expansion ratio."""
    raw = open(path, "rb")
    try:
        gz = raw.read(2) == b"\x1f\x8b"
        raw.seek(0)
        stream = gzip.GzipFile(fileobj=raw) if gz else raw
        read = 0
        limit = MAX_LINE
        while True:
            try:
                line = stream.readline(limit)  # bounded: a huge line cannot be materialized
            except (OSError, EOFError, zlib.error) as e:
                raise OmiError("snapshot is not valid gzip or is truncated (%s)" % str(e)[:100])
            if not line:
                return
            if len(line) >= limit and not line.endswith(b"\n"):
                raise OmiError("snapshot line longer than %d bytes; refusing" % V.LIMITS["event_bytes"])
            read += len(line)
            if read > max_bytes:
                raise OmiError("snapshot exceeds max_import_bytes (%d); raise it in omi.conf if intended" % max_bytes)
            if gz and read > (16 << 20) and read > max_ratio * max(1, raw.tell()):
                raise OmiError("gzip snapshot expands more than %dx; refusing (max_gzip_ratio)" % max_ratio)
            yield line
    finally:
        raw.close()


def _read_manifest(path):
    with open(path, "rb") as fh:
        data = fh.read((1 << 20) + 1)
    m = V.parse_event_json(data, max_bytes=1 << 20)
    if m.get("format") != SNAPSHOT_FORMAT:
        raise OmiError("unknown snapshot format %r" % safe(m.get("format"), 80))
    for k in ("events", "bytes"):
        if not isinstance(m.get(k), int) or isinstance(m.get(k), bool) or m[k] < 0:
            raise OmiError("manifest field %r must be a nonnegative integer" % k)
    if not isinstance(m.get("sha256"), str) or not V.HEX64.match(m["sha256"]):
        raise OmiError("manifest sha256 must be 64 lowercase hex")
    return m


# Answers to an EVENT that mean "refused by admission rules" (NIP-01 prefixes).
# Anything else (plugin crash, "Write error" from a full disk) is a node failure.
POLICY_PREFIXES = ("invalid:", "blocked:", "pow:", "restricted:", "duplicate:", "rate-limited:")


def cmd_import(node, a):
    node.require()
    if not node.pid():
        raise OmiError("relay not running; `omi start` first (import goes through normal admission)")
    max_bytes = node.get("limits", "max_import_bytes", 4 << 30, int)
    max_events = node.get("limits", "max_import_events", 5000000, int)
    max_ratio = node.get("limits", "max_gzip_ratio", 50, int)
    idle = max(60, node.get("sync", "idle_timeout", 60, int))
    manifest = _read_manifest(a.manifest) if a.manifest else None

    # Pass 1: integrity, strict parsing, profile validation. Streams to a staging file.
    h, size, n, staged_n, n_invalid, invalid = hashlib.sha256(), 0, 0, 0, 0, []
    _need_space(node, node.p("state"), 0, "staging the import")
    work = tempfile.mkdtemp(prefix="omi-import-", dir=node.p("state"))
    staged_path, verified_path = os.path.join(work, "staged.jsonl"), os.path.join(work, "verified.jsonl")
    try:
        written = checked = 0
        with open(staged_path, "wb") as out:
            for line in _open_snapshot(a.file, max_bytes, max_ratio):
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
                    data = (json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
                    out.write(data)
                    written += len(data)
                    staged_n += 1
                except ValueError as e:
                    n_invalid += 1
                    if len(invalid) < 20:
                        invalid.append((n, str(e)[:200]))
                if written - checked > 16 << 20:
                    checked = written
                    _need_space(node, work, 0, "staging the import")
        if manifest:
            if manifest["sha256"] != h.hexdigest() or manifest["bytes"] != size or manifest["events"] != n:
                raise OmiError("snapshot does not match its manifest (sha256/bytes/events); nothing imported")
            print("manifest verified: %d events, %d bytes, sha256 %s" % (n, size, h.hexdigest()[:16]))
        else:
            print("no manifest supplied: integrity of the file as a whole is not checked")
        # The database grows by roughly 3x the JSON size (measured: 272 MB for 100k events).
        _need_space(node, node.p("db"), 3 * written, "importing %d events" % staged_n)
        # Pass 2: signatures in bounded chunks (the relay verifies again on upload).
        staged_n, bad_ids = verify_file(staged_path, verified_path)
        os.remove(staged_path)
        n_invalid += len(bad_ids)
        invalid += [(0, "bad id/signature %s" % str(i)[:12]) for i in bad_ids[:max(0, 20 - len(invalid))]]
        # Pass 3: normal relay admission (signature, profile, local policy) via WebSocket upload.
        # strfry upload waits for an OK per event and reconnects silently if the relay goes
        # away, so a watchdog stops it when the relay dies or nothing happens for `idle` s.
        rejected, failed, counts = [], [], {"rejected": 0, "failed": 0, "sent": None}
        last = [time.time()]
        re_nw = re.compile(r'Event not written: \["OK","([0-9a-f]{64})",false,"(.*?)"\]')
        re_sent = re.compile(r"Sent (\d+) events, (\d+) accepted")

        def on_line(text):
            last[0] = time.time()
            m = re_nw.search(text)
            if m:
                key = "rejected" if m.group(2).startswith(POLICY_PREFIXES) else "failed"
                counts[key] += 1
                lst = rejected if key == "rejected" else failed
                if len(lst) < 20:
                    lst.append((m.group(1), m.group(2)))
            m = re_sent.search(text)
            if m:
                counts["sent"] = (int(m.group(1)), int(m.group(2)))

        def check():
            if not node.pid():
                return "relay stopped"
            if time.time() - last[0] > idle:
                return "no progress for %ds" % idle
            return None

        limit = 120 + staged_n // 20
        with open(verified_path, "rb") as fh:
            rc, why = run_streaming(node.strfry_cmd("upload", node.local_url), on_line, limit, stdin=fh, check=check)
        sent = counts["sent"]
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("lines read: %d, invalid before upload: %d, uploaded: %s, accepted (new or already present): %s, "
          "rejected by policy: %d, failed: %d" % (n, n_invalid, sent[0] if sent else "?", sent[1] if sent else "?",
                                                  counts["rejected"], counts["failed"]))
    for lineno, why_ in invalid[:20]:
        print("  invalid line %d: %s" % (lineno, safe(why_)))
    for i, why_ in rejected[:20]:
        print("  rejected %s: %s" % (i[:12], safe(why_)))
    for i, why_ in failed[:20]:
        print("  failed %s: %s" % (i[:12], safe(why_)))
    if why == "timeout":
        raise OmiError("upload to local relay did not finish within %ds; the import is incomplete" % limit)
    if why:
        raise OmiError("upload to local relay stopped (%s); the import is incomplete" % why)
    if rc != 0 or not sent:
        raise OmiError("upload to local relay failed")
    if sent[0] != staged_n or sent[1] + counts["rejected"] + counts["failed"] != sent[0]:
        raise OmiError("upload incomplete: staged %d, sent %d, accepted %d, rejected %d, failed %d"
                       % (staged_n, sent[0], sent[1], counts["rejected"], counts["failed"]))
    if counts["failed"]:
        raise OmiError("the local relay could not store %d events (see above; disk full?); the import is incomplete"
                       % counts["failed"])
    if n_invalid or counts["rejected"]:
        print("import PARTIAL: some events were not admitted (listed above)")
        sys.exit(2)
    print("import complete")


# ---------------------------------------------------------------- remove

def cmd_remove(node, a):
    node.require()
    if not V.HEX64.match(a.id):
        raise OmiError("give the full 64-hex event id")
    path = node.p("deny-ids.txt")
    reason = " ".join(a.reason.split()) if a.reason else ""
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(a.id + ("  # " + safe(reason, 500) if reason else "") + "\n")
    r = node.strfry("delete", "--filter=" + json.dumps({"ids": [a.id]}))
    if r.returncode != 0:
        raise OmiError("strfry delete failed: " + safe(r.stderr.strip()[-300:], 300))
    print("removed %s locally and added it to deny-ids.txt (other nodes are not affected)" % a.id)


# ---------------------------------------------------------------- doctor

def cmd_doctor(node, a):
    checks = []

    def check(name, ok, detail=""):
        checks.append(ok)
        print("%s  %s%s" % ("ok  " if ok else "FAIL", name, ("  (" + detail + ")") if detail else ""))

    for tool in ("strfry", "nak"):
        try:
            check("%s found" % tool, True, find_tool(tool))
        except OmiError as e:
            check("%s found" % tool, False, str(e))
    if not node.exists:
        check("node initialized at %s" % node.home, False, "run `omi init` (or pass --home)")
        sys.exit(2)
    try:
        with open(node.p("policy-plugin.sh")) as fh:
            m = re.search(r"^exec (\S+) ", fh.read(4096), re.M)
        interp = shlex.split(m.group(1))[0] if m else ""
        check("policy plugin interpreter exists", bool(interp) and os.access(interp, os.X_OK),
              (interp or "unreadable") + "; `omi config` rewrites it")
    except OSError as e:
        check("policy plugin interpreter exists", False, str(e))
    conf = open(node.p("strfry.conf")).read() if os.path.exists(node.p("strfry.conf")) else ""
    check("historical events retained", "rejectEventsOlderThanSeconds = 3153600000" in conf)
    check("policy plugin configured", "policy-plugin.sh" in conf)
    check("bound to loopback", node.bind in ("127.0.0.1", "::1", "localhost"), node.bind)
    st = os.stat(node.home)
    check("node directory private and owned by this user",
          st.st_mode & 0o077 == 0 and (not hasattr(os, "getuid") or st.st_uid == os.getuid()), oct(st.st_mode & 0o777))
    mode = os.stat(node.p("keys")).st_mode & 0o777
    check("keys directory private", mode == 0o700, oct(mode))
    if os.path.exists(key_path(node)):
        check("author key private", os.stat(key_path(node)).st_mode & 0o777 == 0o600)
    for u in node.peers():
        try:
            check_peer_url(u, allow_insecure=False)
            check("peer URL valid and uses wss (or loopback)", True, safe(u, 120))
        except OmiError as e:
            check("peer URL valid and uses wss (or loopback)", False, "%s: %s" % (safe(u, 120), e))
    free = free_bytes(node.home)
    check("free disk space above min_free_bytes", free >= node.min_free,
          "%s free, minimum %s" % (human_bytes(free), human_bytes(node.min_free)))
    with contextlib.suppress(OSError):
        maintain_logs(node)
    days = node.get("logs", "retention_days", 7.0, float)
    print("info  relay log (holds client IP addresses) kept %s" % ("not at all" if days <= 0 else "at most %g days" % days))
    if os.path.exists(node.p("state", "relay.pid")) and not node.pid():
        print("info  stale relay.pid (relay not running); `omi start` replaces it")
    if node.pid():
        try:
            info = relay_info(node)
            check("relay answers NIP-11", True, "nips %s" % info.get("supported_nips"))
        except Exception as e:
            check("relay answers NIP-11", False, str(e)[:200])
    if not all(checks):
        sys.exit(2)


# ---------------------------------------------------------------- main

def cmd_publish_snapshot(node, a):
    """Reproducible snapshot release directory (omi_snapshot.py), optional torrent/IPFS/OTS/GitHub."""
    node.require()
    import io
    import omi_snapshot as OS

    def export_into(tmp):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_export(node, argparse.Namespace(out=tmp, gzip=False))
        mans = [f for f in os.listdir(tmp) if f.endswith(".manifest.json")]
        if len(mans) != 1:
            raise OmiError("export did not produce exactly one manifest")
        with open(os.path.join(tmp, mans[0]), encoding="utf-8") as fh:
            man = json.load(fh)
        return os.path.join(tmp, man["file"]), man

    out = os.path.abspath(a.out or node.p("snapshots", "release"))
    try:
        OS.publish(export_into, out, node.get("node", "name", "omi-node"), gzip_copy=not a.no_gzip,
                   torrent=a.torrent, ipfs=a.ipfs, ots=a.ots, announce_url=a.announce_url,
                   github_release=a.github_release, github_repo=a.github_repo)
    except OS.SnapshotError as e:
        raise OmiError(str(e))
    print("release directory: %s" % out)


def cmd_serve(node, a):
    """Run omi_web in this process for this node's home; remaining arguments go to omi-web."""
    node.require()
    import omi_web
    args = list(a.web_args)
    if args[:1] == ["--"]:
        args = args[1:]
    if args == ["--help-web"]:
        args = ["--help"]
    if any(x == "--home" or x.startswith("--home=") for x in args):
        raise OmiError("give --home to omi, not after `serve`")
    sys.exit(omi_web.main(["--home", node.home] + args))


def cmd_ingest(node, a):
    """Scheduled catalog import (omi_ingest.py): run, status, review, approve, reject."""
    import omi_ingest
    sys.exit(omi_ingest.main(node, a.ingest_args))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="omi", description="Operate an Open Model Index node (pilot draft 0.2).")
    ap.add_argument("--home", default=DEFAULT_HOME, help="node directory (default $OMI_HOME or ~/.omi)")
    ap.add_argument("--version", action="version", version="omi " + VERSION)
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--home", default=argparse.SUPPRESS, help="node directory (same as before the command)")
    _add = sub.add_parser
    sub.add_parser = lambda *x, **kw: _add(*x, parents=[common], **kw)

    s = sub.add_parser("init", help="create a new node directory")
    s.add_argument("--name", default="omi-node")
    s.add_argument("--bind", default="127.0.0.1")
    s.add_argument("--port", type=int, default=7777)
    s.add_argument("--peer", action="append", metavar="URL",
                   help="first peer to sync with (any OMI node; repeatable), e.g. wss://piraitebay.com")
    s.set_defaults(fn=cmd_init)
    sub.add_parser("config", help="regenerate strfry.conf from omi.conf").set_defaults(fn=cmd_config)
    s = sub.add_parser("key", help="author key: new, import (hex or nsec on stdin) or show")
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
    s.add_argument("--insecure", action="store_true", help="allow --peer ws:// to a non-loopback host")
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
    s = sub.add_parser("publish-snapshot", help="write a reproducible snapshot release (optional torrent, IPFS, "
                       "OpenTimestamps, GitHub release)")
    s.add_argument("--out", help="release directory (default <home>/snapshots/release)")
    s.add_argument("--no-gzip", action="store_true", help="skip the .gz transport copy")
    s.add_argument("--torrent", action="store_true", help="also write a hybrid BitTorrent v1+v2 .torrent")
    s.add_argument("--ipfs", action="store_true", help="also add to the local IPFS node (needs `ipfs`, kubo)")
    s.add_argument("--ots", action="store_true", help="also timestamp SHA256SUMS with OpenTimestamps (needs `ots`)")
    s.add_argument("--announce-url", metavar="HTTPS_URL",
                   help="also write an unsigned OMI listing announcing the snapshot, pointing at this URL")
    s.add_argument("--github-release", metavar="TAG", help="also upload to this GitHub release (needs `gh`, logged in)")
    s.add_argument("--github-repo", metavar="OWNER/REPO", help="repository for --github-release")
    s.set_defaults(fn=cmd_publish_snapshot)
    s = sub.add_parser("ingest", help="opt-in catalog import: run, status, review, approve, reject, labels "
                       "(`omi ingest --help`)", add_help=False)
    s.set_defaults(fn=cmd_ingest)
    sub.add_parser("serve", help="run the read-only search web interface; options after `serve` go to omi-web "
                   "(e.g. --port 8077 --brand FILE; `omi serve --help-web` lists them)").set_defaults(fn=cmd_serve)

    argv = list(sys.argv[1:] if argv is None else argv)
    web_args, ingest_args = [], []
    split = [w for w in argv if w in ("serve", "ingest")][:1]
    if split == ["serve"]:  # everything after `serve` belongs to omi-web
        i = argv.index("serve")
        argv, web_args = argv[:i + 1], argv[i + 1:]
    elif split == ["ingest"]:  # everything after `ingest` belongs to omi_ingest
        i = argv.index("ingest")
        argv, ingest_args = argv[:i + 1], argv[i + 1:]
    a = ap.parse_args(argv)
    a.web_args = web_args
    if a.cmd == "ingest":
        a.ingest_args = ingest_args
    if a.cmd == "peer" and a.action != "list" and not a.url:
        ap.error("peer %s needs a URL" % a.action)
    node = Node(a.home)
    try:
        a.fn(node, a)
    except OmiError as e:
        die(str(e))
    except KeyboardInterrupt:
        die("interrupted", 130)
    except BrokenPipeError:
        with contextlib.suppress(OSError):
            sys.stdout = open(os.devnull, "w")
        sys.exit(1)
    except OSError as e:
        die("%s%s" % (e.strerror or e, (": " + e.filename) if getattr(e, "filename", None) else ""))


if __name__ == "__main__":
    main()
