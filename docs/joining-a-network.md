# Joining an existing OMI network

An OMI "network" is simply a set of nodes whose operators have added each other as
peers. There is no registry, no sign-up and no central list. To join, you need the address
of at least one node that is willing to sync with you.

OMI's deployed flagship public node is `wss://piraitebay.com`, and replication from it
has been tested. It can bootstrap a new node with existing records. Any node you or your
friends run works the same way. With Docker, peers are set as described in
[Run a node](run-a-node.md#peers); this page covers an install without Docker.

## 1. Find a peer

You need a `wss://` address such as `wss://omi.example.org`. Ways to get one:

- from someone you know who runs a node;
- from a list published by a node operator (planned). Such lists are hints, not authorities: check who runs a node before you
  rely on it;
- later, possibly from signed relay advertisements (NIP-66). The pilot never connects to
  advertised addresses automatically.

One reachable peer is enough to receive the whole index that peer has. Two or three peers
run by different people make your node resilient to any one of them disappearing.

## 2. Set up your node

Install and initialize as in [operator-guide.md](operator-guide.md) sections 3 and 4:

```sh
omi init --name my-node
omi start
```

## 3. Decide your policy first

Before your first sync, decide whether you want everything your peer has. The default
`policy.conf` accepts every record that passes the OMI format check. You can instead:

- accept only listed authors: set `allow_authors = <hex> <hex>`;
- refuse particular authors: `block_authors = <hex> ...`;
- remove individual records after the fact: `omi remove <id> --reason "..."`.

See [operator-guide.md section 12](operator-guide.md#12-local-policy-and-removing-records)
and the draft [listing-policy.md](listing-policy.md).

## 4. Add the peer and sync

```sh
omi peer add wss://omi.example.org
omi sync
```

A first sync of a large index takes a while: about 55 seconds per 100,000 records was
measured locally; over the internet it will be slower. Results:

- `complete`: you now hold the same records as the peer;
- `complete-with-policy-differences`: same, except records one side refused;
- `partial` or `failed`: see [troubleshooting.md](troubleshooting.md#peers-and-sync).

Sync is two-way. Records you publish, or received from other peers, are offered to this
peer too. The peer applies its own policy.

### Starting from a snapshot instead

If a node operator publishes snapshots (a `.jsonl.gz` file plus `.manifest.json`), you can
start from one and then sync only the difference:

```sh
omi import omi-snapshot-<time>.jsonl.gz --manifest omi-snapshot-<time>.manifest.json
omi peer add wss://omi.example.org
omi sync
```

Every record in the snapshot is checked exactly as if it had come from a peer, so a
snapshot from an unknown source cannot add anything your policy would refuse. The manifest
proves the file is intact; it does not prove the snapshot is complete or that its records
are true.

## 5. Keep syncing

Run the sync loop (systemd units or `omi sync --loop`, see
[operator-guide.md section 8](operator-guide.md#8-running-continuously)). Defaults: every 5
minutes plus up to 1 minute of random delay, with backoff for peers that fail.

## 6. Let others sync with you (optional)

Syncing outward is enough to stay up to date and to send your records to your peers. You
only need to accept incoming connections if you want other nodes to be able to start a
sync with you, which helps the network survive. That requires a TLS reverse proxy and a
domain name: [operator-guide.md section 9](operator-guide.md#9-accepting-connections-from-other-hosts)
and [../DEPLOYMENT.md](../DEPLOYMENT.md). Then tell your peers your `wss://` address.

## 7. Being a good peer

- Keep your clock correct (NTP).
- Do not sync more often than every few minutes per peer.
- Publish your node's policy, especially if it differs from the default, so peers know
  what to expect.
- Do not send OMI records to unrelated public Nostr relays: the record kinds and tags are
  provisional.
- If you stop running a node, tell your peers so they can remove you from `peers.txt`.

## What joining does not mean

Joining gives no one control over your node. Your peers cannot delete your records, change
your policy or see who searches your node. You cannot do those things to them either.
Different nodes may legitimately hold different sets of records.
