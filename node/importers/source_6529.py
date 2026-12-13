"""6529 AI model registry (https://6529.io/ai/models/pinned) to OMI records.

Source: the public GitHub repository 6529-Collections/6529-ai (Apache-2.0) at a
pinned commit: pins/registry/index.json ("6529.ai.registry-index.v1"),
pins/registry/manifests/<entry>.json ("6529.ai.manifest.v2") and pins/ipfs.tsv.
The web page is a view of the same registry; the importer reads the repository
files, which carry an explicit license.

Package locator: the entry's IPFS folder CID, but only when that folder holds
exactly the entry's files. Several entries share one folder (for example a
model in two quantizations); the folder is then a different package and the
entry is rejected with that reason rather than given a misleading locator.
"""

import base64
import hashlib
import json
import re
import urllib.parse

import importer_common as C
import source_hf as HF
from importer_common import HEX40, HEX64, HF_REPO, ImportError_, V

REPO = "6529-Collections/6529-ai"
RAW = "https://raw.githubusercontent.com/%s/%s/%s"
COMMIT_API = "https://api.github.com/repos/%s/commits/%s"
INDEX = "pins/registry/index.json"
TSV = "pins/ipfs.tsv"
MANIFEST = "pins/registry/manifests/%s.json"
PINS_README = "pins/README.md"
ENTRY = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
INDEX_SCHEMA = "6529.ai.registry-index.v1"
MANIFEST_SCHEMA = "6529.ai.manifest.v2"


def raw_url(commit, path):
    return RAW % (REPO, commit, path)


def _commit_info(info, ref):
    sha = info.get("sha") if isinstance(info, dict) else None
    if not isinstance(sha, str) or not HEX40.match(sha):
        raise ImportError_("GitHub API returned no commit for %s" % ref)
    if HEX40.match(ref) and sha != ref:
        raise ImportError_("GitHub API answered for commit %s, not %s" % (sha, ref))
    when = C.iso_to_unix(((info.get("commit") or {}).get("committer") or {}).get("date"))
    return sha, when


def latest_commit(fetcher, ref="main"):
    """Resolve a branch (default main) to (commit sha, committer date unix) with one GitHub API request.

    The answer for a branch is a mutable pointer, so the cache is revalidated
    (conditional GET) instead of trusted. Offline, the cached answer is used.
    """
    data, meta, _ = fetcher.get_fresh(COMMIT_API % (REPO, ref), max_bytes=4 * 1024 * 1024)
    info = fetcher._json(COMMIT_API % (REPO, ref), data)
    sha, when = _commit_info(info, ref)
    pinned = COMMIT_API % (REPO, sha)
    if fetcher.cached_meta(pinned) is None:
        # Same answer, cached under the full sha (immutable), so resolve_commit(sha) needs no request.
        fetcher._store(pinned, data, None, meta.get("fetched_at") or 0)
    return sha, when


def resolve_commit(fetcher, ref="main"):
    """Return (commit sha, committer date unix). Full shas are cached as immutable; branches are revalidated."""
    if isinstance(ref, str) and HEX40.match(ref):
        return _commit_info(fetcher.get_json(COMMIT_API % (REPO, ref), max_bytes=4 * 1024 * 1024), ref)
    return latest_commit(fetcher, ref)


def raw_block_cid(data):
    """CIDv1, raw codec, sha2-256, base32: the CID of a single raw IPFS block."""
    mh = b"\x12\x20" + hashlib.sha256(data).digest()
    return "b" + base64.b32encode(b"\x01\x55" + mh).decode().rstrip("=").lower()


def parse_tsv(data):
    """{folder: {"dir": cid or None, "files": {name: {"cid","sha256","bytes"}}}}"""
    out = {}
    lines = data.decode("utf-8").splitlines()
    header = lines[0].split("\t") if lines else []
    if header[:5] != ["model", "file", "cid", "sha256", "bytes"]:
        raise ImportError_("unexpected ipfs.tsv header %r" % header[:5])
    for line in lines[1:]:
        row = line.split("\t")
        if len(row) < 5:
            continue
        model, name, cid, sha, size = row[:5]
        d = out.setdefault(model, {"dir": None, "files": {}})
        if name == "(directory)":
            d["dir"] = cid or None
        else:
            d["files"][name] = {"cid": cid, "sha256": sha, "bytes": int(size) if size.isdigit() else None}
    return out


