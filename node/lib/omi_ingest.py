"""omi ingest: opt-in scheduled catalog import for an OMI node (Python 3.8+ standard library only).

    omi ingest run [--mode review|publish] [--source S ...] [--auto-publish S ...] [--offline] [--json]
                   [--quiet] [--wait]
    omi ingest status [--json]
    omi ingest review [--json] [--limit N] [--reason R]
    omi ingest approve KEY... [--publish-now]
    omi ingest reject KEY... [--note TEXT]
    omi ingest labels [--json] [--publish] [--offline] [--quiet] [--wait]
    omi ingest deferred [--json] [--limit N] [--reason R]
    omi ingest reconcile [--apply] [--withdraw-invalid] [--offline] [--json] [--quiet] [--wait]
    omi ingest stop [--timeout SECONDS]

Long commands report progress on stderr (omi_progress.py): one updating line on a terminal, plain
timestamped lines otherwise; --quiet or OMI_PROGRESS=off turns it off, and stdout keeps only the
result (pure JSON with --json). Ctrl+C (SIGINT) or SIGTERM stops a run at its next safe point:
completed sources, caches and staged batches are kept, and the next run continues from there
without publishing anything twice. Exit status 130 (SIGINT) or 143 (SIGTERM).

Admission follows objective rules that are the same for every source (omi_admission.py,
catalog/ADMISSION.md): records are admitted, deferred (missing evidence; retried automatically
with backoff) or rejected (invalid, unsafe, conflicting, duplicate, or actually access-restricted).
Public Pirate Face factual metadata is eligible by default; catalog/ADMISSION.md records policy.

One run goes through separate stages:

1. discover: fetch the mutable source pointers fresh (the 6529-ai `commits/main` answer from the
   GitHub API, the OpenFace catalog with a conditional GET). Files at a full commit or revision
   are immutable and served from the bounded cache once fetched.
2. convert and validate: the archive importers in node/importers (gather, build_listing,
   omi_validate). Hugging Face data is fetched only for entries that are new or changed.
3. classify: unchanged, new-eligible (admitted), review (a permission question for a human),
   rejected (with reasons), denied (operator rejected, withdrawn, removed or superseded on this
   node) or deferred (evidence missing, or a network failure or the request budget stopped the
   check; the reason and the next retry time are kept in state.json and later runs retry).
4. stage: the batch (listing templates, label templates and the claims they come from) is written
   to ingest/staged/<run-id>/batch.json before anything is signed.
5. publish (publish mode only): signed with the node's author key through the code `omi publish`
   uses, published to the local relay, then read back. A failed batch stays staged and the next
   run publishes only what the relay does not hold yet. Event ids are deterministic, so a retry
   can never create a second copy.
6. summarize: ingest/runs/<run-id>.json and one line in ingest/ingest.log.

Settings come from the environment (CLI flags override): OMI_INGEST (off | review | publish),
OMI_INGEST_SOURCES (default "6529 openface pirateface bitface huggingface nostrface"), OMI_INGEST_AUTO_PUBLISH (default empty, meaning
every enabled eligible source; "none" publishes approved items only). Public factual metadata
is eligible by default under the owner policy in catalog/ADMISSION.md. Exit status: 0 success, 2 failure,
3 another run holds the lock (--wait waits for it instead), 130/143 stopped by SIGINT/SIGTERM.

Deduplication reads the signed events on the local relay (strfry scan), keyed by import key,
by content identity and by locator; no "emitted" file decides what is new. Nothing here
prints, logs or stores key material, and nothing is exposed on the public web pages.
"""

import argparse
import configparser
import contextlib
import errno
import fcntl
import hashlib
import importlib
import json
import os
import re
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import omi_admission as A  # noqa: E402
import omi_cli as CLI  # noqa: E402
import omi_progress as P  # noqa: E402
import omi_validate as V  # noqa: E402

LIB = os.path.dirname(os.path.realpath(__file__))
EXIT_OK, EXIT_FAIL, EXIT_LOCKED = 0, 2, 3
MODES = ("off", "review", "publish")
# Source registry. module: the importer module in node/importers; pointer: how the mutable source
# pointer is read ("commit": module.latest_commit(fetcher) -> (sha, time); "document":
# module.fetch_fresh(fetcher) -> (body, meta, changed)); auto_publish: whether this source may ever
# auto-publish: whether source policy permits automatic publication
# (catalog/ADMISSION.md). False is enforced in code, whatever OMI_INGEST_AUTO_PUBLISH says: records
# that meet every other rule go to the review queue, because the question is a human one. default:
# whether the source is checked when OMI_INGEST_SOURCES is not set. Records come from
# omi_import_archive.gather(), which must know the source name. Adding a source is one entry here.
SOURCE_SPECS = {
    "6529": {"module": "source_6529", "pointer": "commit", "auto_publish": True, "default": True,
             "why": None,
             "terms": "resolved: the registry files are Apache-2.0 (catalog/LICENSING.md)"},
    "openface": {"module": "source_openface", "pointer": "document", "auto_publish": True, "default": True,
                 "why": None,
                 "terms": "resolved: OpenFace publishes a full catalog snapshot and invites anyone to mirror it; "
                          "OMI takes only factual identifiers and checks every other fact upstream "
                          "(catalog/ADMISSION.md)"},
    "pirateface": {"module": "source_pirateface", "pointer": "document", "auto_publish": True, "default": True,
                   "why": None,
                   "terms": "owner policy 2026-12-19: index public factual identifiers with upstream checks; "
                            "robots.txt and absent metadata reuse terms do not hold records "
                            "(catalog/ADMISSION.md)"},
    "bitface": {"module": "source_bitface", "pointer": "document", "auto_publish": True, "default": True,
                "why": None, "terms": "public factual metadata with pinned upstream comparison; owner policy "
                                       "2026-12-19 (catalog/ADMISSION.md)"},
    "huggingface": {"module": "source_huggingface", "pointer": "document", "auto_publish": True, "default": True,
                    "why": None, "terms": "public upstream file identities and revision-pinned HTTPS downloads; "
                                           "owner policy 2026-12-19 (catalog/ADMISSION.md)"},
    # Signed public metadata is eligible by default. An explicit operator hold still pauses publication.
    "nostrface": {"module": "source_nostrface", "pointer": "document", "auto_publish": True, "default": True,
                  "why": None,
                  "permission": {"env": "OMI_NOSTRFACE_PERMISSION", "granted": "granted", "blocked": "hold",
                                 "why": "NostrFace records are held automatically by the operator setting "
                                        "OMI_NOSTRFACE_PERMISSION=hold"},
                  "terms": "public factual metadata with signature and upstream checks; owner policy 2026-12-19"},
}
SOURCES = tuple(SOURCE_SPECS)
DEFAULT_SOURCES = tuple(k for k, v in SOURCE_SPECS.items() if v["default"])
NO_AUTO_PUBLISH = {k: v["why"] for k, v in SOURCE_SPECS.items() if not v["auto_publish"]}


def source_hold(src, env=None):
    """An explicit source-level hold under the operator policy, or None."""
    p = SOURCE_SPECS.get(src, {}).get("permission")
    if not p:
        return None
    env = os.environ if env is None else env
    if p.get("blocked"):
        return p["why"] if (env.get(p["env"]) or "").strip().lower() == p["blocked"] else None
    return None if (env.get(p["env"]) or "").strip().lower() == p["granted"] else p["why"]


RETRY_CODES = (429, 500, 502, 503, 504)
# Reasons an operator approval cannot override (it only answers review questions): every reject and
# defer code (omi_admission). Kept for readers of earlier versions.
NOT_APPROVABLE = {c for c, r in A.RULES.items() if r[1] in (A.REJECT, A.DEFER)}
ALL = "all"
LOCK_MESSAGE = "another ingest run is in progress"
LICENSE_FILE_URL = re.compile(r"^https://huggingface\.co/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+/(?:blob|resolve)/"
                              r"[0-9a-f]{40}/(?:[^?#]*/)?(?:license|licence|copying|notice)[^/?#]*$", re.I)
MAX_LISTED = 200          # rejected items, errors and published ids kept in one run summary
MAX_PUBLISHED_STATE = 50000
MAX_DECISIONS = 20000


class IngestError(Exception):
    """A run failure with a message for the operator."""


class SourceError(IngestError):
    """One source could not be read this run (network, budget or malformed source documents)."""


class PublishRefused(IngestError):
    """Publishing is not possible now (policy, relay down); staged batches are kept."""


class Locked(Exception):
    def __init__(self, holder=None):
        Exception.__init__(self, holder or "")
        self.holder = holder


# ---------------------------------------------------------------- importers

_IMP = {}


def importers_dir():
    """Directory holding node/importers: $OMI_IMPORTERS_DIR, the repository layout, or the installed one."""
    cands = []
    if os.environ.get("OMI_IMPORTERS_DIR"):
        cands.append(os.environ["OMI_IMPORTERS_DIR"])
    cands += [os.path.join(LIB, "..", "importers"),                     # repository: node/lib -> node/importers
              os.path.join(LIB, "..", "..", "share", "omi", "importers"),  # install.sh: <prefix>/lib/omi
              "/opt/omi/share/omi/importers"]                          # container image
    for d in cands:
        if os.path.isfile(os.path.join(d, "omi_import_archive.py")):
            return os.path.abspath(d)
    raise IngestError("cannot find the archive importers (omi_import_archive.py); set OMI_IMPORTERS_DIR")


def imp():
    """The importer modules, loaded on first use: C (importer_common), IA, K (6529), OF (OpenFace), HF."""
    if not _IMP:
        d = importers_dir()
        if d not in sys.path:
            sys.path.insert(0, d)
        import importer_common
        import omi_import_archive
        import source_6529
        import source_hf
        import source_openface
        _IMP.update(C=importer_common, IA=omi_import_archive, K=source_6529, OF=source_openface, HF=source_hf)
    return _IMP


def _identity_fallback(tmpl):
    """Same definition as importer_common.content_identity, for importers that predate it."""
    C = imp()["C"]
    tags = [t for t in tmpl.get("tags", []) if isinstance(t, list) and t and isinstance(t[0], str)]
    impf = next(([str(x) for x in t[1:3]] for t in tags if t[0] == "imported_from" and len(t) >= 3), None)
    files = sorted(([str(t[1]), str(t[2]), str(t[3]) if len(t) > 3 else ""]
                    for t in tags if t[0] == "file" and len(t) >= 3),
                   key=lambda f: (f[0].encode("utf-8"), f[1], f[2]))
    digests = {f[2] for f in files if f[2]}
    locs = set()
    for t in tags:
        if t[0] == "x" and len(t) > 1:
            locs.add("btih:" + str(t[1]).lower())
        elif t[0] == "i" and len(t) > 1 and str(t[1]).startswith(("btih:", "btmh:", "ipfs:", "sha256:")):
            v = str(t[1])
            if v.startswith("sha256:") and v[len("sha256:"):] in digests:
                continue
            locs.add(v)
    lic = next((str(t[1]) for t in tags if t[0] == "license" and len(t) > 1), "")
    doc = {"v": 1, "kind": tmpl.get("kind"), "imported_from": impf, "files": files,
           "locators": sorted(locs), "license": lic}
    return C.sha256_hex(C.canonical_json(doc))


def content_identity(tmpl):
    f = getattr(imp()["C"], "content_identity", None)
    return f(tmpl) if f else _identity_fallback(tmpl)


def import_key(ev):
    for t in V._tags(ev):
        if t[0] == "imported_from" and len(t) >= 3:
            return t[2]
    return None


