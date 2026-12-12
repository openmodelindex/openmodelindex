# Running a node on a Hostinger VPS

This walks through the first public node, `piraitebay.com`, on a Hostinger VPS. The same
steps work for any domain. Nothing here is specific to Hostinger except the first
section; from then on it is the ordinary Compose file from [run-a-node.md](run-a-node.md).

Status: the "Deploy on Hostinger" link follows Hostinger's documented format
(`https://www.hostinger.com/docker-hosting?compose_url=...`) and the Compose file is tested
on plain Docker hosts (amd64 and arm64) in CI. The Hostinger screens themselves have not
been tried yet; step 2 says what to check.

## What you need

- A Hostinger VPS (KVM 1 is enough to start: 1 vCPU, 4 GB RAM, 50 GB disk).
- The domain, with access to its DNS records.
- 15 minutes.

## 1. Create the VPS with Docker

In hPanel: **VPS** → your server → **OS & Panel** → **Operating System** → choose the
**Docker** application template (Ubuntu with Docker and Docker Manager). If the VPS
already runs plain Ubuntu, that works too: install Docker with
`curl -fsSL https://get.docker.com | sh` over SSH, then use path B in step 3.

Note the server's IPv4 address (and IPv6, if shown) from the VPS overview.

## 2. Point the domain at the server

Do this first, so the certificate can be fetched as soon as the node starts.

At the DNS provider for the domain:

| Type | Name | Value |
|---|---|---|
| A | `@` | the VPS IPv4 address |
| AAAA | `@` | the VPS IPv6 address (only if it has one) |

Remove any other `A`/`AAAA` records for `@` (for example a registrar parking page). If
the DNS is on Cloudflare, set these records to **DNS only** (grey cloud): the node needs
a direct connection for its WebSocket relay and its own certificate.

Check from your own computer that it has taken effect (can take a few minutes):

```sh
dig +short piraitebay.com
```

## 3. Start the node

### Path A: the Deploy on Hostinger link

Open:

https://www.hostinger.com/docker-hosting?compose_url=https://raw.githubusercontent.com/openmodelindex/openmodelindex/main/deploy/compose/docker-compose.yml

Choose the VPS and confirm. Before or after deploying, open the project in **Docker
Manager** and set these environment variables (or edit them into the YAML it shows):

```
OMI_DOMAIN=piraitebay.com
OMI_NAME=piraitebay
OMI_WEB_BRAND=piraitebay
OMI_PEERS=
OMI_ACME_EMAIL=<an address that should get certificate notices>
```

`OMI_PEERS=` is empty because this is the first node: it has nobody to copy from yet.

Things to check the first time, since this path is untested: that Docker Manager accepts
the variables (if it does not, use path B, which needs no Hostinger features), and that
nothing else on the VPS already uses ports 80 or 443.

### Path B: over SSH (works on any VPS)

```sh
ssh root@<VPS address>
mkdir -p /opt/omi && cd /opt/omi
curl -fsSLO https://raw.githubusercontent.com/openmodelindex/openmodelindex/main/deploy/compose/docker-compose.yml
cat > .env <<'EOF'
OMI_DOMAIN=piraitebay.com
OMI_NAME=piraitebay
OMI_WEB_BRAND=piraitebay
OMI_PEERS=
OMI_ACME_EMAIL=<an address that should get certificate notices>
EOF
docker compose up -d
```

To run exactly a published release instead of the newest image of the 0.2 line, download
the `docker-compose.yml` attached to that GitHub release instead; it pins the image by
digest.

## 4. Check it

```sh
docker compose ps                         # both services "running", omi "healthy"
docker compose logs caddy | grep -i certificate
docker compose exec omi omi status
```

From your own computer:

```sh
curl -sI https://piraitebay.com/ | head -1
curl -s -H 'Accept: application/nostr+json' https://piraitebay.com/ | head -c 300
```

The first should print `HTTP/2 200`, the second the relay's information document.
Open https://piraitebay.com/ in a browser: the search page, with **Run your own node**,
**Download this index**, **Connect to this node** and **Source code** at the top.

## 5. Load the initial catalog (first node only)

The first node starts empty. To load the reviewed initial listings, sign them with the
operator's key on the server:

```sh
cd /opt/omi
curl -fsSLO https://raw.githubusercontent.com/openmodelindex/openmodelindex/main/catalog/initial/listings.jsonl
docker compose cp listings.jsonl omi:/tmp/listings.jsonl
docker compose exec omi omi key new
docker compose exec omi omi publish /tmp/listings.jsonl
```

Keep a copy of the operator key outside the server, for example on an encrypted USB
stick: `docker compose cp omi:/data/node/keys/author.key ./author.key`, move it off the
server, then delete the local copy. Anyone holding it can publish as this node's operator.

Until a public listing policy is adopted, the first node should accept only the operator's
own records. `omi key new` prints the public key; add it to `.env` and restart:

```sh
echo "OMI_ALLOW_AUTHORS=<the 64-hex public key printed above>" >> .env
docker compose up -d
```

Before doing this publicly, see "Before public launch" in
[../MORNING-HANDOFF.md](../MORNING-HANDOFF.md): the listing kind is still provisional.

## 6. Firewall

Hostinger VPS firewalls are open by default. If you enable the hPanel firewall, allow
TCP 22 (SSH), 80 and 443, plus UDP 443 (HTTP/3, optional). Nothing else is needed: the
relay and search page are reachable only through Caddy.

## 7. Keep it running

- Upgrades: `cd /opt/omi && docker compose pull && docker compose up -d`.
- Backups: the node snapshots itself daily into its volume. For a copy off the server,
  download the newest one from `https://piraitebay.com/snapshot` on any other machine,
  or make a full release directory and copy it out:
  `docker compose exec omi omi publish-snapshot --torrent` then
  `docker compose cp omi:/data/node/snapshots/release ./release`.
- Hostinger's own VPS snapshots are a good extra, but the node never depends on them:
  any other node holds the same signed records.
