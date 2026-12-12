# Morning handoff: parallel development sprint (2026-12-12)

## Executive summary

The sprint produced a hardened reference node, a working search interface, metadata importers with
a small permitted catalog, Linux CI on amd64 and arm64, a deployment kit for three independent nodes,
standards findings with draft upstream proposals, and operator documentation with a static site.
Everything is on `main` (no other branches; all work was integrated). Nothing has been deployed, no
infrastructure was purchased, and nothing was sent to public relays or submitted upstream.

The node is ready for a private deployment once the hosting approach is chosen and the remaining CI
job for the server setup scripts is green. Domains are already bought. Hosting is deliberately still
open, to avoid single points of failure; see "Dependencies to weigh" below. Public launch is
blocked by two items: registering the provisional listing kind 7864, and a decision on public listing
policy.

At the time of writing, one CI job group is still running: the Linux tests of `deploy/bootstrap.sh`
(real root, systemd, upgrade and rollback) on throwaway GitHub runners. Its result is not included
below. Check: https://github.com/openmodelindex/openmodelindex/actions

## What was completed

| Workstream | Result | Main paths |
|---|---|---|
| 1 Linux and CI | GitHub Actions on Linux amd64 and arm64 (real arm64 runners) and macOS: clean installs on 8 images, unit tests on Python 3.8 to 3.14, conformance, systemd, scale 10k/100k, memory-limited builds and operation, security tests, Docker image, server setup scripts | `.github/workflows/`, `node/TESTING.md` |
| 2 Security and reliability | About 25 issues found and fixed, each with a regression test (see `node/PILOT-NOTES.md` section 14). Spec clarifications applied to PROTOCOL.md, SCHEMA.md, OPERATOR-PROFILE.md, each marked "clarification" | `node/lib/`, `node/tests/test_security.py`, `node/tests/security/` |
| 3 Deployment | Server bootstrap, hardened systemd units, Caddy and nginx configs, backups, health checks, upgrade and rollback, Docker image, three-host rehearsal, hosting price comparison | `DEPLOYMENT.md`, `deploy/`, `node/Dockerfile` |
| 4 Importers and catalog | OpenFace and 6529 AI importer (dry run, validation, deduplication, corrections, summaries). 27 permissive listings plus 45 labels in `catalog/initial`; 6 conditional licenses held in `catalog/review` | `node/importers/`, `catalog/` |
| 5 Search interface | Read-only web search on a rebuildable SQLite index, `omi serve`, optional pirAItebay brand; works without JavaScript; no third-party assets or tracking | `node/lib/omi_web.py`, `node/web/` |
| 6 Standards | Status of every open question with sources, the shortest path to a stable profile, unsubmitted drafts (kind 7864 registration, NIP-35 and NIP-73 amendments, khatru issue, NIP-66 discovery, snapshot distribution) | `standards/` |
| 7 Documentation | Quickstart, operator guide, plain-language overview, troubleshooting, joining and starting networks, record submission, metadata format with validated examples, privacy and security, listing policy proposal, static site | `QUICKSTART.md`, `docs/`, `docs/site/` |
| Lead | `omi serve`; TLS certificate verification before sync; end-to-end integration test; README and ROADMAP updates; this handoff | `node/tests/integration.sh` |

## What was tested and the results

Experimentally verified by actual runs:

| Test | Where | Result |
|---|---|---|
| Unit tests (validator, security, web, importers) | macOS | all pass (98 in the main suite, plus 27 importer tests) |
| Conformance suite on the installed package | macOS and Linux CI amd64/arm64 | 70/70 macOS (Agent 1); 62/62 in CI before the newest checks were added |
| End-to-end integration (clean clone, install, 3 nodes, catalog, replication, web search, disconnect, destroy original node, bootstrap from survivor, snapshot restore, web without original node, no central infrastructure) | macOS | 30/30 (`node/tests/last-integration-run.txt`) |
| Three-host topology over `wss://` through Caddy with TLS, 20,000 events, interrupted and frozen peers, node loss, new node, backup and restore, upgrade and rollback without systemd, nginx, wrong certificate refused | macOS | 43/43 |
| Scale 10,000 and 100,000 records, complete ID sets equal | macOS and CI amd64/arm64 | pass; 100k import about 2 min, empty-node bootstrap about 1 min, 1% divergence sync about 1 s |
| Clean installs from source on Ubuntu 22.04/24.04 and Debian 12/13 | CI amd64/arm64 | pass |
| systemd user units (start, crash restart, persistence) | CI amd64/arm64 | pass |
| Constrained resources | CI | building strfry needs 2 GiB (1 GiB is killed); running works at 256 and 512 MiB |
| Docker image build and run | CI amd64/arm64 | pass |
| Importer two-node test (publish catalog, rerun creates no duplicates, replication) | macOS | 11/11 |
| Search interface against a real relay | macOS | 27/27 |
| Existing torrent clients (dtan, noStrudel, Lighthouse) | parsing code ported and run on fixtures, not the real clients | OMI kind 2003 listings display with a working magnet |