def event_id(pubkey, tmpl):
    """NIP-01 event id: known before signing, so staged batches and retries are deterministic."""
    s = json.dumps([0, pubkey, tmpl["created_at"], tmpl["kind"], tmpl["tags"], tmpl["content"]],
                   separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def short_id(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


def locator_keys(ev):
    """Package locators in one normalized form across sources: btih:<v1>, btmh:<v2>, ipfs:<cid>.
    A torrent listed by two archives (one giving v1 only, one v1+v2) shares its btih key."""
    out = set()
    for t in V._tags(ev):
        if t[0] == "x" and len(t) > 1 and V.HEX40.match(t[1].lower()):
            out.add("btih:" + t[1].lower())
        elif t[0] == "i" and len(t) > 1 and t[1].startswith(("btih:", "btmh:", "ipfs:")):
            out.add(t[1].lower() if not t[1].startswith("ipfs:") else t[1])
    return out


def fileset_hash(ev):
    ft = V.file_tuples(ev)
    if not ft:
        return None
    return hashlib.sha256(json.dumps(sorted(ft), separators=(",", ":")).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- files

def _mkdir(d):
    os.makedirs(d, mode=0o700, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(d, 0o700)


def write_atomic(path, data, mode=0o600):
    """tmp file + fsync + os.replace (+ directory fsync); files 0600, directories 0700."""
    d = os.path.dirname(path)
    _mkdir(d)
    if isinstance(data, str):
        data = data.encode("utf-8")
    tmp = "%s.tmp.%d" % (path, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise
    with contextlib.suppress(OSError):
        dfd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)


def write_json(path, obj):
    write_atomic(path, json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + "\n")


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            v = json.load(fh)
        return v if isinstance(v, type(default)) else default
    except (OSError, ValueError):
        return default


class Paths:
    def __init__(self, node):
        self.root = node.p("ingest")
        self.lock = os.path.join(self.root, "lock")
        self.cache = os.path.join(self.root, "cache")
        self.state = os.path.join(self.root, "state.json")
        self.queue = os.path.join(self.root, "queue.json")
        self.staged = os.path.join(self.root, "staged")
        self.runs = os.path.join(self.root, "runs")
        self.log = os.path.join(self.root, "ingest.log")

    def ensure(self):
        for d in (self.root, self.cache, self.staged, self.runs):
            _mkdir(d)


def lock_holder(path):
    """(pid or None, description) of the process named in the lock file."""
    try:
        with open(path, encoding="ascii", errors="replace") as fh:
            words = fh.read(64).split()
    except OSError:
        return None, ""
    if not words or not words[0].isdigit():
        return None, ""
    text = "pid %s" % words[0]
    if len(words) > 1 and words[1].isdigit():
        text += ", started %s" % time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(words[1])))
    return int(words[0]), text


def lock_message(node):
    _, holder = lock_holder(Paths(node).lock)
    return "%s%s; it keeps running. Wait for it to finish (`omi ingest status`), run again with --wait, or " \
           "stop it with `omi ingest stop`" % (LOCK_MESSAGE, " (%s)" % holder if holder else "")


@contextlib.contextmanager
def run_lock(path, wait=False, cancel=None, progress=None):
    """Exclusive flock. A lock file left by a dead process is not held, so it never blocks a run.
    Held: raises Locked, or with wait=True waits (Ctrl+C still stops the wait)."""
    _mkdir(os.path.dirname(path))
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    held = False
    try:
        announced = False
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as e:
                if e.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                    raise
                holder = lock_holder(path)[1]
                if not wait:
                    raise Locked(holder)
                if not announced:
                    announced = True
                    msg = "waiting for another ingest run to finish%s" % (" (%s)" % holder if holder else "")
                    if progress is not None and progress.on:
                        progress.stage(msg)
                    else:
                        print("omi ingest: " + msg, file=sys.stderr, flush=True)
                (cancel or P.CANCEL).sleep(1)
        held = True
        os.ftruncate(fd, 0)
        os.pwrite(fd, ("%d %d\n" % (os.getpid(), int(time.time()))).encode(), 0)
        yield
    finally:
        if held:
            # Clear the process id while the lock is still held, so `omi ingest stop` never reads a stale one.
            with contextlib.suppress(OSError):
                os.ftruncate(fd, 0)
        os.close(fd)


# ---------------------------------------------------------------- settings

def _words(v):
    return [w for w in (v or "").replace(",", " ").split() if w]


def auto_words(v):
    """OMI_INGEST_AUTO_PUBLISH: empty or "all" -> ALL, "none" -> [], else the listed sources."""
    w = _words(v)
    if not w or w == [ALL]:
        return ALL
    if w == ["none"]:
        return []
    return w


class Settings:
    def __init__(self, mode="off", sources=DEFAULT_SOURCES, auto_publish=ALL, offline=False, max_requests=600,
                 timeout=30, retries=3, min_interval=1.0, cache_max_bytes=256 << 20, keep_runs=100,
                 log_max_bytes=1 << 20, queue_max=5000):
        """auto_publish: ALL (every enabled eligible source) or a list."""
        if mode not in MODES:
            raise IngestError("OMI_INGEST must be off, review or publish (got %r)" % mode)
        if auto_publish != ALL:
            auto_publish = list(auto_publish)
        for s in list(sources) + ([] if auto_publish == ALL else auto_publish):
            if s not in SOURCES:
                raise IngestError("unknown source %r (known: %s)" % (s, " ".join(SOURCES)))
        self.mode = mode
        self.sources = list(dict.fromkeys(sources))
        self.auto_publish = ALL if auto_publish == ALL else list(dict.fromkeys(auto_publish))
        self.offline = offline
        self.max_requests = max_requests
        self.timeout = timeout
        self.retries = retries
        self.min_interval = min_interval
        self.cache_max_bytes = cache_max_bytes
        self.keep_runs = keep_runs
        self.log_max_bytes = log_max_bytes
        self.queue_max = queue_max

    @classmethod
    def from_env(cls, env=None, **over):
        env = os.environ if env is None else env

        def num(name, default, cast=int):
            v = env.get(name, "").strip()
            if not v:
                return default
            try:
                x = cast(v)
            except ValueError:
                raise IngestError("%s must be a number (got %r)" % (name, v))
            if x < 0:
                raise IngestError("%s must not be negative" % name)
            return x

        kw = dict(mode=(env.get("OMI_INGEST") or "off").strip().lower(),
                  sources=_words(env.get("OMI_INGEST_SOURCES")) or list(DEFAULT_SOURCES),
                  auto_publish=auto_words(env.get("OMI_INGEST_AUTO_PUBLISH")),
                  max_requests=num("OMI_INGEST_MAX_REQUESTS", 600),   # per source and run
                  timeout=num("OMI_INGEST_TIMEOUT", 30),
                  cache_max_bytes=num("OMI_INGEST_CACHE_MB", 256) << 20,
                  keep_runs=max(1, num("OMI_INGEST_KEEP_RUNS", 100)),
                  queue_max=max(1, num("OMI_INGEST_QUEUE_MAX", 5000)))
        kw.update({k: v for k, v in over.items() if v is not None})
        return cls(**kw)

    def effective_auto(self):
        """(sources allowed to auto-publish, warnings)."""
        allowed, warnings = [], []
        if self.auto_publish == ALL:
            for s in self.sources:
                if s in NO_AUTO_PUBLISH:
                    warnings.append("%s is enabled but never publishes automatically; its records that meet every "
                                    "other rule go to the review queue: %s" % (s, NO_AUTO_PUBLISH[s]))
                else:
                    allowed.append(s)
                if source_hold(s):
                    warnings.append("%s is enabled; its records are held automatically: %s" % (s, source_hold(s)))
            return allowed, warnings
        for s in self.auto_publish:
            if s in NO_AUTO_PUBLISH:
                warnings.append("%s listed in OMI_INGEST_AUTO_PUBLISH, refused: %s" % (s, NO_AUTO_PUBLISH[s]))
            elif s not in self.sources:
                warnings.append("%s listed in OMI_INGEST_AUTO_PUBLISH but not in OMI_INGEST_SOURCES" % s)
            else:
                allowed.append(s)
        return allowed, warnings

    def describe(self):
        allowed, warnings = self.effective_auto()
        return {"mode": self.mode, "sources": self.sources, "auto_publish": allowed,
                "auto_publish_requested": self.auto_publish, "warnings": warnings, "offline": self.offline,
                "max_requests": self.max_requests, "timeout": self.timeout,
                "cache_max_bytes": self.cache_max_bytes, "keep_runs": self.keep_runs, "queue_max": self.queue_max}


# ---------------------------------------------------------------- fetching

def make_fetcher(cache_dir, offline=False, max_requests=600, timeout=30, retries=3, min_interval=1.0, opener=None):
    """importer_common.Fetcher (same cache layout, conditional GETs for mutable pointers, request
    budget, retries with backoff on 429/5xx) plus what scheduled runs need: a count of network
    failures and budget refusals, so affected items are deferred instead of queued or rejected, and
    least-recently-used marks for pruning. opener: an urlopen replacement (tests)."""
    C = imp()["C"]

    class IngestFetcher(C.Fetcher):
        progress = None   # omi_progress.Progress: names a request that waits for more than ~2 s
        cancel = None     # omi_progress.Cancel: a stop request abandons the request in progress

        def __init__(self):
            C.Fetcher.__init__(self, cache_dir, min_interval=min_interval, offline=offline, timeout=timeout,
                               retries=retries, max_requests=max_requests, opener=opener)
            self.failures = 0
            self.budget_hit = False
            self.errors = []

        def _request(self, url, limit, headers=None):
            prog, cancel = self.progress, self.cancel
            try:
                with (prog.waiting(P.describe_url(url)) if prog else contextlib.suppress()), \
                        (cancel.interruptible() if cancel else contextlib.suppress()):
                    return C.Fetcher._request(self, url, limit, headers)
            except C.ImportError_ as e:
                msg = str(e)
                m = re.match(r"HTTP (\d+) ", msg)
                if "budget" in msg:
                    self.budget_hit = True
                    self.failures += 1
                elif (m and int(m.group(1)) not in RETRY_CODES) or msg.startswith("response"):
                    pass  # a definitive answer about this URL, not a network failure
                else:
                    self.failures += 1
                if len(self.errors) < 20:
                    self.errors.append(msg[:300])
                raise

        def get(self, url, max_bytes=None):
            _, body, _ = self._paths(url)
            with contextlib.suppress(OSError):
                os.utime(body, None)  # recently used: kept longest when the cache is pruned
            return C.Fetcher.get(self, url, max_bytes)

    return IngestFetcher()


def prune_cache(cache_dir, max_bytes):
    """Delete least recently used cache entries until the cache is at most max_bytes. Returns removed count."""
    entries, total = [], 0
    for root, _, files in os.walk(cache_dir):
        for f in files:
            p = os.path.join(root, f)
            if f.endswith(".body"):
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                meta = p[:-5] + ".meta"
                size = st.st_size + (os.path.getsize(meta) if os.path.exists(meta) else 0)
                entries.append((st.st_mtime, p, meta, size))
                total += size
            elif ".tmp." in f:
                with contextlib.suppress(OSError):
                    os.remove(p)
    removed = 0
    for _, body, meta, size in sorted(entries):
        if total <= max_bytes:
            break
        for p in (body, meta):
            with contextlib.suppress(OSError):
                os.remove(p)
        total -= size
        removed += 1
    return removed


# ---------------------------------------------------------------- the local relay

class LocalRelay:
    """The node's own relay: read through strfry scan, write through `omi publish`'s publish_local."""

    def __init__(self, node):
        self.node = node

    def events(self):
        return CLI.scan(self.node, {"kinds": sorted(V.KINDS)})

    def present(self, ids):
        ids = sorted(set(ids))
        out = set()
        for i in range(0, len(ids), 500):
            for ev in CLI.scan(self.node, {"ids": ids[i:i + 500]}):
                out.add(ev["id"])
        return out

    def ready(self):
        return self.node.pid() is not None

    def publish(self, ev):
        return CLI.publish_local(self.node, ev)


class Signer:
    """Signs with the node's author key through omi_cli.sign_template (the `omi publish` path).
    The key is read from keys/author.key only when signing and is never printed or stored here."""

    def __init__(self, node):
        self.node = node

    def pubkey(self):
        if not os.path.exists(CLI.key_path(self.node)) and not os.path.exists(self.node.p("keys", "author.pub")):
            return None
        return CLI.author_pubkey(self.node)

    def sign(self, tmpl):
        return CLI.sign_template(tmpl, CLI.read_key(self.node))


def read_policy(node):
    cp = configparser.ConfigParser()
    with contextlib.suppress(configparser.Error):
        cp.read(node.p("policy.conf"))
    sec = cp["policy"] if cp.has_section("policy") else {}
    allow = set(sec.get("allow_authors", "").lower().split())
    block = set(sec.get("block_authors", "").lower().split())
    deny_path = os.path.join(node.home, sec.get("deny_ids_file", "deny-ids.txt") or "deny-ids.txt")
    deny = set()
    try:
        with open(deny_path, encoding="utf-8") as fh:
            for line in fh:
                line = line.split("#", 1)[0].strip().lower()
                if V.HEX64.match(line):
                    deny.add(line)
    except OSError:
        pass
    return allow, block, deny


def policy_refusal(node, pubkey):
    allow, block, _ = read_policy(node)
    if pubkey in block:
        return "this node's key is in block_authors (policy.conf); nothing was published, the batch stays staged"
    if allow and pubkey not in allow:
        return ("this node's key is not in allow_authors (policy.conf); nothing was published, the batch stays "
                "staged. Add the node's author pubkey (`omi key show`) to allow_authors to let ingest publish")
    return None


class RelayIndex:
    """What the local relay holds, reduced to what classification needs (not whole events)."""

    def __init__(self, events, deny_ids=(), published_state=None):
        self.listings = {}        # id -> {pubkey, created_at, key, identity, fileset}
        self.by_key, self.by_identity, self.by_locator, self.by_fileset = {}, {}, {}, {}
        self.labels = set()       # (author, target, claim, locator): labels in the OMI namespace
        self.ids = set()
        withdrawals, supers = [], []
        for ev in events:
            if not isinstance(ev, dict) or not V.HEX64.match(str(ev.get("id", ""))):
                continue
            self.ids.add(ev["id"])
            if ev.get("kind") == V.KIND_LABEL:
                claim = V.tag_value(ev, "l")
                ours = V.tag_value(ev, "L") == V.NAMESPACE
                for t in V._tags(ev):
                    if t[0] == "e" and len(t) > 1:
                        if ours:
                            self.labels.add(label_key(ev.get("pubkey"), t[1], claim, V.tag_value(ev, "locator")))
                        if claim == "withdrawn" and V.tag_value(ev, "result") == "confirmed":
                            withdrawals.append((ev.get("pubkey"), t[1]))
                continue
            if ev.get("kind") not in (V.KIND_TORRENT, V.KIND_LISTING):
                continue
            for t in V._tags(ev):
                if t[0] == "e" and len(t) >= 4 and t[3] == "supersedes":
                    supers.append((ev.get("pubkey"), t[1]))
            key = import_key(ev)
            ident = content_identity(ev)
            info = {"id": ev["id"], "pubkey": ev.get("pubkey"), "created_at": ev.get("created_at", 0), "key": key,
                    "identity": ident, "fileset": fileset_hash(ev), "locators": sorted(locator_keys(ev)),
                    "base_model": V.tag_value(ev, "base_model"), "published": V.published_at(ev),
                    "published_basis": V.published_basis(ev)}
            self.listings[ev["id"]] = info
            if key:
                self.by_key.setdefault(key, []).append(ev["id"])
            self.by_identity.setdefault(ident, []).append(ev["id"])
            for loc in info["locators"]:
                self.by_locator.setdefault(loc, set()).add(ev["id"])
            if info["fileset"]:
                self.by_fileset.setdefault(info["fileset"], set()).add(ev["id"])
        # SCHEMA.md section 5: withdrawals and supersessions count only from the listing's own author.
        self.withdrawn = {t for pk, t in withdrawals if self.listings.get(t, {}).get("pubkey") == pk}
        self.superseded = {t for pk, t in supers if self.listings.get(t, {}).get("pubkey") == pk}
        self.deny_ids = set(deny_ids)
        # Keys and identities this node must never publish again: withdrawn listings, and listings
        # ingest published that the operator later removed (`omi remove` puts the id in deny-ids).
        self.denied_keys, self.denied_identities = {}, {}
        for i in self.withdrawn:
            info = self.listings[i]
            if info["key"]:
                self.denied_keys[info["key"]] = "withdrawn on this node (%s)" % i[:16]
            self.denied_identities[info["identity"]] = "withdrawn on this node (%s)" % i[:16]
        for i, p in (published_state or {}).items():
            if i in self.deny_ids:
                if p.get("key"):
                    self.denied_keys[p["key"]] = "removed by this node's operator (%s)" % i[:16]
                if p.get("identity"):
                    self.denied_identities[p["identity"]] = "removed by this node's operator (%s)" % i[:16]

    def blocked_ids(self):
        return self.deny_ids | self.withdrawn | self.superseded

    def current(self, ids):
        return [self.listings[i] for i in ids if i not in self.withdrawn and i not in self.superseded]

    def current_for_key(self, key):
        return sorted(self.current(self.by_key.get(key, [])), key=lambda x: (-x["created_at"], x["id"]))


# ---------------------------------------------------------------- classification helpers

def reason_code(text):
    t = text.lower()
    if "converted" in t:
        return "conversion"
    if "gated" in t:
        return "gated"
    if "upstream" in t or "hugging face" in t:
        return "upstream-check"
    if "license" in t:
        return "license"
    return "importer-review"


def keep_earliest_published(tmpl, prev):
    """A correction never makes a package newer: keep the superseded listing's published date when it is earlier
    than the template's (or the template has none)."""
    old = prev.get("published")
    if old is None:
        return
    new = V.published_at(tmpl)
    if new is not None and new <= old:
        return
    tags = [t for t in tmpl["tags"] if not (t and t[0] == "published")]
    tag = ["published", str(int(old))] + ([prev["published_basis"]] if prev.get("published_basis") else [])
    at = next((i for i, t in enumerate(tags) if t and t[0] in ("manifest", "files_complete")), len(tags))
    tags.insert(at, tag)
    tmpl["tags"] = tags


def _r(code, text):
    return {"code": code, "text": text}


def label_key(author, target, claim, locator):
    """What makes two labels the same statement: author, target listing, claim (l value in the OMI
    namespace) and, for locator claims, the locator."""
    return (author, target, claim, locator or None)


def applicable_claims(claims):
    return [c for c in claims or [] if c.get("claim") and c.get("claim") not in
            ("package_equivalence", "publisher_confirmation")]


def labels_for(target_id, listing_created, claims, have_labels, pubkey):
    """Label templates for a new listing: the logic of `omi_import_archive.py labels`.
    locator_availability and redistribution_permission are never reported as confirmed."""
    C = imp()["C"]
    out = []
    for c in sorted(claims, key=lambda c: (c.get("claim", ""), c.get("method", ""))):
        claim = c.get("claim")
        if claim in ("package_equivalence", "publisher_confirmation") or not claim:
            continue
        result = c.get("result") or "unknown"
        if claim in ("locator_availability", "redistribution_permission"):
            result = "unknown"
        if label_key(pubkey, target_id, claim, c.get("locator")) in have_labels:
            continue
        obs = int(c.get("observed_at") or listing_created)
        t = C.label_template(target_id, claim, result, c.get("method", ""), obs, c.get("content", ""),
                             c.get("locator"), [list(e) for e in c.get("evidence", []) if e],
                             created_at=max(obs, listing_created))
        if V.validate_event(t, template=True):
            continue
        out.append(t)
    return out


class Item:
    def __init__(self, source, key, cls, reasons=(), rec=None, tmpl=None, info=None, identity=None, prev=None,
                 rejected_reason=None):
        self.source, self.key, self.cls = source, key, cls
        self.reasons = list(reasons)
        self.rec, self.tmpl, self.info, self.identity, self.prev = rec, tmpl, info, identity, prev
        self.rejected_reason = rejected_reason
        self.targets = []       # listings on the node that already hold this package
        self.labels = []        # label templates missing for our own listing of it (backfill)
        self.target = None


# ---------------------------------------------------------------- the engine

# Item classes as the progress report counts them.
PROGRESS_COUNT = {"new-eligible": "admitted", "approved": "admitted", "review": "review", "deferred": "deferred",
                  "rejected": "rejected", "denied": "denied", "unchanged": "unchanged"}


class Ingest:
    def __init__(self, node, settings, fetcher=None, relay=None, signer=None, progress=None, cancel=None):
        self.node = node
        self.s = settings
        self.paths = Paths(node)
        self.fetcher = fetcher
        self.relay = relay or LocalRelay(node)
        self.signer = signer or Signer(node)
        self.progress = progress or P.Progress("omi ingest")   # mode off unless the command passes one
        self.cancel = cancel or P.CANCEL

    # ------------------------------------------------ public entry points

    def run(self, only_approved=False, labels_only=False, wait=False):
        """One run. Returns (exit code, summary or None when locked).
        labels_only: report (review mode) or publish (publish mode) missing labels of this node's
        own listings, and nothing else: no listings are staged and the review queue is not changed.
        wait: wait for another run holding the lock instead of returning EXIT_LOCKED.
        A stop request (SIGINT, SIGTERM) ends the run at its next safe point with exit 130 or 143;
        the summary then has "stopped" and "saved_records"."""
        self.labels_only = labels_only
        try:
            with run_lock(self.paths.lock, wait=wait, cancel=self.cancel, progress=self.progress):
                return self._locked_run(only_approved)
        except Locked:
            return EXIT_LOCKED, None
        except P.Stopped:   # stopped while waiting for the lock: nothing was done
            return self.cancel.code, {"stopped": P.SIGNAL_NAMES.get(self.cancel.requested, "signal"),
                                      "saved_records": 0, "ok": False}

    _slow = 0.0   # seconds to pause at every safe point; only tests set it (node/tests/slow_hook)

    def _checkpoint(self):
        """A safe point to stop at: between records and before each event is published."""
        if self._slow:
            self.cancel.sleep(self._slow)
        self.cancel.check()

    def _locked_run(self, only_approved):
        self.paths.ensure()
        started = time.time()
        run_id = "%s.%06dZ-%d" % (time.strftime("%Y%m%dT%H%M%S", time.gmtime(started)),
                                  int((started % 1) * 1e6), os.getpid())
        allowed, warnings = self.s.effective_auto()
        self.summary = sm = {
            "run_id": run_id, "started": int(started), "mode": self.s.mode, "sources": self.s.sources,
            "auto_publish": [] if only_approved else allowed, "offline": self.s.offline, "ok": False,
            "counts": {k: 0 for k in ("unchanged", "new-eligible", "review", "rejected", "denied", "deferred",
                                      "approved", "staged", "published_listings", "published_labels")},
            "reasons": {}, "rejected": [], "errors": [], "warnings": list(warnings), "source_status": {},
            "published": [], "staged_batches": 0, "labels_only": getattr(self, "labels_only", False),
            "labels": {"missing": 0, "listings": 0, "targets": []}}
        if self.fetcher is None:
            self.fetcher = make_fetcher(self.paths.cache, offline=self.s.offline, max_requests=self.s.max_requests,
                                        timeout=self.s.timeout, retries=self.s.retries,
                                        min_interval=self.s.min_interval)
        with contextlib.suppress(AttributeError):
            self.fetcher.progress, self.fetcher.cancel = self.progress, self.cancel
        self._saved = 0          # records whose result is saved (finished sources, earlier batches published)
        # Requests: per source against its budget while a source is read, else the run's total.
        self._req_run = self._req_base = self.fetcher.requests
        self._req_budget = None
        self.progress.requests = lambda: (self.fetcher.requests - self._req_base, self._req_budget)
        code = EXIT_FAIL
        try:
            code = self._pipeline(only_approved)
        except P.Stopped:
            pass
        except IngestError as e:
            sm["errors"].append(str(e))
        except CLI.OmiError as e:
            sm["errors"].append(str(e))
        except Exception as e:  # never leave a run without a summary
            sm["errors"].append("internal error: %s: %s" % (type(e).__name__, e))
        finally:
            if self.cancel.requested:
                # Stopped: keep what finished sources found (their queue entries, deferrals and
                # source pointers; the source being read when the stop came is read again next run).
                # Staged batches stay staged; the next run publishes what the relay does not hold yet.
                sm["stopped"] = P.SIGNAL_NAMES.get(self.cancel.requested, "signal")
                sm["saved_records"] = self._saved
                for st in sm["source_status"].values():
                    if "records" not in st and not st.get("error"):
                        st["stopped"] = True
                if getattr(self, "state", None) is not None and getattr(self, "queue", None) is not None:
                    try:
                        self._save_state()
                    except OSError as e:
                        sm["errors"].append("state not saved: %s" % e)
                code = self.cancel.code
            f = self.fetcher
            sm["fetch"] = {"requests": f.requests, "cache_hits": f.cache_hits,
                           "not_modified": getattr(f, "not_modified", 0), "failures": getattr(f, "failures", 0),
                           "budget_reached": getattr(f, "budget_hit", False), "errors": getattr(f, "errors", [])[:20]}
            if sm["errors"] and not self.cancel.requested:
                code = EXIT_FAIL
            sm["ok"] = code == EXIT_OK
            sm["finished"] = int(time.time())
            sm["duration_s"] = round(time.time() - started, 3)
            sm["queue"] = queue_stats(load_json(self.paths.queue, {}))
            sm["deferred"] = A.deferred_stats(getattr(self, "state", None) or load_json(self.paths.state, {}))
            sm["staged_batches"] = len(self._batches())
            self._finish(sm)
        return code, sm

    # ------------------------------------------------ pipeline

    def _pipeline(self, only_approved):
        sm = self.summary
        self.node.require()
        if self.s.mode == "off":
            sm["warnings"].append("ingest is off (OMI_INGEST=off); nothing was fetched")
            return EXIT_OK
        self.state = load_json(self.paths.state, {})
        self.state.setdefault("version", 1)
        for k in ("sources", "published", "decisions"):
            if not isinstance(self.state.get(k), dict):
                self.state[k] = {}
        self.queue = load_json(self.paths.queue, {})
        self.queue.setdefault("version", 1)
        if not isinstance(self.queue.get("items"), dict):
            self.queue["items"] = {}
        publish = self.s.mode == "publish"
        self.pubkey = self.signer.pubkey()
        if publish and not self.pubkey:
            raise IngestError("publish mode needs an author key; run `omi key new` or use review mode")
        refusal = None
        if publish:
            refusal = policy_refusal(self.node, self.pubkey)
            if refusal is None and not self.relay.ready():
                refusal = "relay not running; nothing was published, the batch stays staged (`omi start`)"
        P_ = self.progress
        P_.stage("read local relay")
        self._read_index()
        self._run_identities = {}
        self._run_locs = {}

        # Earlier batches first: publish what the relay does not hold yet.
        # A batch that keeps failing must not stop discovery and review: report it, keep it staged,
        # and publish nothing more in this run.
        stuck = None
        if publish and refusal is None and self._batches():
            try:
                self._publish_staged(earlier=True)
            except PublishRefused:
                raise
            except IngestError as e:
                stuck = "an earlier staged batch could not be published (%s); it stays staged and is " \
                        "tried again next run" % e
                sm["errors"].append(stuck)
            self._read_index()

        items = []
        self._staged = self._staged_keys()
        self._staged_labels = self._staged_label_keys()
        for src in self.s.sources:
            self.cancel.check()
            st = sm["source_status"][src] = {"error": None}
            P_.set_source(src)
            req0 = self.fetcher.requests
            try:
                got, pointer = self._process_source(src)
            except SourceError as e:
                st["error"] = str(e)
                sm["errors"].append("%s: %s" % (src, e))
                P_.source_done("FAILED: %s" % CLI.safe(str(e), 200))
                continue
            items += got
            st.update(pointer)
            st["records"] = len(got)
            if not self.labels_only:
                self._update_queue(src, got)
                A.update_deferred(self.state, src, got, int(time.time()))
            self.state["sources"][src] = dict(pointer["state"], checked_at=int(time.time()))
            st.pop("state", None)
            self._saved += len(got)
            P_.source_done(source_tally(got, self.fetcher.requests - req0))
        P_.set_source(None)
        self._req_base, self._req_budget = self._req_run, None
        if not self.labels_only:
            # Queue entries and deferrals of a source that is no longer enabled are dropped; they come back
            # through the same rules if the source is enabled again.
            for store in (self.queue["items"], A.deferred_store(self.state)):
                for k in [k for k, e in store.items() if e.get("source") not in self.s.sources]:
                    del store[k]

        to_stage = []
        allowed = set(sm["auto_publish"])
        for it in items:
            if it.cls in ("new-eligible", "approved") and it.key in self._staged:
                it.cls = "staged"
            if not publish or self.labels_only:
                continue
            if it.cls == "approved" or (it.cls == "new-eligible" and it.source in allowed and not only_approved):
                to_stage.append(it)
        self.items = items
        outcomes = sm.setdefault("outcomes", {})
        for it in items:
            sm["counts"][it.cls] = sm["counts"].get(it.cls, 0) + 1
            for r in it.reasons:
                sm["reasons"][r["code"]] = sm["reasons"].get(r["code"], 0) + 1
            o, code = A.item_outcome(it)
            by = outcomes.setdefault(o, {})
            by[code or "-"] = by.get(code or "-", 0) + 1
            if it.cls == "rejected" and len(sm["rejected"]) < MAX_LISTED:
                sm["rejected"].append({"source": it.source, "id": it.key, "reason": it.rejected_reason,
                                       "code": code})
        backfill = [it for it in items if it.labels]
        lab = sm["labels"]
        lab["missing"] = sum(len(it.labels) for it in backfill)
        lab["listings"] = len(backfill)
        lab["targets"] = [{"id": it.target["id"], "key": it.key, "claims": [V.tag_value(t, "l") for t in it.labels]}
                          for it in backfill[:MAX_LISTED]]
        if lab["missing"] and not publish:
            sm["warnings"].append("%d labels missing on %d of this node's listings (publish mode or "
                                  "`omi ingest labels --publish` adds them)" % (lab["missing"], lab["listings"]))
        if not publish or only_approved:
            backfill = []
        self.cancel.check()
        if to_stage or backfill:
            P_.stage("stage batch")
            self._stage(to_stage, backfill)
            for it in to_stage:
                self.queue["items"].pop(it.key, None)
                sm["counts"]["staged"] += 1
        self._save_state()
        if publish:
            if refusal:
                if self._batches():
                    raise PublishRefused(refusal)
                sm["warnings"].append(refusal)
            elif self._batches() and not stuck:
                self._publish_staged()
                self._save_state()
        return EXIT_OK if not sm["errors"] else EXIT_FAIL

    def _read_index(self):
        _, _, deny = read_policy(self.node)
        try:
            self.index = RelayIndex(self.relay.events(), deny, self.state.get("published"))
        except CLI.OmiError as e:
            raise IngestError("cannot read the local relay's events: %s" % e)

    # ------------------------------------------------ discover + convert + classify

    def _process_source(self, src):
        I = imp()
        f = self.fetcher
        # The request budget applies to each source separately, so a large catalog cannot starve the
        # others; what does not fit is deferred to the next run (the cache keeps what was fetched).
        if self.s.max_requests is not None:
            f.max_requests = f.requests + self.s.max_requests
        self._req_base, self._req_budget = f.requests, self.s.max_requests
        E = I["C"].ImportError_
        prev = self.state["sources"].get(src) or {}
        spec = SOURCE_SPECS[src]
        if src not in getattr(I["IA"], "SOURCES", ()):
            raise SourceError("this version of omi_import_archive.py cannot convert source %s" % src)
        try:
            mod = importlib.import_module(spec["module"])
        except ImportError:
            raise SourceError("importer module %s.py is not installed" % spec["module"])
        commit = None
        P_ = self.progress
        P_.stage("fetch index", source=src)
        try:
            if spec["pointer"] == "commit":
                sha, when = mod.latest_commit(f)
                pointer = {"pointer": sha, "changed": sha != prev.get("commit"),
                           "state": {"commit": sha, "commit_time": when}}
                commit = sha
            else:
                data, meta, _hint = mod.fetch_fresh(f)  # the hint is checked against our own last state
                sha = (meta or {}).get("sha256") or hashlib.sha256(data).hexdigest()
                pointer = {"pointer": sha, "changed": sha != prev.get("sha256"),
                           "state": {"sha256": sha, "bytes": len(data)}}
        except E as e:
            raise SourceError("discovery failed: %s" % e)

        def ns(no_hf):
            # The upstream (second) pass also compares small non-LFS files by SHA-256 (configs, tokenizers,
            # model cards; never weights or LFS files), so a record's evidence can become complete.
            return argparse.Namespace(source=[src], openface_catalog=None, no_hf=no_hf, hf_small_files=not no_hf,
                                      commit=commit, cache=self.paths.cache)

        items, need = [], {}

        def add(it):
            items.append(it)
            P_.step()
            P_.count(PROGRESS_COUNT.get(it.cls, it.cls))

        seen = set()
        P_.stage("classify")
        for kind, obj, deferred in self._gather(ns(True), None):
            it = self._convert(src, kind, obj, deferred, seen)
            if it is not None:
                add(it)
                continue
            P_.step()
            need[obj.key] = obj
        # A record deferred earlier for missing evidence waits for its next retry time (backoff);
        # deferrals caused by the request budget or a network failure are retried every run.
        now = int(time.time())
        for k in list(need):
            w = A.waiting(self.state, k, now)
            if w:
                it = Item(src, k, "deferred", [w])
                it.waiting = True
                items.append(it)
                P_.count("deferred")
                del need[k]
        if need:
            P_.stage("check upstream", total=len(need))
            sel = {s: set() for s in SOURCES}
            sel[src] = {self._entry_name(src, r) for r in need.values()}
            done = set()
            for kind, obj, deferred in self._gather(ns(False), sel):
                if kind == "ok":
                    if obj.key not in need or obj.key in done:
                        continue
                    done.add(obj.key)
                    add(self._convert(src, kind, obj, deferred, set(), full=True))
                    continue
                # A record that passed the quick conversion but failed with upstream data.
                name = self._reject_name(src, obj)
                for k, r in need.items():
                    if k not in done and self._entry_name(src, r) == name:
                        done.add(k)
                        it = self._convert(src, kind, obj, deferred, set(), full=True)
                        add(Item(src, k, it.cls, it.reasons, rejected_reason=it.rejected_reason))
            for k in need:
                if k not in done:
                    add(Item(src, k, "deferred", [_r("budget", "not converted with upstream data")]))
        return items, pointer

    @staticmethod
    def _entry_name(src, rec):
        """The id omi_import_archive.gather() selects by: the 6529 entry name, else the upstream repo id."""
        if src == "6529":
            return rec.key.split(":", 1)[1].split("@", 1)[0]
        return rec.upstream_id[3:] if rec.upstream_id.startswith("hf:") else rec.upstream_id

    @staticmethod
    def _reject_name(src, rj):
        ident = str(rj.get("id", ""))
        return ident if src == "6529" else ident.split("@", 1)[0]

    def _gather(self, ns, sel):
        I = imp()
        f = self.fetcher
        gen = I["IA"].gather(ns, f, sel)
        while True:
            self._checkpoint()
            before = f.failures
            try:
                kind, obj = next(gen)
            except StopIteration:
                return
            except I["C"].ImportError_ as e:
                raise SourceError(str(e))
            except SystemExit as e:
                raise SourceError(str(e.code) if e.code not in (None, 0, 1) else "importer stopped")
            except (ValueError, KeyError, TypeError) as e:
                raise SourceError("malformed source document: %s" % e)
            yield kind, obj, f.failures > before

    def _convert(self, src, kind, obj, deferred, seen, full=False):
        """Item for a decided record, or None when the record needs the full (upstream) check."""
        I = imp()
        C = I["C"]
        if kind == "reject":
            # Rejections and holds from the importers go through the same rules as everything else
            # (omi_admission): missing evidence is deferred and retried, the rest is rejected. A held
            # lead never reaches the review queue, because there is no record a human could approve.
            ident = str(obj.get("id"))
            text = str(obj.get("reason", ""))
            if deferred:
                return Item(src, ident, "deferred", [_r("budget", text[:300])])
            code = A.code_for_reject(text, bool(obj.get("hold")))
            if A.action(code) == A.DEFER:
                return Item(src, ident, "deferred", [_r(code, text[:300])])
            return Item(src, ident, "rejected", [_r(code, text[:300])], rejected_reason=text[:500])
        rec = obj
        if rec.key in seen:
            return Item(src, rec.key, "rejected", [_r("duplicate-key", "duplicate import key in this source")],
                        rejected_reason="duplicate import key in this source")
        seen.add(rec.key)
        if deferred and full:
            return Item(src, rec.key, "deferred", [_r("budget", "upstream check interrupted by a network failure "
                                                            "or the request budget; tried again next run")])
        try:
            tmpl, info = C.build_listing(rec)
        except C.ImportError_ as e:
            return Item(src, rec.key, "rejected", [_r("invalid-data", str(e)[:300])], rejected_reason=str(e))
        CLI.normalize_template(tmpl)
        problems = V.validate_event(tmpl, template=True)
        if problems:
            why = "invalid template: " + "; ".join(problems)[:400]
            return Item(src, rec.key, "rejected", [_r("invalid-data", why[:300])], rejected_reason=why)
        ident = content_identity(tmpl)
        quick = self._quick(src, rec.key, ident, tmpl)
        # Labels and corrections only for this source's own listing of the package (same content identity),
        # never for one another source contributed ("already-indexed"), and nothing while the source is held.
        own = quick is not None and quick.cls == "unchanged" and self.pubkey and not quick.reasons and \
            not source_hold(src)
        if own:
            # Labels for a package this node already lists under its own key: the record's claims,
            # computed as for a new listing, minus the statements the node already holds.
            mine = sorted((t for t in quick.targets if t["pubkey"] == self.pubkey),
                          key=lambda t: (-t["created_at"], t["id"]))
            if mine and self._missing_labels(mine[0]["id"], rec.claims):
                if not full:
                    return None   # claims need the upstream check: second pass
                quick.target, quick.rec = mine[0], rec
                quick.labels = labels_for(mine[0]["id"], int(mine[0]["created_at"]), applicable_claims(rec.claims),
                                          self.index.labels | self._staged_labels, self.pubkey)
        if own and not self.labels_only:
            lin = self._lineage(src, rec, tmpl, info, ident, quick, full)
            if lin is not False:
                return lin if lin is None else self._classify(src, rec, tmpl, info, ident, correcting=lin)
        if quick is not None:
            return quick
        if not full:
            return None
        return self._classify(src, rec, tmpl, info, ident)

    def _lineage(self, src, rec, tmpl, info, ident, quick, full):
        """This node's listing lacks what the upstream now states: the base model of a quantized package, or the
        documented upstream publication date (content_identity ignores both, so this is not a package change).
        The correction only adds an upstream-documented field, so it is admitted under the same rules as a new
        record (catalog/ADMISSION.md) and a publish run publishes it, superseding this node's listing once. A date
        is only ever added to a listing that has none, never replaced.
        Returns an Item, None (needs the upstream check: second pass) or False (nothing to do)."""
        own = sorted((t for t in quick.targets if t["pubkey"] == self.pubkey), key=lambda t: (-t["created_at"], t["id"]))
        quantized = V.tag_value(tmpl, "quantization") or (V.tag_value(tmpl, "format") or "").lower() == "gguf"
        checked = self.state.setdefault("lineage_checked", {})
        dated = self.state.setdefault("published_checked", {})
        want_base = bool(quantized) and not checked.get(ident) and any(not t.get("base_model") for t in own)
        want_date = bool(own) and not dated.get(ident) and own[0].get("published") is None
        if not (want_base or want_date):
            return False
        if not full:
            return None
        base = V.tag_value(tmpl, "base_model") if want_base else None
        pub = V.published_at(tmpl) if want_date else None
        if want_base and not base:
            checked[ident] = int(time.time())
        if want_date and pub is None:
            dated[ident] = int(time.time())  # upstream documents no date: unknown stays unknown
        if not base and pub is None:
            return False
        target = next(t for t in own if not t.get("base_model")) if base else own[0]
        dec = self.state["decisions"].get(rec.key)
        reasons = []
        if base:
            reasons.append(_r("lineage", "upstream states this package is quantized from %s; the listing on this node "
                                         "(%s) does not say so. A corrected listing supersedes it" % (base[:200], target["id"][:16])))
        if pub is not None:
            reasons.append(_r("published-date", "upstream documents the publication date %s (%s); the listing on this "
                                                "node (%s) has none. A corrected listing supersedes it" % (time.strftime("%Y-%m-%d", time.gmtime(pub)),
                                                                   V.published_basis(tmpl)[:80] or "no basis given",
                                                                   target["id"][:16])))
        # Only an approval of this correction counts (the same base model and date), never an earlier approval of
        # the package itself.
        cls = "approved" if (dec and dec.get("decision") == "approved" and dec.get("identity") == ident
                             and dec.get("base_model") == base and dec.get("published") == pub) else "review"
        return Item(src, rec.key, cls, reasons, rec=rec, tmpl=tmpl, info=info, identity=ident, prev=target)

    def _missing_labels(self, target_id, claims):
        have = self.index.labels | self._staged_labels
        return [c for c in applicable_claims(claims)
                if label_key(self.pubkey, target_id, c["claim"], c.get("locator")) not in have]

    def _quick(self, src, key, ident, tmpl=None):
        idx = self.index
        dec = self.state["decisions"].get(key)
        if dec and dec.get("decision") == "rejected" and dec.get("identity") == ident:
            return Item(src, key, "denied", [_r("operator-rejected", "rejected by the operator%s" % (
                ": " + dec["note"] if dec.get("note") else ""))], identity=ident)
        why = idx.denied_keys.get(key) or idx.denied_identities.get(ident)
        if why:
            return Item(src, key, "denied", [_r("withdrawn-or-removed", why)], identity=ident)
        same = idx.current(idx.by_identity.get(ident, []))
        if same:
            it = Item(src, key, "unchanged", identity=ident)
            it.targets = same
            return it
        if tmpl is None:
            return None
        # The same package (locator and file set) already listed under another import key, for example
        # one torrent catalogued by two archives: already indexed, never listed twice.
        fs = fileset_hash(tmpl)
        locs = sorted(locator_keys(tmpl))
        for loc in locs:
            for o in idx.current(idx.by_locator.get(loc, ())):
                if o["key"] != key and fs and o["fileset"] == fs:
                    it = Item(src, key, "unchanged", [_r("already-indexed", "same package already listed as %s "
                                                                            "(%s)" % (o["id"][:16], o["key"]))],
                              identity=ident)
                    it.targets = [o]
                    return it
            first = self._run_locs.setdefault(loc, (key, fs))
            if first[0] != key and fs and first[1] == fs:
                return Item(src, key, "unchanged", [_r("already-indexed", "same package as %s in this run" % first[0])],
                            identity=ident)
        return None

    def _classify(self, src, rec, tmpl, info, ident, correcting=None):
        """Apply the admission rules (omi_admission, catalog/ADMISSION.md) to one converted record.
        Every reason gets a code; the strongest action among them decides: reject, defer (retried
        automatically), review (a permission question for a human) or admit.

        correcting: the Item from _lineage when the record corrects this node's own listing of the same package
        (base model, publication date). A correction goes through every rule a new record does, with the
        correction's reasons added; its approval counts only for the same base model and date."""
        I = imp()
        C = I["C"]
        idx = self.index
        key = rec.key
        reasons = list(correcting.reasons) if correcting else []
        prev = correcting.prev if correcting else None
        cur = None if correcting else idx.current_for_key(key)
        if cur:
            prev = cur[0]
            if prev["pubkey"] == self.pubkey:
                reasons.append(_r("correction", "changes listing %s on this node (same import key, different package "
                                                "identity); the new listing supersedes it" % prev["id"][:16]))
            else:
                reasons.append(_r("other-author-listed", "listing %s by another author has this import key and a "
                                                         "different package identity" % prev["id"][:16]))
        elif not correcting and idx.by_identity.get(ident):
            reasons.append(_r("superseded-identity", "matches a listing this node already superseded"))
        for loc in sorted(locator_keys(tmpl)):
            others = [o for o in idx.current(idx.by_locator.get(loc, ())) if o["key"] != key]
            first = self._run_locs.get(loc)
            if others:
                reasons.append(_r("locator-conflict", "locator %s is already listed as %s with a different file list "
                                                      "(contradictory records)" % (loc[:80], others[0]["key"] or
                                                                                   others[0]["id"][:16])))
                break
            if first and first[0] != key:
                reasons.append(_r("locator-conflict", "locator %s also comes from %s in this run with a different "
                                                      "file list (contradictory records)" % (loc[:80], first[0])))
                break
        fs = fileset_hash(tmpl)
        if fs and any(o["identity"] != ident and o["key"] != key for o in idx.current(idx.by_fileset.get(fs, ()))):
            reasons.append(_r("duplicate-files", "the same file set is already listed under another identity"))
        for t in rec.review_reasons:
            reasons.append(_r(A.code_for_review(t, rec, C), t))
        if rec.cls != "initial" and not rec.review_reasons:
            reasons.append(_r("importer-review", "importer classification is %s" % rec.cls))
        have = {r["code"] for r in reasons}
        # The license is shown as declared upstream; a restrictive or unrecognized license is a note.
        if (not rec.license_known or rec.license not in C.PERMISSIVE) and not have & {
                "license-restrictive", "license-terms", "license-conflict", "license-archive-differs"}:
            reasons.append(_r("license-restrictive", "license %s is shown as declared" % rec.license))
        # Package identity: the file list must be consistent and every listed file needs a size and SHA-256.
        if not rec.files:
            reasons.append(_r("invalid-data", "no file list"))
        elif not rec.size_matches_files:
            reasons.append(_r("sizes-inconsistent", "file sizes do not add up to the stated package size"))
        elif not all(C.HEX64.match(f.get("sha256") or "") and isinstance(f.get("size"), int) and f.get("path")
                     for f in rec.files):
            reasons.append(_r("hash-missing", "a listed file has no SHA-256 or size"))
        elif info["files_inline"] != info["files_total"] or V.tag_value(tmpl, "files_complete") != "true":
            reasons.append(_r("file-list-partial", "%d of %d files inline (the full list does not fit one event); "
                                                   "the listing says files_complete false"
                                                   % (info["files_inline"], info["files_total"])))
        # Verification: the importer's own comparison with the upstream publisher confirmed every file.
        if not (rec.facts.get("upstream") and any(c.get("claim") == "origin_match" and c.get("result") == "confirmed"
                                                  for c in rec.claims)):
            if not any(A.action(r["code"]) == A.DEFER for r in reasons):
                reasons.append(_r("origin-unverified", "no completed upstream comparison (file sizes and hashes)"))
        if not LICENSE_FILE_URL.match(rec.license_url or "") and "no-license-file" not in have:
            reasons.append(_r("no-license-file", "no license file at the pinned upstream revision"))
        dup = [k for k, v in self._run_identities.items() if v == ident and k != key]
        if dup:
            reasons.append(_r("duplicate-in-run", "same package identity as %s in this run" % dup[0]))
        self._run_identities[key] = ident
        if src in NO_AUTO_PUBLISH:
            reasons.append(_r("source-review-only", NO_AUTO_PUBLISH[src]))
        if source_hold(src):
            reasons.append(_r("source-permission", source_hold(src)))
        act = A.decide(r["code"] for r in reasons)
        dec = self.state["decisions"].get(key)
        if act == A.REJECT:
            why = "; ".join(r["text"] for r in reasons if A.action(r["code"]) == A.REJECT)
            return Item(src, key, "rejected", reasons, rejected_reason=why[:500], identity=ident)
        if act == A.DEFER:
            return Item(src, key, "deferred", [r for r in reasons if A.action(r["code"]) == A.DEFER] +
                        [r for r in reasons if A.action(r["code"]) != A.DEFER],
                        rec=rec, tmpl=tmpl, info=info, identity=ident, prev=prev)
        if act == A.REVIEW:
            # An operator approval answers the review question; it never overrides a reject or defer.
            ok = (correcting.cls == "approved" if correcting else
                  bool(dec and dec.get("decision") == "approved" and dec.get("identity") == ident))
            return Item(src, key, "approved" if ok else "review", reasons, rec=rec, tmpl=tmpl, info=info,
                        identity=ident, prev=prev)
        return self._eligible(Item(src, key, "new-eligible", reasons, rec=rec, tmpl=tmpl, info=info, identity=ident,
                                   prev=prev))

    def _eligible(self, it):
        """An admitted item: published in publish mode for the sources allowed to auto-publish."""
        if it.source not in self.summary["auto_publish"]:
            it.reasons.append(_r("source-not-auto-publish", "source %s is not in OMI_INGEST_AUTO_PUBLISH" % it.source))
        if self.s.mode != "publish":
            it.reasons.append(_r("review-mode", "eligible for automatic publication; review mode does not publish"))
        return it

    # ------------------------------------------------ queue

    def _update_queue(self, src, items):
        q = self.queue["items"]
        now = int(time.time())
        keep = set()
        for it in items:
            if it.cls == "review" and it.rec is None and any(r["code"] == "held" for r in it.reasons):
                # A lead held for missing evidence: listed for the operator, but there is no record to approve.
                keep.add(it.key)
                e = q.get(it.key) or {"first_seen": now}
                e.update({"key": it.key, "id": short_id(it.key), "source": src, "class": "review", "held": True,
                          "reasons": it.reasons, "identity": None, "title": it.key, "publisher": None,
                          "license": None, "upstream": None, "revision": None, "last_seen": now,
                          "run": self.summary["run_id"], "changes": None, "decision": None})
                q[it.key] = e
                continue
            if it.cls not in ("review", "new-eligible", "approved") or it.rec is None or it.key in self._staged:
                continue
            keep.add(it.key)
            e = q.get(it.key) or {"first_seen": now}
            r = it.rec
            e.update({"key": it.key, "id": short_id(it.key), "source": src, "class": it.cls, "reasons": it.reasons,
                      "identity": it.identity, "title": r.title, "publisher": r.publisher, "license": r.license,
                      "upstream": r.r, "revision": r.revision, "last_seen": now, "run": self.summary["run_id"],
                      "changes": it.prev["id"] if it.prev else None,
                      "base_model": (V.tag_value(it.tmpl, "base_model")
                                     if it.tmpl and any(r["code"] == "lineage" for r in it.reasons) else None),
                      "published": (V.published_at(it.tmpl)
                                    if it.tmpl and any(r["code"] == "published-date" for r in it.reasons) else None)})
            dec = self.state["decisions"].get(it.key)
            e["decision"] = dec.get("decision") if dec and dec.get("identity") == it.identity else None
            q[it.key] = e
        for k in [k for k, e in q.items() if e.get("source") == src and k not in keep]:
            del q[k]
        if len(q) > self.s.queue_max:
            drop = sorted(q, key=lambda k: (q[k].get("last_seen", 0), q[k].get("first_seen", 0)))
            n = len(q) - self.s.queue_max
            for k in drop[:n]:
                del q[k]
            self.summary["warnings"].append("review queue limit %d reached; %d oldest entries dropped (they return "
                                            "when seen again)" % (self.s.queue_max, n))

    # ------------------------------------------------ stage + publish

    def _batches(self):
        try:
            return sorted(d for d in os.listdir(self.paths.staged)
                          if os.path.isfile(os.path.join(self.paths.staged, d, "batch.json")))
        except OSError:
            return []

    def _load_batch(self, name):
        return load_json(os.path.join(self.paths.staged, name, "batch.json"), {})

    def _staged_keys(self):
        out = set()
        for b in self._batches():
            for it in self._load_batch(b).get("items", []):
                if not it.get("labels_only"):
                    out.add(it.get("key"))
        return out

    def _staged_label_keys(self):
        """Label statements already waiting in staged batches (never staged twice)."""
        out = set()
        for b in self._batches():
            batch = self._load_batch(b)
            for it in batch.get("items", []):
                for lab in it.get("labels", []):
                    t = lab.get("template") or {}
                    out.add(label_key(batch.get("pubkey"), it.get("event_id"), V.tag_value(t, "l"),
                                      V.tag_value(t, "locator")))
        return out

    def _stage(self, items, backfill=()):
        now = int(time.time())
        out = []
        for it in items:
            tmpl = json.loads(json.dumps(it.tmpl))
            created = int(it.rec.created_at or 0) or now
            supersedes = None
            if it.prev is not None and it.cls in ("approved", "new-eligible"):
                if it.prev["pubkey"] == self.pubkey:
                    supersedes = it.prev["id"]
                    created = max(created, int(it.prev["created_at"]) + 1)
                    keep_earliest_published(tmpl, it.prev)
                    tmpl["tags"].insert(len(tmpl["tags"]) - 1, ["e", supersedes, "", "supersedes"])
            tmpl["created_at"] = created
            problems = V.validate_event(tmpl, template=True)
            if problems:
                self.summary["errors"].append("%s: not staged: %s" % (it.key, "; ".join(problems)[:300]))
                continue
            claims = [dict(c, evidence=[list(e) for e in c.get("evidence", []) if e]) for c in it.rec.claims]
            out.append({"key": it.key, "source": it.source, "identity": it.identity, "title": it.rec.title,
                        "class": it.cls, "supersedes": supersedes, "template": tmpl, "claims": claims})
        for it in backfill:
            claims = [dict(c, evidence=[list(e) for e in c.get("evidence", []) if e])
                      for c in applicable_claims(it.rec.claims)]
            out.append({"key": it.key, "source": it.source, "identity": it.identity, "title": it.rec.title,
                        "labels_only": True, "event_id": it.target["id"], "listing_pubkey": it.target["pubkey"],
                        "listing_created": int(it.target["created_at"]), "claims": claims,
                        "only": [[V.tag_value(t, "l"), V.tag_value(t, "locator")] for t in it.labels]})
        if not out:
            return
        name = self.summary["run_id"]
        batch = {"version": 1, "run_id": name, "created": now, "items": out}
        self._fill_ids(batch, self.pubkey)
        write_json(os.path.join(self.paths.staged, name, "batch.json"), batch)

    def _fill_ids(self, batch, pubkey):
        """Event ids and label templates for the current author key (ids are deterministic)."""
        batch["pubkey"] = pubkey
        for it in batch["items"]:
            if it.get("labels_only"):
                only = {(c, loc) for c, loc in it.get("only", [])}
                labs = [t for t in labels_for(it["event_id"], it["listing_created"], it.get("claims", []), set(),
                                              pubkey) if (V.tag_value(t, "l"), V.tag_value(t, "locator")) in only]
            else:
                it["event_id"] = event_id(pubkey, it["template"])
                labs = labels_for(it["event_id"], it["template"]["created_at"], it.get("claims", []), set(), pubkey)
            it["labels"] = [{"event_id": event_id(pubkey, t), "template": t} for t in labs]

    def _publish_staged(self, earlier=False):
        names = self._batches()
        self.progress.stage("publish earlier batches" if earlier else "publish", unit="events")
        self._publishing_earlier = earlier
        try:
            for name in names:
                self._publish_batch(name)
        finally:
            self._publishing_earlier = False

    def _publish_batch(self, name):
        sm = self.summary
        path = os.path.join(self.paths.staged, name, "batch.json")
        batch = self._load_batch(name)
        if not batch.get("items"):
            self._drop_batch(name)
            return
        if batch.get("pubkey") != self.pubkey:
            self._fill_ids(batch, self.pubkey)
            write_json(path, batch)
        blocked = self.index.blocked_ids()
        wanted = []
        targets = [it["event_id"] for it in batch["items"] if it.get("labels_only")]
        held = self.relay.present(targets) if targets else set()
        kept = []   # items of a source whose permission hold applies again: stay staged, unpublished
        for it in batch["items"]:
            it.pop("held", None)
            if source_hold(it.get("source")):
                it["held"] = True
                kept.append(it)
                sm["warnings"].append("%s: staged listing %s is not published: %s" % (
                    it["key"], it["event_id"][:16], source_hold(it.get("source"))))
                continue
            if it.get("labels_only") and (it.get("listing_pubkey") != self.pubkey or it["event_id"] not in held):
                sm["warnings"].append("%s: labels for listing %s dropped: the listing is gone or not signed by "
                                      "this node's key" % (it["key"], it["event_id"][:16]))
                it["dropped"] = True
                continue
            if it["event_id"] in blocked:
                sm["warnings"].append("%s: staged listing %s is withdrawn, removed or superseded on this node; "
                                      "dropped" % (it["key"], it["event_id"][:16]))
                it["dropped"] = True
                continue
            if not it.get("labels_only"):
                wanted.append(it["event_id"])
            wanted += [lab["event_id"] for lab in it["labels"]]
        present = self.relay.present(wanted)
        # A stop request is honoured only between events: the batch file stays in place until every
        # event is read back, so an interrupted batch is finished by the next run (event ids are
        # deterministic and events the relay already holds are skipped: nothing is published twice).
        P_ = self.progress
        P_.set_total(len(wanted))
        for it in batch["items"]:
            if it.get("dropped") or it.get("held"):
                continue
            if not it.get("labels_only"):
                self._checkpoint()
                P_.step()
                if self._publish_one(it["template"], it["event_id"], present):
                    sm["counts"]["published_listings"] += 1
                    P_.count("published")
                    if len(sm["published"]) < MAX_LISTED:
                        sm["published"].append({"key": it["key"], "id": it["event_id"]})
            for lab in it["labels"]:
                t = lab["template"]
                tup = label_key(self.pubkey, it["event_id"], V.tag_value(t, "l"), V.tag_value(t, "locator"))
                if lab["event_id"] not in present and tup in self.index.labels:
                    continue  # the same statement is already on the node under another id
                self._checkpoint()
                P_.step()
                if self._publish_one(t, lab["event_id"], present):
                    sm["counts"]["published_labels"] += 1
                    P_.count("published")
        P_.stage("read back")
        confirmed = self.relay.present(wanted)
        missing = [i for i in wanted if i not in confirmed]
        # labels skipped as already present under another id are not expected back
        missing = [i for i in missing if not self._label_known_elsewhere(batch, i)]
        if missing:
            raise IngestError("read-back from the local relay is missing %d of %d events of batch %s; it stays "
                              "staged" % (len(missing), len(wanted), name))
        now = int(time.time())
        pub = self.state["published"]
        for it in batch["items"]:
            if not it.get("dropped") and not it.get("held") and not it.get("labels_only"):
                pub[it["event_id"]] = {"key": it["key"], "identity": it["identity"], "at": now, "batch": name}
        if len(pub) > MAX_PUBLISHED_STATE:
            for k in sorted(pub, key=lambda k: pub[k].get("at", 0))[:len(pub) - MAX_PUBLISHED_STATE]:
                del pub[k]
        if kept:
            write_json(path, dict(batch, items=kept))
        else:
            self._drop_batch(name)
        self._save_state()
        if getattr(self, "_publishing_earlier", False):
            self._saved += sum(1 for it in batch["items"] if not it.get("dropped") and not it.get("held"))

    def _label_known_elsewhere(self, batch, eid):
        for it in batch["items"]:
            for lab in it["labels"]:
                if lab["event_id"] == eid:
                    t = lab["template"]
                    return label_key(self.pubkey, it["event_id"], V.tag_value(t, "l"),
                                     V.tag_value(t, "locator")) in self.index.labels
        return False

    def _publish_one(self, tmpl, eid, present):
        """Sign and publish one template unless the relay already holds it. True if newly published."""
        if eid in present:
            return False
        ev = self.signer.sign(tmpl)
        if ev.get("id") != eid:
            raise IngestError("signed event id %s differs from the staged id %s" % (str(ev.get("id"))[:16], eid[:16]))
        problems = V.validate_event(ev)
        if problems:
            raise IngestError("signed event %s does not validate: %s" % (eid[:16], "; ".join(problems)[:300]))
        try:
            ok, reason = self.relay.publish(ev)
        except (OSError, CLI.OmiError) as e:
            raise IngestError("publishing %s failed: %s" % (eid[:16], e))
        if not ok and not str(reason).startswith("duplicate"):
            raise IngestError("the local relay rejected %s: %s" % (eid[:16], CLI.safe(reason, 300)))
        present.add(eid)
        return bool(ok)

    def _drop_batch(self, name):
        d = os.path.join(self.paths.staged, name)
        for f in os.listdir(d):
            with contextlib.suppress(OSError):
                os.remove(os.path.join(d, f))
        with contextlib.suppress(OSError):
            os.rmdir(d)

    # ------------------------------------------------ state + summary

    def _save_state(self):
        d = self.state["decisions"]
        if len(d) > MAX_DECISIONS:
            for k in sorted(d, key=lambda k: d[k].get("at", 0))[:len(d) - MAX_DECISIONS]:
                del d[k]
        write_json(self.paths.state, self.state)
        write_json(self.paths.queue, self.queue)

    def _finish(self, sm):
        with contextlib.suppress(OSError):
            write_json(os.path.join(self.paths.runs, sm["run_id"] + ".json"), sm)
            runs = sorted(f for f in os.listdir(self.paths.runs) if f.endswith(".json"))
            for f in runs[:max(0, len(runs) - self.s.keep_runs)]:
                os.remove(os.path.join(self.paths.runs, f))
        with contextlib.suppress(OSError):
            prune_cache(self.paths.cache, self.s.cache_max_bytes)
        with contextlib.suppress(OSError):
            append_log(self.paths.log, summary_line(sm), self.s.log_max_bytes)


def append_log(path, line, max_bytes):
    if os.path.exists(path) and os.path.getsize(path) + len(line) + 1 > max_bytes:
        os.replace(path, path + ".1")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(line[:4000] + "\n")


def source_tally(items, requests):
    """One source's result for the progress report."""
    t = {}
    for it in items:
        k = PROGRESS_COUNT.get(it.cls, it.cls)
        t[k] = t.get(k, 0) + 1
    shown = ", ".join("%s %d" % (k, t[k]) for k in P.COUNT_ORDER if t.get(k))
    return "%d records%s; %d requests" % (len(items), " (%s)" % shown if shown else "", requests)


def summary_line(sm):
    c = sm["counts"]
    line = ("%s %s run %s: unchanged %d, new-eligible %d, review %d, rejected %d, denied %d, deferred %d, "
            "approved %d, staged %d; published %d listings, %d labels; labels missing %d; requests %d, "
            "cache hits %d%s" % (
                time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(sm.get("started", 0))), sm.get("mode"),
                "ok" if sm.get("ok") else "FAILED", c["unchanged"], c["new-eligible"], c["review"], c["rejected"],
                c["denied"], c["deferred"], c["approved"], c["staged"], c["published_listings"],
                c["published_labels"], (sm.get("labels") or {}).get("missing", 0),
                sm.get("fetch", {}).get("requests", 0),
                sm.get("fetch", {}).get("cache_hits", 0),
                ("; errors: " + " | ".join(sm["errors"][:3])) if sm.get("errors") else ""))
    if sm.get("stopped"):
        line += "; stopped by %s, %d records saved" % (sm["stopped"], sm.get("saved_records") or 0)
    return CLI.safe(line, 4000)


def queue_stats(queue):
    """Queue size by reason and class. needs_human counts the items a person must decide (class review,
    or approved and waiting for a publish run); the rest are eligible items that were not published
    (review mode, or a source outside OMI_INGEST_AUTO_PUBLISH)."""
    items = (queue.get("items") or {}) if isinstance(queue, dict) else {}
    by_reason, by_class = {}, {}
    for e in items.values():
        by_class[e.get("class")] = by_class.get(e.get("class"), 0) + 1
        for r in e.get("reasons") or []:
            by_reason[r.get("code")] = by_reason.get(r.get("code"), 0) + 1
    human = sum(1 for e in items.values() if e.get("class") in ("review", "approved"))
    return {"size": len(items), "by_reason": by_reason, "by_class": by_class, "needs_human": human,
            "eligible": by_class.get("new-eligible", 0)}


# ---------------------------------------------------------------- operator commands

def _print_json(obj):
    print(json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False), flush=True)


