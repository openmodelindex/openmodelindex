"""Reproducible snapshot publishing for an OMI node (standards/drafts/snapshot-distribution.md).

`omi publish-snapshot` turns this node's event set into a release directory that anyone can
mirror and that two nodes holding the same events produce byte for byte:

  omi-snapshot-0.2-<h16>.jsonl        canonical content: strfry export, sorted by (created_at, id)
  omi-snapshot-0.2-<h16>.jsonl.gz     optional transport copy (gzip, mtime 0, no name)
  omi-snapshot-0.2-<h16>.manifest.json manifest (format, events, bytes, sha256, locators)
  omi-snapshot-0.2-<h16>.torrent      optional: single-file hybrid BitTorrent v1+v2 (BEP 52)
  SHA256SUMS                          digests of the files above
  SHA256SUMS.ots                      optional: OpenTimestamps proof of SHA256SUMS
  announce-template.json              optional: unsigned OMI listing that announces the snapshot

Everything except the canonical JSONL, manifest and SHA256SUMS is optional, and nothing here
needs an account. IPFS uses a local `ipfs` (kubo) if present, OpenTimestamps uses a local `ots`
client if present, GitHub upload uses a local `gh` login if asked. Identity of a snapshot is
the SHA-256 of the canonical JSONL; the manifest's created_at is not part of it.
Standard library only.
"""
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import tempfile

import omi_validate as V

FORMAT = "omi-snapshot-0.2"
BLOCK = 16 * 1024                 # BEP 52 merkle leaf size
IPFS_ARGS = ["--cid-version=1", "--raw-leaves", "--chunker=size-1048576", "--max-file-links=1024"]
IPFS_PROFILE = "unixfs-v1-2025 (CIDv1, raw leaves, 1 MiB chunks, balanced, 1024 links)"


class SnapshotError(Exception):
    pass


# ---------------------------------------------------------------- bencode

def bencode(x):
    if isinstance(x, bool):
        raise TypeError("bool is not bencodable")
    if isinstance(x, int):
        return b"i%de" % x
    if isinstance(x, str):
        x = x.encode("utf-8")
    if isinstance(x, bytes):
        return b"%d:%s" % (len(x), x)
    if isinstance(x, list):
        return b"l" + b"".join(bencode(i) for i in x) + b"e"
    if isinstance(x, dict):
        items = sorted(((k.encode("utf-8") if isinstance(k, str) else k), v) for k, v in x.items())
        return b"d" + b"".join(bencode(k) + bencode(v) for k, v in items) + b"e"
    raise TypeError("cannot bencode %r" % type(x))


# ---------------------------------------------------------------- torrent (BEP 3 + BEP 52 hybrid)

def piece_length_for(size):
    return 1 << 20 if size <= 4 << 30 else 4 << 20


def _merkle_root(hashes, pad):
    """Root of a binary SHA-256 tree over hashes, padded to a power of two with `pad`."""
    n = 1
    while n < len(hashes):
        n *= 2
    layer = list(hashes) + [pad] * (n - len(hashes))
    while len(layer) > 1:
        layer = [hashlib.sha256(layer[i] + layer[i + 1]).digest() for i in range(0, len(layer), 2)]
    return layer[0]


def hybrid_torrent(path, name, piece_length=None):
    """Return (torrent_bytes, btih_hex, btmh_hex) for one file. Deterministic: no creation
    date, creator, trackers, web seeds or private flag inside the metadata."""
    size = os.path.getsize(path)
    if size == 0:
        raise SnapshotError("cannot make a torrent of an empty file")
    pl = piece_length or piece_length_for(size)
    blocks_per_piece = pl // BLOCK
    zero = b"\0" * 32
    # Hash of a subtree of blocks_per_piece zero leaves, used to pad the piece layer.
    pad_piece = _merkle_root([zero] * blocks_per_piece, zero)
    v1_pieces, piece_hashes = [], []
    with open(path, "rb") as fh:
        while True:
            piece = fh.read(pl)
            if not piece:
                break
            v1_pieces.append(hashlib.sha1(piece).digest())
            leaves = [hashlib.sha256(piece[i:i + BLOCK]).digest() for i in range(0, len(piece), BLOCK)]
            piece_hashes.append(leaves)
    if size <= pl:
        # A file of at most one piece: its root is the tree over its blocks (BEP 52), no piece layer.
        root = _merkle_root(piece_hashes[0], zero)
        layers = None
    else:
        # Every piece's subtree spans blocks_per_piece leaves; the last one is padded with zeros.
        layer = [_merkle_root(leaves + [zero] * (blocks_per_piece - len(leaves)), zero) for leaves in piece_hashes]
        root = _merkle_root(layer, pad_piece)
        layers = b"".join(layer)
    info = {
        "name": name,
        "piece length": pl,
        "meta version": 2,
        "file tree": {name: {"": {"length": size, "pieces root": root}}},
        "length": size,
        "pieces": b"".join(v1_pieces),
    }
    meta = {"info": info}
    if layers is not None:
        meta["piece layers"] = {root: layers}
    benc_info = bencode(info)
    return bencode(meta), hashlib.sha1(benc_info).hexdigest(), "1220" + hashlib.sha256(benc_info).hexdigest()


