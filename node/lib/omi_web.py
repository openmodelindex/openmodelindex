"""omi_web: read-only search interface for an OMI node (pilot draft 0.2).

Python standard library only. The web server never writes to the node and never
fetches a URL found in an event. It reads events from the node's strfry
database (`strfry export`), re-validates each one with omi_validate and keeps a
SQLite FTS5 projection for search. strfry stays the only authoritative store:
the projection file can be deleted at any time and is rebuilt automatically.

    omi-web --home ~/.omi [--bind 127.0.0.1] [--port 8077] [--brand FILE]

Projection refresh (see node/web/README.md):
  * every `refresh_seconds`, an incremental pass exports events whose
    created_at is within the recent window (`strfry export --since`); events
    are deduplicated by id, so same-second events are never lost or doubled;
  * after each incremental pass the event count in strfry is compared with the
    projection. Any difference (events synced in with old timestamps, events
    removed with `omi remove`) triggers a full reconcile;
  * a full reconcile also runs when deny-ids.txt changes, when the projection
    file is missing, and every `reconcile_seconds` regardless.
A full reconcile streams the whole export, adds missing ids and deletes ids
that are no longer present. Signatures are verified by strfry on every
admission path; this module re-checks the OMI profile only.
"""

import argparse
import configparser
import hashlib
import html
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import omi_validate as V  # noqa: E402
import omi_qr as QR  # noqa: E402

VERSION = "0.2.0-pilot"
LIB = os.path.dirname(os.path.realpath(__file__))

MECH_V1, MECH_V2, MECH_IPFS, MECH_HTTPS = 1, 2, 4, 8
MECHS = [("v1", MECH_V1, "BitTorrent v1"), ("v2", MECH_V2, "BitTorrent v2"),
         ("ipfs", MECH_IPFS, "IPFS"), ("https", MECH_HTTPS, "HTTPS")]
MECH_BY_KEY = {k: (bit, label) for k, bit, label in MECHS}
THEMES = {"plain", "pirate", "archive"}
MAX_QUERY = 256
MAX_PAGE = 200
SNAPSHOT_NAME = re.compile(r"^omi-snapshot-[0-9]{8}T[0-9]{6}Z(\.jsonl|\.jsonl\.gz|\.manifest\.json)$")

DEFAULTS = {
    "name": "omi-node",
    "title": "Open Model Index node",
    "tagline": "Search signed metadata about openly distributed AI models.",
    "footer": "Metadata only. Every field is a signed claim by its author, not a verified fact. "
              "This node hosts no model files.",
    "theme": "plain",
    "relay_url": "",
    "docs_url": "https://openmodelindex.org/",
    "agent_url": "https://openmodelindex.org/agent.md",
    "source_url": "https://github.com/openmodelindex/openmodelindex",
    "compose_url": "https://raw.githubusercontent.com/openmodelindex/openmodelindex/main/deploy/compose/docker-compose.yml",
    "releases_url": "https://github.com/openmodelindex/openmodelindex/releases",
    "donate_enabled": "false",
    "donate_text": "",
    "donate_addresses": "",
    "show_peers": "false",
    "trusted_verifiers": "",
    "trust_forwarded": "false",
    "log_clients": "false",
    "access_log": "true",
    "bind": "127.0.0.1",
    "port": "8077",
    "search_db": "",
    "snapshot_dir": "",
    "refresh_seconds": "30",
    "reconcile_seconds": "600",
    "export_timeout": "900",
    "query_timeout": "3",
    "page_size": "50",
    "max_connections": "64",
}


# ---------------------------------------------------------------- configuration

class Config(dict):
    def bool(self, key):
        return str(self.get(key, "")).strip().lower() in ("1", "true", "yes", "on")

    def int(self, key, lo=None, hi=None):
        try:
            n = int(str(self.get(key)).strip())
        except (TypeError, ValueError):
            n = int(DEFAULTS[key])
        if lo is not None:
            n = max(lo, n)
        if hi is not None:
            n = min(hi, n)
        return n


def read_ini(path, cfg):
    """Merge the [web] section of an INI file into cfg. Unknown keys are ignored."""
    cp = configparser.ConfigParser(interpolation=None)
    with open(path, encoding="utf-8") as fh:
        cp.read_file(fh)
    if cp.has_section("web"):
        for k, v in cp.items("web"):
            if k in DEFAULTS:
                cfg[k] = v.strip()


AGENT_PROMPT = ("Set up an Open Model Index node for me by following {url} exactly. Ask me before spending money, "
                "changing anything already running on a server, opening network ports or changing DNS. When it is "
                "running, show me how you verified it.")
DONATE_LABEL = re.compile(r"^[A-Za-z0-9 ._()-]{1,40}$")
DONATE_ADDR = re.compile(r"^[A-Za-z0-9:._@+/=?&-]{8,200}$")
_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_BECH32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
EVM_NETWORKS = {"ethereum", "base", "arbitrum", "arbitrum one", "optimism", "polygon", "bnb smart chain",
                "bsc", "avalanche c-chain", "gnosis", "linea", "scroll", "zksync era"}


def _b58decode(text):
    n = 0
    for ch in text:
        i = _B58.find(ch)
        if i < 0:
            return None
        n = n * 58 + i
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\0" * (len(text) - len(text.lstrip("1"))) + raw


def _b58check(text, versions):
    raw = _b58decode(text)
    if not raw or len(raw) != 25 or raw[0] not in versions:
        return False
    return hashlib.sha256(hashlib.sha256(raw[:-4]).digest()).digest()[:4] == raw[-4:]


def _bech32_ok(addr, hrp):
    a = addr.lower()
    if addr != a and addr != addr.upper():
        return False
    pos = a.rfind("1")
    if a[:pos] != hrp or pos + 7 > len(a) or len(a) > 90:
        return False
    try:
        data = [_BECH32.index(c) for c in a[pos + 1:]]
    except ValueError:
        return False
    gen = [0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3]
    chk = 1
    for v in [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp] + data:
        top = chk >> 25
        chk = (chk & 0x1ffffff) << 5 ^ v
        for i in range(5):
            chk ^= gen[i] if (top >> i) & 1 else 0
    # bech32 (witness v0) or bech32m (v1+)
    return (data[0] == 0 and chk == 1) or (data[0] != 0 and chk == 0x2bc830a3)


def check_donation_address(network, addr):
    """Return None if addr looks valid for network, else a reason. Unknown networks get the generic check
    only; the operator remains responsible for the address being right."""
    n = network.lower().strip()
    if n == "bitcoin":
        if addr.lower().startswith("bc1"):
            return None if _bech32_ok(addr, "bc") else "not a valid Bitcoin bech32 address (checksum)"
        return None if _b58check(addr, (0x00, 0x05)) else "not a valid Bitcoin address (checksum)"
    if n == "litecoin":
        if addr.lower().startswith("ltc1"):
            return None if _bech32_ok(addr, "ltc") else "not a valid Litecoin bech32 address (checksum)"
        return None if _b58check(addr, (0x30, 0x32, 0x05)) else "not a valid Litecoin address (checksum)"
    if n in EVM_NETWORKS:
        return None if re.match(r"^0x[0-9a-fA-F]{40}$", addr) else "not a 0x-prefixed 40-hex address"
    if n == "monero":
        return None if re.match(r"^[48][%s]{94}([%s]{11})?$" % (_B58, _B58), addr) else \
            "not a Monero address (95 or 106 base58 characters starting with 4 or 8)"
    if n == "solana":
        raw = _b58decode(addr) if 32 <= len(addr) <= 44 else None
        return None if raw is not None and len(raw) == 32 else "not a Solana address (32 bytes, base58)"
    return None


def parse_donations(cfg, warn=None):
    """donate_addresses: entries separated by newlines or ';', each 'ASSET | NETWORK | ADDRESS', for example
    'Bitcoin | Bitcoin | bc1q...' or 'USDC | Base | 0x...'. The network is required so visitors know which chain
    to send on. Invalid entries are dropped and reported through warn(message); there are no defaults."""
    warn = warn or (lambda msg: print("omi-web: " + msg, file=sys.stderr))
    out = []
    entries = [e.strip() for e in re.split(r"[\n;]", cfg.get("donate_addresses", "")) if e.strip()]
    for n, entry in enumerate(entries[:12], 1):
        parts = [x.strip() for x in entry.split("|")]
        if len(parts) != 3:
            warn("donation entry %d ignored: expected 'ASSET | NETWORK | ADDRESS'" % n)
            continue
        asset, network, addr = parts
        if not (DONATE_LABEL.match(asset) and DONATE_LABEL.match(network)):
            warn("donation entry %d ignored: asset and network may use letters, digits, spaces and ._()-" % n)
            continue
        if not DONATE_ADDR.match(addr) or V.has_control(addr):
            warn("donation entry %d (%s on %s) ignored: address has unexpected characters" % (n, asset, network))
            continue
        why = check_donation_address(network, addr)
        if why:
            warn("donation entry %d (%s on %s) ignored: %s" % (n, asset, network, why))
            continue
        out.append({"asset": asset, "network": network, "address": addr})
    if len(entries) > 12:
        warn("only the first 12 donation entries are used")
    return out


def load_config(home, brand=None, overrides=None):
    cfg = Config(DEFAULTS)
    cfg["home"] = os.path.abspath(home)
    node_conf = os.path.join(cfg["home"], "omi.conf")
    if os.path.exists(node_conf):
        cp = configparser.ConfigParser(interpolation=None)
        try:
            cp.read(node_conf, encoding="utf-8")
            cfg["name"] = cp.get("node", "name", fallback=cfg["name"])
            cfg["relay_bind"] = cp.get("node", "bind", fallback="127.0.0.1")
            cfg["relay_port"] = cp.get("node", "port", fallback="7777")
        except configparser.Error:
            pass
    web_conf = os.path.join(cfg["home"], "web.conf")
    if os.path.exists(web_conf):
        read_ini(web_conf, cfg)
    brand = brand or os.environ.get("OMI_WEB_BRAND") or None
    if brand:
        if os.sep not in brand and not brand.endswith(".conf"):
            named = os.path.join(find_web_dir() or "", "brands", brand + ".conf")
            if not re.match(r"^[a-z0-9_-]{1,40}$", brand) or not os.path.isfile(named):
                raise SystemExit("omi-web: unknown brand %r (see web/brands/)" % brand)
            brand = named
        if not os.path.isfile(brand):
            raise SystemExit("omi-web: brand file %s not found" % brand)
        read_ini(brand, cfg)
    # Containers configure the page through environment variables: OMI_WEB_<KEY>, e.g.
    # OMI_WEB_RELAY_URL=wss://node.example.org, OMI_WEB_DONATE_ENABLED=true.
    for k in DEFAULTS:
        v = os.environ.get("OMI_WEB_" + k.upper())
        if v is not None and k not in ("bind", "port", "search_db", "snapshot_dir"):
            cfg[k] = v.replace("\\n", "\n").strip()
    for k, v in (overrides or {}).items():
        if v is not None:
            cfg[k] = str(v)
    if cfg["theme"] not in THEMES:
        cfg["theme"] = "plain"
    for k in ("name", "title", "tagline", "footer"):
        cfg[k] = cfg[k][:300]
    if cfg["relay_url"] and not re.match(r"^wss?://[^\s<>\"']+$", cfg["relay_url"]):
        cfg["relay_url"] = ""
    for k in ("docs_url", "agent_url", "source_url", "compose_url", "releases_url"):
        if cfg[k] and V.check_https(cfg[k]):
            cfg[k] = DEFAULTS[k] if not V.check_https(DEFAULTS[k]) else ""
    cfg["donations"] = parse_donations(cfg) if cfg.bool("donate_enabled") else []
    cfg["search_db"] = cfg["search_db"] or os.path.join(cfg["home"], "state", "search.db")
    cfg["snapshot_dir"] = cfg["snapshot_dir"] or os.path.join(cfg["home"], "snapshots")
    cfg["trusted"] = set(k for k in cfg["trusted_verifiers"].split() if V.HEX64.match(k))
    return cfg


