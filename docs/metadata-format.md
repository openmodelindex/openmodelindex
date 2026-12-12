# OMI record format (pilot draft 0.2), explained with examples

This page explains the record format defined in [../SCHEMA.md](../SCHEMA.md) for people
who need to write or read records. SCHEMA.md is the authority; where this page and
SCHEMA.md differ, SCHEMA.md wins and this page has a bug.

Every example below is a file in [examples/](examples/) or
[../node/examples/](../node/examples/) and passes:

```sh
node/bin/omi validate --template docs/examples/<file>.json
```

`omi validate` needs no installed node and no network, so you can check templates from a
plain checkout.

## 1. Records are signed Nostr events

A record is a [Nostr NIP-01](https://github.com/nostr-protocol/nips/blob/master/01.md)
event: a JSON object with these fields.

| Field | Meaning | Who fills it in |
|---|---|---|
| `kind` | which type of record (2003, 7864 or 1985) | you |
| `content` | plain-text description, may be empty, at most 4 KiB | you |
| `tags` | list of lists of strings; the actual metadata | you |
| `created_at` | Unix time in seconds | you, or `omi publish` uses the current time |
| `pubkey` | the author's public key (64 hex) | `omi publish` |
| `id` | SHA-256 of the serialized event (64 hex) | `omi publish` |
| `sig` | Schnorr signature over the id | `omi publish` |

A **template** is a record without `id`, `pubkey` and `sig`. You write templates; `omi
publish` signs them. Once signed, a record can never be changed: any change produces a
different id. To fix a mistake you publish a new record (section 6).

The `id` identifies a statement, not a model. The `pubkey` identifies who made the
statement, which is not necessarily the model's publisher.

## 2. Three kinds of record

| Kind | Name | Use it when |
|---|---|---|
| 2003 | torrent listing | the package has a BitTorrent v1 infohash (v1-only or hybrid torrent). Compatible with [NIP-35](https://github.com/nostr-protocol/nips/blob/master/35.md) |
| 7864 | listing without v1 torrent | the package is on IPFS, a v2-only torrent, or a direct HTTPS download. This kind number is provisional and not registered |
| 1985 | label | a statement about another record: verification, warning, withdrawal. [NIP-32](https://github.com/nostr-protocol/nips/blob/master/32.md) label |

Both listing kinds have the same fields. Only the presence of a v1 infohash decides the
kind. Never invent an infohash to use kind 2003.

Every record must carry exactly one `["t","omi-v0.2"]` tag (the profile marker).

## 3. Listings: what to describe

A listing describes one **package**: a concrete set of files (for example "the Q4_K_M GGUF
build of version 1.0"), plus one or more places it can be downloaded. Two different file
sets of the same model are two listings, even if they share the weights.

### Required tags

| Tag | Example | Rules |
|---|---|---|
| `["t","omi-v0.2"]` | | exactly once |
| `["title", name]` | `"Example Tiny Model 1B"` | up to 256 bytes |
| `["publisher", name]` | `"Example Lab"` | the claimed upstream publisher, up to 256 bytes |
| `["r", url]` | `"https://example.invalid/example-lab/tiny-model-1b"` | HTTPS upstream release or repository page |
| `["revision", rev]` | `"v1.0.0"` or a commit hash | the exact upstream version |
| `["license", expr]` | `"Apache-2.0"` | [SPDX](https://spdx.org/licenses/) expression, or `LicenseRef-...` with evidence |
| `["license_url", url]` | `"https://.../LICENSE"` | HTTPS link to the license or permission evidence |
| `["format", fmt]` | `"safetensors"`, `"gguf"`, `"mixed"`, `"other"` | |
| `["size", bytes]` | `"1049088"` | total bytes of the package, positive, no leading zeros |
| at least one locator | see below | |

Each required tag appears exactly once. All values are strings, including numbers.

### Locators (where to get it)

| Tag | Meaning | Kind |
|---|---|---|
| `["x", "<40 hex>"]` | BitTorrent v1 infohash, lowercase | required on 2003, forbidden on 7864 |
| `["i", "btmh:1220<64 hex>"]` | BitTorrent v2 infohash (multihash form); at most one | either |
| `["i", "ipfs:<CID>"]` | IPFS content id of the whole package; CIDv1 base32 (`bafy...`). `omi publish` converts `Qm...` (CIDv0) for you | either |
| `["download", url]` | direct HTTPS download of the package. Not the same as the upstream `r` page | either |

Nodes build `magnet:` and `ipfs://` links from these. They never fetch them.

### Optional tags

| Tag | Meaning |
|---|---|
| `["quantization", q]` | e.g. `Q4_K_M` |
| `["architecture", a]` | e.g. `llama` |
| `["params", n]` | parameter count, positive integer string |
| `["base_model", ref]` | upstream model this was derived from; may repeat |
| `["t", category]` | extra category tags, e.g. `text-generation`; may repeat |
| `["file", path, bytes]` | one file in the package; may repeat |
| `["file", path, bytes, sha256]` | with the SHA-256 of the file's exact bytes |
| `["file", path, bytes, sha256, role]` | role: `weights`, `tokenizer`, `config`, `license`, `other` |
| `["files_complete", "true"]` | the file list is the whole package (see below) |
| `["i", "sha256:<64 hex>"]` | index a weight file's digest so others can find related packages |
| `["manifest", sha256, uri]` | a separate complete file list (`omi-manifest-0.2` JSON) at an HTTPS or `ipfs://` address |
| `["e", id, "", "supersedes"]` | this listing corrects an earlier listing by the same author |

File paths must be relative, without `..`, backslashes or control characters, and unique.

`files_complete = true` is a strong claim: every file has a digest and the sizes add up
exactly to `size`. Without it, the file list is treated as partial, which is fine.

An `["i","sha256:..."]` digest must match a `weights` file (or a file without a role) when
file tags are present.

### Things nodes reject

Unknown kinds, a missing or doubled marker, expiration tags (records do not expire),
deletion requests (kind 5), `http://` or credentials in URLs, `javascript:` and other
non-HTTPS schemes, uppercase hex, `size` of 0 or with leading zeros, numbers beyond
2^53-1, control characters and right-to-left override characters in any tag, timestamps
more than 15 minutes in the future, duplicate JSON keys, records over 64 KiB or 256 tags.
The full list of valid and invalid cases is in
[../node/fixtures/expected.json](../node/fixtures/expected.json).

## 4. Listing examples

### Smallest valid torrent listing

[examples/listing-minimal-torrent.json](examples/listing-minimal-torrent.json):

```json
{
  "kind": 2003,
  "content": "Smallest valid torrent listing. Synthetic example, not a real model.",
  "tags": [
    ["t", "omi-v0.2"],
    ["title", "Example Tiny Model 1B (synthetic)"],
    ["publisher", "Example Lab"],
    ["r", "https://example.invalid/example-lab/tiny-model-1b"],
    ["revision", "v1.0.0"],
    ["license", "Apache-2.0"],
    ["license_url", "https://example.invalid/example-lab/tiny-model-1b/LICENSE"],
    ["format", "safetensors"],
    ["size", "1049088"],
    ["x", "1111111111111111111111111111111111111111"]
  ]
}
```

### Hybrid torrent with a complete file list

[../node/examples/listing-torrent.json](../node/examples/listing-torrent.json) adds a v2
infohash, every file with its digest and role, `files_complete`, a weight digest index and
categories:

```json
    ["x", "1111111111111111111111111111111111111111"],
    ["i", "btmh:12202222222222222222222222222222222222222222222222222222222222222222"],
    ["file", "model.safetensors", "1048576", "3333...3333", "weights"],
    ["file", "config.json", "512", "4444...4444", "config"],
    ["files_complete", "true"],
    ["i", "sha256:3333...3333"],
    ["t", "ai-model"],
    ["i", "tcat:ai,model,text"]
```

(Digests shortened here; the file has full 64-character values.) 1048576 + 512 = 1049088,
the `size`.

### IPFS package

[../node/examples/listing-ipfs.json](../node/examples/listing-ipfs.json), kind 7864:

```json
    ["size", "1049100"],
    ["i", "ipfs:bafybeidmhdaoh23qj4qswhxvofzf4ecdoiwktyoiu6yx2nwzz52kstapua"],
    ["file", "model.safetensors", "1048576", "3333...3333", "weights"],
    ["file", "config.json", "524", "5555...5555", "config"],
    ["files_complete", "true"],
    ["i", "sha256:3333...3333"]
```

It shares its weight file with the torrent example but has a different `config.json`, so
it is a different package. Nodes show the two as **related**, never as alternative
downloads of the same thing.

### BitTorrent v2 only

[examples/listing-v2-torrent.json](examples/listing-v2-torrent.json), kind 7864, with
`["i", "btmh:1220..."]` as its only locator.

### Direct HTTPS download only

[examples/listing-https-only.json](examples/listing-https-only.json), kind 7864, with
`["download", "https://example.invalid/downloads/tiny-model-1b.tar"]`. A direct URL is not
content-addressed: what it serves can change. Prefer a torrent or IPFS locator when one
exists.

### Quantized GGUF with partial file list

[examples/listing-gguf-quantized.json](examples/listing-gguf-quantized.json) shows
`quantization`, `architecture`, `params`, `base_model`, a single weights file and no
`files_complete` tag (so the file list is treated as partial).

### Large package with an external manifest

[examples/listing-external-manifest.json](examples/listing-external-manifest.json) uses
`["manifest", sha256, uri]` instead of hundreds of `file` tags, and
`["files_complete","false"]`. Nodes do not download the manifest automatically.

The manifest file itself (not a Nostr record) is UTF-8 canonical JSON
([RFC 8785](https://www.rfc-editor.org/rfc/rfc8785)):

```json
{"files":[{"path":"config.json","role":"config","sha256":"4444...","size_bytes":512},{"path":"model.safetensors","role":"weights","sha256":"3333...","size_bytes":1048576}],"format":"omi-manifest-0.2"}
```

The tag's sha256 is the digest of the exact manifest bytes.

## 5. Labels (kind 1985)

A label is a signed statement about one listing (two for `package_equivalence`). Anyone can
publish one. It never changes the listing it is about.

Required tags:

| Tag | Meaning |
|---|---|
| `["t","omi-v0.2"]` | profile marker |
| `["L","org.openmodelindex"]` | namespace |
| `["l", claim, "org.openmodelindex"]` | the claim, one of the seven below |
| `["e", listing_id]` | the listing it is about (64 hex). Exactly one, or two different ones for `package_equivalence` |
| `["result", r]` | `confirmed`, `rejected` or `unknown` |
| `["observed_at", unix_seconds]` | when the check was made |
| `["method", text]` | how the check was made, in plain words |

Optional: `["evidence", uri]` or `["evidence", uri, sha256]` pointing at a report. The
`content` explains the result.

| Claim | Means | Extra rules |
|---|---|---|
| `origin_match` | files compared exactly against a pinned upstream release | |
| `publisher_confirmation` | the publisher confirms the listing, with an independent link between key and publisher | a self-assertion is not enough |
| `redistribution_permission` | someone checked that the license allows redistribution | |
| `locator_availability` | a specific download location worked (or did not) at `observed_at` | requires `["locator", ...]`: `urn:btih:<40 hex>`, `urn:btmh:1220<64 hex>`, `ipfs://CID` or an HTTPS URL |
| `security_warning` | a safety problem was found, or checked for | |
| `package_equivalence` | two listings are the same complete package | exactly two `e` targets |
| `withdrawn` | the author withdraws the listing | `result` must be `confirmed`; only counts if the label's author is the listing's author |

Examples (each uses the placeholder listing id `aaaa...aaaa`; replace it with the real
id):

- [examples/label-withdrawn.json](examples/label-withdrawn.json)
- [examples/label-security-warning.json](examples/label-security-warning.json)
- [examples/label-locator-availability.json](examples/label-locator-availability.json)
- [examples/label-redistribution-permission.json](examples/label-redistribution-permission.json)
- [examples/label-origin-match.json](examples/label-origin-match.json)
- [examples/label-package-equivalence.json](examples/label-package-equivalence.json)

The security warning, in full:

```json
{
  "kind": 1985,
  "content": "The package contains a pickle file that runs code when loaded. Use the safetensors package instead.",
  "tags": [
    ["t", "omi-v0.2"],
    ["L", "org.openmodelindex"],
    ["l", "security_warning", "org.openmodelindex"],
    ["e", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"],
    ["result", "confirmed"],
    ["observed_at", "1797000000"],
    ["method", "Opened the package in an isolated VM and inspected the files"],
    ["evidence", "https://example.invalid/reports/tiny-model-1b-pickle.txt"]
  ]
}
```

A label can arrive before the listing it refers to. Nodes keep it and connect the two when
the listing arrives.

No label makes a model "safe". Different people may publish conflicting labels; each
operator and reader decides whose labels to trust.

## 6. Corrections and withdrawals

- **Correction**: publish a new listing with the corrected fields and
  `["e", old_id, "", "supersedes"]`. It only counts if you are the author of the old
  listing. Example: [examples/correction.json](examples/correction.json).
- **Withdrawal**: publish a `withdrawn` label with `result` `confirmed` pointing at your
  listing. Example: [examples/label-withdrawn.json](examples/label-withdrawn.json).

The original record is not deleted anywhere; nodes show it together with the correction or
withdrawal. Nostr deletion requests (kind 5) are refused by OMI nodes. Step-by-step
instructions are in [submitting-records.md](submitting-records.md).

## 7. Where this is going

Draft 0.2 is a pilot. Kind 7864 and the `btmh:`, `ipfs:` and `sha256:` prefixes are
provisional and must not be sent to unrelated public Nostr relays. Work on mapping OMI
records to other metadata standards is in [../standards/](../standards/) (when present).
