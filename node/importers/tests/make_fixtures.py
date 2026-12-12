#!/usr/bin/env python3
"""Build the small offline fixture cache used by node/tests/test_import_archive.py.

    python3 -I make_fixtures.py SOURCE_CACHE

Copies a few cached responses (fetched 2026-12-11/12 with `omi_import_archive.py fetch`)
into tests/fixtures/cache, trimming the OpenFace catalog, the 6529 index and
ipfs.tsv to the records the tests use. Public metadata only; no weights.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import importer_common as C  # noqa: E402
import source_6529 as K  # noqa: E402
import source_hf as HF  # noqa: E402
import source_openface as OF  # noqa: E402

COMMIT = "83078487ae701445d746e5cdd9f479d600efa459"
OF_REPOS = ["microsoft/VibeVoice-1.5B", "unsloth/Llama-3.2-1B"]
OF_EXTRA = ["allenai/ai2_arc"]  # a dataset, rejected
K_ENTRIES = ["vibevoice-1.5b", "whisper-tiny-safetensors", "lfm3-1.7b"]

src = C.Fetcher(sys.argv[1], offline=True)
dst = os.path.join(HERE, "fixtures", "cache")


def put(url, data, fetched_at=1797000000):
    d, body, meta = C.Fetcher(dst)._paths(url)
    os.makedirs(d, exist_ok=True)
    with open(body, "wb") as fh:
        fh.write(data)
    with open(meta, "w", encoding="utf-8") as fh:
        json.dump({"url": url, "fetched_at": fetched_at, "sha256": C.sha256_hex(data), "bytes": len(data)}, fh,
                  indent=1, sort_keys=True)


def copy(url):
    put(url, src.get(url), (src.cached_meta(url) or {}).get("fetched_at", 1797000000))


lines = []
for line in src.get(OF.CATALOG_URL).decode().splitlines():
    m = json.loads(line)["manifest"]
    if m["repo_id"] in OF_REPOS + OF_EXTRA and (m["repo_id"], m.get("part_index")) not in [(l[0], l[1]) for l in lines]:
        lines.append((m["repo_id"], m.get("part_index"), line))
body = "\n".join(l[2] for l in lines) + "\n" + '{"manifest": "not an object"}\n'
put(OF.CATALOG_URL, body.encode())
for repo, _, line in lines:
    m = json.loads(line)["manifest"]
    if m["repo_type"] != "model":
        continue
    copy(HF.info_url(repo, m["revision"]))
    info = HF.fetch_info(src, repo, m["revision"])
    for p, f in HF.files_of(info).items():
        if not f["lfs"] and f["size"] <= HF.SMALL_LIMIT:
            copy("https://huggingface.co/%s/resolve/%s/%s" % (repo, m["revision"], p))

copy(K.COMMIT_API % (K.REPO, COMMIT))
idx = json.loads(src.get(K.raw_url(COMMIT, K.INDEX)))
idx["models"] = [e for e in idx["models"] if e["name"] in K_ENTRIES]
put(K.raw_url(COMMIT, K.INDEX), C.canonical_json(idx))
tsv = src.get(K.raw_url(COMMIT, K.TSV)).decode().splitlines()
folders = {"vibevoice-1.5b", "whisper-tiny", "lfm3-1.7b"}
put(K.raw_url(COMMIT, K.TSV), ("\n".join([tsv[0]] + [l for l in tsv[1:] if l.split("\t")[0] in folders]) + "\n").encode())
for n in K_ENTRIES:
    url = K.raw_url(COMMIT, K.MANIFEST % n)
    copy(url)
    man = json.loads(src.get(url))
    for s in sorted({(f["source"]["repo"], f["source"]["revision"]) for f in man["files"] if f.get("source")}):
        copy(HF.info_url(*s))
print("fixtures written to", dst)