def find_web_dir():
    env = os.environ.get("OMI_WEB_DIR")
    cands = ([env] if env else []) + [os.path.join(LIB, "..", "web"), os.path.join(LIB, "web"),
                                      os.path.join(LIB, "..", "..", "share", "omi", "web")]
    for c in cands:
        if os.path.isfile(os.path.join(c, "static", "style.css")):
            return os.path.abspath(c)
    return None


def find_strfry():
    env = os.environ.get("OMI_STRFRY")
    if env:
        return env
    here = os.path.join(os.path.dirname(os.path.dirname(LIB)), "bin", "strfry")
    if os.path.isfile(here) and os.access(here, os.X_OK):
        return here
    import shutil
    return shutil.which("strfry")


# ---------------------------------------------------------------- event sources

class StrfrySource:
    """Reads events from the node's strfry database (read-only commands)."""

    def __init__(self, home, strfry=None, timeout=900):
        self.home = home
        self.strfry = strfry or find_strfry()
        self.timeout = timeout
        if not self.strfry:
            raise RuntimeError("cannot find strfry; set OMI_STRFRY")

    def _cmd(self, *args):
        return [self.strfry, "--config=" + os.path.join(self.home, "strfry.conf")] + list(args)

    def export(self, since=None):
        args = ["export"] + (["--since=%d" % since] if since else [])
        proc = subprocess.Popen(self._cmd(*args), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                stdin=subprocess.DEVNULL, cwd=self.home)
        timer = threading.Timer(self.timeout, proc.kill)
        timer.start()
        try:
            for line in proc.stdout:
                yield line
            if proc.wait() != 0:
                raise RuntimeError("strfry export exited with %s" % proc.returncode)
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()

    def count(self):
        r = subprocess.run(self._cmd("scan", "--count", json.dumps({"kinds": sorted(V.KINDS)})),
                           capture_output=True, text=True, timeout=self.timeout, stdin=subprocess.DEVNULL,
                           cwd=self.home)
        m = re.findall(r"(\d+)\s*$", r.stdout.strip())
        if r.returncode != 0 or not m:
            raise RuntimeError("strfry scan --count failed")
        return int(m[-1])


class FileSource:
    """JSONL file of events (tests and offline use). The file stands in for strfry."""

    def __init__(self, path):
        self.path = path

    def export(self, since=None):
        with open(self.path, "rb") as fh:
            for line in fh:
                if since:
                    try:
                        if json.loads(line).get("created_at", 0) < since:
                            continue
                    except ValueError:
                        pass
                yield line

    def count(self):
        n = 0
        with open(self.path, "rb") as fh:
            for line in fh:
                try:
                    if json.loads(line).get("kind") in V.KINDS:
                        n += 1
                except ValueError:
                    pass
        return n


# ---------------------------------------------------------------- projection

SCHEMA_VERSION = "1"
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, kind INTEGER, created_at INTEGER, valid INTEGER,
    reason TEXT, json TEXT);
CREATE TABLE IF NOT EXISTS listings(n INTEGER PRIMARY KEY, id TEXT UNIQUE, kind INTEGER, pubkey TEXT,
    created_at INTEGER, title TEXT, publisher TEXT, description TEXT, format TEXT, license TEXT,
    quantization TEXT, architecture TEXT, revision TEXT, size INTEGER, mech INTEGER, x TEXT, btmh TEXT,
    withdrawn INTEGER DEFAULT 0, superseded INTEGER DEFAULT 0, warnings INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS listings_created ON listings(created_at);
CREATE INDEX IF NOT EXISTS listings_pubkey ON listings(pubkey);
CREATE INDEX IF NOT EXISTS listings_format ON listings(format);
CREATE INDEX IF NOT EXISTS listings_license ON listings(license);
CREATE INDEX IF NOT EXISTS listings_quant ON listings(quantization);
CREATE INDEX IF NOT EXISTS listings_publisher ON listings(publisher);
CREATE INDEX IF NOT EXISTS listings_x ON listings(x);
CREATE INDEX IF NOT EXISTS listings_btmh ON listings(btmh);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(title, publisher, description, other,
    tokenize = 'unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS labels(id TEXT PRIMARY KEY, pubkey TEXT, created_at INTEGER, claim TEXT, result TEXT,
    observed_at INTEGER, method TEXT, content TEXT, locator TEXT, evidence TEXT);
CREATE TABLE IF NOT EXISTS label_targets(label_id TEXT, target_id TEXT, PRIMARY KEY(label_id, target_id));
CREATE INDEX IF NOT EXISTS label_targets_target ON label_targets(target_id);
CREATE TABLE IF NOT EXISTS digests(listing_id TEXT, digest TEXT, PRIMARY KEY(listing_id, digest));
CREATE INDEX IF NOT EXISTS digests_digest ON digests(digest);
CREATE TABLE IF NOT EXISTS supersedes(listing_id TEXT PRIMARY KEY, target_id TEXT);
CREATE INDEX IF NOT EXISTS supersedes_target ON supersedes(target_id);
"""

FLAGS_SQL = """
UPDATE listings SET
  withdrawn = EXISTS(SELECT 1 FROM label_targets lt JOIN labels lb ON lb.id = lt.label_id
      WHERE lt.target_id = listings.id AND lb.claim = 'withdrawn' AND lb.result = 'confirmed'
      AND lb.pubkey = listings.pubkey),
  superseded = EXISTS(SELECT 1 FROM supersedes s JOIN listings l2 ON l2.id = s.listing_id
      WHERE s.target_id = listings.id AND l2.pubkey = listings.pubkey),
  warnings = (SELECT COUNT(*) FROM label_targets lt JOIN labels lb ON lb.id = lt.label_id
      WHERE lt.target_id = listings.id AND lb.claim = 'security_warning' AND lb.result = 'confirmed')
"""


def read_deny_ids(path):
    out = set()
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                tok = line.split("#", 1)[0].strip().split()
                if tok and V.HEX64.match(tok[0]):
                    out.add(tok[0])
    except OSError:
        pass
    return out


def deny_path(home):
    name = "deny-ids.txt"
    cp = configparser.ConfigParser(interpolation=None)
    try:
        cp.read(os.path.join(home, "policy.conf"), encoding="utf-8")
        name = cp.get("policy", "deny_ids_file", fallback=name).strip() or name
    except configparser.Error:
        pass
    return name if os.path.isabs(name) else os.path.join(home, name)


def file_mtime(path):
    try:
        st = os.stat(path)
        return "%d:%d" % (st.st_mtime_ns, st.st_size)
    except OSError:
        return "missing"


class Projection:
    """Rebuildable SQLite FTS5 index of the node's events. Only the refresh thread writes."""

    def __init__(self, path, source, deny_file=None, refresh_seconds=30, reconcile_seconds=600, skew=900):
        self.path = path
        self.source = source
        self.deny_file = deny_file
        self.refresh_seconds = refresh_seconds
        self.reconcile_seconds = reconcile_seconds
        self.skew = skew
        self.db = None
        self.lock = threading.Lock()
        self.last_error = None
        self.ready = threading.Event()
        self._stop = threading.Event()

    # connection management
    def _open(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
        cur = db.execute("SELECT name FROM sqlite_master WHERE name='meta'")
        if cur.fetchone():
            v = db.execute("SELECT v FROM meta WHERE k='schema'").fetchone()
            if not v or v[0] != SCHEMA_VERSION:
                db.close()
                self._delete_files()
                return self._open()
        db.executescript(SCHEMA)
        db.execute("INSERT OR REPLACE INTO meta VALUES('schema', ?)", (SCHEMA_VERSION,))
        return db

    def _delete_files(self):
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(self.path + suffix)
            except OSError:
                pass

    def _meta(self, key, default=None):
        r = self.db.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
        return r[0] if r else default

    def _set_meta(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES(?, ?)", (key, str(value)))

    # indexing
    def _remove(self, eid):
        db = self.db
        r = db.execute("SELECT n FROM listings WHERE id=?", (eid,)).fetchone()
        if r:
            db.execute("DELETE FROM fts WHERE rowid=?", (r[0],))
            db.execute("DELETE FROM listings WHERE n=?", (r[0],))
            db.execute("DELETE FROM digests WHERE listing_id=?", (eid,))
            db.execute("DELETE FROM supersedes WHERE listing_id=?", (eid,))
        db.execute("DELETE FROM labels WHERE id=?", (eid,))
        db.execute("DELETE FROM label_targets WHERE label_id=?", (eid,))
        db.execute("DELETE FROM events WHERE id=?", (eid,))

    def _add(self, line, deny):
        """Index one exported line. Returns (event id or None when unusable, newly added)."""
        try:
            ev = V.parse_event_json(line)
            problems = []
        except (ValueError, UnicodeDecodeError) as e:
            # Record ids of events that strfry holds but our strict parser refuses (e.g. duplicate keys),
            # so the count check stays consistent. They are never shown.
            try:
                ev = json.loads(line)
            except (ValueError, UnicodeDecodeError):
                return None, False
            if not isinstance(ev, dict):
                return None, False
            problems = [str(e)]
        eid = ev.get("id")
        if not isinstance(eid, str) or not V.HEX64.match(eid):
            return None, False
        if self.db.execute("SELECT 1 FROM events WHERE id=?", (eid,)).fetchone():
            return eid, False
        kind = ev.get("kind") if isinstance(ev.get("kind"), int) else -1
        created = ev.get("created_at") if isinstance(ev.get("created_at"), int) else 0
        problems = problems or V.validate_event(ev)
        if eid in deny:
            problems = ["listed in deny-ids.txt"] + problems
        if problems:
            self.db.execute("INSERT INTO events VALUES(?,?,?,0,?,NULL)", (eid, kind, created, "; ".join(problems)[:500]))
            return eid, True
        raw = json.dumps(ev, ensure_ascii=False, separators=(",", ":"))
        self.db.execute("INSERT INTO events VALUES(?,?,?,1,NULL,?)", (eid, kind, created, raw))
        if kind in (V.KIND_TORRENT, V.KIND_LISTING):
            self._index_listing(ev)
        elif kind == V.KIND_LABEL:
            self._index_label(ev)
        return eid, True

    def _index_listing(self, ev):
        tv = lambda n: V.tag_value(ev, n) or ""  # noqa: E731
        mech = 0
        x = tv("x") if ev["kind"] == V.KIND_TORRENT else ""
        btmh = ""
        if x:
            mech |= MECH_V1
        for t in ev["tags"]:
            if t[0] == "i" and len(t) > 1:
                if t[1].startswith("btmh:"):
                    mech |= MECH_V2
                    btmh = t[1][5:]
                elif t[1].startswith("ipfs:"):
                    mech |= MECH_IPFS
            elif t[0] == "download":
                mech |= MECH_HTTPS
        other = " ".join([tv("format"), tv("license"), tv("quantization"), tv("architecture"), tv("revision")] +
                         [t[1] for t in ev["tags"] if len(t) > 1 and t[0] in ("base_model", "file")] +
                         [t[1] for t in ev["tags"] if len(t) > 1 and t[0] == "t" and t[1] != V.PROFILE_MARKER])
        cur = self.db.execute(
            "INSERT INTO listings(id, kind, pubkey, created_at, title, publisher, description, format, license,"
            " quantization, architecture, revision, size, mech, x, btmh) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ev["id"], ev["kind"], ev["pubkey"], ev["created_at"], tv("title"), tv("publisher"), ev.get("content", ""),
             tv("format"), tv("license"), tv("quantization"), tv("architecture"), tv("revision"),
             V.canonical_int(tv("size")) or 0, mech, x, btmh))
        self.db.execute("INSERT INTO fts(rowid, title, publisher, description, other) VALUES(?,?,?,?,?)",
                        (cur.lastrowid, tv("title"), tv("publisher"), ev.get("content", ""), other))
        for d in V.weight_digests(ev):
            self.db.execute("INSERT OR IGNORE INTO digests VALUES(?,?)", (ev["id"], d))
        for t in ev["tags"]:
            if t[0] == "e" and len(t) >= 4 and t[3] == "supersedes":
                self.db.execute("INSERT OR REPLACE INTO supersedes VALUES(?,?)", (ev["id"], t[1]))

    def _index_label(self, ev):
        tv = lambda n: V.tag_value(ev, n)  # noqa: E731
        evidence = [t[1:3] for t in ev["tags"] if t[0] == "evidence" and len(t) > 1]
        self.db.execute("INSERT INTO labels VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (ev["id"], ev["pubkey"], ev["created_at"], tv("l"), tv("result"),
                         V.canonical_int(tv("observed_at") or ""), tv("method"), ev.get("content", ""),
                         tv("locator"), json.dumps(evidence)))
        for t in ev["tags"]:
            if t[0] == "e" and len(t) > 1:
                self.db.execute("INSERT OR IGNORE INTO label_targets VALUES(?,?)", (ev["id"], t[1]))

    # refresh passes
    def _incremental(self, since, deny):
        added = 0
        self.db.execute("BEGIN")
        try:
            for i, line in enumerate(self.source.export(since=since)):
                if not line.strip():
                    continue
                if self._add(line, deny)[1]:
                    added += 1
                if i % 2000 == 1999:
                    self.db.execute("COMMIT")
                    self.db.execute("BEGIN")
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        return added

    def _full(self, deny):
        db = self.db
        db.execute("DROP TABLE IF EXISTS temp.seen")
        db.execute("CREATE TEMP TABLE seen(id TEXT PRIMARY KEY)")
        changed = 0
        db.execute("BEGIN")
        try:
            # Re-evaluate events hidden by an earlier deny list (the list may have shrunk).
            db.execute("DELETE FROM events WHERE valid=0 AND reason LIKE 'listed in deny-ids.txt%'")
            for i, line in enumerate(self.source.export()):
                if not line.strip():
                    continue
                eid, new = self._add(line, deny)
                if eid:
                    db.execute("INSERT OR IGNORE INTO temp.seen VALUES(?)", (eid,))
                    changed += new
                if i % 2000 == 1999:
                    db.execute("COMMIT")
                    db.execute("BEGIN")
            gone = [r[0] for r in db.execute("SELECT id FROM events WHERE id NOT IN (SELECT id FROM temp.seen)")]
            # Events newly listed in deny-ids.txt but still present in strfry.
            # They stay in the events table (not shown) so the count check stays consistent.
            denied = [(r[0], r[1], r[2]) for r in db.execute("SELECT id, kind, created_at FROM events WHERE valid=1")
                      if r[0] in deny] if deny else []
            for eid in gone:
                self._remove(eid)
            for eid, kind, created in denied:
                self._remove(eid)
                db.execute("INSERT INTO events VALUES(?,?,?,0,?,NULL)", (eid, kind, created, "listed in deny-ids.txt"))
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        db.execute("DROP TABLE IF EXISTS temp.seen")
        return changed + len(gone) + len(denied)

    def _recompute_flags(self):
        self.db.execute("BEGIN")
        self.db.execute(FLAGS_SQL)
        self.db.execute("COMMIT")

    def counts_match(self):
        n = self.db.execute("SELECT COUNT(*) FROM events WHERE kind IN (%s)" %
                            ",".join(str(k) for k in sorted(V.KINDS))).fetchone()[0]
        return n == self.source.count(), n

    def refresh(self, force_full=False):
        """One refresh step. Returns a short description of what happened."""
        with self.lock:
            if self.db is None or not os.path.exists(self.path):
                if self.db is not None:
                    self.db.close()
                self.db = self._open()
            now = int(time.time())
            deny_state = file_mtime(self.deny_file) if self.deny_file else "none"
            deny = read_deny_ids(self.deny_file) if self.deny_file else set()
            last_full = int(self._meta("last_full", "0"))
            full = (force_full or self._meta("built") != "1" or deny_state != self._meta("deny_state")
                    or now - last_full >= self.reconcile_seconds)
            what = "full"
            if not full:
                since = max(0, int(self._meta("last_refresh", "0")) - self.skew - 60)
                added = self._incremental(since, deny)
                ok, _ = self.counts_match()
                what = "incremental (+%d)" % added
                if added:
                    self._recompute_flags()
                if not ok:
                    full = True
                    what += ", count differs"
            if full:
                changed = self._full(deny)
                self._recompute_flags()
                self._set_meta("last_full", now)
                self._set_meta("deny_state", deny_state)
                self._set_meta("built", "1")
                what += " (%d changes)" % changed
            self._set_meta("last_refresh", now)
            self.last_error = None
            self.ready.set()
            return what

    def run(self):
        """Refresh loop for a background thread."""
        while not self._stop.is_set():
            try:
                self.refresh()
            except Exception as e:  # keep serving the last good projection
                self.last_error = "%s: %s" % (type(e).__name__, str(e)[:300])
                sys.stderr.write("omi-web: refresh failed: %s\n" % self.last_error)
                self.ready.set()
            self._stop.wait(self.refresh_seconds)

    def stop(self):
        self._stop.set()


# ---------------------------------------------------------------- read side

class QueryTimeout(Exception):
    pass


def open_ro(path, timeout_s):
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    db = sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(path), uri=True, timeout=5,
                         check_same_thread=False)
    db.row_factory = sqlite3.Row
    deadline = time.monotonic() + timeout_s
    db.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 20000)
    return db


