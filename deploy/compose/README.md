# OMI node with Docker Compose

`docker-compose.yml` here is a complete OMI node in one file: the node (relay, sync,
search page, scheduled snapshots) and Caddy in front of it for HTTPS. It needs no
repository checkout and no other files.

```sh
curl -fsSLO https://raw.githubusercontent.com/openmodelindex/openmodelindex/main/deploy/compose/docker-compose.yml
docker compose up -d
```

Instructions, settings and everyday commands: [docs/run-a-node.md](../../docs/run-a-node.md).
Hostinger walkthrough: [docs/hostinger.md](../../docs/hostinger.md).

[![Deploy on Hostinger](https://assets.hostinger.com/vps/deploy.svg)](https://www.hostinger.com/docker-hosting?compose_url=https://raw.githubusercontent.com/openmodelindex/openmodelindex/main/deploy/compose/docker-compose.yml)

Notes for maintainers:

- The file uses `image:` only (no `build:`), so one-click hosts that fetch only this file
  can run it. CI (`.github/workflows/compose-test.yml`) builds the image locally and
  runs this file against it on amd64 and arm64.
- Caddy's configuration is written inline by its `command:`. In that block `$$` is a
  literal `$` for the shell; Compose would otherwise substitute it.
- Each GitHub release attaches a copy of this file whose image default is pinned by digest.
