"""Shared code for the OMI archive importers (Python 3.8+ standard library only).

The importers read public metadata published by model archives and upstream
hosts, and write UNSIGNED OMI 0.2 event templates (JSONL) for `omi publish`.
They never download model weights. See README.md in this directory.

Main pieces:
- Fetcher: polite HTTPS fetches with an on-disk cache and rate limiting.
- Record: one package description in neutral form, built by a source module.
- build_listing(): Record -> listing template that fits the event limits.
- fingerprint(), State: deduplication against earlier runs and a node.
- content_identity(): package/file-set identity that ignores prose and provenance.
"""

import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
# omi_validate: node/lib in the repository, <prefix>/lib/omi when installed (share/omi/importers).
for _d in (os.path.join(HERE, "..", "lib"), os.path.join(HERE, "..", "..", "..", "lib", "omi")):
    if os.path.isfile(os.path.join(_d, "omi_validate.py")):
        sys.path.insert(0, _d)
        break
import omi_validate as V  # noqa: E402

IMPORTER = "omi-import-archive"
IMPORTER_VERSION = "0.1.0"
USER_AGENT = "%s/%s (+https://github.com/openmodelindex/openmodelindex; metadata only)" % (IMPORTER, IMPORTER_VERSION)

# Room left for id, pubkey, sig, created_at and JSON punctuation added at signing.
SIGNING_OVERHEAD = 400
TEMPLATE_BYTES = V.LIMITS["event_bytes"] - SIGNING_OVERHEAD
TEMPLATE_TAGS = V.LIMITS["tags"]

HEX40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
HF_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")


class ImportError_(Exception):
    """A record cannot be converted; the message is the rejection reason."""


# A callable(text) that prints importer messages instead of log() writing them to stderr directly;
# `omi ingest` sets it so messages appear above its progress line.
LOG_HOOK = None