def fts_query(q):
    """Turn free text into a safe FTS5 expression: quoted prefix terms joined by AND."""
    terms = re.findall(r"\w+", q, re.UNICODE)[:16]
    return " AND ".join('"%s"*' % t for t in terms)


class Search:
    def __init__(self, q="", fmt="", license="", quant="", mechs=(), author="", publisher="",
                 show_all=False, sort="", page=1, page_size=50):
        self.q = (q or "").strip()[:MAX_QUERY]
        self.fmt = (fmt or "")[:256]
        self.license = (license or "")[:256]
        self.quant = (quant or "")[:256]
        self.mechs = [m for m in mechs if m in MECH_BY_KEY]
        self.author = author if V.HEX64.match(author or "") else ""
        self.publisher = (publisher or "")[:256]
        self.show_all = bool(show_all)
        self.sort = sort if sort in ("relevance", "recent", "size", "title") else ""
        self.page = max(1, min(MAX_PAGE, page))
        self.page_size = page_size

    @classmethod
    def from_params(cls, p, page_size):
        def one(k):
            v = p.get(k) or [""]
            return v[0]
        try:
            page = int(one("page") or "1")
        except ValueError:
            page = 1
        return cls(q=one("q"), fmt=one("format"), license=one("license"), quant=one("quantization"),
                   mechs=p.get("mech", [])[:4], author=one("author"), publisher=one("publisher"),
                   show_all=one("show") == "all", sort=one("sort"), page=page, page_size=page_size)

    def params(self, **over):
        d = {"q": self.q, "format": self.fmt, "license": self.license, "quantization": self.quant,
             "author": self.author, "publisher": self.publisher, "show": "all" if self.show_all else "",
             "sort": self.sort, "page": str(self.page)}
        d.update(over)
        items = [(k, v) for k, v in d.items() if v and not (k == "page" and v == "1")]
        items += [("mech", m) for m in self.mechs]
        return urllib.parse.urlencode(items)

    def run(self, db):
        joins, where, args = "", [], []
        q = self.q
        hexq = q.lower()
        for prefix in ("sha256:", "urn:btih:", "urn:btmh:", "btmh:"):
            if hexq.startswith(prefix):
                hexq = hexq[len(prefix):]
        order = "l.created_at DESC, l.id"
        if V.HEX64.match(hexq):
            where.append("(l.id = ? OR l.pubkey = ? OR l.id IN (SELECT listing_id FROM digests WHERE digest = ?))")
            args += [hexq, hexq, hexq]
        elif V.HEX40.match(hexq):
            where.append("l.x = ?")
            args.append(hexq)
        elif V.BTMH.match(hexq):
            where.append("l.btmh = ?")
            args.append(hexq)
        elif q:
            expr = fts_query(q)
            if expr:
                joins = " JOIN fts ON fts.rowid = l.n"
                where.append("fts MATCH ?")
                args.append(expr)
                if self.sort in ("", "relevance"):
                    order = "bm25(fts, 10.0, 5.0, 1.0, 1.0), l.created_at DESC"
        if self.sort == "recent":
            order = "l.created_at DESC, l.id"
        elif self.sort == "size":
            order = "l.size DESC, l.id"
        elif self.sort == "title":
            order = "l.title COLLATE NOCASE, l.id"
        for col, val in (("format", self.fmt), ("license", self.license), ("quantization", self.quant),
                         ("pubkey", self.author), ("publisher", self.publisher)):
            if val:
                where.append("l.%s = ?" % col)
                args.append(val)
        if self.mechs:
            mask = 0
            for m in self.mechs:
                mask |= MECH_BY_KEY[m][0]
            where.append("(l.mech & ?) != 0")
            args.append(mask)
        visible = list(where)
        if not self.show_all:
            visible.append("l.withdrawn = 0 AND l.superseded = 0")
        base = "FROM listings l" + joins + (" WHERE " + " AND ".join(visible) if visible else "")
        total = db.execute("SELECT COUNT(*) " + base, args).fetchone()[0]
        hidden = 0
        if not self.show_all:
            hbase = "FROM listings l" + joins + " WHERE " + " AND ".join(where + ["(l.withdrawn = 1 OR l.superseded = 1)"])
            hidden = db.execute("SELECT COUNT(*) " + hbase, args).fetchone()[0]
        rows = db.execute("SELECT l.* " + base + " ORDER BY " + order + " LIMIT ? OFFSET ?",
                          args + [self.page_size, (self.page - 1) * self.page_size]).fetchall()
        return total, hidden, rows


