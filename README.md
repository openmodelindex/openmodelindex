# Open Model Index (OMI)

**Keeping information available and keeping information discoverable are two different problems.
Open Model Index exists to solve the second.**

Open Model Index is an open-source, decentralized index of AI models with published weights.
Anyone can run a node, share records and help keep models discoverable without relying on a
single platform. It complements distribution and preservation systems rather than replacing them.
[How it works](docs/how-it-works.md) · [FAQ](docs/faq.md).

Nodes exchange signed metadata about models: versions, licenses, files, and where copies can be
downloaded through BitTorrent, IPFS or the web. No node stores model weights.

- Website and documentation: [openmodelindex.org](https://openmodelindex.org/)
- Search the index: [piraitebay.com](https://piraitebay.com/), the deployed flagship public node
- Run a node: [openmodelindex.org/run-a-node.html](https://openmodelindex.org/run-a-node.html)
  (source: [docs/run-a-node.md](docs/run-a-node.md))

## Design principles

- **No central authority.** No master database, privileged signing key, mandatory registry, domain or hosting provider.
- **Independent nodes.** Anyone can run, fork or reimplement a node without permission. Every full node can contribute and exchange records.
- **Reuse before reinventing.** OMI is a profile of existing open standards and a small operator package, not a new replication protocol.
- **Low cost.** A node runs on modest hardware, without paid APIs, GPUs, model storage, blockchain or mandatory accounts.
- **Portable by design.** Data and software can be exported, imported and mirrored independently. Search indexes are derived from portable signed records.
- **Independent editorial decisions.** Each operator chooses what to accept, relay and display. No operator can compel another to change its catalog.
- **Transport neutrality.** BitTorrent and IPFS are first-class distribution sources. No particular transport is required for a model to be discoverable.
- **Verifiable provenance.** File integrity, publisher authenticity, redistribution rights, observed availability and safety are separate claims. Shared weight files do not establish identical packages.
- **Separate indexing from redistribution rights.** Automatic admission checks package metadata regardless of the model's license and records that license as declared. A listing is not permission to use or share the files.
- **Privacy by default.** No required search accounts or analytics. Public events and peer-to-peer downloads have privacy implications.

The index should outlive its original developers, domains and organization. This is a design goal,
not a guarantee: discovery depends on surviving nodes and reachable peers, and downloads depend on
surviving copies.

## Architecture

1. Discovery: local search and an independently branded interface.
2. Replication: Nostr NIP-01 signed events and NIP-77 reconciliation.
3. Distribution: independent archives, BitTorrent swarms, IPFS providers and optional direct sources.

The reference node uses the existing strfry relay with embedded LMDB, NIP-35 torrent listings,
NIP-32 labels, and small OMI-specific validation and operator tools. The protocol requires neither
strfry nor a specific programming language, and a second compatible implementation is welcome.

## Status

The protocol and record format are draft 0.2. The reference node software (release v0.2.7) is
public and tested in CI on Linux amd64 and arm64 ([node/TESTING.md](node/TESTING.md)).
piraitebay.com is the deployed flagship public node and default bootstrap peer (`wss://piraitebay.com`). Additional independently operated production replicas are encouraged. Still open: registration of the provisional listing kind
7864, a decision on the [listing policy](docs/listing-policy.md) (a proposal), testing records
flowing back from a separately administered host (copying the index from piraitebay.com to a
separate host is tested in CI), and a real Raspberry Pi test. See [ROADMAP.md](ROADMAP.md).

## Repository

- [node/](node/): the node software. [deploy/](deploy/): Docker Compose and server deployment.
- [docs/](docs/): the website's source, including guides and the [guide for AI agents](docs/agent.md).
- [PROTOCOL.md](PROTOCOL.md), [SCHEMA.md](SCHEMA.md), [OPERATOR-PROFILE.md](OPERATOR-PROFILE.md): specifications.
- [standards/](standards/): interoperability status and draft upstream proposals. [research/](research/): assessments and experiments.
- [LICENSE](LICENSE): MIT for OMI's own code; upstream software keeps its own licenses.

Contributions and independent implementations are welcome. Keep changes small, documented and testable.
