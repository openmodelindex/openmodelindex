# Support the Network

The best way to support Open Model Index is to **run an independent node**. Every node keeps a
full copy of the index and shares it with the others, so the index survives even if any one node,
or this website, disappears. It takes a few minutes, costs as little as a small VPS, and needs no
special knowledge.

## Easiest: ask your AI agent

If you use Claude Code, Codex or another AI agent that can work on a server, give it this prompt:

```text
Set up an Open Model Index node for me by following https://openmodelindex.org/agent.md exactly. Ask me before spending money, changing anything already running on a server, opening network ports or changing DNS. When it is running, show me how you verified it.
```

The agent follows the [deployment guide for agents](agent.md). It checks your server, tells you
which DNS records to create, asks before anything that costs money or changes your system, starts
the node and proves that it works.

## One click on a Hostinger VPS

[Deploy on Hostinger](https://www.hostinger.com/docker-hosting?compose_url=https://raw.githubusercontent.com/openmodelindex/openmodelindex/main/deploy/compose/docker-compose.yml)
creates a VPS that runs a node. You choose and pay for the plan on Hostinger's site. The node then
answers at the server's address; to give it your own domain with HTTPS, follow
[the Hostinger walkthrough](hostinger.md) or ask your agent. Other providers: [hosting-providers.md](hosting-providers.md).

## Two commands on any server with Docker

```sh
curl -fsSLO https://github.com/openmodelindex/openmodelindex/releases/latest/download/docker-compose.yml
docker compose up -d
```

Details, HTTPS and settings: [Run a node](run-a-node.md).

## Other ways to help

- **Keep a copy.** Every node offers its whole index as one download (the "Download this index"
  link on any node, for example https://piraitebay.com/snapshot). Keep it, or share it by BitTorrent
  or IPFS.
- **Add good records.** Listings of openly redistributable models, with accurate licence and file
  information: [Submitting records](submitting-records.md).
- **Write code or docs.** https://github.com/openmodelindex/openmodelindex

## Donations

Open Model Index itself takes no money and has no central account. Node operators may accept
donations to pay for their own servers, and each decides that for themselves. The operator of
https://piraitebay.com, the first public node, lists addresses at
https://piraitebay.com/support. Running a node of your own helps the network more.
