# Archive importers (work in progress)

`omi_import_archive.py` converts public metadata from OpenFace and the 6529 AI registry into unsigned OMI 0.2 templates for `omi publish`. Python 3.8+ standard library only; never downloads weights.

Subcommands: `fetch` (cached, rate limited), `convert` (templates, claims for labels, summary with rejection and review reasons, state file and `--existing` node events for deduplication and supersedes corrections), `validate`, `diff`, `labels`.

Key rules implemented:
- Kind 2003 when a v1 infohash exists, else kind 7864 (IPFS folder CID only when the folder holds exactly the entry's files).
- Files carry sha256 and role; oversized lists are inlined partially with files_complete=false and a note, or an omi-manifest-0.2 file is written when `--manifest-base-url` is given.
- Archive attestations become labels with result "unknown" whose method states exactly what the archive claimed. origin_match "confirmed" is emitted only after the importer's own declared-hash comparison against the Hugging Face API. package_equivalence and publisher_confirmation are never produced; shared weight digests are reported as related packages only.
- created_at defaults to the source record time, so re-publishing an unchanged template gives the same event id.

Not done yet: tests (node/tests/test_import*.py), full documentation, catalog/initial and catalog/review datasets, local two-node publish test. See catalog/LICENSING.md for data terms.
