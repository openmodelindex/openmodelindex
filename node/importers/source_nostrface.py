"""NostrFace (https://nostrface.co) signed catalog to OMI records: an optional, read-only source.

NostrFace publishes signed Nostr events (kind 2003, NIP-35 style) on its own relay. This module
reads them, checks each one before using anything in it, keeps the original signed event as
evidence, and turns the ones that describe a model package into OMI records. The ingest engine then
checks every record against the upstream publisher (Hugging Face) through the same code the other
sources use, so admission is identical across sources. catalog/LICENSING.md and catalog/ADMISSION.md
(section NostrFace) hold what was verified about the relay, its key and its terms.

Status: off by default. NostrFace has not granted permission to reuse or republish its catalog, so
every NostrFace record is held automatically (admission code source-permission) until the operator
records a written grant with OMI_NOSTRFACE_PERMISSION=granted. Enabling the source
(OMI_INGEST_SOURCES) only reads; it never writes anything to any relay.

Reading (fetch_fresh): a bounded NIP-01 REQ/EOSE walk over relay.nostrface.co with nostr_read
(read-only client), for kinds 2003 and 5 by the configured authors only:
- windows newest first, paged with `until` set to the oldest second seen (inclusive, so events in
  the same second are never skipped), event-id deduplication, and a dedicated request for a second
  that holds more events than a page;
- a forward window from the newest event seen minus OVERLAP seconds, so late events are found;
- what the budget does not reach stays as pending windows in sync.json and is read on later runs;
- caps: events per run, requests (the ingest request budget), bytes, time, message size.
The relay host's robots.txt is honoured (a 4xx answer means no rules, RFC 9309).

Checks before parsing (check_event): strict JSON, the NIP-01 envelope and types, the resource limits
of SCHEMA.md section 6 (64 KiB, 256 tags, 4 KiB values and content, no control characters), kind
2003 or 5, the author policy (OMI_NOSTRFACE_AUTHORS, by default the indexer key confirmed via
NIP-05 and the NostrFace repository), the timestamp skew, the event id, then the Schnorr signature
(nak verify, as omi sync does). Valid events are stored unmodified, as the relay sent them, under
the node's state (ingest/nostrface/events); nothing else is kept.

Translation rules (convert):
- d is the upstream model id; it must be a Hugging Face repository id, and an upstream tag must name
  the same repository. revision must be a 40-hex commit. x must be a 40-hex v1 infohash; at most one
  i btmh: v2 locator.
- The fourth item of a NostrFace file tag is a BEP-52 pieces root, not a SHA-256. It is never used
  as a file hash. File SHA-256 comes only from sha256 tags keyed by path; a file without one has no
  hash in OMI (the record waits, hash-missing). Nothing missing is invented, completeness included.
- format is computed from the files (NostrFace may repeat format); params, architecture,
  quantization, title text and content are not copied. type=dataset is not listed.
- trackers and web seeds are not copied (untrusted metadata, never contacted).
- Records that relay Pirate Face (category, trackers or web seeds at pirateface.co, or content saying
  so) are rejected: Pirate Face's terms are unresolved and its robots.txt disallows its API, and a
  relay is never a way around a source's restrictions.
- NIP-09 deletions count only from the author of the deleted event (third-party deletions are
  ignored). A withdrawn record is rejected as source-withdrawn; a listing this node derived earlier
  stays as history, and `omi ingest reconcile` checks it like any other.
- The OMI listing is OMI's own statement, signed with the node's key: imported_from names
  "nostrface", and ["source", "nostrface", <event id>, <author pubkey>] cites the original event.
  It is not a re-signing of the NostrFace event.
- Publication date: Hugging Face createdAt only, never the NostrFace created_at.
"""

import hashlib
import json
import os
import sys
import time
import urllib.parse

import importer_common as C
import nostr_read as NR
import source_hf as HF
from importer_common import HEX40, HEX64, HF_REPO, ImportError_, V

ARCHIVE = "nostrface"
DEFAULT_RELAY = "wss://relay.nostrface.co"
# The NostrFace indexer key: NIP-11 pubkey of relay.nostrface.co, NIP-05 _@nostrface.co
# (https://nostrface.co/.well-known/nostr.json) and apps/web/public/.well-known/nostr.json in
# github.com/nostrface/nostrface, all checked on 2026-12-13.
INDEXER_KEY = "abab7fb1838a7aa61cedb1398107651aba219b79c5835eb0c70b58a676d46742"
SITE = "https://nostrface.co"
MODEL_PAGE = SITE + "/model/%s"
KIND_MODEL, KIND_DELETE = 2003, 5
OVERLAP = 600                 # seconds re-read before the newest event seen (late events)
MAX_WINDOWS = 20
MAX_STORE = 20000             # events kept in the evidence store
SECOND_CAP = 400              # events read for one second that holds more than a page (x MAX_MESSAGE fits the
                              # byte budget)
MAX_MESSAGE = 128 * 1024      # a relay message: the 64 KiB event limit of SCHEMA.md plus the envelope
PIECE_BLOCK = 16384           # BEP-52 leaf size: a pieces root equals the file SHA-256 only up to this size
PERMISSION_ENV = "OMI_NOSTRFACE_PERMISSION"
PERMISSION_HOLD = ("NostrFace has not granted permission to reuse or republish its catalog (catalog/ADMISSION.md, "
                   "NostrFace); every NostrFace record is held automatically until the operator records a written "
                   "grant with %s=granted" % PERMISSION_ENV)
