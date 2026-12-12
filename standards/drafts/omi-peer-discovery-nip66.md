# Draft: optional peer discovery with NIP-66 (OMI-internal)

Status: design draft for OMI, not an upstream proposal and not implemented. Peers stay explicit; this only produces suggestions an operator can accept. Deferrable: nothing in the pilot or a first public network needs it.

## Goal

Let an operator find other OMI nodes without a central list, using an existing event kind, without letting anyone add peers to a node remotely.

## What NIP-66 provides (master `f6a79e4`)

Kind 30166 (addressable, `d` = normalized relay URL) describes a relay. Indexed tags include `N` (supported NIPs), `k` (accepted kinds, `!` prefix for refused), `t` (topics), `R` (requirements such as `auth`, `!payment`) and `n` (network). Kind 10166 announces a monitor. NIP-66 says clients MUST NOT depend on 30166 data and SHOULD NOT trust a single source. 30166 events are normally written by monitors, but nothing restricts who signs one.

## Smallest safe design

**Announce (opt-in, per node).** `omi peers announce` (hypothetical command) signs, with an operator key the operator chooses, one event:

```json
{
  "kind": 30166,
  "content": "",
  "tags": [
    ["d", "wss://node.example.org/"],
    ["n", "clearnet"],
    ["N", "11"], ["N", "77"],
    ["k", "2003"], ["k", "7864"], ["k", "1985"],
    ["R", "!auth"], ["R", "!payment"],
    ["t", "omi-v0.2"]
  ]
}
```

The node's NIP-11 document should carry the same `pubkey`, so a reader can check that the announcement was made by the relay's operator and not by a third party.

**Carry.** OMI relays would need to accept kind 30166 with the `omi-v0.2` topic only, at most a few KiB, and treat it as replaceable per (pubkey, d). This is the only policy change. Alternatively nodes never store 30166 and the operator queries a general relay of their choice.

**Discover (manual).** `omi peers discover` queries the node's already-configured peers for `{"kinds":[30166],"#t":["omi-v0.2"]}`, then for each candidate:

1. Require `wss://` and a public hostname (no IP literals in private ranges, no `ws://`).
2. Fetch its NIP-11 document once, with a short timeout and size cap; require `supported_nips` to include 77 and the `pubkey` to equal the 30166 author.
3. Run one bounded REQ (`limit` 1) to confirm it answers.
4. Print the candidate with who announced it and when. Never write to the peer list.

**Never.** No automatic peering, no background crawling, no following of URLs found in other tags, no trust in a single announcer, no use of non-OMI 30166 events (Lighthouse publishes 30166 with its own `r`/`name`/`nip` tags and JSON content; those are ignored because they lack the topic tag).

## Risks and limits

- Anyone can announce a URL. The NIP-11 `pubkey` check only shows the announcer controls the relay; it says nothing about honesty. Accepting a peer remains a human decision, and sync already validates every event.
- Announcements spread only as far as nodes that accept 30166, so discovery is local to the part of the network one already peers with. That is acceptable for a suggestion feature.
- Open PRs #2241 and #2257 may add `W`/attribute tags and NIP-32 `l` labels to 30166; the design should switch to whatever filterable field lands, keeping `t` as a fallback.
- Open PR #2314 (kind 10100 relay self-declaration with a retention horizon) would be a better fit for self-announcement if merged; revisit then.
