# Open Model Index: founding brief and implementation priorities

Reconciled 2026-12-12, with the public-metadata source policy updated 2026-12-19. This is a product-level continuity document for maintainers and coding agents, not a protocol specification or a claim that all requirements have been met. Follow the protocol/schema for technical details. Update this brief when the owner changes direction; do not treat experimental implementation choices as new product requirements.

## Purpose

Open weights matter because people should be able to possess, study and run models independently of a provider, subject to applicable terms. Keeping information available and keeping it discoverable are different problems; OMI addresses discovery. OMI is a search index of existing distribution sources, not a model host, torrent tracker, pinning service, or centralized model registry. Since v0.2.6, automated admission checks package metadata without requiring a permissive weights license; declared licenses and redistribution rights remain separate. The index should survive the loss of its founding node, domain, organization or developers, provided independently maintained copies and reachable peers remain. Independent production replicas have not yet been verified.

- Every independent full node can replicate records, contribute records according to its own admission policy, and serve its own search interface. No privileged central authority, compulsory account, proprietary API, blockchain, token or mandatory host.
- Reuse existing open software and standards; keep cost and operational burden small. Transport-neutral: magnet links, IPFS CIDs, and suitable direct links. No model weights or GPU needed by an index node.
- Signed metadata, package identity, claimed publisher, actual distribution source, redistribution rights, observed availability and safety are distinct concepts. Preserve provenance and allow independent editorial policies. No network-wide erase operation; local operators remain responsible for their own nodes.
- Use "open-weight models", not "open source" as a synonym. Open weights alone do not establish redistribution permission.

## Source inventory (do not lose these)

| Source | Location | Role and current status |
|---|---|---|
| Pirate Face | https://pirateface.co/ | Original discovery lead; separate from OpenFace. Enabled by default under the owner's 2026-12-19 public-metadata policy; the public API is checked against pinned Hugging Face files. See catalog/ADMISSION.md and issue #3. |
| Ryan Lee X post | https://x.com/ryanleeminimax/status/2131217573538922671 | Eleven supplied magnet hashes, none in the original 27 records. Exact hashes and model names preserved in issue #3. Verify against authorized public metadata and upstream license evidence before publication. |
| OpenFace | https://openface.co/ ; https://x.com/openface_ai/status/2131105029839003772 ; https://github.com/openface-ai/openface | Torrent catalog; 15 original seed records. Source terms resolved on 2026-12-13 for bounded identifier import with upstream checks; one of the default sources when import is enabled. See catalog/LICENSING.md and issue #1. |
| 6529 AI | https://6529.io/ai/models/pinned ; https://github.com/6529-Collections/6529-ai | IPFS pins; 12 seed records. Use permitted registry metadata and preserve attribution/NOTICE. 6529 is the archive, not the publisher. |
| Hugging Face | https://huggingface.co/ | Upstream revision, license and file-manifest evidence; also a default discovery source for direct single-file GGUF/Basalt downloads, using a bounded recent feed and explicit repositories. |
| NostrFace | https://nostrface.co/ | Read-only signed catalog connector, enabled by default with signature and upstream file checks. An explicit operator hold can pause publication. See catalog/ADMISSION.md. |
| Bit Face | https://bitface.co/ | Added 2026-12-18: torrent source, 82 models observed through its public paginated API. Revision-pinned file manifests and separate v1/v2 magnets available. Paginated connector implemented and enabled by default, with pinned upstream checks. See catalog/SOURCE-LEADS.md. |
| Aesoteric X post | https://x.com/AesotericLabs/status/2134008267651293661 | Added 2026-12-18: exact DeepSeek 1214 Basalt magnet matched to Pirate Face public search and upstream Hugging Face revision. Appended to the existing connector's leads; all five files checked against the pinned upstream manifest, unsigned listing prepared. See catalog/SOURCE-LEADS.md. |
| Atomic Chat model post | https://x.com/atomic_chat_hq/status/2134064194043736527 | Direct HF lead: AtomicChat/Muse-Glimmer-1.5-30B-Uncensored-GGUF, pinned and covered by the new Hub importer. |
| Swarm Finder | https://x.com/_QCAI/status/2133888633434521784 ; https://swarm.qcai.uk/ ; https://github.com/chloecaffeinexo/swarm-finder | Source inventory and publisher-magnet discovery reference; inspected as text, not executed. See catalog/SOURCE-LEADS.md. |

The 27 records in catalog/initial are a historical pilot dataset, not a coverage goal. Discover new eligible records from public sources, not just the original selection. Owner policy updated 2026-12-19: index public factual metadata by default. Do not hold public facts merely because a robots file or missing metadata reuse license raised a speculative concern. Retain factual validation, provenance, budgets, actual access barriers and operator controls. Preserve source links and explicit reasons for every rejected/review item. Ollama and Academic Torrents were investigated as possible further sources, not approved integrations.

