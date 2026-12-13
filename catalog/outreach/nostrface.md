# Draft message to NostrFace (not sent)

Status: draft for the project owner. Nobody has contacted NostrFace. Contacts it publishes:
https://x.com/nostrface (named in its Terms for operator notices), https://github.com/nostrface/nostrface,
NIP-05 `_@nostrface.co`.

---

Hi, I run Open Model Index (OMI, https://github.com/openmodelindex/openmodelindex), an open,
signed index of open-weight model packages on Nostr. It lists facts only (names, revisions,
licenses as declared upstream, file hashes, torrent infohashes) and never hosts weights.

We would like to read your signed kind 2003 catalog from wss://relay.nostrface.co and, for
model packages whose files we can check independently against Hugging Face, publish our own
listing that credits your event (event id and your indexer key
abab7fb1...6d46742). We would copy identifiers only (repository, revision, infohashes, file
paths, sizes and your sha256 tags), never your descriptions, trackers or web seeds, and nothing
you mark as imported from Pirate Face. We would only read, never publish to your relay, and keep
to a small request budget (a few hundred events per hour at most).

Three questions:

1. Do you allow this reuse and republication of your signed catalog metadata, and under what
   terms (for example CC0 or ODC-By, or attribution only)?
2. Is automated read access to relay.nostrface.co welcome, and is there a rate or method you
   prefer (REQ paging, or /snapshot.json)?
3. Are there records you do not want reused, for example ones you relay from other indexes?

Until you answer, our integration stays switched off by default and publishes nothing. Happy to
also talk about a shared set of NIP-35 tags (separate pieces-root and SHA-256 tags, model
versus dataset, withdrawal) if that is useful to you.

Thanks.
