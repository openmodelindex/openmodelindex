# Review findings: hidden assumptions, dependencies and confusing steps

Written while documenting OMI as a newcomer would meet it: installing from a checkout on
macOS (arm64) into temporary directories, running every documented command, and timing
each step. Line numbers refer to the files as of commit `6053090` (omi_cli.py unchanged
since `ed91a6b`); owners should re-check them against their latest versions.

Each finding names the file owner in the current sprint. Severity: **bug** (wrong
behavior), **confusing** (works, but a newcomer is likely to go wrong), **assumption**
(undocumented precondition), **note** (no change needed, documented instead).

## What was run

| Step | Result | Time |
|---|---|---|
| `install.sh --strfry-binary --nak-binary --link-dir` into a temporary prefix | ok | 1.7 s |
| `install.sh` full: clone and build strfry, download and checksum nak (Homebrew deps already present, M-series) | ok | 50 s wall (194 s CPU) |
| QUICKSTART.md steps 1 to 7, verbatim, in an isolated `HOME` | ok | 5 s total |
| `omi init`, `start`, `status`, `doctor`, `key new` | ok | 0.1 to 0.7 s each |
| `omi validate --template` on all 14 example templates | all valid | 0.1 s each |
| `omi publish` (dry run, real, batch JSONL, fixed `created_at` twice) | ok | 0.25 to 0.6 s |
| two-node `peer add`, `sync`, re-sync | `complete` | 0.4 s, 0.2 s |
| labels (withdrawal by author and non-author, security warning), correction, `show` | ok | |
| `export --gzip`, `import --manifest` twice, `remove`, sync after remove | ok; `complete-with-policy-differences` | 0.15 s, 0.5 s, 0.3 s |
| error paths: bad template, no key, dead peer, short id for remove, `ws://` non-loopback | messages as documented | |
| three-node line A to B to C | needs two rounds in some runs (finding 8) | |
| docs/site in headless Chrome via the shared safe launcher, from `file://` | renders; 0 non-file requests | |
| `omi-web --rebuild`, `omi-web --port --brand archive.conf`, two searches with curl | ok with `OMI_STRFRY` set; traceback without it (finding 19) | |