def fetch(fetcher, commit=None, only=None):
    """Fetch index, ipfs.tsv, pins README and the manifests of the selected entries."""
    sha, when = resolve_commit(fetcher, commit or "main")
    index = fetcher.get_json(raw_url(sha, INDEX))
    fetcher.get(raw_url(sha, TSV))
    fetcher.get(raw_url(sha, PINS_README))
    names = [e.get("name") for e in index.get("models", []) if isinstance(e, dict)]
    for n in sorted(x for x in names if isinstance(x, str) and ENTRY.match(x)):
        if only and n not in only:
            continue
        fetcher.get(raw_url(sha, MANIFEST % n), max_bytes=4 * 1024 * 1024)
    return sha, when


class Registry:
    def __init__(self, fetcher, commit, commit_time):
        self.fetcher = fetcher
        self.commit = commit
        self.commit_time = commit_time
        self.index_url = raw_url(commit, INDEX)
        self.index_bytes = fetcher.get(self.index_url)
        self.index = json.loads(self.index_bytes.decode("utf-8"))
        if self.index.get("schema") != INDEX_SCHEMA:
            raise ImportError_("unsupported registry index schema %r" % self.index.get("schema"))
        self.tsv = parse_tsv(fetcher.get(raw_url(commit, TSV)))
        self.by_dir = {}
        for folder, d in self.tsv.items():
            if d["dir"]:
                self.by_dir.setdefault(d["dir"], []).append(folder)

    def entries(self):
        return [e for e in self.index.get("models", []) if isinstance(e, dict)]