# Sources NostrFace relays whose terms OMI has not resolved (catalog/ADMISSION.md).
RESTRICTED_RELAYS = {"pirateface": "Pirate Face"}

# Test hooks: CONNECT(url, deadline) -> context manager with req(filter, max_events); VERIFY(lines) -> bad indexes.
CONNECT = None
VERIFY = None


# ---------------------------------------------------------------- settings

def _env(name, default=None):
    return os.environ.get(name, "").strip() or default


def _num(name, default):
    try:
        v = int(_env(name, default))
    except (TypeError, ValueError):
        raise ImportError_("%s must be a whole number" % name)
    if v <= 0:
        raise ImportError_("%s must be positive" % name)
    return v


def relay_url():
    url = _env("OMI_NOSTRFACE_RELAY", DEFAULT_RELAY)
    why = NR.check_relay_url(url)
    if why:
        raise ImportError_("OMI_NOSTRFACE_RELAY: %s" % why)
    return url


def authors():
    """The author policy: OMI_NOSTRFACE_AUTHORS (hex keys, space or comma separated), else the indexer key."""
    raw = _env("OMI_NOSTRFACE_AUTHORS", INDEXER_KEY)
    out = []
    for w in raw.replace(",", " ").split():
        w = w.lower()
        if not HEX64.match(w):
            raise ImportError_("OMI_NOSTRFACE_AUTHORS: %r is not a 64-hex public key" % w[:80])
        if w not in out:
            out.append(w)
    return out


def limits():
    return {"max_events": _num("OMI_NOSTRFACE_MAX_EVENTS", 500), "page": min(_num("OMI_NOSTRFACE_PAGE", 100), 500),
            "seconds": _num("OMI_NOSTRFACE_TIME_BUDGET", 120), "max_bytes": _num("OMI_NOSTRFACE_MAX_MB", 64) << 20,
            "max_message": MAX_MESSAGE}


def permission_hold(env=None):
    """The source-level reason every record is held, or None once the operator recorded a grant."""
    env = os.environ if env is None else env
    return None if (env.get(PERMISSION_ENV) or "").strip().lower() == "granted" else PERMISSION_HOLD


def store_dir(fetcher):
    d = _env("OMI_NOSTRFACE_STORE")
    if d:
        return d
    return os.path.join(os.path.dirname(os.path.abspath(fetcher.cache_dir)), ARCHIVE)


# ---------------------------------------------------------------- files

def _write_atomic(path, data):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = "%s.tmp.%d" % (path, os.getpid())
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            v = json.load(fh)
        return v if isinstance(v, type(default)) else default
    except (OSError, ValueError):
        return default


class Store:
    """Evidence store: one file per valid event, exactly as the relay sent it, never rewritten."""

    def __init__(self, root):
        self.root = root
        self.events = os.path.join(root, "events")
        self.sync_path = os.path.join(root, "sync.json")

    def path(self, eid):
        return os.path.join(self.events, eid[:2], eid + ".json")

    def has(self, eid):
        return os.path.exists(self.path(eid))

    def count(self):
        n = 0
        for _, _, files in os.walk(self.events):
            n += sum(1 for f in files if f.endswith(".json"))
        return n

    def put(self, eid, text):
        p = self.path(eid)
        if os.path.exists(p):
            return False
        _write_atomic(p, text.encode("utf-8") + b"\n")
        return True

    def load(self):
        """Stored events (parsed), with their id checked again. Corrupt files are skipped."""
        out = []
        for root, _, files in os.walk(self.events):
            for f in sorted(files):
                if not f.endswith(".json"):
                    continue
                try:
                    with open(os.path.join(root, f), "rb") as fh:
                        ev = V.parse_event_json(fh.read().rstrip(b"\n"))
                except (OSError, ValueError):
                    continue
                if f[:-5] == ev.get("id") and event_id(ev) == ev["id"]:
                    out.append(ev)
        return out

    def sync_state(self):
        return _load(self.sync_path, {})

    def save_sync(self, st):
        _write_atomic(self.sync_path, (json.dumps(st, indent=1, sort_keys=True) + "\n").encode("utf-8"))


# ---------------------------------------------------------------- checking source events