def row_dict(r):
    d = {k: r[k] for k in ("id", "kind", "pubkey", "created_at", "title", "publisher", "format", "license",
                           "quantization", "architecture", "revision", "size")}
    d["mechanisms"] = [k for k, bit, _ in MECHS if r["mech"] & bit]
    d["withdrawn"] = bool(r["withdrawn"])
    d["superseded"] = bool(r["superseded"])
    d["security_warning_claims"] = r["warnings"]
    return d


def facets(db, col, limit=60):
    return db.execute("SELECT %s AS v, COUNT(*) AS c FROM listings WHERE %s != '' AND withdrawn = 0 AND superseded = 0"
                      " GROUP BY %s ORDER BY c DESC, v LIMIT ?" % (col, col, col), (limit,)).fetchall()


def load_event(db, eid):
    r = db.execute("SELECT json FROM events WHERE id=? AND valid=1", (eid,)).fetchone()
    return json.loads(r[0]) if r else None


def label_dict(r, targets=None):
    d = {"id": r["id"], "author": r["pubkey"], "created_at": r["created_at"], "claim": r["claim"],
         "result": r["result"], "observed_at": r["observed_at"], "method": r["method"],
         "explanation": r["content"], "evidence": json.loads(r["evidence"] or "[]")}
    if r["locator"]:
        d["locator"] = r["locator"]
    if targets is not None:
        d["targets"] = targets
    return d


def listing_details(db, eid, trusted=frozenset()):
    """Everything the detail page and /api/listing need, as plain data."""
    ev = load_event(db, eid)
    if ev is None or ev.get("kind") not in (V.KIND_TORRENT, V.KIND_LISTING):
        return None
    row = db.execute("SELECT * FROM listings WHERE id=?", (eid,)).fetchone()
    labels = []
    for r in db.execute("SELECT lb.* FROM label_targets lt JOIN labels lb ON lb.id = lt.label_id"
                        " WHERE lt.target_id = ? ORDER BY lb.created_at DESC, lb.id LIMIT 500", (eid,)):
        targets = [t[0] for t in db.execute("SELECT target_id FROM label_targets WHERE label_id=?", (r["id"],))]
        labels.append(label_dict(r, targets))
    withdrawals = [l for l in labels if l["claim"] == "withdrawn" and l["result"] == "confirmed"
                   and l["author"] == ev["pubkey"]]
    warnings = [l for l in labels if l["claim"] == "security_warning" and l["result"] == "confirmed"]
    for l in labels:
        if l["claim"] == "withdrawn":
            l["effective"] = l["author"] == ev["pubkey"] and l["result"] == "confirmed"
    # supersession, same author only
    superseded_by, superseded_by_other = [], []
    for r in db.execute("SELECT l.id, l.pubkey, l.title, l.created_at FROM supersedes s JOIN listings l"
                        " ON l.id = s.listing_id WHERE s.target_id = ? ORDER BY l.created_at DESC LIMIT 50", (eid,)):
        (superseded_by if r["pubkey"] == ev["pubkey"] else superseded_by_other).append(
            {"id": r["id"], "title": r["title"], "author": r["pubkey"], "created_at": r["created_at"]})
    supersedes = None
    for t in ev["tags"]:
        if t[0] == "e" and len(t) >= 4 and t[3] == "supersedes":
            prev = db.execute("SELECT id, pubkey, title FROM listings WHERE id=?", (t[1],)).fetchone()
            if prev is None:
                supersedes = {"id": t[1], "state": "not on this node"}
            elif prev["pubkey"] != ev["pubkey"]:
                supersedes = {"id": t[1], "title": prev["title"], "state": "different author: ignored"}
            else:
                supersedes = {"id": t[1], "title": prev["title"], "state": "same author"}
    # related packages: shared declared weight digests (not transitive, not equivalence)
    mine_files = V.file_tuples(ev)
    related = []
    for r in db.execute("SELECT d2.listing_id AS id, COUNT(*) AS shared FROM digests d1 JOIN digests d2"
                        " ON d1.digest = d2.digest WHERE d1.listing_id = ? AND d2.listing_id != ?"
                        " GROUP BY d2.listing_id ORDER BY shared DESC LIMIT 50", (eid, eid)):
        other = load_event(db, r["id"])
        orow = db.execute("SELECT * FROM listings WHERE id=?", (r["id"],)).fetchone()
        if other is None or orow is None:
            continue
        of = V.file_tuples(other)
        state = "matching declared package" if mine_files and of and mine_files == of else "related package"
        related.append(dict(row_dict(orow), shared_weight_digests=r["shared"], relation=state))
    # interchangeable packages: only package_equivalence labels, with provenance
    equivalence = []
    for l in labels:
        if l["claim"] != "package_equivalence":
            continue
        others = [t for t in l["targets"] if t != eid]
        if not others:
            continue
        orow = db.execute("SELECT * FROM listings WHERE id=?", (others[0],)).fetchone()
        equivalence.append({"label": l, "other_id": others[0], "other": row_dict(orow) if orow else None,
                            "verifier_trusted_by_operator": l["author"] in trusted})
    files = []
    for t in ev["tags"]:
        if t[0] == "file" and len(t) >= 3:
            files.append({"path": t[1], "size": t[2], "sha256": t[3] if len(t) > 3 else "",
                          "role": t[4] if len(t) > 4 else ""})
    return {"event": ev, "listing": row_dict(row), "locators": V.locators(ev), "files": files,
            "files_complete": V.tag_value(ev, "files_complete") == "true", "labels": labels,
            "withdrawals": withdrawals, "security_warnings": warnings, "superseded_by": superseded_by,
            "superseded_by_other_authors": superseded_by_other, "supersedes": supersedes,
            "related": related, "equivalence": equivalence}


def stats(db):
    out = {}
    for kind, n in db.execute("SELECT kind, COUNT(*) FROM events WHERE valid=1 GROUP BY kind"):
        out["kind_%d" % kind] = n
    out["listings"] = out.get("kind_2003", 0) + out.get("kind_7864", 0)
    out["labels"] = out.get("kind_1985", 0)
    out["not_indexed"] = db.execute("SELECT COUNT(*) FROM events WHERE valid=0").fetchone()[0]
    out["withdrawn"] = db.execute("SELECT COUNT(*) FROM listings WHERE withdrawn=1").fetchone()[0]
    out["superseded"] = db.execute("SELECT COUNT(*) FROM listings WHERE superseded=1").fetchone()[0]
    r = db.execute("SELECT v FROM meta WHERE k='last_refresh'").fetchone()
    out["last_refresh"] = int(r[0]) if r else None
    return out


# ---------------------------------------------------------------- text helpers

_UNSAFE = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f؜‎‏‪-‮⁦-⁩]")


def clean(s):
    """Show control and bidi formatting characters as visible escapes."""
    return _UNSAFE.sub(lambda m: "\\u%04x" % ord(m.group()), str(s))


def h(s):
    return html.escape(clean("" if s is None else s), quote=True)


def human_size(n):
    if not n:
        return "-"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if n < 1000 or unit == "PB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1000


def when(ts, date_only=False):
    if ts is None:
        return "-"
    try:
        return time.strftime("%Y-%m-%d" if date_only else "%Y-%m-%d %H:%M UTC", time.gmtime(int(ts)))
    except (ValueError, OverflowError, OSError):
        return "-"


_B32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


def _polymod(values):
    gen = [0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3]
    chk = 1
    for v in values:
        b = chk >> 25
        chk = ((chk & 0x1ffffff) << 5) ^ v
        for i in range(5):
            if (b >> i) & 1:
                chk ^= gen[i]
    return chk


def npub(hexkey):
    """NIP-19 npub (bech32) for a 64-hex public key."""
    acc = bits = 0
    data = []
    for b in bytes.fromhex(hexkey):
        acc = (acc << 8) | b
        bits += 8
        while bits >= 5:
            bits -= 5
            data.append((acc >> bits) & 31)
    if bits:
        data.append((acc << (5 - bits)) & 31)
    hrp = "npub"
    exp = [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]
    pm = _polymod(exp + data + [0] * 6) ^ 1
    return hrp + "1" + "".join(_B32[d] for d in data + [(pm >> 5 * (5 - i)) & 31 for i in range(6)])


def short(k):
    return k[:12] if k else ""


def ext_link(url):
    """HTTPS URL from an event: shown as text, linked only if it passes the validator."""
    if url and V.check_https(url) is None:
        return '<a href="%s" rel="nofollow noopener noreferrer">%s</a>' % (h(url), h(url))
    return "<span>%s</span>" % h(url or "-")


def copy_button(value):
    return ' <button type="button" class="copy" data-copy="%s" hidden>Copy</button>' % h(value)


# ---------------------------------------------------------------- pages

class Pages:
    def __init__(self, cfg, projection=None):
        self.cfg = cfg
        self.projection = projection
        self._nip11 = (0, None, None)

    # layout
    def page(self, title, body, q=""):
        c = self.cfg
        notice = ""
        p = self.projection
        if p is not None and not p.ready.is_set():
            notice = '<p class="notice" role="status">The search index is being built. Results may be incomplete.</p>'
        elif p is not None and p.last_error:
            notice = '<p class="notice" role="status">The search index could not be refreshed recently; results may be out of date.</p>'
        return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>{title} - {site}</title>