Documented or written but not yet verified:

- `deploy/bootstrap.sh` as root on a real Linux server with systemd hardening, upgrade and rollback:
  CI job still running at the time of writing.
- Separately administered internet hosts (all multi-node tests used loopback or simulated hosts).
- A real Raspberry Pi (arm64 CI runners stand in; 32-bit ARM is not supported).
- Real BitTorrent or IPFS tools checking snapshot hash reproducibility.
- Infohashes, CIDs and weight bytes in the catalog: the importer checks declared hashes against
  Hugging Face metadata only and downloads no weights.

## Outstanding bugs and security concerns

- **strfry does not verify TLS certificates** when syncing. Mitigated: `omi` now verifies each
  `wss://` peer's certificate and hostname before syncing and refuses on failure (tested). A small
  gap remains because the check and strfry's connection are separate; the full fix belongs upstream.
- **Forged log lines:** a malicious peer can inject newlines into text strfry logs and so confuse
  omi's reading of the sync output for that peer. Worst case is a wrong sync status for that peer's
  data; no event is admitted or lost. A full fix needs structured output from strfry.
- **IP addresses:** strfry logs client IPs. omi enforces retention (default 7 days, configurable);
  under systemd, journald retention applies (bootstrap sets 14 days).
- **khatru** silently truncates large syncs; it is not certified as a compatible relay.
- **Generic Nostr clients** ignore OMI withdrawals and corrections, so withdrawn listings still
  show outside OMI software.
- **Search index at startup:** results are empty for a few seconds after the web server starts,
  while the index builds.

## Architecture or specification changes

No architectural changes. strfry remains the authoritative store; the search index is a deletable
projection; no node is privileged.

Clarifications applied to the specs (marked "clarification" in the files): sync outcome names and
concurrent arrivals; failed local writes are failures, not policy rejections; withdrawal and
correction targets need not be present at admission; control and bidi characters are rejected;
CIDv0 is converted only when publishing; limits are published in NIP-11 or documentation; relay
logs with IPs need enforced retention; `btmh:`/`ipfs:` spelling.

Proposed but not applied (normative, need a decision): items S1, S2, S4 (relay hint), S5, S6, O1
and O2 in `standards/proposed-schema-changes.md`. O2 (sorted, reproducible snapshots) is already
implemented.

## Current deployment readiness

Ready for a private three-node deployment, pending:

1. the server setup scripts CI job going green;
2. a release tag on a commit with green CI;
3. the decisions listed below.

Not ready for public launch (see the last section).

## Commits and branches

All work is on `main`; there are no other branches. Key commits from this sprint:

- Node hardening: 679f71c. TLS check: 6c199ff. `omi serve`: 148e33b. Integration test: 2b40240.
- Search interface: 4e53669, 419aac3, 18a4d92.
- Importers and catalog: d221a8c, 8fb4447, ed69453.
- Deployment kit: 2565344, 5ec6dcb, a60f891, c1fd564, e480e12, 4ac0add, bb3fad2.
- Standards: 427371d, bb69e50.
- Docs: 6663c66, 6053090, 1764e01, 331dd6a, ec956b6.
- CI: e1632a6, d80947e, bc4c028, a138f3a and later.

Full history: `git log --oneline 5c3141a..main`.

## Running the search interface locally

```sh
sh node/install.sh --link-dir ~/.local/bin      # or reuse binaries: --strfry-binary PATH --nak-binary PATH
omi init && omi start
omi key new && omi publish catalog/initial/listings.jsonl
omi serve                                        # http://127.0.0.1:8077/
```

Demo with sample data and the pirAItebay brand:
`OMI_STRFRY=<strfry> OMI_NAK=<nak> sh node/web/demo.sh --brand node/web/brands/piraitebay.conf`,
then open http://127.0.0.1:18580/.

## Dependencies to weigh when choosing hosting

The node design has no central service: any node can be lost and rebuilt from peers or a snapshot.
The deployment kit, as written, still relies on these outside services. None is needed once a node
runs, but each affects installing, renewing or recovering nodes:

