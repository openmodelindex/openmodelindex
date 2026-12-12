# Testing the OMI node

How to install and test the node on Linux and macOS, what the automated Linux CI covers, and
the results measured so far. Measured results and assumptions are kept in separate sections.

## 1. Install on Linux (Debian, Ubuntu, Raspberry Pi OS 64-bit)

```sh
git clone https://github.com/openmodelindex/openmodelindex && cd openmodelindex
sudo sh node/scripts/deps-debian.sh --install     # or run without --install to print the apt command
sh node/install.sh --link-dir ~/.local/bin         # builds strfry, downloads and checks nak
omi --version && omi doctor
```

`deps-debian.sh` installs exactly these packages (with `--no-install-recommends`):

```
ca-certificates curl git g++ make perl python3
libssl-dev zlib1g-dev liblmdb-dev libflatbuffers-dev libsecp256k1-dev libzstd-dev
```

This list is checked by CI on clean `ubuntu:24.04`, `ubuntu:22.04`, `debian:12` and `debian:13`
containers on both amd64 and arm64 (job `clean-image`, see section 4). Compared with the list in
strfry's own README it adds `perl` (golpe's code generators need it; it is not part of a minimal
image), `ca-certificates` (the https clone), `python3` and `curl` (for `omi` and the nak download).

Building strfry is the slow, memory-hungry step. `install.sh` picks the number of parallel compile
jobs as the smaller of the CPUs available and the free memory divided by 1.5 GiB, reading the cgroup
limits on Linux (so a container or systemd slice limit is respected). Override with `--jobs N` or
`OMI_BUILD_JOBS=N`. It warns when less than 1.5 GiB is available: one compile job needs more
than 1 GiB (measured, section 5). On such a machine add swap, or build strfry elsewhere on the same
distribution release and install with `--strfry-binary` (the binary links against the system's
shared libraries, so it must come from the same distribution release; a binary built on Ubuntu 24.04
does not load on Debian 13).

The node needs a 64-bit system: strfry maps its LMDB database with a 64 GiB address range, which a
32-bit process cannot reserve. `install.sh` refuses `armv7l`/`armv6l`/`i686` with that explanation.

## 2. Install on macOS

```sh
sh node/scripts/deps-macos.sh --install     # brew install of strfry's documented list
sh node/install.sh --link-dir ~/.local/bin
```

## 3. Run the tests

All tests run on loopback only and stop every relay they start.

| What | Command | Needs |
|---|---|---|
| Unit tests | `cd node && python3 -m unittest discover -s tests -p 'test_*.py'` | Python 3.8+ |
| Conformance (70 checks) | `bash node/tests/conformance.sh` | build deps; add `STRFRY_BINARY=PATH` to reuse a pinned strfry build, `NAK_BINARY=PATH` to skip the download |
| Scale | `bash node/tests/scale.sh PREFIX EVENTS.jsonl [BASE_PORT]` | an installed prefix and valid 0.2 events |
| systemd user units | `OMI_SYSTEMD_TEST=1 bash node/tests/ci/systemd-test.sh` | Linux, `systemctl --user`; writes `~/.omi`, so only on a throwaway account or CI |

Conformance builds the release tarball, installs it with `install.sh` into a temporary prefix and
exercises only the installed package. It exits 0 only if every check passes. Useful variables:
`BASE_PORT` (default 17700, uses the next 9 ports), `KEEP=1` to keep the temporary directory.

Scale test events come from the research generator (Go needed; nothing large is committed):

```sh
sh node/tests/ci/gen-events.sh 10000 /tmp/events.jsonl
bash node/tests/scale.sh ~/.local/omi /tmp/events.jsonl 17800
```

`scale.sh` prints timings (informational only) and exits non-zero if any step fails or if any node
ends without the complete, exact set of generated event IDs.

## 4. What CI covers (`.github/workflows/linux.yml`)

Runs on pushes to `main` that touch `node/**`, on pull requests, weekly, and on demand. Runners are
GitHub-hosted `ubuntu-24.04` (amd64) and `ubuntu-24.04-arm` (arm64).