The philosophical readings currently in docs/why-open-weights.md are Coin Center, Lawfare and the Oversight Board. Maintain the distinction between arguments for free expression and unsettled legal questions.

## Public experience

- openmodelindex.org: neutral, clean project homepage, rationale, documentation and simple participation guide. Link to pirAItebay as the first example node, not the authority. Keep prose short and avoid repeated instructions.
- piraitebay.com: striking black background, white typography and approved Old English/futuristic AI wordmark. Search first. Visible clickable link back to OMI. Other nodes retain independent branding.
- Search for models, not individual archive records: one result per grounded model identity, grouped download variants with explicit revisions, formats, quantizations, sizes and licenses. Source attribution separate from the model title. Do not merge distinct packages into a claim of byte equivalence. Keep original signed records accessible. Clickable Torrent/IPFS/HTTPS options in results or a clear variant chooser, with download links near the top of details and relevant warnings before downloads. See issue #2.
- Participation priority: run an independent node, then optionally support a particular operator. Surface simple provider deployment, agent-assisted setup (https://openmodelindex.org/agent.md), and manual setup. No requirement to install Docker on the owner's personal computer. Do not claim one-click flows are fully tested when they are not.
- Donations on pirAItebay: operator-configured BTC and ETH addresses with correct networks, copyable addresses and QR codes. Already configured by owner; do not change them or propagate them to other nodes. No central OMI donation account.

## Deployment decisions

One existing paid Hostinger VPS for pirAItebay, Cloudflare for the static OMI website, GitHub for source and digest-pinned releases. Avoid additional paid infrastructure unless approved. Initial pirAItebay admission restricted to its existing operator signing key. Preserve its data volume, key, policy, donations and domain on upgrades; never disclose the secret key. Owner has backed up the key. No automatic software upgrades were authorized. Blockchain is not a dependency; optional snapshot timestamps were discussed, not a prerequisite.

## Outstanding work and acceptance checks

1. Issue #1: opt-in scheduled ingestion. Review-only dry run before auto-publication; per-source permission, deduplication, source/license and provenance checks, local review queue, publication of applicable claims/warnings, rate limits and bounded storage, retry-safe operation. No model downloads. Preserve policy and signing identity.
2. Issue #2: model-centric grouping and clickable download UI. Existing top-of-listing link placement and readable labels are committed; verify actual deployed behavior. Include mobile/desktop tests and preserve independent brand settings.
3. Issue #3: Pirate Face importer and exact audit of all 11 original magnets; report accepted, already indexed and withheld with reasons. Do not drop original leads when adding new feeds.
4. Reconcile the seed claims: catalog/initial/claims.jsonl contains 45 label specifications. The recorded initial VPS publication and snapshot had only 27 events; verify current live label counts and publish applicable missing labels through the operator's normal validated workflow. Do not invent verification claims.
5. Independent replication: public read endpoint and all 27 records returned through WSS during initial deployment; snapshot download and key backup verified with the owner. Copying the whole index from pirAItebay to a separate host and restoring it offline is tested in CI (public relay replication workflow); sync back from a separately administered internet host remains unverified. Test new independent nodes, bidirectional contribution, loss of the initial node, and recovery from a surviving peer/snapshot. The initial node had no configured peers and only accepted its operator; do not equate this with a functioning decentralized network. Work out optional peer discovery and a safe admission/contribution path without silently opening public writes or requiring pirAItebay as a bootstrap authority.
6. Public policy and protocol: listing policy still proposed; local moderation/contact, public submissions and admission policy decisions outstanding. Provisional kind 7864 registration, upstream spec coordination, independent implementation interoperability and real Raspberry Pi testing remain open. Consult ROADMAP.md and standards/.
7. Release/deployment: keep release tags immutable, run tests, provide exact safe upgrade commands, and verify actual live versions and rendered pages. A GitHub commit or published image does not automatically update the VPS. Release v0.2.7 is published with verified checksums and amd64/arm64 images. On 2026-12-13 the owner upgraded the existing /opt/omi Compose project and confirmed `omi 0.2.7`; public checks confirmed the updated search/download interface and all 507 model groups retained. Scheduled ingestion after the upgrade has not yet been independently observed.

## Working rule

Before implementing a new feature or declaring a milestone complete, check this brief, open issues and current deployed state. Record new user decisions and source URLs. Distinguish prototype, committed, tested, released, deployed and independently verified. Prefer a small finished user-facing workflow over adding more technical documentation. Do not replace the owner's requirements with assumptions from handoff notes.
