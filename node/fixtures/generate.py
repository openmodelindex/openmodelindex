#!/usr/bin/env python3
"""Generate signed OMI 0.2 fixtures (valid and invalid) with nak.

    python3 fixtures/generate.py            # writes fixtures/events.jsonl and fixtures/expected.json

TEST KEYS ONLY. The secret keys below are public and must never be used for
real records. Signatures are randomized by nak, so regenerating changes ids;
commit the regenerated files together.

expected.json maps each fixture name to:
  valid: true/false
  layer: where an invalid event must be caught
         "json"      strict parser (duplicate keys)
         "signature" NIP-01 id/signature check (nak verify, relay)
         "profile"   omi_validate.validate_event
         "relay"     relay limits configured by omi (future timestamp)
  reason: substring expected in the validator message (profile layer)
"""
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TEST_KEY_A = "0" * 63 + "1"   # TEST ONLY
TEST_KEY_B = "0" * 63 + "2"   # TEST ONLY
T0 = 1797000000
M = ["t", "omi-v0.2"]
H = lambda c: c * 64  # noqa: E731
CID = "bafybeidmhdaoh23qj4qswhxvofzf4ecdoiwktyoiu6yx2nwzz52kstapua"


def base(**over):
    tags = [M, ["title", "Fixture Model 1B"], ["publisher", "Fixture Lab"],
            ["r", "https://example.invalid/fixture-lab/model-1b"], ["revision", "v1.0.0"],
            ["license", "Apache-2.0"], ["license_url", "https://example.invalid/fixture-lab/model-1b/LICENSE"],
            ["format", "safetensors"], ["size", "1049088"]]
    return tags


def listing(kind=2003, extra=(), drop=(), content="Synthetic fixture. Not a real model.", ts=None):
    tags = [t for t in base() if t[0] not in drop]
    if kind == 2003 and "x" not in drop:
        tags.append(["x", "1" * 40])
    tags += [list(t) for t in extra]
    return {"kind": kind, "content": content, "created_at": ts or T0, "tags": tags}


def label(claim, targets, result="confirmed", extra=(), drop=(), ns="org.openmodelindex"):
    tags = [M, ["L", ns], ["l", claim, ns]] + [["e", t] for t in targets] + \
           [["result", result], ["observed_at", str(T0)], ["method", "Compared complete manifest to pinned upstream (fixture)"]]
    tags = [t for t in tags if t[0] not in drop] + [list(t) for t in extra]
    return {"kind": 1985, "content": "fixture label", "created_at": T0 + 10, "tags": tags}


FILES = [["file", "model.safetensors", "1048576", H("3"), "weights"], ["file", "config.json", "512", H("4"), "config"]]


def sign(tmpl, key=TEST_KEY_A):
    env = dict(os.environ, NOSTR_SECRET_KEY=key)
    r = subprocess.run(["nak", "event"], input=json.dumps(tmpl), capture_output=True, text=True, env=env, check=True)
    ev = json.loads(r.stdout.strip().splitlines()[-1])
    assert ev["content"] == tmpl["content"] and ev["tags"] == tmpl["tags"], "nak changed the template"
    return ev


