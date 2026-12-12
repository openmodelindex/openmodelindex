#!/usr/bin/env python3 -I
"""Group OMI listings that describe the same bytes. Not production code.

Reads signed events (JSONL) on stdin, e.g. from `strfry scan` or `nak req`.
Two listings are associated only through identical raw-file SHA-256 values in
their file tags; names, revisions, CIDs and infohashes are never compared to
infer equality. Output: for each weight-file digest seen in more than one
listing, the listings and their distribution locators.
"""
import collections
import json
import sys

WEIGHTS = (".safetensors", ".gguf", ".bin", ".pt", ".pth", ".onnx", ".ckpt")
by_digest = collections.defaultdict(list)
events = {}
for line in sys.stdin:
    ev = json.loads(line)
    events[ev["id"]] = ev
    for t in ev["tags"]:
        if t[0] == "file" and len(t) >= 4 and t[1].endswith(WEIGHTS):
            by_digest[t[3]].append(ev["id"])


def locators(ev):
    out = []
    for t in ev["tags"]:
        if t[0] == "x":
            out.append("btih:" + t[1])
        elif t[0] == "btmh":
            out.append("btmh:" + t[1][:16] + "...")
        elif t[0] == "ipfs" and len(t) > 2 and t[2] == "directory":
            out.append("ipfs:" + t[1][:20] + "...")
    return out


def weight_set(ev):
    return {t[3] for t in ev["tags"] if t[0] == "file" and len(t) >= 4 and t[1].endswith(WEIGHTS)}


groups = {tuple(sorted(set(ids))) for ids in by_digest.values() if len(set(ids)) > 1}
for ids in sorted(groups):
    sets = [weight_set(events[i]) for i in ids]
    print(f"listings sharing weight files: {len(ids)}; identical weight sets: {all(s == sets[0] for s in sets)}")
    for i in ids:
        ev = events[i]
        title = next(t[1] for t in ev["tags"] if t[0] == "title")
        print(f"  {i[:12]} kind={ev['kind']} by={ev['pubkey'][:8]} {title} -> {', '.join(locators(ev))}")
print(f"groups: {len(groups)}")
