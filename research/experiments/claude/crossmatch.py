#!/usr/bin/env python3 -I
"""Metadata-only comparison of OpenFace and 6529 AI archive records. Not production code.

Usage: crossmatch.py OPENFACE_CATALOG.jsonl 6529_IPFS.tsv 6529_INDEX.json [6529_MANIFEST_DIR]

Never downloads weights. Joins the two archives on raw-file SHA-256, the one
identifier both publish per file, and reports:
- how many files and artifacts the archives share,
- whether OpenFace torrents and 6529 IPFS folders hold byte-identical file sets,
- how many OpenFace records carry v1, v2 or both infohashes.
"""
import collections
import json
import os
import sys

of_path, tsv_path, index_path = sys.argv[1:4]
man_dir = sys.argv[4] if len(sys.argv) > 4 else None

# OpenFace: one manifest per (repo, revision) torrent.
of = []
for line in open(of_path, encoding="utf-8"):
    rec = json.loads(line)
    m = rec["manifest"]
    files = {f["sha256"]: f for f in m.get("files", []) if f.get("size_bytes", 0) > 0}
    of.append({"repo": m["repo_id"], "rev": m["revision"], "type": m["repo_type"],
               "v1": m.get("infohash_v1"), "v2": m.get("infohash_v2"), "files": files,
               "witnesses": len(m.get("attestations") or []), "license": m.get("license")})

# 6529: per-file CID + SHA-256, grouped by model folder.
k_by_model = collections.defaultdict(dict)
with open(tsv_path, encoding="utf-8") as fh:
    header = fh.readline().rstrip("\n").split("\t")
    for line in fh:
        row = dict(zip(header, line.rstrip("\n").split("\t")))
        if row.get("sha256") and row.get("file") and int(row.get("bytes") or 0) > 0:
            k_by_model[row["model"]][row["sha256"]] = row

index = json.load(open(index_path, encoding="utf-8"))

of_sha = {s for r in of for s in r["files"]}
k_sha = {s for files in k_by_model.values() for s in files}
shared = of_sha & k_sha

print(f"OpenFace records: {len(of)} ({sum(r['type']=='model' for r in of)} models), "
      f"distinct non-empty files: {len(of_sha)}")
print(f"OpenFace with v1+v2: {sum(bool(r['v1']) and bool(r['v2']) for r in of)}, "
      f"v2 only: {sum(bool(r['v2']) and not r['v1'] for r in of)}, "
      f"with >=1 embedded witness signature: {sum(r['witnesses']>0 for r in of)}")
print(f"6529 model folders: {len(k_by_model)}, distinct files: {len(k_sha)}, registry entries: {len(index['models'])}")
print(f"Files present in both (same SHA-256): {len(shared)}")

WEIGHTS = (".safetensors", ".gguf", ".bin", ".pt", ".pth", ".onnx", ".ckpt")
MIN = 1 << 20  # ignore small boilerplate files (.gitattributes, LICENSE) that are identical across repos
print(f"Shared files >= 1 MiB: {len({h for r in of for h, f in r['files'].items() if f['size_bytes'] >= MIN} & k_sha)}")
print("\nArtifact-level overlap (pairs sharing at least one weight file; shared/OF weight files/6529 weight files):")
rows = []
for r in of:
    for model, kfiles in k_by_model.items():
        # Match on weight files only: tokenizers and configs are shared across unrelated repos.
        big_of = {h for h, f in r["files"].items() if f["size_bytes"] >= MIN and f["path"].endswith(WEIGHTS)}
        big_k = {h for h, f in kfiles.items() if int(f["bytes"]) >= MIN and f["file"].endswith(WEIGHTS)}
        common = big_of & big_k
        if not common:
            continue
        exact = set(r["files"]) == set(kfiles)
        rows.append((r["repo"], r["rev"][:12], model, len(common), len(big_of), len(big_k), exact,
                     big_of == big_k))
for row in sorted(rows):
    print("  OF {0}@{1} <-> 6529 {2}: shared={3} of OF={4}/6529={5} identical_file_set={6} identical_weights={7}".format(*row))
print(f"pairs: {len(rows)}, identical file sets: {sum(r[6] for r in rows)}, identical weight files: {sum(r[7] for r in rows)}")

if man_dir:
    # Compare upstream provenance claims for overlapping pairs where a manifest was fetched.
    for fn in sorted(os.listdir(man_dir)):
        if not fn.endswith(".json"):
            continue
        man = json.load(open(os.path.join(man_dir, fn), encoding="utf-8"))
        srcs = {(f.get("source") or {}).get("repo") + "@" + (f.get("source") or {}).get("revision", "")
                for f in man.get("files", []) if f.get("source")}
        print(f"6529 manifest {fn}: schema={man.get('schema')} upstream={sorted(srcs)} spdx={man.get('license', {}).get('spdx')}")
