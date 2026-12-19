# OMI 0.2.8 deployment handoff

Prepared locally on 2026-12-19 from Git base
`5ca5e6207afdbd1f77fb9bfcad777da7f5197733`. Changes are in the working tree, not a pushed
commit or published release. The production node has not been changed.

## What is ready

- Pirate Face public metadata is eligible by default. The old robots and source-permission
  holds are removed. All eleven original leads remain, plus the supplied Aesoteric magnet.
- NostrFace public signed metadata is eligible by default, read only. Signature, author,
  identity and upstream checks remain; `OMI_NOSTRFACE_PERMISSION=hold` explicitly pauses it.
- Bit Face has a paginated catalog importer, file/count/size validation and pinned upstream
  hash comparison. Current limitation: a v1 locator is required; supplied v2 is retained.
- Hugging Face is now both a verification layer and a discovery source. It reads 50 recent
  GGUF repositories plus supplied/configured repos, bounded to 100 candidates. Complete
  single-file GGUF/Basalt variants have commit-pinned HTTPS links and declared LFS digests.
  Projectors, adapters, imatrices and split shards are excluded as standalone models.
- Source defaults, Compose configuration, operator docs and generated site agree. Import
  itself stays off until configured. Explicit existing source lists remain authoritative.
- CLI and web both report 0.2.8. The web previously reported its older 0.2.6 version even
  alongside the 0.2.7 CLI, so the live web version alone did not prove the CLI version.

## Supplied models and research

`catalog/additions/aesoteric-2026-12-19/` contains one unsigned listing and claim specs.
All five Pirate Face file digests matched the pinned Hub revision: two LFS digests and
three small text files checked by size, git blob id and computed SHA-256. Total package
size: 407,031,087,964 bytes. No weights or torrent payloads were fetched.

`catalog/additions/huggingface-2026-12-19/` contains 13 unsigned Atomic Chat GGUF listings
from revision `be02fed9b4b2145d47068a2589e4cfcfef374b56`. Pirate Face returned `not listed`
for this repository, so direct Hub discovery closes a real gap. The files were not downloaded;
their declared identities and immutable URLs were validated.

The Bit Face live sample `openbmb/MiniCPM-V-4.7-1B-DSpark` at
`33762d223b4be1101cf90abba1958435a9b018e0` passed its four-file hash/size comparison.
`catalog/SOURCE-LEADS.md` preserves every supplied post, upstream URL and source status.
Swarm Finder's pinned README/adapters were inspected as text. Its other providers and
publisher-magnet discovery are follow-up work, not silently claimed as implemented.

## Validation and artifacts

Local verification covers the complete Python regression suite, focused new-source
publication/idempotency checks, the NostrFace client tests with local loopback fixtures,
documentation tests, syntax checks, JSONL validation and the installable package smoke check.
Exact counts are in the adjacent artifact directory's `VERIFICATION.json`.

Artifacts are in `../artifacts/2026-12-19/` relative to this checkout:

- `omi-node-0.2.8.tar.gz`: installable node source package.
- `openmodelindex-0.2.8-source.tar.gz`: complete source tree for a local Docker build, including
  the new source modules, tests, generated docs and unsigned catalog additions.
- `SHA256SUMS`: hashes of both archives.
- `VERIFICATION.json`: checks and remaining platform limitations.

Docker and strfry are not installed on this machine. A fresh Linux image build and real
strfry integration were therefore not run here. No 0.2.8 image/tag/release has been published.
The existing amd64/arm64 release workflow remains the preferred published-image path after
review and commit. A local source build is available below without pretending an image exists.

## Existing pirAItebay Compose deployment

Keep the existing `/opt/omi` Compose project, `.env`, key, allow-author policy, donations,
domain and data volume. Build the new image before switching the running service.

1. Copy the source archive and `SHA256SUMS` to the VPS, verify the source archive hash, and
   extract it outside `/opt/omi`. In the extracted `openmodelindex-0.2.8` directory:

   ```sh
   docker build -f node/Dockerfile -t omi-node:0.2.8-local .
   docker run --rm --entrypoint /opt/omi/bin/omi omi-node:0.2.8-local --version
   ```

2. In the existing `/opt/omi` project, record the current image/version and create a snapshot:

   ```sh
   docker compose images
   docker compose exec -T omi omi --version
   docker compose exec -T omi omi export --gzip
   cp docker-compose.yml docker-compose.before-0.2.8.yml
   cp .env .env.before-0.2.8
   ```

3. Copy the new source tree's `deploy/compose/docker-compose.yml` over this project's
   Compose file. Keep the project name and volume mapping. In the existing `.env`, change
   only these import/image settings for the first start:

   ```dotenv
   OMI_IMAGE=omi-node:0.2.8-local
   OMI_INGEST=review
   OMI_INGEST_HOURS=0
   OMI_INGEST_SOURCES=6529 openface pirateface bitface huggingface nostrface
   OMI_INGEST_AUTO_PUBLISH=all
   ```

   Empty or existing `OMI_NOSTRFACE_PERMISSION=granted` permits normal indexing; only `hold`
   pauses that source. `OMI_HUGGINGFACE_REPOS` can add repository ids. Existing explicit
   Pirate Face repository/query settings are respected.

4. Start only the node service and perform bounded review-mode ingestion:

   ```sh
   docker compose up -d --no-deps --pull never omi
   docker compose exec -T omi omi --version
   docker compose exec -T omi omi status
   docker compose exec -T -e OMI_INGEST_MAX_REQUESTS=120 omi omi ingest run --mode review --source pirateface --source bitface --source huggingface --source nostrface --json
   docker compose exec -T omi omi ingest status --json
   ```

   Expect `omi 0.2.8`, the original node identity/data, eligible records or explicit evidence
   deferrals, and no automatic `robots-disallowed`/catalog-permission holds. Existing deliberate
   operator rejects remain in force. The web `/api/about` should report `omi-web 0.2.8`.

5. After reviewing the summary, set `OMI_INGEST=publish` and restore `OMI_INGEST_HOURS=1`
   in the same `.env`, recreate only `omi`, and run an initial publish pass:

   ```sh
   docker compose up -d --no-deps --pull never omi
   docker compose exec -T omi omi ingest run --mode publish --json
   docker compose exec -T omi omi ingest status --json
   ```

   Publication uses the existing node key and requires the existing allow-author policy to
   admit its public key. The unsigned additions do not need separate manual publication:
   scheduled discovery includes their repositories/leads and handles deduplication and labels.

## Rollback

Restore `docker-compose.before-0.2.8.yml` and `.env.before-0.2.8`, then recreate only `omi`.
Use the same persistent volume. This release keeps the existing event profile and requires no
database migration; any newly signed listings remain ordinary metadata records. Preserve the
snapshot and key backup through the change. Caddy and DNS require no changes.
