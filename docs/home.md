# Open Model Index

Open Model Index is a decentralized index of openly redistributable AI models. Anyone can run a
node, share records and help keep models discoverable without relying on a single platform.

## Search the index

[piraitebay.com](https://piraitebay.com/) is the first public node. Every node offers the same
kind of search page over its own copy of the index.

## Run a node

Each node keeps a full copy of the index and shares it with other nodes. The more independent
nodes there are, the harder the index is to lose. [How to run a node](run-a-node.md): with a
hosting provider, with your AI agent, or by hand.

## Documentation

[Technical specifications and operator guides](README.md), starting with
[What is Open Model Index?](what-is-omi.md)

## In short

- The index holds short signed records: which model, which version, which license, which files,
  and where copies can be downloaded (BitTorrent, IPFS or the web). Nodes never store or send
  model files.
- A signature shows who made a record, not that the record is true.
- Nodes copy records from each other, and each operator decides what their node accepts and
  shows. The index survives only as long as nodes and copies of it survive.

## Status

The protocol and record format are draft 0.2. The reference node software (release v0.2.0) is
public, and piraitebay.com is the first public node. The listing kind 7864 is provisional and not
yet registered, and the [listing policy](listing-policy.md) is a proposal. See the
[roadmap](../ROADMAP.md).