<link rel="stylesheet" href="/static/style.css">
</head>
<body class="theme-{theme}">
<a class="skip" href="#main">Skip to content</a>
<header>
<div class="masthead"><a class="brand" href="/">{site}</a> <span class="tagline">{tagline}</span></div>
<nav aria-label="Main"><a href="/">Search</a> <a href="/browse">Browse</a> <a href="/snapshot">Snapshot</a> <a href="/about">About</a></nav>
<nav class="actions" aria-label="Take part"><a class="support" href="/support">Support the Network</a> <a href="/run">Run your own node</a> <a href="/snapshot">Download this index</a> <a href="/connect">Connect to this node</a> <a href="{source}" rel="noopener noreferrer">Source code</a></nav>
<form class="searchbar" role="search" action="/search" method="get">
<label for="q">Search listings</label>
<input id="q" name="q" type="search" maxlength="{maxq}" value="{q}" placeholder="name, publisher, description, sha256 or infohash">
<button type="submit">Search</button>
</form>
</header>
<main id="main">
{notice}{body}
</main>
<footer>
<p>{footer}</p>
<p>Node: {name}. <a href="/about">About this node</a>. <a href="/support">Support the Network</a>. <a href="/snapshot">Download a snapshot</a>.{docs} Open Model Index pilot draft 0.2.</p>
</footer>
<script src="/static/copy.js"></script>
</body>
</html>
""".format(title=h(title), site=h(c["title"]), theme=h(c["theme"]), tagline=h(c["tagline"]), maxq=MAX_QUERY,
           q=h(q), notice=notice, body=body, footer=h(c["footer"]), name=h(c["name"]),
           source=h(c["source_url"] or DEFAULTS["source_url"]),
           docs=(' <a href="%s" rel="noopener noreferrer">Open Model Index documentation</a>.' % h(c["docs_url"]))
           if c["docs_url"] else "")

    def badges(self, r):
        out = []
        if r["withdrawn"]:
            out.append('<span class="badge bad">withdrawn by author</span>')
        if r["superseded"]:
            out.append('<span class="badge old">superseded by author</span>')
        if r["warnings"]:
            out.append('<span class="badge bad">security warning claimed (%d)</span>' % r["warnings"])
        return " ".join(out)

    def results_table(self, rows):
        if not rows:
            return '<p>No listings found.</p>'
        out = ['<div class="scroll"><table class="results"><thead><tr><th scope="col">Title</th>'
               '<th scope="col">Publisher (claimed)</th><th scope="col">Format</th><th scope="col">Quant.</th>'
               '<th scope="col" class="num">Size</th><th scope="col">License (claimed)</th>'
               '<th scope="col">Get via</th><th scope="col">Listed</th><th scope="col">Signed by</th></tr></thead><tbody>']
        for r in rows:
            mech = " ".join('<abbr title="%s">%s</abbr>' % (label, key.upper()) for key, bit, label in MECHS if r["mech"] & bit)
            out.append('<tr><td><a href="/listing/%s">%s</a> %s</td><td>%s</td><td>%s</td><td>%s</td>'
                       '<td class="num" title="%s bytes">%s</td><td>%s</td><td>%s</td><td>%s</td>'
                       '<td><a class="mono" href="/search?author=%s" title="%s">%s</a></td></tr>' % (
                           h(r["id"]), h(r["title"]), self.badges(r), h(r["publisher"]), h(r["format"]),
                           h(r["quantization"] or "-"), h(r["size"]), h(human_size(r["size"])), h(r["license"]),
                           mech, h(when(r["created_at"], True)), h(r["pubkey"]), h(r["pubkey"]), h(short(r["pubkey"]))))
        out.append("</tbody></table></div>")
        return "".join(out)

    def pager(self, s, total, path):
        pages = min(MAX_PAGE, max(1, (total + s.page_size - 1) // s.page_size))
        if pages <= 1:
            return ""
        parts = ['<nav class="pager" aria-label="Pages">']
        if s.page > 1:
            parts.append('<a rel="prev" href="%s?%s">&larr; Previous</a>' % (path, h(s.params(page=str(s.page - 1)))))
        parts.append("<span>Page %d of %d</span>" % (s.page, pages))
        if s.page < pages:
            parts.append('<a rel="next" href="%s?%s">Next &rarr;</a>' % (path, h(s.params(page=str(s.page + 1)))))
        parts.append("</nav>")
        return " ".join(parts)

    def filter_form(self, db, s):
        def select(name, label, current, col):
            opts = ['<option value="">any</option>']
            seen = False
            for r in facets(db, col):
                sel = " selected" if r["v"] == current else ""
                seen = seen or bool(sel)
                opts.append('<option value="%s"%s>%s (%d)</option>' % (h(r["v"]), sel, h(r["v"]), r["c"]))
            if current and not seen:
                opts.append('<option value="%s" selected>%s</option>' % (h(current), h(current)))
            return '<label>%s <select name="%s">%s</select></label>' % (label, name, "".join(opts))
        mechs = " ".join('<label class="check"><input type="checkbox" name="mech" value="%s"%s> %s</label>' % (
            k, " checked" if k in s.mechs else "", label) for k, _, label in MECHS)
        sorts = "".join('<option value="%s"%s>%s</option>' % (v, " selected" if s.sort == v else "", t)
                        for v, t in (("", "best match"), ("recent", "newest"), ("size", "largest"), ("title", "title")))
        hidden = ""
        for k in ("author", "publisher"):
            v = getattr(s, k)
            if v:
                hidden += '<input type="hidden" name="%s" value="%s">' % (k, h(v))
        return """<form class="filters" action="/search" method="get">
<input type="hidden" name="q" value="{q}">{hidden}
<fieldset><legend>Filter</legend>
{fmt} {lic} {quant}
<span class="group" role="group" aria-label="Distribution">Distribution: {mechs}</span>
<label>Sort <select name="sort">{sorts}</select></label>
<label class="check"><input type="checkbox" name="show" value="all"{all}> include withdrawn and superseded</label>
<button type="submit">Apply</button>
</fieldset>
</form>""".format(q=h(s.q), hidden=hidden, fmt=select("format", "Format", s.fmt, "format"),
                  lic=select("license", "License", s.license, "license"),
                  quant=select("quantization", "Quantization", s.quant, "quantization"), mechs=mechs,
                  sorts=sorts, all=" checked" if s.show_all else "")

    def search_page(self, db, s, path="/search", heading=None):
        total, hidden, rows = s.run(db)
        bits = []
        if s.q:
            bits.append("matching <q>%s</q>" % h(s.q))
        if s.author:
            bits.append('signed by <span class="mono">%s</span>' % h(s.author))
        if s.publisher:
            bits.append("publisher claimed as <q>%s</q>" % h(s.publisher))
        head = heading or "Search results"
        summary = "<p>%d listing%s %s." % (total, "" if total == 1 else "s", " ".join(bits))
        if hidden:
            summary += ' %d withdrawn or superseded listing%s hidden: <a href="%s?%s">show them</a>.' % (
                hidden, "" if hidden == 1 else "s", path, h(s.params(show="all", page="1")))
        summary += ' <a href="/api/search?%s">JSON</a></p>' % h(s.params())
        body = "<h1>%s</h1>%s%s%s%s" % (h(head), self.filter_form(db, s), summary, self.results_table(rows),
                                         self.pager(s, total, path))
        return self.page(head if not s.q else "%s: %s" % (head, s.q), body, s.q)

    def home(self, db):
        st = stats(db)
        s = Search(sort="recent", page_size=20)
        _, _, rows = s.run(db)
        body = """<p class="intro">{listings} listings and {labels} labels on this node. Search above, or