@contextlib.contextmanager
def long_command(a, name):
    """Progress on stderr, SIGINT/SIGTERM handled as stop requests, and with --json, anything a
    library might print while the command runs sent to stderr, so stdout holds only the JSON."""
    prog = P.make(name, quiet=getattr(a, "quiet", False))
    C = imp()["C"]
    hook = getattr(C, "LOG_HOOK", None)
    if prog.on and hasattr(C, "LOG_HOOK"):
        C.LOG_HOOK = prog.note   # importer messages (retry notices) print above the status line
    prog.start()
    try:
        with P.handle_signals(P.CANCEL, prog):
            if getattr(a, "json", False):
                with contextlib.redirect_stdout(sys.stderr):
                    yield prog
            else:
                yield prog
    finally:
        prog.finish()
        if hasattr(C, "LOG_HOOK"):
            C.LOG_HOOK = hook


def finish_line(code, sm):
    if not sm:
        return None
    if sm.get("stopped"):
        return "stopped by %s" % sm["stopped"]
    c = sm.get("counts") or {}
    return "%s: published %d listings and %d labels; admitted %d, review %d, deferred %d, rejected %d, " \
           "unchanged %d; %d requests" % (
               "done" if code == EXIT_OK else "finished with errors", c.get("published_listings", 0),
               c.get("published_labels", 0), c.get("new-eligible", 0) + c.get("approved", 0), c.get("review", 0),
               c.get("deferred", 0), c.get("rejected", 0), c.get("unchanged", 0),
               (sm.get("fetch") or {}).get("requests", 0))