def event_id(ev):
    s = json.dumps([0, ev["pubkey"], ev["created_at"], ev["kind"], ev["tags"], ev["content"]],
                   separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


FIELDS = {"id", "pubkey", "created_at", "kind", "tags", "content", "sig"}


def check_event(text, allowed, now=None):
    """(parsed event, None) or (None, reason) for one event text from the relay. Everything except the
    Schnorr signature (checked in batches by verify_sigs)."""
    now = int(time.time()) if now is None else now
    L = V.LIMITS
    try:
        ev = V.parse_event_json(text)
    except ValueError as e:
        return None, "malformed or oversized event (%s; SCHEMA.md section 6)" % str(e)[:120]
    if set(ev) != FIELDS:
        return None, "the event does not have exactly the NIP-01 fields"
    if not (isinstance(ev["id"], str) and HEX64.match(ev["id"])) or \
            not (isinstance(ev["pubkey"], str) and HEX64.match(ev["pubkey"])) or \
            not (isinstance(ev["sig"], str) and V.HEX128.match(ev["sig"])):
        return None, "id, pubkey or sig is not lowercase hex of the right length"
    if not V._is_int(ev["kind"]) or not V._is_int(ev["created_at"]) or not 0 <= ev["created_at"] <= V.MAX_SAFE_INT:
        return None, "kind or created_at is not an integer"
    if not isinstance(ev["content"], str) or not isinstance(ev["tags"], list):
        return None, "content or tags has the wrong type"
    if len(ev["tags"]) > L["tags"]:
        return None, "more than %d tags (SCHEMA.md section 6)" % L["tags"]
    for t in ev["tags"]:
        if not isinstance(t, list) or not t or not all(isinstance(v, str) for v in t):
            return None, "every tag must be a non-empty array of strings"
        if any(not V.valid_unicode(v) or V.utf8_len(v) > L["tag_value"] or V.has_control(v) for v in t):
            return None, "a tag value is too long or holds control characters (SCHEMA.md section 6)"
    c = ev["content"]
    if not V.valid_unicode(c) or V.has_control_text(c) or V.utf8_len(c) > L["description"]:
        return None, "content is too long or holds control characters (SCHEMA.md section 6)"
    if ev["kind"] not in (KIND_MODEL, KIND_DELETE):
        return None, "kind %d was not requested" % ev["kind"]
    if ev["pubkey"] not in allowed:
        return None, "author %s is not in the author policy" % ev["pubkey"][:16]
    if ev["created_at"] > now + V.SKEW:
        return None, "created_at is more than %d seconds in the future" % V.SKEW
    if event_id(ev) != ev["id"]:
        return None, "the event id does not match its content (NIP-01)"
    return ev, None


def verify_sigs(texts):
    """Indexes of texts whose id or Schnorr signature does not verify (nak verify, as omi sync does)."""
    if not texts:
        return set()
    if VERIFY is not None:
        return set(VERIFY(texts))
    try:
        import omi_cli as CLI
    except ImportError as e:
        raise ImportError_("cannot verify signatures: %s" % e)
    try:
        return CLI.nak_verify_many([t + "\n" for t in texts])
    except CLI.OmiError as e:
        raise ImportError_("cannot verify signatures: %s" % e)


# ---------------------------------------------------------------- robots.txt

def check_robots(fetcher, url):
    """Raise ImportError_ when the relay host's robots.txt disallows reading it. A 4xx answer (no robots.txt;
    relay.nostrface.co answers 426) means no rules (RFC 9309); a 5xx or network failure stops the read."""
    host = urllib.parse.urlsplit(url).hostname
    robots_url = "https://%s/robots.txt" % host
    try:
        data, _, _ = fetcher.get_fresh(robots_url, max_bytes=256 * 1024)
    except ImportError_ as e:
        msg = str(e)
        if msg.startswith("HTTP 4"):
            return
        raise ImportError_("robots.txt of %s cannot be read (%s); the relay is not read this run" % (host, msg[:200]))
    from source_pirateface import Robots
    path = urllib.parse.urlsplit(url).path or "/"
    if not Robots(data.decode("utf-8", errors="replace")).can_fetch("https://%s%s" % (host, path)):
        raise ImportError_("robots.txt of %s disallows %s; OMI always obeys robots.txt" % (host, path))


# ---------------------------------------------------------------- reading the relay

class _Budget:
    def __init__(self, fetcher, lim):
        self.f = fetcher
        self.lim = lim
        self.deadline = time.monotonic() + lim["seconds"]
        self.events = 0
        self.stop = None

    def request(self):
        """Count one REQ against the ingest request budget; False (and the reason) when it is used up."""
        if self.stop:
            return False
        mx = getattr(self.f, "max_requests", None)
        if mx is not None and self.f.requests >= mx:
            self.stop = "request budget"
            return False
        if self.events >= self.lim["max_events"]:
            self.stop = "event cap per run"
            return False
        if time.monotonic() >= self.deadline:
            self.stop = "time budget"
            return False
        self.f.requests += 1
        return True


def _merge_windows(ws):
    """Sort windows by until (open first) and drop exact repeats; at most MAX_WINDOWS kept."""
    seen, out = set(), []
    for w in ws:
        k = (w[0], w[1])
        if k not in seen and (w[1] is None or w[0] is None or w[0] <= w[1]):
            seen.add(k)
            out.append([w[0], w[1]])
    return out[:MAX_WINDOWS]


def sync(fetcher, store, now=None):
    """One bounded read of the relay into the store. Returns the run statistics (also kept in sync.json)."""
    now = int(time.time()) if now is None else now
    url, allowed, lim = relay_url(), authors(), limits()
    st = store.sync_state()
    if st.get("relay") != url or st.get("authors") != allowed:
        st = {"version": 1, "relay": url, "authors": allowed, "newest": None, "windows": [[None, None]]}
    stats = {"started": now, "relay": url, "authors": allowed, "requests": 0, "received": 0, "duplicates": 0,
             "already_stored": 0, "already_refused": 0, "oversized": 0, "over_cap": 0, "invalid": {}, "valid_signature": 0, "stored": 0,
             "by_kind": {}, "bytes": 0, "stopped_by": None, "error": None, "examples": []}
    check_robots(fetcher, url)
    budget = _Budget(fetcher, lim)
    windows = ([[st["newest"] - OVERLAP, None]] if st.get("newest") is not None else []) + \
        [list(w) for w in st.get("windows") or []]
    seen = {}     # id -> created_at, of verified events only
    # SHA-256 of the exact text of refused events -> reason. Keyed by the text, never by the claimed id, so a
    # forged copy can never block the genuine event with the same id.
    refused = dict(st.get("refused") or {})
    state = {"newest": st.get("newest"), "full": False, "stored_total": store.count(), "wi": 0, "cur": None}
    connect = CONNECT or (lambda u, deadline: NR.Connection(u, deadline=deadline, max_message=lim["max_message"]))

    def invalid(reason, eid=""):
        stats["invalid"][reason] = stats["invalid"].get(reason, 0) + 1
        if len(stats["examples"]) < 50:
            stats["examples"].append({"id": eid[:64] if isinstance(eid, str) else "", "reason": reason})

    def take(page):
        """Check, verify and store one page. Returns the created_at values of verified events only (for paging):
        an unverified event can neither hide a real one (ids count as seen only once verified) nor move a window."""
        good, stamps = [], []
        for text, raw in page:
            stats["received"] += 1
            stats["bytes"] += len(text)
            eid = raw.get("id") if isinstance(raw, dict) else None
            if not isinstance(eid, str):
                eid = ""
            if eid and eid in seen:
                # Read before in this run and verified: its created_at still counts for paging (a copy with
                # another created_at cannot have this id, so it moves nothing).
                stats["duplicates"] += 1
                if raw.get("created_at") == seen[eid]:
                    stamps.append(seen[eid])
                continue
            if eid and store.has(eid):
                # Verified in an earlier run. This copy's created_at counts only if it hashes to that same id.
                stats["already_stored"] += 1
                try:
                    if event_id(raw) == eid and V._is_int(raw.get("created_at")):
                        stamps.append(raw["created_at"])
                        seen[eid] = raw["created_at"]
                except (KeyError, TypeError, ValueError):
                    pass
                continue
            th = hashlib.sha256(text.encode("utf-8")).hexdigest()
            if th in refused:
                stats["already_refused"] += 1
                continue
            budget.events += 1           # the event cap counts events not read before
            ev, why = check_event(text, allowed, now)
            if why:
                invalid(why, eid)
                if "author policy" not in why:
                    refused[th] = why[:200]
                continue
            good.append((text, ev, th))
        bad = verify_sigs([t for t, _, _ in good])
        for i, (text, ev, th) in enumerate(good):
            if i in bad:
                invalid("the Schnorr signature does not verify (NIP-01)", ev["id"])
                refused[th] = "signature"
                continue
            if ev["id"] in seen:
                stats["duplicates"] += 1
                continue
            seen[ev["id"]] = ev["created_at"]
            stamps.append(ev["created_at"])
            stats["valid_signature"] += 1
            k = str(ev["kind"])
            stats["by_kind"][k] = stats["by_kind"].get(k, 0) + 1
            state["newest"] = ev["created_at"] if state["newest"] is None else max(state["newest"], ev["created_at"])
            if state["stored_total"] >= MAX_STORE:
                state["full"] = True
                continue
            if store.put(ev["id"], text):
                state["stored_total"] += 1
                stats["stored"] += 1
        return stamps

    cancel = getattr(fetcher, "cancel", None)

    def stop():
        return bool(cancel is not None and getattr(cancel, "requested", None))

    # Memory: at most page (or SECOND_CAP) x max_message of kept text per request, and the byte budget
    # bounds the whole connection (checked on every read, inside large frames too).
    per_req = max(1, min(lim["page"], lim["max_bytes"] // lim["max_message"]))
    second_cap = max(1, min(SECOND_CAP, lim["max_bytes"] // lim["max_message"]))
    rq = {"max_bytes": lim["max_bytes"], "stop": stop}

    def walk(conn):
        while state["wi"] < len(windows):
            if stop():
                budget.stop = "stop requested"
                return
            since, until = windows[state["wi"]]
            if state["cur"] is None:
                state["cur"] = until if until is not None else "open"
            cur = None if state["cur"] == "open" else state["cur"]
            if not budget.request():
                return
            flt = {"kinds": [KIND_MODEL, KIND_DELETE], "authors": allowed, "limit": per_req}
            if since is not None:
                flt["since"] = since
            if cur is not None:
                flt["until"] = cur
            res = conn.req(flt, per_req, **rq)
            stats["requests"] += 1
            stats["oversized"] += res.get("oversized", 0)
            stats["over_cap"] += res.get("over_cap", 0)
            stamps = take(res["events"])
            n = len(res["events"]) + res.get("oversized", 0) + res.get("over_cap", 0)
            if n >= per_req and not stamps:
                # A full, unverified page says nothing about older events. Keep this window for retry.
                budget.stop = "page has no verified timestamps"
                return
            if stamps and n >= per_req:
                lo = min(stamps)
                if cur is not None and lo >= cur:
                    # One second holds a whole page: read that second alone (bounded), then go below it.
                    if not budget.request():
                        return
                    res = conn.req(dict(flt, since=cur, until=cur, limit=second_cap), second_cap, **rq)
                    stats["requests"] += 1
                    take(res["events"])
                    if len(res["events"]) + res.get("oversized", 0) + res.get("over_cap", 0) >= second_cap:
                        # NIP-01 has no cursor within a second. Never silently skip events past the safe cap.
                        invalid("at least %d events in one second; backfill remains pending" % second_cap)
                        budget.stop = "same-second event cap"
                        return
                    lo = cur - 1
                if since is None or lo >= since:
                    state["cur"] = lo      # inclusive: events in the same second as the page end are read again
                    if stats["bytes"] > lim["max_bytes"]:
                        budget.stop = "byte budget"
                    continue
            # A short page (or an empty one) means the relay holds nothing more in this window.
            state["wi"] += 1
            state["cur"] = None

    try:
        with connect(url, budget.deadline) as conn:
            walk(conn)
    except NR.RelayError as e:
        msg = str(e)
        if "time budget" in msg:
            budget.stop = "time budget"
        elif "stop requested" in msg:
            budget.stop = "stop requested"
        elif "byte budget" in msg:
            budget.stop = "byte budget"
        elif stats["requests"] == 0:
            raise ImportError_("cannot read %s: %s" % (url, msg[:300]))
        else:
            stats["error"] = msg[:300]
    pending = []
    if state["wi"] < len(windows):
        since, until = windows[state["wi"]]
        cur = state["cur"]
        pending.append([since, until if cur in (None, "open") else cur])
        pending += windows[state["wi"] + 1:]
    stats["stopped_by"] = budget.stop if pending else None
    if state["full"]:
        stats["stopped_by"] = "evidence store is full (%d events)" % MAX_STORE
    if len(refused) > MAX_STORE:
        refused = dict(list(refused.items())[-MAX_STORE:])
    st.update({"newest": state["newest"], "windows": _merge_windows(pending), "last": stats, "checked_at": now,
               "refused": refused})
    stats["windows_pending"] = len(st["windows"])
    stats["complete"] = not st["windows"]
    store.save_sync(st)
    return stats


def fetch_fresh(fetcher):
    """The ingest pointer: read the relay (bounded) into the evidence store, then return the digest of the stored
    event ids as (body, meta, changed). Offline, only the store is used."""
    store = Store(store_dir(fetcher))
    prev = store.sync_state().get("digest")
    stats = None
    if not getattr(fetcher, "offline", False):
        stats = sync(fetcher, store)
    ids = sorted(f[:-5] for _, _, fs in os.walk(store.events) for f in fs if f.endswith(".json"))
    body = ("\n".join(ids) + "\n").encode("ascii")
    digest = C.sha256_hex(body)
    st = store.sync_state()
    st["digest"] = digest
    store.save_sync(st)
    return body, {"sha256": digest, "fetched_at": int(time.time()), "sync": stats}, digest != prev


def fetch(fetcher):
    return fetch_fresh(fetcher)[:2]


# ---------------------------------------------------------------- parsing kind 2003

def _tags(ev, name):
    return [t for t in ev["tags"] if t[0] == name]


def _single(ev, name, required=True):
    ts = _tags(ev, name)
    vals = {t[1] if len(t) > 1 else "" for t in ts}
    if len(vals) > 1:
        raise ImportError_("conflicting %s tags" % name)
    if not ts or not ts[0][1:] or not ts[0][1]:
        if required:
            raise ImportError_("missing %s tag" % name)
        return None
    return ts[0][1]


def relayed_from(ev):
    """The archive a NostrFace event says it relays ("pirateface", "openface"), or None."""
    cats = {t[1].strip().lower() for t in _tags(ev, "category") if len(t) > 1}
    hosts = set()
    for t in _tags(ev, "tracker") + _tags(ev, "webseed"):
        if len(t) > 1:
            try:
                hosts.add((urllib.parse.urlsplit(t[1]).hostname or "").lower())
            except ValueError:
                pass
    text = ev.get("content", "").strip().lower().replace(" ", "")
    for name in ("pirateface", "openface"):
        if name in cats or text.startswith("importedfrom" + name) or \
                any(h == name + ".co" or h.endswith("." + name + ".co") for h in hosts):
            return name
    return None


def parse(ev):
    """Fields of one kind 2003 event. Raises ImportError_ with the reason."""
    kind = _single(ev, "type", required=False) or "model"
    if kind not in ("model", "dataset"):
        raise ImportError_("unknown type %r" % kind[:40])
    repo = _single(ev, "d")
    if not HF_REPO.match(repo):
        raise ImportError_("d %r is not a Hugging Face repository id" % repo[:100])
    up = _single(ev, "upstream", required=False)
    # A dataset is excluded anyway (not-a-model), whichever upstream form it uses.
    if up is not None and kind == "model" and up.rstrip("/").lower() != ("https://huggingface.co/" + repo).lower():
        raise ImportError_("upstream URL does not name the repository of the d tag")
    rev = _single(ev, "revision", required=False) or ""
    if not HEX40.match(rev):
        raise ImportError_("revision is not a 40-hex git commit")
    xs = _tags(ev, "x")
    if len(xs) != 1 or len(xs[0]) < 2 or not HEX40.match(xs[0][1]):
        raise ImportError_("x is not exactly one 40-hex v1 infohash")
    btmh = [t[1][5:] for t in _tags(ev, "i") if len(t) > 1 and t[1].startswith("btmh:")]
    if len(btmh) > 1 or (btmh and not V.BTMH.match(btmh[0])):
        raise ImportError_("i btmh: must be one 1220-prefixed v2 multihash")
    size = V.canonical_int(_single(ev, "size"), positive=True)
    if size is None:
        raise ImportError_("size is not a positive decimal integer")
    files, seen = [], {}
    for t in _tags(ev, "file"):
        if len(t) < 3:
            raise ImportError_("file tag without a size")
        p, n = t[1], V.canonical_int(t[2])
        if V.check_file_path(p):
            raise ImportError_("unsafe or invalid file path %r" % p[:80])
        if p in seen:
            raise ImportError_("duplicate file path %r" % p[:80])
        if n is None:
            raise ImportError_("invalid size for %r" % p[:80])
        root = t[3] if len(t) > 3 and t[3] else None
        if root is not None and not HEX64.match(root):
            raise ImportError_("invalid BEP-52 pieces root for %r" % p[:80])
        # The fourth item is a BEP-52 pieces root (a Merkle root over 16 KiB blocks), never a SHA-256.
        seen[p] = {"path": p, "size": n, "sha256": "", "pieces_root": root, "role": C.role_for_path(p)}
        files.append(seen[p])
    if not files:
        raise ImportError_("no files listed")
    for t in _tags(ev, "sha256"):
        if len(t) < 3 or t[1] not in seen or not HEX64.match(t[2]):
            raise ImportError_("sha256 tag for an unlisted file or not 64 lowercase hex")
        f = seen[t[1]]
        if f["sha256"] and f["sha256"] != t[2]:
            raise ImportError_("two different sha256 tags for %r" % t[1][:80])
        if f["pieces_root"] == t[2] and f["size"] > PIECE_BLOCK:
            raise ImportError_("sha256 tag of %r repeats its BEP-52 pieces root (root and hash confused)" % t[1][:80])
        f["sha256"] = t[2]
    lic = _single(ev, "license", required=False)
    return {"id": ev["id"], "pubkey": ev["pubkey"], "created_at": ev["created_at"], "type": kind, "repo": repo,
            "rev": rev, "x": xs[0][1], "btmh": btmh[0] if btmh else None, "size": size, "files": files,
            "license": lic, "relayed": relayed_from(ev)}


def record_key(p):
    return "hf:%s@%s#nostrface:%s:btih:%s" % (p["repo"], p["rev"], p["pubkey"][:16], p["x"])


def _fileset(p):
    return sorted((f["path"], f["size"]) for f in p["files"])


def _conflict(a, b):
    """Two statements of one author about one torrent contradict each other (a missing hash is no conflict)."""
    if (a["repo"].lower(), a["rev"], a["btmh"]) != (b["repo"].lower(), b["rev"], b["btmh"]) or _fileset(a) != _fileset(b):
        return True
    ha = {f["path"]: f["sha256"] for f in a["files"] if f["sha256"]}
    return any(f["sha256"] and ha.get(f["path"], f["sha256"]) != f["sha256"] for f in b["files"])


# ---------------------------------------------------------------- records

def _license_url(repo, rev, paths):
    lic = sorted(p for p in paths if "/" not in p and p.lower().startswith(("license", "licence")))
    if lic:
        return C.hf_url(repo, rev, lic[0])
    if "README.md" in paths:
        return C.hf_url(repo, rev, "README.md")
    return C.hf_url(repo, rev)


def convert(p, fetcher, use_hf=True, small_files=False, newer=None, relay=DEFAULT_RELAY):
    """Record for one parsed event. Raises ImportError_ with the rejection reason."""
    repo, rev = p["repo"], p["rev"]
    files = [{"path": f["path"], "size": f["size"], "sha256": f["sha256"], "role": f["role"]} for f in p["files"]]
    paths = {f["path"] for f in files}
    r = C.Record(ARCHIVE, record_key(p), MODEL_PAGE % p["x"])
    r.upstream_id = "hf:" + repo
    r.revision = rev
    r.r = C.hf_url(repo, rev)
    r.x = p["x"]
    r.btmh = p["btmh"]
    r.size = p["size"]
    r.files = files
    r.size_matches_files = sum(f["size"] for f in files) == p["size"]
    r.format = C.package_format(files)
    r.created_at = p["created_at"]           # when NostrFace signed its statement; never a publication date
    r.attribution = [["source", ARCHIVE, p["id"], p["pubkey"]]]
    nf_lic = C.license_from_hf(p["license"]) if p["license"] else None
    hf_check, hf_note, up = None, None, {}
    if use_hf:
        try:
            info = HF.fetch_info(fetcher, repo, rev)
        except ImportError_ as e:
            hf_note = str(e)
        else:
            up = HF.files_of(info)
            small = {}
            if small_files:
                small, probs = HF.small_file_hashes(fetcher, repo, rev, {k: u for k, u in up.items() if k in paths})
                r.notes += probs
            hf_check = HF.compare(files, up, small)
            if not hf_check["ok"]:
                raise ImportError_("NostrFace file list disagrees with Hugging Face at %s: %s" % (
                    rev[:12], "; ".join((hf_check["mismatches"] + ["missing upstream: " + x
                                                                   for x in hf_check["missing"]])[:3])))
            extra = sorted(k for k in up if k not in paths and not k.startswith((".git/", ".huggingface/")))
            if extra:
                r.review("upstream repository has %d file(s) at this revision that the torrent does not list"
                         % len(extra))
            hf_lic = HF.license_of(info) or ("NOASSERTION", False, None)
            r.license, r.license_known = hf_lic[0], hf_lic[1]
            if nf_lic and nf_lic[0] != r.license:
                r.review("NostrFace license %r differs from Hugging Face %r" % (p["license"][:64], hf_lic[2]))
            if info.get("gated"):
                r.review("Hugging Face repository is gated (%s); access terms apply upstream" % info.get("gated"))
            r.publisher = repo.split("/")[0]
            r.base_models = HF.quantized_from(info, repo, r.format == "gguf")
            r.published = HF.published_of(info)  # Hugging Face createdAt; the NostrFace created_at is never used
            r.facts["upstream"] = "Hugging Face API %s" % HF.info_url(repo, rev)
            meta = fetcher.cached_meta(HF.info_url(repo, rev)) or {}
            hf_check["evidence"] = (HF.info_url(repo, rev), meta.get("sha256"))
            hf_check["observed_at"] = meta.get("fetched_at")
    if not r.license:
        r.license, r.license_known = nf_lic or ("NOASSERTION", False)
        r.publisher = repo.split("/")[0]
        r.review("upstream facts not checked against Hugging Face (%s); license and files are from the NostrFace "
                 "event" % (hf_note or "not requested"))
    if r.license not in C.PERMISSIVE:
        r.review("license %s is not in the importer's permissive list" % r.license)
    if newer:
        r.review("NostrFace now lists revision %s for this repository; this package is an earlier revision"
                 % newer[:12])
    r.license_url = _license_url(repo, rev, set(up) or paths)
    r.title = repo
    if V.utf8_len(r.title) > V.LIMITS["short"]:
        raise ImportError_("title longer than 256 bytes")
    # Generated from identifiers and checked facts only; NostrFace's own text is never copied.
    r.content = ("%s at revision %s: BitTorrent package of the Hugging Face repository (%d files), announced in a "
                 "signed NostrFace event (kind 2003, event %s by %s, relay %s). Upstream facts: %s. Locators: the "
                 "event's v1 infohash and v2 multihash; trackers and web seeds not copied. Imported by %s; this is "
                 "not a statement by NostrFace or by %s." % (
                     repo, rev[:12], len(files), p["id"][:16], p["pubkey"][:16], relay,
                     "Hugging Face API at this revision" if hf_check else "the NostrFace event (not checked upstream)",
                     C.IMPORTER, r.publisher))
    if hf_check and hf_check["by_sha256"] < len(files):
        r.review("upstream comparison incomplete: %d of %d files compared by SHA-256 (files without a NostrFace "
                 "sha256 tag are never given one)" % (hf_check["by_sha256"], len(files)))
    if hf_check and hf_check["by_sha256"] == len(files):
        r.claims.append({
            "claim": "origin_match", "result": "confirmed", "observed_at": hf_check.get("observed_at") or r.created_at,
            "method": ("Declared-manifest comparison by the importer: each of the %d files of this torrent (path and "
                       "size from file tags, SHA-256 from sha256 tags of NostrFace event %s, never the BEP-52 pieces "
                       "root) equals the file of the same path at Hugging Face %s revision %s, using SHA-256 from the "
                       "Hugging Face API for LFS files and SHA-256 computed from fetched small non-LFS files after "
                       "their git blob SHA-1 matched. Torrent pieces and infohashes were not checked; no weights "
                       "were downloaded." % (len(files), p["id"], repo, rev)),
            "content": "File list of this listing matches the upstream repository revision by declared hashes.",
            "evidence": [tuple(x for x in hf_check["evidence"] if x)]})
    else:
        r.claims.append({
            "claim": "origin_match", "result": "unknown", "observed_at": r.created_at,
            "method": ("Relays a NostrFace statement without fully checking it: signed event %s by %s says this "
                       "torrent packs Hugging Face %s at revision %s. The signature was verified; the files were not "
                       "all compared with the upstream repository and the torrent was not downloaded." % (
                           p["id"], p["pubkey"], repo, rev)),
            "content": "Archive claim relayed, not verified by the importer. Not a publisher signature.",
            "evidence": [(MODEL_PAGE % p["x"],)]})
    pickles = sorted(f["path"] for f in files if f["path"].lower().endswith(C.PICKLE_EXT))
    if pickles:
        r.claims.append({
            "claim": "security_warning", "result": "confirmed", "observed_at": r.created_at,
            "method": ("Declared file list check by the importer: %d file(s) use formats that can carry Python "
                       "pickle code (%s). File contents were not inspected." % (
                           len(pickles), ", ".join(pickles[:5]) + (" ..." if len(pickles) > 5 else ""))),
            "content": "Package declares pickle-capable files; loading them can run code."})
    return r


def current(events, allowed):
    """Split stored events into what the source offers now. Returns (offers, rejects): offers are
    (parsed, newer revision or None) for the newest live statement per author and torrent; rejects are
    dicts like omi_import_archive.gather's. Signers are never merged: each record comes from one event."""
    by_id = {e["id"]: e for e in events if e.get("pubkey") in allowed}
    deleted = {}
    for e in by_id.values():
        if e["kind"] != KIND_DELETE:
            continue
        for t in _tags(e, "e"):
            tgt = by_id.get(t[1]) if len(t) > 1 else None
            # NIP-09: only the author of an event can delete it; anyone else's deletion is ignored.
            if tgt is not None and tgt["pubkey"] == e["pubkey"] and tgt["kind"] == KIND_MODEL:
                deleted[tgt["id"]] = e["id"]
    rejects, groups = [], {}
    order = {pk: i for i, pk in enumerate(allowed)}
    for e in sorted(by_id.values(), key=lambda e: (order[e["pubkey"]], -e["created_at"], e["id"])):
        if e["kind"] != KIND_MODEL:
            continue
        try:
            p = parse(e)
        except ImportError_ as ex:
            rejects.append({"source": ARCHIVE, "id": "event:%s" % e["id"][:16], "reason": "event %s: %s" % (
                e["id"][:16], ex)})
            continue
        key = record_key(p)
        if p["relayed"] in RESTRICTED_RELAYS:
            rejects.append({"source": ARCHIVE, "id": key, "reason": "the NostrFace event relays %s, whose terms "
                            "OMI has not resolved; a relay is not used to work around a source's restrictions" % (
                                RESTRICTED_RELAYS[p["relayed"]])})
            continue
        if p["type"] == "dataset":
            rejects.append({"source": ARCHIVE, "id": key, "reason": "type dataset is not a model"})
            continue
        groups.setdefault((p["pubkey"], p["x"]), []).append(p)
    offers = []
    newest_rev = {}
    for (pk, _x), ps in groups.items():
        live = [p for p in ps if p["id"] not in deleted]
        key = record_key(ps[0])
        if not live:
            rejects.append({"source": ARCHIVE, "id": key, "reason": "withdrawn by its NostrFace author (NIP-09 "
                            "deletion %s of event %s)" % (deleted[ps[0]["id"]][:16], ps[0]["id"][:16])})
            continue
        if any(_conflict(live[0], q) for q in live[1:]):
            rejects.append({"source": ARCHIVE, "id": record_key(live[0]), "reason": "contradictory statements: the "
                            "NostrFace author published conflicting file lists or identifiers for torrent %s" % _x})
            continue
        offers.append(live[0])
        k = (pk, live[0]["repo"].lower())
        if k not in newest_rev or live[0]["created_at"] > newest_rev[k][0]:
            newest_rev[k] = (live[0]["created_at"], live[0]["rev"])
    out = []
    for p in sorted(offers, key=lambda p: (order[p["pubkey"]], record_key(p))):   # the first configured author first
        n = newest_rev[(p["pubkey"], p["repo"].lower())]
        out.append((p, n[1] if n[1] != p["rev"] else None))
    return out, rejects


def gather(fetcher, use_hf=True, small_files=False, selection=None):
    """Yield ("ok", Record) or ("reject", dict) like omi_import_archive.gather, from the evidence store
    (fetch_fresh reads the relay). selection: repository ids to convert, or None for all."""
    allowed = authors()
    store = Store(store_dir(fetcher))
    offers, rejects = current(store.load(), allowed)
    if selection is None:
        for rj in rejects:
            yield "reject", rj
        for ex in (store.sync_state().get("last") or {}).get("examples", []):
            yield "reject", {"source": ARCHIVE, "id": "event:%s" % (ex.get("id") or "?")[:16],
                             "reason": "relay event refused: %s" % ex.get("reason")}
    relay = relay_url()
    for p, newer in offers:
        if selection is not None and p["repo"] not in selection:
            continue
        try:
            yield "ok", convert(p, fetcher, use_hf=use_hf, small_files=small_files, newer=newer, relay=relay)
        except ImportError_ as e:
            yield "reject", {"source": ARCHIVE, "id": "%s@%s" % (p["repo"], p["rev"][:12]), "reason": str(e)}


# ---------------------------------------------------------------- command line

def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="NostrFace source: show the evidence store and the last relay read")
    ap.add_argument("command", choices=["status"])
    ap.add_argument("--store", required=True, help="the evidence store (a node's ingest/nostrface)")
    a = ap.parse_args(argv)
    store = Store(a.store)
    st = store.sync_state()
    print(json.dumps({"events_stored": store.count(), "relay": st.get("relay"), "authors": st.get("authors"),
                      "newest": st.get("newest"), "windows_pending": st.get("windows"),
                      "permission": permission_hold() or "granted by the operator", "last": st.get("last")},
                     indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