| Job | What it proves |
|---|---|
| `install` | `install.sh` builds strfry from source at the pinned commit and installs it. The built binary is cached by architecture, strfry commit and the hash of `install.sh` and `deps-debian.sh`, so the full source build reruns whenever any of those change, every week (schedule), and on demand (`rebuild` input). Also builds the event generator. |
| `unit` | Unit tests on Python 3.8 (Ubuntu 22.04), 3.10, 3.13, 3.14, and the system Python on amd64 and arm64. |
| `conformance` | Full `conformance.sh` on both architectures, with nak downloaded and SHA-256 checked by `install.sh`. |
| `scale` | `scale.sh` with 10,000 and 100,000 generated events on both architectures. |
| `systemd` | The shipped user units under a lingering user manager: start, sync from a peer, SIGKILL of the relay and of the sync process (both restart), data intact after kill, `systemctl restart` and stop/start. |
| `clean-image` | In clean containers (`ubuntu:24.04`, `ubuntu:22.04`, `debian:12`, `debian:13`, both architectures): only `deps-debian.sh`, then `install.sh` from source, then full conformance. |
| `constrained` | Docker `--memory` (swap disabled) and `--cpus` limits: install from source at 1 GiB (expected to be OOM-killed; the job checks that it is), 2 GiB and 4 GiB, and operation (conformance plus a 10k scale test) at 256 and 512 MiB. |
| `integration` | Unit tests again with `OMI_STRFRY`/`OMI_NAK` set, so tests that need the real tools (web projection, importers) run instead of skipping, plus `node/tests/security` (relay failure and resource tests, bulk tests with generated events). |
| `macos` | `macos-latest` runner: Homebrew list from `deps-macos.sh`, `install.sh` from source on a cache miss (cached like the Linux build), then full conformance. |

To keep runs short, the clean-image jobs and the 1 GiB, arm64 2 GiB and 4 GiB limit builds run only
when a build input changed (`install.sh`, `VERSIONS`, `deps-debian.sh`, `in-container.sh` or the
workflow), weekly and on demand. Every run still has the cached-or-fresh `install` build per
architecture, the 2 GiB / 1 CPU from-source build and the 256/512 MiB operation runs.

## 5. Measured results

All numbers below come from GitHub Actions runs (4 vCPU runners, amd64 = `ubuntu-24.04`, arm64 =
`ubuntu-24.04-arm`) or from the project owner's Mac, as labelled. Times are wall-clock seconds.

### Clean containers: documented dependencies, install from source, conformance

Run 48936957738 (commit d80947e). Every image installed with only `deps-debian.sh`, built strfry with
4 jobs and passed the full conformance suite.

| Image | arch | g++ | Python | install from source | conformance |
|---|---|---|---|---|---|
| ubuntu:24.04 | amd64, arm64 | 13.3 | 3.12 | 145 s (amd64, earlier run), 94 s (arm64) | 62/62 |
| ubuntu:22.04 | amd64, arm64 | 11.4 | 3.10 | 163 s, 139 s (earlier run) | 62/62 |
| debian:12 | amd64, arm64 | 12.2 | 3.11 | 179 s (amd64) | 62/62 |
| debian:13 | amd64, arm64 | 14.2 | 3.13 | 151 s (amd64, earlier run) | 62/62 |

The first run (48936193678) found two Linux-only problems, both fixed: the conformance suite's
foreign test relay used strfry's default open-files limit (1000000), which exceeds the container's
hard limit, and strfry refuses to start on Linux in that case (macOS clamps it), so two foreign-relay
checks were comparing empty sets. The suite now sets `nofiles = 4096` there and also checks that the
foreign relay holds fixtures and is running (62 checks instead of 60).

### Memory and CPU limits (Docker, swap disabled)

