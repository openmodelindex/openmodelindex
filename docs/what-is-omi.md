# What is Open Model Index?

This page explains Open Model Index (OMI) without assuming you know anything about
Nostr, BitTorrent, IPFS or AI model distribution.

## The short version

Open Model Index is a shared, searchable list of open-weight AI models that may be freely
redistributed, together with information about where copies can be downloaded.

It is a list, not a download site. An OMI node stores small text records ("this model,
this version, this license, these files, available from this torrent or this IPFS
address"). It never stores or sends the model files themselves.

Anyone can run a node. Nodes copy records from each other, so the list does not depend on
any single node, website, company or person. It survives as long as some nodes and copies
of it do.

## Open-weight and open-source models

An **open-weight** model is one whose trained weights (the files that make up the model) are
published, so anyone can download and run it. A **fully open-source** model goes further: its
training code and training data are published too, all under an open license. Many models are
open-weight without being fully open-source.

OMI lists open-weight models, whether or not they are fully open-source. Every listing shows the
license exactly as the publisher declares it, and anyone who uses the weights must follow that
license. Published weights alone do not mean that anyone may share copies. Each node operator
decides what their node lists: a node that imports public catalogs automatically lists a package
when its facts can be checked against the publisher, whatever its license
([admission rules](../catalog/ADMISSION.md)).

## Why it exists

Open-weight models are usually downloaded from a few large platforms, so they can become hard
to find if a platform removes them. More in [Why open weights matter](why-open-weights.md).

OMI separates two jobs that are usually bundled together:

1. **Finding** a model: knowing that it exists, who published it, which version it is,
   what license it has and which files belong to it.
2. **Getting** the model: downloading the actual files.

OMI only does the first job. The second job is left to existing, well-tested systems:
BitTorrent, IPFS and ordinary web downloads. Many people and archives already share
model files that way. OMI makes those copies findable.

## How it works, in plain words

- **A record** is a short statement such as "Example Lab's Tiny Model 1B, version v1.0.0,
  Apache-2.0 license, 1 GB, available as this torrent". Records are written in a
  documented format (see [metadata-format.md](metadata-format.md)).
- **Every record is signed.** The author's software attaches a digital signature, made
  with a private key only the author holds. Anyone can check that the record was not
  altered and that it came from the holder of that key. A signature does not prove the
  record is true. It proves who said it.
- **A node** is a small program (and a folder of data) that stores records, checks every
  incoming record against the format and the operator's own rules, and answers searches.
- **Peers** are other nodes that a node operator has chosen to exchange records with.
  When two peers synchronize, each sends the other whatever it is missing. Both still
  apply their own checks.
- **Labels** are signed comments about a record from anyone: "I downloaded this torrent
  and it was complete", "this file contains code that runs when loaded", "I, the author,
  withdraw this record". Labels never change or delete the original record. Readers and
  operators decide whose labels they trust.

## What OMI does not do

- It does not host, download, seed or scan model files.
- It does not guarantee that a model is safe, that a download link still works, or that
  a publisher name is genuine. It shows who claimed what and when.
- It has no central server, no account system, no company or foundation that controls
  the list, and no single "official" copy of the index.
- It does not force any node to carry any record. Each operator decides what to accept
  and what to show. Different nodes may show different lists.
- It does not erase records across the network. An operator can remove a record from
  their own node, and an author can publish a withdrawal, but nobody can reach into
  other people's nodes.

## Who is it for?

- **People looking for models** who want to know what exists, under what license, and
  where copies are, without depending on one company.
- **Archivists and mirrors** who already keep copies and want them to be discoverable.
- **Model publishers** who want their releases listed in a form that cannot be quietly
  taken down by an intermediary.
- **Node operators** who want to run a piece of independent infrastructure cheaply. A
  node runs on a small computer and needs no GPU and no model storage.

## What it is built from

OMI deliberately reuses existing open software and standards instead of inventing new
ones:

- [Nostr](https://github.com/nostr-protocol/nips) signed messages ("events") as the
  record format and transport. OMI uses only the parts it needs and does not depend on
  any public Nostr service.
- [strfry](https://github.com/hoytech/strfry), an existing relay program, for storage and
  synchronization.
- [nak](https://github.com/fiatjaf/nak), an existing command-line tool, for signing.
- A small amount of OMI-specific Python code (standard library only) that checks the
  record format and wraps the other tools in one `omi` command.

## Current status

The protocol and record format are draft 0.2 and may still change. The reference node
software (release v0.2.6) is public, and [piraitebay.com](https://piraitebay.com/) is the first
public node. The listing kind 7864 is provisional and not yet registered, and the
[listing policy](listing-policy.md) is a proposal. See the [roadmap](../ROADMAP.md).

## Where to go next

- Why this matters: [Why open weights matter](why-open-weights.md)
- Search the index: [piraitebay.com](https://piraitebay.com/), the first public node
- Download a model: [How to download a model](https://piraitebay.com/help/download) (every node
  has this page)
- Run a node: [run-a-node.md](run-a-node.md)
- Try it on your own computer: [../QUICKSTART.md](../QUICKSTART.md)
- Understand the privacy implications: [privacy-and-security.md](privacy-and-security.md)
- Add a model to the index: [submitting-records.md](submitting-records.md)
- Technical specifications: [../PROTOCOL.md](../PROTOCOL.md), [../SCHEMA.md](../SCHEMA.md),
  [../OPERATOR-PROFILE.md](../OPERATOR-PROFILE.md)