<a href="/browse">browse everything</a>. Listings are signed claims by their authors; this node does not host
model files and has not verified them.</p>
<h1>Recently listed</h1>{table}<p><a href="/browse">More listings</a></p>""".format(
            listings=st["listings"], labels=st["labels"], table=self.results_table(rows))
        return self.page("Search", body)

    def browse(self, db, s):
        s.sort = s.sort or "recent"
        blocks = []
        for col, label, param in (("format", "Formats", "format"), ("license", "Licenses", "license"),
                                  ("quantization", "Quantizations", "quantization"), ("publisher", "Publishers", "publisher")):
            items = facets(db, col, 30)
            if items:
                blocks.append('<div class="facet"><h2>%s</h2><ul>%s</ul></div>' % (label, "".join(
                    '<li><a href="/search?%s">%s</a> (%d)</li>' % (h(urllib.parse.urlencode({param: r["v"]})), h(r["v"]), r["c"])
                    for r in items)))
        mech_links = " ".join('<a href="/search?mech=%s">%s</a>' % (k, label) for k, _, label in MECHS)
        total, hidden, rows = s.run(db)
        body = ('<h1>Browse</h1><div class="facets">%s<div class="facet"><h2>Distribution</h2><p>%s</p></div></div>'
                '<h2>All listings, newest first</h2><p>%d listings.%s <a href="/api/search?%s">JSON</a></p>%s%s') % (
            "".join(blocks), mech_links, total,
            (' %d withdrawn or superseded hidden: <a href="/browse?%s">show them</a>.' % (hidden, h(s.params(show="all", page="1")))) if hidden else "",
            h(s.params()), self.results_table(rows), self.pager(s, total, "/browse"))
        return self.page("Browse", body)

    def claim_row(self, l, listing_author):
        note = ""
        if l["claim"] == "withdrawn":
            note = (" (by the listing author: the listing is withdrawn)" if l.get("effective")
                    else " (not by the listing author: no effect on this listing)")
        ev = ""
        for e in l["evidence"]:
            ev += "<br>evidence: %s%s" % (ext_link(e[0]) if e[0].startswith("https://") else "<span>%s</span>" % h(e[0]),
                                          (' sha256 <span class="mono">%s</span>' % h(e[1])) if len(e) > 1 and e[1] else "")
        loc = ('<br>locator tested: <span class="mono">%s</span>' % h(l["locator"])) if l.get("locator") else ""
        return ('<tr><td>%s%s</td><td>%s</td><td><a class="mono" href="/search?author=%s" title="%s">%s</a>%s</td>'
                '<td>%s</td><td>%s<br><span class="muted">signed %s</span></td><td class="pre">%s%s%s</td></tr>') % (
            h(l["claim"]), h(note), h(l["result"]), h(l["author"]), h(l["author"]), h(short(l["author"])),
            " (listing author)" if l["author"] == listing_author else "",
            h(l["method"]), h(when(l["observed_at"])), h(when(l["created_at"])), h(l["explanation"]), loc, ev)

    def listing(self, db, eid):
        d = listing_details(db, eid, self.cfg["trusted"])
        if d is None:
            return None
        ev, L = d["event"], d["listing"]
        tv = lambda n: V.tag_value(ev, n) or ""  # noqa: E731
        out = ['<h1>%s</h1>' % h(L["title"])]
        # prominent state
        for w in d["withdrawals"]:
            out.append('<div class="alert bad" role="alert"><strong>Withdrawn by its author</strong> on %s. '
                       'Reason given: <span class="pre">%s</span></div>' % (h(when(w["created_at"])), h(w["explanation"] or "none")))
        if d["superseded_by"]:
            out.append('<div class="alert old" role="alert"><strong>Superseded by its author.</strong> Newer listing: %s</div>' % ", ".join(
                '<a href="/listing/%s">%s</a> (%s)' % (h(s["id"]), h(s["title"]), h(when(s["created_at"], True))) for s in d["superseded_by"]))
        if d["security_warnings"]:
            items = "".join('<li><span class="pre">%s</span> (signed by <a class="mono" href="/search?author=%s">%s</a>; method: %s; observed %s)</li>' % (
                h(w["explanation"] or "(no explanation given)"), h(w["author"]), h(short(w["author"])), h(w["method"]),
                h(when(w["observed_at"]))) for w in d["security_warnings"])
            out.append('<div class="alert bad" role="alert"><strong>Security warning claimed (%d).</strong> '
                       'These are claims by the signers listed, not verified findings. Read them before downloading.'
                       '<ul>%s</ul></div>' % (len(d["security_warnings"]), items))
        if ev["content"]:
            out.append('<p class="description pre">%s</p>' % h(ev["content"]))
        # facts table
        sup = d["supersedes"]
        sup_html = ""
        if sup:
            if sup["state"] == "same author":
                sup_html = '<tr><th scope="row">Supersedes</th><td><a href="/listing/%s">%s</a> (same author)</td></tr>' % (h(sup["id"]), h(sup.get("title")))
            elif sup["state"] == "not on this node":
                sup_html = '<tr><th scope="row">Supersedes</th><td><span class="mono">%s</span> (not on this node)</td></tr>' % h(sup["id"])
            else:
                sup_html = ('<tr><th scope="row">Claims to supersede</th><td><a href="/listing/%s">%s</a> by a different author: '
                            'ignored, only the original author can supersede a listing</td></tr>') % (h(sup["id"]), h(sup.get("title")))
        base_models = [t[1] for t in ev["tags"] if t[0] == "base_model" and len(t) > 1]
        manifest = [t for t in ev["tags"] if t[0] == "manifest" and len(t) >= 3]
        rows = [
            ("Publisher (claimed)", '<a href="/search?publisher=%s">%s</a>' % (h(urllib.parse.quote(L["publisher"], safe="")), h(L["publisher"]))),
            ("Source", ext_link(tv("r")) + ' <span class="muted">(upstream page claimed by the signer; not fetched by this node)</span>'),
            ("Revision", '<span class="mono">%s</span>' % h(tv("revision"))),
            ("License (claimed)", h(tv("license"))),
            ("License evidence", ext_link(tv("license_url"))),
            ("Format", h(tv("format"))),
            ("Quantization", h(tv("quantization") or "-")),
            ("Architecture", h(tv("architecture") or "-")),
            ("Parameters", h(tv("params") or "-")),
            ("Base model", h(", ".join(base_models)) if base_models else "-"),
            ("Size", '%s <span class="muted">(%s bytes)</span>' % (h(human_size(L["size"])), h(L["size"]))),
            ("Signed by", '<a class="mono" href="/search?author=%s">%s</a><br><span class="mono small">%s</span>' % (
                h(ev["pubkey"]), h(ev["pubkey"]), h(npub(ev["pubkey"])))),
            ("Listed", h(when(ev["created_at"]))),
            ("Event", '<span class="mono small">%s</span> (kind %d)' % (h(ev["id"]), ev["kind"])),
        ]
        if manifest:
            m = manifest[0]
            uri = ext_link(m[2]) if m[2].startswith("https://") else "<span>%s</span>" % h(m[2])
            rows.append(("External manifest", '%s<br>sha256 <span class="mono small">%s</span> (not fetched by this node)' % (uri, h(m[1]))))
        out.append('<table class="facts"><tbody>%s%s</tbody></table>' % (
            "".join('<tr><th scope="row">%s</th><td>%s</td></tr>' % (k, v) for k, v in rows), sup_html))
        # locators
        out.append('<h2>Get it</h2><p class="muted">Constructed from validated identifiers in the signed listing. '
                   'Nothing here has been downloaded or checked by this node. Model files can contain executable code or '
                   'exploit parsers; peer-to-peer downloads reveal your IP address to other peers.</p><ul class="locators">')
        for loc in d["locators"]:
            if loc.startswith("magnet:"):
                kinds = []
                if "urn:btih:" in loc:
                    kinds.append("BitTorrent v1")
                if "urn:btmh:" in loc:
                    kinds.append("BitTorrent v2")
                out.append('<li><strong>%s magnet</strong> <a href="%s">open</a><br><code class="copytext">%s</code>%s</li>' % (
                    " + ".join(kinds), h(loc), h(loc), copy_button(loc)))
            elif loc.startswith("ipfs://"):
                cid = loc[len("ipfs://"):]
                out.append('<li><strong>IPFS</strong> <a href="%s">%s</a><br>CID <code class="copytext">%s</code>%s</li>' % (
                    h(loc), h(loc), h(cid), copy_button(cid)))
            else:
                out.append('<li><strong>HTTPS download</strong> (mutable URL, not content-addressed) %s%s</li>' % (
                    ext_link(loc), copy_button(loc)))
        if not d["locators"]:
            out.append("<li>No usable locator.</li>")
        out.append("</ul>")
        # files
        out.append("<h2>Files</h2>")
        if d["files"]:
            out.append('<p class="muted">%s Roles and digests are claims; raw SHA-256 of each file.</p>' % (
                "The signer declares this list complete." if d["files_complete"] else
                "Partial or unconfirmed file list: not a complete package identity."))
            out.append('<div class="scroll"><table class="files"><thead><tr><th scope="col">Path</th><th scope="col" class="num">Size</th>'
                       '<th scope="col">SHA-256</th><th scope="col">Role</th></tr></thead><tbody>')
            for f in d["files"]:
                out.append('<tr><td class="mono">%s</td><td class="num" title="%s bytes">%s</td><td class="mono small">%s</td><td>%s</td></tr>' % (
                    h(f["path"]), h(f["size"]), h(human_size(V.canonical_int(f["size"])) if f["size"] != "0" else "0 B"),
                    h(f["sha256"] or "-"), h(f["role"] or "-")))
            out.append("</tbody></table></div>")
        else:
            out.append("<p>No file list in this listing.</p>")
        # claims
        out.append('<h2>Claims about this listing</h2><p class="muted">Signed labels by the keys shown. A label is a claim '
                   'by its signer, not a fact; this node shows them without endorsing them. There is no global safe badge.</p>')
        if d["labels"]:
            out.append('<div class="scroll"><table class="claims"><thead><tr><th scope="col">Claim</th><th scope="col">Result</th>'
                       '<th scope="col">Signed by</th><th scope="col">Method</th><th scope="col">Observed</th>'
                       '<th scope="col">Explanation</th></tr></thead><tbody>')
            out.extend(self.claim_row(l, ev["pubkey"]) for l in d["labels"])
            out.append("</tbody></table></div>")
        else:
            out.append("<p>No labels about this listing on this node.</p>")
        if d["superseded_by_other_authors"]:
            out.append("<p>Other authors published listings claiming to supersede this one; they are ignored: %s</p>" % ", ".join(
                '<a href="/listing/%s">%s</a>' % (h(s["id"]), h(s["title"])) for s in d["superseded_by_other_authors"]))
        # interchangeable vs related
        out.append('<h2>Interchangeable packages (claimed)</h2>')
        if d["equivalence"]:
            out.append("<ul>")
            for e in d["equivalence"]:
                l = e["label"]
                other = e["other"]
                name = ('<a href="/listing/%s">%s</a>' % (h(e["other_id"]), h(other["title"]))) if other else \
                    '<span class="mono">%s</span> (not on this node)' % h(e["other_id"])
                verdict = {"confirmed": "are interchangeable (complete package equivalence)",
                           "rejected": "are NOT interchangeable", "unknown": "may or may not be interchangeable"}.get(l["result"], "")
                trust = ("signer is a verifier trusted by this node's operator" if e["verifier_trusted_by_operator"]
                         else "signer is not on this node's trusted verifier list")
                out.append('<li>%s: <a class="mono" href="/search?author=%s">%s</a> claims this listing and %s %s. '
                           'Method: %s. Observed %s. <span class="muted">(%s)</span></li>' % (
                               "Verified by trusted signer" if e["verifier_trusted_by_operator"] and l["result"] == "confirmed" else "Claim",
                               h(l["author"]), h(short(l["author"])), name, h(verdict), h(l["method"]), h(when(l["observed_at"])), h(trust)))
            out.append("</ul>")
        else:
            out.append("<p>No package equivalence claims. Different listings are never treated as alternative downloads of "
                       "each other unless a signed package_equivalence label says so.</p>")
        out.append('<h2>Related packages</h2><p class="muted">Other listings that declare at least one identical weight-file '
                   'digest. Related is not interchangeable: they may differ in other files, format or configuration.</p>')
        if d["related"]:
            out.append("<ul>")
            for r in d["related"]:
                desc = ("matching declared package: both complete file lists are identical (claims, not verified bytes)"
                        if r["relation"] == "matching declared package" else
                        "related package: %d shared weight digest%s" % (r["shared_weight_digests"], "" if r["shared_weight_digests"] == 1 else "s"))
                out.append('<li><a href="/listing/%s">%s</a> by <span class="mono">%s</span>, %s, %s. %s</li>' % (
                    h(r["id"]), h(r["title"]), h(short(r["pubkey"])), h(r["format"]), h(human_size(r["size"])), h(desc)))
            out.append("</ul>")
        else:
            out.append("<p>None on this node.</p>")
        out.append('<h2>Signed event</h2><details><summary>Show the original event JSON</summary><pre class="raw">%s</pre></details>'
                   '<p><a href="/api/listing/%s">JSON for scripts</a></p>' % (
                       h(json.dumps(ev, indent=1, ensure_ascii=True)), h(ev["id"])))
        return self.page(L["title"], "".join(out))

    # snapshot
    def snapshot_files(self):
        d = self.cfg["snapshot_dir"]
        try:
            names = sorted(n for n in os.listdir(d) if SNAPSHOT_NAME.match(n))
        except OSError:
            return d, []
        return d, names

    def latest_snapshot(self):
        d, names = self.snapshot_files()
        for name in reversed([n for n in names if n.endswith(".manifest.json")]):
            path = os.path.join(d, name)
            try:
                st = os.lstat(path)
                if not os.path.isfile(path) or os.path.islink(path) or st.st_size > 1 << 20:
                    continue
                with open(path, encoding="utf-8") as fh:
                    m = V.parse_event_json(fh.read(), max_bytes=1 << 20)
            except (OSError, ValueError):
                continue
            data = (m.get("compressed") or {}).get("file") if isinstance(m.get("compressed"), dict) else None
            data = data or m.get("file")
            if not isinstance(data, str) or not SNAPSHOT_NAME.match(data) or data not in names:
                continue
            return {"manifest": name, "data": data, "data_size": os.path.getsize(os.path.join(d, data)),
                    "events": m.get("events"), "bytes": m.get("bytes"), "sha256": m.get("sha256"),
                    "created_at": m.get("created_at"), "format": m.get("format"),
                    "gzip": data.endswith(".gz")}
        return None

    def snapshot(self):
        s = self.latest_snapshot()
        if not s:
            body = ("<h1>Snapshot</h1><p>This node has not published a snapshot yet. The operator can create one with "
                    "<code>omi export --gzip</code>.</p>")
            return self.page("Snapshot", body)
        gz = s["gzip"]
        body = """<h1>Snapshot</h1>