def convert(reg, entry, use_hf=True):
    """Return a Record for one index entry. Raises ImportError_ with the rejection reason."""
    name = entry.get("name")
    if not isinstance(name, str) or not ENTRY.match(name):
        raise ImportError_("invalid entry name")
    if entry.get("kind") != "model":
        raise ImportError_("entry kind %r is not a model" % entry.get("kind"))
    murl = raw_url(reg.commit, MANIFEST % name)
    raw = reg.fetcher.get(murl, max_bytes=4 * 1024 * 1024)
    if C.sha256_hex(raw) != entry.get("manifestSha256"):
        raise ImportError_("manifest bytes do not match the index's manifestSha256")
    mcid = entry.get("manifestCid")
    if raw_block_cid(raw) != mcid:
        raise ImportError_("manifest bytes do not match the index's manifestCid")
    man = json.loads(raw.decode("utf-8"))
    if man.get("schema") != MANIFEST_SCHEMA:
        raise ImportError_("unsupported manifest schema %r" % man.get("schema"))
    files, seen = [], set()
    for f in man.get("files") or []:
        p, n, d = f.get("path"), f.get("bytes"), f.get("sha256")
        if not isinstance(p, str) or V.check_file_path(p):
            raise ImportError_("unsafe or invalid file path")
        if p in seen:
            raise ImportError_("duplicate file path %r" % p[:80])
        seen.add(p)
        if not isinstance(n, int) or isinstance(n, bool) or n < 0 or n > V.MAX_SAFE_INT:
            raise ImportError_("invalid size for %r" % p[:80])
        if not isinstance(d, str) or not HEX64.match(d):
            raise ImportError_("invalid sha256 for %r" % p[:80])
        role = f.get("role") if isinstance(f.get("role"), str) and re.match(r"^[a-z][a-z0-9-]{0,31}$", f["role"]) else ""
        files.append({"path": p, "size": n, "sha256": d, "role": role or C.role_for_path(p),
                      "source": f.get("source") if isinstance(f.get("source"), dict) else None,
                      "git_sha1": f.get("gitSha1") if isinstance(f.get("gitSha1"), str) else None})
    if not files:
        raise ImportError_("manifest lists no files")
    total = entry.get("totalBytes")
    if not isinstance(total, int) or total <= 0:
        raise ImportError_("invalid totalBytes")

    # Package locator: folder CID only if the folder holds exactly these files.
    dcid = entry.get("filesCid")
    try:
        V.parse_cid(dcid)
    except (ValueError, TypeError) as e:
        raise ImportError_("invalid filesCid: %s" % e)
    folders = reg.by_dir.get(dcid, [])
    if len(folders) != 1:
        raise ImportError_("filesCid is not the (directory) row of exactly one ipfs.tsv folder")
    fol = reg.tsv[folders[0]]["files"]
    want = {(f["path"], f["sha256"], f["size"]) for f in files}
    have = {(k, v["sha256"], v["bytes"]) for k, v in fol.items()}
    if want != have:
        extra = len(have - want)
        raise ImportError_("IPFS folder %s holds %d file(s) outside this entry (shared with other entries or "
                           "different); no package-level CID identifies this entry alone" % (folders[0], extra))

    # Upstream: the source of the weight files, else of any file.
    srcs = [(f["source"].get("repo"), f["source"].get("revision")) for f in files
            if f["source"] and f["role"] == "weights"]
    converted = not srcs
    if converted:
        srcs = [(f["source"].get("repo"), f["source"].get("revision")) for f in files if f["source"]]
    if not srcs:
        raise ImportError_("no file names an upstream source repository")
    repo, rev = max(sorted(set(srcs)), key=srcs.count)
    if not isinstance(repo, str) or not HF_REPO.match(repo) or not isinstance(rev, str) or not HEX40.match(rev):
        raise ImportError_("invalid upstream source %r@%r" % (repo, rev))

    lic = man.get("license") or {}
    norm = C.license_from_spdx(lic.get("spdx"))
    if norm is None and isinstance(lic.get("name"), str) and lic["name"].strip():
        # A named license without an SPDX id (for example a model-specific license).
        slug = re.sub(r"[^A-Za-z0-9.]+", "-", lic["name"].strip()).strip("-")[:48]
        norm = ("LicenseRef-6529-" + slug, False) if slug else None
    if norm is None:
        raise ImportError_("no license in the manifest")
    key = "6529:%s@%s#ipfs:%s" % (name, rev, dcid)
    r = C.Record("6529", key, murl)
    r.upstream_id = "hf:%s" % repo
    r.license, r.license_known = norm
    r.revision = rev
    r.r = C.hf_url(repo, rev)
    r.ipfs = [dcid]
    r.manifest = (entry["manifestSha256"], "ipfs://" + mcid)
    r.size = total
    r.size_matches_files = sum(f["size"] for f in files) == total
    r.files = [{k: f[k] for k in ("path", "size", "sha256", "role")} for f in files]
    r.format = C.package_format(r.files, man.get("format"))
    if isinstance(man.get("quantization"), str) and re.match(r"^[A-Za-z0-9_.-]{1,32}$", man["quantization"]):
        r.quantization = man["quantization"]
    if isinstance(man.get("architecture"), str) and re.match(r"^[A-Za-z0-9_.-]{1,64}$", man["architecture"]):
        r.architecture = man["architecture"]
    r.publisher = man.get("publisher") if isinstance(man.get("publisher"), str) and man["publisher"].strip() \
        else repo.split("/")[0]
    r.title = C.package_title(repo, r.format, r.quantization, converted or bool(man.get("conversion")))
    if V.utf8_len(r.title) > V.LIMITS["short"] or V.utf8_len(r.publisher) > V.LIMITS["short"]:
        raise ImportError_("title or publisher longer than 256 bytes")
    r.created_at = reg.commit_time
    lic_src = [f for f in files if f["role"] == "license" and f["source"]]
    if lic_src:
        s = lic_src[0]["source"]
        r.license_url = C.hf_url(s["repo"], s["revision"], s["path"])
    elif isinstance(lic.get("url"), str) and V.check_https(lic["url"]) is None:
        r.license_url = lic["url"]
    else:
        r.license_url = C.hf_url(repo, rev, "README.md")
    cls = lic.get("class")
    cond = lic.get("conditions") or {}
    if cls != "permissive":
        r.review("6529 license class %r: %s" % (cls, str(cond.get("summary") or "conditions apply")[:300]))
    if r.license not in C.PERMISSIVE:
        r.review("license %s is not in the importer's permissive list" % r.license)
    if converted or man.get("conversion"):
        conv = man.get("conversion") or {}
        r.review("converted by 6529 (%s); weight files are not the upstream publisher's files" %
                 str(conv.get("tool") or "conversion tool not named")[:120])
        r.base_models.append("hf:%s@%s" % (repo, rev))
        r.categories.append("converted")

    # Upstream facts check per source repository.
    checked = {"files": 0, "by_sha256": 0, "by_git_sha1": 0, "unsourced": [], "problems": [], "mismatch": [],
               "evidence": []}
    if use_hf:
        by_src = {}
        for f in files:
            if f["source"]:
                by_src.setdefault((f["source"].get("repo"), f["source"].get("revision")), []).append(f)
            else:
                checked["unsourced"].append(f["path"])
        for (srepo, srev), fs in sorted(by_src.items()):
            try:
                info = HF.fetch_info(reg.fetcher, srepo, srev)
            except ImportError_ as e:
                checked["problems"].append(str(e))
                continue
            meta = reg.fetcher.cached_meta(HF.info_url(srepo, srev)) or {}
            checked["evidence"].append((HF.info_url(srepo, srev), meta.get("sha256")))
            checked["observed_at"] = max(checked.get("observed_at") or 0, meta.get("fetched_at") or 0)
            decl = [{"path": f["source"].get("path"), "size": f["size"], "sha256": f["sha256"],
                     "git_sha1": f["git_sha1"]} for f in fs]
            res = HF.compare(decl, HF.files_of(info))
            checked["files"] += res["compared"]
            checked["by_sha256"] += res["by_sha256"]
            checked["by_git_sha1"] += res["by_git_sha1"]
            checked["mismatch"] += res["mismatches"] + ["missing upstream: " + p for p in res["missing"]]
            if res["size_only"]:
                checked["problems"].append("%d file(s) comparable by size only" % res["size_only"])
            if (srepo, srev) == (repo, rev):
                hl = HF.license_of(info)
                if hl and hl[0] != r.license:
                    r.review("6529 license %s differs from Hugging Face %r" % (r.license, hl[2]))
                if info.get("gated"):
                    r.review("Hugging Face repository is gated (%s); access terms apply upstream" % info.get("gated"))
                # Publication date: the upstream repository's createdAt. The 6529 registry documents no
                # publication date, and its commit time is when 6529 pinned the files, so neither is used.
                r.published = HF.published_of(info)
                # Lineage of the upstream repository itself, only when its files are the package's weights
                # (not converted by 6529; a conversion already records hf:<repo>@<rev> as base_model).
                if not (converted or man.get("conversion")):
                    for b in HF.quantized_from(info, repo, r.format == "gguf" or bool(r.quantization)):
                        if b not in r.base_models:
                            r.base_models.append(b)
                            r.facts["base_model"] = "Hugging Face API %s" % HF.info_url(srepo, srev)
        if checked["mismatch"]:
            raise ImportError_("6529 manifest disagrees with Hugging Face: %s" % "; ".join(checked["mismatch"][:3]))
        if checked["problems"]:
            r.review("upstream check incomplete: %s" % "; ".join(checked["problems"][:2]))
        r.facts["upstream"] = "Hugging Face API"
    else:
        r.review("upstream facts not checked against Hugging Face")

    r.content = ("%s: IPFS folder pinned by 6529 for 6529 AI (registry entry %s, %d files). Files come from "
                 "Hugging Face %s at revision %s%s. Metadata: 6529-ai registry at commit %s (Apache-2.0). "
                 "Imported by %s; this is not a statement by 6529 or by %s." % (
                     man.get("name") or name, name, len(files), repo, rev[:12],
                     " except files 6529 converted or added" if converted or checked["unsourced"] else "",
                     reg.commit[:12], C.IMPORTER, r.publisher))

    idx_meta = reg.fetcher.cached_meta(reg.index_url) or {}
    ev_reg = [(reg.index_url, idx_meta.get("sha256")), (raw_url(reg.commit, PINS_README),)]
    r.claims.append({
        "claim": "locator_availability", "result": "unknown", "observed_at": reg.commit_time,
        "locator": "ipfs://" + dcid,
        "method": ("Relays a 6529 statement without checking it: the 6529-ai registry at commit %s lists this "
                   "folder CID for entry %s, and pins/README.md says registry folders are pinned on 6529's IPFS "
                   "origin, each file pinned only after its SHA-256 and size matched Hugging Face's published "
                   "values. The importer did not retrieve the CID or test availability." % (reg.commit, name)),
        "content": "Archive pinning claim relayed, not observed by the importer.",
        "evidence": [tuple(x for x in e if x) for e in ev_reg]})
    sourced = len(files) - len(checked["unsourced"])
    if use_hf and not checked["problems"] and checked["files"] == sourced and sourced:
        unsrc = checked["unsourced"]
        r.claims.append({
            "claim": "origin_match", "result": "confirmed",
            "observed_at": checked.get("observed_at") or reg.commit_time,
            "method": ("Declared-manifest comparison by the importer: %d of the %d files in the 6529 manifest name "
                       "a Hugging Face source (repository, revision, path); each equals that upstream file by size "
                       "and by SHA-256 (%d, LFS) or git blob SHA-1 (%d) from the Hugging Face API. %s"
                       "IPFS content and CIDs were not checked; no weights were downloaded." % (
                           sourced, len(files), checked["by_sha256"], checked["by_git_sha1"],
                           ("Not compared (no upstream source): %s. " % ", ".join(unsrc[:5])) if unsrc else "")),
            "content": "Files with a named upstream source match it by declared hashes.",
            "evidence": [tuple(x for x in e if x) for e in checked["evidence"][:4]]})
    else:
        r.claims.append({
            "claim": "origin_match", "result": "unknown", "observed_at": reg.commit_time,
            "method": ("Relays a 6529 statement without checking it: the manifest names Hugging Face %s at "
                       "revision %s as the source of its files, and pins/README.md says each SHA-256 is the one "
                       "Hugging Face publishes or was computed from the origin's copy. The importer did not "
                       "complete its own comparison." % (repo, rev)),
            "content": "Archive claim relayed, not verified by the importer. Not a publisher signature.",
            "evidence": [tuple(x for x in e if x) for e in ev_reg]})
    return r