| Dependency | Used for | Impact if unavailable | Ways to remove or spread it |
|---|---|---|---|
| GitHub (`--repo` default) | `bootstrap.sh` and upgrades fetch the code | no new installs or upgrades; running nodes unaffected | `--repo` accepts any git URL: mirror the repository elsewhere (another forge, a node operator's server) and point some nodes there |
| Caddy apt repository (Cloudsmith) | installing Caddy | no new installs with Caddy | Debian's own `caddy` package, or `--proxy none` with nginx from the distribution (`deploy/nginx/omi.conf`) |
| ACME certificate authority (Let's Encrypt, with ZeroSSL as Caddy's fallback) | TLS certificates and renewal | renewals fail after about 60 days without either CA | Caddy already tries two CAs; nodes can also use different CAs from each other |
| Debian/Ubuntu package mirrors | build tools, updates | no new installs | many independent mirrors exist; servers can use different ones |
| Domain registrar and DNS host, per node | reaching that node by name | only that node becomes unreachable | already spread if each node's domain uses a different registrar and DNS provider |
| Hosting provider, per node | the server itself | only that node is lost; rebuild from peers or a snapshot | one provider (and ideally one jurisdiction) per node |
| Snapshot copies | recovery if every node is lost | full loss only if all nodes and all copies are gone | each operator keeps off-host copies in a different place; snapshots can also be shared over BitTorrent or IPFS (`standards/drafts/snapshot-distribution.md`) |

The pinned strfry and nak sources are fetched from GitHub at install time. To remove that dependency,
keep a copy of the pinned sources or binaries (checksums are in `node/VERSIONS`) alongside each
operator's snapshots.

## Recommended initial production topology

Three nodes, each run by a different operator on a different provider and domain, in a full mesh
(each peers with the other two). Each runs the relay, the sync service, the search page and daily
snapshots behind Caddy with automatic TLS. No node is privileged; any node can be lost and rebuilt
from the others or from a snapshot. Details: `DEPLOYMENT.md`.

## Estimated infrastructure costs

Each node needs 2 vCPU, 2 to 4 GB RAM and 40 GB disk. Prices were read from public pages on
2026-12-12; nothing was purchased. These are examples only; the hosting approach is still undecided.

- A mix such as OVHcloud VPS-1 ($4.54) + Hetzner CPX22 (about $19) + DigitalOcean 2 GB ($18) costs
  about $42 per month for three nodes.
- A cheaper mix costs about $27 per month.
- Domains are already bought.

Bandwidth needs are small.

## Exact deployment steps, in order

1. Confirm the server setup CI job is green; create a release tag on that commit.
2. Choose the hosting approach and operators (below). The domains already exist.
3. Create three servers (Debian 13 recommended, or Debian 12, Ubuntu 24.04/26.04).
4. Point each DNS name (A, and AAAA if IPv6) at its server.
5. On each server:
   ```sh
   sudo apt-get update && sudo apt-get install -y git
   git clone https://github.com/openmodelindex/openmodelindex.git ~/omi-deploy
   cd ~/omi-deploy && git checkout <TAG>
   sudo sh deploy/bootstrap.sh --domain omi1.example.org --ref <TAG> \
     --peer wss://omi2.example.org --peer wss://omi3.example.org --email ops1@example.org
   ```
   (node 2 and node 3 use their own domain and the other two as peers)
6. On each server: `sudo sh /opt/omi/current/deploy/healthcheck.sh` exits 0 after the first sync round.
7. Publish the initial catalog from one node:
   `sudo -u omi /opt/omi/current/bin/omi --home /var/lib/omi/node publish catalog/initial/listings.jsonl`
   (after `omi key new`); confirm it appears on the other two.
8. Each operator copies a snapshot off-host (`DEPLOYMENT.md`, backups section).

## Decisions or credentials required from Sean

1. The hosting approach (still under discussion), weighing the dependencies listed above.
2. Who operates each node, with a contact address.
3. Which of the already-bought domains each node uses, and the A/AAAA records pointing at it.
4. SSH public keys for each operator.
5. Which commit or tag to release.
6. Public listing policy (`docs/listing-policy.md`, a proposal with "Decision needed" items).
7. Whether and when to submit the upstream drafts in `standards/drafts/`. Nothing has been submitted.
8. OpenFace catalog data has no stated license. Ask OpenFace for an explicit license before bulk
   import. The initial catalog takes license, file and hash facts from Hugging Face and only the
   torrent identifiers from OpenFace.
9. The normative spec proposals in `standards/proposed-schema-changes.md`.

No other secrets are needed.

## What prevents a public launch

- **Kind 7864 is unregistered.** It must be registered (draft in
  `standards/drafts/kind-7864-package-listing.md`) before any 7864 event goes to relays OMI does not
  run. Kind 2003 listings are already compatible with existing torrent clients.
- **Public listing and removal policy** is still a proposal.
- **No real internet deployment test yet.** Multi-host behavior has been verified only on loopback
  and simulated hosts.
- **Legal review** of redistribution policy and erasure requests (NIP-62) is not done.
