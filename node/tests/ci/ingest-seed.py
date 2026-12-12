"""Seed a container node's ingest cache from the offline test fixtures (compose test only).

    python3 ingest-seed.py OMI_HOME TESTS_DIR

TESTS_DIR holds a copy of node/tests/test_ingest.py and node/tests/fixtures/ingest. One review
run is made with the fixtures' fake web (FixtureWeb) as the fetcher's opener, so the import cache
in OMI_HOME/ingest/cache then holds every source document; later runs with --offline (the
container's OMI_INGEST_OFFLINE=1) read only that cache and never touch the network. Review mode:
nothing is signed or published. Prints the run summary as JSON.
"""
import json
import os
import sys

home, tests = sys.argv[1], sys.argv[2]
sys.path.insert(0, os.environ.get("OMI_LIB") or "/opt/omi/lib/omi")
import omi_cli as CLI  # noqa: E402
import omi_ingest as G  # noqa: E402

sys.path.insert(1, tests)
from test_ingest import FixtureWeb  # noqa: E402

node = CLI.Node(home)
s = G.Settings(mode="review", sources=("6529", "openface"), auto_publish=())
f = G.make_fetcher(os.path.join(home, "ingest", "cache"), offline=False, max_requests=s.max_requests,
                   timeout=10, retries=0, min_interval=0, opener=FixtureWeb())
code, sm = G.Ingest(node, s, fetcher=f).run()
print(json.dumps({"exit": code, "ok": sm.get("ok"), "counts": sm.get("counts"), "errors": sm.get("errors")}))
sys.exit(code)