<p>A snapshot is every signed event this node holds, as JSON lines, plus a manifest with the event count, the
uncompressed byte length and the SHA-256 of the uncompressed bytes. It contains metadata only: no model files,
no keys, no logs and no search index.</p>
<table class="facts"><tbody>
<tr><th scope="row">Created</th><td>{created}</td></tr>
<tr><th scope="row">Events</th><td>{events}</td></tr>
<tr><th scope="row">Data file</th><td><a href="/snapshot/files/{data}">{data}</a> ({size})</td></tr>
<tr><th scope="row">Manifest</th><td><a href="/snapshot/files/{manifest}">{manifest}</a></td></tr>
<tr><th scope="row">SHA-256 (uncompressed)</th><td><code class="copytext">{sha}</code>{copy}</td></tr>
<tr><th scope="row">Bytes (uncompressed)</th><td>{bytes}</td></tr>
</tbody></table>
<h2>Verify</h2>
<pre>{verify}</pre>
<p>The digest only shows that the file matches the manifest you downloaded with it. It does not prove where the
events came from or that the set is complete. Each event carries its own signature, which <code>omi import</code>
checks.</p>
<h2>Import into your own node</h2>
<pre>omi import {data} --manifest {manifest}</pre>
<p>Import runs every event through the same checks as any other submission (signature, OMI profile, your local
policy) and reports anything it rejected. Repeating an import is harmless.</p>
""".format(created=h(when(s["created_at"])), events=h(s["events"]), data=h(s["data"]), size=h(human_size(s["data_size"])),
           manifest=h(s["manifest"]), sha=h(s["sha256"]), copy=copy_button(str(s["sha256"])), bytes=h(s["bytes"]),
           verify=h(("gunzip -c %s | shasum -a 256" if gz else "shasum -a 256 %s") % s["data"] +
                    "\n# compare with \"sha256\" in %s (sha256sum works too)" % s["manifest"]))
        return self.page("Snapshot", body)

    # take part
    def relay_display(self):
        r = self.cfg["relay_url"]
        if r:
            return '<code class="copytext">%s</code>%s' % (h(r), copy_button(r))
        return "this operator has not published a relay address (set <code>relay_url</code>)"

    def agent_prompt(self):
        return AGENT_PROMPT.format(url=self.cfg["agent_url"] or DEFAULTS["agent_url"])

    def ways_to_run(self, heading="h2"):
        """The three easiest ways to run a node, easiest first. Shared by /run and /support."""
        c = self.cfg
        prompt = self.agent_prompt()
        hostinger = "https://www.hostinger.com/docker-hosting?compose_url=" + c["compose_url"] if c["compose_url"] else ""
        out = ["""<{h} id="agent">Easiest: ask your AI agent</{h}>
<p>If you use Claude Code, Codex or another agent that can work on a server, give it this prompt. It follows
the published deployment guide, asks before spending money, changing existing services or opening ports, and
checks the node at the end.</p>
<pre class="prompt"><code class="copytext">{prompt}</code></pre>{copy}
<p>Guide the agent follows: {guide}</p>""".format(h=heading, prompt=h(prompt), copy=copy_button(prompt),
                                                   guide=ext_link(c["agent_url"] or DEFAULTS["agent_url"]))]
        if hostinger:
            out.append("""<{h} id="hostinger">One click on a Hostinger VPS</{h}>
<p>{link} creates the node from the public Compose file. You still choose and pay for the VPS (Hostinger's
prices), and afterwards set your domain so the node gets HTTPS. Until then it answers on plain HTTP at the
server's address. This site has no arrangement with Hostinger.</p>""".format(
                h=heading, link='<a href="%s" rel="noopener noreferrer">Deploy on Hostinger</a>' % h(hostinger)))
        out.append("""<{h} id="docker">Two commands on any server with Docker</{h}>
<pre>curl -fsSLO {compose}
docker compose up -d</pre>
<p>Your node starts, copies the index from its first peer and serves this search page on port 80. For HTTPS on
your own domain, point the domain at the server and run <code>OMI_DOMAIN=your.domain docker compose up -d</code>.</p>""".format(
            h=heading, compose=h(c["compose_url"])))
        return "\n".join(out)

    def run(self):
        c = self.cfg
        peer = c["relay_url"] or "wss://peer.example.org"
        body = """<h1>Run your own node</h1>
<p>The index survives because many independent people keep copies of it. Running a node is the most useful
way to help: it keeps the index alive if this node disappears, and you decide what your node lists. A node
stores signed metadata only, never model files, and needs about 1 GB of memory and a few GB of disk.</p>
{ways}
<details><summary>Manual installation without Docker (Linux or macOS)</summary>
<pre>git clone {source}
sh openmodelindex/node/install.sh --link-dir ~/.local/bin
omi init --peer {peer}
omi start
omi sync</pre>
<p>Or start from a copy: download this node's <a href="/snapshot">index snapshot</a> and run
<code>omi import FILE --manifest MANIFEST</code>. Every event is checked again on import.</p>
</details>
<h2>Peers</h2>
<p>Any OMI node can be your peer, not just this one. This node's address is {relay}. You can add or remove
peers at any time with <code>omi peer add URL</code> and <code>omi peer remove URL</code>.</p>
{docs}""".format(ways=self.ways_to_run(), source=h(c["source_url"]), peer=h(peer), relay=self.relay_display(),
                 docs=('<p>Full documentation: %s</p>' % ext_link(c["docs_url"])) if c["docs_url"] else "")
        return self.page("Run your own node", body)

    def connect(self):
        r = self.cfg["relay_url"]
        body = """<h1>Connect to this node</h1>
<p>Relay address: {relay}</p>
<h2>From your own OMI node</h2>
<pre>omi peer add {peer}
omi sync</pre>
<p>Syncing is two-way and each side checks every event itself. Adding this node as a peer gives it no control
over your node.</p>
<h2>From other Nostr software</h2>
<p>This address is a standard Nostr relay (NIP-01, NIP-11, NIP-77). Listings use kind 2003 (NIP-35 torrents)
and the provisional kind 7864; labels use kind 1985 (NIP-32).</p>
<h2>Other ways to get the data</h2>
<ul><li><a href="/snapshot">Download this index</a> as one file.</li>
<li><a href="/api/search?q=">/api/search?q=...</a> and <code>/api/listing/&lt;event id&gt;</code> return JSON.</li>
<li>Release snapshots: {releases}</li></ul>""".format(relay=self.relay_display(), peer=h(r or "wss://this-node.example.org"),
                                                         releases=ext_link(self.cfg["releases_url"]) if self.cfg["releases_url"] else "none listed")
        return self.page("Connect to this node", body)

    def support(self):
        c = self.cfg
        donations = ""
        if c.get("donations"):
            items = []
            for d in c["donations"]:
                try:
                    qr = QR.svg(d["address"], label="QR code for the %s address on %s" % (d["asset"], d["network"]))
                except QR.QRError:
                    qr = ""
                items.append("""<li class="donation">
<h3>{asset} <span class="network">on {network}</span></h3>
<p class="network-warning">Network: <strong>{network}</strong>. Send only {asset} on the {network} network to this
address; anything sent on another network may be lost.</p>
<p><code class="copytext">{addr}</code>{copy}</p>
{qr}
</li>""".format(asset=h(d["asset"]), network=h(d["network"]), addr=h(d["address"]), copy=copy_button(d["address"]),
                qr=qr))
            donations = """<h2 id="donate">Donate to this node's operator</h2>
{text}
<p>These addresses are set by the operator of this node and go to them, not to Open Model Index as a whole or to
other nodes. Check an address through another channel you trust before sending anything: this page cannot
prove who controls it. Running a node, above, helps the network more than money.</p>
<ul class="donations">{items}</ul>""".format(text=("<p>%s</p>" % h(c["donate_text"])) if c["donate_text"] else "",
                                             items="".join(items))
        body = """<h1>Support the Network</h1>
<p class="lead">The best way to support Open Model Index is to <strong>run an independent node</strong>. Every
node keeps a full copy of the index and serves it to others, so the network survives even if this node, or any
other, disappears. It takes a few minutes and no special knowledge.</p>
{ways}
<p>More detail and manual installation: <a href="/run">Run your own node</a>.</p>
<h2 id="copy">Keep a copy of the index</h2>
<p>Even without a node, you can <a href="/snapshot">download this index</a> and keep it, or share it. Every record
inside is signed by its author and is checked again when anyone imports it.</p>
{donations}""".format(ways=self.ways_to_run(heading="h3"), donations=donations)
        return self.page("Support the Network", body)

    # about
    def nip11(self):
        now = time.monotonic()
        ts, info, err = self._nip11
        if now - ts < 60 and (info or err):
            return info, err
        host = self.cfg.get("relay_bind", "127.0.0.1")
        if host in ("0.0.0.0", "", "::"):
            host = "127.0.0.1"
        if ":" in host:
            host = "[%s]" % host
        try:
            port = int(self.cfg.get("relay_port", "7777"))
            req = urllib.request.Request("http://%s:%d/" % (host, port), headers={"Accept": "application/nostr+json"})
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(req, timeout=2) as resp:
                info = json.loads(resp.read(65536).decode("utf-8"))
            if not isinstance(info, dict):
                raise ValueError("not an object")
            err = None
        except Exception as e:
            info, err = None, "local relay not reachable (%s)" % type(e).__name__
        self._nip11 = (now, info, err)
        return info, err

    def peers(self):
        try:
            with open(os.path.join(self.cfg["home"], "peers.txt"), encoding="utf-8") as fh:
                return [l.strip() for l in fh if l.strip() and not l.lstrip().startswith("#")]
        except OSError:
            return []

    def about_data(self, db):
        info, err = self.nip11()
        peers = self.peers()
        d = {"name": self.cfg["name"], "title": self.cfg["title"], "software": "omi-web " + VERSION,
             "relay_url": self.cfg["relay_url"] or None, "counts": stats(db), "peers": len(peers),
             "nip11": info, "nip11_error": err}
        if self.cfg.bool("show_peers"):
            d["peer_urls"] = peers
        return d

    def about(self, db):
        d = self.about_data(db)
        st = d["counts"]
        info = d["nip11"] or {}
        relay = ('<code class="copytext">%s</code>%s' % (h(d["relay_url"]), copy_button(d["relay_url"]))) if d["relay_url"] else \
            "not published by this operator"
        nips = info.get("supported_nips")
        nip_rows = ""
        if d["nip11"]:
            nip_rows = "".join('<tr><th scope="row">%s</th><td>%s</td></tr>' % (k, h(v)) for k, v in (
                ("Relay name", info.get("name")), ("Relay description", info.get("description")),
                ("Supported NIPs", ", ".join(str(n) for n in nips) if isinstance(nips, list) else nips),
                ("Relay software", "%s %s" % (info.get("software", ""), info.get("version", "")))) if v)
        else:
            nip_rows = '<tr><th scope="row">Relay information</th><td>%s</td></tr>' % h(d["nip11_error"])
        peer_list = ""
        if "peer_urls" in d and d["peer_urls"]:
            peer_list = "<ul>%s</ul>" % "".join("<li><code>%s</code></li>" % h(u) for u in d["peer_urls"])
        docs = ('<p>Documentation: %s</p>' % ext_link(self.cfg["docs_url"])) if self.cfg["docs_url"] else ""
        body = """<h1>About this node</h1>
<p>This is an Open Model Index node: a Nostr relay (strfry) that stores signed listings and labels about openly
distributed AI models, plus this search page. It holds metadata only. It never downloads, seeds or hosts model
files, and it never fetches the links inside listings.</p>
<table class="facts"><tbody>
<tr><th scope="row">Node name</th><td>{name}</td></tr>
<tr><th scope="row">Public relay URL</th><td>{relay}</td></tr>
{nip_rows}
<tr><th scope="row">Listings</th><td>{listings} ({withdrawn} withdrawn, {superseded} superseded)</td></tr>
<tr><th scope="row">Labels</th><td>{labels}</td></tr>
<tr><th scope="row">Events not shown</th><td>{bad} (do not fit the OMI 0.2 profile or removed by the operator)</td></tr>
<tr><th scope="row">Peers</th><td>{peers}{peer_list}</td></tr>
<tr><th scope="row">Index refreshed</th><td>{refreshed}</td></tr>
<tr><th scope="row">Software</th><td>{software}</td></tr>
</tbody></table>
<h2>How to read this site</h2>
<ul>
<li>Every listing and label is a statement signed by a key. A signature shows who made the statement, not that it is true.</li>
<li>Withdrawals and supersessions count only when they come from the key that signed the original listing.</li>
<li>Related packages share at least one declared weight digest. Only a signed package equivalence label claims two packages are interchangeable, and this page says who signed it.</li>
<li>Labels from different signers can disagree. Nothing here is a global safety rating.</li>
</ul>
<h2>Run your own node</h2>
<p>Any node can sync with any other; none is privileged. See <a href="/run">Run your own node</a> and
<a href="/connect">Connect to this node</a>.</p>
{docs}
<p>Scripts can use <a href="/api/search?q=">/api/search?q=...</a> and <code>/api/listing/&lt;event id&gt;</code>, which return plain JSON.</p>
""".format(name=h(d["name"]), relay=relay, nip_rows=nip_rows, listings=st["listings"], withdrawn=st["withdrawn"],
           superseded=st["superseded"], labels=st["labels"], bad=st["not_indexed"], peers=d["peers"], peer_list=peer_list,
           refreshed=h(when(st["last_refresh"])), software=h(d["software"]),
           peer_example=h(d["relay_url"] or "wss://peer.example.org"), docs=docs)
        return self.page("About", body)


