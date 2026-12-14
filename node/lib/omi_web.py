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
import base64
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

VERSION = "0.2.6"
LIB = os.path.dirname(os.path.realpath(__file__))

MECH_V1, MECH_V2, MECH_IPFS, MECH_HTTPS = 1, 2, 4, 8
# Index-only bits for the Get filter: an HTTPS download that is a .torrent file, and one that is not. MECH_HTTPS
# stays set for both, so the record-level "https" mechanism keeps its meaning.
MECH_TORRENT, MECH_DIRECT = 16, 32
MECHS = [("v1", MECH_V1, "Magnet (BitTorrent v1)"), ("v2", MECH_V2, "Magnet (BitTorrent v2)"),
         ("ipfs", MECH_IPFS, "IPFS"), ("https", MECH_HTTPS, "Direct")]
MECH_BY_KEY = {k: (bit, label) for k, bit, label in MECHS}
MECH_BY_KEY["magnet"] = (MECH_V1 | MECH_V2, "Magnet")  # filter shortcut: either BitTorrent version
# The Get filter below the search bar, in this order; labels come from TRANSPORT_LABELS.
GET_FILTERS = (("magnet", MECH_V1 | MECH_V2), ("ipfs", MECH_IPFS), ("torrent", MECH_TORRENT), ("https", MECH_DIRECT))
GET_BITS = dict(GET_FILTERS)
THEMES = {"plain", "pirate", "archive"}
MAX_QUERY = 256
MAX_PAGE = 200
SNAPSHOT_NAME = re.compile(r"^omi-snapshot-[0-9]{8}T[0-9]{6}Z(\.jsonl|\.jsonl\.gz|\.manifest\.json)$")

DEFAULTS = {
    "name": "omi-node",
    "title": "Open Model Index node",
    "wordmark": "",
    # {omi} becomes a link to docs_url named "Open Model Index". Without it, the page adds
    # "Powered by Open Model Index" after the tagline.
    "tagline": "Search open-weight AI models that may be freely redistributed, powered by {omi}.",
    "footer": "Metadata only. Every field is a signed claim by its author, not a verified fact. "
              "This node hosts no model files.",
    "theme": "plain",
    "relay_url": "",
    "docs_url": "https://openmodelindex.org/",
    "guide_url": "https://openmodelindex.org/run-a-node.html",
    "why_url": "https://openmodelindex.org/why-open-weights.html",
    "source_url": "https://github.com/openmodelindex/openmodelindex",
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
    # Public HTTPS gateways for IPFS downloads in an ordinary browser, space-separated URL templates with
    # {cid} and an optional {path}; "none" turns gateway links off. See docs/ipfs-gateways.md.
    "ipfs_gateways": "https://ipfs.orbitor.dev/ipfs/{cid}/{path} https://ipfs.filebase.io/ipfs/{cid}/{path}",
}
MAX_GATEWAYS = 5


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
    for k in ("docs_url", "guide_url", "why_url", "source_url", "releases_url"):
        if cfg[k] and V.check_https(cfg[k]):
            cfg[k] = DEFAULTS[k] if not V.check_https(DEFAULTS[k]) else ""
    cfg["donations"] = parse_donations(cfg) if cfg.bool("donate_enabled") else []
    cfg["search_db"] = cfg["search_db"] or os.path.join(cfg["home"], "state", "search.db")
    cfg["snapshot_dir"] = cfg["snapshot_dir"] or os.path.join(cfg["home"], "snapshots")
    cfg["trusted"] = set(k for k in cfg["trusted_verifiers"].split() if V.HEX64.match(k))
    # empty (for example an unset Compose variable) means the defaults; "none" turns gateway links off
    cfg["gateways"] = parse_gateways(cfg["ipfs_gateways"].strip() or DEFAULTS["ipfs_gateways"])
    return cfg


# ---------------------------------------------------------------- IPFS gateways

_GW_HOST = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_GW_CHARS = re.compile(r"^[A-Za-z0-9._~/{}-]+$")


def check_gateway_template(t):
    """Return None if t is an acceptable gateway URL template, else a reason. Accepted forms:
    https://HOST/PATH.../{cid}[/{path}] (path style) and https://{cid}.HOST/[{path}] (subdomain style).
    {cid} appears exactly once; {path}, if present, is last and follows "/" after {cid}. No query, fragment,
    port, credentials or other placeholders."""
    if not isinstance(t, str) or not t.startswith("https://") or len(t) > 300:
        return "must start with https:// (at most 300 characters)"
    if not _GW_CHARS.match(t[len("https://"):]):
        return "only letters, digits and . _ ~ / - are allowed besides {cid} and {path}"
    if t.count("{cid}") != 1 or t.count("{path}") > 1:
        return "needs exactly one {cid} and at most one {path}"
    if "{" in t.replace("{cid}", "").replace("{path}", "") or "}" in t.replace("{cid}", "").replace("{path}", ""):
        return "unknown placeholder (only {cid} and {path})"
    if "{path}" in t and not (t.endswith("/{path}") and t.index("{cid}") < t.index("{path}")):
        return "{path} must come last, after {cid} and a /"
    rest = t[len("https://"):]
    host, slash, path = rest.partition("/")
    if host.startswith("{cid}."):
        host = host[len("{cid}."):]
    elif "{cid}" in host:
        return "{cid} in the host name must be its first label ({cid}.example.org)"
    elif "{cid}" not in path.split("/"):
        return "{cid} must be a whole path segment (/ipfs/{cid})"
    if not _GW_HOST.match(host) or len(host) > 253:
        return "invalid host name"
    if path.startswith("/") or "//" in path or "/./" in "/" + path + "/" or "/../" in "/" + path + "/":
        return "empty, . or .. path segment"
    return None


def parse_gateways(value, warn=None):
    """ipfs_gateways: space-separated templates or 'none'. Invalid templates are dropped with a warning."""
    warn = warn or (lambda msg: print("omi-web: " + msg, file=sys.stderr))
    items = (value or "").split()
    if not items or [i.lower() for i in items] == ["none"]:
        return []
    out = []
    for t in items:
        why = check_gateway_template(t)
        if why:
            warn("IPFS gateway template %r ignored: %s" % (clean(t)[:100], why))
            continue
        host = t[len("https://"):].split("/", 1)[0]
        sub = host.startswith("{cid}.")
        name = host[len("{cid}."):] if sub else host
        if sub and name.startswith("ipfs."):
            name = name[len("ipfs."):]
        if t not in [g["template"] for g in out]:
            out.append({"template": t, "name": name, "subdomain": sub, "has_path": "{path}" in t})
    if len(out) > MAX_GATEWAYS:
        warn("only the first %d IPFS gateways are used" % MAX_GATEWAYS)
    return out[:MAX_GATEWAYS]


def encode_ipfs_path(path):
    """Percent-encode each segment of a declared file path, or None if the path is unsafe."""
    if V.check_file_path(path) is not None or len(path) > 1024:
        return None
    return "/".join(urllib.parse.quote(seg, safe="") for seg in path.split("/"))


def gateway_url(gw, cid, path=None):
    """HTTPS link to cid (and optionally a file path inside it) on one gateway, or None when the CID or path
    is not valid or the gateway cannot express it. Never fetched by the node."""
    try:
        V.parse_cid(cid)
    except ValueError:
        return None
    if gw["subdomain"] and len(cid) > 63:  # a DNS label holds at most 63 characters
        return None
    enc = ""
    if path is not None:
        if not gw["has_path"]:
            return None
        enc = encode_ipfs_path(path)
        if enc is None:
            return None
    url = gw["template"].replace("{cid}", cid).replace("{path}", enc)
    return url if V.check_https(url) is None else None


def ipfs_files(ev, cid):
    """(is_folder, files) for an IPFS locator of a listing. The CID is treated as a folder only when it is a
    dag-pb (UnixFS) CID and the listing declares more than one file; files are (path, size, role) with the
    largest weights file first. A raw-codec CID is always a single file."""
    try:
        codec = V.parse_cid(cid)[0]
    except ValueError:
        return False, []
    files = []
    for t in ev.get("tags", []):
        if t[0] == "file" and len(t) >= 3 and V.check_file_path(t[1]) is None:
            files.append((t[1], V.canonical_int(t[2]) or 0, t[4] if len(t) > 4 else ""))
    if codec != 0x70 or len(files) < 2:
        return False, files
    files.sort(key=lambda f: (f[2] != "weights", -f[1], f[0]))
    return True, files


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


# ---------------------------------------------------------------- model grouping (derived, display only)
#
# Search, recent and browse show one row per model. A model group is derived here from tags inside each
# signed listing; nothing is republished and /listing/<id> stays record-level. The rule:
#   1. A listing whose `r` is a repository URL on a host in UPSTREAM_HOSTS (for example
#      https://huggingface.co/<owner>/<name>[/tree/<rev>]) belongs to the group of that repository, compared
#      with the host's case rule: <prefix>/<owner>/<name>. Any other https `r` URL with a path groups with
#      every listing whose `r` normalises to the same host and path (u/<sha256>): host lowercased, query,
#      fragment, trailing slashes and ".git" removed, path case kept; the host name is shown as is.
#      The claimed `publisher` text does not decide the group (two archives may name the same repository's
#      publisher differently); different repositories are different groups, so different publishers and
#      different sizes stay apart.
#   2. If the listing's own identifiers contradict each other (an `imported_from` hf: id naming another
#      repository, or full 40-hex revisions in `r`, `revision` or `imported_from` that differ), the identity
#      is ambiguous and the listing is its own group.
#   3. Lineage: a quantized/converted package joins the group of its base model only when the signed listing
#      has exactly one `base_model` tag naming a repository on the same upstream host by the same owner, the package
#      carries a `quantization` tag or a quantized format (gguf, gptq, ...), and its repository name is the
#      base name plus format suffixes only (Name-GGUF -> Name). Anything else keeps its own group
#      and the base_model claim is shown as "derived from (claimed)".
#   4. Every other listing (no usable `r` URL) is its own group: id/<event id>.
# Titles are never compared. Inside a group, packages are interchangeable only when their complete declared
# file lists (path, size, sha256) are identical, or a confirmed package_equivalence label by a verifier the
# operator trusts links them. Shared weight digests alone never make packages interchangeable.

_REPO_NAME = r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}"
_REV = r"[A-Za-z0-9._-]{1,200}"
# Repository hosts with a known owner/name path. One entry per host: the gid prefix, the host, the path pattern
# (owner, name, optional revision), the short reference scheme used in `base_model`/`imported_from` (scheme:
# owner/name[@rev]), first path segments that are not owners, whether owner and name compare case-insensitively,
# and the name shown in "on <name>". Any other host falls back to the generic rule in model_identity.
UPSTREAM_HOSTS = [
    {"prefix": "hf", "host": "huggingface.co", "name": "Hugging Face", "ref": "hf", "fold_case": True,
     "path": re.compile(r"^/(%s)/(%s)(?:/(?:tree|resolve|blob)/(%s)(?:/[^?#]*)?)?/?$" % (_REPO_NAME, _REPO_NAME, _REV)),
     "reserved": {"datasets", "spaces", "api", "docs", "blog", "models", "organizations", "settings", "collections",
                  "papers", "tasks", "learn", "join", "login", "pricing", "new", "search", "posts", "chat"}},
]
UPSTREAM_BY_PREFIX = {u["prefix"]: u for u in UPSTREAM_HOSTS}
_REF = re.compile(r"^([a-z][a-z0-9]{0,15}):(%s)/(%s)(?:@(%s))?$" % (_REPO_NAME, _REPO_NAME, _REV))
QUANT_FORMATS = {"gguf", "ggml", "gptq", "awq", "exl2", "mlx", "onnx"}
VARIANT_TOKENS = QUANT_FORMATS | {"fp8", "fp16", "bf16", "int4", "int8", "4bit", "8bit", "bnb", "w4a16", "w8a8",
                                  "quantized"}
GID = re.compile(r"^((%s)/[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}|(id|u)/[0-9a-f]{64})$"
                 % "|".join(re.escape(u["prefix"]) for u in UPSTREAM_HOSTS))


def display_title(title):
    """The signed title as shown. One rule for every listing: no source-specific rewriting."""
    return title or ""


def b(value):
    """A signed (or visitor-typed) value as page text, isolated from the surrounding text direction so right-to-left
    text cannot reorder the words around it."""
    return "<bdi>%s</bdi>" % h(value)


def license_text(value):
    """NOASSERTION (SPDX for "no license found") and an empty value are shown as unknown."""
    v = (value or "").strip()
    return "unknown" if not v or v.upper() == "NOASSERTION" else v


def clip(value, n=60):
    """A raw signed value shortened for display (with "..."); callers show the full value in a title attribute.
    Used for every value from a listing that may be unfamiliar or arbitrarily long."""
    v = clean(value or "")
    return v if len(v) <= n else v[:n - 1] + "\u2026"


def parse_upstream_url(url):
    """(host entry, owner, name, rev) for a repository URL on a host in UPSTREAM_HOSTS, else None."""
    if not isinstance(url, str):
        return None
    for u in UPSTREAM_HOSTS:
        base = "https://" + u["host"]
        if url.startswith(base + "/"):
            m = u["path"].match(url[len(base):])
            if m and m.group(1).lower() not in u["reserved"]:
                return u, m.group(1), m.group(2), m.group(3) or ""
    return None


def parse_ref(ref):
    """(host entry, owner, name, rev) from scheme:owner/name[@rev] or a repository URL, else None."""
    if not isinstance(ref, str):
        return None
    m = _REF.match(ref)
    if m:
        for u in UPSTREAM_HOSTS:
            if u["ref"] == m.group(1) and m.group(2).lower() not in u["reserved"]:
                return u, m.group(2), m.group(3), m.group(4) or ""
        return None
    return parse_upstream_url(ref)


def repo_key(u, owner, name):
    """Group id of a repository on a table host, with that host's case rule."""
    k = "%s/%s/%s" % (u["prefix"], owner, name)
    return k.lower() if u["fold_case"] else k


def same_repo(u, a, b):
    return (a.lower() == b.lower()) if u["fold_case"] else (a == b)


def normalise_upstream(url):
    """(host, path) of a generic https `r` URL: host lowercased; query, fragment, trailing slashes and ".git"
    removed; path case kept. None without a path, or for URLs the validator would not accept."""
    if not isinstance(url, str) or V.check_https(url) is not None:
        return None
    try:
        sp = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    if sp.scheme != "https" or not sp.hostname or sp.username or sp.password:
        return None
    path = sp.path.rstrip("/")
    while path.endswith(".git"):
        path = path[:-4].rstrip("/")
    if not path.strip("/"):
        return None
    host = sp.hostname.lower() + ((":%d" % sp.port) if sp.port else "")
    return host, path


def _tags(ev, name):
    return [t for t in ev.get("tags", []) if isinstance(t, list) and t and t[0] == name]


def _revs_conflict(a, b):
    return bool(a and b and V.HEX40.match(a) and V.HEX40.match(b) and a != b)


def model_identity(ev):
    """Derived model group of one listing: key (gid), display name, owner, canonical id, host name, variant flag."""
    tv = lambda n: V.tag_value(ev, n) or ""  # noqa: E731
    single = {"key": "id/" + ev["id"], "name": display_title(tv("title")), "owner": tv("publisher"),
              "canonical": "", "host": "", "variant": False}
    r = tv("r")
    repo = parse_upstream_url(r)
    if not repo:
        if any(r.startswith("https://%s/" % u["host"]) for u in UPSTREAM_HOSTS):
            return single  # a known host, but not a repository path: no group
        norm = normalise_upstream(r)
        if not norm:
            return single
        host, path = norm
        return {"key": "u/" + hashlib.sha256((host + path).encode("utf-8")).hexdigest(),
                "name": path.rsplit("/", 1)[-1], "owner": tv("publisher"), "canonical": host + path,
                "host": host, "variant": False}
    u, owner, name, rrev = repo
    rev = tv("revision")
    if _revs_conflict(rrev, rev):
        return single
    for t in _tags(ev, "imported_from"):
        up = t[2].split("#", 1)[0] if len(t) > 2 and isinstance(t[2], str) else ""
        if up.startswith(u["ref"] + ":"):
            x = parse_ref(up)
            if not x or x[0] is not u or not (same_repo(u, x[1], owner) and same_repo(u, x[2], name)) or \
                    _revs_conflict(x[3], rev or rrev):
                return single
    out = {"key": repo_key(u, owner, name), "name": name, "owner": owner,
           "canonical": "%s/%s" % (owner, name), "host": u["name"], "variant": False}
    bases = _tags(ev, "base_model")
    if len(bases) == 1 and len(bases[0]) > 1:
        b = parse_ref(bases[0][1])
        if b and b[0] is u and not (same_repo(u, b[1], owner) and same_repo(u, b[2], name)):
            rest = name.lower()[len(b[2]) + 1:] if name.lower().startswith(b[2].lower() + "-") else ""
            quantized = bool(tv("quantization")) or tv("format").lower() in QUANT_FORMATS
            if (same_repo(u, b[1], owner) and quantized and rest
                    and all(tok in VARIANT_TOKENS for tok in rest.split("-"))):
                out.update(key=repo_key(u, b[1], b[2]), name=b[2], canonical="%s/%s" % (b[1], b[2]), variant=True)
    return out


