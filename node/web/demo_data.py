#!/usr/bin/env python3
"""Synthetic event templates for the omi-web demo. Not real models; example.invalid URLs only.

    demo_data.py listings            > listings.jsonl     (unsigned templates)
    demo_data.py author-labels IDS   > author.jsonl       (withdrawal, supersession by the listing author)
    demo_data.py third-labels IDS    > third.jsonl        (claims by another key)

IDS is a file with the published listing ids, one per line, in the order printed by `omi publish`.
"""
import hashlib
import json
import sys

CID = "bafybeidmhdaoh23qj4qswhxvofzf4ecdoiwktyoiu6yx2nwzz52kstapua"
PUBS = ["Example Lab", "Synthetic Research", "Open Weights Collective", "Tiny Models Inc"]
FAMILIES = ["Aurora", "Basalt", "Cirrus", "Dune", "Ember", "Fjord", "Granite", "Harbor"]
FORMATS = [("safetensors", ""), ("gguf", "Q4_K_M"), ("gguf", "Q8_0"), ("safetensors", "fp16")]
LICENSES = ["Apache-2.0", "MIT", "CC-BY-4.0", "LicenseRef-example-community"]


def hx(*parts):
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()


def listing(i, fam, size_b, fmt, quant, lic, pub, mech, weights_digest, extra=None, title=None, content=None):
    size = 1000000 * (i + 3)
    files = [["file", "model.%s" % ("gguf" if fmt == "gguf" else "safetensors"), str(size - 2048), weights_digest, "weights"],
             ["file", "config.json", "1024", hx("cfg", i), "config"],
             ["file", "tokenizer.json", "1024", hx("tok", fam), "tokenizer"]]
    tags = [["t", "omi-v0.2"], ["title", title or "%s %dB %s%s (synthetic)" % (fam, size_b, fmt, " " + quant if quant else "")],
            ["publisher", pub], ["r", "https://example.invalid/%s/%s-%db" % (pub.lower().replace(" ", "-"), fam.lower(), size_b)],
            ["revision", hx("rev", fam, size_b)[:40]], ["license", lic],
            ["license_url", "https://example.invalid/licenses/%s" % lic.lower()], ["format", fmt], ["size", str(size)],
            ["params", str(size_b * 1000000000)], ["architecture", "transformer"]] + files + [
            ["files_complete", "true"], ["i", "sha256:" + weights_digest]]
    if quant:
        tags.append(["quantization", quant])
    kind = 2003 if "v1" in mech else 7864
    if "v1" in mech:
        tags.append(["x", hx("v1", i)[:40]])
    if "v2" in mech:
        tags.append(["i", "btmh:1220" + hx("v2", i)])
    if "ipfs" in mech:
        tags.append(["i", "ipfs:" + CID])
    if "https" in mech:
        tags.append(["download", "https://mirror.example.invalid/%s-%db-%d.tar" % (fam.lower(), size_b, i)])
    return {"kind": kind, "content": content or "Synthetic %s %dB release packaged as %s. Demo data, not a real model." % (fam, size_b, fmt),
            "tags": tags + (extra or [])}


def listings():
    out = []
    mechs = [("v1",), ("v1", "v2"), ("ipfs",), ("https",), ("v2",), ("v1", "https"), ("ipfs", "https")]
    i = 0
    for f, fam in enumerate(FAMILIES):
        for size_b in (1, 7):
            for k, (fmt, quant) in enumerate(FORMATS[: 2 + (f % 3)]):
                weights = hx("w", fam, size_b, fmt, quant)
                out.append(listing(i, fam, size_b, fmt, quant, LICENSES[f % 4], PUBS[f % 4], mechs[i % len(mechs)], weights))
                i += 1
    # same weights, different package (related, not interchangeable)
    w = hx("w", "Aurora", 1, "safetensors", "")
    out.append(listing(i, "Aurora", 1, "safetensors", "", "Apache-2.0", "Example Lab", ("ipfs",), w,
                       title="Aurora 1B safetensors (synthetic, IPFS mirror with other config)"))
    i += 1
    # hostile text is shown as text
    out.append(listing(i, "Hostile", 1, "gguf", "Q4_K_M", "MIT", "<b>Not bold</b> Lab", ("v1",), hx("w", "hostile"),
                       title='<script>alert("title")</script> Hostile title test (synthetic)',
                       content='Description with <img src=x onerror=alert(1)> and "quotes" & ampersands.'))
    return out


def ids(path):
    with open(path) as fh:
        return [l.strip() for l in fh if l.strip()]


def label(claim, targets, result="confirmed", method="manual review of demo data", content="", extra=None):
    return {"kind": 1985, "content": content, "tags": [["t", "omi-v0.2"], ["L", "org.openmodelindex"],
            ["l", claim, "org.openmodelindex"]] + [["e", t] for t in targets] +
            [["result", result], ["observed_at", "1797000000"], ["method", method]] + (extra or [])}


def author_labels(L):
    new = listing(900, "Basalt", 1, "safetensors", "", "MIT", "Synthetic Research", ("v1", "v2"), hx("w", "Basalt", 1, "safetensors", ""),
                  title="Basalt 1B safetensors (synthetic, corrected release)", extra=[["e", L[4], "", "supersedes"]])
    return [label("withdrawn", [L[2]], content="Withdrawn by the author: wrong license file in the package."), new]


def third_labels(L):
    return [
        label("security_warning", [L[1]], content="Demo warning: tokenizer config references remote code.",
              method="static inspection of config files", extra=[["evidence", "https://example.invalid/reports/1"]]),
        label("origin_match", [L[0]], content="Compared complete manifest with the pinned upstream release.",
              method="manifest comparison against upstream revision"),
        label("locator_availability", [L[0]], extra=[["locator", "urn:btih:" + hx("v1", 0)[:40]]],
              method="DHT lookup and metadata fetch", content="Swarm reachable with 3 seeds."),
        label("package_equivalence", [L[0], L[-2]], result="rejected", method="compared complete manifests",
              content="Config files differ: related, not interchangeable."),
        label("withdrawn", [L[3]], content="A third party cannot withdraw someone else's listing; this has no effect."),
    ]


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "listings":
        evs = listings()
    elif cmd == "author-labels":
        evs = author_labels(ids(sys.argv[2]))
    elif cmd == "third-labels":
        evs = third_labels(ids(sys.argv[2]))
    else:
        sys.exit(__doc__)
    for ev in evs:
        print(json.dumps(ev, ensure_ascii=False))
