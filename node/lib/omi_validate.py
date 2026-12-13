"""OMI pilot draft 0.2 event validation (SCHEMA.md).

Python standard library only. This module checks the OMI profile: kinds,
marker, tag grammar, locators, file entries, labels and size limits. It does
NOT verify NIP-01 ids or signatures; the relay (strfry) does that on every
WebSocket and sync path, and `nak verify` is used for offline checks.

    errors = validate_event(event_dict)     # [] means valid
    event = parse_event_json(text)          # strict JSON, rejects duplicate keys

Every function here must accept arbitrary hostile input without raising
anything other than the documented ValueError (parse_event_json, parse_cid,
cidv0_to_v1). validate_event and the derived views never raise.
"""

import base64
import json
import re
import time
import urllib.parse

PROFILE_MARKER = "omi-v0.2"
NAMESPACE = "org.openmodelindex"
KIND_TORRENT = 2003
KIND_LISTING = 7864  # provisional, see SCHEMA.md section 1
KIND_LABEL = 1985
KINDS = {KIND_TORRENT, KIND_LISTING, KIND_LABEL}

LIMITS = {
    "event_bytes": 64 * 1024,
    "tags": 256,
    "short": 256,        # UTF-8 bytes for labels such as title, license, claim
    "description": 4096,  # content of listings and labels
    "uri": 4096,
    "tag_value": 4096,
    "json_depth": 8,     # an event needs 3 (object, tags array, tag array)
}

MAX_SAFE_INT = 2 ** 53 - 1
HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
HEX128 = re.compile(r"^[0-9a-f]{128}$")
BTMH = re.compile(r"^1220[0-9a-f]{64}$")
CANON_INT = re.compile(r"^(0|[1-9][0-9]*)$")

LISTING_REQUIRED = ["title", "publisher", "r", "revision", "license", "license_url", "format", "size"]
LISTING_OPTIONAL_SINGLETONS = ["quantization", "architecture", "params", "manifest", "files_complete"]
SHORT_TAGS = {"title", "publisher", "revision", "license", "format", "quantization", "architecture"}
CLAIMS = {"origin_match", "publisher_confirmation", "redistribution_permission", "locator_availability",
          "security_warning", "package_equivalence", "withdrawn"}
RESULTS = {"confirmed", "rejected", "unknown"}
# Bounded future timestamp skew (SCHEMA.md section 6), also the tolerance for a listing's published date.
SKEW = 900


# ---------------------------------------------------------------- strict JSON

class DuplicateKey(ValueError):
    pass


def _no_duplicates(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise DuplicateKey("duplicate JSON key: %r" % k[:64])
        out[k] = v
    return out


def _reject_constant(c):
    raise ValueError("invalid constant " + c)


def json_depth(value):
    """Nesting depth of a parsed JSON value (1 for a flat object or array, 0 for a scalar).

    Iterative, so it is safe on hostile input of any shape.
    """
    deepest = 0
    stack = [(value, 1)]
    while stack:
        v, d = stack.pop()
        if isinstance(v, dict):
            v = list(v.values())
        elif not isinstance(v, list):
            continue
        if d > deepest:
            deepest = d
        stack.extend((c, d + 1) for c in v if isinstance(c, (dict, list)))
    return deepest


def parse_event_json(text, max_bytes=LIMITS["event_bytes"], max_depth=LIMITS["json_depth"]):
    """Parse one serialized event strictly. Raises ValueError with a reason."""
    if isinstance(text, (bytes, bytearray)):
        if len(text) > max_bytes:
            raise ValueError("event exceeds %d bytes" % max_bytes)
        text = bytes(text).decode("utf-8")  # UnicodeDecodeError is a ValueError
    elif not isinstance(text, str):
        raise ValueError("event text must be str or bytes")
    elif len(text) > max_bytes or len(text.encode("utf-8", "surrogatepass")) > max_bytes:
        raise ValueError("event exceeds %d bytes" % max_bytes)
    try:
        ev = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_reject_constant)
    except DuplicateKey:
        raise
    except RecursionError:
        raise ValueError("JSON nested too deeply")
    except ValueError as e:
        raise ValueError("invalid JSON: %s" % str(e)[:200])
    if not isinstance(ev, dict):
        raise ValueError("event is not a JSON object")
    if json_depth(ev) > max_depth:
        raise ValueError("JSON nested deeper than %d levels" % max_depth)
    return ev


# ---------------------------------------------------------------- primitives

def utf8_len(s):
    return len(s.encode("utf-8", "surrogatepass"))


