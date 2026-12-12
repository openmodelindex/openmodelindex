# OMI quickstart

This takes you from nothing to two Open Model Index nodes on your own computer that
exchange a record, in about five minutes of typing. Everything stays on your machine:
nothing is published to the internet and no model files are downloaded.

**Just want to run a node?** With Docker it is two commands; see
[docs/run-a-node.md](docs/run-a-node.md). This page is the hands-on tour without Docker.

What OMI is, in plain words: [docs/what-is-omi.md](docs/what-is-omi.md).
The full operator guide: [docs/operator-guide.md](docs/operator-guide.md).

Status: private pilot (schema draft 0.2). Do not run it as a public service yet.

## Honest timing

Measured on an Apple M-series laptop while writing this page:

| Step | Time |
|---|---|
| Install build dependencies (Homebrew or apt) | 1 to 10 minutes, depends on what you already have |
| Install OMI, building strfry from source | 50 seconds on that laptop; several minutes on a small server |
| Install OMI, reusing an existing strfry and nak | 2 seconds |
| Everything after installing (steps 2 to 7 below) | under 10 seconds of computer time |

The slow part is compiling strfry, the relay program OMI uses. There is no prebuilt
strfry release to download yet, so the first install must compile it once. After that,
reinstalling or installing on another machine of the same kind can reuse the binary
(step 1, path B).

## 0. Prerequisites

You need `git`, `python3` (3.8 or newer) and a terminal.

To build strfry you also need its build tools:

- **macOS** (with [Homebrew](https://brew.sh)):

  ```sh
  brew install pkg-config libtool openssl zlib lmdb flatbuffers secp256k1 zstd libuv perl
  ```

- **Debian, Ubuntu or Raspberry Pi OS (64-bit)**: after getting the code (below), run
  `sh node/scripts/deps-debian.sh`. It prints the exact `apt-get` command; run that, or
  `sudo sh node/scripts/deps-debian.sh --install` to do both at once.

Get the code:

```sh
git clone https://github.com/openmodelindex/openmodelindex
cd openmodelindex
```

All commands below are run from this `openmodelindex` folder.

## 1. Install

Everything goes into `~/.local/omi`. Nothing is installed system-wide and `sudo` is never
used.

**Path A, first install (builds strfry):**

```sh
sh node/install.sh --link-dir ~/.local/bin
```

You will see `building strfry ... (several minutes ...)`. If it fails, the last lines of
the build log it names usually say which library is missing.

**Path B, you already have strfry and nak** (for example from an earlier install at
`~/.local/omi/bin`, or built by someone you trust at the pinned versions in
[node/VERSIONS](node/VERSIONS)):

```sh
sh node/install.sh --link-dir ~/.local/bin \
  --strfry-binary /path/to/strfry --nak-binary /path/to/nak
```

The installer refuses binaries that are not the pinned versions.

Then check:

```sh
export PATH="$HOME/.local/bin:$PATH"   # if ~/.local/bin is not already on your PATH
omi --version
```

Expected: `omi 0.2.0-pilot`.

## 2. Create and start your first node

We use a separate folder for this tryout so it does not touch a real node later. Your
node's settings, database and keys all live in that one folder.

```sh
export OMI_HOME=~/omi-quickstart/a
omi init --name quickstart-a --port 7777
omi key new
omi start
omi doctor
```

Expected (abbreviated):

```
Initialized OMI node in /home/you/omi-quickstart/a (relay ws://127.0.0.1:7777)
author pubkey: 16bb3e6e...
relay started (pid 12345) on ws://127.0.0.1:7777
ok    strfry found ...
...
ok    relay answers NIP-11  (nips [1, 11, 77])
```

`omi key new` made a signing key for you in `~/omi-quickstart/a/keys/`. It is how other
people can tell that records came from you. Keep it private.

If port 7777 is already used by something else, pick another number for `--port` in both
places it appears in this guide (and see
[docs/troubleshooting.md](docs/troubleshooting.md)).

## 3. Publish a record

The repository includes a synthetic example listing (not a real model). Check it, then
publish it to your node:

```sh
omi validate --template node/examples/listing-torrent.json
omi publish node/examples/listing-torrent.json
omi search tiny
```

Expected:

```
1 checked, 0 invalid
published 28ecbe8b... (kind 2003)
28ecbe8bd749  [2003]  Example Tiny Model 1B (synthetic)  safetensors  license Apache-2.0  1.0 MB  by 16bb3e6e  2026-12-12
    magnet:?xt=urn:btih:1111111111111111111111111111111111111111&xt=urn:btmh:1220...
1 result(s)
```

Your ids and keys will differ. The magnet link is built from the record; nothing was
downloaded.

## 4. Start a second node and connect them

```sh
export OMI_HOME=~/omi-quickstart/b
omi init --name quickstart-b --port 7778
omi start
omi peer add ws://127.0.0.1:7777
omi sync
omi search tiny
```

Expected:

```
added peer ws://127.0.0.1:7777
ws://127.0.0.1:7777                      complete have 0 need 1, added 1
28ecbe8bd749  [2003]  Example Tiny Model 1B (synthetic)  ...
1 result(s)
```

Node B fetched the record from node A and checked its signature and format before storing
it. Sync works in both directions: anything B had that A lacked went to A as well.

## 5. Look at a record

Use the first 8 or more characters of the id from `omi search`:

```sh
omi show 28ecbe8b
```

This prints the signed record, its download locators, labels about it, and related
listings.

## 6. Back it up

```sh
omi export --gzip
```

This writes a snapshot (every record, one per line) and a manifest with its checksum into
`~/omi-quickstart/b/snapshots/`. A snapshot can restore a node anywhere with
`omi import FILE --manifest MANIFEST`.

## 7. Clean up

```sh
OMI_HOME=~/omi-quickstart/a omi stop
OMI_HOME=~/omi-quickstart/b omi stop
rm -rf ~/omi-quickstart
unset OMI_HOME
```

The installed programs stay in `~/.local/omi` for when you set up a real node. To remove
them too: `rm -rf ~/.local/omi ~/.local/bin/omi`.

## Next steps

- Run a real node: [docs/operator-guide.md](docs/operator-guide.md)
- Connect to other people's nodes: [docs/joining-a-network.md](docs/joining-a-network.md)
- Start a network with friends: [docs/starting-an-independent-network.md](docs/starting-an-independent-network.md)
- List a real model: [docs/submitting-records.md](docs/submitting-records.md)
- Something went wrong: [docs/troubleshooting.md](docs/troubleshooting.md)
- What your node stores and shows: [docs/privacy-and-security.md](docs/privacy-and-security.md)