def report_stop(sm):
    if sm and sm.get("stopped"):
        print(P.stopped_message(sm.get("saved_records") or 0), file=sys.stderr, flush=True)


def cmd_run(node, a):
    s = Settings.from_env(mode=a.mode, sources=a.source, auto_publish=a.auto_publish,
                          offline=True if a.offline else None)
    with long_command(a, "omi ingest run") as prog:
        code, sm = Ingest(node, s, progress=prog).run(wait=a.wait)
        prog.finish(finish_line(code, sm))
    if code == EXIT_LOCKED:
        print("omi ingest: " + lock_message(node), file=sys.stderr)
        return code
    if a.json:
        _print_json(sm)
    elif not (sm.get("stopped") and "counts" not in sm):
        print_summary(sm)
    report_stop(sm)
    return code


def print_summary(sm):
    print(summary_line(sm)[21:])
    for w in sm["warnings"]:
        print("warning: " + CLI.safe(w, 500))
    for src, st in sorted(sm["source_status"].items()):
        if st.get("error"):
            print("source %s: FAILED: %s" % (src, CLI.safe(st["error"], 300)))
        elif st.get("stopped"):
            print("source %s: stopped before it was finished; read again by the next run" % src)
        else:
            print("source %s: pointer %s%s, %d records" % (src, CLI.safe(st.get("pointer"), 64),
                                                           " (changed)" if st.get("changed") else " (unchanged)",
                                                           st.get("records", 0)))
    for code, n in sorted(sm["reasons"].items(), key=lambda x: (-x[1], x[0])):
        print("  reason %s: %d" % (code, n))
    for rj in sm["rejected"][:20]:
        print("  rejected %s %s: %s" % (rj["source"], CLI.safe(rj["id"], 120), CLI.safe(rj["reason"], 300)))
    for p in sm["published"][:20]:
        print("  published %s %s" % (p["id"], CLI.safe(p["key"], 160)))
    if (sm.get("labels") or {}).get("missing"):
        print("labels missing on this node's listings: %d (%d listings)" % (sm["labels"]["missing"],
                                                                         sm["labels"]["listings"]))
    for e in sm["errors"]:
        print("error: " + CLI.safe(e, 500), file=sys.stderr)
    q = sm.get("queue") or {}
    d = sm.get("deferred") or {}
    print("review queue: %d item(s), %d need a human; deferred (retried automatically): %d; staged batches: %d "
          "(see `omi ingest review`, `omi ingest deferred`)" % (q.get("size", 0), q.get("needs_human", 0),
                                                               d.get("size", 0), sm.get("staged_batches", 0)))