def valid_unicode(s):
    """False if s contains an unpaired surrogate (not representable in UTF-8)."""
    try:
        s.encode("utf-8")
        return True
    except UnicodeEncodeError:
        return False


# Bidirectional formatting characters can disguise text (e.g. reversed file names).
BIDI = set("‎‏‪‫‬‭‮⁦⁧⁨⁩")


def has_control(s):
    """C0, DEL, C1 controls or bidi formatting characters."""
    return any(ord(c) < 0x20 or 0x7f <= ord(c) <= 0x9f or c in BIDI for c in s)


def has_control_text(s):
    """Like has_control, but allows newline and tab (multi-line descriptions)."""
    return has_control(s.replace("\n", "").replace("\t", ""))


def canonical_int(s, positive=False):
    if not isinstance(s, str) or len(s) > 16 or not CANON_INT.match(s):
        return None
    n = int(s)
    if n > MAX_SAFE_INT or (positive and n == 0):
        return None
    return n


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def check_https(url):
    """Return None if url is an acceptable https URL, else a reason.

    The node never fetches these URLs; the check only decides what may be
    stored and displayed as a link.
    """
    if not isinstance(url, str) or not url:
        return "empty URL"
    if utf8_len(url) > LIMITS["uri"]:
        return "URL too long"
    if not valid_unicode(url) or has_control(url) or " " in url or "\\" in url:
        return "URL contains whitespace, backslash or control characters"
    try:
        p = urllib.parse.urlsplit(url)
        port = p.port  # raises on invalid port
        host = p.hostname
    except ValueError as e:
        return "unparseable URL (%s)" % str(e)[:100]
    if p.scheme != "https":
        return "URL scheme must be https"
    if not host:
        return "URL has no host"
    if p.username is not None or p.password is not None or "@" in p.netloc:
        return "URL must not contain credentials"
    if port is not None and not (0 < port < 65536):
        return "URL port out of range"
    return None


def _varint(buf, i):
    """Unsigned varint as used by multiformats: at most 9 bytes, minimally encoded."""
    n = shift = 0
    start = i
    while True:
        if i >= len(buf):
            raise ValueError("truncated varint")
        if i - start >= 9:
            raise ValueError("varint longer than 9 bytes")
        b = buf[i]
        i += 1
        n |= (b & 0x7F) << shift
        if not b & 0x80:
            if b == 0 and i - start > 1:
                raise ValueError("varint not minimally encoded")
            return n, i
        shift += 7


def parse_cid(s):
    """Parse a CIDv1 in canonical lowercase base32 ('b' multibase prefix).

    Returns (codec, multihash_code, digest_len). Raises ValueError otherwise.
    This is deliberately narrow: SCHEMA.md requires publication as CIDv1
    base32, so CIDv0 (Qm...) and other bases are rejected rather than normalized.
    """
    if not isinstance(s, str) or len(s) < 10 or len(s) > 200:
        raise ValueError("CID length out of range")
    if s.startswith("Qm"):
        raise ValueError("CIDv0 not accepted; publish as CIDv1 base32")
    if s[0] != "b" or not re.match(r"^b[a-z2-7]+$", s):
        raise ValueError("CID must be CIDv1 in lowercase base32 (b...)")
    body = s[1:].upper()
    if len(body) % 8 in (1, 3, 6):
        raise ValueError("invalid base32 length")
    pad = "=" * (-len(body) % 8)
    try:
        raw = base64.b32decode(body + pad)
    except Exception:
        raise ValueError("invalid base32")
    if base64.b32encode(raw).decode().rstrip("=").lower() != s[1:]:
        raise ValueError("non-canonical base32 encoding")
    version, i = _varint(raw, 0)
    if version != 1:
        raise ValueError("CID version must be 1")
    codec, i = _varint(raw, i)
    mh_code, i = _varint(raw, i)
    mh_len, i = _varint(raw, i)
    if len(raw) - i != mh_len:
        raise ValueError("multihash length mismatch")
    if mh_code == 0x12 and mh_len != 32:
        raise ValueError("sha2-256 multihash must be 32 bytes")
    if mh_len == 0:
        raise ValueError("empty multihash digest")
    return codec, mh_code, mh_len