def main():
    cases = []  # (name, event-or-raw-text, valid, layer, reason)

    def add(name, tmpl, valid=True, layer="profile", reason="", key=TEST_KEY_A, mutate=None):
        ev = sign(tmpl, key)
        if mutate:
            ev = mutate(ev)
        cases.append((name, ev, valid, layer, reason))
        return ev

    torrent = add("valid-2003-hybrid-complete", listing(extra=[["i", "btmh:1220" + H("2")]] + FILES +
                  [["files_complete", "true"], ["i", "sha256:" + H("3")], ["t", "ai-model"], ["i", "tcat:ai,model"]]))
    add("valid-2003-v1-minimal", listing(ts=T0 + 1))
    ipfs = add("valid-7864-ipfs-only", listing(7864, drop=("size",), extra=[["size", "1049100"], ["i", "ipfs:" + CID], FILES[0], ["file", "config.json", "524", H("5"), "config"],
                                                     ["files_complete", "true"], ["i", "sha256:" + H("3")]]))
    add("valid-7864-v2-only", listing(7864, extra=[["i", "btmh:1220" + H("6")]], ts=T0 + 2))
    add("valid-7864-https-only", listing(7864, extra=[["download", "https://example.invalid/pkg.tar"]], ts=T0 + 3))
    add("valid-2003-historical-2015", listing(ts=1420070400))
    add("valid-2003-same-second-a", listing(ts=T0 + 5, extra=[["revision2", "a"]]))
    add("valid-2003-same-second-b", listing(ts=T0 + 5, extra=[["revision2", "b"]]))
    add("valid-2003-unicode-title", listing(drop=("title",), extra=[["title", "Modèle d'exemple 模型"]], ts=T0 + 6))
    add("valid-2003-supersedes", listing(extra=[["e", torrent["id"], "", "supersedes"]], ts=T0 + 7))
    add("valid-2003-partial-files", listing(extra=[["file", "model.safetensors", "1048576"]], ts=T0 + 8))
    add("valid-label-origin-match", label("origin_match", [torrent["id"]]))
    add("valid-label-withdrawn", label("withdrawn", [torrent["id"]]))
    add("valid-label-package-equivalence", label("package_equivalence", [torrent["id"], ipfs["id"]], result="rejected"), key=TEST_KEY_B)
    add("valid-label-locator-availability", label("locator_availability", [torrent["id"]], extra=[["locator", "urn:btih:" + "1" * 40]]), key=TEST_KEY_B)
    add("valid-label-security-warning", label("security_warning", [torrent["id"]], result="unknown"), key=TEST_KEY_B)

    inv = lambda name, tmpl, reason, **kw: add(name, tmpl, False, "profile", reason, **kw)  # noqa: E731
    inv("invalid-no-marker", {**listing(), "tags": [t for t in listing()["tags"] if t != M]}, "marker")
    inv("invalid-old-marker", {**listing(), "tags": [["t", "omi-v0"]] + [t for t in listing()["tags"] if t != M]}, "marker")
    inv("invalid-two-markers", listing(extra=[M]), "marker")
    inv("invalid-kind-1", {"kind": 1, "content": "x", "created_at": T0, "tags": [M]}, "not in the OMI 0.2 profile")
    inv("invalid-kind-5-deletion", {"kind": 5, "content": "", "created_at": T0, "tags": [M, ["e", torrent["id"]]]}, "not in the OMI 0.2 profile")
    inv("invalid-expiration-tag", listing(extra=[["expiration", str(T0 + 100)]]), "expiration")
    inv("invalid-2003-no-x", listing(drop=("x",)), "exactly one x")
    inv("invalid-2003-x-uppercase", listing(drop=("x",), extra=[["x", "A" * 40]]), "40 lowercase hex")
    inv("invalid-2003-two-x", listing(extra=[["x", "2" * 40]]), "exactly one x")
    inv("invalid-7864-with-x", listing(7864, extra=[["x", "1" * 40], ["i", "ipfs:" + CID]]), "forbidden on kind 7864")
    inv("invalid-7864-no-locator", listing(7864), "at least one locator")
    inv("invalid-btmh-format", listing(extra=[["i", "btmh:1220" + "z" * 64]]), "btmh must be")
    inv("invalid-two-btmh", listing(extra=[["i", "btmh:1220" + H("2")], ["i", "btmh:1220" + H("6")]]), "at most one btmh")
    inv("invalid-ipfs-cidv0", listing(7864, extra=[["i", "ipfs:QmYwAPJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWnPbdG"]]), "CIDv0")
    inv("invalid-ipfs-bad-cid", listing(7864, extra=[["i", "ipfs:bafybeigarbage"]]), "ipfs locator")
    inv("invalid-missing-publisher", listing(drop=("publisher",)), "publisher")
    inv("invalid-duplicate-title", listing(extra=[["title", "Second title"]]), "duplicate singleton")
    inv("invalid-source-http", listing(drop=("r",), extra=[["r", "http://example.invalid/x"]]), "https")
    inv("invalid-source-credentials", listing(drop=("r",), extra=[["r", "https://user:pw@example.invalid/x"]]), "credentials")
    inv("invalid-license-url-javascript", listing(drop=("license_url",), extra=[["license_url", "javascript:alert(1)"]]), "https")
    inv("invalid-size-zero", listing(drop=("size",), extra=[["size", "0"]]), "size must be")
    inv("invalid-size-leading-zero", listing(drop=("size",), extra=[["size", "0123"]]), "size must be")
    inv("invalid-size-unsafe-integer", listing(drop=("size",), extra=[["size", str(2 ** 53)]]), "size must be")
    inv("invalid-file-traversal", listing(extra=[["file", "../etc/passwd", "1"]]), "path segment")
    inv("invalid-file-absolute", listing(extra=[["file", "/etc/passwd", "1"]]), "absolute")
    inv("invalid-file-duplicate", listing(extra=[["file", "a.bin", "1"], ["file", "a.bin", "2"]]), "duplicate file path")
    inv("invalid-files-complete-sum", listing(drop=("size",), extra=FILES + [["size", "999"], ["files_complete", "true"]]), "sum to")
    inv("invalid-files-complete-no-digest", listing(extra=[["file", "model.safetensors", "1049088"], ["files_complete", "true"]]), "sha256 for every file")
    inv("invalid-sha256-index-mismatch", listing(extra=FILES + [["i", "sha256:" + H("9")]]), "does not match")
    inv("invalid-label-namespace", label("origin_match", [torrent["id"]], ns="com.example"), "org.openmodelindex")
    inv("invalid-label-unknown-claim", label("is_cool", [torrent["id"]]), "unknown claim")
    inv("invalid-label-equivalence-one-target", label("package_equivalence", [torrent["id"]]), "2 distinct")
    inv("invalid-label-no-method", label("origin_match", [torrent["id"]], drop=("method",)), "method")
    inv("invalid-label-availability-no-locator", label("locator_availability", [torrent["id"]]), "locator")
    inv("invalid-label-withdrawn-rejected", label("withdrawn", [torrent["id"]], result="rejected"), "withdrawn requires")
    inv("invalid-content-too-long", listing(content="x" * 5000), "content longer")
    inv("invalid-title-too-long", listing(drop=("title",), extra=[["title", "T" * 300]]), "longer than 256")
    inv("invalid-title-terminal-escape", listing(drop=("title",), extra=[["title", "Model\u001b[2J"]]), "control or bidi")
    inv("invalid-title-bidi-override", listing(drop=("title",), extra=[["title", "model\u202egnp.exe"]]), "control or bidi")
    inv("invalid-content-escape", listing(content="desc\u009b31m"), "control or bidi")
    add("valid-2003-multiline-description", listing(content="Line one.\n\tLine two.", ts=T0 + 9))
    inv("invalid-too-many-tags", listing(extra=[["t", "c%d" % i] for i in range(260)]), "more than 256 tags")

    def tamper(ev):
        ev = dict(ev)
        ev["content"] = "tampered after signing"
        return ev

    def badsig(ev):
        ev = dict(ev)
        ev["sig"] = ("0" if ev["sig"][0] != "0" else "1") + ev["sig"][1:]
        return ev
    add("invalid-tampered-content", listing(ts=T0 + 20), False, "signature", mutate=tamper)
    add("invalid-bad-signature", listing(ts=T0 + 21), False, "signature", mutate=badsig)
    add("invalid-future-timestamp", listing(ts=int(time.time()) + 10 * 365 * 86400), False, "relay", "too far in the future")

    lines, expected = [], {}
    for name, ev, valid, layer, reason in cases:
        lines.append(json.dumps(ev, ensure_ascii=False, separators=(",", ":")))
        expected[name] = {"id": ev["id"], "valid": valid, "layer": layer, "reason": reason}
    # Raw-text fixture: duplicate JSON key (cannot be represented as a Python dict).
    dup = sign(listing(ts=T0 + 22))
    raw = json.dumps(dup, separators=(",", ":"))
    raw = raw[:-1] + ',"content":"duplicate key"}'
    lines.append(raw)
    expected["invalid-duplicate-json-key"] = {"id": dup["id"], "valid": False, "layer": "json", "reason": "duplicate JSON key"}

    with open(os.path.join(HERE, "events.jsonl"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    with open(os.path.join(HERE, "expected.json"), "w", encoding="utf-8") as fh:
        json.dump({"names": list(expected), "cases": expected}, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    print("wrote %d fixtures (%d valid)" % (len(expected), sum(c["valid"] for c in expected.values())))


if __name__ == "__main__":
    sys.exit(main())
