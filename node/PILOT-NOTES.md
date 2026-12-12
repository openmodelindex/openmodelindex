# Pilot implementation notes (Phase 1)

Findings from building and testing the pilot node against draft 0.2 of README, PROTOCOL,
SCHEMA, OPERATOR-PROFILE and ROADMAP. Where the node had to choose, the choice is listed
here with a proposed correction for the spec authors to accept, change or reject.

Items 1, 2, 4, 5, 6 and 7 were applied to the specification as marked clarifications on
2026-12-12 (security and reliability review, section 14). They state what the node already
did. The validator tightening listed in section 14 (unpaired surrogates, created_at above
2^53-1, malformed sig strings, non-canonical CIDs) only rejects events that strfry or any
CID reference parser would also refuse or could not store faithfully.

Status key: **Proposed correction** (spec text change suggested), **Clarification**
(spec is ambiguous; the node's reading is stated), **Upstream** (behavior of strfry or nak
the spec should know about), **Open** (not resolved by the pilot).

---

## 1. Sync completeness when several peers sync at once (Clarification)

**Applied** as a clarification in PROTOCOL.md, Bidirectional synchronization.

PROTOCOL.md says a client must report partial transfer distinctly and must not treat a
reconciliation of IDs alone as proof of transfer. The node checks every transfer with a
second, read-only reconciliation (`strfry sync --print-missing`).

Testing found that a correct sync can still show differences afterwards: while node B
syncs with A and C at the same time, events B receives from A arrive after B's session with
C started. The check against C then sees them as "still different". This is not a
failure, but a strict reading of the spec would call it partial and back off.

The node repeats the transfer (default up to 3 passes, `max_passes`) before calling a
result partial. Real failures still surface; concurrent arrivals do not.

**Proposed text** (PROTOCOL.md, Synchronization): "Differences caused by events that
arrived on either side after the session began are not partial results; implementations
may re-run the transfer within the same round before reporting."

## 2. Separate "policy difference" from "complete" (Proposed correction)

**Applied** as a clarification in PROTOCOL.md, Bidirectional synchronization.

When peers have different local policies, some events stay different on every round by
design. The spec asks for rejected events to be reported distinctly, but does not name the
outcome. The node reports four statuses: `complete`,
`complete-with-policy-differences`, `partial`, `failed`. Policy differences do not trigger
backoff (PROTOCOL.md: "persistent policy disagreement should not trigger tight retry loops").

A difference counts as a policy difference only if one side refused that exact id
during the same session. strfry's own refusals (bad signature, bad id, timestamp out of
range) are counted along with OMI policy refusals.

**Proposed text**: name these four outcomes in PROTOCOL.md so implementations and
operators use the same terms.

## 3. Refused events are re-offered every round (Upstream, measured)

strfry has no memory of what a peer refused, so each round sends refused events
again and the peer refuses them again. PROTOCOL.md says to add rejected-ID suppression only
if a measured need exists. At pilot scale (tens of refused events per peer) the cost was
not measurable against the sub-second no-change sync. No suppression was added.
Re-measure if a peer refuses thousands of events.

## 4. Withdrawal and supersession are checked when displayed (Clarification)

**Applied** as a clarification in SCHEMA.md section 5.

SCHEMA.md: a withdrawal is meaningful only if its author equals the target's author;
only same-author targets may be superseded. These checks cannot happen at admission,
because the target may arrive later than the label or correction (tested: a withdrawal
published on one node before its target reached it). The node therefore admits both and
applies the author check in `omi show`.

**Proposed text** (SCHEMA.md, Withdrawal): "Admission does not require the target to be
present. Author matching is evaluated when the listing is presented."

## 5. Control and direction-changing characters (Proposed correction)

**Applied** as a clarification in SCHEMA.md section 6.

SCHEMA.md forbids control characters only in file paths. Listings are printed in
terminals and later in web pages, so a title containing terminal escape sequences or
right-to-left override characters (for example `model‮gnp.exe`) can disguise
content or alter the operator's terminal.