| Test | Limit | Result |
|---|---|---|
| install from source, ubuntu:24.04 amd64 | 1 GiB, 1 CPU, 1 job | OOM-killed compiling `build/main.cpp` (162 s and 174 s in two runs) |
| install from source, debian:13 arm64 | 1 GiB, 1 CPU, 1 job | no result: still running at the 120 min job timeout (likely thrashing; no OOM kill recorded) |
| install from source, debian:13 arm64 | 2 GiB, 2 CPU | ok, 1 job (chosen automatically), 477 s; conformance 62/62 |
| install from source, debian:13 arm64 | 4 GiB, 4 CPU | ok, 2 jobs (chosen automatically), 166 s; conformance 62/62 |
| install from source, no limit | runner (16 GiB) | 4 jobs; container memory peak 4.6 to 5.1 GiB (includes page cache) |
| install from source, ubuntu:24.04 amd64 | 2 GiB, 1 CPU | ok, 1 job (chosen automatically), 417 s; conformance 62/62 (run 48994328493) |
| operation, ubuntu:24.04 amd64, prebuilt strfry | 512 MiB, 1 CPU | conformance 62/62 (62 s); 10k scale passed (import 10.9 s, bootstrap sync 6.1 s, snapshot restore 11.1 s) |
| operation, ubuntu:24.04 arm64, prebuilt strfry | 512 MiB, 1 CPU | conformance 62/62 (72 s); 10k scale passed (import 12.9 s, bootstrap 7.5 s, restore 13.1 s) |
| operation, ubuntu:24.04 arm64, prebuilt strfry | 256 MiB, 1 CPU | conformance 62/62 (61 s); 10k scale passed (import 8.9 s, bootstrap 5.0 s, restore 9.1 s) |

The cgroup memory peak counts page cache, so it reaches the limit in every limited run and is not
a measure of what the build strictly needs; the OOM kill at 1 GiB and success at 2 GiB are.

Recommended minimums (from the runs above):
- to build strfry: 2 GiB of memory available (or 1 GiB plus swap, not measured), 1 CPU; about
  8 minutes on 2 arm64 cores, under 3 minutes on 4 cores;
- to run a pilot node at up to 10,000 listings: 256 MiB and 1 CPU is measured to work (conformance
  and the 10k scale test both pass); 512 MiB leaves headroom. Larger indexes were not measured under limits;
- disk: about 2.7 KiB per listing in LMDB (272 MB for 100,000 on macOS).

### macOS (owner's Mac, local)

Conformance 62/62 in 49 s with the prebuilt pinned strfry and nak, after the changes in this sprint.
1,000-event scale test passed.

### Latest full run

Run 48994328493 (commit bc4c028): every job passed on both architectures except one `limits` job
still running when this was written.

| Job | amd64 | arm64 |
|---|---|---|
| conformance (62 checks at that commit) | 62/62 | 62/62 |
| systemd user units | 21 pass, 0 fail, 1 known issue | same |
| scale 10,000 | pass | pass (import 13.0 s, bootstrap 6.4 s, restore 12.0 s, 36 MB) |
| scale 100,000 | pass: import 138 s, bootstrap sync 63 s, 1% divergence sync 1.4 s, no-change 0.1 s, restore 141 s, 338 MB | pass: 127 s, 62 s, 1.4 s, 0.1 s, 129 s, 338 MB |
| unit, Python 3.8 / 3.10 / 3.13 / 3.14 / system | pass | system Python: pass |
| clean images (8) | pass | pass |
| macOS (Homebrew, strfry from source) | 62/62 on `macos-latest` | |

The systemd known issue was a stale `relay.pid` naming an unrelated live process (as after a reboot):
`omi start --foreground` reported "already running" and exited 0, so systemd never started the relay.
Agent 2 fixed this in commit 679f71c (the pid is now checked against the process command line), and
the check is now a normal pass/fail check. The `known` mechanism remains available in the script.

Since that run the suite gained 8 checks (S10: sync lock, deterministic gzip snapshots, port already
in use; W: `omi serve` answers, `/search` and `/api/search` find a published listing), for 70 in total.