def cmd_status(node, a):
    node.require()
    p = Paths(node)
    runs = []
    with contextlib.suppress(OSError):
        for f in sorted(os.listdir(p.runs), reverse=True)[:5]:
            sm = load_json(os.path.join(p.runs, f), {})
            if sm:
                runs.append({k: sm.get(k) for k in ("run_id", "started", "mode", "ok", "counts", "errors",
                                                    "duration_s", "source_status", "stopped")})
    try:
        settings = Settings.from_env().describe()
    except IngestError as e:
        settings = {"error": str(e)}
    state = load_json(p.state, {})
    staged = []
    with contextlib.suppress(OSError):
        staged = sorted(d for d in os.listdir(p.staged) if os.path.isfile(os.path.join(p.staged, d, "batch.json")))
    out = {"settings": settings, "runs": runs, "queue": queue_stats(load_json(p.queue, {})),
           "deferred": A.deferred_stats(state), "staged_batches": staged, "sources": state.get("sources", {}),
           "interval_hours": os.environ.get("OMI_INGEST_HOURS", "1")}
    if a.json:
        _print_json(out)
        return EXIT_OK
    st = out["settings"]
    if "error" in st:
        print("settings: ERROR: " + st["error"])
    else:
        print("mode %s, sources %s, auto-publish %s" % (st["mode"], " ".join(st["sources"]) or "none",
                                                       " ".join(st["auto_publish"]) or "none"))
        for w in st["warnings"]:
            print("warning: " + w)
    if not runs:
        print("no ingest runs yet")
    for r in runs:
        c = r.get("counts") or {}
        print("%s %s %s: unchanged %s, new-eligible %s, review %s, rejected %s, denied %s, deferred %s, "
              "published %s%s" % (time.strftime("%Y-%m-%d %H:%M:%SZ", time.gmtime(r.get("started") or 0)),
                                  r.get("mode"), "ok" if r.get("ok") else
                                  "stopped (%s)" % r["stopped"] if r.get("stopped") else "FAILED", c.get("unchanged"),
                                  c.get("new-eligible"), c.get("review"), c.get("rejected"), c.get("denied"),
                                  c.get("deferred"), c.get("published_listings"),
                                  ("; " + CLI.safe(" | ".join(r["errors"][:2]), 300)) if r.get("errors") else ""))
    q = out["queue"]
    print("review queue: %d item(s), %d need a human, %d eligible but not published (review mode or not in "
          "OMI_INGEST_AUTO_PUBLISH)" % (q["size"], q.get("needs_human", 0), q.get("eligible", 0)))
    for code, n in sorted(q["by_reason"].items(), key=lambda x: (-x[1], x[0])):
        print("  %s: %d" % (code, n))
    d = out["deferred"]
    print("deferred, retried automatically: %d" % d["size"])
    for code, n in sorted(d["by_reason"].items(), key=lambda x: (-x[1], str(x[0]))):
        print("  %s: %d" % (code, n))
    if staged:
        print("staged batches waiting for publication: %s" % " ".join(staged))
    return EXIT_OK


