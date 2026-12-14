# Run a node

A node keeps its own index of accepted records, exchanges them with chosen peers and serves
a search page. It stores signed metadata only, never model files. Local policies can produce
different catalogs. Once synchronized, its existing records remain searchable even if its
peers disappear; that does not keep the external downloads alive.

You need an always-on Linux server (amd64 or arm64) with 1 GB of memory (2 GB is more
comfortable), about 10 GB of disk, a public IPv4 address and inbound TCP ports 80 and 443. A small
VPS is the usual choice. A Raspberry Pi 4 or 5 with a 64-bit OS should work but has not been tested
on real hardware yet.

There are three ways to set one up:

1. [With a hosting provider](#1-with-a-hosting-provider)
2. [With your AI agent](#2-with-your-ai-agent)
3. [By hand](#3-by-hand), which also covers settings and everyday commands

## 1. With a hosting provider

### Hostinger deploy link

This link has not been tested end to end with a new Hostinger account.

[Deploy on Hostinger](https://www.hostinger.com/docker-hosting?compose_url=https://raw.githubusercontent.com/openmodelindex/openmodelindex/main/deploy/compose/docker-compose.yml)
creates a Hostinger VPS and starts a node on it from the public Compose file. The node then answers
on plain HTTP at the server's IP address. OMI has no arrangement with Hostinger.

What you still do yourself:

- Choose and pay for a VPS plan on Hostinger's site.
- For your own domain with HTTPS: create the DNS records ([Your domain and HTTPS](#your-domain-and-https))
  and set `OMI_DOMAIN`. In Hostinger's Docker Manager, open the project and add the setting as
  an environment variable. Adding settings in Hostinger's Docker Manager has not been tested. If it
  does not work, connect over SSH, find the project folder with
  `docker compose ls`, add the setting to the `.env` file there and run `docker compose up -d`.
- If you turn on the hPanel firewall, allow TCP 22 (SSH), 80 and 443.

### Any VPS with Docker

Many providers sell a VPS with Docker already installed (DigitalOcean, Hetzner, Vultr, Linode,
OVHcloud). Then follow [By hand](#3-by-hand).

Server panels such as Coolify, Dokploy, CapRover and Portainer can run the same Compose file
(untested; they usually need `OMI_HTTP_PORT` and `OMI_HTTPS_PORT` set to free ports). Container
platforms such as Render, Railway or Fly.io do not fit yet: the node is two containers with its own
HTTPS.

## 2. With your AI agent

If you use an AI agent that can work on a server, such as Claude Code or Codex, give it this
prompt. Select and copy:

```text
Set up an Open Model Index node for me by following https://openmodelindex.org/agent.md exactly. Ask me before spending money, changing anything already running on a server, opening network ports or changing DNS. When it is running, show me how you verified it.
```

The agent follows the [deployment guide for agents](agent.md), which you can read first. It checks
your server, gives you the DNS records to create, asks before anything that costs money or changes
your system, then starts the node and verifies it.

## 3. By hand

On a server with Docker (on a plain Debian or Ubuntu server, install it first with
`curl -fsSL https://get.docker.com | sh`), connect over SSH and run:

```sh
mkdir omi && cd omi
curl -fsSLO https://github.com/openmodelindex/openmodelindex/releases/latest/download/docker-compose.yml
docker compose up -d
```

Open `http://<your server's address>/` in a browser. The node copies the index from another node
(its first peer), usually within a few minutes, and then keeps itself up to date.

Everything below runs in the folder that holds `docker-compose.yml`, and works the same however
you started the node.

### Your domain and HTTPS

1. At your DNS provider, point the domain (for example `omi.example.org`) at the server: an `A`
   record with its IPv4 address, and an `AAAA` record if it has IPv6. Remove other `A` and `AAAA`
   records for that name. If the DNS is on Cloudflare, set the records to **DNS only** (grey
   cloud): the node needs direct connections for its certificate and for other nodes.
2. Make sure ports 80 and 443 reach the server, including in your provider's firewall.
3. Wait until `dig +short omi.example.org` shows the server's address.

Then, next to `docker-compose.yml`, create a file named `.env` and run `docker compose up -d`:

```sh
OMI_DOMAIN=omi.example.org
OMI_NAME=my-omi-node
```

The certificate is fetched and renewed automatically. Your search page is at
`https://omi.example.org/`, and other nodes connect to `wss://omi.example.org` (the address
other nodes use to connect).

### Peers

A new node starts from `wss://piraitebay.com`, OMI's deployed flagship public node.
Replication from its existing catalog has been tested. Running another node adds an
independent copy; no additional public peer is required. The flagship is only a starting
point and has no special authority. To start from other nodes, list them in `.env`, separated by spaces, or
leave the list empty to start with none:

```sh
OMI_PEERS=wss://omi.example.net wss://omi.example.com
```

Add a peer at any time with `docker compose exec omi omi peer add wss://another-node.example.org`.

Every record is signed by its author and checked by your node, so a peer cannot forge or alter
records. A peer can only offer records; your node decides what to keep.

### Everyday commands

| What | Command |
|---|---|
| Status | `docker compose exec omi omi status` |
| Logs | `docker compose logs -f` |
| Upgrade | see [Upgrading](#upgrading) |
| Stop | `docker compose down` (your data stays) |
| Snapshot now | `docker compose exec omi omi export --gzip` |

Nothing here needs doing routinely. The node syncs with its peers every 5 minutes, retries peers
that fail, takes a snapshot every 24 hours (keeping the newest 14, which visitors can download from
your search page) and restarts by itself after a crash or a reboot.

### Upgrading

Software upgrades are never automatic. The release copy of `docker-compose.yml` pins the image by
digest, so `docker compose pull` alone does not change it. To upgrade, download the newer file and
restart; `.env` and your data stay:

```sh
curl -fsSLO https://github.com/openmodelindex/openmodelindex/releases/latest/download/docker-compose.yml
curl -fsSLO https://github.com/openmodelindex/openmodelindex/releases/latest/download/SHA256SUMS
grep ' docker-compose.yml$' SHA256SUMS | sha256sum -c -
docker compose pull && docker compose up -d
docker compose exec omi omi --version
```

If you started from the copy on the `main` branch (the Hostinger link does), the image follows
the 0.2 line, and `docker compose pull && docker compose up -d` is enough. Each release's notes
say whether anything else is needed.

### Automatic catalog import

Import is off by default, and most nodes can leave it off: they receive accepted records from
compatible peers. Turn it on if you want your node to find new packages in public catalogs and publish
listings signed with its own key. It then runs every hour with nobody involved. With the
v0.2.7 Compose file and image, put `OMI_INGEST=publish` in `.env` and run
`docker compose up -d`. The container creates a signing key on its data volume if it has none;
an existing key is always kept. Back it up privately:

```sh
docker compose cp omi:/data/node/keys/author.key ./author.key.backup
```

Snapshots contain public records only, never the key. If you set `OMI_ALLOW_AUTHORS`, include
this key (`docker compose exec omi omi key show`). Check on import with
`docker compose exec omi omi ingest status`. Details, the rules a record must meet and how to
stop a run: [Automatic catalog import](operator-guide.md#automatic-catalog-import-optional).

### All settings

Put any of these in `.env`. None is required.

| Setting | Default | Meaning |
|---|---|---|
| `OMI_DOMAIN` | empty | Public domain. Set it to get HTTPS. Empty means plain HTTP on port 80. |
| `OMI_ACME_EMAIL` | empty | Address for certificate expiry notices. |
| `OMI_NAME` | `omi-node` | Name shown on your pages. |
| `OMI_PEERS` | `wss://piraitebay.com` | Starting peers, space separated. |
| `OMI_ALLOW_AUTHORS` | unset | 64-hex public keys, space separated: only records by these authors are accepted, from peers too. `*` accepts every validly signed record. Unset leaves the node's own `policy.conf` as it is. |
| `OMI_WEB_BRAND` | `default` | Look of the search page: `default`, `archive` or `piraitebay`. |
| `OMI_WEB_IPFS_GATEWAYS` | Orbitor and Filebase | Public HTTPS gateways the search page links for IPFS downloads in the browser: URL templates separated by spaces, with `{cid}` and an optional `{path}`, for example `https://ipfs.orbitor.dev/ipfs/{cid}/{path}`. `none` turns gateway links off. See [IPFS gateways](ipfs-gateways.md). |
| `OMI_HTTP_PORT`, `OMI_HTTPS_PORT` | `80`, `443` | Host ports, if those are taken. |
| `OMI_BACKUP_HOURS` | `24` | Hours between snapshots; `0` turns them off. |
| `OMI_BACKUP_KEEP` | `14` | Snapshots kept. |
| `OMI_INGEST` | `off` | Automatic catalog import: `off`, `publish` (list every package that meets the objective rules; recommended once you turn import on) or `review` (a dry run that publishes nothing). See [Automatic catalog import](operator-guide.md#automatic-catalog-import-optional). |
| `OMI_INGEST_SOURCES` | `6529 openface` | Catalogs to check. `pirateface` and `nostrface` can be added, but their records are not published: Pirate Face's robots.txt disallows the API with the file lists and its metadata terms are unresolved, and NostrFace has not granted permission to reuse its catalog. |
| `OMI_PIRATEFACE_REPOS`, `OMI_PIRATEFACE_QUERIES` | empty | Hugging Face repo ids and search words to look up on Pirate Face, which has no supported way to list its whole catalog. |
| `OMI_INGEST_AUTO_PUBLISH` | empty | Empty means every enabled source whose terms are resolved (`6529`, `openface`) publishes in `publish` mode. A list limits it; `none` publishes only items you approve. `pirateface` never publishes on its own. |
| `OMI_INGEST_HOURS` | `1` | Hours between import runs; `0` turns them off. |
| `OMI_WEB_DONATE_ENABLED` | `false` | Show your donation addresses (see [Donations](#donations)). |
| `OMI_IMAGE` | `ghcr.io/openmodelindex/omi-node:0.2` | Node image. |

The v0.2.7 Compose file also passes the import limits (`OMI_INGEST_MAX_REQUESTS`,
`OMI_INGEST_TIMEOUT`, `OMI_INGEST_CACHE_MB`, `OMI_INGEST_KEEP_RUNS`, `OMI_INGEST_QUEUE_MAX`,
`OMI_INGEST_FIRST_DELAY`, `OMI_INGEST_OFFLINE`), the `OMI_NOSTRFACE_*` settings,
`OMI_PROGRESS`, `OMI_PROGRESS_INTERVAL` and `OMI_STOP_TIMEOUT` from `.env`. Empty values use
the node's defaults. See the [operator guide](operator-guide.md#automatic-catalog-import-optional).
On v0.2.6, these additional settings require a Compose override; upgrade the Compose file as
well as the image to use them from `.env`.

More search page settings: [node/web/README.md](../node/web/README.md). Settings not named in
the Compose file need a `docker-compose.override.yml` beside it.

### Which Compose file

The copy attached to each [GitHub release](https://github.com/openmodelindex/openmodelindex/releases)
pins the node image by digest, so it always runs exactly the published image; the release also
lists a `SHA256SUMS` file. The copy on the `main` branch, which the Hostinger link uses, follows
the newest image of the 0.2 line instead.

### Without Docker

A node also runs directly on Linux or macOS with Python 3. Try it on your own computer with the
[quickstart](../QUICKSTART.md); the [operator guide](operator-guide.md) covers a full install, and
[DEPLOYMENT.md](../DEPLOYMENT.md) a hardened server install with systemd.

## Other ways to help

- **Keep a copy.** Every node offers its whole index as one download (for example
  [piraitebay.com/snapshot](https://piraitebay.com/snapshot)). Keep it, or share it.
- **Add accurate records and labels**, keeping license claims separate from redistribution permission: [Submitting records](submitting-records.md).
- **Improve the code or documentation** on [GitHub](https://github.com/openmodelindex/openmodelindex).

### Donations

Open Model Index has no central organization and no account that accepts money. Some node
operators accept donations to help pay for their own server. If they do, their node's search page
shows the addresses, and the money goes to that operator only.

To accept donations on your own node, add your addresses to `.env`. Each entry is
`ASSET | NETWORK | ADDRESS`, separated by `;`:

```sh
OMI_WEB_DONATE_ENABLED=true
OMI_WEB_DONATE_ADDRESSES=Bitcoin | Bitcoin | bc1q...; USDC | Base | 0x...
OMI_WEB_DONATE_TEXT=Thank you for helping pay for this server.
```

Each address is shown with its network, a copy button and a QR code. Addresses with a bad checksum
or format are left out and named in `docker compose logs omi`. Scan each QR code with your own
wallet before announcing the page. Donations are off by default, and a node never shows another
node's addresses.
