"""Test-only hook: with this directory on PYTHONPATH and OMI_TEST_SLOW=<seconds>, every `omi ingest`
safe point pauses that long (omi_ingest.Ingest._slow), so tests can stop a run while it is in progress.
Production code reads no such setting; this file is never installed."""
import os
import sys

try:
    _SLOW = max(0.0, float(os.environ.get("OMI_TEST_SLOW") or 0))
except ValueError:
    _SLOW = 0.0


class _Hook:
    """Sets Ingest._slow once omi_ingest has been imported."""

    def find_spec(self, name, path=None, target=None):
        if name != "omi_ingest":
            return None
        sys.meta_path.remove(self)
        import importlib.util
        spec = importlib.util.find_spec(name)
        if spec is None:
            return None
        loader = spec.loader
        orig = loader.exec_module

        def exec_module(module):
            orig(module)
            module.Ingest._slow = _SLOW

        loader.exec_module = exec_module
        return spec


if _SLOW:
    sys.meta_path.insert(0, _Hook())