The node rejects C0 and C1 control characters, DEL and Unicode bidirectional formatting
characters (U+200E, U+200F, U+202A to U+202E, U+2066 to U+2069) in every tag value, and in
the content except for newline and tab. Output in the CLI also escapes them.

This is stricter than the draft, so a node following the draft literally would accept
events this node refuses. Those show up as policy differences (item 2), which is safe.

**Proposed text** (SCHEMA.md, Limits): "Reject C0/C1 control characters and Unicode
bidirectional formatting characters in all tag values and in content (newline and tab
allowed in content)."

## 6. CIDv0 at admission versus publication (Clarification)

**Applied** as a clarification in SCHEMA.md section 3.

SCHEMA.md: "normalize to CIDv1 base32 on publication". The node reads this as:

- `omi publish` converts `ipfs:Qm...` (CIDv0) to CIDv1 base32 before signing;
- admission accepts only canonical lowercase CIDv1 base32 and never rewrites signed events.

CID parsing is about 60 lines of standard-library Python. No maintained CID library
exists in the Python standard library, and adding a dependency would conflict with the
minimal-dependency goal. The test vectors include the IPFS documentation example.

**Proposed text**: state explicitly that relays reject non-canonical CIDs rather than
normalizing them.

## 7. Publishing limits through NIP-11 (Upstream, Proposed correction)

**Applied** as a clarification in SCHEMA.md section 6.

SCHEMA.md: "Limits are local operational policy; publish them." strfry's NIP-11
document has a fixed `limitation` object (`max_limit`, `max_message_length`,
`max_subscriptions`) and no way to publish event size, tag count or timestamp bounds.
The node puts its limits in the NIP-11 `description` text, which is readable but not
machine-readable.

**Proposed text**: "Publish limits in NIP-11 where the relay supports it, otherwise in
the operator's documentation."

## 8. Ingestion paths and strfry behavior (Upstream)

Confirmed by the conformance suite:

| Path | What checks it |
|---|---|
| WebSocket EVENT (publish, peers pushing) | strfry signature check, then OMI plugin (profile + policy) |
| `omi sync` (both directions) | same, on each receiving side |
| `omi import` | strict JSON parse, profile, manifest, batch signature check, then WebSocket upload to the local relay, so the plugin applies |

- `strfry import` bypasses the write-policy plugin (research finding). The node never uses
  it. The conformance suite uses it only to build a deliberately unfiltered foreign relay.
- strfry's JSON parser rejects duplicate object keys on the WebSocket path, so the
  plugin never sees them. `omi import` rejects them itself before upload.
- `strfry upload` waits forever if the relay answers an event with a NOTICE instead of OK
  (it does for unparseable JSON). `omi import` filters such lines first and also applies
  a timeout.
- `strfry upload` also never finishes if the relay goes away mid-upload: it reconnects
  silently and waits for answers to events that were lost. `omi import` watches the relay
  and stops with an error as soon as it dies or nothing happens for `idle_timeout`.
- If the write-policy plugin crashes, exits, hangs (10 s) or answers with a wrong id,
  strfry rejects that event with `error: internal error` and starts a fresh plugin for the
  next one. Fail-closed behavior verified against the pinned commit
  (tests/security/test_relay_failures.py).
- When the disk fills, strfry keeps running and answers each write with
  `Write error: ... MDB_SHORT_WRITE` (or `MDB_MAP_FULL`). The database stayed consistent
  after restart in testing. `omi import` reports these as failures (exit 1), not as policy
  rejections, and `omi sync` reports `partial`.
- After `kill -9` of the relay during heavy writes, LMDB recovered on restart with no
  manual step, and a repeated import completed idempotently.
- strfry's default refuses events older than three years. The node raises the bound to
  100 years, because OMI must keep historical listings (tested with a 2015 listing).
  Other relays with defaults will silently drop old listings.

