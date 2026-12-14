# IPFS gateways for browser downloads

Checked on 2026-12-12. Public gateways change often; check again before changing the defaults.

The search page links IPFS packages to public HTTPS gateways so that anyone can download them in an
ordinary browser, with no extension or extra software. A gateway is a website run by a third party.
The node only builds the links: it never fetches, probes or proxies anything through a gateway.

## The setting

`OMI_WEB_IPFS_GATEWAYS` (or `ipfs_gateways` in `web.conf` or a brand file): URL templates separated
by spaces, at most 5. Empty means the default. `none` turns gateway links off; pages then show only the `ipfs://` link and the CID.

Default:

```
https://ipfs.orbitor.dev/ipfs/{cid}/{path} https://ipfs.filebase.io/ipfs/{cid}/{path}
```

Rules for a template:

- It starts with `https://` and contains `{cid}` exactly once, either as a whole path segment
  (`https://gateway.example.org/ipfs/{cid}`) or as the first label of the host name
  (`https://{cid}.ipfs.gateway.example.org/`).
- `{path}` is optional. If present it comes last, after `{cid}` and a `/`. It is replaced by the path of
  one declared file, each segment percent-encoded. Without `{path}` the template can only link a whole CID.
- No query, fragment, port, user name or other placeholders. Invalid templates are ignored with a warning.

Links are built only from CIDs that pass the validator (CIDv1 base32) and file paths that pass the
file-path check (no `..`, `.`, empty segments, backslashes or control characters). For a folder CID
(a UnixFS CID whose listing declares more than one file, as with the 6529 AI packages) the model page
offers the whole package as one `.tar` file first, then the main file alone. Under "More ways" it
lists every declared file and the folder itself. A direct result-row link opens a single file only
when every listing agrees on the file list and it declares exactly one file needed to run the
model; other packages open the selection menu first. Otherwise the CID itself is linked.

## What was tested

Live probes on 2026-12-12 against real CIDs from `catalog/initial/listings.jsonl`. Each probe was a single
`GET` with `Range: bytes=0-1023` and a 30-second limit, so no probe downloaded a whole file (40 probes in all).
The last three re-checked the exact links a browser test clicked on a local node for dinov2-small
(`model.safetensors` on Orbitor: 206 in 5.9 s; on Filebase: 206 in 0.8 s; the folder on Orbitor: 200 file list).

- Small file: `README.md` (5.9 KB) in the detr-resnet-50 folder `bafybeic742i3t...`.
- Large file: `model.safetensors` (3.8 GB) in the folder `bafybeiguyn2w7...`.
- Medium file: `Qwen3-0.6B-Q8_0.gguf` (639 MB) in `bafybeifqpp3lu...`.
- Folder: the detr-resnet-50 folder itself.

| Gateway | Small file | 3.8 GB file | Folder | Notes |
|---|---|---|---|---|
| `ipfs.orbitor.dev` (ChainSafe) | 206 in 1.0 s, range works | 206 in 1.8 s, range works | 200, HTML file list | Best result. Regional hosts (eu., apac., latam.) are the same service. |
| `ipfs.filebase.io` (Filebase) | 206 in 0.4 s, range works | no answer within 30 s, twice | 200, HTML file list | 639 MB file: 206 in 1.7 s. Large uncached files may time out. |
| `gateway.pinata.cloud` (Pinata) | 206 in 7.2 s | 206 in 6.7 s | 429 bot check | Scripted requests got a "Just a moment" challenge after two probes. Pinata says it is for testing only. |
| `ipfs.io`, `dweb.link` (IPFS Foundation) | 429 | 429 | 429 | "This IPFS gateway is switching to a service worker gateway only." `Sunset` header: 2026-09-21. |
| `w3s.link`, `storacha.link`, `nftstorage.link` | 429 | 429 | 429 | Redirect (301) to `dweb.link`, so the same answer. |
| `4everland.io` | no answer in 30 s | 522 | no answer in 30 s | Origin unreachable. |
| `trustless-gateway.link` | 525 | 526 | 525 | Trustless only (raw blocks and CAR files), never a browser download. |
| `dget.top`, `ipfs.storry.tv`, `ipfs.cyou` | 403, 530, timeout | | | Not usable. |
| `cloudflare-ipfs.com`, `cf-ipfs.com` | | | | No DNS records: shut down in 2024. |
| `flk-ipfs.xyz` | | | | No DNS records. |

