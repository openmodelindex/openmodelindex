# Draft: portable index snapshots over BitTorrent and IPFS

Status: OMI design draft. Not implemented beyond today's `omi export` / `omi import`. Deferrable for public interoperability. Measurements behind it are in [../compat/snapshot-repro/](../compat/snapshot-repro/) (2026-12-11).

## Aim

Any node can export its event set; anyone can fetch the file over BitTorrent or IPFS from whoever seeds it; two nodes holding the same event set produce the same file, the same infohash and the same CID, so seeders of identical snapshots form one swarm. Import never trusts the snapshot: every event is checked again (signature, profile, local policy), exactly as `omi import` does now.

## 1. Canonical content

- One file, `omi-snapshot-0.2-<h16>.jsonl`, where `<h16>` is the first 16 hex characters of the file's SHA-256.
- One event per line, exactly as `strfry export` serializes it (strfry re-serializes every event with fixed key order, so input formatting does not matter; verified).
- Lines sorted by `created_at` ascending, then `id` ascending (lowercase hex string order). `strfry export` alone is not enough: it orders by `created_at` but breaks same-second ties by local insertion order, which differs between nodes (verified: different raw hashes, identical after sorting).
- Each line ends with `\n`; no blank lines; UTF-8.
- Uncompressed. Compression is optional for transport only and is never the identity. If gzip is offered, write it with `mtime=0` and no file name in the header (Python's default `gzip.open` embeds the current time, so two compressions of the same file differ; verified).

Identity of a snapshot = SHA-256 of this file. Two snapshots with the same hash contain the same events.

## 2. Manifest

Unchanged from `omi-snapshot-0.2` (format, profile, events, bytes, sha256, file, created_at), plus optional locators once published:

```json
{"format":"omi-snapshot-0.2","profile":"omi-v0.2","events":100000,"bytes":78177780,
 "sha256":"<64 hex>","file":"omi-snapshot-0.2-<h16>.jsonl","created_at":1797000000,
 "order":"created_at,id","btih":"<40 hex>","btmh":"1220<64 hex>","ipfs":"<CIDv1 base32>"}
```

The manifest is not reproducible (it has `created_at`) and does not need to be. It is a convenience; `omi import --manifest` checks the JSONL against it.

## 3. BitTorrent

- Single-file hybrid (v1 + v2) torrent of the canonical file, name = the file name above.
- Piece length 1 MiB for files up to 4 GiB, 4 MiB above. No `private` flag, no `source` key, no trackers or web seeds inside the info dictionary (they do not affect the infohash but keep the metadata minimal; trackers can be added to magnets by whoever shares them).
- With a single file, a fixed name and fixed piece length, any BEP 52-compliant creator produces the same v1 and v2 infohashes. Not yet tested with real tools (needs a libtorrent-based creator; mktorrent is v1-only).
- Magnet: `magnet:?xt=urn:btih:<v1>&xt=urn:btmh:1220<v2>&dn=<file name>`.

## 4. IPFS

- Add the single file with the IPIP-0499 `unixfs-v1-2025` profile (CIDv1, raw leaves, 1 MiB fixed chunks, balanced layout, 1024 links per node). Other parameters give other CIDs for the same bytes, so the manifest and announcement should name the profile.
- Publish as `ipfs:<CIDv1 base32>`. Not yet tested with a real IPFS implementation.

## 5. Announcing a snapshot as an OMI event

Use an ordinary OMI kind 2003 listing (the snapshot is a hybrid torrent, so NIP-35 fits and generic torrent clients show a working magnet). No new kind, no validator change; the current validator already accepts it because `format` is free text.

```json
{
  "kind": 2003,
  "content": "Export of the OMI index held by node.example.org on 2026-12-11. Every event inside is independently signed by its author; verify on import.",
  "tags": [
    ["t", "omi-v0.2"],
    ["t", "omi-snapshot"],
    ["i", "tcat:data,omi-snapshot"],
    ["title", "OMI index snapshot 2026-12-11 (100000 events)"],
    ["publisher", "node.example.org operator"],
    ["r", "https://node.example.org/snapshots/"],
    ["revision", "<64 hex sha256 of the JSONL>"],
    ["license", "LicenseRef-OMI-Snapshot"],
    ["license_url", "https://node.example.org/snapshots/terms"],
    ["format", "omi-snapshot-0.2"],
    ["size", "78177780"],
    ["x", "<v1 infohash>"],
    ["i", "btmh:1220<64 hex>"],
    ["i", "ipfs:<CIDv1 base32>"],
    ["file", "omi-snapshot-0.2-<h16>.jsonl", "78177780", "<64 hex sha256>"],
    ["i", "sha256:<64 hex sha256>"],
    ["files_complete", "true"]
  ]
}
```

Conventions this relies on (proposed in [../proposed-schema-changes.md](../proposed-schema-changes.md)):

- `["t","omi-snapshot"]` and `format` = `omi-snapshot-0.2` mark the listing as an index snapshot. Search UIs exclude them from model results by default and may show them on a separate page.
- `revision` and the `sha256:` tag both carry the JSONL hash, so `#i` finds every announcement of the same snapshot, whoever made it.
- The licence line is a placeholder: the file is a compilation of statements signed by many authors. What licence, if any, an exporter can state is for the legal review before public launch.

## 6. Import safety (unchanged rules)

- Never `strfry import` a downloaded snapshot directly; it bypasses the write policy (research L5). Use `omi import`, which verifies the manifest when given and runs every event through admission.
- Enforce size and line limits before decompressing or parsing (already in `omi import`).
- A snapshot can omit events or include spam but cannot forge them; after import, normal NIP-77 sync fills gaps.

## 7. Requested change in code not owned by the standards workstream

`node/lib/omi_cli.py` `cmd_export` (owner: Agent 2):

1. Sort exported lines by (`created_at`, `id`) before hashing and writing. For large sets, `strfry export` output is already in `created_at` order, so only runs of equal timestamps need sorting; this can be done in a streaming pass with a small buffer.
2. Write gzip with `gzip.GzipFile(filename="", mode="wb", fileobj=..., mtime=0)`.
3. Name the file after its hash (`omi-snapshot-0.2-<h16>.jsonl`) or add `"order": "created_at,id"` to the manifest so readers know the file is canonical.
