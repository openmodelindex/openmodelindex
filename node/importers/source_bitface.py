"""Bit Face public paginated catalog, checked against pinned Hugging Face manifests."""
import json

import importer_common as C
import source_pirateface as PF
from importer_common import ImportError_

ARCHIVE = "bitface"
API = "https://api.bitface.co/api/v1/models"
PAGE_SIZE = 100


def fetch_fresh(fetcher):
    items, ids, total, page, changed, bytes_read = [], set(), None, 1, False, 0
    while True:
        url = API + "?page=%d&page_size=%d" % (page, PAGE_SIZE)
        answer, meta, ch = fetcher.get_json_fresh(url, max_bytes=16 * 1024 * 1024)
        changed |= ch
        data = answer.get("data") if isinstance(answer, dict) and answer.get("success") is True else None
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise ImportError_("Bit Face returned no catalog page")
        if len(data["items"]) > PAGE_SIZE:
            raise ImportError_("Bit Face exceeded the requested page size")
        bytes_read += int(meta.get("bytes") or 0)
        if bytes_read > 64 * 1024 * 1024:
            raise ImportError_("Bit Face catalog exceeds the 64 MiB metadata budget")
        count = data.get("total")
        if not isinstance(count, int) or isinstance(count, bool) or count < 0 or count > 100000:
            raise ImportError_("Bit Face returned an invalid catalog total")
        if total is None:
            total = count
        elif count != total:
            raise ImportError_("Bit Face catalog changed during pagination; retry next run")
        if not data["items"] and len(items) < total:
            raise ImportError_("Bit Face catalog page is incomplete")
        for item in data["items"]:
            ident = item.get("id") if isinstance(item, dict) else None
            if not isinstance(ident, int) or isinstance(ident, bool) or ident <= 0 or ident in ids:
                raise ImportError_("Bit Face returned an invalid or duplicate model id")
            ids.add(ident)
            items.append(item)
        if len(items) >= total:
            if len(items) != total:
                raise ImportError_("Bit Face catalog count is inconsistent")
            break
        page += 1
    fetcher._omi_bitface_items = items
    body = json.dumps(items, sort_keys=True, separators=(",", ":")).encode()
    return body, dict(meta, sha256=C.sha256_hex(body)), changed


def convert(item, detail, url, meta, fetcher, small_files=False):
    if not isinstance(detail, dict) or type(detail.get("id")) is not int or detail["id"] != item["id"] \
            or detail.get("repo_id") != item.get("repo_id"):
        raise ImportError_("Bit Face detail does not match the catalog identity")
    version = detail.get("current_version")
    if not isinstance(version, dict) or not isinstance(version.get("files"), list):
        raise ImportError_("Bit Face detail has no version or file list")
    files = version["files"]
    if version.get("file_count") != len(files):
        raise ImportError_("Bit Face file count is inconsistent")
    if not all(isinstance(f, dict) and isinstance(f.get("size_bytes"), int)
               and not isinstance(f["size_bytes"], bool) and f["size_bytes"] >= 0 for f in files):
        raise ImportError_("Bit Face file sizes are invalid")
    if not files or sum(f["size_bytes"] for f in files) != version.get("size_bytes"):
        raise ImportError_("Bit Face file sizes do not add up to the stated package size")
    torrents = version.get("torrents", [])
    if not isinstance(torrents, list):
        raise ImportError_("Bit Face torrent list is invalid")
    magnets = [t.get("bt_link") for t in torrents if isinstance(t, dict)]
    magnets.append(version.get("bt_link"))
    v1s, v2s = set(), set()
    for magnet in magnets:
        v1, v2, _ = PF.parse_magnet(magnet)
        if v1:
            v1s.add(v1)
        if v2:
            v2s.add(v2)
    if len(v1s) != 1 or len(v2s) > 1:
        raise ImportError_("Bit Face has no unambiguous v1 package locator")
    v1 = next(iter(v1s))
    magnet = "magnet:?xt=urn:btih:" + v1
    if v2s:
        magnet += "&xt=urn:btmh:" + next(iter(v2s))
    answer = {"repoId": detail["repo_id"], "revision": version.get("revision"), "status": "approved", "hf": True,
              "files": [{"path": f.get("path"), "sha256": f.get("sha256")} for f in files],
              "infohash": v1, "magnet": magnet}
    r = PF.convert({"answer": answer, "url": url, "meta": meta}, fetcher, small_files=small_files)
    declared = {f["path"]: f["size_bytes"] for f in files}
    if any(f["size"] != declared[f["path"]] for f in r.files):
        raise ImportError_("Bit Face file sizes disagree with Hugging Face")
    r.archive = ARCHIVE
    r.content = r.content.replace("Pirate Face", "Bit Face")
    for claim in r.claims:
        for key in ("method", "content"):
            if key in claim:
                claim[key] = claim[key].replace("Pirate Face", "Bit Face")
    return r


def gather(fetcher, small_files=False, selection=None):
    if not hasattr(fetcher, "_omi_bitface_items"):
        fetch_fresh(fetcher)
    for item in fetcher._omi_bitface_items:
        repo = item.get("repo_id")
        if selection is not None and repo not in selection:
            continue
        ident = str(repo) + "@"
        try:
            if not C.HF_REPO.fullmatch(repo or ""):
                raise ImportError_("invalid Bit Face repository id")
            url = API + "/" + str(item["id"])
            answer, meta, _ = fetcher.get_json_fresh(url, max_bytes=16 * 1024 * 1024)
            if not isinstance(answer, dict) or answer.get("success") is not True:
                raise ImportError_("Bit Face returned no model detail")
            yield "ok", convert(item, answer.get("data"), url, meta, fetcher, small_files)
        except ImportError_ as exc:
            yield "reject", {"source": ARCHIVE, "id": ident, "reason": str(exc), "hold": True}