def cmd_review(node, a):
    node.require()
    items = list((load_json(Paths(node).queue, {}).get("items") or {}).values())
    if a.reason:
        items = [e for e in items if any(a.reason in (r.get("code") or "") or a.reason in (r.get("text") or "")
                                         for r in e.get("reasons") or [])]
    items.sort(key=lambda e: (e.get("first_seen", 0), e.get("key", "")))
    total = len(items)
    items = items[:a.limit]
    if a.json:
        _print_json({"total": total, "items": items})
        return EXIT_OK
    for e in items:
        print("%s  %s  [%s%s]  %s" % (e.get("id"), CLI.safe(e.get("key"), 200), e.get("class"),
                                      ", approved" if e.get("decision") == "approved" else "",
                                      CLI.safe(e.get("title"), 120)))
        print("    license %s, source %s" % (CLI.safe(e.get("license"), 80), e.get("source")))
        for r in e.get("reasons") or []:
            print("    - %s: %s" % (r.get("code"), CLI.safe(r.get("text"), 300)))
    print("%d of %d queued item(s) shown" % (len(items), total))
    return EXIT_OK


def _decide(node, keys, decision, note=None):
    p = Paths(node)
    p.ensure()
    try:
        with run_lock(p.lock):
            state = load_json(p.state, {})
            state.setdefault("version", 1)
            if not isinstance(state.get("decisions"), dict):
                state["decisions"] = {}
            queue = load_json(p.queue, {})
            items = queue.get("items") or {}
            bad = 0
            for k in keys:
                match = [e for e in items.values() if e.get("key") == k] or \
                        [e for e in items.values() if e.get("id") == k]
                if len(match) != 1:
                    print("omi ingest: %s is not in the review queue" % CLI.safe(k, 200), file=sys.stderr)
                    bad += 1
                    continue
                e = match[0]
                if decision == "approved" and e.get("held"):
                    print("omi ingest: %s cannot be approved: the source could not confirm it (%s)" % (
                        CLI.safe(e["key"], 200), "; ".join(CLI.safe(r.get("text", ""), 200) for r in e.get("reasons", []))),
                        file=sys.stderr)
                    bad += 1
                    continue
                state["decisions"][e["key"]] = {"decision": decision, "identity": e.get("identity"),
                                                "base_model": e.get("base_model"), "published": e.get("published"),
                                                "note": " ".join((note or "").split())[:500] or None,
                                                "at": int(time.time())}
                if decision == "rejected":
                    del items[e["key"]]
                else:
                    e["decision"] = "approved"
                print("%s %s" % (decision, CLI.safe(e["key"], 200)))
            write_json(p.state, state)
            if queue:
                write_json(p.queue, queue)
            return EXIT_FAIL if bad else EXIT_OK
    except Locked:
        print("omi ingest: " + lock_message(node), file=sys.stderr)
        return EXIT_LOCKED


