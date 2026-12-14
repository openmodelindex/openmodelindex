# Documentation

## Start here

- [How it works](how-it-works.md): storage versus discovery, architecture diagrams and design tradeoffs.
- [FAQ](faq.md): plain-language answers about availability, licensing, safety and participation.
- [Why open weights matter](why-open-weights.md): the motivation.

## Operator guides

- [Run a node](run-a-node.md): with a hosting provider, your AI agent, or by hand with Docker.
- [Deployment guide for AI agents](agent.md): the exact procedure an agent follows (plain Markdown).
- [Quickstart](../QUICKSTART.md): two nodes on your own computer, without Docker.
- [Operator guide](operator-guide.md): full install without Docker, configuration, sync, backups.
- [Server deployment with systemd](../DEPLOYMENT.md): hardened install on public servers.
- [Troubleshooting](troubleshooting.md): symptoms, causes and fixes.
- [Joining a network](joining-a-network.md) and [Starting an independent network](starting-an-independent-network.md).
- [Privacy and security](privacy-and-security.md): what a node stores, logs and exposes.
- [Search page settings](../node/web/README.md): branding and options of the search page.

## Records and admission

- [Automatic import admission rules](../catalog/ADMISSION.md): implemented metadata checks, retries and source-permission limits.
- [Submitting records](submitting-records.md): listings, labels, corrections and withdrawals.
- [Record format](metadata-format.md): every field, with examples.
- [Example templates](examples/): ready to copy.
- [Listing policy](listing-policy.md): a broader editorial proposal, not adopted and not the automatic import rules.

Indexing does not establish permission to redistribute. Automatic import can list models
with restrictive or unknown licenses when the metadata meets its checks.

## Specifications

- [Protocol](../PROTOCOL.md): interoperability, replication and recovery.
- [Schema](../SCHEMA.md): the record format (authoritative).
- [Operator profile](../OPERATOR-PROFILE.md): required node behavior.
- [Roadmap](../ROADMAP.md): implemented capabilities, release gates and remaining verification.

## For maintainers

- [Testing](../node/TESTING.md): test suites, CI and platform notes.
- [Release notes](releases/): changes and upgrade steps per release, from 0.2.7 on.
- [Publishing this website](cloudflare-pages.md). The site is built from these Markdown files and `docs/style.css` by `python3 docs/build-site.py`.
