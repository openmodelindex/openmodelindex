# Run your own OMI node

An OMI node keeps a full copy of the Open Model Index, shares it with other nodes and
serves a search page. Every node is equal: yours does not depend on any other node once
it has synced, and nobody can switch it off but you.

You need a server or always-on computer: Linux on amd64 or arm64 (a small VPS, a home server,
or a Raspberry Pi 4 or 5 with a 64-bit OS). Pick whichever way below is easiest for you.

## Easiest: ask your AI agent

Give this prompt to Claude Code, Codex or another agent that can work on your server:

```text
Set up an Open Model Index node for me by following https://openmodelindex.org/agent.md exactly. Ask me before spending money, changing anything already running on a server, opening network ports or changing DNS. When it is running, show me how you verified it.
```

It follows [agent.md](agent.md): checks the server, gives you the DNS records to create, asks
before anything that costs money or changes your system, then starts and verifies the node.

## One click: Hostinger VPS

[Deploy on Hostinger](https://www.hostinger.com/docker-hosting?compose_url=https://raw.githubusercontent.com/openmodelindex/openmodelindex/main/deploy/compose/docker-compose.yml)
creates a VPS running a node. You choose and pay for the plan. For your own domain with HTTPS
afterwards, see [hostinger.md](hostinger.md). Other providers: [hosting-providers.md](hosting-providers.md).

## Two commands on any server with Docker

```sh
mkdir omi && cd omi
curl -fsSLO https://github.com/openmodelindex/openmodelindex/releases/latest/download/docker-compose.yml
docker compose up -d
```

Open `http://<your server's address>/` in a browser. You have a node. It copies the index
from its first peer within a few minutes, then keeps itself up to date.

The release copy of the Compose file pins the image by digest. The copy on the `main` branch
(`https://raw.githubusercontent.com/openmodelindex/openmodelindex/main/deploy/compose/docker-compose.yml`)
follows the newest image of the 0.2 line instead.

## With your own domain and HTTPS

1. In your DNS, point the domain (for example `omi.example.org`) at your server: an `A`
   record with the server's IPv4 address, and an `AAAA` record if it has IPv6.
2. Make sure ports 80 and 443 reach the server (most VPS firewalls allow them; check yours).
3. Next to `docker-compose.yml`, create a file named `.env`:

   ```sh
   OMI_DOMAIN=omi.example.org
   OMI_NAME=my-omi-node
   ```

4. `docker compose up -d`

The certificate is fetched and renewed automatically. Your search page is at
`https://omi.example.org/` and other nodes connect to `wss://omi.example.org`.

## Choosing peers

By default a new node starts from `wss://piraitebay.com`, the first public node. It is
only a starting point and has no special role: any OMI node works the same. To start
from other nodes instead, set them in `.env` (separated by spaces):

```sh
OMI_PEERS=wss://omi.example.net wss://omi.example.com
```

`OMI_PEERS=` (empty) starts with no peers. You can add one at any time:

```sh
docker compose exec omi omi peer add wss://another-node.example.org
```

Every record is signed by its author and checked by your node, so a peer cannot forge or
alter records. A peer can only offer records; your node decides what to keep.

## Everyday commands

| What | Command |
|---|---|
| Status | `docker compose exec omi omi status` |
| Logs | `docker compose logs -f` |
| Upgrade | `docker compose pull && docker compose up -d` |
| Stop | `docker compose down` (your data stays) |
| Snapshot now | `docker compose exec omi omi export --gzip` |

The node takes a snapshot every 24 hours and keeps the newest 14. Visitors can download
the newest one from the "Download this index" link on your search page.

## All settings

Put any of these in `.env`. None is required.

| Setting | Default | Meaning |
|---|---|---|
| `OMI_DOMAIN` | empty | Public domain. Set it to get HTTPS. Empty means plain HTTP on port 80. |
| `OMI_ACME_EMAIL` | empty | Address for certificate expiry notices. |
| `OMI_NAME` | `omi-node` | Name shown on your pages. |
| `OMI_PEERS` | `wss://piraitebay.com` | Starting peers, space separated. |
| `OMI_ALLOW_AUTHORS` | unset | 64-hex public keys, space separated: only records by these authors are accepted, from peers too. `*` accepts every validly signed record. Unset leaves the node's own `policy.conf` as it is. |
| `OMI_WEB_BRAND` | `default` | Look of the search page: `default`, `archive` or `piraitebay`. |
| `OMI_HTTP_PORT`, `OMI_HTTPS_PORT` | `80`, `443` | Host ports, if those are taken. |
| `OMI_BACKUP_HOURS` | `24` | Hours between snapshots; `0` turns them off. |
| `OMI_BACKUP_KEEP` | `14` | Snapshots kept. |
| `OMI_WEB_DONATE_ENABLED` | `false` | Add your donation addresses to the Support the Network page (see below). |
| `OMI_IMAGE` | `ghcr.io/openmodelindex/omi-node:0.2` | Node image. Releases also give a digest-pinned file. |

## Optional: donation addresses

Every node has a **Support the Network** page that asks visitors first to run a node of their own,
since more independent nodes help the index more than money does. Operators may add their own
donation addresses there. Off by default, and there are no default addresses: nothing from another
node is ever shown on yours.

Each entry is `ASSET | NETWORK | ADDRESS`, separated by `;`. The network is required, so visitors
know which chain to send on:

```sh
OMI_WEB_DONATE_ENABLED=true
OMI_WEB_DONATE_ADDRESSES=Bitcoin | Bitcoin | bc1q...; USDC | Base | 0x...; Monero | Monero | 4...
OMI_WEB_DONATE_TEXT=Thank you for helping pay for this server.
```

Each address is shown with its network, a copy button and a QR code. Bitcoin and Litecoin
addresses are checked against their checksums, and Ethereum-style, Monero and Solana addresses
against their format; entries that fail are left out and named in `docker compose logs omi`.
Scan each QR code with your own wallet before announcing the page.

## Hosting providers

See [hosting-providers.md](hosting-providers.md): Hostinger's one-click link, VPS providers with
Docker images, and server panels.

## Manual installation without Docker

A node also runs directly on Linux or macOS with Python 3; see the
[quickstart](../QUICKSTART.md) and [operator guide](operator-guide.md).

## Verifying what you run

Each release lists the image digests for both `amd64` and `arm64` and a `SHA256SUMS`
file. The release copy of `docker-compose.yml` pins the image by digest, so it always
runs exactly the image that was published. See [DEPLOYMENT.md](../DEPLOYMENT.md).
