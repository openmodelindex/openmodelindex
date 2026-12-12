Fake, offline source data for node/tests/test_ingest.py (not real archives or models).
6529/: a fake 6529-ai registry at two commits (15544915f1aac8134777b28c185c72c8145593d9, 47c9c01d2e30da2c14bab233e9d609441042e800); the second adds gamma-2b and leaves the
other manifests unchanged. broken-entry has a wrong manifestSha256 (malformed). beta-7b has a
conditional license. openface/: a fake catalog (one model, one dataset, one malformed line).
hf/: fake Hugging Face API answers. Served by the test's FixtureWeb; never fetched from the network.
