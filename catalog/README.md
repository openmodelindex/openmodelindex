# OMI catalog datasets

Unsigned OMI 0.2 templates produced by `node/importers/omi_import_archive.py` from the records
named in `selection.json`. Sign and publish with `omi publish catalog/initial/listings.jsonl`;
then make the archive labels with the importer's `labels` subcommand (see node/importers/README.md).
The 27 initial listings were published on piraitebay.com, the first public node, when it was set
up. This folder is the original pilot selection; a node's scheduled import (`omi ingest`) does not
read it and decides with the rules in [ADMISSION.md](ADMISSION.md).

Later source research and supplied magnets: [SOURCE-LEADS.md](SOURCE-LEADS.md)
(Bit Face and Aesoteric, checked 2026-12-18).

| Path | Contents |
|---|---|
| `initial/listings.jsonl` | 27 listings: 15 OpenFace BitTorrent packages (kind 2003), 12 6529 AI IPFS folders (kind 7864) |
| `initial/claims.jsonl` | label specs for those listings: 27 origin_match confirmed by the importer's own upstream comparison, 12 locator_availability relayed as unknown, 6 security_warning on pickle-capable files (45 labels) |
| `review/listings.jsonl`, `review/claims.jsonl` | 6 listings with conditional or unclear licenses |
| `review/reasons.json` | why each review record is not in initial, and the 3 rejected selections |
| `summary.json` | full import summary, including related packages |
| `selection.json` | the 36 upstream records considered |

Inputs: OpenFace catalog snapshot fetched 2026-12-12 (SHA-256
`f6da4b19fe4d8a7e594d4373ef6370b33ad66f50384d728420c0259e441b28d1`), 6529-ai commit
`83078487ae701445d746e5cdd9f479d600efa459`, Hugging Face API answers at each pinned revision
(fetched 2026-12-11/12, no token). Rebuild:

```sh
I=node/importers/omi_import_archive.py
python3 -I $I fetch --source openface --selection catalog/selection.json --hf --hf-small-files
python3 -I $I fetch --source 6529 --commit 83078487ae701445d746e5cdd9f479d600efa459 --selection catalog/selection.json --hf
python3 -I $I convert --source openface --source 6529 --selection catalog/selection.json --hf-small-files \
    --offline --commit 83078487ae701445d746e5cdd9f479d600efa459 --out /tmp/omi-catalog
```

A newer OpenFace snapshot can change records (the catalog is a live file); the output is
deterministic for the same inputs.

Publication dates: 20 of the 27 initial listings and all 6 review listings carry
`["published", unix_seconds, "huggingface:createdAt"]`, the upstream repository's creation date from
the Hugging Face API at the pinned revision (added retrospectively, 2026-12-13). The other 7
(detr-resnet-50, paraphrase-multilingual-MiniLM-L12-v2, roberta-base twice, vit-base-patch16-224
twice, all-MiniLM-L6-v2) have no tag: their repositories predate the Hub's creation dates, so the
date is unknown.

## Initial dataset

Every initial record has a license in the importer's permissive list, agreeing between the archive
and Hugging Face, an ungated upstream repository, files that are the upstream publisher's own
(not converted by the archive), and a complete comparison of every file with the upstream
revision by declared hashes:

- OpenFace records: every file's SHA-256 equals Hugging Face's (LFS SHA-256 from the API; small
  non-LFS files fetched and hashed after their git blob SHA-1 matched). License, title, revision and
  file hashes are the upstream publisher's facts; only the infohashes come from OpenFace.
- 6529 records: every file that names a Hugging Face source matches it by SHA-256 or git blob SHA-1
  and size; the added Apache-2.0 or MIT license text files have no upstream source and are noted
  in the label. Metadata is from the Apache-2.0 6529-ai repository.

Not verified: torrent pieces and infohashes, IPFS CIDs and availability, OpenFace witness
signatures, and the bytes of any weight file. The listings are signed claims by whoever publishes
them, not statements by OpenFace, 6529 or the model publishers.

`nvidia/parakeet-tdt-0.6b-v3` is CC-BY-4.0: redistribution needs attribution. The 6529 packages of
Qwen3-0.6B and SmolLM2-360M are GGUF files published upstream by their publishers' GGUF
repositories, not conversions.

## Review dataset

These were held because of their licenses under the pilot's rules. Under the current admission
rules a license is shown as declared and is never a reason to hold a record.

| Record | Reason |
|---|---|
| 6529 d1-omni-600m, lfm3-1.7b | LFM Open License v1.0: commercial use only below 10 million USD annual revenue (6529 class conditional) |
| 6529 embeddinggemma-300m | Gemma Terms of Use with a prohibited use policy; terms can change (6529 class conditional) |
| OpenFace Ultralytics/YOLO11 | AGPL-3.0 |
| OpenFace coqui/XTTS-v2 | license "other" on Hugging Face (Coqui Public Model License) |
| OpenFace unsloth/Llama-3.2-1B | Llama 3.2 Community License |

Rejected selections: 6529 `whisper-tiny-safetensors` and `whisper-tiny-f16` (their IPFS folder holds
both entries, so no CID identifies either package alone) and OpenFace `openai/clip-vit-large-patch14`
(no license declared upstream).
