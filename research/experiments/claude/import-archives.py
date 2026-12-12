#!/usr/bin/env python3 -I
"""Metadata-only import prototype: OpenFace catalog record and 6529 manifest to
unsigned OMI event templates (one JSON object per line). Not production code.

Usage:
  import-archives.py openface CATALOG.jsonl REPO_ID
  import-archives.py 6529 MANIFEST.json INDEX.json ENTRY_NAME

Sign and publish the output with an existing tool, e.g.
  ... | while read -r ev; do echo "$ev" | nak event --sec $KEY ws://127.0.0.1:7771; done

Profile used (experimental):
- Torrent locator present: NIP-35 kind 2003 with x (v1), btmh (v2 multihash),
  and optional ipfs tags; dtan-style clients can still display it.
- IPFS only: provisional kind 7864 with the same tags but no x.
- Every file tag is ["file", path, size, sha256]; NIP-35 readers use the first
  three elements. Raw-file SHA-256 is the cross-transport join key.
- The importer's key signs the event; it is the submitter, not the publisher.
  Archive-side signatures are referenced, never copied as if they were ours.
"""
import json
import sys
import urllib.parse


def base_tags(title, files, extra):
    tags = [["title", title], ["t", "omi-v0"], ["t", "ai-model"], ["i", "tcat:ai,model"]]
    for f in files:
        tags.append(["file", f["path"], str(f["size"]), f["sha256"]])
    return tags + extra


def from_openface(catalog, repo_id):
    for line in open(catalog, encoding="utf-8"):
        rec = json.loads(line)
        m = rec["manifest"]
        if m["repo_id"] != repo_id:
            continue
        files = [{"path": f["path"], "size": f["size_bytes"], "sha256": f["sha256"]} for f in m["files"]]
        # Rebuild the magnet from validated exact topics only (no trackers or web seeds).
        extra = [["x", m["infohash_v1"]], ["btmh", "1220" + m["infohash_v2"]],
                 ["license", m.get("license") or "unknown"], ["revision", m["revision"]],
                 ["publisher", repo_id.split("/")[0]], ["r", m.get("upstream_url", "")],
                 ["size", str(m["total_size_bytes"])],
                 ["imported_from", "openface", "catalog.jsonl", m["created_at"]]]
        for a in m.get("attestations") or []:
            extra.append(["archive_witness", "openface", a["public_key_hex"], a["signature_hex"]])
        yield {"kind": 2003, "content": m.get("summary") or f"{repo_id} at {m['revision'][:12]} (OpenFace archive)",
               "tags": base_tags(f"{repo_id}@{m['revision'][:12]}", files, extra)}
        return
    sys.exit(f"{repo_id} not in catalog")


def from_6529(manifest_path, index_path, entry):
    raw = open(manifest_path, "rb").read()
    man = json.loads(raw)
    idx = next(e for e in json.load(open(index_path, encoding="utf-8"))["models"] if e["name"] == entry)
    files = [{"path": f["path"], "size": f["bytes"], "sha256": f["sha256"]} for f in man["files"]]
    srcs = sorted({(f["source"]["repo"], f["source"]["revision"]) for f in man["files"] if f.get("source")})
    extra = [["ipfs", idx["filesCid"], "directory"], ["ipfs", idx["manifestCid"], "manifest"],
             ["manifest_sha256", idx["manifestSha256"]],
             ["license", man["license"].get("spdx", "unknown")], ["publisher", man.get("publisher", "")],
             ["format", man.get("format", "")], ["size", str(idx["totalBytes"])],
             ["imported_from", "6529", "pins/registry/index.json", entry]]
    for repo, rev in srcs:
        extra += [["revision", rev], ["r", f"https://huggingface.co/{urllib.parse.quote(repo)}"]]
    for f in man["files"]:
        if f.get("cid"):
            extra.append(["ipfs", f["cid"], "file", f["path"]])
    yield {"kind": 7864, "content": f"{man.get('name', entry)} ({man.get('format', '')}), 6529 IPFS archive entry {entry}",
           "tags": base_tags(f"{man.get('name', entry)} [{entry}]", files, extra)}


if __name__ == "__main__":
    src = sys.argv[1]
    gen = from_openface(*sys.argv[2:4]) if src == "openface" else from_6529(*sys.argv[2:5])
    for ev in gen:
        print(json.dumps(ev, separators=(",", ":")))
