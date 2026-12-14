# Privacy and security of an OMI node

This page says in plain words what an OMI node stores, what it logs, what is public, how
keys work, and what can go wrong. It describes the reference node (`omi 0.2.6`) as
built. Statements about logs and files were checked by running a node and reading the
files it wrote.

## What is public

Everything in an OMI record is public, permanently:

- the listing or label itself: title, description, publisher, license, URLs, file names,
  sizes and digests;
- the author's public key, which links every record that author ever signed;
- the time the author put in `created_at`.

Once a record has been synced to other nodes you cannot take it back. You can publish a
withdrawal or correction, and operators can remove it from their own nodes, but copies may
exist anywhere, including in snapshots. **Never put personal information, private URLs,
access tokens or anything you may want to retract into a record.**

Your public key is a pseudonym. If you also use it elsewhere (for example for Nostr social
posts), the two identities are linked. Use a separate key for OMI if that matters to you.

## What a node stores

In the node directory (`~/.omi` by default, created with mode 700 so other users on the
machine cannot read it):

| File or folder | Contents | Sensitive? |
|---|---|---|
| `db/` | every record your node accepted (public data) | no, but large |
| `keys/author.key` | your secret signing key, mode 600 | **yes, secret** |
| `keys/author.pub` | your public key | no |
| `omi.conf`, `policy.conf` | your settings and author allow/block lists | mildly: reveals your policy |
| `peers.txt` | the addresses of your peers | mildly: reveals who you sync with |
| `deny-ids.txt` | ids you removed, with your reasons | mildly |
| `state/peers.json` | last sync time and result per peer | mildly |
| `logs/relay.log` | strfry's log, **including client IP addresses** (see below) | **yes** |
| `logs/sync.log` | one JSON line per sync: peer URL, counts, errors | mildly |
| `logs/rejected.log` | refused records: id, kind, author key, path (`Sync`, `Import`...), reason | no (public ids) |
| `snapshots/` | exports you made (public data only) | no |

The relay and the `omi` command store no search queries, no accounts, no cookies and no
analytics. The optional web search interface (`omi-web`, next section) is different: by
default it logs each request line, which includes the search terms.

## IP addresses and logs

strfry, the relay program, writes a line for every WebSocket connection to
`logs/relay.log`, for example:

```
2026-12-11 22:19:57.626 ( 12.873s) [Websocket ]INFO| [1] Connect from 127.0.0.1 compression=Y sliding=Y
2026-12-11 22:19:57.829 ( 13.076s) [Websocket ]INFO| [1] Disconnect from 127.0.0.1 (1006/...) UP: 81b DN: 1.24K
```

On a node that accepts connections from other hosts this records the IP address of every
peer and every client that connects, with times and byte counts. strfry has no option to
turn this off.

What this means:

- On a private node on loopback (the default), the only address logged is `127.0.0.1`.
- Behind a reverse proxy (the recommended setup), strfry sees the proxy's address
  (`127.0.0.1`) unless the proxy forwards the client address. The generated configuration
  sets `realIpHeader = ""`, so strfry does not read forwarded addresses. Your **proxy's own
  access log** will then hold the real client addresses: configure its logging
  deliberately (Caddy logs nothing per request unless you enable `log`).
- `omi` keeps no line of `relay.log` longer than `[logs] retention_days` in `omi.conf`
  (default 7 days; `0` keeps no relay log at all). It rotates the log into one old copy
  (`relay.log.1`) every half of that period, or when it exceeds `[logs] max_bytes` (10 MiB),
  and deletes the old copy at the next rotation. This runs on every sync round of
  `omi sync --loop`, on `omi start` and on `omi doctor`, so it depends on the sync loop
  running. Say in your policy how long you keep logs.
- When run under systemd (`omi start --foreground`), strfry's output goes to the systemd
  journal instead of `relay.log`, with the journal's retention.

## The web search interface (`omi-web`)

`omi-web` is an optional read-only web page for searching a node (`node/bin/omi-web`,
default `http://127.0.0.1:8077/`). It keeps a search index in `state/search.db`, which is
derived from the relay's records and can be deleted at any time. Checked behavior with the
default settings, observed by running it:

- every request is written to standard error as its request line, for example
  `omi-web: "GET /?q=tiny HTTP/1.1" 200 -`. **That includes what people searched for.**
  Under systemd this goes to the journal;
- client IP addresses are **not** logged unless `log_clients = true` is set in the
  `[web]` configuration;
- `access_log = false` turns request logging off entirely;
- behind a reverse proxy, `trust_forwarded = true` makes it read the client address from
  `X-Forwarded-For` (only from a proxy on loopback); leave it off unless you log clients.

For a public node, consider `access_log = false`, and remember that the reverse proxy may
log too. Configuration details: [../node/web/README.md](../node/web/README.md) and the example brand files in [../node/web/brands/](../node/web/brands/).

## What your peers learn about you

