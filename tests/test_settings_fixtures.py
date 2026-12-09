"""Check the settings file examples still match the codeminer R package.

``tests/fixtures/settings/`` holds copies of ``inst/extdata/settings/`` from
codeminer's main branch on GitHub, so the other tests run offline. This test
fetches the upstream files and fails if they differ: run
``uv run python scripts/sync_settings_fixtures.py`` to update the copies, then
check what changed in the format. Skipped when GitHub cannot be reached.
"""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "settings"


def _sync_module():
    spec = importlib.util.spec_from_file_location(
        "sync_settings_fixtures", ROOT / "scripts" / "sync_settings_fixtures.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_fixtures_match_upstream():
    sync = _sync_module()
    try:
        upstream = sync.upstream_files()
    except OSError as e:  # offline, or rate-limited by GitHub
        pytest.skip(f"Cannot reach GitHub: {e}")
    local = {p.name: p.read_bytes() for p in FIXTURES.iterdir() if p.is_file()}
    assert sorted(local) == sorted(upstream), (
        "The upstream examples have changed. Run " "scripts/sync_settings_fixtures.py."
    )
    changed = [name for name in upstream if local[name] != upstream[name]]
    assert not changed, (
        f"These examples differ from upstream: {changed}. Run "
        "scripts/sync_settings_fixtures.py."
    )
