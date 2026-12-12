# Open Model Index (OMI)

**Open models need open distribution.**

Open Model Index is an open interoperability profile and reference node package for discovering publicly redistributable AI models. It is an index, not a model host.

Independent nodes maintain searchable catalogs of signed model metadata and exchange records with peers. Users can discover downloads through BitTorrent, IPFS and other supported distribution mechanisms. No node needs to store model weights, operate a torrent or IPFS client, or depend on any particular model publisher or archive.

## Design principles

- **No central authority.** No master database, privileged signing key, mandatory registry, domain or hosting provider.
- **Independent nodes.** Anyone can run, fork or reimplement a node without permission. Every full node can contribute and exchange records.
- **Reuse before reinventing.** OMI is a profile of existing open standards and a small operator package, not a new replication protocol. Write original code only where existing tools do not meet requirements.
- **Low cost.** A node should be practical on modest hardware, without paid APIs, GPUs, model storage, blockchain or mandatory accounts.
- **Portable by design.** Data and software must be independently exportable, importable and mirrorable. Search indexes are derived from portable signed records.
- **Independent editorial decisions.** Each operator chooses what to accept, relay and display. No operator can compel another to change its catalog.
- **Transport neutrality.** BitTorrent and IPFS are first-class distribution sources. No particular transport is required for a model to be discoverable.
- **Verifiable provenance.** Separate file integrity, publisher authenticity, redistribution rights, observed availability and safety. Shared weight files do not establish identical packages.
- **Respect redistribution rights.** The reference public index is intended for models with permission for redistribution. Open weights alone do not establish that permission.
- **Privacy by default.** No required search accounts or analytics. Public events and peer-to-peer downloads have privacy implications.

## Architecture

1. Discovery: local search and an independently branded interface.
2. Replication: Nostr NIP-01 signed events and NIP-77 reconciliation.
3. Distribution: independent archives, BitTorrent swarms, IPFS providers and optional direct sources.

The pilot uses existing strfry relay software with embedded LMDB, NIP-35 torrent listings, NIP-32 labels, and small OMI-specific validation and operator tools. A second compatible implementation is encouraged, not mandated. The protocol requires neither strfry nor a specific programming language.

The index should outlive the original developers, domains and organization. This is a design goal, not a guarantee: discovery depends on surviving nodes and reachable peers; downloads depend on surviving copies.

## Status

December 2026: **implementation pilot, draft 0.2**. A reference node package exists and has been
tested, but no public node is deployed yet and no production service is announced.

What exists and is tested (see [node/TESTING.md](node/TESTING.md) and [MORNING-HANDOFF.md](MORNING-HANDOFF.md)):

- An installable node (`node/`): pinned strfry relay, OMI 0.2 validation and local policy, scheduled
  two-way sync with verification, snapshots with verified offline restore, and the `omi` command.
- A read-only search interface (`omi serve`) built on a rebuildable local index.
- Automated tests on macOS and in GitHub Actions on Linux amd64 and arm64: unit and security tests,
  the conformance suite, 10,000 and 100,000 record scale tests, systemd services and an
  end-to-end integration test (clean install, replication, loss of the original node, recovery).
- Importers for OpenFace and 6529 AI metadata and a small initial catalog of permissively licensed models.
- A deployment kit for three independently operated nodes ([DEPLOYMENT.md](DEPLOYMENT.md)).

Not yet done: deployment on separately administered internet hosts, registration of the provisional
listing kind 7864 before public interoperability, a real Raspberry Pi test, and a decision on public
listing policy.

### Get started

**Support the Network by running a node.** The easiest way is to give your AI agent this prompt:

```text
Set up an Open Model Index node for me by following https://openmodelindex.org/agent.md exactly. Ask me before spending money, changing anything already running on a server, opening network ports or changing DNS. When it is running, show me how you verified it.
```

Or run it yourself on any machine with Docker:

```sh
curl -fsSLO https://raw.githubusercontent.com/openmodelindex/openmodelindex/main/deploy/compose/docker-compose.yml
docker compose up -d
```

Details, HTTPS and settings: [docs/run-a-node.md](docs/run-a-node.md).
On a Hostinger VPS: [![Deploy on Hostinger](https://assets.hostinger.com/vps/deploy.svg)](https://www.hostinger.com/docker-hosting?compose_url=https://raw.githubusercontent.com/openmodelindex/openmodelindex/main/deploy/compose/docker-compose.yml) ([walkthrough](docs/hostinger.md)).

- [QUICKSTART.md](QUICKSTART.md): without Docker, two local nodes in a few minutes
- [docs/](docs/): plain-language overview, operator guide, record format, privacy and security
- [DEPLOYMENT.md](DEPLOYMENT.md): running public nodes
- [standards/](standards/): interoperability status and draft upstream proposals

### Specifications

- [PROTOCOL.md](PROTOCOL.md): interoperability, replication and recovery
- [SCHEMA.md](SCHEMA.md): pilot event and metadata profile
- [OPERATOR-PROFILE.md](OPERATOR-PROFILE.md): mandatory relay behavior and safety requirements
- [ROADMAP.md](ROADMAP.md): implementation phases and release gates
- [Research](research/): assessments, reproducible experiments and limitations
- [LICENSE](LICENSE): MIT for OMI's own code; upstream software retains its own licenses

Documentation: [openmodelindex.org](https://openmodelindex.org), including [Support the Network](https://openmodelindex.org/support.html).
Independent public node: [piraitebay.com](https://piraitebay.com).
Neither is a required protocol dependency or privileged authority.

Contributions and independent implementations are welcome. Keep changes small, documented and testable.