# ---------------------------------------------------------------- HTTP

CSP = ("default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; form-action 'self'; "
       "base-uri 'none'; frame-ancestors 'none'")


class App:
    def __init__(self, cfg, projection, web_dir=None):
        self.cfg = cfg
        self.projection = projection
        self.pages = Pages(cfg, projection)
        self.static = {}
        web_dir = web_dir or find_web_dir()
        for name, ctype in (("style.css", "text/css; charset=utf-8"), ("copy.js", "text/javascript; charset=utf-8")):
            data = b""
            if web_dir:
                try:
                    with open(os.path.join(web_dir, "static", name), "rb") as fh:
                        data = fh.read()
                except OSError:
                    pass
            self.static["/static/" + name] = (ctype, data)

    def db(self):
        return open_ro(self.cfg["search_db"], self.cfg.int("query_timeout", 1, 30))


def make_handler(app):
    page_size = app.cfg.int("page_size", 10, 100)

    class Handler(BaseHTTPRequestHandler):
        def version_string(self):
            return "omi-web"
        timeout = 15

        def log_message(self, fmt, *args):
            if not app.cfg.bool("access_log"):
                return
            who = ""
            if app.cfg.bool("log_clients"):
                who = self.client() + " "
            sys.stderr.write("omi-web: %s%s\n" % (who, clean(fmt % args)[:500]))

        def client(self):
            ip = self.client_address[0]
            if app.cfg.bool("trust_forwarded") and ip in ("127.0.0.1", "::1"):
                fwd = self.headers.get("X-Forwarded-For", "")
                if fwd:
                    return fwd.split(",")[-1].strip()[:64]
            return ip

        def send(self, status, body, ctype="text/html; charset=utf-8", extra=None):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
            self.send_header("Cache-Control", "no-cache" if not ctype.startswith(("text/css", "text/javascript")) else "max-age=3600")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def json(self, status, obj):
            text = json.dumps(obj, ensure_ascii=True, indent=1)
            # Inert even if a client ignores the content type.
            text = text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            self.send(status, text + "\n", "application/json")

        def error(self, status, msg, api=False):
            if api:
                return self.json(status, {"error": msg})
            body = app.pages.page("Error %d" % status, "<h1>%s</h1><p>%s</p>" % (h(self.responses.get(status, ("Error",))[0]), h(msg)))
            self.send(status, body)

        def do_HEAD(self):
            self.do_GET()

        def not_allowed(self):
            self.send_response(405)
            self.send_header("Allow", "GET, HEAD")
            self.send_header("Content-Length", "0")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()

        do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_CONNECT = not_allowed

        def do_GET(self):
            if len(self.path) > 2048:
                return self.error(414, "Request URL too long.")
            parts = urllib.parse.urlsplit(self.path)
            path = parts.path
            api = path.startswith("/api/")
            try:
                params = urllib.parse.parse_qs(parts.query, keep_blank_values=False, max_num_fields=40)
            except ValueError:
                return self.error(400, "Too many query parameters.", api)
            if path in app.static:
                ctype, data = app.static[path]
                return self.send(200, data, ctype) if data else self.error(404, "Not found.")
            if path == "/robots.txt":
                return self.send(200, "User-agent: *\nDisallow: /api/\nDisallow: /snapshot/files/\n", "text/plain; charset=utf-8")
            if path == "/favicon.ico":
                return self.send(404, b"", "text/plain")
            if path.startswith("/snapshot/files/"):
                return self.snapshot_file(path[len("/snapshot/files/"):])
            if path == "/snapshot":
                return self.send(200, app.pages.snapshot())
            try:
                db = app.db()
            except (FileNotFoundError, sqlite3.Error):
                return self.error(503, "The search index is not ready yet. Try again in a minute.", api)
            try:
                return self.route(db, path, params, api)
            except sqlite3.OperationalError as e:
                if "interrupt" in str(e):
                    return self.error(503, "The query took too long. Try a more specific search.", api)
                return self.error(503, "The search index is busy or being rebuilt. Try again shortly.", api)
            finally:
                db.close()

        def route(self, db, path, params, api):
            m = re.match(r"^/(api/)?listing/([0-9a-f]{64})$", path)
            if m:
                if m.group(1):
                    d = listing_details(db, m.group(2), app.cfg["trusted"])
                    if d is None:
                        return self.error(404, "No listing with that id on this node.", True)
                    d = dict(d)
                    d["notice"] = "All fields are signed claims by their authors, not verified facts."
                    return self.json(200, d)
                body = app.pages.listing(db, m.group(2))
                return self.send(200, body) if body else self.error(404, "No listing with that id on this node.")
            if path == "/":
                return self.send(200, app.pages.home(db))
            if path in ("/search", "/api/search"):
                s = Search.from_params(params, page_size)
                if api:
                    total, hidden, rows = s.run(db)
                    return self.json(200, {"query": s.q, "page": s.page, "page_size": s.page_size, "total": total,
                                           "hidden_withdrawn_or_superseded": hidden,
                                           "results": [dict(row_dict(r), locators=V.locators(load_event(db, r["id"]) or {}))
                                                       for r in rows]})
                return self.send(200, app.pages.search_page(db, s))
            if path == "/browse":
                return self.send(200, app.pages.browse(db, Search.from_params(params, page_size)))
            if path == "/about":
                return self.send(200, app.pages.about(db))
            if path == "/api/snapshot":
                snap = app.pages.latest_snapshot()
                if not snap:
                    return self.json(404, {"error": "this node has not published a snapshot yet"})
                return self.json(200, dict(snap, data_url="/snapshot/files/" + snap["data"],
                                           manifest_url="/snapshot/files/" + snap["manifest"]))
            if path == "/run":
                return self.send(200, app.pages.run())
            if path == "/connect":
                return self.send(200, app.pages.connect())
            if path == "/support":
                return self.send(200, app.pages.support())
            if path == "/api/about":
                return self.json(200, app.pages.about_data(db))
            return self.error(404, "Not found.", api)

        def snapshot_file(self, name):
            d, names = app.pages.snapshot_files()
            if not SNAPSHOT_NAME.match(name) or name not in names:
                return self.error(404, "Not found.")
            path = os.path.join(d, name)
            try:
                st = os.lstat(path)
            except OSError:
                return self.error(404, "Not found.")
            import stat as _stat
            if not _stat.S_ISREG(st.st_mode):
                return self.error(404, "Not found.")
            ctype = ("application/gzip" if name.endswith(".gz") else
                     "application/json" if name.endswith(".json") else "application/x-ndjson")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(st.st_size))
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % name)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            if self.command == "HEAD":
                return
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(path, flags)
            with os.fdopen(fd, "rb") as fh:
                remaining = st.st_size
                while remaining > 0:
                    chunk = fh.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, max_connections=64):
        if ":" in addr[0]:
            self.address_family = socket.AF_INET6
        self.slots = threading.BoundedSemaphore(max_connections)
        ThreadingHTTPServer.__init__(self, addr, handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            try:
                request.sendall(b"HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\nRetry-After: 5\r\n\r\n")
            except OSError:
                pass
            self.shutdown_request(request)
            return
        ThreadingHTTPServer.process_request(self, request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            ThreadingHTTPServer.process_request_thread(self, request, client_address)
        finally:
            self.slots.release()


def build(cfg, source=None, web_dir=None):
    """Create (server, projection) without starting threads. Used by main() and tests."""
    source = source or StrfrySource(cfg["home"], timeout=cfg.int("export_timeout", 30))
    proj = Projection(cfg["search_db"], source, deny_path(cfg["home"]),
                      refresh_seconds=cfg.int("refresh_seconds", 2, 86400),
                      reconcile_seconds=cfg.int("reconcile_seconds", 10, 7 * 86400))
    app = App(cfg, proj, web_dir)
    server = Server((cfg["bind"], cfg.int("port", 0, 65535)), make_handler(app), cfg.int("max_connections", 4, 1024))
    return server, proj


def main(argv=None):
    ap = argparse.ArgumentParser(prog="omi-web", description="Read-only search interface for an OMI node.")
    ap.add_argument("--home", default=os.environ.get("OMI_HOME") or os.path.join(os.path.expanduser("~"), ".omi"),
                    help="node directory (default $OMI_HOME or ~/.omi)")
    ap.add_argument("--bind", help="listen address (default 127.0.0.1)")
    ap.add_argument("--port", type=int, help="listen port (default 8077)")
    ap.add_argument("--brand", help="branding/config file with a [web] section (see node/web/brands/)")
    ap.add_argument("--search-db", help="projection file (default <home>/state/search.db)")
    ap.add_argument("--rebuild", action="store_true", help="delete and rebuild the projection, then exit")
    ap.add_argument("--version", action="version", version="omi-web " + VERSION)
    a = ap.parse_args(argv)
    if not os.path.exists(os.path.join(a.home, "strfry.conf")):
        sys.stderr.write("omi-web: no node at %s (strfry.conf missing); run `omi init` or pass --home\n" % a.home)
        return 1
    cfg = load_config(a.home, a.brand, {"bind": a.bind, "port": a.port, "search_db": a.search_db})
    if a.rebuild:
        proj = Projection(cfg["search_db"], StrfrySource(cfg["home"], timeout=cfg.int("export_timeout", 30)),
                          deny_path(cfg["home"]))
        proj._delete_files()
        print("omi-web: %s" % proj.refresh(force_full=True))
        return 0
    try:
        server, proj = build(cfg)
    except OSError as e:
        sys.stderr.write("omi-web: cannot listen on %s:%s: %s\n" % (cfg["bind"], cfg["port"], e))
        return 1
    t = threading.Thread(target=proj.run, name="projection", daemon=True)
    t.start()
    host, port = server.server_address[:2]
    sys.stderr.write("omi-web: serving %s on http://%s:%d/ (index %s)\n" % (
        cfg["home"], host if ":" not in host else "[%s]" % host, port, cfg["search_db"]))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        proj.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