## 9. Privacy of logs (Resolved for the node's own files)

OPERATOR-PROFILE.md: "Minimize logs". strfry's relay log records the client IP address of
every connection ("Connect from", "Disconnect from") and has no option to turn that off;
its `relay.logging` options only control message dumps, which the node keeps off.

The node now enforces `[logs] retention_days` (default 7) on `logs/relay.log`: it is copied
to `relay.log.1` and truncated in place every retention/2 days or when it exceeds
`max_bytes`, and `relay.log.1` is replaced at each rotation, so no line survives longer
than the retention period. This runs on `omi start`, every `omi sync` round (the loop
service runs one every few minutes) and `omi doctor`. `retention_days = 0` sends relay output
to /dev/null and deletes existing relay logs. `rejected.log` and `sync.log` hold event ids,
pubkeys and peer URLs, never client IPs.

Not covered: in `omi start --foreground` (systemd, containers) strfry writes to stdout, so
retention is the job of journald (`MaxRetentionSec=`) or the container runtime. A reverse
proxy (Caddy) keeps its own access log with IPs; its retention is set in the proxy.

## 10. Provisional identifiers (Open, unchanged)

Kind 7864 and the `btmh:`, `ipfs:` and `sha256:` i-tag prefixes are used exactly as the
draft specifies. They remain unregistered, so the node advertises only NIPs 1, 11 and 77,
and the README warns operators not to send these events to unrelated relays.

## 11. Snapshot manifest fields (Clarification)

OPERATOR-PROFILE.md lists format version, profile marker, count, bytes and SHA-256. The
node adds `file` (the snapshot name), `created_at`, and `compressed` (name and encoding when
gzipped). The digest and size always refer to the uncompressed JSONL, so the same
snapshot compressed in different ways has one identity.

## 12. Measured performance (installed package, Apple M-series laptop)

| Operation | 10,000 events | 100,000 events |
|---|---|---|
| `omi import` through full admission | 11.5 s | 125 s |
| restore a snapshot into an empty node (manifest + full admission) | 11.8 s | 124 s |
| bootstrap an empty node with `omi sync` | 5.3 s | 55 s |
| sync with 1% divergence on each side | 0.3 s | 1.1 s |
| sync with no changes | 0.2 s | 0.2 s |
| database size | 32 MB | 272 MB |

Complete ID sets matched in every run. Raw output is in `tests/last-scale-100k.txt`. Two
of the 100k steps took 7 to 20 times longer in some runs. The macOS power log shows the
laptop in maintenance sleep during those windows, so those runs measure the machine, not
the node. The figures above are from steps run while the machine was awake. They should be
re-measured on an always-on Linux host.

Import and bootstrap speed (about 800 events per second) is limited by the per-event
Python policy plugin. That is fast enough for the pilot. A compiled plugin would be the
first optimization if needed.

## 13. Not yet tested

- Linux (any distribution) and Raspberry Pi. The installer and systemd units are written
  for Linux but were run only on macOS.
- Independent hosts over the internet with TLS. All multi-node tests used loopback.
- Long-running operation (days). Disk-full behavior was tested on macOS with a 40 MB
  disk image (section 14).

## 14. Security and reliability review (2026-12-12)

An adversarial review of omi_cli.py, omi_validate.py and omi-policy. Each fixed issue has
a regression test in `tests/test_security.py` (no relay needed) or
`tests/security/test_relay_failures.py` (real strfry; run separately, see its header).

