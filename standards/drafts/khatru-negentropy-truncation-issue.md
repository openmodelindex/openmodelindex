# Draft upstream issue: khatru NIP-77 sessions silently truncate the set

Status: draft only, not filed. Target: fiatjaf.com/nostr (nostrlib), hosted on the NIP-34 git server at pyramid.fiatjaf.com. Filing would be a NIP-34 issue event (kind 1621) addressed to that repository announcement, signed by a project maintainer's key. The archived github.com/fiatjaf/khatru is not the right venue. Before filing, re-check master: the text below matches master `26892fc` (2026-11-09).

---

**Title:** khatru: NIP-77 session over a large set reconciles a truncated vector and reports success

**Summary.** When a NEG-OPEN filter matches more than `maxQueryLimit * 20` events, `UseEventstore` caps the query and `startNegentropySession` builds the negentropy vector from the first N results only. The client reconciles against that partial set, receives no error, and concludes the sync is complete. The missing events (the oldest ones) are never offered, on this or any later sync.

**Where.** `khatru/relay.go`, `UseEventstore`:

```go
maxLimit := maxQueryLimit
if IsNegentropySession(ctx) {
    maxLimit = maxQueryLimit * 20
}
return store.QueryEvents(filter, maxLimit)
```

and `khatru/negentropy.go`, `startNegentropySession`, which inserts whatever `QueryStored` yields into the vector and seals it. Introduced in `91548fa` (2025-12-01, "set max negentropy limit to 20x the default max limit").

**Reproduction** (relay with `UseEventstore(lmdb, 5)` so the cap is 100; 150 regular events of one kind):

```
strfry sync ws://127.0.0.1:18601 --dir down
  -> exit 0, "Set reconcile complete. Have 0 need 100", local store holds 100 of 150
  -> a second sync transfers nothing
nak sync ws://127.0.0.1:18601 ws://127.0.0.1:18602
  -> exit 0, destination holds 100 of 150
```

The kept events are the newest 100 (created_at 51 to 150 of 150).

**Why it matters.** NIP-77 describes `NEG-ERR` with reason `blocked` for exactly this situation ("Relays can optionally reject queries that would require them to process too many records"). Other implementations fail loudly: strfry returns `["NEG-ERR", id, "blocked: too many query results", N]` for filtered syncs over `maxSyncEvents`; nostream and the rust-nostr local relay fetch one extra item as a sentinel and return `blocked` if it is present. With khatru, archival or mirroring setups that rely on NIP-77 lose data without any signal, and two khatru relays can never converge on a set larger than the cap.

**Suggested fix.** Query one more than the cap and fail if the extra item arrives:

```go
// in UseEventstore
if IsNegentropySession(ctx) {
    maxLimit = maxQueryLimit*20 + 1
}

// in startNegentropySession, after filling the vector
if vec.Size() > rl.negentropyCap() {  // cap = maxQueryLimit*20, or a new MaxNegentropyEvents field
    return nil, errors.New("blocked: too many events for negentropy, narrow the filter")
}
```

`startNegentropySession` already turns a returned error into a `NEG-ERR`, so no envelope changes are needed. A separate `MaxNegentropyEvents` setting (default as today) would let archival relays raise the cap without raising the REQ limit.

**Workaround we use today** (no khatru change): an `OnRequest` hook that, for negentropy sessions only, counts matches and rejects above the cap:

```go
relay.OnRequest = func(ctx context.Context, f nostr.Filter) (bool, string) {
    if !khatru.IsNegentropySession(ctx) {
        return false, ""
    }
    n, err := store.CountEvents(f)
    if err != nil {
        return true, "error: could not count matching events"
    }
    if int(n) > negCap {
        return true, fmt.Sprintf("blocked: too many query results (%d > %d)", n, negCap)
    }
    return false, ""
}
```

With it the same test gives `NEG-ERR blocked: too many query results (150 > 100)` and a non-zero exit from both strfry and nak. It costs an extra count and leaves a small race (events written between count and query), which is why a fix inside the session is preferable.

---

Local evidence for the numbers above: [../compat/khatru-guard/](../compat/khatru-guard/) (run 2026-12-11).