def cmd_approve(node, a):
    node.require()
    code = _decide(node, a.keys, "approved")
    if code != EXIT_OK or not a.publish_now:
        if code == EXIT_OK:
            print("approved items are published by the next run in publish mode (or use --publish-now)")
        return code
    s = Settings.from_env(mode="publish", offline=True if a.offline else None)
    with long_command(a, "omi ingest approve") as prog:
        rc, sm = Ingest(node, s, progress=prog).run(only_approved=True)
        prog.finish(finish_line(rc, sm))
    if rc == EXIT_LOCKED:
        print("omi ingest: " + lock_message(node), file=sys.stderr)
        return rc
    if "counts" in sm:
        print_summary(sm)
    report_stop(sm)
    return rc


def cmd_labels(node, a):
    """Report (or with --publish, add) the labels missing on this node's own imported listings."""
    s = Settings.from_env(mode="publish" if a.publish else "review", offline=True if a.offline else None)
    with long_command(a, "omi ingest labels") as prog:
        code, sm = Ingest(node, s, progress=prog).run(labels_only=True, wait=a.wait)
        prog.finish(finish_line(code, sm))
    if code == EXIT_LOCKED:
        print("omi ingest: " + lock_message(node), file=sys.stderr)
        return code
    if a.json:
        _print_json(sm)
        report_stop(sm)
        return code
    if sm.get("stopped"):
        report_stop(sm)
        return code
    lab = sm["labels"]
    for t in lab["targets"][:50]:
        print("%s %s: %s" % (t["id"][:16], CLI.safe(t["key"], 160), ", ".join(str(c) for c in t["claims"])))
    if a.publish:
        print("labels missing: %d on %d listing(s); published %d" % (lab["missing"], lab["listings"],
                                                                  sm["counts"]["published_labels"]))
    else:
        print("%d labels missing on %d listing(s); nothing published (add --publish)" % (
            lab["missing"], lab["listings"]))
    for e in sm["errors"]:
        print("error: " + CLI.safe(e, 500), file=sys.stderr)
    return code


def cmd_reject(node, a):
    node.require()
    return _decide(node, a.keys, "rejected", a.note)


def cmd_deferred(node, a):
    """List deferred records: why, how often tried, and when the next automatic retry is."""
    node.require()
    store = A.deferred_store(load_json(Paths(node).state, {}))
    items = [dict(e, key=k) for k, e in store.items()]
    if a.reason:
        items = [e for e in items if a.reason in (e.get("code") or "") or a.reason in (e.get("text") or "")]
    items.sort(key=lambda e: (e.get("next_retry", 0), e.get("key", "")))
    total = len(items)
    items = items[:a.limit]
    if a.json:
        _print_json({"total": total, "items": items})
        return EXIT_OK
    for e in items:
        print("%s  %s  [%s, %s]  tried %d time(s), next retry after %s" % (
            short_id(e["key"]), CLI.safe(e["key"], 200), e.get("source"), e.get("code"), e.get("attempts") or 0,
            A.iso(e.get("next_retry"))))
        print("    %s" % CLI.safe(e.get("text"), 300))
    print("%d of %d deferred record(s) shown; they are retried automatically, no action is needed" % (
        len(items), total))
    return EXIT_OK


class DryIngest(Ingest):
    """A reconcile pass that classifies exactly like a run but writes, stages and publishes nothing
    (only the fetch cache fills, as in any run)."""

    def _save_state(self):
        pass

    def _stage(self, items, backfill=()):
        pass

    def _publish_staged(self, earlier=False):
        pass

    def _finish(self, sm):
        pass


def _tally(pairs):
    out = {}
    for o, code in pairs:
        by = out.setdefault(o, {})
        by[code or "-"] = by.get(code or "-", 0) + 1
    return {o: {"total": sum(by.values()), "by_reason": by} for o, by in out.items()}


