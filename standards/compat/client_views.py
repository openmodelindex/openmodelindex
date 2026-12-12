#!/usr/bin/env python3
"""What would existing NIP-35 clients show for OMI listings?

This is a line-by-line port of the kind 2003 parsing rules of three open-source
NIP-35 clients, applied offline to the signed OMI fixtures. Nothing is published
and no network access is used. Python 3.8+ standard library only.

Ported sources (read 2026-12-11):
  dtan        github.com/v0l/dtan  src/nostr-torrent.ts (NostrTorrent.fromEvent,
              magnetLink) at 7d7c78ced1, src/element/torrent-tag.tsx
  noStrudel   github.com/hzrd149/nostrudel src/helpers/nostr/torrents.ts
              (validateTorrent, getTorrentMagnetLink) at c42f656772, with
              applesauce packages/common/src/helpers/torrent.ts at e9e8cf7254
  Lighthouse  github.com/jblemee/lighthouse internal/nostr/events.go
              (ParseTorrentEvent) and internal/indexer/indexer.go at 667ef2820f

Valid kind 7864 fixtures are also evaluated "as if" their tags were published
under kind 2003 without an x tag, which is what an x-optional NIP-35 amendment
would put in front of today's clients.

Usage: python3 -I standards/compat/client_views.py [node/fixtures/events.jsonl node/fixtures/expected.json]
"""
import json
import os
import re
import sys

HEX40 = re.compile(r"^[0-9a-fA-F]{40}$")
HEX40_LOWER_OR_UPPER = re.compile(r"^[0-9a-f]{40}$", re.I)


def dtan(ev):
    """NostrTorrent.fromEvent + magnetLink + tag chips."""
    info_hash, title, files, trackers, chips = "", "", 0, 0, []
    for t in ev["tags"]:
        if len(t) < 2 or not t[1]:
            continue
        k = t[0]
        if k == "title":
            title = t[1]
        elif k in ("x", "btih"):
            if HEX40.match(t[1]):
                info_hash = t[1].lower()
        elif k == "file":
            files += 1
        elif k == "tracker":
            trackers += 1
        elif k == "i":
            idx = t[1].find(":")
            if 0 < idx < len(t[1]) - 1:
                typ, val = t[1][:idx], t[1][idx + 1:]
                if typ not in ("tcat",):
                    chips.append("#" + val[:14] + ("..." if len(val) > 14 else ""))
        elif k == "t":
            chips.append("#" + t[1])
    magnet = ("xt=urn:btih:%s&" % info_hash if info_hash else "") + "dn=...&tr=" + (
        "<event trackers>" if trackers else "<6 dtan default public trackers>")
    shown = "listed"
    if not info_hash:
        shown = "listed, BROKEN magnet (no xt)"
    return shown, "magnet:?" + magnet, chips


def nostrudel(ev):
    """validateTorrent: title and x (or legacy btih) must be present; magnet uses x as is."""
    title = next((t[1] for t in ev["tags"] if len(t) > 1 and t[0] == "title"), None)
    x = next((t[1] for t in ev["tags"] if len(t) > 1 and t[0] == "x"), None)
    x = x or next((t[1] for t in ev["tags"] if len(t) > 1 and t[0] == "btih"), None)
    if not (title and x):
        return "hidden (validateTorrent false)"
    if not HEX40_LOWER_OR_UPPER.match(x):
        return "listed with invalid magnet (no 40-hex check in noStrudel list view)"
    return "listed, working v1 magnet"


def lighthouse(ev):
    """ParseTorrentEvent then indexer skip rule."""
    info_hash, size = "", None
    for t in ev["tags"]:
        if len(t) < 2:
            continue
        if t[0] in ("x", "btih", "infohash"):
            info_hash = t[1].lower()
        elif t[0] == "size" and t[1].isdigit():
            size = int(t[1])
    if not info_hash:
        return "skipped (no info hash)"
    return "indexed (torznab), size tag read: %s" % (size if size is not None else "none")


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.abspath(os.path.join(here, "..", ".."))
    ev_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(root, "node", "fixtures", "events.jsonl")
    ex_path = sys.argv[2] if len(sys.argv) > 2 else os.path.join(root, "node", "fixtures", "expected.json")
    expected = json.load(open(ex_path, encoding="utf-8"))["cases"]
    by_id = {}
    with open(ev_path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                e = json.loads(line)
                by_id[e["id"]] = e
    rows = []
    for name, case in expected.items():
        if not case.get("valid") or case["id"] not in by_id:
            continue
        ev = by_id[case["id"]]
        if ev["kind"] == 2003:
            rows.append((name, "2003", ev))
        elif ev["kind"] == 7864:
            hypo = dict(ev, kind=2003)
            rows.append((name, "7864 as 2003 (hypothetical)", hypo))
    for name, how, ev in rows:
        shown, magnet, chips = dtan(ev)
        print("%s [%s]" % (name, how))
        print("  dtan:       %s; %s" % (shown, magnet))
        print("              unknown i/t tags shown as search chips: %s" % (", ".join(chips[:6]) or "none"))
        print("  noStrudel:  %s" % nostrudel(ev))
        print("  Lighthouse: %s" % lighthouse(ev))


if __name__ == "__main__":
    main()