Not run: installing build dependencies on a clean macOS or Linux machine, Linux at all
(covered by Agent 1's CI), TLS between hosts, systemd units.

## Findings

### 1. `omi start` reports success when the port is already in use (bug, Agent 2)

`node/lib/omi_cli.py` `cmd_start`, lines 388 to 397. The loop treats any NIP-11 answer on
the configured port as success. If another relay (for example another OMI node) already
listens there, the new strfry dies with `unable to listen on port`, but `relay_info()`
gets an answer from the other relay and `omi start` prints `relay started (pid N)`.
`omi status` then shows `stopped`. Reproduced with two nodes on port 18700.

Suggested fix: after `relay_info()` succeeds, check `proc.poll() is None` (and ideally
wait a moment and re-check), or compare the NIP-11 `name` with this node's `name`. Better:
before starting, try to connect to the port; if something answers, refuse with "port N
is already in use".

### 2. Installed package lacks `examples/` (confusing, Agent 1)

`node/install.sh` line 151 copies `systemd` and `fixtures` into `<prefix>/share/omi` but
not `examples`. The installed `share/omi/README.md` tells the user to run
`omi validate --template examples/listing-torrent.json`, which only works from the source
directory. Suggested: add `"$SRC/examples"` to that `cp -R`.

### 3. `omi doctor` cannot run before `omi init` (confusing, Agent 2)

The previous `node/README.md` said to run `omi doctor` right after installing. `cmd_doctor`
(line 1082) calls `node.require()` first, so it prints `no node at ~/.omi`. The docs now say
to run it after `init`. Suggested: let `doctor` run the tool checks (strfry, nak, Python
version, pinned versions) without a node and skip the node checks with a note.

### 4. `--home` only works before the subcommand (confusing, Agent 2)

`omi status --home DIR` fails with `unrecognized arguments: --home DIR` (line 1119 defines
it on the top-level parser only). Users naturally put options last. Suggested: also add
`--home` to every subparser (argparse `parents=`), with the subcommand value winning.
Documented as is for now.

### 5. Sync failure message is uninformative (confusing, Agent 2)

For an unreachable peer, `omi sync` prints `failed (strfry sync exited 1)` (line 551). strfry
logs the cause as an INFO line, `Websocket connection error`, which `RE_ERR` does not
match. Suggested: also capture lines containing `connection error`, `Attempting to connect`
failures and TLS errors, and show the last one as the error text.

### 6. `omi search` ignores withdrawals, corrections and label authorship (confusing, Agent 2 and Agent 5)

`cmd_search` (lines 839 to 869) prints every label as `label: withdrawn=confirmed by X`
whether or not X is the listing's author, and still lists superseded and withdrawn listings
without comment. `cmd_show` applies the rules correctly. A reader of search results can be
misled by a third party's "withdrawn" label. Suggested: apply the same rules as `show` in
search output (mark "withdrawn by author", "superseded by <id>", and note non-author
withdrawal labels have no effect). The web UI (`node/lib/omi_web.py`) should follow the
same rules; SCHEMA.md section 5 is the reference.

### 7. Publishing a template twice creates a duplicate listing (note, Agent 2)

`sign_template` (line 694) sets `created_at` to the current time when absent, so re-running
`omi publish` on the same file produces a second, different record. This is correct
Nostr behavior but surprising. Documented (put a fixed `created_at` in templates).
Optional improvement: `omi publish` could warn when an identical template (same kind,
tags, content) by the same author already exists on the node.

### 8. Records cross one hop per round when peers sync concurrently (note, docs)

With `concurrency = 2`, node B syncing with A and C in parallel may finish with C before
A's new record arrives, so C gets it next round. `sync_peer` reports `complete` for C in
that case, which is correct for that session. Documented in
[starting-an-independent-network.md](starting-an-independent-network.md). No change
proposed; PROTOCOL.md already says later rounds catch new records.

### 9. `relay.log` rotation only at start (assumption, Agent 2 or Agent 3)

`_rotate(log)` (line 382) runs only when `omi start` is called. A relay started with
`omi start` and left running grows `logs/relay.log` without bound, and it contains client IP
addresses. Under systemd the log goes to the journal instead. Suggested: document a
`logrotate` (copytruncate) example in DEPLOYMENT.md, or rotate from the sync loop.

### 10. `omi key import` accepts only hex (confusing, Agent 2)

Line 349. Many Nostr users hold their key as `nsec1...`. The error says "expected a 64-hex
secret key". Suggested: accept `nsec` by decoding it with `nak decode` (already a
dependency), or say in the error how to convert it. Also consider whether OMI keys should be
separate from social Nostr keys (privacy-and-security.md recommends a separate key).

### 11. No prebuilt strfry: the main obstacle to a five-minute install (assumption, Agent 1 and lead)

The first install must compile strfry (50 s on a fast laptop, several minutes on small
servers, plus installing about ten build packages). The installer already supports
`--strfry-binary`. Suggested: have CI publish strfry binaries for linux-amd64, linux-arm64
and darwin-arm64 built at the pinned commit as release assets, pin their SHA-256 in
`node/VERSIONS` like nak, and let `install.sh` download them by default with
`--build-strfry` as the source option. This keeps reproducibility (CI builds from the
pinned commit) and makes the quickstart a true five-minute path.

### 12. `omi validate` on signed records needs nak; on templates it does not (note)

From a plain checkout, `node/bin/omi validate --template FILE` works with no installation,
which is very useful for record authors and is now documented. `node/bin/omi validate
FILE` (signed records) fails with `cannot find nak; run install.sh or set OMI_NAK`. Fine,
but worth keeping: the validator should never require the full node for templates.

### 13. Policy plugin is tied to the Python that ran `omi start` (assumption, Agent 2)