Run 48996588151 (commit 2b40240), the first with those checks, passed every job:

| Job | amd64 | arm64 |
|---|---|---|
| conformance | 70/70 | 70/70 |
| macOS conformance | 70/70 | |
| systemd user units, stale pid now a pass/fail check | 22/22 | 22/22 |
| tool-backed unit tests | 98 tests OK (38 s) | 98 tests OK (38 s) |
| `node/tests/security` | 7 tests OK, 1 skipped (macOS-only disk-full test), 66 s | same, 59 s |

## 6. Deployment script tests (`.github/workflows/deploy-scripts-test.yml`)

This workflow, "test deploy scripts (throwaway runners)", deploys nothing: it runs the deployment
scripts on GitHub's ephemeral runners, which are discarded after each job (see `DEPLOYMENT.md`).
The check step reads `/var/lib/omi` and Caddy's CA with `sudo`, because those directories are
correctly private to the `omi` and `caddy` users; the first run failed only because the check
ran `ls` as the unprivileged runner user.
The `bootstrap` job passes the strfry binary cached by the Linux `install` job (`--strfry-binary`)
when the cache has it, so it does not rebuild strfry; `bootstrap.sh` still installs all packages.

- `bootstrap`: `deploy/bootstrap.sh` run twice as root on the runner (idempotency), service, user and
  hardening checks with `systemd-analyze security`, import and backup under the hardened units,
  `deploy/test-root-safety.sh`, `upgrade.sh` to an older commit and `--rollback`, and
  `deploy/test-local-topology.sh` with 10,000 generated events.
- `docker`: builds `node/Dockerfile`, runs a node as a non-root user, checks NIP-11, imports
  fixtures and checks persistence across a container restart.

Measured, run 49007663627 (commit 92ffb10), amd64 and arm64: every step passed. `bootstrap.sh` twice,
service/user/hardening checks, import and backup under the hardened units, `test-root-safety.sh`
(0 failures), `upgrade.sh` to 5c3141a and `--rollback` under systemd, the topology test (43 passed,
0 failed) and the container image job. Two earlier failures were in the tests, not the product:
`test-root-safety.sh` left behind a release built with its wrapper strfry, which the upgrade step
then reused and which exec'd itself in a loop (hang, fixed in cfc8162), and `upgrade.sh --no-systemd`
read the runner's `/etc/default/omi` and so looked for the system node (fixed in 92ffb10).

`deploy/test-local-topology.sh` also runs locally on macOS or Linux without root (needs caddy;
nginx optional).

## 7. Compose file test (`.github/workflows/compose-test.yml`)

"test compose file (throwaway runners)" builds `node/Dockerfile` on the runner and runs
`node/tests/ci/compose-test.sh` against `deploy/compose/docker-compose.yml` with `OMI_IMAGE` set to
the local image and `OMI_PEERS=` (no outside peers). Nothing is pushed or deployed.

Measured, run 49004336261 (commit 1128c44), amd64 and arm64: 15 passed, 0 failed, 1 skipped.
Checked: the container becomes healthy; NIP-11 and the search page through Caddy on plain HTTP
(`OMI_DOMAIN` empty); publish inside the container and find it on `/search`; no `Server` header;
a scheduled snapshot (first one after 5 s through a test-only override) listed on `/snapshot`;
events and the listing survive `docker compose restart` and `down`/`up`; with `OMI_DOMAIN` set,
Caddy loads the domain configuration and redirects HTTP to HTTPS.

Peering, run 49006501998 (commit 1b063b0), amd64 and arm64: 21 passed, 0 failed, 0 skipped. Stack A
runs with `OMI_DOMAIN=node-a.test` and `OMI_TLS=internal`; its NIP-11 answers over TLS against its
own CA; stack B (another project name and ports) reaches A's Caddy on A's network, trusts A's CA
through `[sync] ca_file`, and `omi sync` pulls A's listing over `wss://` ("complete have 0 need 1,
added 1"). Plain `ws://` peers on non-loopback hosts stay refused by design.

