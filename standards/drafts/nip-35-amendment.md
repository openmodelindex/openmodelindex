# Draft: NIP-35 amendment for BitTorrent v2 and file digests

Status: draft only, not submitted. Target: github.com/nostr-protocol/nips, file `35.md` (last changed `f6a79e4`, 2026-12-11). Part A is small and backwards compatible; Part B changes what a valid kind 2003 is and should be offered as a separate PR, or only after dtan's maintainer agrees, because today's dtan shows a broken magnet for a 2003 event without `x`.

Prior discussion to cite: nips PR #1175 (jb55 2024-05-08 "what about v2?", and the per-file sha256 suggestion of 2024-05-14).

---

## PR description (Part A)

**NIP-35: optional v2 infohash and per-file SHA-256**

NIP-35 only describes v1 infohashes. Hybrid torrents (BEP 52) have both a v1 and a v2 infohash, and many indexers want to let clients find "every torrent containing this exact file". This PR adds two optional fields and one clarification. Existing events stay valid and existing clients keep working: they ignore unknown `i` prefixes and extra `file` elements.

1. `["i", "btmh:<hex>"]`: the v2 infohash in the multihash form used by magnet links (`xt=urn:btmh:`), i.e. `1220` followed by 64 lowercase hex characters. Only for hybrid torrents in this PR; `x` stays required.
2. `["file", <path>, <size>, <sha256>]`: optional fourth element, lowercase hex SHA-256 of the file's bytes. Not the BEP 52 pieces root.
3. `x` SHOULD be lowercase hex. (dtan already lower-cases on read; relays compare tag values as exact strings, so mixed case breaks `#x` lookups.)

Clients that support v2 MAY add `xt=urn:btmh:<hex>` next to `xt=urn:btih:<hex>` in the magnet they build (BEP 9 allows both in one magnet for a hybrid torrent).

Implementations: Open Model Index nodes publish and index these tags (pilot). Relays need no change: `i` is a single-letter tag and is indexed; strfry and khatru answered `#i` queries on `btmh:` values in local tests.

## Proposed text (Part A, added to 35.md)

Under `## Tags`:

```
- `x`: V1 BitTorrent Info Hash, as seen in the [magnet link](https://www.bittorrent.org/beps/bep_0053.html) `magnet:?xt=urn:btih:HASH`, as 40 lowercase hex characters
- `file`: A file entry inside the torrent, including the full path ie. `info/example.txt`, then the size in bytes, then optionally the lowercase hex SHA-256 of the file contents
```

Under `## Tag prefixes`:

```
- `btmh`: The v2 info hash of a hybrid torrent in multihash hex form, ie. `["i", "btmh:1220<64 hex>"]`, as seen in the magnet link `magnet:?xt=urn:btmh:HASH` ([BEP 9](https://www.bittorrent.org/beps/bep_0009.html))
```

---

## Part B (separate PR, optional): pure v2 torrents

**NIP-35: allow v2-only torrents**

A kind 2003 event MUST include `x`, or an `["i", "btmh:..."]` tag, or both. Clients that cannot construct a v2 magnet SHOULD NOT display events without `x`.

Known effect on current clients (read 2026-12-11):

| Client | 2003 with `btmh` only |
|---|---|
| dtan | shown, magnet has no `xt` (broken button) until dtan builds `urn:btmh:` from the `i` tag |
| noStrudel / applesauce | hidden (`validateTorrent` / `isValidTorrent` require a 40-hex `x`) |
| Lighthouse | not indexed ("Skipping event without info hash") |

So Part B should land together with a dtan change, roughly:

```ts
// nostr-torrent.ts, fromEvent: remember the v2 hash
case "i": if (t[1].startsWith("btmh:") && /^1220[0-9a-f]{64}$/.test(t[1].slice(5))) v2Hash = t[1].slice(5); ...
// magnetLink: push xt=urn:btmh:<v2Hash> when present; hide the button when neither hash exists
```

Until Part B is merged and implemented, publishers of v2-only torrents should not use kind 2003.

---

## What Open Model Index does meanwhile

- v1 and hybrid packages: kind 2003 with `x`, plus `btmh:` and the four-element `file` tag (already in SCHEMA.md 0.2).
- v2-only, IPFS-only and HTTPS-only packages: the separate listing kind (see [kind-7864-package-listing.md](kind-7864-package-listing.md)).
