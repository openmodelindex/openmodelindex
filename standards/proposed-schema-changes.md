# Proposed SCHEMA.md and OPERATOR-PROFILE.md changes (for the lead)

Status: proposals from the standards workstream, 2026-12-11. The standards workstream does not own SCHEMA.md or OPERATOR-PROFILE.md; nothing below has been applied. Each change is a clarification or a convention. None changes the wire format, the kinds, or what the current validator accepts or rejects. Reasons are in [STATUS.md](STATUS.md).

Line numbers refer to SCHEMA.md at commit `35a4ebc` and OPERATOR-PROFILE.md at `44499ac`.

## S1. Kind 7864 status (SCHEMA.md line 12)

Reason: STATUS.md section 1. Records the registry check and the registration route.

```diff
-- Kind 7864: provisional regular listing for packages without a v1 locator, including IPFS-only, v2-only and HTTPS-only. This number is experimental, not registered or reserved for OMI. Check the current kind registry and coordinate before any public interoperability. Do not publish it to unrelated relays.
+- Kind 7864: provisional regular listing for packages without a v1 locator, including IPFS-only, v2-only and HTTPS-only. This number is experimental and not yet registered. It was unused in the NIPs kind table and in registry-of-kinds on 2026-12-11. Register it through registry-of-kinds (draft in standards/drafts/kind-7864-package-listing.md) before any public interoperability. Do not publish it to unrelated relays until then. Do not make `x` optional in kind 2003 instead: current NIP-35 clients show or drop such events incorrectly.
```

## S2. Category tag recommendation (SCHEMA.md line 33)

Reason: STATUS.md section 6. dtan uses the first three `t` tags as the category path when no `tcat` exists, which would file OMI listings under `omi-v0.2`.

```diff
-... Optional repeated tags: ["base_model", upstream_reference], ["t", category], ["i", "tcat:ai,model,..."], file and hash tags below. Category t tags are not required. ...
+... Optional repeated tags: ["base_model", upstream_reference], ["t", category], ["i", "tcat:ai,model,..."], file and hash tags below. Category t tags are not required. Kind 2003 listings SHOULD include one ["i", "tcat:ai,model,..."] tag so that generic NIP-35 clients categorize them. ...
```

## S3. Locator prefix spelling (SCHEMA.md section 3 table, lines 44 and 45)

Reason: STATUS.md sections 2 and 4. Makes the relation to magnet links and to NIP-73's URL type explicit.

```diff
-| ["i", "btmh:1220..."] | v2 SHA-256 multihash (1220 followed by 64 lowercase hex); at most one |
-| ["i", "ipfs:<CID>"] | Package-level IPFS CID, directory or single-file package; use a real CID parser and normalize to CIDv1 base32 on publication |
+| ["i", "btmh:1220..."] | v2 SHA-256 multihash (1220 followed by 64 lowercase hex); at most one. The value after `btmh:` is exactly the `xt=urn:btmh:` value of a BEP 9 magnet |
+| ["i", "ipfs:<CID>"] | Package-level IPFS CID, directory or single-file package; use a real CID parser and normalize to CIDv1 base32 on publication. Written `ipfs:` without `//`; `ipfs://` is the link form, not the tag form |
```

## S4. Label relay hint and outside visibility (SCHEMA.md lines 71 and 75)

Reason: STATUS.md section 3. NIP-32 says relay hints SHOULD be present; generic clients ignore labels and supersedes links.

```diff
-Kind 1985 has required ["L","org.openmodelindex"], ["l", claim, "org.openmodelindex"], ["e", target_event_id] (optional NIP-32 relay hint), and profile marker.
+Kind 1985 has required ["L","org.openmodelindex"], ["l", claim, "org.openmodelindex"], ["e", target_event_id] (NIP-32 relay hint SHOULD be included when known; validators accept it absent), and profile marker.
```

```diff
-... No automatic global reputation or remote deletion. Warnings do not make a model definitively safe/unsafe.
+... No automatic global reputation or remote deletion. Warnings do not make a model definitively safe/unsafe. Withdrawal labels and supersedes links are OMI conventions: generic NIP-35 clients do not read kind 1985 or supersedes and will keep showing withdrawn or corrected listings. NIP-09 kind 5 stays refused because unmodified strfry deletes on ingest.
```

## S5. Index snapshot listings (new paragraph at the end of SCHEMA.md section 2)

Reason: STATUS.md section 8 and drafts/snapshot-distribution.md. Lets snapshots be announced and replicated as ordinary 2003 listings without a new kind.

```diff
+Index snapshot listings: a listing whose package is an OMI snapshot file carries ["t","omi-snapshot"], ["format","omi-snapshot-0.2"], revision equal to the SHA-256 of the snapshot JSONL, and ["i","sha256:<same hex>"]. Search interfaces exclude these from model results by default. A snapshot listing is a pointer only; imported events are validated individually.
```

## S6. Prefix registration (SCHEMA.md section 7, line 85)

```diff
-Resolve kind allocation and extension prefixes with upstream maintainers, freeze tag grammar ...
+Resolve kind allocation (registry-of-kinds) and extension prefixes (NIP-73 content hash proposal and NIP-35 btmh amendment, drafts in standards/drafts/) with upstream maintainers, freeze tag grammar ...
```

## O1. NIP-77 completeness test and khatru guard (OPERATOR-PROFILE.md line 26)

Reason: STATUS.md section 7. Records today's result and a known working mitigation without weakening the requirement.

```diff
-Khatru's observed silent truncation is a blocker for certifying that implementation. Raising its query limit alone is not a proof of completeness; require a complete-set guarantee or explicit failure and retest. Existing research establishes local feasibility, not conformance with this draft.
+Khatru's observed silent truncation is a blocker for certifying that implementation. It is still present on khatru master (fiatjaf.com/nostr 26892fc, 2026-11-09). Raising its query limit alone is not a proof of completeness; require a complete-set guarantee or explicit failure and retest. An OnRequest hook that counts matches for negentropy sessions and answers `blocked:` above the cap turned the silent loss into NEG-ERR in local tests (standards/compat/khatru-guard/); a khatru-based node must ship such a guard or an upstream fix and pass the truncation test. strfry, nostream and the rust-nostr relay already fail explicitly. Existing research establishes local feasibility, not conformance with this draft.
```

## O2. Reproducible snapshots (OPERATOR-PROFILE.md table row "Portable state")

```diff
-| Portable state | Export original JSONL events with manifest; restore offline and reconcile; no private keys or logs in exports. |
+| Portable state | Export original JSONL events with manifest, sorted by (created_at, id) so identical event sets give identical files; gzip without timestamps; restore offline and reconcile; no private keys or logs in exports. |
```
