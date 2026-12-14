# How it works

Keeping a file and keeping a way to find it are different jobs. Open Model Index (OMI)
handles discovery: a searchable list of models and the places their files can be found.
It leaves storing and transferring those files to others.

## Decentralized storage, centralized discovery

Copies of a model can be spread across many computers, yet most people may still rely on
one website to find them. If that index disappears, the files may survive while the model
becomes difficult to discover.

![Three users rely on one centralized index, which points to three external distribution sources. The index is a single point of failure.](images/centralized-discovery.svg)

The single index is the discovery bottleneck. Having several places to download a file
does not, by itself, provide several independent ways to find it.

## Decentralized storage, decentralized discovery

With OMI, independent nodes keep their own indexes and exchange signed metadata: small
records describing models, files and download locations. Each operator decides which
records to accept. You search a node, then get the files from an external source.

![Three users search independent OMI nodes. The nodes exchange signed metadata and reference external distribution sources.](images/decentralized-discovery.svg)

Dashed lines show **metadata synchronization between nodes**. Thin solid lines show
search connections and references to download locations. Model files are transferred directly
from their distribution sources to the user, not through an OMI node.

No individual node is essential once independent replicas hold the records you need.
Different admission rules can produce different catalogs; there is no guaranteed complete
global index. If every copy of a record is lost, OMI cannot recover it from nothing.

**These diagrams compare architectures, not a map of today's network.**
[pirAItebay](https://piraitebay.com/) is OMI's deployed flagship public node and a working
bootstrap source for new nodes. Replication from it has been tested in CI. Additional
independently operated production replicas have not yet been verified, which is why
running a node matters. Contribution back from a separately administered internet host
remains unverified. See the [roadmap](../ROADMAP.md).

## What happens to a record?

1. A node imports public catalog metadata, or an author publishes a record describing an exact model package.
2. The record is signed with its author's key. A node checks its format, signature and local admission rules before accepting it.
3. Operators choose peers to exchange records with. Each receiving node applies its own checks.
4. People search a node's local index. Download links lead to BitTorrent, IPFS or HTTPS sources outside OMI.

A signature establishes that a record came from the holder of a particular key and has
not been altered. It does not establish that a publisher name is genuine, the record is
true, the files are safe or the license permits sharing.

## Why this architecture?

### Metadata only

Records are much smaller than model files, so a node needs no GPU or large model archive.
This dramatically lowers storage and bandwidth requirements and makes independent copies
more practical. The tradeoff: OMI does not host, seed, pin or preserve the files, and cannot
guarantee working downloads.

### Distribution-agnostic

Discovery should not depend on one storage technology. The current record format supports
BitTorrent, IPFS and HTTPS locations. Filecoin and on-chain storage may preserve information,
but OMI has no dedicated integration with either. A usable copy still needs a supported
download location. OMI does not make different storage systems interchangeable.

### Nostr and portable signed records

OMI reuses Nostr, an existing open standard for signed messages, rather than inventing a
new identity and replication system. Records can be checked and copied independently of
the server carrying them. OMI uses NIP-01 events and NIP-77 reconciliation, with the
existing strfry relay in the reference implementation.

No public Nostr service or social account is required. Signatures establish a signing
key, not a real-world identity or the truth of a claim. OMI's own record profile is still a
draft, and not every Nostr application understands it.

### Independent replication

Each node stores accepted records locally and can export or import snapshots. There is
no mandatory central server or authoritative index. pirAItebay is a replaceable starting
peer in the default setup; operators can choose others or start with none.

An existing replica can remain searchable when its peers are offline. A new node needs a
reachable peer or a saved snapshot to obtain existing records. Resilience depends on
independent operators keeping copies, not just on software supporting replication.

### Local admission policies

Operators choose their peers, accepted authors and removals. This gives them autonomy
over what their node carries and responsibility for it. One operator cannot compel
another to accept or delete a record. The tradeoff is that search results can differ,
and a record may not spread to every node.

Automatic catalog import has its own [implemented admission rules](../catalog/ADMISSION.md).
Those checks are not a network-wide editorial policy. The broader
[public listing policy](listing-policy.md) remains a proposal.

### No token, wallet or blockchain requirement

Searching, operating a node and publishing records require no cryptocurrency. Publishing
uses a signing key, not a wallet. There are no network token fees, but operators still pay
for their own hardware, connectivity and upkeep. Optional donations on a node do not
change how indexing works.

### Open-source software

OMI's own code is MIT licensed. Anyone can inspect, modify, fork or operate it; its upstream
components retain their own licenses. This makes independent operation and alternative
implementations possible. An open license is not a security audit, and somebody still
has to maintain the software.

### Automated ingestion, not routine manual curation

A node can receive records by synchronizing with peers, without selecting models one by
one. Optional catalog import discovers packages, checks their metadata against the upstream
publisher and signs eligible listings automatically. It retries incomplete checks.
In the v0.2.7 Docker setup, import is off by default; enabling publish mode schedules it
hourly. A non-Docker install needs its own schedule.

The resolved publishing sources are currently 6529 and OpenFace. Pirate Face remains
blocked by access and metadata-terms restrictions; NostrFace is off by default and held
pending catalog reuse permission. Neither is an active publishing integration.

Since v0.2.6, automatic admission depends on verifiable package metadata, not a permissive
model license. Restrictive or unknown licenses are recorded as declared. The importer
does not bypass gated access or prove redistribution rights. Automation is limited by
source coverage, request budgets, upstream availability and unresolved permissions.
Checking upstream metadata does not verify the weight bytes or the contents served by
torrent and IPFS sources.
Operators still configure policies, handle exceptional cases and maintain their nodes.

## Open-weight and open-source models

An **open-weight** model has published weights, the files used to run it. Publication does
not necessarily permit every use or redistribution. A **fully open-source** model involves
more than available weights, including the materials and permissions needed to study,
modify and share it. OMI does not certify either status: check the publisher's actual terms.

## Further reading

- [FAQ](faq.md): availability, safety, licensing and who controls the index.
- [Why open weights matter](why-open-weights.md): the motivation.
- [Run a node](run-a-node.md): setup and automatic import.
- [Documentation](README.md): operator guides and protocol specifications.