Follow-up checks the same day:

- Orbitor answered a range request for the 28.6 GB Wan-2.2 main file with 501 (132 bytes) in 0.6 s, and Filebase
  gave no answer within 30 s. The IPFS gateway software both run (Rainbow, Boxo) serves range requests only for
  files up to 5 GiB; the IPFS docs state the same 5 GiB limit for ipfs.io. Larger files may still download from
  the start, but cannot resume and often time out.
- Both gateways serve a whole folder as one tar file with `?format=tar` (`Content-Type: application/x-tar`,
  `Content-Disposition: attachment`). Tar responses ignore range requests, so they were checked only with a GET
  aborted after 5 s (both answered 200); a `HEAD` request got no answer within 15 s from either.

Range requests matter for large files: browsers and download managers use them to resume a broken download.

## Why these defaults

- Orbitor and Filebase were the only gateways that answered real requests for these CIDs with the
  right bytes, range support and a folder listing.
- They are run by different organisations on separate infrastructure, so one failing does not take
  the other down. Two hostnames of one operator (for example `ipfs.io` and `dweb.link`) share one backend
  and add nothing.
- Pinata worked for single files but asks that its public gateway be used for testing only and showed a
  bot check, so it is not a default. An operator can still add it.
- `ipfs.io` and `dweb.link` now send browser visitors to the service worker gateway at `inbrowser.link`,
  which loads the content inside the visitor's browser. This was not tested for multi-gigabyte model files,
  and scripted access is refused, so they are not defaults.

## Limits to tell visitors about

- Single links over 5 GiB (a file or a whole-folder tar) get a short "very large" tag beside their size, and the
  IPFS section gets one note under its heading: browser downloads often fail above 5 GB, and an IPFS app (under
  "More ways") is more reliable, with a pointer to the help page.
- Public gateways are best effort: no availability promise, and rate limits can change without notice.
  Filebase documents 100 to 200 requests per minute for its public gateway; ChainSafe publishes no limits.
- The first request for a file that is not cached can be slow or time out, especially for files of
  several gigabytes. Trying again later or using the other gateway often works.
- The gateway operator sees which file a visitor downloads and from which IP address.
- Gateways can block content (for example under the IPFS "bad bits" deny list), answering 410.

## Sources

- IPFS blog, "IPFS is moving beyond the sponsored gateways", 2026-08-25:
  https://blog.ipfs.tech/2026-08-beyond-sponsored-gateways/
- IPFS docs, Public IPFS utilities (shared backend, 5 GiB range limit, best effort):
  https://docs.ipfs.tech/concepts/public-utilities/
- IPFS public gateway checker list: https://github.com/ipfs/public-gateway-checker/blob/main/gateways.json
- ChainSafe, Orbitor public gateway: https://infra.chainsafe.io/community-services/ipfs and
  https://blog.chainsafe.io/orbitor-ipfs-announcement/
- Filebase service limits: https://docs.filebase.com/getting-started/service-limits and
  https://docs.filebase.com/ipfs/about-ipfs/ipfs-gateways
- Pinata gateways and limits: https://docs.pinata.cloud/gateways and https://docs.pinata.cloud/account-management/limits
- Cloudflare, public IPFS gateways moving to the IPFS Foundation (2024):
  https://blog.cloudflare.com/cloudflares-public-ipfs-gateways-and-supporting-interplanetary-shipyard/