## 8. Release workflow (`.github/workflows/release.yml`)

On a pushed tag `v*` it builds the image natively on amd64 and arm64, pushes each by digest to
`ghcr.io/openmodelindex/omi-node`, merges them into one manifest tagged with the version, the
major.minor line (for example `0.2`) and the commit, attaches a build provenance attestation,
and creates a GitHub release with the node tarball, its `.sha256`, `IMAGES.txt` (manifest and
per-platform digests and whether two builds matched), the compose file with the image pinned by
digest (`${OMI_IMAGE:-ghcr.io/openmodelindex/omi-node@sha256:...}`), and `SHA256SUMS`.

What has actually run: only `workflow_dispatch` in dry-run mode (builds, verifies, keeps files as
workflow artifacts, pushes nothing, creates no release). No tag has been pushed, no image has been
pushed to ghcr.io, the `test-tag` mode has not been used, and the manifest merge, attestation and
`gh release create` steps have never run.

Reproducibility (each platform built twice, the second time without cache, same
`SOURCE_DATE_EPOCH` from the commit time, `rewrite-timestamp=true`):
- run 49003582880: not reproducible; base layer same, the `/opt/omi` layer and the runtime
  package layer differed (Python bytecode, git metadata, build log, apt and dpkg logs).
- after removing those from the image (commit 88845c6), run 49004481393: still not reproducible
  on either platform, but only one file differs: `/opt/omi/bin/strfry`. The apt layer and all
  other files are identical. Build times 164 to 184 s per build.
- commit 30601f3 builds strfry with a per-object `-frandom-seed` on Linux, run 49005353056: still
  only `/opt/omi/bin/strfry` differs, in most ELF sections including `.text`.
- commit 1b063b0 also passes strfry's source list sorted (the Makefile uses `find` order), run
  49006597602: still not reproducible. On amd64 the differing sections shrank to
  `.note.gnu.build-id`, `.text`, `.rodata` and the debug sections; on arm64 most sections still
  differ. Everything else in the image is byte-identical across the two builds.

Conclusion: the image is not yet reproducible, and the only remaining difference is the strfry
binary. The likely cause is GCC's link-time optimization (`-flto` in strfry's build), whose
parallel partitioning and temporary file names can vary between runs. Untested next steps: link
with `-flto-partition=one` (more memory at link time, which matters for the 2 GiB build), or build
strfry without LTO for release images. Until then `IMAGES.txt` records `reproducible=no` honestly.

## 9. Raspberry Pi

Measured: nothing on real Raspberry Pi hardware. The arm64 results above come from GitHub's
`ubuntu-24.04-arm` runners (Arm Neoverse cores), which run the same arm64 Debian/Ubuntu userland as
64-bit Raspberry Pi OS (Debian 12 "bookworm" and Debian 13 "trixie" based). The `debian:12` and
`debian:13` arm64 container jobs are the closest available stand-in.

Assumptions, not tested:
- Raspberry Pi 4 or 5 with 4 GiB or more running 64-bit Raspberry Pi OS should install and run like
  the `debian:12`/`debian:13` arm64 jobs, only slower (Cortex-A72/A76 cores are slower than the runners).
- A 2 GiB Pi should build with `--jobs 1` (matches the 2 GiB limited job); a 1 GiB Pi will likely
  fail or thrash during the strfry build unless swap is added, but should run a node once built.
- 32-bit Raspberry Pi OS (armv7l, armhf) is not supported: strfry maps a 64 GiB LMDB region, which
  does not fit in a 32-bit address space, and nak has no 32-bit ARM release pinned in `VERSIONS`.
  `install.sh` refuses these systems with that message. This is reasoning from the configuration,
  not an emulated test; no armv7 QEMU build was attempted.
- Pi Zero 2 W and Pi 3 (512 MiB to 1 GiB) can run 64-bit Raspberry Pi OS but are below the build
  minimum; building elsewhere on the same OS release and using `--strfry-binary` is the expected path.
