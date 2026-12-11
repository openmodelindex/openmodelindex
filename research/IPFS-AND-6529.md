# IPFS distribution and 6529 AI — 2026-12-11

Source: https://6529.io/ai/models/pinned (accessed 2026-12-11; page identifies source commit 9f785a1 in 6529-Collections/6529-ai). This is a design proposal, not a change to the current schema or verified integration.

## Observations

The page reports 297 registry entries, 232 model folders, 2,546 files and 11.02 TB on the origin. Its permissively licensed bulk pin list covers 269 entries, 472 CIDs and 5.88 TB. Conditional licenses are handled separately. Each model folder has a CID and an associated manifest CID; manifests are described as containing per-file CIDs, SHA-256 hashes, sizes and roles. Some entries are converted derivatives (e.g. GGUF), not byte-identical to the original publisher files. The registry index is on IPFS and referenced by deployment configuration, but its root CID is not provided by this page. We have not fetched or validated the registry or manifests or tested availability.

## Proposal: transport-neutral discovery

OMI should consider supporting IPFS alongside BitTorrent without requiring node operators to run IPFS, download weights, or pin any model content. Treat a model artifact (specific release/format/quantization/file set) separately from a distribution locator. A complete byte-level manifest and evidence of matching files can associate independently submitted magnet links, IPFS CIDs or optional direct download URLs with an artifact. Never assume equal model names, equal upstream revisions, or comparable CID/torrent identifiers establish byte equivalence. A CID identifies content-addressed IPFS data, not automatically a raw-file SHA-256 digest; CID integrity alone proves neither publisher provenance nor license nor ongoing availability.

Preserve NIP-35 interoperability for torrents where appropriate; assess a generic signed artifact/locator profile or linked records for non-torrent sources. Consider standard magnet URIs and ipfs:// URIs; use existing libraries to validate identifiers. Do not invent cross-transport hashes without a demonstrated need. Keep gateways optional; no required gateway or pinning service. Node-level policy applies to all locators and license evidence. Do not automatically retrieve untrusted URLs or weights.

## Next research steps

- Inspect the public 6529 AI repository/deploy configuration and registry/manifest formats at a pinned revision; establish whether programmatic import is feasible and permitted.
- Compare the manifest format to OpenFace and other existing metadata standards; reuse shared vocabulary wherever practical.
- Prototype a metadata-only import for one permissively redistributable artifact. Verify provenance, upstream revision, exact files and license independently; record archive claims separately from verification.
- Compare minimal data model options for multiple transport locators and independent signed assertions; test NIP-35 compatibility and whether IPFS-only listings need separate event kinds.
- Evaluate optional IPFS distribution of signed OMI NDJSON snapshots as another recovery channel, without treating a CID as a mutable synchronization protocol.

IPFS documentation: https://docs.ipfs.tech/concepts/lifecycle/ and https://docs.ipfs.tech/how-to/address-ipfs-on-web/. Pinning and seeding both require surviving providers; storing an identifier does not preserve the referenced bytes. No runtime tests performed.