`write_runtime_files` writes `sys.executable` into `policy-plugin.sh`. If that Python is
removed or upgraded in place (common with Homebrew Python) while the relay runs, the write
policy can no longer run and incoming events fail admission until `omi start` is run again
(not reproduced here; inferred from the generated script). It is regenerated on every start,
so a restart fixes it. Suggested: `omi doctor` could check that the interpreter in
`policy-plugin.sh` still exists.

### 14. `omi init --bind 0.0.0.0` is accepted silently (confusing, Agent 2)

`init` accepts any bind address, but `doctor` then fails `bound to loopback`, and the docs
tell operators to use a reverse proxy. Suggested: `init` prints a warning for non-loopback
binds.

### 15. macOS Homebrew dependency list not verified on a clean machine (assumption, Agent 1)

`brew install pkg-config libtool openssl zlib lmdb flatbuffers secp256k1 zstd libuv perl`
is repeated in install.sh, node/README.md, QUICKSTART.md and the operator guide. It worked
here, but this machine already had the packages. `libuv` and `libtool` may not be needed
for the pinned strfry. Suggested: a macOS CI job (`macos-14`, arm64) that installs exactly
this list on a clean runner and builds, and a `scripts/deps-macos.sh` mirroring
`deps-debian.sh` so the list lives in one place.

### 16. Top-level README does not point to the quickstart or docs (confusing, lead)

`README.md` line 43 says "Documentation: openmodelindex.org (planned)". A newcomer landing on
the repository has no pointer to QUICKSTART.md or docs/. Suggested: add a "Get started"
list after the status paragraph: QUICKSTART.md, docs/what-is-omi.md,
docs/operator-guide.md, and note that docs/site/ is the static version for
openmodelindex.org.

### 17. Python 3.8 floor is claimed but only 3.9 was exercised here (assumption, Agent 1)

macOS ships Python 3.9.6 with the command line tools; that is what ran. Ubuntu 24.04 has 3.12.
If 3.8 is a real promise, CI should run the unit tests on 3.8 (for example
`actions/setup-python` with 3.8 on the unit-test job).

### 18. Event timestamps vs local dates (note)

`omi search` prints dates in UTC; in the walkthrough a record published on 11 December
local time showed `2026-12-12`. Fine, but the operator guide says so implicitly via the
examples only. Suggested: label the column or use local time consistently with `omi status`,
which prints local time.

### 19. `omi-web` prints a Python traceback when strfry is not found (confusing, Agent 5)

Run from a checkout without `OMI_STRFRY` set, `node/bin/omi-web --home DIR` ends with a
traceback and `RuntimeError: cannot find strfry; set OMI_STRFRY` (`StrfrySource.__init__`,
`node/lib/omi_web.py` line 178, raised through `main`). Suggested: catch it in `main()` and
print one line, the way `omi` does with `OmiError`. Also consider looking in
`~/.local/omi/bin` or reading the node's install prefix, so a checkout and an install work
together.

### 20. `omi-web` logs search terms by default (privacy default, Agent 5)

With default settings, each request line is logged, for example
`omi-web: "GET /?q=secretterm HTTP/1.1" 200 -` (observed). IP addresses are not logged by
default, which is good, but the search terms are. OPERATOR-PROFILE.md asks to minimize
logs. Suggested: by default log the path without the query string (or log nothing), and
make full request logging an explicit option. Documented in privacy-and-security.md.

## Documentation changes made because of these findings

- QUICKSTART.md and the operator guide state measured times honestly and offer the
  `--strfry-binary/--nak-binary` path.
- `omi doctor` is shown after `omi init` everywhere.
- The port-in-use symptom is in troubleshooting.md and the operator guide.
- Multi-hop propagation needing a second round is explained.
- Duplicate publishing and fixed `created_at` are explained in submitting-records.md.
- Debian dependency instructions now point to `node/scripts/deps-debian.sh` instead of
  repeating the package list.
