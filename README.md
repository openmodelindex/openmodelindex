# Open Model Index (OMI)

**Open models need open distribution.**

Open Model Index is a decentralized index of open-weight AI models that may be freely
redistributed. Anyone can run a node, share records and help keep models discoverable without
relying on a single platform. [Why open weights matter](https://openmodelindex.org/why-open-weights.html).

Nodes exchange signed metadata about models: versions, licenses, files, and where copies can be
downloaded through BitTorrent, IPFS or the web. No node stores model weights.

- Website and documentation: [openmodelindex.org](https://openmodelindex.org/)
- Search the index: [piraitebay.com](https://piraitebay.com/), the first public node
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
- **Respect redistribution rights.** The public index is intended for models with permission for redistribution. Open weights alone do not establish that permission.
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

The protocol and record format are draft 0.2. The reference node software (release v0.2.6) is
public and tested in CI on Linux amd64 and arm64 ([node/TESTING.md](node/TESTING.md)).
piraitebay.com is the first public node. Still open: registration of the provisional listing kind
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
