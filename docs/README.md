# Open Model Index documentation

Open Model Index (OMI) is a shared, searchable list of AI models that may be freely
redistributed, with information about where copies can be downloaded. It is a list, not a
download site. Status: private pilot, schema draft 0.2.

## Start here

- [What is OMI?](what-is-omi.md) A plain-language explanation for non-specialists.
- [Run a node](run-a-node.md) Your own node with Docker in two commands.
- [Quickstart](../QUICKSTART.md) Without Docker: two nodes on your own computer in about five minutes.

## Running a node

- [Operator guide](operator-guide.md) Install, configure, sync, publish, back up, upgrade.
- [Troubleshooting](troubleshooting.md) Symptoms, causes and fixes.
- [Joining a network](joining-a-network.md) Connect your node to existing nodes.
- [Starting an independent network](starting-an-independent-network.md) Set up a group of nodes from scratch.
- [Privacy and security](privacy-and-security.md) What a node stores, logs and exposes; keys; threat model.
- [Hostinger VPS walkthrough](hostinger.md) The first public node, step by step.
- [Publishing this site](cloudflare-pages.md) Cloudflare Pages (or any static host) from GitHub.
- Server deployment with TLS: [../DEPLOYMENT.md](../DEPLOYMENT.md) (when present).
- Testing: [../node/TESTING.md](../node/TESTING.md) Linux and macOS install, test suites, CI and Raspberry Pi notes.
- Web search page: [../node/web/README.md](../node/web/README.md) `omi-web` configuration, branding and demo.

## Writing records

- [Submitting records](submitting-records.md) Listings, labels, corrections and withdrawals, step by step.
- [Record format](metadata-format.md) Every field, with examples that validate.
- [Example templates](examples/) Ready-to-copy templates.

## Policy

- [Listing policy (proposal)](listing-policy.md) Draft public listing and redistribution policy. Not adopted.

## Specifications

- [../PROTOCOL.md](../PROTOCOL.md) Interoperability, replication and recovery.
- [../SCHEMA.md](../SCHEMA.md) Record format (authoritative).
- [../OPERATOR-PROFILE.md](../OPERATOR-PROFILE.md) Required node behavior.
- [../ROADMAP.md](../ROADMAP.md) Phases and release gates.
- [../node/PILOT-NOTES.md](../node/PILOT-NOTES.md) Specification issues found while building the node.

## About these documents

- [Review findings](review-findings.md) Hidden assumptions and confusing steps found while writing these docs.
- The static website in [site/](site/) is generated from these files by
  [build-site.py](build-site.py) (`python3 docs/build-site.py`). It is plain HTML and CSS,
  works offline and from any web host, and is not needed to run a node.
