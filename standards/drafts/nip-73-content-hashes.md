# Draft: NIP-73 content hash identifiers

Status: draft only, not submitted. Target: github.com/nostr-protocol/nips `73.md` (last changed `bec0fc8`, 2026-11-16, "Add OSM tag kind"). Several other NIP-73 additions are open (Namecoin #2353, Wikidata #2150, git permalinks #1859, podcast medium #2468), so this follows an established pattern. Check for a competing hash proposal right before filing.

Why OMI wants this: OMI listings already use `["i","sha256:..."]`, `["i","btmh:..."]` and `["i","ipfs:..."]`. Registering them in NIP-73 gives one shared vocabulary for `i` prefixes (NIP-35 and NIP-73 both use `i`), prevents a later conflicting definition, and lets anyone attach NIP-22 comments or NIP-32 labels to a file hash rather than to one listing.

---

## PR description

**NIP-73: add content hash identifiers (sha256, btih, btmh, ipfs)**

Adds identifiers for content-addressed files and torrents so events can reference "these exact bytes" and clients can query everything said about them with `#i`. There is precedent for hash identifiers in NIP-73 already (`bitcoin:tx:<txid, hex, lowercase>`). Values are lowercase so that relay tag matching (exact string comparison) works.

These prefixes are already used in kind 2003 (NIP-35) and kind 7864 listings by Open Model Index pilot nodes, where `#i` lookups on them were tested on strfry and khatru.

## Proposed table rows

| Type | `i` tag | `k` tag |
| --- | --- | --- |
| File SHA-256 | "sha256:`<hex, lowercase>`" | "sha256" |
| BitTorrent v1 info hash | "btih:`<40 hex, lowercase>`" | "btih" |
| BitTorrent v2 info hash | "btmh:`<multihash, hex, lowercase>`" | "btmh" |
| IPFS content | "ipfs:`<CIDv1, base32, lowercase>`" | "ipfs" |

## Proposed example section

```
### Content hashes

- File: `["i", "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"]`: the SHA-256 of the exact file bytes (here the empty file).
- Torrent v1: `["i", "btih:<40 hex>"]`: as in `magnet:?xt=urn:btih:`.
- Torrent v2: `["i", "btmh:1220<64 hex>"]`: as in `magnet:?xt=urn:btmh:` (BEP 9), i.e. the multihash form of the SHA-256 info hash.
- IPFS: `["i", "ipfs:bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"]`: CIDs MUST be written as CIDv1 in base32 so that one piece of content has one string. Note that one file can have several CIDs depending on how it was chunked; the CID identifies a DAG, not the bytes alone.

`ipfs:` without `//` is the identifier. `ipfs://<cid>` remains a URL and falls under the URL type.
```

## Open points to expect in review

- Whether `btih` duplicates NIP-35's `x` tag. Answer: `x` stays the torrent's own hash in kind 2003; `btih:` is for other events that refer to a torrent (comments, labels, lists). NIP-94 currently uses a bare infohash in `i`; a prefixed form avoids ambiguity.
- Whether CIDv0 (`Qm...`) should be accepted. Proposal: no; convert to CIDv1 base32 before publishing.
- Whether other hash algorithms are needed. Proposal: add them later as `<algorithm>:<hex>` only when someone uses them.
