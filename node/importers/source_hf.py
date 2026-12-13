"""Hugging Face Hub as the upstream source of facts (public API, no token).

Used to check archive claims against what the upstream publisher's
repository declares at a pinned revision: file paths, sizes, SHA-256 of LFS
files, git blob SHA-1 of other files, and the declared license.

Model weights are never downloaded. With small_files=True, files that are
NOT stored in LFS and are at most SMALL_LIMIT (10 MiB) bytes (configs, tokenizers,
model cards) are fetched so their SHA-256 can be computed after checking
their git blob SHA-1 against the API. LFS files are never fetched.
"""

import hashlib
import urllib.parse

from importer_common import HEX40, HF_REPO, ImportError_, iso_to_unix, license_from_hf

API = "https://huggingface.co/api/models/%s/revision/%s?blobs=true"
SMALL_LIMIT = 10 * 1024 * 1024  # Hugging Face stores larger files in LFS
# The Hub documents createdAt as the repository's creation date, with 2022-03-02T23:29:04Z as its lowest value:
# the Hub began storing creation dates then, and repositories created earlier carry a date from that migration
# (observed: 23:29:04 and 23:29:05 on that day). Any date before the end of that day is therefore treated as
# unknown, never as the publication date.
UNKNOWN_BEFORE = "2022-03-03T00:00:00Z"
PUBLISHED_BASIS = "huggingface:createdAt"


def info_url(repo, rev):
    return API % (repo, rev)


def fetch_info(fetcher, repo, rev):
    if not HF_REPO.match(repo or "") or not HEX40.match(rev or ""):
        raise ImportError_("invalid Hugging Face repository or revision: %r@%r" % (repo, rev))
    info = fetcher.get_json(info_url(repo, rev), max_bytes=16 * 1024 * 1024)
    if not isinstance(info, dict) or not isinstance(info.get("siblings"), list):
        raise ImportError_("Hugging Face API returned no file list for %s@%s" % (repo, rev))
    if info.get("sha") and info["sha"] != rev:
        raise ImportError_("Hugging Face API answered for revision %s, not %s" % (info["sha"], rev))
    return info


def published_of(info):
    """(unix seconds, basis) of the repository's first publication on the Hub, or None when unknown.

    Uses createdAt from the API answer the importers already fetch. lastModified is the last commit, not a
    publication date, and is never used. A date from the day the Hub began keeping dates means "created
    before that" and gives None.
    """
    ts = iso_to_unix(info.get("createdAt")) if isinstance(info, dict) else None
    if not ts or ts < iso_to_unix(UNKNOWN_BEFORE):
        return None
    return ts, PUBLISHED_BASIS


def files_of(info):
    """{path: {"size", "sha256" (LFS only, else None), "git_sha1", "lfs"}} from an API answer."""
    out = {}
    for s in info.get("siblings", []):
        p = s.get("rfilename")
        if not isinstance(p, str):
            continue
        lfs = s.get("lfs") or None
        out[p] = {"size": (lfs or {}).get("size", s.get("size")),
                  "sha256": (lfs or {}).get("sha256"),
                  "git_sha1": s.get("blobId"),
                  "lfs": bool(lfs)}
    return out


def license_of(info):
    """(expression, known, raw) from cardData.license or a license: tag, or None."""
    raw = (info.get("cardData") or {}).get("license")
    if not raw:
        tags = [t for t in info.get("tags", []) if isinstance(t, str) and t.startswith("license:")]
        raw = tags[0][len("license:"):] if len(tags) == 1 else None
    lic = license_from_hf(raw)
    return (lic[0], lic[1], raw) if lic else None


def quantized_from(info, repo, package_quantized):
    """Base models this repository revision is a quantization of, as ["hf:<repo>", ...]; [] if not explicit.

    Evidence, in order: the Hub's relation tags "base_model:quantized:<repo>" in the API answer at the
    pinned revision; else, only for a package that is itself quantized (GGUF or a quantization tag), a
    single cardData.base_model. Fine-tunes, adapters and merges are not recorded (they are different
    models). Names and titles are never used.
    """
    out = []
    for t in info.get("tags") or []:
        if isinstance(t, str) and t.startswith("base_model:quantized:"):
            b = t[len("base_model:quantized:"):]
            if HF_REPO.match(b) and b != repo and "hf:" + b not in out:
                out.append("hf:" + b)
    if out or not package_quantized:
        return out
    if any(isinstance(t, str) and t.startswith("base_model:") for t in info.get("tags") or []):
        return []  # the Hub states a relation, and it is not "quantized"
    b = (info.get("cardData") or {}).get("base_model")
    if isinstance(b, list) and len(b) == 1:
        b = b[0]
    if isinstance(b, str) and HF_REPO.match(b) and b != repo:
        return ["hf:" + b]
    return []


def small_file_hashes(fetcher, repo, rev, files):
    """Fetch non-LFS files <= SMALL_LIMIT; return {path: sha256} for those whose git blob SHA-1 matches.

    Returns (hashes, problems). Never fetches LFS files, and never a file whose name marks it as model
    weights (for example a small .bin or .safetensors file kept outside LFS).
    """
    from importer_common import role_for_path
    hashes, problems = {}, []
    for path, f in sorted(files.items()):
        if f["lfs"] or not isinstance(f["size"], int) or f["size"] > SMALL_LIMIT:
            continue
        if role_for_path(path) == "weights":
            continue
        url = "https://huggingface.co/%s/resolve/%s/%s" % (repo, rev, urllib.parse.quote(path, safe="/"))
        try:
            data = fetcher.get(url, max_bytes=SMALL_LIMIT)
        except ImportError_ as e:
            problems.append(str(e))
            continue
        blob = hashlib.sha1(b"blob %d\x00" % len(data) + data).hexdigest()
        if len(data) != f["size"] or (f["git_sha1"] and blob != f["git_sha1"]):
            problems.append("%s: fetched bytes do not match the API's size or git blob SHA-1" % path)
            continue
        hashes[path] = hashlib.sha256(data).hexdigest()
    return hashes, problems


def compare(declared, upstream, small_hashes=None):
    """Compare declared package files with upstream files.

    declared: list of {"path" (upstream path), "size", "sha256", "git_sha1" (optional)}.
    Returns dict: ok (bool), compared (n), by ("sha256", "git_sha1", "size"), mismatches, missing.
    A file counts as matched only by sha256 or git blob SHA-1 equality plus size.
    """
    small_hashes = small_hashes or {}
    res = {"ok": True, "compared": 0, "by_sha256": 0, "by_git_sha1": 0, "size_only": 0,
           "mismatches": [], "missing": []}
    for f in declared:
        u = upstream.get(f["path"])
        if u is None:
            res["missing"].append(f["path"])
            res["ok"] = False
            continue
        res["compared"] += 1
        if u["size"] != f["size"]:
            res["mismatches"].append("%s: size %s upstream vs %s declared" % (f["path"], u["size"], f["size"]))
            res["ok"] = False
            continue
        up_sha = u["sha256"] or small_hashes.get(f["path"])
        if up_sha and f.get("sha256"):
            if up_sha != f["sha256"]:
                res["mismatches"].append("%s: sha256 differs from upstream" % f["path"])
                res["ok"] = False
            else:
                res["by_sha256"] += 1
            continue
        if u["git_sha1"] and f.get("git_sha1"):
            if u["git_sha1"] != f["git_sha1"]:
                res["mismatches"].append("%s: git blob SHA-1 differs from upstream" % f["path"])
                res["ok"] = False
            else:
                res["by_git_sha1"] += 1
            continue
        res["size_only"] += 1
    return res
