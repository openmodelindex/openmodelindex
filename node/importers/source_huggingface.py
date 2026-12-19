"""Bounded public Hub discovery and revision-pinned direct downloads. No model bytes fetched.

One complete GGUF or Basalt file is one package. Companion projectors, adapters, imatrices and
split-file shards are not presented as standalone models. Multi-file packages need an archive
locator from another source. The feed is a recent window plus explicit operator/supplied repos,
not an enumeration of the entire Hub.
"""
import json
import os
import re
import time
import urllib.parse

import importer_common as C
import source_hf as HF
from importer_common import ImportError_, V

ARCHIVE = "huggingface"
RECENT_URL = "https://huggingface.co/api/models?filter=gguf&sort=lastModified&direction=-1&limit=50"
LEADS = ("AtomicChat/Muse-Glimmer-1.5-30B-Uncensored-GGUF",
         "aesoteric/DeepSeek-V4.1-Flash-1214-Uncensored-STQ-2.7bpw-Basalt")
MAX_REPOS = 100
NOT_MODEL = re.compile(r"(?:^|[-_.])(mmproj|imatrix|lora|adapter)(?:[-_.]|$)", re.I)
SPLIT = re.compile(r"-\d{5}-of-\d{5}\.gguf$", re.I)


def repos():
    supplied = os.environ.get("OMI_HUGGINGFACE_REPOS", "").split()
    return list(dict.fromkeys(LEADS + tuple(r for r in supplied if C.HF_REPO.fullmatch(r))))


def fetch_fresh(fetcher):
    rows, meta, changed = fetcher.get_json_fresh(RECENT_URL, max_bytes=4 * 1024 * 1024)
    if not isinstance(rows, list):
        raise ImportError_("Hugging Face discovery returned no model list")
    names = repos()
    for row in rows:
        repo = row.get("id") if isinstance(row, dict) else None
        if isinstance(repo, str) and C.HF_REPO.fullmatch(repo) and repo not in names:
            names.append(repo)
    names = names[:MAX_REPOS]
    fetcher._omi_hub_repos = names
    body = json.dumps(names, separators=(",", ":")).encode()
    return body, dict(meta, sha256=C.sha256_hex(body)), changed


def convert(repo, rev, info, file, observed_at):
    path = file.get("rfilename")
    lfs = file.get("lfs") or {}
    if not isinstance(lfs, dict):
        raise ImportError_("invalid Hugging Face LFS metadata")
    size, digest = lfs.get("size", file.get("size")), lfs.get("sha256")
    if not isinstance(path, str) or V.check_file_path(path):
        raise ImportError_("unsafe or invalid Hugging Face file path")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0 or not isinstance(digest, str) \
            or not C.HEX64.fullmatch(digest):
        raise ImportError_("direct model file has no SHA-256 or size")
    if file.get("size") is not None and file["size"] != size:
        raise ImportError_("Hugging Face file size contradicts its LFS size")
    url = "https://huggingface.co/%s/resolve/%s/%s" % (repo, rev, urllib.parse.quote(path, safe="/"))
    key = "hf:%s@%s#sha256:%s" % (repo, rev, digest)
    r = C.Record(ARCHIVE, key, HF.info_url(repo, rev))
    r.upstream_id, r.revision, r.r = "hf:" + repo, rev, C.hf_url(repo, rev)
    r.title, r.publisher = repo + " (" + path.rsplit("/", 1)[-1] + ")", repo.split("/")[0]
    if V.utf8_len(r.title) > V.LIMITS["short"]:
        r.title = repo
    r.files = [{"path": path, "size": size, "sha256": digest, "role": "weights"}]
    r.size, r.size_matches_files, r.downloads = size, True, [url]
    r.format = "gguf" if path.lower().endswith(".gguf") else "basalt"
    lic = HF.license_of(info) or ("NOASSERTION", False, None)
    r.license, r.license_known = lic[:2]
    paths = {f.get("rfilename") for f in info.get("siblings", []) if isinstance(f, dict)}
    license_path = next((p for p in sorted(p for p in paths if isinstance(p, str))
                         if "/" not in p and p.lower().startswith(("license", "licence"))), "README.md")
    r.license_url = C.hf_url(repo, rev, license_path)
    r.published = HF.published_of(info)
    r.base_models = HF.quantized_from(info, repo, True)
    r.created_at = C.iso_to_unix(info.get("lastModified")) or observed_at
    if info.get("gated"):
        r.review("Hugging Face repository is gated (%s); access terms apply upstream" % info["gated"])
    r.content = ("Single-file %s package published at Hugging Face %s revision %s. The HTTPS locator names "
                 "exactly this file; other repository files are not part of this package. Any runtime or "
                 "projector requirements remain documented upstream. No weights were downloaded; download "
                 "availability and file contents were not tested." % (r.format, repo, rev))
    r.facts["upstream"] = HF.info_url(repo, rev)
    r.claims = [{"claim": "origin_match", "result": "confirmed", "observed_at": observed_at,
                 "method": "Direct upstream metadata: the HTTPS download is pinned to the same repository, "
                           "revision and path whose size and LFS SHA-256 the public Hugging Face API declares. "
                           "This confirms the declared locator identity, not downloaded bytes or availability.",
                 "content": "Direct download identity taken from the pinned upstream file manifest.",
                 "evidence": [(HF.info_url(repo, rev),)]}]
    return r


def gather(fetcher, selection=None):
    names = getattr(fetcher, "_omi_hub_repos", None)
    if names is None:
        fetch_fresh(fetcher)
        names = fetcher._omi_hub_repos
    for repo in names:
        if selection is not None and repo not in selection:
            continue
        try:
            head_url = "https://huggingface.co/api/models/" + repo
            head, _, _ = fetcher.get_json_fresh(head_url, max_bytes=16 * 1024 * 1024)
            rev = head.get("sha") if isinstance(head, dict) else None
            if not isinstance(rev, str) or not C.HEX40.fullmatch(rev):
                raise ImportError_("Hugging Face returned no pinned revision")
            info = HF.fetch_info(fetcher, repo, rev)
            if info.get("id") is not None and (not isinstance(info["id"], str) or info["id"].lower() != repo.lower()):
                raise ImportError_("Hugging Face manifest names a different repository")
            observed = int((fetcher.cached_meta(HF.info_url(repo, rev)) or {}).get("fetched_at") or time.time())
            seen = set()
            for file in info["siblings"]:
                path = file.get("rfilename") if isinstance(file, dict) else None
                if not isinstance(path, str):
                    raise ImportError_("invalid Hugging Face file entry")
                if path in seen:
                    raise ImportError_("duplicate Hugging Face file path")
                seen.add(path)
            for file in info["siblings"]:
                path = file["rfilename"]
                if not path.lower().endswith((".gguf", ".basalt")) or NOT_MODEL.search(path.rsplit("/", 1)[-1]):
                    continue
                if SPLIT.search(path):
                    continue
                yield "ok", convert(repo, rev, info, file, observed)
        except ImportError_ as exc:
            yield "reject", {"source": ARCHIVE, "id": repo + "@", "reason": str(exc), "hold": True}
