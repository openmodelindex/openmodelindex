# Frequently asked questions

OMI helps people find model files. It does not store those files or guarantee their
availability. Start with [How it works](how-it-works.md) for the architecture and diagrams.

## What is the difference between decentralized storage and decentralized indexing?

Storage keeps copies of files. An index helps people find those copies. Files can be spread
across many computers while everyone still depends on one search website. OMI lets
independent operators keep and share the index too.

## Why not just use IPFS or Filecoin?

They address storing or retrieving information, not the same problem as maintaining an
independent, searchable model catalog. You still need to know what to look for and where.
OMI complements them. It supports IPFS download locations today, but has no dedicated
Filecoin integration. Neither storage nor indexing alone guarantees permanent availability.

## Why doesn't OMI host model files?

Model files can be enormous. Keeping only small records makes a node far cheaper and
easier to operate, so more people can keep independent indexes. The tradeoff is that
someone else must store and serve the actual files.

## Is OMI a replacement for Hugging Face?

No. Hugging Face hosts files and offers publishing, collaboration and other services.
OMI focuses on independent discovery across distribution sources. Its importer also uses
public upstream metadata, including Hugging Face, to check package details.

## Is pirAItebay the official index?

No. [pirAItebay](https://piraitebay.com/) is OMI's deployed flagship public node, with an
existing searchable catalog, not an authoritative index. OMI is the software and record format; a node is one operator's searchable copy.
The default setup starts from pirAItebay, but operators can choose other peers.

## What happens if pirAItebay or openmodelindex.org disappears?

Existing independent replicas can keep serving the records they hold. A new node can use
another reachable peer or a saved snapshot. This website is documentation, not required
infrastructure. But if no independent copies survive, discovery can be lost. Additional independently operated production replicas have not yet been verified.
New nodes can already replicate the flagship's catalog; doing so helps prevent that loss.

## Can someone remove a model from the network?

An operator can remove a listing from their own node. An author can publish a withdrawal.
Neither action forces other operators to erase their copies. There is no network-wide
delete button. This concerns index records, not control over files held elsewhere.

## Does OMI guarantee that indexed models remain downloadable?

No. A record can survive after every download source goes offline. Downloading requires
someone to keep hosting, seeding or otherwise serving the files. Availability observations,
where present, describe a check at a particular time, not a promise.

## Does OMI verify that models are safe?

No. OMI does not scan or run model files. Import checks upstream metadata, not the weight
bytes or the contents served by torrent and IPFS sources. A valid signature or matching
file hash is not a safety verdict. Records can carry signed warnings, but those are claims
by their authors. Treat unfamiliar files and any code they require with care.

## Does indexing a model mean its license permits redistribution?

No. Since v0.2.6, automatic import checks package metadata regardless of whether the model
license is permissive, restrictive or unknown. It records the declared license, not a
legal clearance. You must check the actual terms before using or sharing files.

## Who decides what gets indexed?

Each node operator decides which authors and records to accept and what to display.
Optional catalog import applies [published admission checks](../catalog/ADMISSION.md)
automatically. Those checks do not bind every other node. Different nodes can show
different catalogs, and the broader [listing policy](listing-policy.md) is still a proposal.

## Why Nostr?

It provides an existing open format for signed messages that can be checked and copied
without trusting the server carrying them. OMI reuses that work for portable records and
replication. A signature proves control of a key, not that a claim is true. No Nostr social
account or public relay service is required.

## Does OMI require cryptocurrency?

No. There is no token, wallet, blockchain or cryptocurrency payment requirement.
Publishing records uses a signing key, which is not a wallet. Some operators may accept
optional donations to pay their own costs.

## How much does running a node cost?

There is no OMI software fee. A small Linux server is enough: the Docker guide starts
at 1 GB of memory, with 2 GB more comfortable, and about 10 GB of disk. A VPS often costs
a few to tens of dollars a month, plus any domain and backup costs. Prices, catalog size
and traffic vary. No GPU or model-file storage is needed. See [Run a node](run-a-node.md).

## How can I contribute?

[Run an independent node](run-a-node.md), keep and share an index snapshot, improve
documentation, report bugs or contribute code through the
[source repository](https://github.com/openmodelindex/openmodelindex).
You can also [publish accurate records and labels](submitting-records.md).
Routine catalog import can be automated; running a node need not mean curating models
one by one.

## How can I support OMI?

The best way to support OMI is to [run your own node](run-a-node.md). If you'd rather help cover the costs of its flagship node, visit the [pirAItebay support page](https://piraitebay.com/support). OMI has no central donation address. Only use the donation addresses listed on the node's support page.
