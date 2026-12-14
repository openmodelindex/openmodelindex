# Open Model Index

**Keeping information available and keeping information discoverable are two different
problems. Open Model Index exists to solve the second.**

A model's files can still exist on many computers after the website that helped people find
them disappears. Keeping those copies is not the same as keeping a useful way to find them.

Open Model Index (OMI) is an open-source, decentralized index of AI models with published
weights: the files needed to run them. It records what a model is, which version it is, its
declared license and where copies can be downloaded. Anyone can operate a node, a computer
that keeps its own searchable copy of these records and exchanges them with other nodes.

## A shared index, not another storage system

BitTorrent, IPFS, Filecoin and on-chain storage address distribution or preservation in
different ways. OMI complements that work by making copies discoverable across sources,
without requiring one particular storage system.

OMI nodes exchange small, signed records, not model files. You download files from the
external sources a record points to. The current software supports BitTorrent, IPFS and
HTTPS download locations; it has no dedicated Filecoin or on-chain storage integration.

Once independent nodes hold copies of the records, losing one index need not mean losing
the way to find those models. This depends on people actually running and maintaining
independent copies. OMI cannot keep a download alive if nobody keeps the files.

[How it works, with diagrams](how-it-works.md) · [Frequently asked questions](faq.md)

## Find a model

[Search pirAItebay](https://piraitebay.com/), OMI's flagship public node, already deployed
with a populated, searchable catalog. It is one interface
to the index, not an official or authoritative catalog. Its
[download guide](https://piraitebay.com/help/download) explains the available download methods.

A listing is not a safety check or permission to redistribute. Automatic import checks
package metadata and records the publisher's declared license, including restrictive or
unknown licenses. You still need to check the terms and the files yourself.

## Help keep discovery independent

[Run a node](run-a-node.md) to keep an independent index and offer your own search page.
Nodes can synchronize records automatically; optional catalog import can find and list new
packages without routine manual curation.

You can also [keep a snapshot, improve the documentation or contribute code](run-a-node.md#other-ways-to-help).
No token, wallet, blockchain, GPU or model storage is required.

## Current status

The reference node release is v0.2.7; the protocol and record format remain draft 0.2.
pirAItebay is deployed in production and serves as the default bootstrap peer
(`wss://piraitebay.com`). Replication from it has been tested in CI. Additional independently
operated production nodes have not yet been verified; running one helps build redundancy.
Contribution back from a separately administered host remains unverified.

NostrFace and Pirate Face are not active publishing sources. Their catalog permission or
access restrictions remain unresolved. The listing kind 7864 is provisional, and the broader
[listing policy](listing-policy.md) is still a proposal.
[Documentation](README.md) · [Roadmap and remaining tests](../ROADMAP.md)
