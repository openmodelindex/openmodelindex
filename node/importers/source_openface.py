"""OpenFace (https://openface.co) catalog to OMI records.

Source: the public catalog snapshot https://openface.co/api/v1/snapshot/catalog.jsonl,
one JSON object per line with an "openface.manifest.v1" manifest per archived
Hugging Face repository revision (hybrid BitTorrent v1+v2, BEP 52).

What is taken from OpenFace, and how it is labelled, is described in README.md
("OpenFace mapping"). In short: the infohashes are the package locators; the
witness signatures and audit status are OpenFace's claims and are relayed as
labels with result "unknown", never as a publisher signature. Upstream facts
(license, files, hashes) come from the Hugging Face API when it is available.
"""

import json

import importer_common as C
import source_hf as HF
from importer_common import HEX40, HEX64, HF_REPO, ImportError_, V

CATALOG_URL = "https://openface.co/api/v1/snapshot/catalog.jsonl"
SCHEMA = "openface.manifest.v1"
# OpenFace canonical packing excludes these from torrents (spec/CANONICAL_PACKING.md section 2).
PACKING_EXCLUDED_PREFIXES = (".git/", ".huggingface/")
PACKING_EXCLUDED_NAMES = (".DS_Store", "Thumbs.db", "openface.manifest.v1.json")


def fetch(fetcher):
    """Catalog bytes and cache meta, from the cache when present (the `fetch`/`convert` commands)."""
    data = fetcher.get(CATALOG_URL)
    return data, fetcher.cached_meta(CATALOG_URL) or {}


def fetch_fresh(fetcher):
    """Revalidate the catalog with a conditional GET. Returns (data, meta, changed).

    An unchanged catalog costs one small request (HTTP 304) when OpenFace sends
    an ETag or Last-Modified; otherwise the body is fetched and compared by
    SHA-256 with the cached copy. Offline, the cached copy is returned with
    changed=False.
    """
    return fetcher.get_fresh(CATALOG_URL)


def parse_catalog(data, max_line=8 * 1024 * 1024):
    """Yield (line_number, manifest dict or None, error or None)."""
    for i, line in enumerate(data.decode("utf-8", errors="strict").splitlines(), 1):
        if not line.strip():
            continue
        if len(line) > max_line:
            yield i, None, "line longer than %d bytes" % max_line
            continue
        try:
            rec = json.loads(line)
            m = rec["manifest"]
            if not isinstance(m, dict):
                raise ValueError("manifest is not an object")
        except (ValueError, KeyError, TypeError) as e:
            yield i, None, "unparseable catalog line: %s" % e
            continue
        yield i, rec, None


def upstream_id(m):
    return "hf:%s" % m.get("repo_id")


def _excluded(path):
    base = path.rsplit("/", 1)[-1]
    return path.startswith(PACKING_EXCLUDED_PREFIXES) or base in PACKING_EXCLUDED_NAMES or \
        base.endswith((".tmp", ".part", ".openface.torrent"))


def _license_url(repo, rev, paths):
    lic = sorted(p for p in paths if "/" not in p and p.lower().startswith(("license", "licence")))
    if lic:
        return C.hf_url(repo, rev, lic[0])
    if "README.md" in paths:
        return C.hf_url(repo, rev, "README.md")
    return C.hf_url(repo, rev)