def provenance(ev):
    """Archive attribution from the imported_from tag: a mirror or distribution source, not the publisher."""
    for t in _tags(ev, "imported_from"):
        if len(t) > 2 and isinstance(t[1], str) and isinstance(t[2], str):
            url = t[3] if len(t) > 3 and isinstance(t[3], str) and V.check_https(t[3]) is None else ""
            return {"archive": t[1], "label": clip(t[1], 40), "upstream": t[2], "url": url}
    return {"archive": "", "label": "", "upstream": "", "url": ""}


def lookup_keys(ev):
    """Exact-match search keys: every declared file and manifest sha256, and IPFS CIDs."""
    out = set()
    for t in ev.get("tags", []):
        if t[0] == "file" and len(t) > 3 and V.HEX64.match(t[3]):
            out.add(t[3])
        elif t[0] == "manifest" and len(t) > 1 and V.HEX64.match(t[1]):
            out.add(t[1])
        elif t[0] == "i" and len(t) > 1 and t[1].startswith("ipfs:"):
            try:
                V.parse_cid(t[1][5:])
                out.add("ipfs:" + t[1][5:])
            except ValueError:
                pass
    return out


def parse_locator_query(q):
    """Normalise a pasted locator to (column, value): magnet links, ipfs:// URIs and bare CIDs."""
    s = q.strip()
    if s.lower().startswith("magnet:?"):
        try:
            xts = urllib.parse.parse_qs(s[8:]).get("xt", [])
        except ValueError:
            xts = []
        for xt in xts:
            low = xt.lower()
            if low.startswith("urn:btih:"):
                v = xt[9:]
                if V.HEX40.match(v.lower()):
                    return "x", v.lower()
                if re.match(r"^[A-Za-z2-7]{32}$", v):
                    return "x", base64.b32decode(v.upper()).hex()
        for xt in xts:
            if xt.lower().startswith("urn:btmh:") and V.BTMH.match(xt[9:].lower()):
                return "btmh", xt[9:].lower()
        return None
    for prefix in ("ipfs://", "ipfs:"):
        if s.startswith(prefix):
            s = s[len(prefix):].split("/", 1)[0]
            break
    try:
        if s.startswith("Qm"):
            s = V.cidv0_to_v1(s)
        V.parse_cid(s)
        return "lookup", "ipfs:" + s
    except ValueError:
        return None


# ---------------------------------------------------------------- projection

SCHEMA_VERSION = "4"
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, kind INTEGER, created_at INTEGER, valid INTEGER,
    reason TEXT, json TEXT);
CREATE TABLE IF NOT EXISTS listings(n INTEGER PRIMARY KEY, id TEXT UNIQUE, kind INTEGER, pubkey TEXT,
    created_at INTEGER, title TEXT, publisher TEXT, description TEXT, format TEXT, license TEXT,
    quantization TEXT, architecture TEXT, revision TEXT, size INTEGER, mech INTEGER, x TEXT, btmh TEXT,
    withdrawn INTEGER DEFAULT 0, superseded INTEGER DEFAULT 0, warnings INTEGER DEFAULT 0,
    gkey TEXT, gname TEXT, gowner TEXT, variant INTEGER DEFAULT 0, archive TEXT, upstream TEXT, gcanon TEXT,
    ghost TEXT, published INTEGER, gpub INTEGER);
CREATE INDEX IF NOT EXISTS listings_gkey ON listings(gkey);
CREATE INDEX IF NOT EXISTS listings_gpub ON listings(gpub);
CREATE TABLE IF NOT EXISTS lookup(listing_id TEXT, k TEXT, PRIMARY KEY(listing_id, k));
CREATE INDEX IF NOT EXISTS lookup_k ON lookup(k);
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

# The model's publication date: the earliest known published date among the group's visible listings (all of
# them when none is visible), so a later copy, mirror or rediscovery of an old model never makes it new. NULL is
# unknown. Ingest and signing times are never used.
GPUB_SQL = """
UPDATE listings SET gpub = (SELECT CASE WHEN SUM(l2.withdrawn = 0 AND l2.superseded = 0) > 0
      THEN MIN(CASE WHEN l2.withdrawn = 0 AND l2.superseded = 0 THEN l2.published END) ELSE MIN(l2.published) END
  FROM listings l2 WHERE l2.gkey = listings.gkey)
"""
# Chronological order of model groups (columns of the grouped query): known dates newest first, then unknown,
# then by name. The same rule everywhere: home page, browse, the Get filter and the "Newest" sort.
NEWEST_GROUPS = "MIN(p) IS NULL, MIN(p) DESC, MIN(t) COLLATE NOCASE, g"
NEWEST_LISTINGS = "l.gpub IS NULL, l.gpub DESC, l.published IS NULL, l.published DESC, l.title COLLATE NOCASE, l.id"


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
            db.execute("DELETE FROM lookup WHERE listing_id=?", (eid,))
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
                if len(t) > 1 and V.check_https(t[1]) is None:
                    mech |= MECH_TORRENT if locator_transport(t[1]) == "torrent" else MECH_DIRECT
        ident = model_identity(ev)
        src = provenance(ev)
        other = " ".join([tv("format"), tv("license"), tv("quantization"), tv("architecture"), tv("revision")] +
                         [t[1] for t in ev["tags"] if len(t) > 1 and t[0] in ("base_model", "file")] +
                         [t[1] for t in ev["tags"] if len(t) > 1 and t[0] == "t" and t[1] != V.PROFILE_MARKER] +
                         [ident["name"], ident["owner"], ident["canonical"], src["upstream"], src["label"]])
        cur = self.db.execute(
            "INSERT INTO listings(id, kind, pubkey, created_at, title, publisher, description, format, license,"
            " quantization, architecture, revision, size, mech, x, btmh, gkey, gname, gowner, variant, archive, upstream,"
            " gcanon, ghost, published) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ev["id"], ev["kind"], ev["pubkey"], ev["created_at"], tv("title"), tv("publisher"), ev.get("content", ""),
             tv("format"), tv("license"), tv("quantization"), tv("architecture"), tv("revision"),
             V.canonical_int(tv("size")) or 0, mech, x, btmh, ident["key"], ident["name"], ident["owner"],
             1 if ident["variant"] else 0, src["archive"], src["upstream"], ident["canonical"], ident["host"],
             V.published_at(ev)))
        self.db.execute("INSERT INTO fts(rowid, title, publisher, description, other) VALUES(?,?,?,?,?)",
                        (cur.lastrowid, tv("title"), tv("publisher"), ev.get("content", ""), other))
        for d in V.weight_digests(ev):
            self.db.execute("INSERT OR IGNORE INTO digests VALUES(?,?)", (ev["id"], d))
        for k in lookup_keys(ev):
            self.db.execute("INSERT OR IGNORE INTO lookup VALUES(?,?)", (ev["id"], k))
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
        self.db.execute(GPUB_SQL)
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
                 show_all=False, sort="", page=1, page_size=50, get=""):
        self.q = (q or "").strip()[:MAX_QUERY]
        self.fmt = (fmt or "")[:256]
        self.license = (license or "")[:256]
        self.quant = (quant or "")[:256]
        self.mechs = [m for m in mechs if m in MECH_BY_KEY]
        self.get = get if get in GET_BITS else ""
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
                   show_all=one("show") == "all", sort=one("sort"), page=page, page_size=page_size, get=one("get"))

    def params(self, **over):
        d = {"q": self.q, "format": self.fmt, "license": self.license, "quantization": self.quant,
             "author": self.author, "publisher": self.publisher, "show": "all" if self.show_all else "",
             "get": self.get, "sort": self.sort, "page": str(self.page)}
        d.update(over)
        items = [(k, v) for k, v in d.items() if v and not (k == "page" and v == "1")]
        items += [("mech", m) for m in self.mechs]
        return urllib.parse.urlencode(items)

    def _clauses(self, grouped=False):
        """(joins, where, args, rank) for the filters. grouped=True adds the model-level lookups
        (every file hash, manifest hash, CID, pasted magnet link); the record-level API keeps its old matching."""
        joins, where, args, rank = "", [], [], None
        q = self.q
        hexq = q.lower()
        for prefix in ("sha256:", "urn:btih:", "urn:btmh:", "btmh:"):
            if hexq.startswith(prefix):
                hexq = hexq[len(prefix):]
        loc = parse_locator_query(q) if grouped and q else None
        if V.HEX64.match(hexq):
            extra = " OR l.id IN (SELECT listing_id FROM lookup WHERE k = ?)" if grouped else ""
            where.append("(l.id = ? OR l.pubkey = ? OR l.id IN (SELECT listing_id FROM digests WHERE digest = ?)%s)" % extra)
            args += [hexq, hexq, hexq] + ([hexq] if grouped else [])
        elif V.HEX40.match(hexq):
            where.append("l.x = ?")
            args.append(hexq)
        elif V.BTMH.match(hexq):
            where.append("l.btmh = ?")
            args.append(hexq)
        elif loc:
            if loc[0] == "lookup":
                where.append("l.id IN (SELECT listing_id FROM lookup WHERE k = ?)")
            else:
                where.append("l.%s = ?" % loc[0])
            args.append(loc[1])
        elif q:
            expr = fts_query(q)
            if expr:
                joins = " JOIN fts ON fts.rowid = l.n"
                where.append("fts MATCH ?")
                args.append(expr)
                rank = "bm25(fts, 10.0, 5.0, 1.0, 1.0)"
        for col, val in (("format", self.fmt), ("license", self.license), ("quantization", self.quant),
                         ("pubkey", self.author)):
            if val:
                where.append("l.%s = ?" % col)
                args.append(val)
        if self.publisher:
            if grouped:
                where.append("(l.publisher = ? OR l.gowner = ?)")
                args += [self.publisher, self.publisher]
            else:
                where.append("l.publisher = ?")
                args.append(self.publisher)
        if self.mechs:
            mask = 0
            for m in self.mechs:
                mask |= MECH_BY_KEY[m][0]
            where.append("(l.mech & ?) != 0")
            args.append(mask)
        if self.get:
            where.append("(l.mech & ?) != 0")
            args.append(GET_BITS[self.get])
        return joins, where, args, rank

    def run_models(self, db):
        """Model-level search: groups are formed first (gkey is derived per listing at index time), a group
        matches when any of its listings matches, and counting, sorting and paging are done on groups.
        Returns (total groups, groups hidden because only withdrawn/superseded listings match, [gkey])."""
        joins, where, args, rank = self._clauses(grouped=True)
        visible = list(where)
        if not self.show_all:
            visible.append("l.withdrawn = 0 AND l.superseded = 0")
        cond = (" WHERE " + " AND ".join(visible)) if visible else ""
        base = "FROM listings l" + joins + cond
        total = db.execute("SELECT COUNT(DISTINCT l.gkey) " + base, args).fetchone()[0]
        hidden = 0
        if not self.show_all:
            allc = (" WHERE " + " AND ".join(where)) if where else ""
            hidden = db.execute("SELECT COUNT(DISTINCT l.gkey) FROM listings l" + joins + allc, args).fetchone()[0] - total
        sort = self.sort or ("relevance" if rank else "recent")
        order = {"relevance": "MIN(r), " + NEWEST_GROUPS, "recent": NEWEST_GROUPS, "size": "MAX(s) DESC, g",
                 "title": "MIN(t) COLLATE NOCASE, g"}[sort if (sort != "relevance" or rank) else "recent"]
        # LIMIT -1 keeps SQLite from flattening the subquery, so bm25() stays in a plain FTS query.
        inner = "SELECT l.gkey AS g, l.gpub AS p, l.size AS s, l.gname AS t, %s AS r %s LIMIT -1" % (rank or "0", base)
        rows = db.execute("SELECT g FROM (" + inner + ") GROUP BY g ORDER BY " + order + " LIMIT ? OFFSET ?",
                          args + [self.page_size, (self.page - 1) * self.page_size]).fetchall()
        return total, hidden, [r[0] for r in rows]

    def run(self, db):
        """Record-level search (the /api/search contract): one row per listing."""
        joins, where, args, rank = self._clauses()
        order = NEWEST_LISTINGS
        if rank and self.sort in ("", "relevance"):
            order = rank + ", " + NEWEST_LISTINGS
        if self.sort == "recent":
            order = NEWEST_LISTINGS
        elif self.sort == "size":
            order = "l.size DESC, l.id"
        elif self.sort == "title":
            order = "l.title COLLATE NOCASE, l.id"
        return self._finish(db, joins, where, args, order)

    def _finish(self, db, joins, where, args, order):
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
                           "quantization", "architecture", "revision", "size", "published")}
    d["mechanisms"] = [k for k, bit, _ in MECHS if r["mech"] & bit]
    d["withdrawn"] = bool(r["withdrawn"])
    d["superseded"] = bool(r["superseded"])
    d["security_warning_claims"] = r["warnings"]
    return d


def facets(db, col, limit=60):
    """Facet values with the number of models (groups) that have a visible listing with that value, so the
    count next to a filter equals the number of results it gives."""
    if col == "publisher":
        # A model is listed under its canonical owner and under each publisher name claimed in its listings.
        return db.execute("SELECT v, COUNT(DISTINCT g) AS c FROM (SELECT gowner AS v, gkey AS g FROM listings"
                          " WHERE withdrawn = 0 AND superseded = 0 UNION SELECT publisher, gkey FROM listings"
                          " WHERE withdrawn = 0 AND superseded = 0) WHERE v != '' GROUP BY v ORDER BY c DESC, v LIMIT ?",
                          (limit,)).fetchall()
    return db.execute("SELECT %s AS v, COUNT(DISTINCT gkey) AS c FROM listings WHERE %s != '' AND withdrawn = 0"
                      " AND superseded = 0 GROUP BY %s ORDER BY c DESC, v LIMIT ?" % (col, col, col), (limit,)).fetchall()


def facet_text(col, value):
    """A facet value as shown. Facets filter on the declared tag, so a "mixed" format tag (several formats in one
    package) stays one facet, named in plain words."""
    if col == "license":
        return license_text(value)
    if col == "format" and (value or "").lower() == "mixed":
        return "mixed formats"
    return value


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


TRANSPORT_ORDER = ("magnet", "torrent", "ipfs", "https")
# One label per transport, used everywhere. A magnet link is never called a torrent; "Torrent file" is only an
# HTTPS URL of an actual .torrent file.
TRANSPORT_LABELS = {"magnet": "Magnet", "torrent": "Torrent file", "ipfs": "IPFS", "https": "Direct"}
# Section of the model page for each method; result rows link here when a choice is needed.
METHOD_ANCHOR = {"magnet": "get-magnet", "torrent": "get-torrent", "ipfs": "get-ipfs", "https": "get-direct"}


def locator_transport(loc):
    if loc.startswith("magnet:"):
        return "magnet"
    if loc.startswith("ipfs://"):
        return "ipfs"
    if urllib.parse.urlsplit(loc).path.lower().endswith(".torrent"):
        return "torrent"
    return "https"


MAX_GROUP_MEMBERS = 200