_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def cidv0_to_v1(s):
    """Convert a CIDv0 (Qm..., dag-pb sha2-256) to canonical CIDv1 base32.

    Used only by publishing tools (SCHEMA.md: normalize on publication).
    Admission never converts; it accepts only CIDv1 base32.
    """
    if not (isinstance(s, str) and len(s) == 46 and s.startswith("Qm") and all(c in _B58 for c in s)):
        raise ValueError("not a CIDv0")
    n = 0
    for c in s:
        n = n * 58 + _B58.index(c)
    try:
        raw = n.to_bytes(34, "big")
    except OverflowError:
        raise ValueError("CIDv0 decodes to more than 34 bytes")
    if raw[:2] != b"\x12\x20":
        raise ValueError("CIDv0 must be a sha2-256 multihash")
    cid = "b" + base64.b32encode(b"\x01\x70" + raw).decode().rstrip("=").lower()
    parse_cid(cid)
    return cid


def check_ipfs_uri(uri):
    if not isinstance(uri, str) or not uri.startswith("ipfs://"):
        return "not an ipfs:// URI"
    if utf8_len(uri) > LIMITS["uri"]:
        return "URI too long"
    rest = uri[len("ipfs://"):]
    cid, _, path = rest.partition("/")
    try:
        parse_cid(cid)
    except ValueError as e:
        return "invalid CID: %s" % e
    if path and (not valid_unicode(path) or has_control(path) or " " in path or "\\" in path
                 or ".." in path.split("/")):
        return "unsafe ipfs path"
    return None


def check_file_path(p):
    if not isinstance(p, str) or not p or utf8_len(p) > LIMITS["tag_value"]:
        return "empty or too long"
    if p.startswith("/") or "\\" in p or has_control(p) or not valid_unicode(p):
        return "absolute path, backslash or control character"
    parts = p.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return "empty, '.' or '..' path segment"
    return None


# ---------------------------------------------------------------- validation

def _tags_named(tags, name):
    return [t for t in tags if isinstance(t, list) and t and t[0] == name]


def _singleton(tags, name, errors, required):
    found = _tags_named(tags, name)
    if len(found) > 1:
        errors.append("duplicate singleton tag %r" % name)
        return None
    if not found:
        if required:
            errors.append("missing required tag %r" % name)
        return None
    t = found[0]
    if len(t) < 2 or t[1] == "":
        errors.append("tag %r has no value" % name)
        return None
    return t


def _common(ev, errors, template=False):
    for field, typ in (("id", str), ("pubkey", str), ("sig", str), ("content", str), ("tags", list)):
        if field in ev and not isinstance(ev[field], typ):
            errors.append("field %r has wrong type" % field)
    if not _is_int(ev.get("kind")):
        errors.append("kind must be an integer")
        return False
    if template and "created_at" not in ev:
        pass
    elif not _is_int(ev.get("created_at")) or not 0 <= ev["created_at"] <= MAX_SAFE_INT:
        errors.append("created_at must be an integer from 0 to 2^53-1")
    if not template:
        for field in ("id", "pubkey", "sig"):
            if field not in ev:
                errors.append("missing field %r" % field)
    if "id" in ev and not (isinstance(ev["id"], str) and HEX64.match(ev["id"])):
        errors.append("id must be 64 lowercase hex")
    if "pubkey" in ev and not (isinstance(ev["pubkey"], str) and HEX64.match(ev["pubkey"])):
        errors.append("pubkey must be 64 lowercase hex")
    if "sig" in ev and not (isinstance(ev["sig"], str) and HEX128.match(ev["sig"])):
        errors.append("sig must be 128 lowercase hex")
    tags = ev.get("tags")
    if not isinstance(tags, list):
        errors.append("tags must be an array")
        return False
    if len(tags) > LIMITS["tags"]:
        errors.append("more than %d tags" % LIMITS["tags"])
    for t in tags:
        if not isinstance(t, list) or not t or not all(isinstance(v, str) for v in t):
            errors.append("every tag must be a non-empty array of strings")
            return False
        if not all(valid_unicode(v) for v in t):
            errors.append("tag contains invalid Unicode (unpaired surrogate)")
            return False
        if any(utf8_len(v) > LIMITS["tag_value"] for v in t):
            errors.append("tag value longer than %d bytes" % LIMITS["tag_value"])
            return False
        if any(has_control(v) for v in t):
            errors.append("tag %r contains control or bidi formatting characters" % t[0][:32])
            return False
    if ev["kind"] not in KINDS:
        errors.append("kind %d is not in the OMI 0.2 profile" % ev["kind"])
        return False
    markers = [t for t in tags if t[0] == "t" and len(t) > 1 and t[1] == PROFILE_MARKER]
    if len(markers) != 1:
        errors.append('exactly one ["t","%s"] marker required (found %d)' % (PROFILE_MARKER, len(markers)))
    if _tags_named(tags, "expiration"):
        errors.append("expiration tags (NIP-40) are not accepted")
    content = ev.get("content", "")
    if not isinstance(content, str):
        return False
    if not valid_unicode(content):
        errors.append("content contains invalid Unicode (unpaired surrogate)")
        return False
    if has_control_text(content):
        errors.append("content contains control or bidi formatting characters")
    if utf8_len(content) > LIMITS["description"]:
        errors.append("content longer than %d bytes" % LIMITS["description"])
    return True


