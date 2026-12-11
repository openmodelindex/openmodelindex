# Open Model Index (OMI)

**Open models need open distribution.**

Open Model Index is an open protocol and reference implementation for discovering publicly redistributable AI models distributed through BitTorrent. It is an index, not a model host.

An OMI node maintains a local searchable catalog of signed model records and exchanges those records with other independent nodes. Users can browse or search any node and download files using an ordinary torrent client. Operators need not store the model files, and model publishers need not use any particular platform.

## Design principles

- **No central authority.** No master database, privileged signing key, mandatory registry, domain, or hosting provider.
- **Independent nodes.** Anyone can run, fork, or reimplement a node without asking permission; every full node can read, publish and exchange records.
- **Reuse before reinventing.** Adopt established open formats, protocols and libraries rather than creating alternatives without a demonstrated need.
- **Low cost.** A node should be practical on modest hardware, with no paid API, GPU, model storage, blockchain or account system required.
- **Portable by design.** Data and software must be independently exportable, importable and mirrorable. Search indexes are derived from portable records.
- **Independent editorial decisions.** Nodes choose what they accept, relay and display. No operator can compel another operator to change its catalog.
- **Verifiable provenance.** Distinguish the integrity of a download from the authenticity of its claimed origin, its license, its availability and its safety.
- **Respect redistribution rights.** The reference public index is intended for models with permission for redistribution. Open weights alone do not establish that permission.
- **Privacy by default.** No required search accounts or analytics. BitTorrent is not anonymous; public records and network traffic have privacy implications.

## Architecture

1. **Discovery:** a local database and searchable interface.
2. **Replication:** immutable signed metadata events exchanged by independent peers.
3. **Distribution:** existing BitTorrent swarms, separate from the index.

Our initial technical proposal builds on Nostr's event format and set reconciliation, and standard BitTorrent magnet URIs. There is no requirement to use a social Nostr client, public relay service, cryptocurrency or payment system.

The index should be able to outlive the original developers, domains and organization. This is a design goal, not a guarantee: discovery depends on surviving nodes and reachable peers, and downloads depend on surviving copies of the files.

## Project status

Early design draft, December 2026. No production protocol, deployed service or implementation yet. Technical choices are proposals until interoperability tests pass.

- [PROTOCOL.md](PROTOCOL.md) — replication and recovery
- [SCHEMA.md](SCHEMA.md) — portable model records and trust
- [ROADMAP.md](ROADMAP.md) — implementation sequence and acceptance tests
- [LICENSE](LICENSE) — MIT

Project documentation: [openmodelindex.org](https://openmodelindex.org) (planned).
An independently branded public node, [piraitebay.com](https://piraitebay.com), is planned. Neither domain is a protocol dependency or privileged authority.

Contributions and independent implementations are welcome. Keep changes small, documented and testable. The protocol belongs to no particular node implementation.
