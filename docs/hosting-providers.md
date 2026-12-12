# Hosting providers

An OMI node runs anywhere Docker runs. This page compares ways to get a server, by how much you
have to do yourself. Prices are set by the providers; OMI has no arrangement with any of them.
Checked December 2026.

What a node needs: Linux on amd64 or arm64, 1 GB RAM (2 GB comfortable), about 10 GB disk, a public
IPv4 address, inbound TCP 80 and 443, and persistent disk.

## One click from the OMI Compose file

| Provider | How | Steps left for you | Status |
|---|---|---|---|
| **Hostinger VPS** | [Deploy on Hostinger](https://www.hostinger.com/docker-hosting?compose_url=https://raw.githubusercontent.com/openmodelindex/openmodelindex/main/deploy/compose/docker-compose.yml), Hostinger's documented `compose_url` link | Choose and pay for a VPS plan. Optional: DNS records and `OMI_DOMAIN` for HTTPS ([walkthrough](hostinger.md)). | Link format checked against Hostinger's documentation and resolves; the Compose file and image it uses are public and tested on amd64 and arm64. The first public node, piraitebay.com, runs on a Hostinger VPS. The checkout screens themselves need a Hostinger account and were not scripted. |

No other provider found offers a link that starts a stack straight from a public Compose URL.

## A VPS with Docker preinstalled, then two commands

Many providers sell a VPS with Docker already installed ("Docker" or "Docker CE" image). After
creating it, connect over SSH and run the two commands from [Run a node](run-a-node.md), or let
your AI agent do it with [agent.md](agent.md).

| Provider | Docker image | Steps left for you |
|---|---|---|
| DigitalOcean | Marketplace "Docker" Droplet | create the Droplet, SSH in, two commands |
| Hetzner Cloud | "Docker CE" app image | create the server, SSH in, two commands |
| Vultr, Linode (Akamai), OVHcloud | Docker marketplace or app images | same |
| Any Debian or Ubuntu VPS | install Docker first (`curl -fsSL https://get.docker.com \| sh`) | one more command |

## Server panels that accept a Compose file

If you already run Coolify, Dokploy, CapRover or Portainer, create a Docker Compose application
from `https://github.com/openmodelindex/openmodelindex/releases/latest/download/docker-compose.yml`.
These panels usually run their own proxy on ports 80 and 443; then set `OMI_HTTP_PORT` and
`OMI_HTTPS_PORT` to free ports and route a domain to the node through the panel's proxy. Not tested.

## Not suitable yet

Container platforms such as Render, Railway, Koyeb, Fly.io and DigitalOcean App Platform run one
container behind their own HTTPS proxy, and some charge separately for persistent disk. The OMI stack
is two containers (the node and Caddy) with its own HTTPS, so it does not fit them as it is. A
single-container mode for these platforms is possible future work.