| Issue | Severity | Fix |
|---|---|---|
| `omi stop` could SIGTERM an unrelated process when a stale pid file pointed at a reused pid | High | pid is accepted only if the process command line is this node's strfry |
| `omi start` printed "relay started" when another program already held the port | High | port probed before start; success needs our process alive after NIP-11 answers |
| Import hung for up to 120 s + n/50 s after the relay died (strfry upload reconnects forever) | High | watchdog stops the upload when the relay dies or makes no progress |
| Disk-full write errors were reported as "rejected by policy" (exit 2 PARTIAL) | High | classified as failures (exit 1); sync reports partial |
| Unbounded memory: import read the staged file whole, kept every id, and captured all upload output; search/show loaded the whole database; sync captured all strfry output | Medium | streaming everywhere; signatures checked in 4 MiB chunks with bisection; search keeps only the top `--limit`; show uses id and `#e` filters |
| Two `omi sync` processes for one node raced on state | Medium | `state/sync.lock` (flock); a second run exits 1, a loop round is skipped |
| Sync could be reported complete from exit status 0 alone | Medium | also requires the reconciliation line and the final writer flush; NEG-ERR and connection errors are named |
| `omi sync --peer` was not validated (a value like `--dir=down` reached strfry as an option) | Medium | validated like `peer add`; `--insecure` added for non-loopback ws:// |
| Export: no space check, traceback and leftover `.partial` on a full disk, followed planted symlinks in a shared `--out`, gzip made a second full copy | Medium | free-space check before and during export, exclusive create without following symlinks, gzip written in one pass, cleanup on failure |
| Export was not reproducible (strfry orders same-second events by insertion) | Low | lines sorted by (created_at, id), gzip without name or time, manifest `order` field; spill to disk for huge same-second runs |
| Truncated or corrupt gzip snapshot caused a traceback; no decompression ratio bound | Medium | clean error; `max_gzip_ratio` (default 50) enforced while streaming |
| Validator raised on hostile input: unpaired surrogates (UnicodeEncodeError), deep nesting (RecursionError) | Medium | rejected with a reason; nesting limit 8; derived views skip malformed tags |
| Validator accepted created_at beyond 2^53-1 and malformed sig strings | Low | rejected |
| CID parser accepted non-minimal varints and some invalid base32 lengths | Low | rejected; 29 vectors checked against go-cid committed in fixtures/cid-vectors.json |
| strfry and the plugin inherited the operator's whole environment (keys, tokens, proxies) | Medium | minimal environment allowlist for every strfry child |
| Key creation: check-then-replace race could overwrite an existing key; `key import` echoed the key on a terminal | Low | exclusive link of a 0600 file; getpass on a terminal; nsec1 accepted (decoded by nak via stdin) |
| NIP-11 self-check honored proxy variables and redirects | Low | no proxy, no redirects; response parsed with size and depth limits |
| Manifest read whole into memory; `events: true` equal to 1 | Low | read bounded, strict integer types |
| Traceback on missing files and other OS errors | Low | clean `omi: ...` message |
| Policy plugin with OMI_HOME unset used the current directory's policy | Low | refuses everything |

Checked and found safe (tests or source review): strfry's sync exits non-zero on disconnect,
NEG-ERR and idle timeout and flushes its writer on exit; the plugin fails closed;
`strfry upload` and the relay ignore SIGPIPE; LMDB recovers after `kill -9`; the node
never fetches URLs from events (only the local NIP-11 address is requested).

Decisions:
- Peer URLs may point to private and LAN addresses. Peers are explicit operator
  configuration, never taken from events, so this is not a request-forgery path; plain
  ws:// stays limited to loopback without `--insecure`.
- The CID parser accepts any codec and multihash code structurally, like go-cid and
  js-multiformats (the Python `multiformats` package rejects unregistered codes). OMI adds
  only canonical-form rules.

Open:
- A malicious peer can write newlines into strings that strfry logs (NOTICE text, OK
  messages), so it can forge lines in the sync output. The worst outcome is a wrong
  status for that peer's own data (for example "policy difference" instead of "partial"),
  which the peer could also cause by simply withholding events. No event is admitted or
  lost through this. A fix needs structured output from strfry.
- Retention in foreground mode depends on journald or the container runtime (section 9).
- The 64 GiB LMDB mapsize assumes a 64-bit system with sparse files; on file systems
  without sparse files the data file still grows only as used (tested on HFS+).
