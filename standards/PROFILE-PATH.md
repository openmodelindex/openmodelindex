# Smallest path to a stable OMI profile

Ordered steps. Evidence and sources are in [STATUS.md](STATUS.md). Nothing here needs new infrastructure.

1. **Apply the clarifications** in [proposed-schema-changes.md](proposed-schema-changes.md) (lead decision; no wire or validator change).
2. **Make snapshots reproducible**: sort export by (created_at, id) and write gzip with mtime 0 in `omi export` (owner of node/lib/omi_cli.py).
3. **Keep the kinds as they are**: 2003 for v1 and hybrid, 7864 for everything without a v1 infohash, 1985 for labels. Do not make `x` optional in 2003.
4. **Freeze the 0.2 tag grammar** for the pilot and publish the signed fixtures as the reference set (already in node/fixtures).
5. **Register kind 7864** with a registry-of-kinds PR once the node and the search UI implement it ([drafts/kind-7864-package-listing.md](drafts/kind-7864-package-listing.md)). Until then, never publish 7864 to relays OMI does not run. This is the only step that blocks publishing to unrelated public relays.
6. **Propose the prefixes to NIP-73** ([drafts/nip-73-content-hashes.md](drafts/nip-73-content-hashes.md)) and **the btmh/file-digest amendment to NIP-35** ([drafts/nip-35-amendment.md](drafts/nip-35-amendment.md), Part A only). Accept or adapt to review outcomes before calling the grammar stable.
7. **Report the khatru truncation upstream** ([drafts/khatru-negentropy-truncation-issue.md](drafts/khatru-negentropy-truncation-issue.md)); any khatru-based node ships the OnRequest guard and passes the truncation test before it is listed as compatible.
8. **Legal review items** before public launch: NIP-62 erasure requests, snapshot licence statement.
9. **Optional later**: NIP-66 peer suggestions ([drafts/omi-peer-discovery-nip66.md](drafts/omi-peer-discovery-nip66.md)), snapshot announcements as 2003 listings ([drafts/snapshot-distribution.md](drafts/snapshot-distribution.md)), NIP-35 Part B (pure v2) together with a dtan change.

Steps 1 to 4 can be done now inside the project. Steps 5 to 7 need upstream contact and the owner's approval to post.
