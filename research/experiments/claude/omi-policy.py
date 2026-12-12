#!/usr/bin/env python3 -I
"""Experimental strfry writePolicy plugin for the OMI pilot. Not production code.

Reads strfry plugin requests (JSONL on stdin) and answers accept/reject on stdout.
Signature and id checks are already done by strfry before the plugin runs; this
plugin only applies OMI admission policy:

- accept only kind 2003 (NIP-35 torrent), provisional kind 7864 and kind 1985 (NIP-32 label)
- reject NIP-09 kind 5 deletion requests (append-only semantics)
- kind 2003 must carry the pilot tag ["t","omi-v0"], a title, and at least one
  valid exact topic: x = 40 lowercase hex (v1) or btmh = 1220 + 64 hex (v2)
- provisional kind 7864 (IPFS-only artifact listing) must carry the pilot tag,
  a title and at least one CIDv1 base32 ipfs locator
- kind 1985 must carry an e tag and the OMI label namespace
- optional per-node author blocklist via OMI_BLOCK_AUTHORS (comma separated hex)
"""
import json
import os
import re
import sys

V1 = re.compile(r"^[0-9a-f]{40}$")
V2 = re.compile(r"^1220[0-9a-f]{64}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
CIDV1 = re.compile(r"^b[a-z2-7]{20,}$")  # shape check only; a real node should parse with a CID library
NS = "org.openmodelindex"
BLOCKED = {a.strip().lower() for a in os.environ.get("OMI_BLOCK_AUTHORS", "").split(",") if a.strip()}


def first(tags, name):
    for t in tags:
        if len(t) >= 2 and t[0] == name:
            return t[1]
    return None


def decide(ev):
    kind, tags = ev.get("kind"), ev.get("tags", [])
    if ev.get("pubkey", "").lower() in BLOCKED:
        return "reject", "blocked: author not accepted by this node's policy"
    if kind == 5:
        return "reject", "blocked: NIP-09 deletions are not processed by OMI nodes"
    if kind == 2003:
        if first(tags, "t") is None or ["t", "omi-v0"] not in [t[:2] for t in tags]:
            return "reject", "blocked: missing omi-v0 pilot tag"
        if not first(tags, "title"):
            return "reject", "invalid: missing title"
        x, btmh = first(tags, "x"), first(tags, "btmh")
        if x is None and btmh is None:
            return "reject", "invalid: no exact topic (x or btmh)"
        if x is not None and not V1.match(x):
            return "reject", "invalid: x must be 40 lowercase hex"
        if btmh is not None and not V2.match(btmh):
            return "reject", "invalid: btmh must be 1220 + 64 hex"
        return "accept", ""
    if kind == 7864:
        if ["t", "omi-v0"] not in [t[:2] for t in tags] or not first(tags, "title"):
            return "reject", "invalid: missing pilot tag or title"
        cids = [t[1] for t in tags if len(t) >= 2 and t[0] == "ipfs"]
        if not cids or not all(CIDV1.match(c) for c in cids):
            return "reject", "invalid: needs CIDv1 ipfs locators"
        return "accept", ""
    if kind == 1985:
        e = first(tags, "e")
        if e is None or not HEX64.match(e):
            return "reject", "invalid: label needs an e tag"
        if first(tags, "L") != NS:
            return "reject", "blocked: label namespace not accepted"
        return "accept", ""
    return "reject", "blocked: kind not accepted by this OMI node"


for line in sys.stdin:
    try:
        req = json.loads(line)
        ev = req["event"]
        action, msg = decide(ev)
        out = {"id": ev["id"], "action": action}
        if action == "reject":
            out["msg"] = msg
            print(f"omi-policy reject {ev['id'][:12]} src={req.get('sourceType')} {msg}", file=sys.stderr)
    except Exception as exc:  # malformed request: reject rather than crash
        out = {"id": (req.get("event", {}) or {}).get("id", ""), "action": "reject", "msg": f"error: {exc}"}
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()