def _listing(ev, errors):
    tags = ev["tags"]
    vals = {}
    for name in LISTING_REQUIRED:
        t = _singleton(tags, name, errors, required=True)
        if t:
            vals[name] = t[1]
    for name in LISTING_OPTIONAL_SINGLETONS:
        t = _singleton(tags, name, errors, required=False)
        if t:
            vals[name] = t
    for name in SHORT_TAGS:
        for t in _tags_named(tags, name):
            if len(t) > 1 and utf8_len(t[1]) > LIMITS["short"]:
                errors.append("tag %r longer than %d bytes" % (name, LIMITS["short"]))
    for name in ("r", "license_url"):
        if name in vals:
            why = check_https(vals[name])
            if why:
                errors.append("%s: %s" % (name, why))
    size = canonical_int(vals["size"], positive=True) if "size" in vals else None
    if "size" in vals and size is None:
        errors.append("size must be a positive canonical decimal integer")
    if "params" in vals and canonical_int(vals["params"][1], positive=True) is None:
        errors.append("params must be a positive canonical decimal integer")
    if "files_complete" in vals and vals["files_complete"][1] not in ("true", "false"):
        errors.append('files_complete must be "true" or "false"')
    if "manifest" in vals:
        m = vals["manifest"]
        if len(m) < 3 or not HEX64.match(m[1]):
            errors.append("manifest tag needs a lowercase sha256 and a URI")
        elif m[2].startswith("ipfs://"):
            why = check_ipfs_uri(m[2])
            if why:
                errors.append("manifest: %s" % why)
        else:
            why = check_https(m[2])
            if why:
                errors.append("manifest: %s" % why)

    # supersedes: at most one, well formed
    sup = [t for t in _tags_named(tags, "e") if len(t) >= 4 and t[3] == "supersedes"]
    if len(sup) > 1:
        errors.append("at most one supersedes e tag")
    for t in sup:
        if not HEX64.match(t[1]):
            errors.append("supersedes target must be a 64 hex event id")

    # locators
    xs = _tags_named(tags, "x")
    if ev["kind"] == KIND_TORRENT:
        if len(xs) != 1:
            errors.append("kind 2003 requires exactly one x (v1 infohash) tag")
        elif len(xs[0]) < 2 or not HEX40.match(xs[0][1]):
            errors.append("x must be exactly 40 lowercase hex characters")
    elif xs:
        errors.append("x tags are forbidden on kind 7864; use kind 2003 for v1 torrents")
    btmh, ipfs = [], []
    for t in _tags_named(tags, "i"):
        if len(t) < 2:
            errors.append("empty i tag")
            continue
        v = t[1]
        if v.startswith("btmh:"):
            btmh.append(v)
            if not BTMH.match(v[5:]):
                errors.append("btmh must be 1220 followed by 64 lowercase hex")
        elif v.startswith("ipfs:"):
            ipfs.append(v)
            try:
                parse_cid(v[5:])
            except ValueError as e:
                errors.append("ipfs locator: %s" % e)
        elif v.startswith("sha256:"):
            if not HEX64.match(v[7:]):
                errors.append("sha256 index tag must be 64 lowercase hex")
    if len(btmh) > 1:
        errors.append("at most one btmh locator")
    downloads = _tags_named(tags, "download")
    for t in downloads:
        why = check_https(t[1]) if len(t) > 1 else "empty"
        if why:
            errors.append("download: %s" % why)
    if ev["kind"] == KIND_LISTING and not (btmh or ipfs or downloads):
        errors.append("kind 7864 needs at least one locator (i btmh:, i ipfs: or download)")

    # files
    paths, total, digests, weight_digests, all_have_digest = set(), 0, set(), set(), True
    files = _tags_named(tags, "file")
    for t in files:
        if len(t) < 3:
            errors.append("file tag needs path and size")
            continue
        why = check_file_path(t[1])
        if why:
            errors.append("file path %r: %s" % (t[1][:80], why))
        if t[1] in paths:
            errors.append("duplicate file path %r" % t[1][:80])
        paths.add(t[1])
        n = canonical_int(t[2])
        if n is None:
            errors.append("file size must be a canonical decimal integer")
        else:
            total += n
        if len(t) >= 4 and t[3] != "":
            if not HEX64.match(t[3]):
                errors.append("file sha256 must be 64 lowercase hex")
            digests.add(t[3])
            role = t[4] if len(t) >= 5 else ""
            if role in ("", "weights"):
                weight_digests.add(t[3])
        else:
            all_have_digest = False
        if len(t) >= 5 and utf8_len(t[4]) > LIMITS["short"]:
            errors.append("file role too long")
    if digests:
        for t in _tags_named(tags, "i"):
            if len(t) > 1 and t[1].startswith("sha256:") and t[1][7:] not in weight_digests:
                errors.append("i sha256 tag does not match any inline weight file digest")
    if "files_complete" in vals and vals["files_complete"][1] == "true":
        if not files:
            errors.append("files_complete=true requires file tags")
        elif not all_have_digest:
            errors.append("files_complete=true requires a sha256 for every file")
        elif size is not None and total != size:
            errors.append("files_complete=true but file sizes sum to %d, not size %d" % (total, size))


