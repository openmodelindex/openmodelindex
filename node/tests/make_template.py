#!/usr/bin/env python3
"""Print an unsigned OMI 0.2 template for tests. Synthetic data only.

  make_template.py listing TITLE [--ts N] [--kind 2003|7864] [--weights HEX] [--supersedes ID]
  make_template.py label CLAIM TARGET [--target2 ID] [--result R]
"""
import argparse
import json
import os

ap = argparse.ArgumentParser()
ap.add_argument("type", choices=["listing", "label"])
ap.add_argument("a")
ap.add_argument("b", nargs="?")
ap.add_argument("--ts", type=int)
ap.add_argument("--kind", type=int, default=2003)
ap.add_argument("--weights")
ap.add_argument("--supersedes")
ap.add_argument("--target2")
ap.add_argument("--result", default="confirmed")
a = ap.parse_args()
rnd = lambda n: os.urandom(n).hex()  # noqa: E731
M = ["t", "omi-v0.2"]
if a.type == "listing":
    w = a.weights or rnd(32)
    tags = [M, ["title", a.a], ["publisher", "Test Lab"], ["r", "https://example.invalid/test/" + rnd(4)],
            ["revision", rnd(20)], ["license", "Apache-2.0"], ["license_url", "https://example.invalid/LICENSE"],
            ["format", "safetensors"], ["size", "1049088"],
            ["file", "model.safetensors", "1048576", w, "weights"], ["file", "config.json", "512", rnd(32), "config"],
            ["files_complete", "true"], ["i", "sha256:" + w]]
    if a.kind == 2003:
        tags += [["x", rnd(20)], ["i", "btmh:1220" + rnd(32)]]
    else:
        tags += [["i", "btmh:1220" + rnd(32)]]
    if a.supersedes:
        tags.append(["e", a.supersedes, "", "supersedes"])
    ev = {"kind": a.kind, "content": "Synthetic test listing %s. Not a real model." % a.a, "tags": tags}
else:
    ns = "org.openmodelindex"
    tags = [M, ["L", ns], ["l", a.a, ns], ["e", a.b]] + ([["e", a.target2]] if a.target2 else []) + \
           [["result", a.result], ["observed_at", "1797000000"], ["method", "synthetic test label"]]
    ev = {"kind": 1985, "content": "test label", "tags": tags}
if a.ts:
    ev["created_at"] = a.ts
print(json.dumps(ev))