def model_group(db, gkey, trusted=frozenset()):
    """A derived model group as plain data: packages (clusters of listings with identical complete declared
    file lists, or linked by a trusted confirmed package_equivalence label), download options per transport,
    warnings, provenance and the hidden (withdrawn or superseded) listings. None if the group is empty."""
    rows = db.execute("SELECT * FROM listings WHERE gkey=? ORDER BY created_at DESC, id LIMIT ?",
                      (gkey, MAX_GROUP_MEMBERS)).fetchall()
    members = []
    for r in rows:
        ev = load_event(db, r["id"])
        if ev is None:
            continue
        members.append({"row": r, "event": ev, "hidden": bool(r["withdrawn"] or r["superseded"]),
                        "locators": V.locators(ev), "files": V.file_tuples(ev), "source": provenance(ev),
                        "warnings": [], "equivalence": []})
    if not members:
        return None
    total_members = db.execute("SELECT COUNT(*) FROM listings WHERE gkey=?", (gkey,)).fetchone()[0]
    visible = [m for m in members if not m["hidden"]]
    hidden = [m for m in members if m["hidden"]]
    index = {m["row"]["id"]: i for i, m in enumerate(visible)}
    by_id = {m["row"]["id"]: m for m in members}
    # labels about the members
    if by_id:
        marks = ",".join("?" * len(by_id))
        for r in db.execute("SELECT lt.target_id AS target, lb.* FROM label_targets lt JOIN labels lb ON lb.id = lt.label_id"
                            " WHERE lt.target_id IN (%s) AND lb.claim IN ('security_warning', 'package_equivalence')"
                            " ORDER BY lb.created_at DESC, lb.id" % marks, list(by_id)):
            m = by_id[r["target"]]
            if r["claim"] == "security_warning" and r["result"] == "confirmed":
                m["warnings"].append(label_dict(r))
            elif r["claim"] == "package_equivalence":
                targets = [t[0] for t in db.execute("SELECT target_id FROM label_targets WHERE label_id=?", (r["id"],))]
                m["equivalence"].append(dict(label_dict(r, targets), trusted=r["pubkey"] in trusted))
    # clusters of interchangeable listings (union-find over visible members)
    parent = list(range(len(visible)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    by_files = {}
    for i, m in enumerate(visible):
        if m["files"]:
            # identical file lists merge only within one signer; across signers only a trusted label merges
            by_files.setdefault((m["row"]["pubkey"], m["files"]), []).append(i)
    for idxs in by_files.values():
        for i in idxs[1:]:
            parent[find(i)] = find(idxs[0])
    for i, m in enumerate(visible):
        for e in m["equivalence"]:
            if e["result"] == "confirmed" and e["trusted"]:
                others = [index[t] for t in e["targets"] if t in index and t != m["row"]["id"]]
                for j in others:
                    if find(i) != find(j):
                        parent[find(j)] = find(i)
    clusters = {}
    for i in range(len(visible)):
        clusters.setdefault(find(i), []).append(visible[i])
    packages = []
    for root, ms in clusters.items():
        locs = []
        for m in ms:
            for loc in m["locators"]:
                if loc not in [x[0] for x in locs]:
                    locs.append((loc, m))
        same_files = ms[0]["files"] is not None and all(m["files"] == ms[0]["files"] and
                                                         m["row"]["pubkey"] == ms[0]["row"]["pubkey"] for m in ms)
        packages.append({"members": ms, "locators": locs, "basis": None if len(ms) == 1 else
                         "identical complete declared file lists" if same_files else
                         "package equivalence label by a verifier this operator trusts"})
    for p in packages:
        known = [m["row"]["published"] for m in p["members"] if m["row"]["published"] is not None]
        p["published"] = min(known) if known else None
    # Newest publication first, unknown dates last; then the newest statement, then the id (stable).
    packages.sort(key=lambda p: (p["published"] is None, -(p["published"] or 0),
                                 -max(m["row"]["created_at"] for m in p["members"]), p["members"][0]["row"]["id"]))
    for n, p in enumerate(packages, 1):
        p["n"] = n
    get = {k: [] for k in TRANSPORT_ORDER}
    for p in packages:
        for loc, m in p["locators"]:
            get[locator_transport(loc)].append((loc, m, p))
    shown = visible or hidden
    first = next((m for m in members if not m["row"]["variant"]), members[0])["row"]
    distinct = lambda col: sorted(set(m["row"][col] for m in shown if m["row"][col]), key=str.lower)  # noqa: E731
    sizes = [m["row"]["size"] for m in shown if m["row"]["size"]]
    lineage = []
    for m in members:
        if m["row"]["variant"]:
            for t in _tags(m["event"], "base_model"):
                lineage.append({"listing": m["row"]["id"], "base": t[1], "joined": True})
        else:
            own = gkey
            for t in _tags(m["event"], "base_model"):
                b = parse_ref(t[1]) if len(t) > 1 else None
                bkey = repo_key(b[0], b[1], b[2]) if b else None
                if bkey != own and len(t) > 1:
                    on_node = bool(bkey) and db.execute("SELECT 1 FROM listings WHERE gkey=? LIMIT 1", (bkey,)).fetchone()
                    lineage.append({"listing": m["row"]["id"], "base": t[1], "joined": False,
                                    "base_group": bkey if on_node else None})
    sources = []
    for m in shown:
        s = m["source"]
        if s["label"] and (s["label"], s["url"]) not in [(x["label"], x["url"]) for x in sources]:
            sources.append(s)
    sources.sort(key=lambda x: (x["label"].lower(), x["url"]))
    return {"id": gkey, "name": first["gname"] or first["title"], "owner": first["gowner"],
            "canonical": first["gcanon"] or "", "upstream_host": first["ghost"] or "",
            "publishers_claimed": distinct("publisher"), "formats": distinct("format"),
            "weight_formats": sorted(set(f for m in shown for f in listing_formats(m["row"]["format"],
                                                                                   listing_files(m["event"]))), key=str.lower),
            "quantizations": distinct("quantization"), "licenses": distinct("license"),
            "size_min": min(sizes) if sizes else 0, "size_max": max(sizes) if sizes else 0,
            "created_at": max(m["row"]["created_at"] for m in shown),
            "published": rows[0]["gpub"],
            "published_basis": published_basis(members, rows[0]["gpub"]),
            "signers": sorted(set(m["row"]["pubkey"] for m in shown)),
            "warnings": sum(len(m["warnings"]) for m in shown),
            # warnings signed by someone other than the listing's author (routine self-declared cautions excluded)
            "warnings_other": sum(1 for m in shown for w in m["warnings"] if w["author"] != m["row"]["pubkey"]),
            "withdrawn": not visible and any(m["row"]["withdrawn"] for m in hidden),
            "superseded": not visible and any(m["row"]["superseded"] for m in hidden),
            "packages": packages, "hidden": hidden, "get": get, "sources": sources, "lineage": lineage,
            "listing_count": total_members, "truncated": total_members > len(rows)}


def published_basis(members, ts):
    """Where the model's date comes from: the basis text of the listings that state that date (claims, shown as
    text), or ""."""
    if ts is None:
        return ""
    return ", ".join(sorted(set(V.published_basis(m["event"]) for m in members
                                if m["row"]["published"] == ts and V.published_basis(m["event"]))))[:200]


# Weight formats derived from a declared file list, for listings whose format tag is "mixed" or missing. One generic
# rule for every listing: the format of a weights file is its file extension (lowercase, clipped), with the few
# alternative spellings below folded together. Files that are clearly not weights are ignored.
FORMAT_ALIASES = {"pth": "pt", "hdf5": "h5", "safetensor": "safetensors"}
NON_WEIGHT_EXT = {"md", "txt", "json", "yaml", "yml", "toml", "ini", "cfg", "py", "ipynb", "sh", "jinja", "j2", "html",
                  "htm", "csv", "tsv", "png", "jpg", "jpeg", "gif", "svg", "webp", "pdf", "tiktoken", "lock", "sum",
                  "gitattributes", "gitignore", "license", "rst", "xml", "spm", "vocab", "sig", "asc", "sha256", "log"}
NON_WEIGHT_STEMS = ("readme", "license", "licence", "notice", "copying", "tokenizer", "vocab", "merges", "config",
                    "special_tokens", "added_tokens", "generation_config", "preprocessor", "chat_template", "spiece",
                    "sentencepiece")
EN_DASH = "\u2013"  # shown for an unknown value; never an em dash


def file_format(path):
    """The weight format of one declared file from its extension, or None for a file that is not weights."""
    base = clean(path).rsplit("/", 1)[-1].lower()
    stem, dot, ext = base.lstrip(".").rpartition(".")
    if not dot or not stem or not ext or ext in NON_WEIGHT_EXT or base.lstrip(".").startswith(NON_WEIGHT_STEMS):
        return None
    return clip(FORMAT_ALIASES.get(ext, ext), 16)


def weight_formats(files):
    """Formats of the declared weights files: files with role "weights", or every file when the listing declares no
    roles, by file_format(). Largest total size first. [] when nothing can be derived."""
    roles = any(f[2] for f in files)
    totals = {}
    for path, size, role in files:
        if roles and role != "weights":
            continue
        fmt = file_format(path)
        if fmt:
            totals[fmt] = totals.get(fmt, 0) + (size or 0)
    return sorted(totals, key=lambda k: (-totals[k], k))


def listing_formats(fmt, files):
    """Formats of one listing: its format tag, or the formats derived from its file list when the tag is "mixed" or
    missing."""
    fmt = (fmt or "").strip()
    if fmt and fmt.lower() != "mixed":
        return [fmt]
    return weight_formats(files)


def format_text(formats, limit=4):
    """Formats as one short text, "gguf, safetensors"; an en dash when none are known."""
    out = list(dict.fromkeys(formats))
    if not out:
        return EN_DASH
    return ", ".join(out[:limit]) + (", ..." if len(out) > limit else "")


def format_name(fmt, files=()):
    """Display name of one listing's format (see listing_formats)."""
    return format_text(listing_formats(fmt, files))


def format_list(formats):
    """Formats for a model: already derived values, joined; an en dash when none."""
    return format_text([f for f in formats if f.lower() != "mixed"])


def package_label(m):
    r = m["row"]
    bits = [clip(format_name(r["format"], listing_files(m["event"])), 24)]
    if r["quantization"]:
        bits[0] += " " + clip(r["quantization"], 24)
    bits.append(human_size(r["size"]))
    return ", ".join(bits)


def main_file(ev):
    """Name of the largest declared weights file (or largest file), from the signed file list."""
    best = None
    for t in ev.get("tags", []):
        if t[0] == "file" and len(t) >= 3:
            n = V.canonical_int(t[2]) or 0
            key = (len(t) > 4 and t[4] == "weights", n)
            if best is None or key > best[0]:
                best = (key, t[1].rsplit("/", 1)[-1])
    return best[1] if best else ""


FOLD = 10           # lists longer than this show the first FOLD items and fold the rest
FILE_LIST_MAX = 50  # per-file gateway links listed under "More ways"; the listing page has every file
LARGE_FILE = 5 * 1024 ** 3  # public gateways often fail above 5 GiB (no range requests, timeouts)
_QUANT = re.compile(r"^(?:I?Q[0-9]+(?:_[A-Z0-9]+)*|TQ[0-9]_[0-9]|BF16|F16|F32|MXFP4(?:_[A-Z0-9]+)*)$", re.I)


def content_keys(loc):
    """Content addresses of a validated locator: BitTorrent infohashes (v1, v2) or the IPFS CID. Two locators
    with a common content address point to the same content. HTTPS URLs have none."""
    if loc.startswith("magnet:?"):
        out = set()
        for part in loc[len("magnet:?"):].split("&"):
            if part.startswith("xt=urn:btih:"):
                out.add("btih:" + part[12:].lower())
            elif part.startswith("xt=urn:btmh:"):
                out.add("btmh:" + part[12:].lower())
        return out
    if loc.startswith("ipfs://"):
        return {"ipfs:" + loc[len("ipfs://"):]}
    return set()


def magnet_named(loc, title):
    """A magnet link with a display name (dn) for the BitTorrent app, added at render time only when the signed
    link has none. The hashes and every other parameter stay as they are; no trackers are added."""
    if not loc.startswith("magnet:?") or any(p.startswith("dn=") for p in loc[8:].split("&")) or not title:
        return loc
    return loc + "&dn=" + urllib.parse.quote(clean(title)[:200], safe="")


def gguf_quants(paths):
    """Quantization names found in .gguf file names (for example Q4_K_M), from the signed file list only."""
    out = set()
    for path in paths:
        base = path.rsplit("/", 1)[-1]
        if not base.lower().endswith(".gguf") or base.lower().startswith("mmproj"):
            continue
        stem = re.sub(r"-\d{5}-of-\d{5}$", "", base[:-5])
        tok = re.split(r"[-.]", stem)[-1]
        if _QUANT.match(tok):
            out.add(tok.upper())
        elif "/" in path and _QUANT.match(path.split("/")[-2]):
            out.add(path.split("/")[-2].upper())
    return sorted(out)


def listing_files(ev):
    """(path, size, role) of every valid declared file."""
    return [(t[1], V.canonical_int(t[2]) or 0, t[4] if len(t) > 4 else "") for t in ev.get("tags", [])
            if t[0] == "file" and len(t) >= 3 and V.check_file_path(t[1]) is None]


def describe(m):
    """Short description of a listing's contents, taken only from its signed tags: format, quantization (tag or
    .gguf file names), file count and main file."""
    r, ev = m["row"], m["event"]
    files = listing_files(ev)
    quants = gguf_quants(f[0] for f in files)
    bits = [clip(format_name(r["format"], files), 24)]
    if len(quants) > 1:
        shown = ", ".join(quants[:8]) + (", ..." if len(quants) > 8 else "")
        bits.append("%s%d quantizations (%s)" % ("all " if V.tag_value(ev, "files_complete") == "true" else "",
                                                  len(quants), shown))
    elif len(quants) == 1:
        bits.append("%s only" % quants[0])
    elif r["quantization"]:
        bits.append(clip(r["quantization"], 24))
    if len(files) > 1:
        bits.append("%d files" % len(files))
    if files and not quants:
        bits.append("main file %s" % clip(main_file(ev), 48))
    return " \u00b7 ".join(bits)


_EDGE = " \t,.:;!?()[]{}<>|\"'`"


def distinguishing_words(texts, limit=60):
    """For sibling texts, the first run of words in each that not every sibling shares (case-insensitive)."""
    words = [[w.strip(_EDGE) for w in clean(t).split()] for t in texts]
    words = [[w for w in ws if w] for ws in words]
    if not all(words):
        return None
    common = set.intersection(*[set(w.lower() for w in ws) for ws in words])
    out = []
    for ws in words:
        run, seen = [], set()
        for w in ws:
            if w.lower() in common:
                if run:
                    break
                continue
            if w.lower() not in seen:
                run.append(w)
                seen.add(w.lower())
        out.append(clip(" ".join(run), limit))
    return out


def content_address(loc):
    """The complete content address of a locator as one comparable value: every BitTorrent xt (v1 and v2) of a magnet
    link, or the CID with its path. Locators are the same content only when these are EQUAL; overlap is not enough,
    because a signer could pair someone else's v1 hash with a v2 hash of its own. None for HTTPS URLs."""
    keys = content_keys(loc)
    return frozenset(keys) if keys else None


def canonical_locator(address):
    """Rebuild a link from a content address alone (no signer-supplied parameters): the magnet link with its xt
    values in a fixed order, or the ipfs:// URI."""
    keys = sorted(address)
    if keys[0].startswith("ipfs:"):
        return "ipfs://" + keys[0][5:]
    return "magnet:?" + "&".join("xt=urn:%s:%s" % (k[:4], k[5:]) for k in
                                 [k for k in keys if k.startswith("btih:")] + [k for k in keys if k.startswith("btmh:")])


WEIGHT_EXT = (".safetensors", ".gguf", ".bin", ".pt", ".pth", ".onnx", ".h5", ".nemo", ".ckpt", ".ggml")


def weights_count(files):
    """Declared weights files: role "weights", or weight-like extensions when the listing declares no roles."""
    if any(f[2] for f in files):
        return sum(1 for f in files if f[2] == "weights")
    return sum(1 for f in files if f[0].lower().endswith(WEIGHT_EXT))


def content_group_count(packages):
    """Number of packages after joining those whose locators have an identical content address."""
    parent = list(range(len(packages)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    seen = {}
    for i, p in enumerate(packages):
        for loc, _ in p["locators"]:
            a = content_address(loc)
            if a is None:
                continue
            if a in seen:
                parent[find(i)] = find(seen[a])
            else:
                seen[a] = i
    return len(set(find(i) for i in range(len(packages))))


# Files a model does not need to run: documentation and licence texts, by declared role or by name. Everything else
# (weights, config, tokenizer, mmproj, unknown files) counts as needed, so a one-click link never leaves one out.
DOC_ROLES = {"model-card", "license", "licence", "docs", "documentation"}
DOC_STEMS = ("readme", "license", "licence", "notice", "copying", "changelog", "citation", "usage_policy", "use_policy")
DOC_EXT = {"md", "rst", "pdf", "html", "htm", "png", "jpg", "jpeg", "gif", "svg", "webp", "gitattributes", "gitignore"}


def doc_file(f):
    """True for a declared (path, size, role) file that only documents the package (see DOC_ROLES)."""
    role = (f[2] or "").lower()
    if role:
        return role in DOC_ROLES
    base = clean(f[0]).rsplit("/", 1)[-1].lower().lstrip(".")
    return base.startswith(DOC_STEMS) or base.rpartition(".")[2] in DOC_EXT and "." in base


def needed_files(files):
    """The declared files needed to run the package: every file except documentation and licence texts."""
    return [f for f in files if not doc_file(f)]


def host_of(url):
    return urllib.parse.urlsplit(url).hostname or ""


def row_options(g, kind, gateways):
    """Download options of one method for a result row, as plain data, by one rule for every model. The options
    are the method's choices (Pages.choices: merged only on an equal complete content address, so signers stay
    separate). Each option has a name (Pages.purpose_names, else its signed description), the size of what its
    link downloads, its signers, every security warning or signer's note about its listings, and its links:
      magnet: the canonical magnet link (content address only, no signer-supplied trackers) with a display name;
      IPFS: one HTTPS link per configured gateway: to the file itself when the package declares one file needed
            to run it (needed_files: everything but documentation and licence texts), else to the whole folder as
            one .tar file, with the main file only as a second choice ("alt"); then the native ipfs:// link for
            an IPFS app; with no gateways only the native link;
      torrent file and direct: the validated HTTPS URL.
    "direct" is the link a row may open at once: only when the method has exactly one option, with no warning or
    note from any signer, the group not truncated (a flood of listings could hide a signer), for IPFS a package
    with one needed file whose listings all declare the same file list, not a very large IPFS gateway download (over 5 GiB, where browser downloads often fail;
    marked "very large" in the menu, where the IPFS app link stays), and carried by every
    signer of the model (so a second signer can never put its own content behind a plain row link: when signers
    differ, the menu names them). Otherwise None and the row shows a menu."""
    cs = Pages.choices(g, kind)
    if not cs:
        return None
    listings = [c["members"][0]["row"]["id"] for c in cs]
    names = Pages.purpose_names(cs) if len(set(listings)) == len(cs) else None
    opts = []
    for i, c in enumerate(cs):
        ms = c["members"]
        title = display_title(ms[0]["row"]["title"])
        if names:
            name = names[i]
        else:
            name = clip(describe(ms[0]), 60)
            if listings.count(listings[i]) > 1:  # several links of one listing
                name += ", link %d" % listings[:i + 1].count(listings[i])
        sizes = [mm["row"]["size"] for mm in ms if mm["row"]["size"]]
        size = max(sizes) if sizes else 0
        warnings = [{"author": w["author"], "listing_signer": mm["row"]["pubkey"],
                     "third_party": w["author"] != mm["row"]["pubkey"],
                     "text": clip(w["explanation"] or "(no explanation given)", 300)}
                    for mm in ms for w in mm["warnings"]]
        links, what, alts, single = [], "", [], True
        if kind == "ipfs":
            cid = c["loc"][len("ipfs://"):]
            # Each listing's own declared file list, never one signer's list standing in for another's.
            lists = {}
            for mm in ms:
                fl = ipfs_files(mm["event"], cid)
                lists.setdefault((fl[0], tuple(fl[1])), []).append(mm["row"]["pubkey"])
            agree = len(lists) == 1
            views = [(folder, list(files), sorted(set(keys))) for (folder, files), keys in lists.items()]
            any_folder = any(v[0] for v in views)
            path, tar, what = None, False, "the package"
            if agree:
                folder, files, _ = views[0]
                need = needed_files(files)
                single = len(need) <= 1
            else:  # signers declare different files under one CID: no direct link, the whole CID, each list shown
                single, folder, files, need = False, any_folder, [], []
            totals = [sum(f[1] for f in v[1]) for v in views]
            if agree and folder and single:  # one needed file in the folder (the rest is documentation): that file
                f = need[0] if need else files[0]
                path, size, what = f[0], f[1], f[0]
            elif folder:  # several needed files (or disagreeing lists): the whole folder as one .tar first
                tar, what = True, "whole package as .tar"
                size = max(totals + [size])
                for v_folder, v_files, keys in views:  # then each declared main file on its own, by its signers
                    if not v_folder:
                        continue
                    main = v_files[0]
                    alt_links = [{"href": u, "text": gw["name"], "gateway": gw["name"], "tar": False}
                                 for gw in gateways for u in [gateway_url(gw, cid, main[0])] if u]
                    if alt_links:
                        alts.append({"what": main[0], "size": main[1], "links": alt_links,
                                     "signers": keys if not agree else []})
            elif agree and len(files) == 1:
                size, what = files[0][1], files[0][0]
            else:
                size = max(totals + [size])
            for gw in gateways:
                url = gateway_url(gw, cid, path)
                if url and tar:
                    url += "?format=tar"
                    url = url if V.check_https(url) is None else None
                if url:
                    links.append({"href": url, "text": gw["name"], "gateway": gw["name"], "tar": tar})
            links.append({"href": c["loc"], "text": "IPFS app (if installed)", "gateway": None, "tar": False})
        elif kind == "magnet":
            links.append({"href": magnet_named(c["loc"], title), "text": "Magnet"})
        else:
            links.append({"href": c["loc"], "text": "Torrent file" if kind == "torrent" else "Download"})
        # very large matters only for a download in the browser (an IPFS gateway link); BitTorrent copes
        large = size > LARGE_FILE and any(lk.get("gateway") for lk in links)
        opts.append({"name": name, "size": size, "large": large, "signers": c["signers"], "single": single,
                     "warnings": warnings, "links": links, "what": what, "alts": alts})
    one = opts[0]
    plain = (len(opts) == 1 and not one["warnings"] and not one["large"] and one["single"] and
             set(one["signers"]) >= set(g["signers"]) and not g["truncated"])
    direct = one["links"][0] if plain else None
    return {"kind": kind, "options": opts, "direct": direct,
            "signers": sorted(set(k for o in opts for k in o["signers"]))}


def model_json(g):
    """JSON form of model_group(): no hidden listing locators."""
    def member(m):
        return dict(row_dict(m["row"]), source=m["source"], files_complete=m["files"] is not None,
                    security_warnings=m["warnings"], package_equivalence_claims=m["equivalence"])
    return {"id": g["id"], "name": g["name"], "publisher": g["owner"], "upstream_repository": g["canonical"] or None,
            "published": g["published"], "published_basis": g["published_basis"] or None,
            "publishers_claimed": g["publishers_claimed"], "formats": g["formats"], "quantizations": g["quantizations"],
            "licenses": g["licenses"], "listing_count": g["listing_count"], "sources": g["sources"],
            "lineage": g["lineage"], "security_warning_claims": g["warnings"],
            "packages": [{"package": p["n"], "published": p["published"], "interchangeable_listings": len(p["members"]) > 1,
                          "interchangeable_basis": p["basis"], "listings": [member(m) for m in p["members"]],
                          "locators": [loc for loc, _ in p["locators"]]} for p in g["packages"]],
            "withdrawn_or_superseded_listings": [dict(row_dict(m["row"]), source=m["source"]) for m in g["hidden"]],
            "notice": "Derived grouping of signed listings by this node; not a signed statement. "
                      "Packages are interchangeable only on identical complete declared file lists or a trusted "
                      "equivalence label; nothing here is verified bytes."}


def stats(db):
    out = {}
    for kind, n in db.execute("SELECT kind, COUNT(*) FROM events WHERE valid=1 GROUP BY kind"):
        out["kind_%d" % kind] = n
    out["listings"] = out.get("kind_2003", 0) + out.get("kind_7864", 0)
    out["labels"] = out.get("kind_1985", 0)
    out["not_indexed"] = db.execute("SELECT COUNT(*) FROM events WHERE valid=0").fetchone()[0]
    out["models"] = db.execute("SELECT COUNT(DISTINCT gkey) FROM listings WHERE withdrawn=0 AND superseded=0").fetchone()[0]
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


def size_text(n):
    """A size for link text: "2.5 GB", with " \u00b7 very large" above 5 GiB."""
    return human_size(n) + (" \u00b7 very large" if n and n > LARGE_FILE else "")


def size_range(lo, hi):
    """Compact size or size range: "2.5 GB", "2.5-15.8 GB", "639.2 MB-1.8 GB"."""
    a, b = human_size(lo), human_size(hi)
    if a == b:
        return b
    ua, ub = a.rsplit(" ", 1), b.rsplit(" ", 1)
    if len(ua) == 2 and len(ub) == 2 and ua[1] == ub[1]:
        return "%s\u2013%s" % (ua[0], b)
    return "%s\u2013%s" % (a, b)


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


def copy_button(value, name=""):
    """Copy button (shown by copy.js). name: distinct accessible name when several are on one page."""
    return ' <button type="button" class="copy" data-copy="%s"%s hidden>Copy</button>' % (
        h(value), (' aria-label="%s"' % h(name)) if name else "")


# ---------------------------------------------------------------- pages

class Pages:
    def __init__(self, cfg, projection=None):
        self.cfg = cfg
        self.projection = projection
        self._nip11 = (0, None, None)

    # layout
    def page(self, title, body, q="", current=None, below=""):
        c = self.cfg
        notice = ""
        p = self.projection
        if p is not None and not p.ready.is_set():
            notice = '<p class="notice" role="status">The search index is being built. Results may be incomplete.</p>'
        elif p is not None and p.last_error:
            notice = '<p class="notice" role="status">The search index could not be refreshed recently; results may be out of date.</p>'
        links = ['<a href="/help/download">How to download a model</a>', '<a href="/snapshot">Download the index</a>', '<a href="/connect">Connect</a>',
                 '<a href="%s" rel="noopener noreferrer">Source code</a>' % h(c["source_url"] or DEFAULTS["source_url"])]
        if c.get("donations"):
            links.append('<a href="/support">Support this node</a>')
        links.append("Node: %s" % h(c["name"]))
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
<div class="masthead"><a class="brand" href="/">{brand}</a> <span class="tagline">{tagline}</span></div>
<div class="bar">
<form class="searchbar" role="search" action="/search" method="get">
<label for="q" class="visually-hidden">Search models</label>
<input id="q" name="q" type="search" maxlength="{maxq}" value="{q}" placeholder="Search models, hashes or magnet links">
<button type="submit">Search</button>
</form>
<nav aria-label="Main">{nav}</nav>
</div>{below}
</header>
<main id="main">
{notice}{body}
</main>
<footer>
<p>{footer}</p>
<p class="footlinks">{links}</p>
</footer>
<script src="/static/copy.js"></script>
</body>
</html>
""".format(title=h(title), site=h(c["title"]), theme=h(c["theme"]), tagline=self.tagline(), maxq=MAX_QUERY,
           brand=('<img class="wordmark" src="/static/piraitebay-wordmark.svg" alt="%s" width="925" height="223">' % h(c["title"]))
           if c.get("wordmark") == "piraitebay" and c["theme"] == "pirate" else h(c["title"]),
           q=h(q), notice=notice, body=body, below=below, footer=self.with_omi(c["footer"]), nav=self.nav(current),
           links=" · ".join(links))

    NAV = (("/browse", "Browse"), ("/about", "About"), ("/run", "Run a node"))

    def nav(self, current):
        return " ".join('<a href="%s"%s>%s</a>' % (href, ' aria-current="page"' if href == current else "", label)
                        for href, label in self.NAV)

    def omi_link(self):
        url = self.cfg["docs_url"]
        if url:
            return '<a href="%s" rel="noopener noreferrer">Open Model Index</a>' % h(url)
        return "Open Model Index"

    def with_omi(self, value):
        """Escape an operator text and turn its first {omi} into the Open Model Index link."""
        return h(value).replace("{omi}", self.omi_link(), 1).replace("{omi}", "Open Model Index")

    def tagline(self):
        """The operator's tagline, always followed by a visible link to Open Model Index."""
        text = h(self.cfg["tagline"])
        if "{omi}" in text:
            return self.with_omi(self.cfg["tagline"])
        sep = " " if not text or text[-1] in ".!?" else ". "
        return (text + sep if text else "") + "Powered by %s." % self.omi_link()

    # small building blocks
    def state_words(self, r):
        out = []
        if r["withdrawn"]:
            out.append("withdrawn")
        if r["superseded"]:
            out.append("replaced")
        return out

    def get_link(self, loc, label=None, extra_title="", sr="", name=""):
        """One download link built from a validated locator (V.locators). sr: extra words for screen readers.
        name: display name added to a magnet link without one (dn), so the BitTorrent app shows what it is."""
        kind = locator_transport(loc)
        label = label or TRANSPORT_LABELS[kind]
        text = h(label) + ('<span class="visually-hidden"> %s</span>' % h(sr) if sr else "")
        if kind == "magnet":
            kinds = " + ".join(k for k, p in (("BitTorrent v1", "urn:btih:"), ("BitTorrent v2", "urn:btmh:")) if p in loc)
            return '<a class="get" href="%s" title="%s magnet link: opens your BitTorrent app%s">%s</a>' % (
                h(magnet_named(loc, name)), h(kinds), h(extra_title), text)
        if kind == "ipfs":
            return '<a class="get" href="%s" title="Needs an IPFS app or a browser with IPFS support%s">%s</a>' % (
                h(loc), h(extra_title), text)
        return '<a class="get" href="%s" rel="nofollow noopener noreferrer" title="%s%s">%s</a>' % (
            h(loc), "Download a .torrent file, then open it in your BitTorrent app" if kind == "torrent" else
            "Direct HTTPS download from the website named in the listing", h(extra_title), text)

    def gateway_links(self, cid, path, what, tar=False):
        """Links to cid (or a file in it, or the whole folder as a tar file) on every configured gateway that can
        express it. Never fetched by this node."""
        out = []
        for gw in self.cfg["gateways"]:
            url = gateway_url(gw, cid, path)
            if url and tar:
                url = url + "?format=tar"
                url = url if V.check_https(url) is None else None
            if url:
                out.append('<a class="get gw" href="%s" rel="nofollow noopener noreferrer" title="Download over HTTPS from '
                           '%s, a public IPFS gateway run by a third party, not by this node">'
                           '<span class="visually-hidden">%s via </span>%s</a>' % (h(url), h(gw["name"]), h(what), h(gw["name"])))
        return " ".join(out)

    def ipfs_block(self, loc, ev, which="", size=0):
        """IPFS download options for one validated ipfs:// locator. Visible: the whole package as one .tar file and the
        main file only (for a folder with a declared file list), or the CID itself, each with its size and a short
        "very large" tag over 5 GiB. Folded under "More ways": every file, the folder's file list, the native ipfs://
        link and the CID. which: words that tell this choice apart for screen readers. size: declared package size,
        used when the CID is a single file. Returns (html, sizes of the visible links, number of weights files)."""
        cid = loc[len("ipfs://"):]
        folder, files = ipfs_files(ev, cid)
        suffix = (", " + which) if which else ""
        visible, more, sizes = [], [], []

        def line(label, nbytes, links):
            big = nbytes > LARGE_FILE
            sizes.append(nbytes)
            return '<p class="gwline"><span class="gwwhat">%s, %s%s:</span> <span class="gwbtns">%s</span></p>' % (
                label, h(human_size(nbytes) if nbytes else "size not declared"),
                ' <span class="bigtag">very large</span>' if big else "", links)

        def big(nbytes):
            return " (very large)" if nbytes > LARGE_FILE else ""
        if self.cfg["gateways"]:
            if folder:
                main = files[0]
                total = sum(f[1] for f in files)
                tar = self.gateway_links(cid, None, "whole package as .tar%s%s" % (suffix, big(total)), tar=True)
                if tar:
                    visible.append(line("Whole package, .tar", total, tar))
                links = self.gateway_links(cid, main[0], "main file %s%s%s" % (main[0], suffix, big(main[1])))
                if links:
                    visible.append(line("Main file only", main[1], links))
                items = []
                for f in files[:FILE_LIST_MAX]:
                    fl = self.gateway_links(cid, f[0], f[0] + suffix + big(f[1]))
                    if fl:
                        items.append('<li><span class="mono">%s</span> <span class="muted">%s%s</span> %s</li>' % (
                            b(f[0]), h(human_size(f[1]) if f[1] else "0 B"), ", very large" if f[1] > LARGE_FILE else "", fl))
                if items:
                    rest = len(files) - FILE_LIST_MAX
                    more.append('<p class="small">Each file on its own:</p><ul class="plain gwfiles">%s</ul>%s' % (
                        "".join(items), ('<p class="small muted">%d more files: every file is listed on the listing page.</p>'
                                         % rest) if rest > 0 else ""))
                folder_links = self.gateway_links(cid, None, "the folder's file list" + suffix)
                if folder_links:
                    more.append('<p class="gwline small"><span class="gwwhat">The folder\'s file list in the browser:</span> '
                                '<span class="gwbtns">%s</span></p>' % folder_links)
            else:
                fsize = files[0][1] if len(files) == 1 else size
                label = ('<span class="mono">%s</span>' % b(files[0][0])) if len(files) == 1 else "Whole package"
                links = self.gateway_links(cid, None, (files[0][0] if len(files) == 1 else "whole package") + suffix + big(fsize))
                if links:
                    visible.append(line(label, fsize, links))
        app = ('<p class="gwline small muted ipfsapp">With an IPFS app: <a href="%s" title="Needs an IPFS app or a browser with '
               'IPFS support">ipfs:// link<span class="visually-hidden">%s</span></a> \u00b7 CID <code class="copytext">%s</code>%s</p>' % (
                   h(loc), h(suffix), h(cid), copy_button(cid, "Copy CID" + suffix)))
        if self.cfg["gateways"]:
            more.append(app)
        else:
            visible.append(app)
        if more:
            visible.append('<details class="moreways"><summary>More ways<span class="visually-hidden"> to get %s</span>'
                           '</summary>%s</details>' % (h(which or "this package"), "".join(more)))
        return "".join(visible), sizes, (weights_count(files) if folder else 0)

    def howto_line(self):
        return ('<p class="howto">Links are not checked by this node. If one fails, try another gateway or method. '
                '<a href="/help/download">How to download</a></p>')

    def get_via(self, g):
        """Download methods for a result row, by row_options(): a method with one plain option links straight to the
        download; several options, any warning or note, or a very large file give a small menu that opens in place
        (no page load), with every option on one line, warnings before links, and "All details" on the model page."""
        out = []
        for key in TRANSPORT_ORDER:
            ro = row_options(g, key, self.cfg["gateways"]) if g["get"][key] else None
            if ro:
                out.append(self.row_method(g, ro, len(g["signers"]) > 1))
        return " ".join(out) or '<span class="muted">none</span>'

    @staticmethod
    def option_link(kind, link, sr, extra=""):
        """One download link of a row option. sr: words for screen readers. extra: more words for the title."""
        if kind == "magnet":
            return ('<a class="get" href="%s" title="Magnet link: opens your BitTorrent app%s">%s</a>' % (
                h(link["href"]), h(extra), h(link["text"]) + sr))
        if kind == "ipfs" and link["gateway"]:
            title = "Downloads %s over HTTPS from %s, a public IPFS gateway run by a third party, not by this node" % (
                "the whole package as one .tar file" if link["tar"] else "it", link["gateway"])
        elif kind == "ipfs":
            title = "Needs an IPFS app or a browser with IPFS support"
        elif kind == "torrent":
            title = "Downloads a .torrent file from %s; open it in your BitTorrent app" % host_of(link["href"])
        else:
            title = "Direct HTTPS download from %s, the website named in the listing" % host_of(link["href"])
        rel = ' rel="nofollow noopener noreferrer"' if link["href"].startswith("https://") else ""
        return '<a class="get" href="%s"%s title="%s%s">%s</a>' % (h(link["href"]), rel, h(title), h(extra), h(link["text"]) + sr)

    def row_method(self, g, ro, multi_signer):
        kind = ro["kind"]
        label = TRANSPORT_LABELS[kind]
        details = '<a class="alldetails" href="/model/%s#%s">All details<span class="visually-hidden"> about %s for %s</span></a>' % (
            h(g["id"]), METHOD_ANCHOR[kind], h(label), b(g["name"]))
        if ro["direct"]:
            o = ro["options"][0]
            extra = "".join([", %s" % human_size(o["size"]) if o["size"] else "",
                             ", signed by %s" % ", ".join(short(k) for k in o["signers"]) if multi_signer else ""])
            text = label + (" " + size_text(o["size"]) if o["size"] else "")
            link = self.option_link(kind, dict(ro["direct"], text=text), '<span class="visually-hidden"> for %s</span>' % b(g["name"]),
                                    extra)
            if len(o["links"]) < 2:
                return link
            # IPFS: the other gateways and the IPFS app stay one click away
            return link + ('<details class="getmenu split"><summary title="Other ways to get it with IPFS"><span aria-hidden="true">'
                           '\u25be</span><span class="visually-hidden">More IPFS links for %s</span></summary>'
                           '<div class="menupanel">%s%s</div></details>' % (b(g["name"]), self.menu_lines(ro, multi_signer, g), details))
        opts = ro["options"]
        warned = sum(1 for o in opts if any(w["third_party"] for w in o["warnings"]))
        why = ["%d options" % len(opts)] if len(opts) > 1 else []
        if warned:
            why.append("security warning")
        elif any(o["warnings"] for o in opts):
            why.append("note from the signer")
        if any(o["large"] for o in opts):
            why.append("very large")
        shown = sum(1 for o in opts[:FOLD] if any(w["third_party"] for w in o["warnings"]))
        head = ""
        if warned:
            where = ("this option" if len(opts) == 1 else "%d of the options below" % shown if shown == warned else
                     "%d of the options below and %d listed on the model page" % (shown, warned - shown) if shown else
                     "%d option%s listed on the model page" % (warned, "" if warned == 1 else "s"))
            head = '<p class="menuwarn"><strong>Security warning</strong> on %s. Read it before downloading.</p>' % where
        sizes = [o["size"] for o in opts if o["size"]]
        text = label + ((" " + size_range(min(sizes), max(sizes)) + (" \u00b7 very large" if max(sizes) > LARGE_FILE else ""))
                        if sizes else "")
        return ('<details class="getmenu"><summary title="%s">%s<span class="visually-hidden"> options for %s</span>'
                '<span aria-hidden="true"> \u25be</span></summary><div class="menupanel">%s%s%s</div></details>') % (
            h(", ".join(why)), h(text), b(g["name"]), head, self.menu_lines(ro, multi_signer, g), details)

    def menu_lines(self, ro, multi_signer, g):
        """The options of a row menu, one line each: name, size, signers when the model has several, then any warning
        or note, then the links. Long lists stay bounded: the rest are on the model page."""
        kind, opts = ro["kind"], ro["options"]
        items = []
        for n, o in enumerate(opts[:FOLD], 1):
            meta = [human_size(o["size"]) if o["size"] else "size not declared"]
            if kind == "ipfs" and o["what"] and o["what"] not in o["name"]:
                meta.insert(0, clip(o["what"], 60))
            if multi_signer:
                meta.append("signed by " + ", ".join(short(k) for k in o["signers"]))
            warn = "".join(
                ('<span class="optwarn"><strong>Security warning</strong> from <bdi class="mono">%s</bdi> about the listing '
                 'signed by <bdi class="mono">%s</bdi>: <span class="pre">%s</span></span>' % (
                     h(short(w["author"])), h(short(w["listing_signer"])), b(w["text"])))
                if w["third_party"] else
                '<span class="optnote">Note from the signer: <span class="pre">%s</span></span>' % b(w["text"])
                for w in o["warnings"])
            sr = '<span class="visually-hidden">, %s%s</span>' % (("option %d, " % n) if len(opts) > 1 else "", b(o["name"]))
            links = " ".join(self.option_link(kind, lk, sr) for lk in o["links"])
            for a in o.get("alts") or []:
                links += ('<span class="optalt">Main file only%s (<bdi>%s</bdi>, %s): %s</span>' % (
                    (", as declared by %s" % h(", ".join(short(k) for k in a["signers"]))) if a["signers"] else "",
                    h(clip(a["what"], 60)), h(size_text(a["size"]) if a["size"] else "size not declared"),
                    " ".join(self.option_link(kind, lk, '<span class="visually-hidden">, main file only, %s</span>' % b(o["name"]))
                             for lk in a["links"])))
            items.append('<li><span class="optname">%s</span> <span class="optmeta">%s%s</span>%s<span class="optlinks">%s</span></li>' % (
                b(o["name"]), h(", ".join(meta)), ' <span class="bigtag">very large</span>' if o["large"] else "", warn, links))
        if len(opts) > FOLD:
            rest = opts[FOLD:]
            warned = sum(1 for o in rest if any(w["third_party"] for w in o["warnings"]))
            items.append('<li class="optmore">%d more on the model page%s</li>' % (
                len(rest), (", %d with a security warning" % warned) if warned else ""))
        return '<ul class="menuopts">%s</ul>' % "".join(items)

    def get_nav(self, s, path):
        """Download method filter right below the search bar: plain links, the selected one marked. On search
        pages the links keep the current query and filters; the order stays chronological in every filter."""
        def href(key):
            if path == "/":
                return "/" + ("?get=" + key if key else "")
            qs = s.params(get=key, page="1")
            return path + ("?" + qs if qs else "")
        links = []
        for key, label in [("", "All")] + [(k, TRANSPORT_LABELS[k]) for k, _ in GET_FILTERS]:
            cur = ' aria-current="page"' if s.get == key else ""
            links.append('<a href="%s"%s>%s</a>' % (h(href(key)), cur, h(label)))
        return '\n<nav class="getnav" aria-label="Download method"><span class="getlabel">Get:</span> %s</nav>' % " ".join(links)

    def published_cell(self, ts):
        if ts is None:
            return '<span class="nodate" title="date unknown"><span aria-hidden="true">%s</span><span class="visually-hidden">date unknown</span></span>' % EN_DASH
        return '<time datetime="%s">%s</time>' % (h(when(ts, True)), h(when(ts, True)))

    def results_table(self, groups):
        if not groups:
            return '<p class="empty">No models found.</p>'
        dated = any(g["published"] is not None for g in groups)  # no column of dashes when no date is known
        out = ['<table class="results%s"><thead><tr><th scope="col">Model</th><th scope="col" class="pub">Publisher</th>'
               '<th scope="col" class="fmt">Format</th><th scope="col" class="num">Size</th>%s'
               '<th scope="col" class="getvia"><a href="/help/download" title="How to download a model">Get</a></th></tr></thead><tbody>'
               % ("" if dated else " nodates", '<th scope="col" class="pubdate">Published</th>' if dated else "")]
        for g in groups:
            marks = []
            if g["withdrawn"]:
                marks.append("withdrawn")
            if g["superseded"]:
                marks.append("replaced")
            if g["warnings_other"]:
                marks.append("warning")
            if len(g["signers"]) > 1:
                marks.append("%d signers" % len(g["signers"]))
            mark = "".join(' <span class="mark">%s</span>' % h(m) for m in marks)
            fmt = format_list(g["weight_formats"])
            date = ('<td class="pubdate%s">%s</td>' % (" unknown" if g["published"] is None else "",
                                                       self.published_cell(g["published"]))) if dated else ""
            out.append('<tr><td class="modelname"><a href="/model/%s" title="%s">%s</a>%s</td>'
                       '<td class="pub" title="%s">%s</td><td class="fmt" title="%s">%s</td><td class="num modelsize" title="%s">%s</td>'
                       '%s<td class="getvia">%s</td></tr>' % (
                           h(g["id"]), h(g["name"]), b(g["name"]), mark, h(g["owner"]), b(clip(g["owner"], 40)), h(fmt),
                           b(clip(fmt, 40)), h(size_range(g["size_min"], g["size_max"])),
                           h(size_range(g["size_min"], g["size_max"])), date, self.get_via(g)))
        out.append("</tbody></table>")
        out.append('<p class="howto small">Magnet, IPFS and the other methods explained: <a href="/help/download">How to download</a></p>')
        return "".join(out)

    def groups(self, db, keys):
        return [g for g in (model_group(db, k, self.cfg["trusted"]) for k in keys) if g]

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
            opts = ['<option value="">%s: any</option>' % label]
            seen = False
            for r in facets(db, col):
                sel = " selected" if r["v"] == current else ""
                seen = seen or bool(sel)
                opts.append('<option value="%s"%s>%s (%d)</option>' % (h(r["v"]), sel, h(facet_text(col, r["v"])), r["c"]))
            if current and not seen:
                opts.append('<option value="%s" selected>%s</option>' % (h(current), h(current)))
            return '<select name="%s" aria-label="%s">%s</select>' % (name, label, "".join(opts))
        sorts = "".join('<option value="%s"%s>%s</option>' % (v, " selected" if s.sort == v else "", t)
                        for v, t in (("", "Best match"), ("recent", "Newest"), ("size", "Largest"), ("title", "Name")))
        hidden = ""
        for k in ("author", "publisher"):
            v = getattr(s, k)
            if v:
                hidden += '<input type="hidden" name="%s" value="%s">' % (k, h(v))
        if s.show_all:
            hidden += '<input type="hidden" name="show" value="all">'
        if s.get:
            hidden += '<input type="hidden" name="get" value="%s">' % h(s.get)
        for m in s.mechs:
            hidden += '<input type="hidden" name="mech" value="%s">' % h(m)
        active = any([s.fmt, s.license, s.quant, s.sort])
        return """<details class="filterbox"{open}><summary>Filters</summary><form class="filters" action="/search" method="get">
<input type="hidden" name="q" value="{q}">{hidden}
{fmt} {quant} {lic} <select name="sort" aria-label="Sort">{sorts}</select>
<button type="submit">Apply</button>
</form></details>""".format(open=" open" if active else "", q=h(s.q), hidden=hidden, fmt=select("format", "Format", s.fmt, "format"),
                  lic=select("license", "License", s.license, "license"),
                  quant=select("quantization", "Quantization", s.quant, "quantization"), sorts=sorts)

    def hidden_note(self, hidden, s, path):
        if not hidden:
            return ""
        return ' %d withdrawn or replaced model%s hidden (<a href="%s?%s">show</a>).' % (
            hidden, "" if hidden == 1 else "s", path, h(s.params(show="all", page="1")))

    def search_page(self, db, s, path="/search", heading=None):
        total, hidden, keys = s.run_models(db)
        bits = []
        if s.q:
            bits.append("for <q>%s</q>" % b(s.q))
        if s.author:
            bits.append('signed by <span class="mono">%s</span>' % b(short(s.author)))
        if s.publisher:
            bits.append("from <q>%s</q>" % b(s.publisher))
        head = heading or "Search"
        summary = '<p class="summary">%d model%s%s.%s</p>' % (
            total, "" if total == 1 else "s", "".join(" " + b for b in bits), self.hidden_note(hidden, s, path))
        body = '<h1 class="visually-hidden">%s</h1>%s%s%s%s<p class="api"><a href="/api/models?%s">JSON</a></p>' % (
            h(head), self.filter_form(db, s), summary, self.results_table(self.groups(db, keys)),
            self.pager(s, total, path), h(s.params()))
        return self.page(head if not s.q else "%s: %s" % (head, s.q), body, s.q,
                         below=self.get_nav(s, path) if path == "/search" else "")

    def home(self, db, get=""):
        st = stats(db)
        s = Search(sort="recent", page_size=20, get=get)
        total, _, keys = s.run_models(db)
        if s.get:
            count = "%d model%s with %s" % (total, "" if total == 1 else "s", TRANSPORT_LABELS[s.get])
            more = '<a href="/search?%s">All models with %s</a>' % (h(s.params(sort="")), h(TRANSPORT_LABELS[s.get]))
        else:
            count = "%d model%s on this node" % (st["models"], "" if st["models"] == 1 else "s")
            more = '<a href="/browse">Browse all models</a>'
        body = """<h1 class="visually-hidden">Search</h1>
<h2 class="section">Latest models <span class="count">{count}, newest first by publication date</span></h2>{table}
<p class="more">{more}</p>""".format(count=h(count), more=more, table=self.results_table(self.groups(db, keys)))
        return self.page("Search", body, current="/", below=self.get_nav(s, "/"))

    def browse(self, db, s):
        s.sort = s.sort or "recent"
        blocks = []
        for col, label, param in (("format", "Format", "format"), ("license", "License", "license"),
                                  ("quantization", "Quantization", "quantization"), ("publisher", "Publisher", "publisher")):
            items = facets(db, col, 12)
            if items:
                blocks.append('<div class="facet"><h2>%s</h2><ul>%s</ul></div>' % (label, "".join(
                    '<li><a href="/search?%s" title="%s">%s</a> <span class="count">%d</span></li>' % (
                        h(urllib.parse.urlencode({param: r["v"]})), h(r["v"]), b(clip(facet_text(col, r["v"]), 40)), r["c"]) for r in items)))
        total, hidden, keys = s.run_models(db)
        body = ('<h1>Browse</h1><div class="facets">%s</div>'
                '<h2 class="section">All models <span class="count">%d, newest first.%s</span></h2>%s%s'
                '<p class="api"><a href="/api/models?%s">JSON</a></p>') % (
            "".join(blocks), total, self.hidden_note(hidden, s, "/browse"),
            self.results_table(self.groups(db, keys)), self.pager(s, total, "/browse"), h(s.params()))
        return self.page("Browse", body, current="/browse")

    # warnings
    def warning_box(self, items, where=""):
        """Security warnings signed by someone other than the listing's author: shown before any download."""
        lis = "".join('<li>%s<span class="pre">%s</span> <span class="muted">Signed by <a class="mono" href="/search?author=%s">%s</a>%s, %s.</span></li>' % (
            ("%s: " % b(label)) if label else "", b(w["explanation"] or "(no explanation given)"), h(w["author"]),
            b(short(w["author"])), " (trusted by this node's operator)" if w["author"] in self.cfg["trusted"] else "",
            h(when(w["observed_at"], True))) for label, w in items)
        return ('<div class="alert" role="alert"><strong>Security warning (%d)%s.</strong> A claim by the signer named, '
                'not a finding by this node. Read it before downloading.<ul>%s</ul></div>' % (len(items), where, lis))

    def note_lines(self, items):
        """Security notes the listing's own author signed about it (routine file-format cautions): small and neutral."""
        return "".join('<p class="note">Note from the signer: <span class="pre">%s</span></p>' % b(w["explanation"] or "(no explanation given)")
                       for w in items)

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
                '<td class="date">%s<br><span class="muted">signed %s</span></td><td class="pre">%s%s%s<br><span class="muted">Method: %s</span></td></tr>') % (
            b(l["claim"]), b(note), b(l["result"]), h(l["author"]), h(l["author"]), b(short(l["author"])),
            " (listing author)" if l["author"] == listing_author else "",
            h(when(l["observed_at"], True)), h(when(l["created_at"], True)), b(l["explanation"]), loc, ev, b(l["method"]))

    def published_fact(self, g):
        """The model's publication date (the earliest one its listings state), or "date unknown". Never the time a
        listing was signed or indexed."""
        if g["published"] is None:
            return '<span class="muted">date unknown</span>'
        basis = g.get("published_basis") or ""
        return 'Published <time datetime="%s"%s>%s</time>' % (
            h(when(g["published"], True)), (' title="Earliest date stated by its listings: %s"' % h(basis)) if basis else "",
            h(when(g["published"], True)))

    def facts_line(self, bits):
        return '<p class="factsline">%s</p>' % " · ".join(b for b in bits if b)

    def full_links(self, locs, name=""):
        """Full locators with copy buttons (detail pages only). Magnet links get the display name like the buttons."""
        out = []
        for loc in locs:
            kind = locator_transport(loc)
            if kind == "magnet":
                kinds = " + ".join(k for k, p in (("BitTorrent v1", "urn:btih:"), ("BitTorrent v2", "urn:btmh:")) if p in loc)
                named = magnet_named(loc, name)
                out.append('<li><span class="what">Magnet</span> <span class="muted">(%s)</span><br>'
                           '<code class="copytext">%s</code>%s</li>' % (h(kinds), h(named), copy_button(named, "Copy magnet link")))
            elif kind == "ipfs":
                cid = loc[len("ipfs://"):]
                out.append('<li><span class="what">IPFS CID</span><br><code class="copytext">%s</code>%s</li>' % (h(cid), copy_button(cid, "Copy CID")))
            else:
                out.append('<li><span class="what">%s</span> <span class="muted">(the file at this address can change)</span><br>%s%s</li>' % (
                    TRANSPORT_LABELS[kind], ext_link(loc), copy_button(loc, "Copy %s link" % TRANSPORT_LABELS[kind].lower())))
        if len(out) > FOLD:
            return '<ul class="fulllinks">%s</ul><details class="morechoices"><summary>Show %d more links</summary><ul class="fulllinks">%s</ul></details>' % (
                "".join(out[:FOLD]), len(out) - FOLD, "".join(out[FOLD:]))
        return '<ul class="fulllinks">%s</ul>' % "".join(out) if out else ""

    def inert_links(self, locs):
        """Locators of a withdrawn or replaced listing: plain text, no link and no copy button."""
        if not locs:
            return ""
        return ('<details><summary>Show the old links (not offered)</summary><ul class="fulllinks">%s</ul></details>' %
                "".join('<li><span class="what">%s</span><br><span class="mono inert">%s</span></li>' % (
                    TRANSPORT_LABELS[locator_transport(loc)], h(loc)) for loc in locs))

    def buttons(self, locs, name=""):
        seen = {}
        out = []
        for loc in locs:
            kind = locator_transport(loc)
            seen[kind] = seen.get(kind, 0) + 1
        count = {}
        for loc in locs:
            kind = locator_transport(loc)
            count[kind] = count.get(kind, 0) + 1
            label = TRANSPORT_LABELS[kind] + ((" %d" % count[kind]) if seen[kind] > 1 else "")
            out.append(self.get_link(loc, label, name=name))
        if len(out) > FOLD:
            return "%s <details class=\"morechoices\"><summary>Show %d more links</summary>%s</details>" % (
                " ".join(out[:FOLD]), len(out) - FOLD, " ".join(out[FOLD:]))
        return " ".join(out) or '<span class="muted">No usable link</span>'

    def method_intro(self, kind):
        """One plain sentence or two under each method heading, with a link to its part of the help page."""
        text = {
            "magnet": "Opens your BitTorrent app, for example qBittorrent or Transmission (both free). Starting can take "
                      "a few minutes while it finds peers. Other peers can see your IP address.",
            "torrent": "A small .torrent file from the website named in the listing. Open it in your BitTorrent app.",
            "ipfs": ("Downloads in your browser over HTTPS from a public IPFS gateway, a website run by a third party. "
                     "Large files can be slow or time out: if one gateway fails, try the next."
                     if self.cfg["gateways"] else
                     "Needs an IPFS app such as IPFS Desktop. This node lists no web gateways."),
            "https": "An ordinary download from the website named in the listing. The file there can change.",
        }[kind]
        anchor, about = {"magnet": ("magnet", "magnet links"), "torrent": ("torrent-file", "torrent files"),
                         "ipfs": ("ipfs", "IPFS downloads"), "https": ("direct", "direct downloads")}[kind]
        return '<p class="muted small">%s <a href="/help/download#%s">More about %s</a></p>' % (h(text), anchor, about)

    def package_warnings(self, members):
        """Warnings about the listings behind one choice, shown right before its links: third-party warnings in full,
        then the signers' own routine notes."""
        out = []
        for m in members:
            for w in m["warnings"]:
                if w["author"] != m["row"]["pubkey"]:
                    out.append('<p class="pkgwarn"><strong>Security warning</strong> from <a class="mono" href="/search?author=%s">'
                               '%s</a>%s about the listing signed by %s: <span class="pre">%s</span></p>' % (
                                   h(w["author"]), b(short(w["author"])),
                                   " (trusted by this node's operator)" if w["author"] in self.cfg["trusted"] else "",
                                   b(short(m["row"]["pubkey"])), b(w["explanation"] or "(no explanation given)")))
        out.append(self.note_lines([w for m in members for w in m["warnings"] if w["author"] == m["row"]["pubkey"]]))
        return "".join(out)

    @staticmethod
    def choices(g, kind):
        """Download choices for one method. Options are one choice only when their complete content addresses are
        equal (every BitTorrent xt, v1 and v2, or the CID): the address is the content. Overlap never merges, so a
        signer cannot attach its own v2 hash to someone else's v1 hash. The link of a merged choice is rebuilt from
        that shared address alone, so no signer's other parameters stand in for another's. Each choice keeps every
        listing that carries the address, so all signers and all their warnings stay visible. File lists alone never
        merge. Options without a content address (HTTPS) are never merged."""
        out = []
        for loc, m, p in g["get"][kind]:
            addr = content_address(loc)
            hit = next((c for c in out if addr is not None and c["addr"] == addr), None)
            if hit is None:
                hit = {"opts": [], "addr": addr}
                out.append(hit)
            hit["opts"].append((loc, m, p))
        for c in out:
            members = []
            for loc, m, p in c["opts"]:
                for mm in p["members"]:
                    carries = c["addr"] is not None and any(content_address(x) == c["addr"] for x in mm["locators"])
                    if (mm is m or carries) and mm not in members:
                        members.append(mm)
            c["members"] = members
            c["loc"] = canonical_locator(c["addr"]) if c["addr"] is not None else c["opts"][0][0]
            c["signers"] = sorted(set(mm["row"]["pubkey"] for mm in members))
        return out

    @staticmethod
    def purpose_names(cs):
        """Names that tell several choices apart, taken from each listing's own signed words by one generic rule:
        split its title (else the first 300 characters of its description) into words at spaces, drop the words every sibling
        shares, and keep the first run of the remaining words. Used only when every choice gets a different, non-empty
        name; otherwise None and the section points to Package details. Nothing is invented."""
        if len(cs) < 2:
            return None
        for source in (lambda m: display_title(m["row"]["title"]), lambda m: (m["event"].get("content") or "")[:300]):
            names = distinguishing_words([source(c["members"][0]) for c in cs])
            if names and all(names) and len(set(n.lower() for n in names)) == len(names):
                return names
        return None

    def method_section(self, g, kind, multi_signer):
        """One download method on the model page: every choice it offers, its signed name and contents, the signers
        when there are several, any warning, then the links. Choices are numbered within the section. For IPFS, one
        note under the heading covers very large files and the need for every file."""
        cs = self.choices(g, kind)
        listings = [c["members"][0]["row"]["id"] for c in cs]
        same = len(cs) > 1 and len(set(listings)) == 1  # several links of one listing (mirrors), not packages
        names = None if len(set(listings)) < len(cs) else self.purpose_names(cs)
        rows, sizes, multi_weights = [], [], False
        alts = cs[1:] if same else []
        if same:  # one package row; its other links are listed compactly under it
            cs = cs[:1]
        for i, c in enumerate(cs, 1):
            ms = c["members"]
            descs = []
            for mm in ms:
                d = describe(mm)
                if d not in descs:
                    descs.append(d)
            desc = descs[0] if len(descs) == 1 else " or ".join(descs) + " (signers describe it differently)"
            psizes = sorted(set(mm["row"]["size"] for mm in ms if mm["row"]["size"]))
            size = size_range(psizes[0], psizes[-1]) if psizes else "-"
            which = ("choice %d" % i) if len(cs) > 1 else ""
            num = ('<span class="muted">%d.</span> ' % i) if len(cs) > 1 else ""
            if len(cs) > 1 and listings.count(listings[i - 1]) > 1:  # mirrors of one listing among other packages
                desc = "%s, link %d" % (desc, listings[:i].count(listings[i - 1]))
            if names:
                pkg = '%s<a href="/listing/%s" title="%s">%s</a><br><span class="muted small">%s</span>' % (
                    num, h(ms[0]["row"]["id"]), h(display_title(ms[0]["row"]["title"])), b(names[i - 1]), b(desc))
            else:
                pkg = '%s<a href="/listing/%s" title="%s">%s</a>' % (
                    num, h(ms[0]["row"]["id"]), h(display_title(ms[0]["row"]["title"])), b(desc))
            sr = "for %s%s" % (g["name"], (", " + which) if which else "")
            ev = max((mm["event"] for mm in ms), key=lambda e: len(listing_files(e)))
            if kind == "ipfs":
                links, lsizes, nweights = self.ipfs_block(c["loc"], ev, which, max(psizes) if psizes else 0)
                sizes += lsizes
                multi_weights = multi_weights or nweights > 1
            else:
                links = '<p class="getrow">%s</p>' % self.get_link(c["loc"], sr=sr, name=display_title(ms[0]["row"]["title"]))
            if alts:
                links += self.also_links(alts, kind, g["name"])
            rows.append('<tr id="%s-%d"><td class="pkg">%s</td><td class="num">%s</td>%s<td class="getcell">%s%s</td></tr>' % (
                METHOD_ANCHOR[kind], i, pkg, h(size),
                ('<td>%s</td>' % ", ".join('<a class="mono" href="/search?author=%s">%s</a>' % (h(k), b(short(k)))
                                           for k in c["signers"])) if multi_signer else "",
                self.package_warnings(ms), links))
        notes = []
        if same:
            notes.append("%d links to the same package: if one fails, try the next (Also)." % (len(alts) + 1))
        elif len(cs) > 1 and not names:
            notes.append("%d different packages, see Package details." % len(set(listings)))
        if any(x > LARGE_FILE for x in sizes):
            bt = " or BitTorrent (Magnet)" if g["get"]["magnet"] or g["get"]["torrent"] else ""
            known = [x for x in sizes if x and x > 0]  # undeclared sizes are not 0 bytes
            notes.append("%s Browser downloads often fail above 5 GB; an IPFS app (under More ways)%s is more reliable." % (
                ("Files here are %s." % size_range(min(known), max(known))) if known else "Some files are very large.", bt))
        if multi_weights:
            notes.append("Most models need every file.")
        note = ('<p class="sectionnote">%s <a href="/help/download#large">About large files</a></p>' % h(" ".join(notes))
                if any(x > LARGE_FILE for x in sizes) else
                ('<p class="sectionnote">%s</p>' % h(" ".join(notes)) if notes else ""))
        head = ('<table class="packages"><thead><tr><th scope="col">Package</th><th scope="col" class="num">Size</th>%s'
                '<th scope="col">Get</th></tr></thead><tbody>' % ('<th scope="col">Signed by</th>' if multi_signer else ""))
        table = head + "".join(rows[:FOLD]) + "</tbody></table>"
        if len(rows) > FOLD:  # long lists stay bounded: the rest is folded, in the same order
            table += ('<details class="morechoices"><summary>Show %d more %s packages</summary>%s%s</tbody></table></details>' % (
                len(rows) - FOLD, h(TRANSPORT_LABELS[kind]), head, "".join(rows[FOLD:])))
        return ('<section class="method" id="%s" aria-labelledby="%s-h"><h3 id="%s-h">%s</h3>%s%s%s</section>') % (
            METHOD_ANCHOR[kind], METHOD_ANCHOR[kind], METHOD_ANCHOR[kind], h(TRANSPORT_LABELS[kind]), self.method_intro(kind),
            note, table)

    def also_links(self, alts, kind, name):
        """The other links of one listing for the same method, numbered from 2, as one compact line; past 3 the rest
        is folded. Each link is built from its own validated locator only. For IPFS each number opens the main file
        (or the CID) on the first gateway; every option is on the listing page."""
        items = []
        for n, c in enumerate(alts, 2):
            sr = "link %d for %s" % (n, name)
            if kind == "ipfs":
                cid = c["loc"][len("ipfs://"):]
                ev = max((mm["event"] for mm in c["members"]), key=lambda e: len(listing_files(e)))
                folder, files = ipfs_files(ev, cid)
                path = files[0][0] if folder and files else None
                gw = self.cfg["gateways"][0] if self.cfg["gateways"] else None
                url = gateway_url(gw, cid, path) if gw else None
                if url:
                    items.append('<a class="alt gw" href="%s" rel="nofollow noopener noreferrer" title="Download over HTTPS '
                                 'from %s, a public IPFS gateway run by a third party, not by this node">%d'
                                 '<span class="visually-hidden">, %s, %s via %s</span></a>' % (
                                     h(url), h(gw["name"]), n, h(sr), h(("main file " + path) if path else "the package"),
                                     h(gw["name"])))
                else:
                    items.append(self.get_link(c["loc"], label=str(n), sr=sr).replace('class="get"', 'class="alt"'))
            else:
                items.append(self.get_link(c["loc"], label=str(n), sr=sr,
                                           name=display_title(c["members"][0]["row"]["title"])).replace('class="get"', 'class="alt"'))
        shown, rest = items[:3], items[3:]
        return '<div class="also small">Also: %s%s</div>' % (" \u00b7 ".join(shown), (
            ' <details class="morechoices"><summary>%d more</summary>%s</details>' % (len(rest), " \u00b7 ".join(rest)))
            if rest else "")

    def listing(self, db, eid):
        d = listing_details(db, eid, self.cfg["trusted"])
        if d is None:
            return None
        ev, L = d["event"], d["listing"]
        tv = lambda n: V.tag_value(ev, n) or ""  # noqa: E731
        out = ['<h1 dir="auto">%s</h1>' % h(display_title(L["title"]))]
        gk = db.execute("SELECT gkey FROM listings WHERE id=?", (eid,)).fetchone()[0]
        gcount = db.execute("SELECT COUNT(*) FROM listings WHERE gkey=?", (gk,)).fetchone()[0]
        fmt = format_name(tv("format"), listing_files(ev)) + ((" " + tv("quantization")) if tv("quantization") else "")
        out.append(self.facts_line([b(L["publisher"]), h(human_size(L["size"])), b(license_text(tv("license"))), b(fmt),
                                    '<a href="/model/%s">%s</a>' % (h(gk), "All %d packages of this model" % gcount if gcount > 1 else "Model page")]))
        # prominent state, before any download
        for w in d["withdrawals"]:
            out.append('<div class="alert" role="alert"><strong>Withdrawn by its author</strong> on %s. '
                       'Reason given: <span class="pre">%s</span></div>' % (h(when(w["created_at"], True)), b(w["explanation"] or "none")))
        if d["superseded_by"]:
            out.append('<div class="alert" role="alert"><strong>Replaced by its author.</strong> Newer listing: %s</div>' % ", ".join(
                '<a href="/listing/%s">%s</a> (%s)' % (h(s["id"]), b(display_title(s["title"])), h(when(s["created_at"], True)))
                for s in d["superseded_by"]))
        others = [w for w in d["security_warnings"] if w["author"] != ev["pubkey"]]
        own = [w for w in d["security_warnings"] if w["author"] == ev["pubkey"]]
        if others:
            out.append(self.warning_box([("", w) for w in others]))
        # download
        out.append('<h2 id="downloads">Download</h2>')
        if d["withdrawals"] or d["superseded_by"]:
            out.append('<p class="muted">Not offered for download: this listing is %s by its author.</p>' % (
                "withdrawn" if d["withdrawals"] else "replaced"))
        else:
            out.append(self.howto_line() + self.note_lines(own))
            other = [loc for loc in d["locators"] if locator_transport(loc) != "ipfs"]
            if other:
                out.append('<p class="getrow">%s</p>' % self.buttons(other, display_title(L["title"])))
            cids = [x for x in d["locators"] if locator_transport(x) == "ipfs"]
            for n, loc in enumerate(cids[:FOLD], 1):
                which = ("IPFS link %d" % n) if len(cids) > 1 else ""
                out.append('<div class="ipfsopt"><h3>IPFS%s</h3>%s%s</div>' % (
                    (" %d" % n) if len(cids) > 1 else "", self.method_intro("ipfs") if n == 1 else "", self.ipfs_block(loc, ev, which, L["size"] or 0)[0]))
            if len(cids) > FOLD:
                out.append('<p class="muted small">%d more IPFS links are listed under Details, Links.</p>' % (len(cids) - FOLD))
            if not d["locators"]:
                out.append('<p class="muted">No usable link</p>')
        if ev["content"]:
            out.append('<p class="description pre" dir="auto">%s</p>' % h(ev["content"]))
        # details
        sup = d["supersedes"]
        sup_html = ""
        if sup:
            if sup["state"] == "same author":
                sup_html = '<tr><th scope="row">Replaces</th><td><a href="/listing/%s">%s</a> (same author)</td></tr>' % (h(sup["id"]), h(sup.get("title")))
            elif sup["state"] == "not on this node":
                sup_html = '<tr><th scope="row">Replaces</th><td><span class="mono">%s</span> (not on this node)</td></tr>' % b(short(sup["id"]))
            else:
                sup_html = ('<tr><th scope="row">Claims to replace</th><td><a href="/listing/%s">%s</a> by a different author: '
                            'ignored, only the original author can replace a listing</td></tr>') % (h(sup["id"]), h(sup.get("title")))
        base_models = [t[1] for t in ev["tags"] if t[0] == "base_model" and len(t) > 1]
        manifest = [t for t in ev["tags"] if t[0] == "manifest" and len(t) >= 3]
        rows = [
            ("Links", (self.inert_links(d["locators"]) if (d["withdrawals"] or d["superseded_by"])
                       else self.full_links(d["locators"], display_title(L["title"]))) or "-"),
            ("Publisher", '<a href="/search?publisher=%s">%s</a> <span class="muted">(as claimed)</span>' % (
                h(urllib.parse.quote(L["publisher"], safe="")), b(L["publisher"]))),
            ("Source", ext_link(tv("r"))),
            ("Mirror", self.source_html(provenance(ev))),
            ("Revision", '<span class="mono">%s</span>' % b(tv("revision"))),
            ("License", '%s <span class="muted">(as claimed)</span>, evidence %s' % (b(license_text(tv("license"))), ext_link(tv("license_url")))),
            ("Format", b(fmt)),
            ("Architecture", b(tv("architecture"))),
            ("Parameters", b(tv("params"))),
            ("Base model", h(", ".join(base_models))),
            ("Size", '%s <span class="muted">(%s bytes)</span>' % (h(human_size(L["size"])), h(L["size"]))),
            ("Signed by", '<a class="mono" href="/search?author=%s">%s</a><br><span class="mono small">%s</span>' % (
                h(ev["pubkey"]), h(ev["pubkey"]), h(npub(ev["pubkey"])))),
            ("Published", ('%s <span class="muted">(as claimed%s)</span>' % (
                h(when(V.published_at(ev), True)), (", from " + b(V.published_basis(ev))) if V.published_basis(ev) else ""))
             if V.published_at(ev) is not None else '<span class="muted">date unknown</span>'),
            ("Listed", h(when(ev["created_at"]))),
            ("Event", '<span class="mono small">%s</span> (kind %d)' % (h(ev["id"]), ev["kind"])),
        ]
        if manifest:
            m = manifest[0]
            uri = ext_link(m[2]) if m[2].startswith("https://") else "<span>%s</span>" % h(m[2])
            rows.append(("External manifest", '%s<br>sha256 <span class="mono small">%s</span> (not fetched by this node)' % (uri, h(m[1]))))
        out.append('<h2>Details</h2><p class="muted small">Every field is a claim signed by the key shown, not checked by this node.</p>'
                   '<table class="facts"><tbody>%s%s</tbody></table>' % (
                       "".join('<tr><th scope="row">%s</th><td>%s</td></tr>' % (k, v) for k, v in rows if v), sup_html))
        # files
        out.append("<h2>Files</h2>")
        if d["files"]:
            out.append('<p class="muted small">%s</p>' % (
                "Complete file list, as declared by the signer." if d["files_complete"] else
                "Partial or unconfirmed file list: not a complete package identity."))
            out.append('<div class="scroll"><table class="files"><thead><tr><th scope="col">Path</th><th scope="col" class="num">Size</th>'
                       '<th scope="col">SHA-256</th><th scope="col">Role</th></tr></thead><tbody>')
            for f in d["files"]:
                out.append('<tr><td class="mono">%s</td><td class="num" title="%s bytes">%s</td><td class="mono small">%s</td><td>%s</td></tr>' % (
                    b(f["path"]), h(f["size"]), h(human_size(V.canonical_int(f["size"])) if f["size"] != "0" else "0 B"),
                    h(f["sha256"] or "-"), b(f["role"] or "-")))
            out.append("</tbody></table></div>")
        else:
            out.append('<p class="muted">No file list in this listing.</p>')
        # claims
        out.append('<h2>Labels</h2><p class="muted small">Signed claims about this listing by the keys shown. '
                   'Signers can disagree; there is no overall safety rating.</p>')
        if d["labels"]:
            out.append('<div class="scroll"><table class="claims"><thead><tr><th scope="col">Claim</th><th scope="col">Result</th>'
                       '<th scope="col">Signed by</th><th scope="col">Observed</th>'
                       '<th scope="col">Explanation</th></tr></thead><tbody>')
            out.extend(self.claim_row(l, ev["pubkey"]) for l in d["labels"])
            out.append("</tbody></table></div>")
        else:
            out.append('<p class="muted">None on this node.</p>')
        if d["superseded_by_other_authors"]:
            out.append("<p>Other authors published listings claiming to replace this one; they are ignored: %s</p>" % ", ".join(
                '<a href="/listing/%s">%s</a>' % (h(s["id"]), h(s["title"])) for s in d["superseded_by_other_authors"]))
        # interchangeable vs related
        out.append('<h2>Other packages</h2>')
        if d["equivalence"]:
            out.append("<ul>")
            for e in d["equivalence"]:
                l = e["label"]
                other = e["other"]
                name = ('<a href="/listing/%s">%s</a>' % (h(e["other_id"]), h(other["title"]))) if other else \
                    '<span class="mono">%s</span> (not on this node)' % b(short(e["other_id"]))
                verdict = {"confirmed": "are interchangeable (complete package equivalence)",
                           "rejected": "are NOT interchangeable", "unknown": "may or may not be interchangeable"}.get(l["result"], "")
                trust = ("signer is a verifier trusted by this node's operator" if e["verifier_trusted_by_operator"]
                         else "signer is not on this node's trusted verifier list")
                out.append('<li>%s: <a class="mono" href="/search?author=%s">%s</a> claims this listing and %s %s. '
                           '<span class="muted">(%s)</span></li>' % (
                               "Verified by trusted signer" if e["verifier_trusted_by_operator"] and l["result"] == "confirmed" else "Claim",
                               h(l["author"]), b(short(l["author"])), name, h(verdict), h(trust)))
            out.append("</ul>")
        else:
            out.append('<p class="muted small">No package equivalence claims: other listings are not treated as the same files.</p>')
        if d["related"]:
            out.append('<p class="muted small">Related packages share at least one weight file. Related is not interchangeable: '
                       'other files, format or settings may differ.</p><ul>')
            for r in d["related"]:
                desc = ("same declared files" if r["relation"] == "matching declared package" else
                        "%d shared weight file%s" % (r["shared_weight_digests"], "" if r["shared_weight_digests"] == 1 else "s"))
                out.append('<li><a href="/listing/%s">%s</a> <span class="muted">%s, %s, %s, signed by %s</span></li>' % (
                    h(r["id"]), b(display_title(r["title"])), b(r["format"]), h(human_size(r["size"])), h(desc), b(short(r["pubkey"]))))
            out.append("</ul>")
        out.append('<h2>Signed event</h2><details><summary>Show the original event</summary><pre class="raw">%s</pre></details>'
                   '<p class="api"><a href="/api/listing/%s">JSON</a></p>' % (
                       h(json.dumps(ev, indent=1, ensure_ascii=True)), h(ev["id"])))
        return self.page(display_title(L["title"]), "".join(out))

    # model page (derived group of listings)
    def source_html(self, src):
        if not src["label"]:
            return '<span class="muted">none (published directly by the signer)</span>'
        link = (' <a href="%s" rel="nofollow noopener noreferrer">record</a>' % h(src["url"])) if src["url"] else ""
        return '%s%s' % (b(src["label"]), link)

    def model(self, db, gid):
        g = model_group(db, gid, self.cfg["trusted"])
        if g is None:
            return None
        out = ['<h1 dir="auto">%s</h1>' % h(g["name"])]
        n_pk = content_group_count(g["packages"])  # packages sharing an infohash or CID are the same content
        multi_signer = len(g["signers"]) > 1
        facts = ['<a href="/search?publisher=%s">%s</a>' % (h(urllib.parse.quote(g["owner"], safe="")), b(g["owner"])) if g["owner"] else "",
                 "%d packages" % n_pk if n_pk > 1 else "", h(size_range(g["size_min"], g["size_max"])),
                 b(", ".join(dict.fromkeys(license_text(x) for x in g["licenses"]))), b(format_list(g["weight_formats"])), self.published_fact(g)]
        out.append(self.facts_line(facts))
        # context and warnings before any download
        if multi_signer:
            out.append('<div class="alert" role="note"><strong>Listed by %d different signers.</strong> Each package below '
                       'names the key that signed it. This node does not vouch for any of them.</div>' % len(g["signers"]))
        if not g["packages"]:
            out.append('<div class="alert" role="alert"><strong>Every listing of this model is withdrawn or replaced by its '
                       'author.</strong> Nothing is offered for download. The signed records are listed below.</div>')
        warned = [(describe(m) if n_pk > 1 else "", w) for p in g["packages"] for m in p["members"]
                  for w in m["warnings"] if w["author"] != m["row"]["pubkey"]]
        if warned:
            out.append(self.warning_box(warned))
        if g["packages"]:
            out.append('<h2 id="downloads">Download</h2>')
            out.append(self.howto_line())
            methods = [k for k in TRANSPORT_ORDER if g["get"][k]]
            if n_pk > 1:
                out.append('<p class="muted small">%d packages with different files. Each method lists the packages it offers.</p>' % n_pk)
            if len(methods) > 1:
                out.append('<p class="methods small">Methods: %s</p>' % " \u00b7 ".join(
                    '<a href="#%s">%s</a>' % (METHOD_ANCHOR[k], h(TRANSPORT_LABELS[k])) for k in methods))
            for k in methods:
                out.append(self.method_section(g, k, multi_signer))
        # short facts about the model, then the per-package records collapsed
        about = []
        if g["canonical"]:
            about.append('Upstream: <bdi class="mono">%s</bdi> on <bdi>%s</bdi>.' % (h(g["canonical"]), h(g["upstream_host"])))
        claimed = [p for p in g["publishers_claimed"] if p != g["owner"]]
        if claimed:
            about.append("Publisher also given as: %s." % h(", ".join(claimed)))
        variants = [l for l in g["lineage"] if l["joined"]]
        if variants:
            about.append('Includes converted or quantized versions (base model %s).' % h(", ".join(sorted(set(l["base"] for l in variants)))))
        derived = [l for l in g["lineage"] if not l["joined"]]
        if derived:
            about.append('Derived from (claimed by the listing, not grouped): %s.' % ", ".join(
                ('<a href="/model/%s">%s</a>' % (h(l["base_group"]), h(l["base"]))) if l.get("base_group") else h(l["base"])
                for l in derived))
        if about:
            out.append('<div class="modelnotes">%s</div>' % "".join('<p class="muted small">%s</p>' % a for a in about))
        if g["packages"]:
            items = []
            for p in g["packages"]:
                bits = []
                if len(p["members"]) > 1:
                    bits.append('%d listings, interchangeable on the basis of %s (claims by their signers, not verified bytes).' % (
                        len(p["members"]), h(p["basis"])))
                for m in p["members"]:
                    bits.append('<a href="/listing/%s">%s</a>, signed by <a class="mono" href="/search?author=%s">%s</a>, %s. '
                                'Mirror: %s' % (h(m["row"]["id"]), b(display_title(m["row"]["title"])), h(m["row"]["pubkey"]),
                                                b(short(m["row"]["pubkey"])), h(when(m["row"]["created_at"], True)),
                                                self.source_html(m["source"])))
                    for e in m["equivalence"]:
                        if e["trusted"] and e["result"] == "confirmed":
                            continue
                        bits.append('Equivalence claim by <a class="mono" href="/search?author=%s">%s</a>: %s (%s; not used '
                                    'to group downloads).' % (h(e["author"]), b(short(e["author"])), h(e["result"]),
                                                              "trusted verifier" if e["trusted"] else "not a trusted verifier"))
                items.append('<li><strong>%s</strong><br>%s</li>' % (b(describe(p["members"][0])), "<br>".join(bits)))
            out.append('<details class="pkgdetails"><summary>Package details</summary><ul>%s</ul></details>' % "".join(items))
        if g["hidden"]:
            hid = [
                           '<li><a href="/listing/%s">%s</a> <span class="mark">%s</span> <span class="muted">%s, signed by %s</span></li>' % (
                               h(m["row"]["id"]), b(display_title(m["row"]["title"])), h(", ".join(self.state_words(m["row"]))),
                               b(package_label(m)), b(short(m["row"]["pubkey"]))) for m in g["hidden"]]
            out.append('<h2 id="hidden">Withdrawn or replaced</h2><p class="muted small">Not offered for download.</p>'
                       '<ul class="plain">%s</ul>%s' % ("".join(hid[:FOLD]), (
                           '<details class="morechoices"><summary>Show %d more</summary><ul class="plain">%s</ul></details>'
                           % (len(hid) - FOLD, "".join(hid[FOLD:]))) if len(hid) > FOLD else ""))
        if g["truncated"]:
            out.append('<p class="muted">Only the newest %d listings of this model are shown.</p>' % MAX_GROUP_MEMBERS)
        out.append('<p class="api"><a href="/api/model/%s">JSON</a></p>' % h(g["id"]))
        return self.page(g["name"], "".join(out))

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
            body = ("<h1>Download the index</h1><p>This node has not published a copy of its index yet. The operator can "
                    "create one with <code>omi export --gzip</code>.</p>")
            return self.page("Download the index", body, current="/snapshot")
        gz = s["gzip"]
        body = """<h1>Download the index</h1>
<p class="lead">Every signed record this node holds, in one file. Metadata only: no model files, keys or logs.
Keep a copy, share it, or start your own node from it.</p>
<table class="facts"><tbody>
<tr><th scope="row">File</th><td><a href="/snapshot/files/{data}">{data}</a> ({size})</td></tr>
<tr><th scope="row">Manifest</th><td><a href="/snapshot/files/{manifest}">{manifest}</a></td></tr>
<tr><th scope="row">Created</th><td>{created}</td></tr>
<tr><th scope="row">Records</th><td>{events}</td></tr>
<tr><th scope="row">SHA-256 (uncompressed)</th><td><code class="copytext">{sha}</code>{copy}</td></tr>
<tr><th scope="row">Bytes (uncompressed)</th><td>{bytes}</td></tr>
</tbody></table>
<h2>Check the file</h2>
<pre>{verify}</pre>
<p>A matching digest shows the file matches the manifest downloaded with it, not where the records came from.
Each record carries its own signature, which <code>omi import</code> checks.</p>
<h2>Import into your own node</h2>
<pre>omi import {data} --manifest {manifest}</pre>
<p>Every record goes through the same checks as any other submission. Repeating an import is harmless.</p>
""".format(created=h(when(s["created_at"])), events=h(s["events"]), data=h(s["data"]), size=h(human_size(s["data_size"])),
           manifest=h(s["manifest"]), sha=h(s["sha256"]), copy=copy_button(str(s["sha256"])), bytes=h(s["bytes"]),
           verify=h(("gunzip -c %s | shasum -a 256" if gz else "shasum -a 256 %s") % s["data"] +
                    "\n# compare with \"sha256\" in %s (sha256sum works too)" % s["manifest"]))
        return self.page("Download the index", body, current="/snapshot")

    # help
    def help_download(self):
        gws = self.cfg["gateways"]
        ipfs = ("""<p>IPFS is a way to share files where each file is found by a fingerprint of its content (the CID), so
anyone who has it can pass it on. Gateway links download a file over normal HTTPS, like any other download, so no
extra software is needed. A gateway is a website run by a third party, not by this node{names}. It fetches the file
from IPFS and passes it on, and its operator can see which file you download. If a gateway is slow or fails, try
another one listed next to the file, or another method.</p>
<p>A package on IPFS is often a folder of several files, and most models need all of them. So the first link is
the whole folder as one <code>.tar</code> file (open it with your system's archive tool); the main file alone is
the second choice, and on the model page "More ways" lists every file on its own.</p>""".format(
            names=" (here: %s)" % ", ".join(h(g["name"]) for g in gws) if gws else "") if gws else
            """<p>IPFS is a way to share files where each file is found by a fingerprint of its content (the CID). This
node lists no IPFS gateways, so IPFS downloads need an IPFS app.</p>""")
        body = """<h1>How to download a model</h1>
<p class="lead">This site lists where model files can be found. It does not host or check them, and a listed
link is no guarantee the files are still available. Each model offers one or more of the methods below.</p>
<h2 id="results">From the search results</h2>
<p>In the Get column, a method name with a size, such as <q>Magnet 2.5 GB</q>, downloads at once: a magnet link
opens your BitTorrent app, an IPFS or Direct link downloads in your browser. A method name with <q>\u25be</q>
opens a short list of choices first (different packages, signers, sizes or a warning to read); pick one there.
Click the model name to see every package, its files and its details.</p>
<p><strong>Which should I try first?</strong> Magnet, if you have a BitTorrent app or are willing to install one,
especially for anything over 5 GB. Otherwise the IPFS link that downloads in your browser.</p>
<h2 id="magnet">Magnet</h2>
<p>A magnet link opens a BitTorrent app, which downloads the files from other people who share them. Install a
BitTorrent app first, for example <a href="https://www.qbittorrent.org/" rel="noopener noreferrer">qBittorrent</a>
or <a href="https://transmissionbt.com/" rel="noopener noreferrer">Transmission</a> (both free). If nothing
happens when you open a magnet link, no BitTorrent app is set up on this device. The app can take a few minutes
to find peers before the download starts, and it lets you tick only the files you need. While it downloads and
shares, other peers can see your IP address. A download only works while someone is sharing the files.</p>
<h2 id="ipfs">IPFS in the browser</h2>
{ipfs}
<h2 id="ipfs-app">IPFS app</h2>
<p>With an IPFS app such as <a href="https://docs.ipfs.tech/install/ipfs-desktop/" rel="noopener noreferrer">IPFS
Desktop</a>, use the <code>ipfs://</code> link or copy the CID into the app. The app fetches the files from other
IPFS peers, which can see your IP address. On the model page both are under "More ways", or shown directly for very
large files.</p>
<h2 id="torrent-file">Torrent file</h2>
<p>A link to a small <code>.torrent</code> file on the website named in the listing. Save it and open it in your
BitTorrent app, which then downloads the model the same way as a magnet link. A torrent file is not the model
itself.</p>
<h2 id="direct">Direct</h2>
<p>An ordinary HTTPS download from the website named in the listing. Your browser saves it like any other file.
The file at that address can change after it was listed.</p>
<h2 id="large">Sizes, times and very large files</h2>
<p>Small models are a few hundred megabytes; models people run on a laptop are often 1 to 10 GB; large ones are
50 GB or more. At 100 Mbit/s, 1 GB takes about 1.5 minutes and 10 GB about 15 minutes, if the source keeps up.
Public gateways often fail for single files over 5 GB: the page marks those links as very large. For them a
BitTorrent app or an IPFS app is more reliable, because both can pause and resume.</p>
<h2 id="check">After downloading</h2>
<p>The listing page of each package shows the SHA-256 checksum of every file, as declared by its signer. Compare
it with the file you got, for example with <code>shasum -a 256 FILE</code> (macOS, Linux) or
<code>certutil -hashfile FILE SHA256</code> (Windows). A match shows you got the files the signer listed; it does
not show that they are safe.</p>""".format(ipfs=ipfs)
        return self.page("How to download a model", body)

    # take part
    def relay_display(self):
        r = self.cfg["relay_url"]
        if r:
            return '<code class="copytext">%s</code>%s' % (h(r), copy_button(r))
        return "this operator has not published a relay address (set <code>relay_url</code>)"

    def guide_link(self, text):
        url = self.cfg["guide_url"] or self.cfg["docs_url"]
        return '<a href="%s" rel="noopener noreferrer">%s</a>' % (h(url), text) if url else text

    def run(self):
        c = self.cfg
        support = ""
        if c.get("donations"):
            support = ('<h2>Support this node</h2><p>If you cannot run a node, you can help pay for this one: '
                       '<a href="/support">donate to its operator</a>.</p>')
        body = """<h1>Run a node</h1>
<p class="lead">{omi} has no central server. The index lasts as long as independent nodes keep copies of it, so
running your own node is the most useful way to help. A node stores signed metadata only, never model files,
and you decide what it lists.</p>
<p>{guide}: with a hosting provider, with your AI agent, or by hand.</p>
{start}
{support}""".format(omi=self.omi_link(), guide=self.guide_link("How to run a node"), support=support, start=(
            """<h2>Start from this node</h2>
<p>Your node copies the index from other nodes, called peers. You can use this one: {relay}</p>
<p>Or start from a copy: <a href="/snapshot">download the index</a>.</p>""".format(
                relay=self.relay_display()) if c["relay_url"] else ""))
        return self.page("Run a node", body, current="/run")

    def connect(self):
        r = self.cfg["relay_url"]
        body = """<h1>Connect</h1>
{relay}
<h2>From your own node</h2>
<pre>omi peer add {peer}
omi sync</pre>
<p>Syncing works both ways and each side checks every record itself. Adding a peer gives it no control over your node.</p>
<h2>From other Nostr software</h2>
<p>The relay is a standard Nostr relay (NIP-01, NIP-11, NIP-77). Listings use kind 2003 (NIP-35 torrents)
and the provisional kind 7864; labels use kind 1985 (NIP-32).</p>
<h2>JSON</h2>
<p><a href="/api/search?q=">/api/search?q=...</a>, <code>/api/models</code>, <code>/api/listing/&lt;event id&gt;</code>,
<code>/api/about</code> and <code>/api/snapshot</code> return plain JSON. The whole index is also a
<a href="/snapshot">single download</a>.</p>""".format(relay=("<p>Relay address: %s</p>" % self.relay_display()) if r else "", peer=h(r or "wss://this-node.example.org"))
        return self.page("Connect", body, current="/connect")

    def support(self):
        """Donation addresses of this node's operator. Only called when donations are enabled and valid."""
        c = self.cfg
        items = []
        for d in c["donations"]:
            try:
                qr = QR.svg(d["address"], label="QR code for the %s address on %s" % (d["asset"], d["network"]))
            except QR.QRError:
                qr = ""
            items.append("""<li class="donation">
<h3>{asset} <span class="network">on {network}</span></h3>
<p class="network-warning">Send only {asset} on the {network} network to this address; anything sent on another
network may be lost.</p>
<p><code class="copytext">{addr}</code>{copy}</p>
{qr}
</li>""".format(asset=h(d["asset"]), network=h(d["network"]), addr=h(d["address"]), copy=copy_button(d["address"]),
                qr=qr))
        body = """<h1>Support this node</h1>
<p class="lead">The most useful way to help {omi} is to run a node of your own: {guide}.</p>
<h2 id="donate">Donate to this node's operator</h2>
{text}
<p>These addresses were set by this node's operator. Money sent here goes to them only, not to Open Model Index
(it has no central account) or to other nodes. Check an address through another channel you trust before sending.</p>
<ul class="donations">{items}</ul>""".format(omi=self.omi_link(), guide=self.guide_link("how to run a node"),
                                             text=("<p>%s</p>" % h(c["donate_text"])) if c["donate_text"] else "",
                                             items="".join(items))
        return self.page("Support this node", body)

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
        if d["nip11"]:
            nip_rows = "".join('<tr><th scope="row">%s</th><td>%s</td></tr>' % (k, h(v)) for k, v in (
                ("Relay name", info.get("name")),
                ("Supported NIPs", ", ".join(str(n) for n in nips) if isinstance(nips, list) else nips),
                ("Relay software", "%s %s" % (info.get("software", ""), info.get("version", "")))) if v)
        else:
            nip_rows = '<tr><th scope="row">Relay information</th><td>%s</td></tr>' % h(d["nip11_error"])
        peer_list = ""
        if "peer_urls" in d and d["peer_urls"]:
            peer_list = "<ul>%s</ul>" % "".join("<li><code>%s</code></li>" % h(u) for u in d["peer_urls"])
        body = """<h1>About</h1>
<p class="lead">A search engine for open-weight AI models that may be freely redistributed. This is an {omi} node:
it stores signed listings and labels, and links to where the files are. It never downloads, hosts or checks model
files.</p>
<h2>How to read it</h2>
<ul>
<li>Every listing and label is signed by a key. A signature shows who said something, not that it is true.</li>
<li>Only the key that signed a listing can withdraw or replace it.</li>
<li>Two packages count as the same files only when their complete file lists match, or a verifier this node trusts says so.</li>
<li>Labels from different signers can disagree. There is no overall safety rating.</li>
<li>Magnet and IPFS downloads share your IP address with other peers.</li>
</ul>
{why}
<h2>This node</h2>
<table class="facts"><tbody>
<tr><th scope="row">Name</th><td>{name}</td></tr>
<tr><th scope="row">Relay address</th><td>{relay}</td></tr>
<tr><th scope="row">Models</th><td>{models}</td></tr>
<tr><th scope="row">Listings</th><td>{listings} ({withdrawn} withdrawn, {superseded} replaced)</td></tr>
<tr><th scope="row">Labels</th><td>{labels}</td></tr>
<tr><th scope="row">Peers</th><td>{peers}{peer_list}</td></tr>
<tr><th scope="row">Index refreshed</th><td>{refreshed}</td></tr>
<tr><th scope="row">Software</th><td>{software}</td></tr>
</tbody></table>
<details><summary>Relay details</summary><table class="facts"><tbody>
{nip_rows}
<tr><th scope="row">Records not shown</th><td>{bad} (do not fit the OMI 0.2 profile, or removed by the operator)</td></tr>
</tbody></table></details>""".format(why=('<p><a href="%s" rel="noopener noreferrer">Why open weights matter</a></p>'
                     % h(self.cfg["why_url"])) if self.cfg["why_url"] else "", omi=self.omi_link(), name=h(d["name"]), relay=relay,
           nip_rows=nip_rows, models=st["models"], listings=st["listings"], withdrawn=st["withdrawn"],
           superseded=st["superseded"], labels=st["labels"], bad=st["not_indexed"], peers=d["peers"], peer_list=peer_list,
           refreshed=h(when(st["last_refresh"])), software=h(d["software"]),
           )
        return self.page("About", body, current="/about")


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
        for name, ctype in (("style.css", "text/css; charset=utf-8"), ("copy.js", "text/javascript; charset=utf-8"),
                            ("piraitebay-wordmark.svg", "image/svg+xml")):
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
            if path == "/help/download":
                return self.send(200, app.pages.help_download())
            if path in ("/help", "/help/"):
                return self.send(302, b"", extra={"Location": "/help/download"})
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
            m = re.match(r"^/(api/)?model/([a-z][a-z0-9]{0,15}/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+|(?:id|u)/[0-9a-f]{64})$", path)
            if m:
                gid = m.group(2)
                u = UPSTREAM_BY_PREFIX.get(gid.split("/", 1)[0])
                if u and u["fold_case"]:
                    gid = gid.lower()
                if not GID.match(gid):
                    return self.error(404, "No model with that id on this node.", bool(m.group(1)))
                if m.group(1):
                    g = model_group(db, gid, app.cfg["trusted"])
                    if g is None:
                        return self.error(404, "No model with that id on this node.", True)
                    return self.json(200, model_json(g))
                body = app.pages.model(db, gid)
                return self.send(200, body) if body else self.error(404, "No model with that id on this node.")
            if path == "/api/models":
                s = Search.from_params(params, page_size)
                total, hidden, keys = s.run_models(db)
                return self.json(200, {"query": s.q, "page": s.page, "page_size": s.page_size, "total": total,
                                       "hidden_withdrawn_or_superseded": hidden,
                                       "results": [model_json(g) for g in app.pages.groups(db, keys)]})
            if path == "/":
                return self.send(200, app.pages.home(db, ((params.get("get") or [""])[0])))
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
                if not app.cfg.get("donations"):
                    return self.send(302, b"", extra={"Location": "/run"})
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