def log(*parts):
    if LOG_HOOK is not None:
        LOG_HOOK(" ".join(str(p) for p in parts))
        return
    print(*parts, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- canonical JSON

def canonical_json(obj):
    """RFC 8785 (JCS) serialization for the value types the importer produces.

    Inputs are dicts with ASCII keys, lists, strings, booleans, None and
    integers (no floats), for which sorted keys plus compact separators and
    UTF-8 output give the JCS form.
    """
    def check(v):
        if isinstance(v, float):
            raise ValueError("floats are not used in importer manifests")
        if isinstance(v, dict):
            for k, x in v.items():
                if not isinstance(k, str) or not k.isascii():
                    raise ValueError("manifest keys must be ASCII strings")
                check(x)
        elif isinstance(v, list):
            for x in v:
                check(x)
    check(obj)
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def compact(ev):
    return json.dumps(ev, ensure_ascii=False, separators=(",", ":"))


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- fetching

def _retry_after(value):
    """Seconds from a Retry-After header (delta-seconds or HTTP date), or None."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        import email.utils
        when = email.utils.parsedate_to_datetime(value)
        return max(0.0, when.timestamp() - time.time())
    except (TypeError, ValueError, IndexError, OverflowError):
        return None


def _write_atomic(path, data):
    """Write to a temporary file, then rename it into place: an interrupted write never leaves a
    partial file under the real name."""
    tmp = "%s.tmp.%d" % (path, os.getpid())
    try:
        with open(tmp, "wb") as fh:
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


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 5

    def __init__(self, fetcher):
        self.fetcher = fetcher

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        why = V.check_https(newurl)
        if not why and self.fetcher.redirect_guard is not None:
            why = self.fetcher.redirect_guard(newurl)
        if why:
            raise ImportError_("refusing redirect from %s to %s: %s" % (req.full_url, newurl[:300], why))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Fetcher:
    """HTTPS GET with a cache directory and a minimum interval per host.

    Cached bodies live in CACHE/<host>/<sha256(url)[:24]>.body with a .meta
    JSON file (url, fetched_at, sha256, bytes, and etag / last_modified /
    checked_at when the server sent validators). offline=True serves only
    from the cache. Refuses non-https URLs and bodies over max_bytes.

    get() treats cached answers as immutable (use it for URLs that pin a full
    commit or revision). get_fresh() revalidates a mutable pointer with a
    conditional GET. max_requests bounds the network requests (retries
    included) made by this Fetcher; going over raises ImportError_.
    timeout is the per-request socket timeout in seconds.
    """

    def __init__(self, cache_dir, min_interval=1.0, offline=False, max_bytes=64 * 1024 * 1024,
                 timeout=60, retries=4, refresh=False, max_requests=None, opener=None):
        self.cache_dir = cache_dir
        self.min_interval = min_interval
        self.offline = offline
        self.max_bytes = max_bytes
        self.timeout = timeout
        self.retries = retries
        self.refresh = refresh
        self.max_requests = max_requests
        # Redirects are followed only to https URLs that pass the same checks as the first one,
        # plus redirect_guard(url) -> reason or None (a source can set it, e.g. for robots.txt).
        self.redirect_guard = None
        self._open = opener or urllib.request.build_opener(_SafeRedirect(self)).open
        self._last = {}
        self.requests = 0
        self.cache_hits = 0
        self.not_modified = 0

    def stats(self):
        return {"requests": self.requests, "cache_hits": self.cache_hits, "not_modified": self.not_modified}

    def _paths(self, url):
        host = urllib.parse.urlsplit(url).hostname or "unknown"
        h = sha256_hex(url.encode("utf-8"))[:24]
        d = os.path.join(self.cache_dir, re.sub(r"[^a-z0-9.-]", "_", host.lower()))
        return d, os.path.join(d, h + ".body"), os.path.join(d, h + ".meta")

    def cached_meta(self, url):
        _, body, meta = self._paths(url)
        if os.path.exists(body) and os.path.exists(meta):
            with open(meta, encoding="utf-8") as fh:
                return json.load(fh)
        return None

    def _cached_body(self, url):
        _, body, meta = self._paths(url)
        if os.path.exists(body) and os.path.exists(meta):
            with open(body, "rb") as fh:
                return fh.read()
        return None

    def _check(self, url):
        why = V.check_https(url)
        if why:
            raise ImportError_("refusing URL %s: %s" % (url[:120], why))

    def _request(self, url, limit, headers=None):
        """One logical GET with rate limit, retries and budget. Returns (status, body or None, headers)."""
        host = urllib.parse.urlsplit(url).hostname
        delay = 0.0
        for attempt in range(self.retries + 1):
            if self.max_requests is not None and self.requests >= self.max_requests:
                raise ImportError_("request budget of %d requests for this run is used up (next: %s)" % (
                    self.max_requests, url[:120]))
            wait = self._last.get(host, 0) + self.min_interval - time.monotonic()
            if max(wait, delay) > 0:
                time.sleep(max(wait, delay))
            self._last[host] = time.monotonic()
            self.requests += 1
            h = {"User-Agent": USER_AGENT, "Accept": "*/*"}
            h.update(headers or {})
            req = urllib.request.Request(url, headers=h)
            try:
                with self._open(req, timeout=self.timeout) as resp:
                    declared = resp.headers.get("Content-Length")
                    if declared and declared.isdigit() and int(declared) > limit:
                        raise ImportError_("response too large (%s bytes > %d): %s" % (declared, limit, url))
                    data = resp.read(limit + 1)
                    if len(data) > limit:
                        raise ImportError_("response exceeds %d bytes: %s" % (limit, url))
                    return getattr(resp, "status", 200), data, resp.headers
            except urllib.error.HTTPError as e:
                if e.code == 304:
                    return 304, None, e.headers
                if e.code in (429, 500, 502, 503, 504) and attempt < self.retries:
                    ra = _retry_after(e.headers.get("Retry-After", "") if e.headers else "")
                    delay = min(ra, 120.0) if ra is not None else min(2.0 * (2 ** attempt), 60.0)
                    log("  HTTP %d for %s, retrying in %.0fs" % (e.code, url, delay))
                    continue
                raise ImportError_("HTTP %d for %s" % (e.code, url))
            except (urllib.error.URLError, OSError) as e:
                if attempt < self.retries:
                    delay = min(2.0 * (2 ** attempt), 60.0)
                    continue
                raise ImportError_("fetch failed for %s: %s" % (url, e))
        raise ImportError_("fetch failed for %s" % url)

    def _store(self, url, data, headers, now):
        d, body, meta = self._paths(url)
        os.makedirs(d, exist_ok=True)
        _write_atomic(body, data)
        info = {"url": url, "fetched_at": now, "checked_at": now, "sha256": sha256_hex(data), "bytes": len(data)}
        if headers is not None:
            for name, key in (("ETag", "etag"), ("Last-Modified", "last_modified")):
                v = headers.get(name)
                if v and len(v) <= 256:
                    info[key] = v
        _write_atomic(meta, json.dumps(info, indent=1, sort_keys=True).encode("utf-8"))
        return info

    def get(self, url, max_bytes=None):
        """Return the response body (bytes), from the cache when present. Raises ImportError_ on failure."""
        self._check(url)
        limit = max_bytes or self.max_bytes
        if not self.refresh:
            data = self._cached_body(url)
            if data is not None:
                self.cache_hits += 1
                return data
        if self.offline:
            raise ImportError_("not in cache (offline): %s" % url)
        _, data, headers = self._request(url, limit)
        self._store(url, data, headers, int(time.time()))
        return data

    def get_fresh(self, url, max_bytes=None):
        """Revalidate a mutable URL. Returns (body, meta, changed).

        Sends If-None-Match / If-Modified-Since from the cached meta when it
        has them; a 304 answer costs one small request and returns the cached
        body. changed is True when the body differs (by SHA-256) from the copy
        cached before this call, or nothing was cached. Offline, the cached
        copy is returned with changed=False (ImportError_ if there is none).
        """
        self._check(url)
        limit = max_bytes or self.max_bytes
        old_meta = self.cached_meta(url)
        old = self._cached_body(url) if old_meta else None
        if self.offline:
            if old is None:
                raise ImportError_("not in cache (offline): %s" % url)
            self.cache_hits += 1
            return old, old_meta, False
        headers = {}
        if old is not None:
            if old_meta.get("etag"):
                headers["If-None-Match"] = old_meta["etag"]
            if old_meta.get("last_modified"):
                headers["If-Modified-Since"] = old_meta["last_modified"]
        status, data, rh = self._request(url, limit, headers)
        now = int(time.time())
        if status == 304:
            if old is None:
                raise ImportError_("HTTP 304 without a cached copy for %s" % url)
            self.not_modified += 1
            old_meta["checked_at"] = now
            _, _, meta = self._paths(url)
            _write_atomic(meta, json.dumps(old_meta, indent=1, sort_keys=True).encode("utf-8"))
            return old, old_meta, False
        info = self._store(url, data, rh, now)
        return data, info, old_meta is None or old_meta.get("sha256") != info["sha256"]

    def get_json(self, url, max_bytes=None):
        return self._json(url, self.get(url, max_bytes))

    def get_json_fresh(self, url, max_bytes=None):
        data, meta, changed = self.get_fresh(url, max_bytes)
        return self._json(url, data), meta, changed

    @staticmethod
    def _json(url, data):
        try:
            return json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as e:
            raise ImportError_("invalid JSON from %s: %s" % (url, e))


# ---------------------------------------------------------------- licenses

# Hugging Face license ids (lowercase) to SPDX identifiers. Anything not listed
# becomes LicenseRef-hf-<id> and is never treated as permissive.
HF_TO_SPDX = {
    "apache-2.0": "Apache-2.0", "mit": "MIT", "bsd-2-clause": "BSD-2-Clause", "bsd-3-clause": "BSD-3-Clause",
    "bsd-3-clause-clear": "BSD-3-Clause-Clear", "isc": "ISC", "unlicense": "Unlicense", "cc0-1.0": "CC0-1.0",
    "cc-by-4.0": "CC-BY-4.0", "cc-by-3.0": "CC-BY-3.0", "cc-by-sa-4.0": "CC-BY-SA-4.0", "cc-by-sa-3.0": "CC-BY-SA-3.0",
    "cc-by-nc-4.0": "CC-BY-NC-4.0", "cc-by-nc-sa-4.0": "CC-BY-NC-SA-4.0", "cc-by-nc-nd-4.0": "CC-BY-NC-ND-4.0",
    "cc-by-nc-2.0": "CC-BY-NC-2.0", "cc-by-nd-4.0": "CC-BY-ND-4.0", "odc-by": "ODC-By-1.0", "odbl": "ODbL-1.0",
    "pddl": "PDDL-1.0", "cdla-sharing-1.0": "CDLA-Sharing-1.0", "cdla-permissive-2.0": "CDLA-Permissive-2.0",
    "mpl-2.0": "MPL-2.0", "lgpl-3.0": "LGPL-3.0-only", "gpl-3.0": "GPL-3.0-only", "agpl-3.0": "AGPL-3.0-only",
    "gpl-2.0": "GPL-2.0-only", "artistic-2.0": "Artistic-2.0", "bsl-1.0": "BSL-1.0", "zlib": "Zlib",
    "wtfpl": "WTFPL", "creativeml-openrail-m": "CreativeML-OpenRAIL-M",
}

# Licenses under which redistribution of weights needs only the notices that
# travel with the files. Used to choose the initial dataset; never written as
# a claim of permission.
PERMISSIVE = {"Apache-2.0", "MIT", "BSD-2-Clause", "BSD-3-Clause", "BSD-3-Clause-Clear", "ISC", "Unlicense",
              "CC0-1.0", "CC-BY-4.0", "Zlib", "BSL-1.0"}

SPDX_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+-]{0,63}$")


def license_from_hf(value):
    """Map a Hugging Face license field to (expression, known_spdx: bool) or None if absent/unknown."""
    if isinstance(value, list):
        value = value[0] if len(value) == 1 else ",".join(str(v) for v in value)
    if not isinstance(value, str) or not value.strip():
        return None
    v = value.strip().lower()
    if v in ("unknown", "none", "n/a"):
        return None
    if v in HF_TO_SPDX:
        return HF_TO_SPDX[v], True
    ref = re.sub(r"[^a-z0-9.-]+", "-", v).strip("-")[:48] or "other"
    return "LicenseRef-hf-" + ref, False


def license_from_spdx(value):
    """Normalize an archive-provided SPDX id. Returns (expression, known) or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    v = value.strip()
    for spdx in list(HF_TO_SPDX.values()):
        if spdx.lower() == v.lower():
            return spdx, True
    if v.startswith("LicenseRef-") and SPDX_ID.match(v):
        return v, False
    return license_from_hf(v)


# ---------------------------------------------------------------- files and roles

WEIGHT_EXT = (".safetensors", ".gguf", ".bin", ".pt", ".pth", ".ckpt", ".onnx", ".h5", ".msgpack", ".pkl",
              ".npz", ".tflite", ".mlmodel", ".nemo", ".pte", ".ggml", ".basalt")
PICKLE_EXT = (".bin", ".pt", ".pth", ".ckpt", ".pkl")


def role_for_path(path):
    """Heuristic role for a file whose source gives none. A claim by the importer, see README."""
    base = path.rsplit("/", 1)[-1].lower()
    if base.startswith(("license", "licence", "copying", "notice")) or base in ("use_policy.md",):
        return "license"
    if base in ("readme.md", "model_card.md"):
        return "model-card"
    if base.endswith(WEIGHT_EXT) and not base.startswith("training_args"):
        return "weights"
    if base.startswith(("tokenizer", "vocab", "merges", "special_tokens", "added_tokens", "spiece", "sentencepiece")) \
            or base.endswith((".tiktoken", ".spm")) or base == "normalizer.json":
        return "tokenizer"
    if base.endswith((".json", ".yaml", ".yml", ".toml")) and ("config" in base or base in ("modules.json",)):
        return "config"
    return "other"


def package_format(files, declared=None):
    if declared:
        d = declared.strip().lower()
        if d in ("safetensors", "gguf", "onnx", "ggml", "mlx"):
            return d
    exts = set()
    for f in files:
        if f.get("role") == "weights":
            base = f["path"].lower()
            for e in WEIGHT_EXT:
                if base.endswith(e):
                    exts.add(e.lstrip("."))
    if not exts:
        return "other"
    if len(exts) == 1:
        e = exts.pop()
        return {"bin": "pytorch-bin", "pt": "pytorch", "pth": "pytorch", "ckpt": "ckpt"}.get(e, e)
    return "mixed"


def package_title(repo, fmt, quantization=None, converted=False):
    """Title from the upstream publisher/model id, plus what tells this package apart.

    The archive (6529 AI, OpenFace) is never named in a title: it is a distribution source, recorded in
    imported_from. Adds the quantization, and for a package converted from the upstream files its
    format, unless the repository id already says so.
    """
    parts = [repo]
    low = repo.lower()
    if converted and fmt and fmt not in ("other", "mixed") and fmt.lower() not in low:
        parts.append({"gguf": "GGUF", "onnx": "ONNX", "mlx": "MLX", "ggml": "GGML"}.get(fmt, fmt))
    if quantization and quantization.lower() not in low:
        parts.append(quantization)
    return " ".join(parts)


# ---------------------------------------------------------------- records

class Record:
    """Neutral description of one package from one archive.

    Built by source modules; turned into templates by build_listing().
    """

    def __init__(self, archive, key, source_url):
        self.archive = archive          # "openface" | "6529"
        self.key = key                  # dedup key: upstream id @ revision # locator
        self.source_url = source_url    # archive document the record came from
        self.upstream_id = ""           # e.g. hf:microsoft/VibeVoice-1.5B
        self.title = ""
        self.publisher = ""
        self.r = ""
        self.revision = ""
        self.license = ""
        self.license_known = False
        self.license_url = ""
        self.format = "other"
        self.size = 0
        self.files = []                 # dicts: path, size, sha256 (or ""), role
        self.size_matches_files = False
        self.x = None                   # v1 infohash
        self.btmh = None                # "1220..." v2 multihash
        self.ipfs = []                  # package-level CIDs (v1 base32)
        self.downloads = []
        self.manifest = None            # (sha256, uri) external complete manifest
        self.quantization = None
        self.architecture = None
        self.base_models = []
        self.categories = ["model"]
        self.content = ""
        self.created_at = 0             # source observation time, see README "created_at policy"
        self.published = None           # (unix seconds, basis): documented upstream publication date, or None
        self.claims = []                # label specs, see make_label_specs in sources
        self.notes = []                 # free text for the summary
        self.facts = {}                 # which source each field came from
        self.cls = "initial"            # initial | review
        self.review_reasons = []
        self.related = []

    def review(self, reason):
        if reason not in self.review_reasons:
            self.review_reasons.append(reason)
        self.cls = "review"


def published_tag(published):
    """["published", unix seconds, basis] (SCHEMA.md section 2) from (unix seconds, basis)."""
    ts, basis = published
    return ["published", str(int(ts))] + ([basis] if basis else [])


def event_published(ev):
    """(unix seconds, basis) from a signed listing's published tag, or None when absent or unusable."""
    if not isinstance(ev, dict):
        return None
    ts = V.published_at(ev)
    if ts is None:
        return None
    return ts, V.published_basis(ev) or None


def earliest_published(*dates):
    """The earliest of several (unix seconds, basis) dates, ignoring None: mirrors and rediscoveries of a
    package never make it newer than its first documented publication."""
    known = [d for d in dates if d]
    return min(known, key=lambda d: (int(d[0]), d[1] or "")) if known else None


def file_tag(f):
    t = ["file", f["path"], str(f["size"])]
    if f.get("sha256") or f.get("role"):
        t.append(f.get("sha256") or "")
    if f.get("role"):
        t.append(f["role"])
    return t


def _fits(tmpl):
    return len(tmpl["tags"]) <= TEMPLATE_TAGS and len(compact(tmpl).encode("utf-8")) <= TEMPLATE_BYTES


def omi_manifest(files):
    """omi-manifest-0.2 document (SCHEMA.md section 4) as canonical bytes."""
    doc = {"format": "omi-manifest-0.2",
           "files": [dict({"path": f["path"], "size_bytes": int(f["size"]), "sha256": f["sha256"]},
                          **({"role": f["role"]} if f.get("role") else {}))
                     for f in sorted(files, key=lambda f: f["path"].encode("utf-8"))]}
    return canonical_json(doc)


def build_listing(rec, manifest_dir=None, manifest_base_url=None):
    """Return (template, info) for a Record. Raises ImportError_ if it cannot fit.

    info: {"files_inline": n, "files_total": m, "manifest_written": path or None}
    """
    kind = V.KIND_TORRENT if rec.x else V.KIND_LISTING
    head = [["t", V.PROFILE_MARKER]]
    for c in rec.categories:
        head.append(["t", c])
    head += [["title", rec.title], ["publisher", rec.publisher], ["r", rec.r], ["revision", rec.revision],
             ["license", rec.license], ["license_url", rec.license_url], ["format", rec.format],
             ["size", str(rec.size)]]
    if rec.quantization:
        head.append(["quantization", rec.quantization])
    if rec.architecture:
        head.append(["architecture", rec.architecture])
    for b in rec.base_models:
        head.append(["base_model", b])
    if rec.published:
        head.append(published_tag(rec.published))
    loc = []
    if rec.x:
        loc.append(["x", rec.x])
    if rec.btmh:
        loc.append(["i", "btmh:" + rec.btmh])
    for cid in rec.ipfs:
        loc.append(["i", "ipfs:" + cid])
    for u in rec.downloads:
        loc.append(["download", u])
    # attribution: extra provenance tags a source sets, e.g. ["source", "nostrface", <event id>, <author>].
    tail = [["imported_from", rec.archive, rec.key, rec.source_url]] + [list(t) for t in getattr(rec, "attribution", ())]

    files = sorted(rec.files, key=lambda f: f["path"].encode("utf-8"))
    all_digest = all(HEX64.match(f.get("sha256") or "") for f in files)
    complete_possible = bool(files) and all_digest and rec.size_matches_files
    manifest = rec.manifest
    info = {"files_inline": 0, "files_total": len(files), "manifest_written": None}

    def assemble(inline, with_index, complete, manifest_ref, note):
        tags = list(head)
        if manifest_ref:
            tags.append(["manifest", manifest_ref[0], manifest_ref[1]])
        tags.append(["files_complete", "true" if complete else "false"])
        tags += loc
        tags += [file_tag(f) for f in inline]
        if with_index:
            seen = set()
            for f in inline:
                d = f.get("sha256")
                if f.get("role") == "weights" and d and d not in seen:
                    seen.add(d)
                    tags.append(["i", "sha256:" + d])
        tags += tail
        content = rec.content + (("\n\n" + note) if note else "")
        return {"kind": kind, "content": content, "tags": tags}

    # 1. everything inline
    t = assemble(files, True, complete_possible, manifest, "")
    if _fits(t):
        info["files_inline"] = len(files)
        return t, info
    t = assemble(files, False, complete_possible, manifest, "")
    if _fits(t):
        info["files_inline"] = len(files)
        return t, info

    # 2. too large: need an external manifest for completeness
    if manifest is None and complete_possible and manifest_dir and manifest_base_url:
        body = omi_manifest(files)
        digest = sha256_hex(body)
        os.makedirs(manifest_dir, exist_ok=True)
        path = os.path.join(manifest_dir, digest + ".json")
        _write_atomic(path, body)
        manifest = (digest, manifest_base_url.rstrip("/") + "/" + digest + ".json")
        info["manifest_written"] = path
    # Inline the weight files first, then others, as many as fit. Never claim completeness.
    ordered = [f for f in files if f.get("role") == "weights"] + [f for f in files if f.get("role") != "weights"]
    lo, hi, best = 0, len(ordered), None
    while lo <= hi:
        mid = (lo + hi) // 2
        inline = sorted(ordered[:mid], key=lambda f: f["path"].encode("utf-8"))
        where = ("the manifest referenced by the manifest tag" if manifest else
                 "no published manifest; the importer had no place to publish one")
        note = ("File list is partial: %d of %d files are listed inline because the full list exceeds the "
                "event size limit. Complete list: %s." % (mid, len(files), where))
        cand = assemble(inline, True, False, manifest, note)
        if _fits(cand):
            best, lo = (cand, mid), mid + 1
        else:
            hi = mid - 1
    if best is None:
        raise ImportError_("listing does not fit the event limits even without file tags")
    info["files_inline"] = best[1]
    return best[0], info


# ---------------------------------------------------------------- fingerprints and state

def fingerprint(tmpl):
    """Stable identity of a template's statement: kind, content and tags without supersedes.

    created_at is excluded, so a change of timestamp policy alone is not a change.
    """
    tags = [t for t in tmpl.get("tags", []) if not (t and t[0] == "e" and len(t) >= 4 and t[3] == "supersedes")]
    return sha256_hex(canonical_json({"kind": tmpl.get("kind"), "content": tmpl.get("content", ""), "tags": tags}))


IDENTITY_LOCATOR_PREFIXES = ("btih:", "btmh:", "ipfs:", "sha256:")


def content_identity(tmpl):
    """Package and file-set identity of a listing template or signed listing (hex SHA-256).

    Covers: kind, the archive and key of the imported_from tag (upstream id,
    upstream revision and package locator; for 6529 the key does not contain
    the registry commit), the sorted file list as (path, size, sha256), the
    package locators (x, and i tags btih/btmh/ipfs/sha256) and the license tag.

    Excludes everything that can change while the package stays the same:
    content (prose), the imported_from source URL (which for 6529 names the
    registry commit), created_at, supersedes tags, titles, roles, manifest
    references and other descriptive tags. A 6529 registry commit bump with
    unchanged files therefore keeps the identity. `i sha256:` tags that only
    repeat a listed file digest are dropped, so an index tag that was left out
    to fit the size limit does not change the identity.
    """
    tags = [t for t in tmpl.get("tags", []) if isinstance(t, list) and t and isinstance(t[0], str)]
    imp = next(([str(x) for x in t[1:3]] for t in tags if t[0] == "imported_from" and len(t) >= 3), None)
    files = sorted(([str(t[1]), str(t[2]), str(t[3]) if len(t) > 3 else ""]
                    for t in tags if t[0] == "file" and len(t) >= 3),
                   key=lambda f: (f[0].encode("utf-8"), f[1], f[2]))
    digests = {f[2] for f in files if f[2]}
    locs = set()
    for t in tags:
        if t[0] == "x" and len(t) > 1:
            locs.add("btih:" + str(t[1]).lower())
        elif t[0] == "i" and len(t) > 1 and str(t[1]).startswith(IDENTITY_LOCATOR_PREFIXES):
            v = str(t[1])
            if v.startswith("sha256:") and v[len("sha256:"):] in digests:
                continue
            locs.add(v)
    lic = next((str(t[1]) for t in tags if t[0] == "license" and len(t) > 1), "")
    doc = {"v": 1, "kind": tmpl.get("kind"), "imported_from": imp, "files": files,
           "locators": sorted(locs), "license": lic}
    return sha256_hex(canonical_json(doc))


def import_key(ev):
    for t in ev.get("tags", []):
        if t and t[0] == "imported_from" and len(t) >= 3:
            return t[1], t[2]
    return None


class State:
    """Per-importer state file: what earlier runs emitted and what a node holds.

    {"version": 1, "records": {key: {"fingerprint", "archive", "event_id", "author", "created_at",
                                       "status": "emitted"|"published", "updated": unix}}}
    """

    def __init__(self, path):
        self.path = path
        self.data = {"version": 1, "records": {}}
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                self.data = json.load(fh)
            if self.data.get("version") != 1:
                raise SystemExit("unsupported state file version in %s" % path)

    def get(self, key):
        return self.data["records"].get(key)

    def put(self, key, **kw):
        rec = self.data["records"].setdefault(key, {})
        rec.update({k: v for k, v in kw.items() if v is not None})

    def save(self):
        if not self.path:
            return
        d = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(d, exist_ok=True)
        _write_atomic(self.path, (json.dumps(self.data, indent=1, sort_keys=True) + "\n").encode("utf-8"))


def read_events(path):
    """Read signed events from a JSON array (omi search --json) or JSONL (strfry scan/export, nak)."""
    with open(path, encoding="utf-8") as fh:
        data = fh.read()
    s = data.lstrip()
    out = []
    if s.startswith("["):
        arr = json.loads(s)
        out = [e for e in arr if isinstance(e, dict)]
    else:
        for line in data.splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    return out


class NodeIndex:
    """What an existing node already holds, keyed by import key."""

    def __init__(self, events, author=None):
        self.listings = {}   # key -> list of events (newest first)
        self.labels = set()  # (author, target, claim, method, locator)
        self.locators = {}   # (author, locator) -> key
        self.digests = {}    # weight sha256 -> set of (event id, title, key)
        self.author = author
        for ev in events:
            if not isinstance(ev, dict) or "id" not in ev:
                continue
            if ev.get("kind") == V.KIND_LABEL:
                tv = lambda n: V.tag_value(ev, n)  # noqa: E731
                ls = [t for t in ev.get("tags", []) if t and t[0] == "l" and len(t) > 1]
                for t in ev.get("tags", []):
                    if t and t[0] == "e" and len(t) > 1:
                        self.labels.add((ev.get("pubkey"), t[1], ls[0][1] if ls else None, tv("method"),
                                         tv("locator")))
                continue
            if ev.get("kind") not in (V.KIND_TORRENT, V.KIND_LISTING):
                continue
            k = import_key(ev)
            title = V.tag_value(ev, "title") or ""
            for d in V.weight_digests(ev):
                self.digests.setdefault(d, set()).add((ev["id"], title, k[1] if k else ""))
            if not k:
                continue
            self.listings.setdefault(k[1], []).append(ev)
            for loc in V.locators(ev):
                self.locators[(ev.get("pubkey"), loc)] = k[1]
        for k in self.listings:
            self.listings[k].sort(key=lambda e: (-e.get("created_at", 0), e["id"]))

    def latest(self, key):
        """Newest listing for key by our author (or any author if none given)."""
        for ev in self.listings.get(key, []):
            if self.author is None or ev.get("pubkey") == self.author:
                return ev
        return None

    def superseded_ids(self):
        out = set()
        for evs in self.listings.values():
            for ev in evs:
                for t in ev.get("tags", []):
                    if t and t[0] == "e" and len(t) >= 4 and t[3] == "supersedes":
                        out.add(t[1])
        return out


# ---------------------------------------------------------------- labels

def label_template(target, claim, result, method, observed_at, content, locator=None, evidence=None,
                   created_at=None):
    tags = [["t", V.PROFILE_MARKER], ["L", V.NAMESPACE], ["l", claim, V.NAMESPACE], ["e", target],
            ["result", result], ["observed_at", str(int(observed_at))], ["method", method]]
    if locator:
        tags.append(["locator", locator])
    for ev in evidence or []:
        tags.append(["evidence"] + list(ev))
    t = {"kind": V.KIND_LABEL, "content": content, "tags": tags}
    if created_at is not None:
        t["created_at"] = int(created_at)
    return t


def iso_to_unix(s):
    """Parse 2026-12-11T07:38:44Z (or with offset/fraction) to unix seconds; None if unparseable."""
    import datetime
    if not isinstance(s, str):
        return None
    s = s.strip().replace("Z", "+00:00")
    try:
        d = datetime.datetime.fromisoformat(s)
    except ValueError:
        m = re.match(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?([+-]\d\d:\d\d)$", s)
        if not m:
            return None
        d = datetime.datetime.fromisoformat(m.group(1) + m.group(3))
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return int(d.timestamp())


def hf_url(repo, rev, path=None, kind="blob"):
    base = "https://huggingface.co/%s" % repo
    if path is None:
        return "%s/tree/%s" % (base, rev)
    return "%s/%s/%s/%s" % (base, kind, rev, urllib.parse.quote(path, safe="/"))
