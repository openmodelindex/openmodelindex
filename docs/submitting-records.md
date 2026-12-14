# Submitting records: listings, labels, corrections and withdrawals

This guide shows how to add a model to an OMI node, how to comment on other people's
listings, and how to fix or withdraw your own. The field reference is
[metadata-format.md](metadata-format.md).

In the pilot there is no public submission form. You publish to your own node with the
`omi` command, and your record spreads to the nodes that sync with yours and accept it.
Other operators decide whether to keep it.

## Before you list a model

Ask yourself:

1. **What does the license say, and what does your node accept?** Record the publisher's
   declared license accurately. A listing is not permission to share copies. Automatic
   import can admit restrictive or unknown licenses under its
   [metadata admission rules](../catalog/ADMISSION.md). Operators may choose stricter local
   rules; the redistribution-only [listing policy](listing-policy.md) is a proposal,
   not a protocol-wide prohibition.
2. **Do you know exactly which files you are describing?** A listing describes one
   concrete package. A different quantization, format or set of config files is a
   different listing.
3. **Do you have a real locator?** A torrent infohash, an IPFS CID or an HTTPS download
   for that exact package. Do not make one up. If you only know the upstream page, you do
   not yet have a listing.
4. **Do you have the digests?** SHA-256 of each file is optional but makes the listing
   much more useful: it lets people and nodes find related packages and check downloads.
   Compute it with `sha256sum FILE` (Linux) or `shasum -a 256 FILE` (macOS) on files you
   already have. OMI never downloads files for you.

## 1. Set up a signing key

```sh
omi key new          # creates keys/author.key and prints your public key
omi key show         # prints the public key again later
```

Your public key (64 hex characters) is how others recognize your records. Your secret key
is in `keys/author.key`. Back it up privately: if you lose it you cannot correct or
withdraw your records; if someone copies it they can publish as you.

To use a key you already have (64 hex characters, not `nsec`):

```sh
omi key import < my-secret-key.txt
```

## 2. Write a template

Copy the closest example and edit it:

| You have | Start from |
|---|---|
| a torrent with a v1 or hybrid infohash | [../node/examples/listing-torrent.json](../node/examples/listing-torrent.json) or [examples/listing-minimal-torrent.json](examples/listing-minimal-torrent.json) |
| an IPFS CID for the whole package | [../node/examples/listing-ipfs.json](../node/examples/listing-ipfs.json) |
| a BitTorrent v2-only torrent | [examples/listing-v2-torrent.json](examples/listing-v2-torrent.json) |
| only a direct HTTPS download | [examples/listing-https-only.json](examples/listing-https-only.json) |
| a GGUF or other quantized build | [examples/listing-gguf-quantized.json](examples/listing-gguf-quantized.json) |
| hundreds of files | [examples/listing-external-manifest.json](examples/listing-external-manifest.json) |

```sh
cp docs/examples/listing-minimal-torrent.json my-listing.json
$EDITOR my-listing.json
```

Rules that most often trip people up:

- every value is a string, including sizes: `["size", "1049088"]`, not `1049088`;
- hex is lowercase;
- URLs are `https://`;
- `size` is the total of the whole package in bytes;
- if you add `["files_complete","true"]`, every file needs a digest and the file sizes
  must add up exactly to `size`;
- do not include `id`, `pubkey` or `sig`; `created_at` is optional.

The description (`content`) is plain text. Say what the package is and anything a
downloader should know. Do not paste HTML or Markdown expecting it to render.

## 3. Validate

```sh
omi validate --template my-listing.json
```

This needs no running node. A good template prints `1 checked, 0 invalid`. A bad one lists
every problem and exits with status 2:

```
line 1: INVALID: missing required tag 'publisher'; missing required tag 'r'; ...; kind 2003 requires exactly one x (v1 infohash) tag
1 checked, 1 invalid
```

## 4. Preview, then publish

```sh
omi publish my-listing.json --dry-run    # signs and prints the record, stores nothing
omi publish my-listing.json
```