A peer learns your IP address (or your proxy's), when you sync, and every record you hold
that it lacks, including records your other peers gave you. It does not learn your
searches or your policy, except indirectly through which records you refuse.

## What people who search learn, and what they reveal

Searching with `omi search` is local: nothing leaves your machine.

Downloading a model is a separate step outside OMI, and it is not private:

- BitTorrent shows your IP address to every peer in the swarm and to trackers.
- IPFS announces and requests content through the public network; gateways see your
  requests.
- HTTPS downloads are visible to the server.

OMI's link builder never contacts trackers, gateways or download URLs, and never fetches
anything from a record automatically. Whatever happens after a person opens a magnet or
`ipfs://` link is up to their own software.

## Keys

- `omi key new` uses nak to generate a secp256k1 key. The secret key is stored as 64 hex
  characters in `keys/author.key` with mode 600; the `keys/` folder has mode 700.
- The secret key is passed to nak through an environment variable and standard input,
  never as a command-line argument (which other users on the machine could see).
- Keys are never overwritten by `omi`, never included in snapshots, and never sent to
  peers.
- Anyone with your secret key can publish records as you, including withdrawals of your
  listings. If it leaks, publish nothing more with it, tell your peers' operators so they
  can block it (`block_authors`), and create a new key. There is no revocation mechanism
  in the pilot.
- A node that only relays and searches does not need a key at all. Automatic catalog import
  in publish mode does: it signs listings with the node's key.
- Test keys used by `node/fixtures/generate.py` are public. Never use them for real
  records.

## How the node protects itself

- **Every record is checked on every path**: your own publishing, sync in both directions
  and snapshot import all go through the signature check (strfry), the OMI format check
  and your local policy. strfry's native import, which would skip these checks, is never
  used.
- **Strict parsing**: duplicate JSON keys, oversized records (over 64 KiB), too many tags,
  wrong types and malformed identifiers are refused.
- **No terminal tricks**: control characters and Unicode direction-override characters
  are refused in tags and escaped in all output, so a title cannot rewrite your terminal
  or disguise a file name.
- **No fetching from accepted records**: relay, synchronization and search do not download
  model URLs, torrents, IPFS content or manifests named in records. Optional catalog ingestion
  separately fetches catalog and upstream metadata, plus bounded small non-LFS ancillary files
  to compare hashes. It never downloads model weights or verifies torrent/IPFS file contents.
- **Loopback by default**: the relay listens only on `127.0.0.1` until you put a proxy in
  front of it. Peers on other hosts must use `wss://` with normal certificate checks.
- **Bounded imports**: snapshot size, record count and line length are limited, and a
  snapshot that does not match its manifest is refused before anything is imported.
- **No sudo**: the installer never asks for administrator rights and refuses system
  directories. The systemd units are user services with `NoNewPrivileges` and `PrivateTmp`.
- **Pinned software**: strfry is built at a fixed commit and checked; nak is checked
  against a SHA-256 digest.

## Threat model in plain words

| Someone wants to... | What stops them | What does not |
|---|---|---|
| change a record someone else wrote | signatures: any change makes it invalid | nothing more is needed |
| publish a fake record claiming to be a famous publisher | nothing at the protocol level: anyone can type any publisher name. Readers should look for `publisher_confirmation` and `origin_match` labels from people they trust | a signature only shows which key signed it |
| flood your node with junk records | format checks, size limits, `allow_authors`/`block_authors`, `omi remove` | there is no rate limiting in the pilot beyond strfry's defaults; a public node accepting uploads from anyone can grow quickly. Restrict authors on public nodes |
| delete records from your node remotely | deletion requests (kind 5) and expirations are refused; peers cannot remove anything | an operator can always remove records from their own node |
| make you download malware | the node never downloads; `security_warning` labels can flag problems | OMI cannot make a model safe. Model files, especially pickle-based formats, can run code when loaded. Treat every download as untrusted |
| learn who searches for what | `omi search` is local; no accounts or analytics; `omi-web` does not log IPs by default | `omi-web` logs search terms unless `access_log = false`; download traffic (BitTorrent, IPFS, HTTPS) is visible to others; a public web search node sees its visitors' IP addresses |
| disrupt your terminal or a web page with crafted text | control and bidi characters refused and escaped | other output surfaces (web UI) must escape too |
| take over your machine through the node | Python standard library only, small code, no sudo, pinned dependencies | strfry and nak are third-party code; keep them at the pinned, tested versions |
| shut the index down | no central server; any node or snapshot can restart it | a network with too few nodes or no published snapshots can still be lost |

## Recommendations for operators

1. Keep the relay on loopback; use a TLS proxy for anything public.
2. Decide and publish how long you keep logs, then enforce it.
3. Back up `keys/author.key` privately and offline; never put it in a snapshot or repository.
4. On a public node, set `allow_authors` unless you are prepared to review open submissions.
5. Keep your clock correct and your disk monitored.
6. Read [listing-policy.md](listing-policy.md) and publish your own policy.

Security review work in progress: [../node/tests/security/](../node/tests/security/)
(when present) and [review-findings.md](review-findings.md).
