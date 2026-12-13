# Deploying three independent OMI nodes

This is the runbook for running OMI on three public servers, each run by a different
operator on a different provider. No node is privileged: every node peers with the other two
(full mesh). All files referenced here are in `deploy/` (and `node/Dockerfile`).

## What is tested and what is not

| Part | Status |
|---|---|
| Caddyfile routing (WebSocket and NIP-11 to strfry, everything else to the search page, 503 fallback, HTTP to HTTPS redirect) | Tested locally (macOS, Caddy 2.11.9, `tls internal`) |
| nginx alternative (`deploy/nginx/omi.conf`) | Tested locally (nginx 1.31, `nginx -t`, NIP-11, wss sync) |
| Peering over `wss://` through the proxy, full mesh, interrupted sync, frozen peer, node down, fourth node joining, node returning | Tested locally by `deploy/test-local-topology.sh` with 20,000 synthetic events (42 of 42 checks passed at commits 5ec6dcb, a60f891, c1fd564 and e480e12; the search page check used the release's own omi-web from a60f891 on) |
| `deploy/backup.sh`, restore into a fresh node, `deploy/healthcheck.sh` | Tested locally |
| Release layout, `deploy/upgrade.sh` upgrade, `--rollback`, no-op re-upgrade | Tested locally without systemd (`--no-systemd`) |
| `deploy/bootstrap.sh` (apt, omi user, hardened system units, Caddy apt repo, ufw, swap) | Tested in CI as root on Ubuntu 24.04 amd64 and arm64 throwaway runners, run twice (run 49007663627, green) |
| systemd hardening options in `deploy/systemd/*.service` | Tested in the same CI job, with upgrade and rollback under systemd |
| Root never follows links planted by the omi user (`deploy/test-root-safety.sh`) | Tested in the same CI job (0 failures) |
| `node/Dockerfile`, `deploy/container-entrypoint.sh`, `deploy/compose/docker-compose.yml` | Tested in CI on amd64 and arm64 (compose test 21/21 incl. two stacks peering over wss, run 49006501998); release dry run green, nothing pushed. Image not yet bit-for-bit reproducible: only the strfry binary differs between builds |
| Search page behind Caddy (`omi serve` on loopback, route `/`, search query) | Tested locally with the release's own installed `omi-web` (installed by `node/install.sh`) |
| Hosting price comparison | Read from public pricing pages on 2026-12-12; nothing purchased |

## Security finding: strfry does not verify peer TLS certificates

strfry's sync client (uWebSockets in golpe) creates its TLS context without certificate
verification: a peer presenting a self-signed certificate for the wrong hostname was accepted.
Event integrity is unaffected (every event is signature-checked and policy-checked on arrival),
but an attacker on the network path could impersonate a peer, withhold events or observe traffic.

**Mitigated in `omi` (commit 6c199ff):** before each `wss://` sync, `omi` makes its own TLS
connection to the peer with Python's `ssl` module, verifying the certificate chain and hostname,
and refuses the sync if that fails. Public peers with normal (for example Let's Encrypt)
certificates need no configuration. For a private CA, list it in `[sync] ca_file` in `omi.conf`.
`deploy/test-local-topology.sh` checks that a wrong-hostname certificate and an untrusted CA are
both refused.

Remaining gap: the check and strfry's own connection are separate connections, so an attacker
who can switch certificates between the two could still pass the check. The full fix is
certificate verification in strfry upstream (to be proposed). `deploy/healthcheck.sh` also
verifies certificates fully.

## Server requirements

- 64-bit Linux: Debian 13 (recommended), Debian 12, Ubuntu 24.04 or 26.04. amd64 or arm64.
- 2 vCPU, 2 GB RAM, 40 GB disk is enough for the pilot. bootstrap.sh adds 2 GB swap on servers
  with less than 3 GB RAM, because compiling strfry needs about 1 GB per compiler process
  (measured: peak 995 MB for one process, 162 s single-threaded on an Apple M-series machine;
  expect 5 to 15 minutes on a small VPS). 4 GB RAM avoids swapping during the build.
- Disk growth (measured with synthetic listings): about 2.7 KB of database per event
  (272 MB per 100,000 events; 60 MB per 20,000). A gzip snapshot is about 0.26 KB per event
  (5.1 MB per 20,000). With 14 days of daily snapshots, 100,000 events need well under 1 GB.
- Ports 80 and 443 reachable from the internet; a DNS name per node.

Building on the server (the default) keeps every node independently verifiable. To skip the
build, copy a `strfry` built at the pinned commit for the same OS and architecture and pass
`--strfry-binary`.

## Decisions and credentials needed from the project owner

1. Three operators (people) and a contact address for each (goes in your records, and
   optionally `--email` for certificate expiry notices).
2. Three providers (one per node) and an account at each, owned by its operator.
3. Three DNS names, for example `omi1.example.org`, `omi2.example.org`, `omi3.example.org`
   (different domains per operator is fine and more independent). Each needs an A record
   (and AAAA if the server has IPv6) pointing at its server.
4. SSH keys: each operator's public key installed when creating the server.
5. The release to deploy: a git tag (create it on the commit that passed CI) or a full commit hash.

No other secrets are needed. Node author keys are optional and only for publishing.

## Commands, per node

On each server, as an admin user with sudo (replace names):

```sh
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/openmodelindex/openmodelindex.git ~/omi-deploy
cd ~/omi-deploy && git checkout <TAG>
sudo sh deploy/bootstrap.sh --domain omi1.example.org --ref <TAG> \
  --peer wss://omi2.example.org --peer wss://omi3.example.org --email ops1@example.org
```

Node 2 uses `--domain omi2...` with peers 1 and 3; node 3 uses `--domain omi3...` with peers 1 and 2.
Run the same command again at any time to repair; it does not touch existing node data.
`--proxy none` skips Caddy (then use `deploy/nginx/omi.conf`).

Then check, on each node:

```sh
sudo sh /opt/omi/current/deploy/healthcheck.sh       # exit 0 OK, 1 warnings, 2 failures
sudo -u omi /opt/omi/current/bin/omi --home /var/lib/omi/node status
curl -H 'Accept: application/nostr+json' https://omi1.example.org/
```

Peers show `failed` until the other nodes exist; they are retried with backoff automatically.

### Layout on the server

| Path | Contents |
|---|---|
| `/opt/omi/releases/<commit>` | one installed release: owned by root, modes 755/644, no links. Built by `omi` in `/opt/omi/build` (staging), then copied in by root; a release that fails this check is rebuilt. The strfry build tree is not kept |
| `/opt/omi/current`, `/opt/omi/previous` | symlinks used by services and rollback |
| `/var/lib/omi/node` | node home: `omi.conf`, `policy.conf`, `peers.txt`, `db/`, `keys/`, `logs/` |
| `/var/lib/omi/backups` | daily snapshots |
| `/etc/default/omi` | settings for units and scripts |
| `/etc/systemd/system/omi-{relay,sync,web,backup}.service`, `omi-backup.timer` | system units running as `omi`, writable paths limited to `/var/lib/omi` |

## Peers

```sh
sudo -u omi /opt/omi/current/bin/omi --home /var/lib/omi/node peer add wss://omi4.example.org
sudo -u omi /opt/omi/current/bin/omi --home /var/lib/omi/node peer remove wss://omi4.example.org
```

The sync service rereads `peers.txt` each round. Each operator alone controls: their peer list,
`policy.conf` (allowed or blocked authors), removals (`omi remove`), sync interval, backups,
software release and server. No operator can push events past another node's checks.

## Backups, off-host copies and restore

`omi-backup.timer` writes one gzip snapshot plus manifest daily into `/var/lib/omi/backups` and
keeps 14 days (`OMI_BACKUP_KEEP_DAYS`, always at least 3). Run one now: `sudo systemctl start omi-backup`.
Snapshots contain only public signed events, never keys.

Off-host copy, from the operator's own machine (add the admin user to the `omi` group first:
`sudo usermod -aG omi <admin>`):

```sh
rsync -av admin@omi1.example.org:/var/lib/omi/backups/ ./omi1-backups/
```

Back up `/var/lib/omi/node/keys/author.key` separately and privately if the node publishes.

Restore (same or new server, after bootstrap.sh):

```sh
sudo -u omi /opt/omi/current/bin/omi --home /var/lib/omi/node import \
  /path/omi-snapshot-<time>.jsonl.gz --manifest /path/omi-snapshot-<time>.manifest.json
```

Syncing with peers also restores everything they have; a snapshot is needed only for events
no peer holds.

## Logs and retention

OPERATOR-PROFILE.md asks operators to minimize logs. What a deployed node keeps:

| Log | Where | Client IP addresses | Retention |
|---|---|---|---|
| strfry relay log | journal (`journalctl -u omi-relay`); under systemd `omi start --foreground` writes to stdout, not `logs/relay.log` | only 127.0.0.1, because every client arrives through Caddy and `realIpHeader` is empty | journal: 14 days (bootstrap.sh writes `/etc/systemd/journald.conf.d/omi-retention.conf`) |
| sync results | `/var/lib/omi/node/logs/sync.log` (peer URLs, counts) | none | rotated by omi at 10 MiB, one old copy |
| refused events | `/var/lib/omi/node/logs/rejected.log` | none | rotated at 1 MiB |
| search page | journal (`journalctl -u omi-web`) | off by default (`log_clients`) | bootstrap.sh writes `web.conf` with `access_log = false`, because request lines contain search terms |
| Caddy | journal (`journalctl -u caddy`): errors and certificate events only | no access log is configured | 14 days |
| SSH | journal / auth log | yes (unavoidable for SSH) | 14 days |

When running the relay without systemd (`omi start`), strfry writes `logs/relay.log`. `omi`
keeps it at most `[logs] retention_days` (default 7) as long as the sync loop runs
([privacy-and-security.md](docs/privacy-and-security.md#ip-addresses-and-logs)). For a stricter
schedule, or for `sync.log`, a logrotate rule, `/etc/logrotate.d/omi`:

```
/var/lib/omi/node/logs/relay.log /var/lib/omi/node/logs/sync.log {
    daily
    rotate 7
    maxage 14
    missingok
    notifempty
    compress
    copytruncate
    su omi omi
}
```

If you add a Caddy access log for debugging, give it a short life and remove it afterwards:

```
log {
    output file /var/log/caddy/omi-access.log {
        roll_keep 3
        roll_keep_for 72h
    }
}
```

## Upgrade and rollback

```sh
cd ~/omi-deploy && git fetch && git checkout <NEW_TAG>
sudo sh deploy/upgrade.sh --ref <NEW_TAG>     # snapshot, install, switch, restart, verify
sudo sh deploy/upgrade.sh --rollback          # back to the previous release
sudo sh deploy/upgrade.sh --list
```

If the relay does not answer within 30 s after an upgrade, the previous release is restored
automatically. strfry is rebuilt only when `node/VERSIONS` changes. If the strfry commit
changes, an older strfry may not open the newer database; then roll back by stopping the
relay, moving `db/` aside, and restoring the pre-upgrade snapshot.

## Optional: container

The container image (`node/Dockerfile`) with Docker Compose is the simpler, tested way to run one
node: [docs/run-a-node.md](docs/run-a-node.md). If you run the image with plain `docker run`
instead, publish its ports only on loopback and keep Caddy on the host.

## Automatic catalog import

The systemd install has no import timer, so a node set up with bootstrap.sh does not import
catalogs on its own. To turn it on, create a signing key once
(`sudo -u omi /opt/omi/current/bin/omi --home /var/lib/omi/node key new`) and run
`omi ingest run` with `OMI_INGEST=publish` from a timer or cron as the `omi` user. See
[Automatic catalog import](docs/operator-guide.md#automatic-catalog-import-optional).

## Local rehearsal

```sh
brew install caddy nginx      # or apt
STRFRY_BINARY=... NAK_BINARY=... sh deploy/test-local-topology.sh
```

## Hosting options and cost

Prices read from the providers' public pages on 2026-12-12 (excluding VAT; not verified by
purchase; check again before ordering). Pick three different providers, one per operator.

| Provider | Plan | vCPU / RAM / disk | Traffic | Price per month | Notes |
|---|---|---|---|---|---|
| OVHcloud | VPS-1 | 2 / 4 GB / 40 GB NVMe | unlimited, 500 Mbps | from $4.54 | cheapest fit found. [source](https://www.ovhcloud.com/en/vps/) |
| Hetzner | CPX22 (AMD) | 2 / 4 GB / 80 GB | 20 TB (EU) | EUR 16.99 (Helsinki), 19.99 (Nuremberg) | [source](https://www.hetzner.com/cloud/regular-performance/) |
| Hetzner | CX23 (x86) / CAX11 (ARM) | 2 / 4 GB / 40 GB | 20 TB | EUR 5.99 / 6.49 | listed "currently unavailable" on 2026-12-12. [source](https://www.hetzner.com/cloud/cost-optimized/) |
| DigitalOcean | Basic | 2 / 2 GB / 60 GB, or 2 / 4 GB / 80 GB | 3 TB / 4 TB | $18 / $24 | [source](https://www.digitalocean.com/pricing/droplets) |
| Akamai (Linode) | Shared | 1 / 2 GB / 50 GB, or 2 / 4 GB / 80 GB | 2 TB / 4 TB | $12 / $24 | [source](https://www.akamai.com/cloud/pricing/cpu) |
| Vultr | Regular | 1 / 2 GB / 55 GB, or 2 / 4 GB / 80 GB | 2 TB / 3 TB | $10 / $20 | official page refused automated reading; figures from search results quoting it, unverified. [source](https://www.vultr.com/pricing/) |
| BuyVM | KVM Slice 2048 | 1 / 2 GB / 40 GB | unmetered | $7 | page shows an out-of-stock banner. [source](https://buyvm.net/kvm-dedicated-server-slices/) |
| Oracle Cloud | Always Free Ampere A1 | up to 2 OCPU / 12 GB, 200 GB block | 10 TB out | $0 | not recommended: instances idle below 20% CPU, network and memory for 7 days may be reclaimed, and an OMI node is mostly idle. [source](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm) |
| Scaleway | | | | | pricing page refused automated reading; not compared |

Every listed plan is enough for the pilot (bandwidth needs are tiny: a full bootstrap of
100,000 events is a few hundred MB). 1 vCPU plans work but the strfry build takes longer.

Example: OVHcloud VPS-1 ($4.54) + Hetzner CPX22 (about $19) + DigitalOcean 2 GB ($18) is about
$42 per month for three nodes, plus a domain per operator (typically $10 to $20 per year).
A cheaper mix (OVHcloud, Akamai 2 GB, Vultr 2 GB) is about $27 per month.

## Simplest option: Docker Compose

One node on any Docker host, including the first public node: [docs/run-a-node.md](docs/run-a-node.md).
The rest of this page is the systemd install without Docker.

## Checklist

- [x] CI deploy workflow green (bootstrap.sh, systemd hardening, Dockerfile)
- [x] release tag created on a commit with green CI (v0.2.6)
- [ ] three operators, providers, DNS names, SSH keys decided
- [ ] DNS A/AAAA records point at each server
- [ ] bootstrap.sh run on each node with the other two as peers
- [ ] healthcheck.sh exits 0 on all three (after the first sync round)
- [ ] each operator copies a snapshot off-host
- [ ] provider firewall (if any) allows 22, 80, 443 only
