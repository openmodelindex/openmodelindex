# Starting an independent OMI network

OMI has no privileged founding node. Any group can start its own network, and any network
can later connect to another by adding a single peer. This page shows how to set one up
from scratch, for example for a lab, a community archive or a test.

## What you need

- Two or more machines (or one machine for a test), each with the node installed
  ([operator-guide.md](operator-guide.md)).
- For machines on different networks: a domain name per publicly reachable node, a TLS
  reverse proxy, ports 443 (and 80 for certificate issuance) open. At least one node must
  be reachable by the others; it does not have to be the same one for everyone.
- An agreement among the operators on what the network is for. Each node keeps its own
  policy anyway.

## 1. Try it on one machine first

Three nodes on loopback, connected in a line A to B to C. This is the same topology the
conformance suite uses.

```sh
omi --home ~/omi-net/a init --name a --port 7710
omi --home ~/omi-net/b init --name b --port 7711
omi --home ~/omi-net/c init --name c --port 7712
for n in a b c; do omi --home ~/omi-net/$n start; done

omi --home ~/omi-net/a key new
omi --home ~/omi-net/a publish node/examples/listing-torrent.json

omi --home ~/omi-net/b peer add ws://127.0.0.1:7710
omi --home ~/omi-net/b peer add ws://127.0.0.1:7712
omi --home ~/omi-net/b sync
omi --home ~/omi-net/b sync              # second round, see below

omi --home ~/omi-net/c search tiny       # found: B passed it on to C
```

B syncs with both A and C, so a record published on A reaches C through B, and a record
published on C reaches A the same way. C did not need to know A exists.

Why two rounds: B syncs with A and C at the same time (`concurrency = 2`). If the
session with C finishes before the record from A has arrived on B, C gets it in the next
round. In normal operation the sync loop runs every few minutes, so a record crosses one
or two hops per round. In testing, one round was sometimes enough and sometimes not.

Stop and clean up:

```sh
for n in a b c; do omi --home ~/omi-net/$n stop; done
rm -rf ~/omi-net
```

## 2. Choose a topology

Every node lists its peers by hand. Some useful shapes:

| Shape | Description | Survives |
|---|---|---|
| line (A to B to C) | simplest; middle node relays | not the loss of the middle node |
| ring | each node peers with its two neighbors | the loss of any one node |
| mesh | each node peers with every other | anything short of losing all nodes; cost grows with the square of the number of nodes |
| hubs | a few always-on nodes peer with each other; others peer with two hubs | loss of any one hub |

A sync link only needs one side to configure it: if B lists A, both A and B get each other's
records when B syncs. Configuring both sides adds redundancy (either can start the sync).

For a handful of nodes, have every reachable node peer with two or three others run by
different people.

## 3. Put reachable nodes behind TLS

On each node that others will connect to:

1. keep `bind = 127.0.0.1` in `omi.conf`;
2. run Caddy (or nginx) with a certificate for the node's domain, proxying to
   `127.0.0.1:<port>`;
3. give the other operators `wss://<domain>`.

See [operator-guide.md section 9](operator-guide.md#9-accepting-connections-from-other-hosts)
and [../DEPLOYMENT.md](../DEPLOYMENT.md). Nodes behind home routers or NAT do not need to
be reachable: they can sync outward with reachable nodes and still send their own records.

Use `ws://` and `--insecure` only on a private network you fully control.

## 4. Agree on a policy

Write down, even briefly:

- what the network lists (for example: only models whose license allows redistribution);
- who may publish (open to anyone, or `allow_authors` with each member's public key);
- how removal requests are handled and who to contact;
- how often nodes sync.

A starting point is the draft [listing-policy.md](listing-policy.md). Members can still
diverge; that shows up as `complete-with-policy-differences`, not as an error.

To limit publishing to members, collect each member's public key (`omi key show`) and put
all of them in `allow_authors` on every node.

## 5. Seed the index

- Publish listings with `omi publish` ([submitting-records.md](submitting-records.md)).
- Or import records from another network's snapshot (`omi import`), which applies your
  policy to every record.
- Importers for existing catalogs: [../node/importers/](../node/importers/) (when present).

## 6. Plan for survival

The point of a network is that it outlives any one node. Practice that:

- Export snapshots regularly (`omi export --gzip`) and keep copies in more than one place.
  Publishing them (HTTPS, BitTorrent, IPFS) lets anyone restore the index.
- Test recovery: take a node down, start a fresh one from a snapshot or from a single
  peer, and check `omi status` reaches the same event count.
- Keep the list of peer addresses somewhere outside the nodes themselves.
- Back up each operator's `keys/author.key` privately.

## 7. Connecting to other networks later

Add one peer from the other network. If both networks use compatible policies, they
converge to the union of their records. If policies differ, each node keeps what it
accepts. No migration and no permission are needed.
