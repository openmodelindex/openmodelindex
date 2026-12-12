# Catalog data licensing (findings 2026-12-11)

Status: findings behind catalog/initial and catalog/review (see catalog/README.md) and the importer in node/importers.

## 6529 AI
- Data source used: GitHub repository 6529-Collections/6529-ai at commit 83078487ae701445d746e5cdd9f479d600efa459 (pins/registry/index.json, pins/registry/manifests/*.json, pins/ipfs.tsv). The repository is Apache-2.0 (LICENSE and NOTICE at the repository root). Reuse of these files is permitted under Apache-2.0 with attribution and the NOTICE.
- The 6529.io web page (https://6529.io/ai/models/pinned) is covered by the 6529.io Terms of Service (6529 Collection LLC, last updated 2026-11-06), which grant no data license. The importer therefore reads the repository files, not the web page.
- Registry license classes: 269 entries "permissive", 28 "conditional" (conditions bit field defined in docs/specification-numbers.tsv). 24 manifests carry a named license with no SPDX id.

## OpenFace
- Data source: https://openface.co/api/v1/snapshot/catalog.jsonl (487 lines on 2026-12-11; 425 models, 62 datasets).
- Software (github.com/openface-ai/openface) is MIT. The site says "MIT-licensed ... anyone can mirror it" and calls itself a "public metadata catalog", but the Terms of Use (https://openface.co/terms.html) state no explicit license for the catalog data. robots.txt allows all.
- Treated as unclear: initial-dataset records take license, files and hashes from the upstream publisher via the public Hugging Face API, and take only the BitTorrent infohashes (identifiers, reproducible under OpenFace's published canonical packing spec) from OpenFace. Records relying on OpenFace's compilation alone go to review.
- Witness attestations are Ed25519 signatures over a SHA-256 of Go json.Marshal output (pkg/manifest/manifest.go CanonicalDigest). They are not verified by the importer (no Ed25519 in the Python standard library) and are relayed as labels with result "unknown", never as publisher signatures.

## Hugging Face
- Facts used: file paths, sizes, LFS SHA-256, git blob SHA-1 and declared license at a pinned revision, from the public API without a token. These are factual identifiers; model cards themselves are not copied.

## Recommendation
Ask OpenFace for an explicit license (for example CC0 or ODC-By) on catalog.jsonl before importing its compilation at scale.

## Other sources checked
- Ollama registry manifests (registry.ollama.ai): layer digests are SHA-256 of the files; reuse terms for bulk metadata not checked.
- Academic Torrents: robots.txt allows browse and details pages; terms for bulk metadata reuse not checked.