def reconcile_report(eng, old_queue, old_state, events):
    """What the admission rules make of every record this pass saw, of the earlier review queue and
    deferred records, and of this node's own published listings."""
    items = getattr(eng, "items", None) or []
    by_key = {it.key: it for it in items}
    enabled = set(eng.s.sources)

    def earlier(entries):
        pairs = []
        for k, e in entries.items():
            it = by_key.get(k)
            if it is not None:
                pairs.append(A.item_outcome(it))
            elif e.get("source") not in enabled:
                pairs.append(("dropped", "source %s is not enabled (OMI_INGEST_SOURCES)" % e.get("source")))
            else:
                pairs.append(("not-evaluated", "not offered by the source in this pass, or its source failed"))
        return _tally(pairs)

    checks = A.published_checks(events, eng.pubkey, by_key, V.validate_event, V.check_https, fileset_hash,
                                content_identity, locator_keys, import_key,
                                kinds=(V.KIND_TORRENT, V.KIND_LISTING), label_kind=V.KIND_LABEL)
    verdicts = {}
    for c in checks:
        verdicts[c["verdict"]] = verdicts.get(c["verdict"], 0) + 1
    sm = eng.summary
    return {"run_id": sm.get("run_id"), "mode": sm.get("mode"), "sources": sm.get("sources"),
            "auto_publish": sm.get("auto_publish"), "ok": sm.get("ok"), "errors": sm.get("errors"),
            "fetch": sm.get("fetch"), "records": _tally(A.item_outcome(it) for it in items),
            "earlier_queue": earlier((old_queue.get("items") or {}) if isinstance(old_queue, dict) else {}),
            "earlier_deferred": earlier(A.deferred_store(old_state)),
            "published": {"checked": len(checks), "verdicts": verdicts,
                          "listings": [c for c in checks if c["verdict"] != "ok"][:MAX_LISTED]}}


def _print_tally(title, t):
    total = sum(v["total"] for v in t.values())
    print("%s: %d" % (title, total))
    for o in ("admit", "unchanged", "defer", "reject", "review", "denied", "dropped", "not-evaluated"):
        if o not in t:
            continue
        v = t[o]
        print("  %s: %d" % (o, v["total"]))
        for code, n in sorted(v["by_reason"].items(), key=lambda x: (-x[1], x[0])):
            print("    %s: %d" % (CLI.safe(code, 120), n))


def print_reconcile(rep, applied):
    print("reconcile (%s), mode %s, sources %s, auto-publish %s" % (
        "applied" if applied else "dry run: nothing written, queued or published", rep["mode"],
        " ".join(rep["sources"] or []) or "none", " ".join(rep["auto_publish"] or []) or "none"))
    _print_tally("records checked in this pass", rep["records"])
    _print_tally("earlier review queue entries", rep["earlier_queue"])
    if rep["earlier_deferred"]:
        _print_tally("earlier deferred records", rep["earlier_deferred"])
    p = rep["published"]
    print("this node's published listings checked: %d (%s)" % (p["checked"], ", ".join(
        "%s %d" % (k, v) for k, v in sorted(p["verdicts"].items())) or "none"))
    for c in p["listings"][:50]:
        print("  %s %s %s: %s" % (c["verdict"], c["id"][:16], CLI.safe(c["key"], 120),
                                  CLI.safe("; ".join(c["reasons"]), 300)))
    for e in rep["errors"] or []:
        print("error: " + CLI.safe(e, 500), file=sys.stderr)


def withdraw_invalid(eng, checks):
    """Publish withdrawal labels (SCHEMA.md section 5) for this node's objectively invalid listings."""
    C = imp()["C"]
    done = []
    now = int(time.time())
    for c in checks:
        if c["verdict"] != "withdraw":
            continue
        t = A.withdrawal_template(C.label_template, c["id"], "; ".join(c["reasons"]), now)
        problems = V.validate_event(t, template=True)
        if problems:
            raise IngestError("withdrawal label for %s does not validate: %s" % (c["id"][:16], "; ".join(problems)))
        ev = eng.signer.sign(t)
        ok, reason = eng.relay.publish(ev)
        if not ok and not str(reason).startswith("duplicate"):
            raise IngestError("the local relay rejected the withdrawal of %s: %s" % (c["id"][:16], reason))
        if ev["id"] not in eng.relay.present([ev["id"]]):
            raise IngestError("read-back from the local relay is missing the withdrawal of %s" % c["id"][:16])
        done.append(c["id"])
    return done


def reconcile(node, settings, apply=False, withdraw=False, fetcher=None, relay=None, signer=None, progress=None,
              wait=False):
    """Re-evaluate every queued, deferred, held or rejected record and every listing this node
    published, under the current admission rules. Every record goes through the same rules as a
    normal run: nothing is approved in bulk. Dry run unless apply. Returns (exit code, report).
    Stopped by SIGINT or SIGTERM: (130 or 143, {"stopped": ..., "saved_records": N, "run": summary})."""
    node.require()
    if withdraw and (not apply or settings.mode != "publish"):
        raise IngestError("--withdraw-invalid needs --apply and publish mode (OMI_INGEST=publish or --mode publish)")
    p = Paths(node)
    old_queue, old_state = load_json(p.queue, {}), load_json(p.state, {})
    if not apply or settings.mode == "off":
        settings.mode = "review"   # a dry run classifies like review mode; publish rules still decide eligibility
    cls = Ingest if apply else DryIngest
    eng = cls(node, settings, fetcher=fetcher, relay=relay, signer=signer, progress=progress)
    code, sm = eng.run(wait=wait)
    if code == EXIT_LOCKED:
        return code, None
    if sm.get("stopped"):
        return code, {"stopped": sm["stopped"], "saved_records": sm.get("saved_records") or 0, "run": sm}
    eng.progress.stage("reconcile")
    try:
        events = eng.relay.events()
    except CLI.OmiError as e:
        raise IngestError("cannot read the local relay's events: %s" % e)
    rep = reconcile_report(eng, old_queue, old_state, events)
    if withdraw:
        checks = A.published_checks(events, eng.pubkey, {}, V.validate_event, V.check_https, fileset_hash,
                                    content_identity, locator_keys, import_key,
                                    kinds=(V.KIND_TORRENT, V.KIND_LISTING), label_kind=V.KIND_LABEL)
        try:
            with run_lock(p.lock):
                eng.progress.stage("withdraw invalid listings")
                rep["withdrawn"] = withdraw_invalid(eng, checks)
        except Locked:
            return EXIT_LOCKED, None
        except (OSError, CLI.OmiError) as e:
            raise IngestError(str(e))
    return code, rep


def cmd_reconcile(node, a):
    s = Settings.from_env(mode=a.mode, offline=True if a.offline else None)
    with long_command(a, "omi ingest reconcile") as prog:
        code, rep = reconcile(node, s, apply=a.apply, withdraw=a.withdraw_invalid, progress=prog, wait=a.wait)
        prog.finish(("stopped by %s" % rep["stopped"]) if rep and rep.get("stopped") else
                    "done" if rep is not None else None)
    if code == EXIT_LOCKED:
        print("omi ingest: " + lock_message(node), file=sys.stderr)
        return code
    if rep.get("stopped"):
        if a.json:
            _print_json(rep)
        report_stop(rep)
        return code
    if a.json:
        _print_json(rep)
    else:
        print_reconcile(rep, a.apply)
        if rep.get("withdrawn") is not None:
            print("withdrawn: %d listing(s)" % len(rep["withdrawn"]))
    return code


def cmd_stop(node, a):
    """Ask the run holding the lock to stop (SIGINT, like Ctrl+C) and wait for it to save its work.
    For `docker compose exec -T` sessions whose Ctrl+C does not reach the process in the container."""
    node.require()
    path = Paths(node).lock
    try:
        fd = os.open(path, os.O_RDWR)
    except OSError:
        print("no ingest run is in progress")
        return EXIT_OK
    try:
        def free():
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return False
            fcntl.flock(fd, fcntl.LOCK_UN)
            return True
        if free():
            print("no ingest run is in progress")
            return EXIT_OK
        pid, holder = lock_holder(path)
        if not pid:
            print("omi ingest: a run holds the lock but its process id is unknown", file=sys.stderr)
            return EXIT_FAIL
        # The id must still belong to the run holding the lock: the lock is still held and names the same id.
        if free() or lock_holder(path)[0] != pid:
            print("omi ingest: the run holding the lock changed while reading it; nothing was signalled "
                  "(try again)", file=sys.stderr)
            return EXIT_FAIL
        try:
            os.kill(pid, signal.SIGINT)
        except OSError as e:
            print("omi ingest: cannot signal %s: %s" % (holder, e.strerror or e), file=sys.stderr)
            return EXIT_FAIL
        print("asked the ingest run (%s) to stop; waiting up to %ds for it to save its work" % (holder, a.timeout),
              flush=True)
        deadline = time.time() + a.timeout
        while time.time() < deadline:
            if free():
                print("stopped")
                return EXIT_OK
            time.sleep(0.5)
        print("omi ingest: the run is still stopping after %ds (%s)" % (a.timeout, holder), file=sys.stderr)
        return EXIT_FAIL
    finally:
        os.close(fd)


def build_parser():
    ap = argparse.ArgumentParser(prog="omi ingest", description="Scheduled catalog import (opt-in; see "
                                 "docs/operator-guide.md). Settings: OMI_INGEST, OMI_INGEST_SOURCES, "
                                 "OMI_INGEST_AUTO_PUBLISH.")
    sub = ap.add_subparsers(dest="action", required=True)
    s = sub.add_parser("run", help="one ingest run (exit 0 ok, 2 failure, 3 another run in progress)")
    s.add_argument("--mode", choices=["review", "publish"], help="override OMI_INGEST")
    s.add_argument("--source", action="append", choices=SOURCES, help="override OMI_INGEST_SOURCES (repeatable)")
    s.add_argument("--auto-publish", action="append", choices=SOURCES,
                   help="override OMI_INGEST_AUTO_PUBLISH (repeatable)")
    s.add_argument("--offline", action="store_true", help="use only cached source data")
    s.add_argument("--json", action="store_true", help="print the run summary as JSON (progress stays on stderr)")
    add_long_options(s)
    s.set_defaults(fn=cmd_run)
    s = sub.add_parser("status", help="last runs, queue size by reason and the settings in effect")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status)
    s = sub.add_parser("review", help="list queued items with their reasons")
    s.add_argument("--json", action="store_true")
    s.add_argument("--limit", type=int, default=50)
    s.add_argument("--reason", help="only items with this reason code (or text)")
    s.set_defaults(fn=cmd_review)
    s = sub.add_parser("approve", help="approve queued items (by key or short id) for publication")
    s.add_argument("keys", nargs="+")
    s.add_argument("--publish-now", action="store_true", help="publish the approved items now (publish run)")
    s.add_argument("--offline", action="store_true", help="with --publish-now: use only cached source data")
    s.add_argument("--quiet", action="store_true", help="with --publish-now: no progress report on stderr")
    s.set_defaults(fn=cmd_approve)
    s = sub.add_parser("labels", help="report labels missing on this node's own imported listings; --publish "
                       "adds them (signed with the node key, same checks as a publish run)")
    s.add_argument("--json", action="store_true")
    s.add_argument("--publish", action="store_true", help="sign and publish the missing labels")
    s.add_argument("--offline", action="store_true", help="use only cached source data")
    add_long_options(s)
    s.set_defaults(fn=cmd_labels)
    s = sub.add_parser("reject", help="reject queued items; they are not queued again unless their identity changes")
    s.add_argument("keys", nargs="+")
    s.add_argument("--note", default="")
    s.set_defaults(fn=cmd_reject)
    s = sub.add_parser("deferred", help="list records waiting for missing evidence (retried automatically)")
    s.add_argument("--json", action="store_true")
    s.add_argument("--limit", type=int, default=50)
    s.add_argument("--reason", help="only records with this reason code (or text)")
    s.set_defaults(fn=cmd_deferred)
    s = sub.add_parser("reconcile", help="apply the admission rules to the review queue, deferred records and this "
                       "node's published listings (dry run unless --apply)")
    s.add_argument("--apply", action="store_true", help="run for real: update the queue and deferred records, and "
                   "publish admitted records in publish mode")
    s.add_argument("--withdraw-invalid", action="store_true", help="with --apply in publish mode: withdraw this "
                   "node's listings that are objectively invalid (fail validation, unsafe URL, duplicate)")
    s.add_argument("--mode", choices=["review", "publish"], help="override OMI_INGEST (with --apply)")
    s.add_argument("--offline", action="store_true", help="use only cached source data")
    s.add_argument("--json", action="store_true")
    add_long_options(s)
    s.set_defaults(fn=cmd_reconcile)
    s = sub.add_parser("stop", help="ask the run in progress to stop (like Ctrl+C) and wait until it has saved "
                       "its work")
    s.add_argument("--timeout", type=int, default=60, help="seconds to wait (default 60)")
    s.set_defaults(fn=cmd_stop)
    return ap


def add_long_options(s):
    s.add_argument("--quiet", action="store_true", help="no progress report on stderr (also OMI_PROGRESS=off)")
    s.add_argument("--wait", action="store_true", help="if another ingest run is in progress, wait for it instead "
                   "of exiting with status 3")


def main(node, argv):
    """Entry point from `omi ingest ...`; returns the exit status."""
    a = build_parser().parse_args(argv)
    try:
        return a.fn(node, a)
    except IngestError as e:
        print("omi ingest: " + CLI.safe(str(e), 1000), file=sys.stderr)
        return EXIT_FAIL