```
published 28ecbe8bd7493ee52664f1997e701fcc167c71d9627e0f3b5d887031ddb3bcb6 (kind 2003)
```

Keep the id: you need it to label, correct or withdraw the listing. You can also find it
later with `omi search --author $(omi key show)`.

The relay must be running (`omi start`). The record is now on your node; peers receive it
on the next sync (`omi sync`, or automatically if the sync loop is running).

Publishing the same template again creates a second record with a new timestamp. To make
re-publishing harmless, put a fixed `"created_at": 1797000000` (Unix seconds) in the
template.

### Many records at once

Put one template per line in a file (JSON Lines) and publish the file. Each line is
checked and reported separately; the exit status is 2 if any line failed.

```sh
omi validate --template batch.jsonl
omi publish batch.jsonl
```

## 5. Labels: commenting on a listing

Labels are how you say something about a listing, yours or anyone's: that you verified it,
that a download works, that you found a problem. Copy the matching example, replace
`aaaa...aaaa` with the listing id, set `observed_at` to when you checked, describe the
method, and publish like any other template.

```sh
cp docs/examples/label-locator-availability.json avail.json
$EDITOR avail.json        # target id, locator, observed_at, method, content
omi validate --template avail.json
omi publish avail.json
```

Be precise in `method`: "downloaded the complete torrent with qBittorrent 5.0 and checked
every piece" is useful; "works" is not. Readers judge a label by who wrote it and how they
checked.

Available claims and what they mean: [metadata-format.md, section 5](metadata-format.md#5-labels-kind-1985).

## 6. Correcting a listing

You cannot edit a signed record. Publish a corrected listing that points at the old one:

```sh
cp my-listing.json fixed.json
$EDITOR fixed.json
# add this tag, with the id of the listing being corrected:
#   ["e", "<old listing id>", "", "supersedes"]
omi validate --template fixed.json
omi publish fixed.json
```

Full example: [examples/correction.json](examples/correction.json).

Only a correction signed by the same key as the original counts. `omi show <new id>` prints
`supersedes <old id>`; a supersedes tag from a different author is shown as ignored.

In the pilot, `omi search` still lists the old listing too. Readers see both, which is
intended: the history stays visible.

## 7. Withdrawing a listing

If a listing should no longer be used (wrong files, license problem, published by
mistake):

```sh
cp docs/examples/label-withdrawn.json withdraw.json
$EDITOR withdraw.json      # set the e tag to your listing id, explain in content
omi publish withdraw.json
```

Rules: claim `withdrawn`, result `confirmed`, exactly one target, and signed by the
listing's author. A withdrawal label from anyone else is shown with "(not by the listing
author: no effect)".

A withdrawal does not delete anything. Every node that has the listing keeps it until its
operator decides otherwise; the withdrawal tells them and their users that you no longer
stand behind it. If you need a record removed from a specific node (for example because it
contains personal information), contact that node's operator: they can remove it locally
with `omi remove`. See [listing-policy.md](listing-policy.md).

Nostr deletion requests (kind 5) and expiration tags are refused by OMI nodes, on purpose:
no one can erase records from other people's nodes.

## 8. Checking that it arrived elsewhere

On another node that syncs with yours:

```sh
omi sync
omi show <id>
```

If it is missing there, that node may have refused it. Its operator can check
`logs/rejected.log` for the id. See [troubleshooting.md](troubleshooting.md).

## Importing many records from existing catalogs

Optional [automatic catalog import](operator-guide.md#automatic-catalog-import-optional)
can publish eligible packages from 6529 and OpenFace without routine manual review.
Import is off by default. Pirate Face and NostrFace are not active publishing sources;
their access or catalog-permission questions remain unresolved.
Imported listings are signed by the importing operator's key, not the model publisher's.
Upstream metadata checks are not checks of the bytes served by download sources.
See the [admission rules](../catalog/ADMISSION.md) and [source data notes](../catalog/).