def _label(ev, errors):
    tags = ev["tags"]
    Ls = _tags_named(tags, "L")
    if len(Ls) != 1 or len(Ls[0]) < 2 or Ls[0][1] != NAMESPACE:
        errors.append('exactly one ["L","%s"] required' % NAMESPACE)
    ls = _tags_named(tags, "l")
    if len(ls) != 1 or len(ls[0]) < 3 or ls[0][2] != NAMESPACE:
        errors.append('exactly one ["l", claim, "%s"] required' % NAMESPACE)
        claim = None
    else:
        claim = ls[0][1]
        if claim not in CLAIMS:
            errors.append("unknown claim %r" % claim[:64])
    targets = [t[1] for t in _tags_named(tags, "e") if len(t) > 1]
    for tid in targets:
        if not HEX64.match(tid):
            errors.append("e target must be a 64 hex event id")
    want = 2 if claim == "package_equivalence" else 1
    if len(targets) != want or len(set(targets)) != want:
        errors.append("claim %s needs exactly %d distinct e target(s)" % (claim, want))
    r = _singleton(tags, "result", errors, required=True)
    if r and r[1] not in RESULTS:
        errors.append("result must be confirmed, rejected or unknown")
    o = _singleton(tags, "observed_at", errors, required=True)
    if o and canonical_int(o[1]) is None:
        errors.append("observed_at must be canonical unix seconds")
    m = _singleton(tags, "method", errors, required=True)
    if m and utf8_len(m[1]) > LIMITS["description"]:
        errors.append("method too long")
    for t in _tags_named(tags, "evidence"):
        if len(t) < 2:
            errors.append("evidence needs a URI")
            continue
        why = check_ipfs_uri(t[1]) if t[1].startswith("ipfs://") else check_https(t[1])
        if why:
            errors.append("evidence: %s" % why)
        if len(t) >= 3 and t[2] and not HEX64.match(t[2]):
            errors.append("evidence digest must be 64 lowercase hex")
    if claim == "locator_availability":
        loc = _singleton(tags, "locator", errors, required=True)
        if loc and not valid_locator(loc[1]):
            errors.append("locator must be urn:btih:<40 hex>, urn:btmh:1220<64 hex>, ipfs://CID or an https URL")
    if claim == "withdrawn" and r and r[1] != "confirmed":
        errors.append("withdrawn requires result confirmed")


def valid_locator(v):
    if not isinstance(v, str):
        return False
    if v.startswith("urn:btih:"):
        return bool(HEX40.match(v[9:]))
    if v.startswith("urn:btmh:"):
        return bool(BTMH.match(v[9:]))
    if v.startswith("ipfs://"):
        return check_ipfs_uri(v) is None
    return check_https(v) is None


