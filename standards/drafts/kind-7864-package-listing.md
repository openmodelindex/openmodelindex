# Draft: kind 7864, content-addressed package listing

Status: draft only, not submitted. Two possible upstream steps, in order of effort:

1. A registry-of-kinds PR adding the YAML entry below (github.com/nostr-protocol/registry-of-kinds; "Any reasonable event definition can be added here. Implementation and how-to-use guides must exist elsewhere."). This is the step that matters for avoiding collisions. Do it when the OMI node and the OMI search UI both implement the kind, and link SCHEMA.md as the guide.
2. Optionally later, a NIP PR with the text below, once two independent clients and one relay implement it (NIPs README acceptance criteria).

Kind 7864 was free on 2026-12-11 (absent from NIPs README `f6a79e4` and registry `204f47c`; no open PR uses it). Re-check immediately before filing. If reviewers prefer a number next to NIP-35, 2005 was also free.

The definition is deliberately not OMI-specific. OMI-only rules (the `omi-v0.2` marker, licence evidence, limits) remain an OMI profile on top.

---

## Registry PR description

**Add kind 7864: Package Listing (content-addressed, no BitTorrent v1 infohash)**

A regular event that lists a downloadable package (a set of files) by content address, for packages that kind 2003 (NIP-35) cannot describe because they have no v1 infohash: IPFS-only, BitTorrent v2-only, or plain HTTPS downloads with file digests. Tags follow NIP-35 (`title`, `file`, `i` prefixes, `t`) so the same parser handles both kinds. Kind 2003 remains the kind for anything with a v1 infohash; publishers must not invent a v1 hash to fit NIP-35.

In use by: Open Model Index pilot nodes and search UI (link to repository). Spec: SCHEMA.md in that repository.

## Registry YAML entry

```yaml
  7864:
    description: Package Listing
    summary: "Regular event listing a downloadable package (set of files) without a BitTorrent v1 infohash: IPFS-only, BitTorrent v2-only or HTTPS-only. NIP-35-shaped tags: `title`, `file` (path, size, optional sha256), `i` locators `btmh:<multihash hex>` (v2 infohash), `ipfs:<CIDv1 base32>`, `sha256:<hex>` (file digest), optional `download` HTTPS URL, `t` categories. Must not carry `x`; packages with a v1 infohash use kind 2003. Content is a plain-text description."
    in_use: true
    content:
      type: free
    required:
      - title
    multiple:
      - file
      - i
      - t
      - download
    tags:
      - *titletag
      -
        name: file
        next:
          type: free
          required: true
          next:
            type: free
            next:
              type: hex
              min: 64
              max: 64
      -
        name: i
        next:
          type: free
          required: true
      -
        name: download
        next:
          type: url
          required: true
      -
        name: size
        next:
          type: free
          required: true
```

## NIP text (optional, later)

```
NIP-XX
======

Package Listings
----------------

`draft` `optional`

`kind 7864` lists a downloadable package, meaning a fixed set of files, by content address when it
cannot be described by a NIP-35 torrent (`kind 2003`) because no BitTorrent v1 info hash exists.

Tags are the NIP-35 tags, with these differences:

- `x` MUST NOT be present. If a v1 info hash exists, publish `kind 2003` instead.
- At least one locator MUST be present:
  - `["i", "btmh:<hex>"]`: BitTorrent v2 info hash in multihash hex form (`1220` + 64 lowercase hex), the value of `xt=urn:btmh:` in a magnet link (BEP 9).
  - `["i", "ipfs:<cid>"]`: IPFS CID of the package (a directory, or the single file), CIDv1 base32 lowercase.
  - `["download", "<https url>"]`: a direct download of the package. Mutable and not content-addressed.
- `["file", <path>, <size>, <sha256>]`: as NIP-35, with an optional lowercase hex SHA-256 of the file bytes.
- `["i", "sha256:<hex>"]` MAY be added for files whose digest should be searchable with `#i`.
- `["size", <bytes>]` MAY give the total package size.

Several locators in one event are a claim by the author that they all deliver the same files.
Clients MUST NOT contact trackers, gateways or URLs automatically; they build `magnet:?xt=urn:btmh:...`
and `ipfs://<cid>` links for the user to open.

Comments use NIP-22.

Example:

{
  "kind": 7864,
  "content": "Example model weights, IPFS only.",
  "tags": [
    ["title", "example-model-7b-q4"],
    ["i", "ipfs:bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"],
    ["file", "model.gguf", "4081004224", "<64 hex>"],
    ["file", "LICENSE", "11357", "<64 hex>"],
    ["i", "sha256:<64 hex>"],
    ["size", "4081015581"],
    ["t", "ai-model"]
  ]
}
```

## Alternatives considered and why they do not fit

- Kind 2003 with `x` optional: today's dtan shows a broken magnet, noStrudel and Lighthouse drop the event; and an IPFS or HTTPS package is not a torrent (see ../STATUS.md section 1).
- NIP-94 kind 1063 (file metadata): describes one file, `url` and `m` expected; no multi-file package.
- NIP-82 kind 3063 (software asset): one file, required `m`, `version` and platform `f`; designed for app distribution.
- Addressable kinds (30000 range): a listing is an immutable statement; corrections are new events that reference the old one, so replaceable semantics are not wanted.