def convert(rec_line, catalog_meta, fetcher, use_hf=True, small_files=False):
    """Return a Record for one catalog line. Raises ImportError_ with the rejection reason."""
    m = rec_line["manifest"]
    if m.get("schema_version") != SCHEMA:
        raise ImportError_("unsupported manifest schema %r" % m.get("schema_version"))
    repo, rev = m.get("repo_id"), m.get("revision")
    if m.get("repo_type") != "model":
        raise ImportError_("repo_type %r: OMI lists models, not datasets" % m.get("repo_type"))
    if not isinstance(repo, str) or not HF_REPO.match(repo):
        raise ImportError_("invalid repo_id %r" % repo)
    if not isinstance(rev, str) or not HEX40.match(rev):
        raise ImportError_("revision is not a 40-hex git commit")
    v1, v2 = m.get("infohash_v1"), m.get("infohash_v2")
    v1 = v1 if isinstance(v1, str) and HEX40.match(v1) else None
    v2 = v2 if isinstance(v2, str) and HEX64.match(v2) else None
    if not v1 and not v2:
        raise ImportError_("no valid v1 or v2 infohash")
    total = m.get("total_size_bytes")
    if not isinstance(total, int) or isinstance(total, bool) or total <= 0 or total > V.MAX_SAFE_INT:
        raise ImportError_("invalid total_size_bytes")
    files, seen = [], set()
    for f in m.get("files") or []:
        p, n, d = f.get("path"), f.get("size_bytes"), f.get("sha256")
        if not isinstance(p, str) or V.check_file_path(p):
            raise ImportError_("unsafe or invalid file path %r" % (p if isinstance(p, str) else "")[:80])
        if p in seen:
            raise ImportError_("duplicate file path %r" % p[:80])
        seen.add(p)
        if not isinstance(n, int) or isinstance(n, bool) or n < 0 or n > V.MAX_SAFE_INT:
            raise ImportError_("invalid size for %r" % p[:80])
        if not isinstance(d, str) or not HEX64.match(d):
            raise ImportError_("missing or invalid sha256 for %r" % p[:80])
        files.append({"path": p, "size": n, "sha256": d, "role": C.role_for_path(p)})
    if not files:
        raise ImportError_("no files listed")

    loc = ("btih:" + v1) if v1 else ("btmh:1220" + v2)
    key = "%s@%s#%s" % (upstream_id(m), rev, loc)
    r = C.Record("openface", key, CATALOG_URL)
    r.upstream_id = upstream_id(m)
    r.revision = rev
    r.r = C.hf_url(repo, rev)
    r.x = v1
    r.btmh = ("1220" + v2) if v2 else None
    r.size = total
    r.files = files
    r.size_matches_files = sum(f["size"] for f in files) == total
    if not r.size_matches_files:
        r.notes.append("file sizes do not add up to total_size_bytes; files_complete=false")
    r.format = C.package_format(files)
    r.created_at = C.iso_to_unix(m.get("created_at")) or 0
    if not r.created_at:
        raise ImportError_("missing or invalid created_at")
    paths = {f["path"] for f in files}
    r.license_url = _license_url(repo, rev, paths)
    of_lic = C.license_from_hf(m.get("license"))

    # Upstream facts from Hugging Face, when available.
    hf_note, hf_check = None, None
    if use_hf:
        try:
            info = HF.fetch_info(fetcher, repo, rev)
            up = HF.files_of(info)
            small = {}
            if small_files:
                small, probs = HF.small_file_hashes(fetcher, repo, rev, {p: u for p, u in up.items() if p in paths})
                r.notes += probs
            hf_check = HF.compare(files, up, small)
            extra = sorted(p for p in up if p not in paths and not _excluded(p))
            if not hf_check["ok"]:
                raise ImportError_("OpenFace file list disagrees with Hugging Face at %s: %s" % (
                    rev[:12], "; ".join((hf_check["mismatches"] + ["missing upstream: " + p for p in hf_check["missing"]])[:3])))
            if extra:
                r.review("upstream repository has %d file(s) at this revision that the torrent does not list" % len(extra))
            # No license declared upstream is shown as such (SPDX NOASSERTION), not guessed from the catalog.
            hf_lic = HF.license_of(info) or ("NOASSERTION", False, None)
            r.license, r.license_known = hf_lic[0], hf_lic[1]
            if of_lic and of_lic[0] != r.license:
                r.review("OpenFace license %r differs from Hugging Face %r" % (m.get("license"), hf_lic[2]))
            if info.get("gated"):
                r.review("Hugging Face repository is gated (%s); access terms apply upstream" % info.get("gated"))
            r.publisher = repo.split("/")[0]
            r.base_models = HF.quantized_from(info, repo, r.format == "gguf")
            # Publication date: the upstream repository's createdAt. OpenFace's created_at is when OpenFace
            # packed the torrent, not when the model was published, so it is never used for this.
            r.published = HF.published_of(info)
            r.facts["upstream"] = "Hugging Face API %s" % HF.info_url(repo, rev)
            hf_meta = fetcher.cached_meta(HF.info_url(repo, rev)) or {}
            hf_check["evidence"] = (HF.info_url(repo, rev), hf_meta.get("sha256"))
            hf_check["observed_at"] = hf_meta.get("fetched_at")
        except ImportError_ as e:
            if "disagrees" in str(e) or "no license declared" in str(e):
                raise
            hf_note = str(e)
    if not r.license:
        # Upstream not read: the catalog's license, or none stated (NOASSERTION). Either way the record waits
        # for the upstream check below ("upstream facts not checked") before anything is published.
        r.license, r.license_known = of_lic or ("NOASSERTION", False)
        r.publisher = repo.split("/")[0]
        r.review("upstream facts not checked against Hugging Face (%s); license and files are from the "
                 "OpenFace catalog, whose metadata reuse terms are not stated" % (hf_note or "not requested"))
    if r.license not in C.PERMISSIVE:
        r.review("license %s is not in the importer's permissive list" % r.license)

    sec = (m.get("security") or {}).get("status")
    r.title = repo if not m.get("subset") else "%s (%s)" % (repo, m.get("subset"))
    if V.utf8_len(r.title) > V.LIMITS["short"]:
        raise ImportError_("title longer than 256 bytes")
    # Content is generated by the importer from package identifiers and checked upstream facts only (repo id,
    # revision, file count, where the facts came from). OpenFace's own text (summary, descriptions) is never
    # copied: catalog/LICENSING.md, the catalog has no stated reuse license. The wording is unchanged from
    # earlier versions, so listings without an OpenFace summary keep their fingerprint.
    r.content = ("%s at revision %s: BitTorrent package of the Hugging Face repository snapshot (%d files), "
                 "packed by OpenFace as a hybrid v1+v2 torrent. Upstream facts: %s. Locators: OpenFace catalog. "
                 "Imported by %s; this is not a statement by OpenFace or by %s." % (
                     repo, rev[:12], len(files),
                     "Hugging Face API at this revision" if hf_check else "OpenFace catalog (not checked upstream)",
                     C.IMPORTER, r.publisher))

    # Claims for optional labels.
    snap_sha = catalog_meta.get("sha256")
    snap_time = catalog_meta.get("fetched_at") or r.created_at
    ev_cat = [(CATALOG_URL, snap_sha)] if snap_sha else [(CATALOG_URL,)]
    if hf_check and hf_check["by_sha256"] < len(files):
        r.review("upstream comparison incomplete: %d of %d files compared by SHA-256 (small files need "
                 "--hf-small-files)" % (hf_check["by_sha256"], len(files)))
    if hf_check and hf_check["by_sha256"] == len(files):
        r.claims.append({
            "claim": "origin_match", "result": "confirmed", "observed_at": hf_check.get("observed_at") or snap_time,
            "method": ("Declared-manifest comparison by the importer: each of the %d files listed for this torrent "
                       "(path, size, SHA-256 from the OpenFace catalog) equals the file of the same path at "
                       "Hugging Face %s revision %s, using SHA-256 from the Hugging Face API for LFS files and "
                       "SHA-256 computed from fetched small non-LFS files after their git blob SHA-1 matched. "
                       "Torrent pieces and infohashes were not checked; no weights were downloaded." % (
                           len(files), repo, rev)),
            "content": "File list of this listing matches the upstream repository revision by declared hashes.",
            "evidence": [tuple(x for x in hf_check["evidence"] if x)]})
    else:
        atts = [a for a in (m.get("attestations") or []) if isinstance(a, dict)]
        wit = "; ".join("%s (Ed25519 key %s, signed %s)" % (str(a.get("witness_id"))[:64],
                                                               str(a.get("public_key_hex"))[:64],
                                                               str(a.get("signed_at"))[:32]) for a in atts[:4])
        r.claims.append({
            "claim": "origin_match", "result": "unknown", "observed_at": snap_time,
            "method": ("Relays an OpenFace catalog statement without checking it. OpenFace says this torrent packs "
                       "Hugging Face %s at revision %s with the listed SHA-256 values, and records %d witness "
                       "attestation(s): %s. The catalog reports verified_witnesses=%s, verified_org=%s. The importer "
                       "did not verify the Ed25519 signatures, did not compare the files with the upstream "
                       "repository and did not download the torrent." % (
                           repo, rev, len(atts), wit or "none", rec_line.get("verified_witnesses"),
                           rec_line.get("verified_org"))),
            "content": "Archive claim relayed, not verified by the importer. Not a publisher signature.",
            "evidence": ev_cat})
    pickles = sorted(f["path"] for f in files if f["path"].lower().endswith(C.PICKLE_EXT))
    if pickles:
        r.claims.append({
            "claim": "security_warning", "result": "confirmed", "observed_at": snap_time,
            "method": ("Declared file list check by the importer: %d file(s) use formats that can carry Python "
                       "pickle code (%s). OpenFace audit status: %s. File contents were not inspected." % (
                           len(pickles), ", ".join(pickles[:5]) + (" ..." if len(pickles) > 5 else ""), sec)),
            "content": "Package declares pickle-capable files; loading them can run code."})
    return r