def validate_event(ev, template=False):
    """Return a list of human-readable problems; empty means the event fits the profile.

    template=True checks an unsigned template (no id, pubkey or sig; created_at optional).
    """
    errors = []
    if not isinstance(ev, dict):
        return ["event is not an object"]
    if not _common(ev, errors, template):
        return errors
    if ev["kind"] in (KIND_TORRENT, KIND_LISTING):
        _listing(ev, errors)
        if template:
            errors += published_problems(ev)
    else:
        _label(ev, errors)
    try:
        size = len(json.dumps(ev, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if size > LIMITS["event_bytes"]:
            errors.append("serialized event exceeds %d bytes" % LIMITS["event_bytes"])
    except (TypeError, ValueError, RecursionError):
        errors.append("event cannot be serialized")
    return errors


# ---------------------------------------------------------------- derived views
# These accept unvalidated events too (they skip malformed tags instead of raising).

def _tags(ev):
    tags = ev.get("tags") if isinstance(ev, dict) else None
    if not isinstance(tags, list):
        return []
    return [t for t in tags if isinstance(t, list) and t and all(isinstance(v, str) for v in t)]


def tag_value(ev, name):
    for t in _tags(ev):
        if t[0] == name and len(t) > 1:
            return t[1]
    return None


def locators(ev):
    """Display-safe locators constructed only from validated identifiers."""
    out = []
    x = tag_value(ev, "x") if isinstance(ev, dict) and ev.get("kind") == KIND_TORRENT else None
    btmh = None
    for t in _tags(ev):
        if t[0] == "i" and len(t) > 1 and t[1].startswith("btmh:") and BTMH.match(t[1][5:]):
            btmh = t[1][5:]
    topics = []
    if x and HEX40.match(x):
        topics.append("xt=urn:btih:" + x)
    if btmh:
        topics.append("xt=urn:btmh:" + btmh)
    if topics:
        out.append("magnet:?" + "&".join(topics))
    for t in _tags(ev):
        if t[0] == "i" and len(t) > 1 and t[1].startswith("ipfs:"):
            try:
                parse_cid(t[1][5:])
                out.append("ipfs://" + t[1][5:])
            except ValueError:
                pass
        elif t[0] == "download" and len(t) > 1 and check_https(t[1]) is None:
            out.append(t[1])
    return out


def published_problems(ev):
    """Grammar of the optional ["published", unix_seconds, basis] tag (SCHEMA.md section 2).

    Checked on templates only, so signing tools never emit a bad value. A signed event with a malformed,
    duplicate or implausible published tag stays valid: published_at() then reports the date as unknown.
    """
    found = [t for t in _tags(ev) if t[0] == "published"]
    if not found:
        return []
    if len(found) > 1:
        return ["duplicate singleton tag 'published'"]
    t = found[0]
    out = []
    if len(t) < 2 or canonical_int(t[1], positive=True) is None:
        out.append("published must be a positive canonical decimal integer (unix seconds)")
    if len(t) > 2 and (utf8_len(t[2]) > LIMITS["short"] or has_control(t[2])):
        out.append("published basis longer than %d bytes or with control characters" % LIMITS["short"])
    return out


def published_at(ev, now=None):
    """The listing's claimed upstream publication time in unix seconds, or None when unknown.

    Unknown when the tag is absent, repeated, not a positive canonical integer, or later than the event's own
    created_at or the current time by more than SKEW (a date after signing cannot be a publication date).
    Never derived from created_at: that is when the statement was signed, not when the model was published.
    """
    found = [t for t in _tags(ev) if t[0] == "published"]
    if len(found) != 1 or len(found[0]) < 2:
        return None
    n = canonical_int(found[0][1], positive=True)
    if n is None:
        return None
    limit = (time.time() if now is None else now) + SKEW
    created = ev.get("created_at") if isinstance(ev, dict) else None
    if _is_int(created):
        limit = min(limit, created + SKEW)
    return n if n <= limit else None


def published_basis(ev):
    """The basis text of a published tag (what upstream field the date came from), or ""."""
    if published_at(ev) is None:
        return ""
    t = next(t for t in _tags(ev) if t[0] == "published")
    return t[2] if len(t) > 2 and not has_control(t[2]) else ""


def file_tuples(ev):
    """Set of (path, size, sha256) for complete-manifest comparison, or None if not complete."""
    if tag_value(ev, "files_complete") != "true":
        return None
    out = set()
    for t in _tags(ev):
        if t[0] == "file" and len(t) >= 4:
            out.add((t[1], t[2], t[3]))
    return frozenset(out)


def weight_digests(ev):
    out = set()
    for t in _tags(ev):
        if t[0] == "file" and len(t) >= 4 and t[3] and (len(t) < 5 or t[4] in ("", "weights")):
            out.add(t[3])
        if t[0] == "i" and len(t) > 1 and t[1].startswith("sha256:"):
            out.add(t[1][7:])
    return out