def magnet(btih, btmh, name):
    import urllib.parse
    return "magnet:?xt=urn:btih:%s&xt=urn:btmh:%s&dn=%s" % (btih, btmh, urllib.parse.quote(name))


# ---------------------------------------------------------------- helpers

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _tool(name):
    return shutil.which(name)


def ipfs_add(path):
    """Add the file to the local IPFS (kubo) node with the unixfs-v1-2025 parameters; return the CID."""
    exe = _tool("ipfs")
    if not exe:
        raise SnapshotError("--ipfs needs the `ipfs` command (kubo) on PATH")
    r = subprocess.run([exe, "add", "--quieter", "--pin=true"] + IPFS_ARGS + [path],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=3600)
    cid = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
    if r.returncode != 0 or not cid:
        raise SnapshotError("ipfs add failed: %s" % (r.stderr.strip()[:300] or "no CID returned"))
    try:
        V.parse_cid(cid)
    except ValueError as e:
        raise SnapshotError("ipfs returned an unexpected CID %r: %s" % (cid, e))
    return cid


def ots_stamp(path):
    exe = _tool("ots")
    if not exe:
        raise SnapshotError("--ots needs the OpenTimestamps client `ots` on PATH (pip install opentimestamps-client)")
    r = subprocess.run([exe, "stamp", path], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
    if r.returncode != 0 or not os.path.exists(path + ".ots"):
        raise SnapshotError("ots stamp failed: %s" % r.stderr.strip()[:300])
    return path + ".ots"


def github_upload(tag, files, repo=None):
    exe = _tool("gh")
    if not exe:
        raise SnapshotError("--github-release needs the GitHub CLI `gh`, logged in as the operator")
    base = [exe] + (["-R", repo] if repo else [])
    view = subprocess.run(base + ["release", "view", tag], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if view.returncode != 0:
        r = subprocess.run(base + ["release", "create", tag, "--title", "Index snapshot %s" % tag,
                                   "--notes", "OMI index snapshot. Verify with SHA256SUMS; import with "
                                   "`omi import FILE --manifest MANIFEST`, which checks every event again."],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if r.returncode != 0:
            raise SnapshotError("gh release create failed: %s" % r.stderr.strip()[:300])
    r = subprocess.run(base + ["release", "upload", tag, "--clobber"] + files,
                       capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise SnapshotError("gh release upload failed: %s" % r.stderr.strip()[:300])


def announce_template(manifest, node_name, source_url, torrent_ids, cid):
    """Unsigned OMI listing announcing the snapshot (kind 2003 with a torrent, else 7864)."""
    sha, size, name = manifest["sha256"], str(manifest["bytes"]), manifest["file"]
    tags = [["t", V.PROFILE_MARKER], ["t", "omi-snapshot"], ["i", "tcat:data,omi-snapshot"],
            ["title", "OMI index snapshot %s (%d events)" % (sha[:16], manifest["events"])],
            ["publisher", "%s operator" % node_name], ["r", source_url], ["revision", sha],
            ["license", "LicenseRef-OMI-Snapshot"], ["license_url", source_url], ["format", FORMAT], ["size", size]]
    if torrent_ids:
        tags += [["x", torrent_ids[0]], ["i", "btmh:" + torrent_ids[1]]]
    if cid:
        tags.append(["i", "ipfs:" + cid])
    if not torrent_ids and not cid:
        tags.append(["download", source_url])
    tags += [["file", name, size, sha], ["i", "sha256:" + sha], ["files_complete", "true"]]
    return {"kind": 2003 if torrent_ids else V.KIND_LISTING,
            "content": "Export of the OMI index held by %s. Every event inside is independently signed by its "
                       "author; `omi import` checks each one again." % node_name,
            "tags": tags}


# ---------------------------------------------------------------- main entry

def publish(export_fn, out_dir, node_name, gzip_copy=True, torrent=False, ipfs=False, ots=False,
            announce_url=None, github_release=None, github_repo=None, log=print):
    """export_fn(tmpdir) must write one uncompressed canonical export plus its manifest into tmpdir
    and return (jsonl_path, manifest_dict). Returns the final manifest."""
    os.makedirs(out_dir, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix=".omi-publish-", dir=out_dir)
    try:
        src, manifest = export_fn(tmp)
        if manifest.get("order") != "created_at,id":
            raise SnapshotError("export is not in canonical (created_at, id) order")
        sha = sha256_file(src)
        if sha != manifest["sha256"]:
            raise SnapshotError("export does not match its own manifest")
        base = "%s-%s" % (FORMAT, sha[:16])
        final = os.path.join(out_dir, base + ".jsonl")
        if os.path.lexists(final):
            if sha256_file(final) != sha:
                raise SnapshotError("%s exists with different content; refusing to overwrite" % final)
            log("same event set as an existing snapshot: %s" % final)
        else:
            os.replace(src, final)
        files = [final]
        manifest = dict(manifest, format=FORMAT, file=os.path.basename(final))
        manifest.pop("compressed", None)
        if gzip_copy:
            gz = final + ".gz"
            if not os.path.exists(gz):
                with open(final, "rb") as fin, open(gz + ".partial", "wb") as raw:
                    with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as out:
                        shutil.copyfileobj(fin, out, 1 << 20)
                os.replace(gz + ".partial", gz)
            manifest["compressed"] = {"file": os.path.basename(gz), "encoding": "gzip", "sha256": sha256_file(gz)}
            files.append(gz)
        torrent_ids = None
        if torrent:
            data, btih, btmh = hybrid_torrent(final, os.path.basename(final))
            tpath = os.path.join(out_dir, base + ".torrent")
            with open(tpath, "wb") as fh:
                fh.write(data)
            manifest.update(btih=btih, btmh=btmh, magnet=magnet(btih, btmh, os.path.basename(final)))
            torrent_ids = (btih, btmh)
            files.append(tpath)
            log("torrent: %s" % manifest["magnet"])
        cid = None
        if ipfs:
            cid = ipfs_add(final)
            manifest.update(ipfs=cid, ipfs_profile=IPFS_PROFILE)
            log("ipfs: ipfs://%s" % cid)
        mpath = os.path.join(out_dir, base + ".manifest.json")
        with open(mpath + ".partial", "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=1, sort_keys=True)
            fh.write("\n")
        os.replace(mpath + ".partial", mpath)
        files.append(mpath)
        if announce_url:
            t = announce_template(manifest, node_name, announce_url, torrent_ids, cid)
            problems = V.validate_event(t, template=True)
            if problems:
                raise SnapshotError("announcement template invalid: %s" % "; ".join(problems))
            apath = os.path.join(out_dir, base + ".announce-template.json")
            with open(apath, "w", encoding="utf-8") as fh:
                json.dump(t, fh, indent=1)
                fh.write("\n")
            files.append(apath)
            log("announcement template (sign with `omi publish`): %s" % apath)
        sums = os.path.join(out_dir, "SHA256SUMS")
        with open(sums + ".partial", "w", encoding="utf-8") as fh:
            for f in files:
                fh.write("%s  %s\n" % (sha256_file(f), os.path.basename(f)))
        os.replace(sums + ".partial", sums)
        files.append(sums)
        if ots:
            files.append(ots_stamp(sums))
            log("opentimestamps: %s.ots (upgrade later with `ots upgrade`)" % sums)
        if github_release:
            github_upload(github_release, files, github_repo)
            log("uploaded %d files to GitHub release %s" % (len(files), github_release))
        log("snapshot %s: %d events, sha256 %s" % (base, manifest["events"], sha))
        return manifest, files
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
