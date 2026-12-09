"""Copy the settings file examples from the codeminer R package.

The R package defines the settings file format, and ships an example file
for each edge case, a README listing the expected result of each, and a JSON
Schema (``inst/extdata/settings/`` on its main branch). The tests read local
copies in ``tests/fixtures/settings/``, so they run offline;
``tests/test_settings_fixtures.py`` checks the copies still match upstream.

Run from the repository root after the format changes upstream::

    uv run python scripts/sync_settings_fixtures.py
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

REPO = "codeminer-io/codeminer"
REF = "main"
UPSTREAM_DIR = "inst/extdata/settings"
FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "settings"


def _get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "codeminer-py"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.read()


def upstream_files() -> dict[str, bytes]:
    """The upstream examples, by file name."""
    listing = json.loads(
        _get(f"https://api.github.com/repos/{REPO}/contents/{UPSTREAM_DIR}?ref={REF}")
    )
    return {
        entry["name"]: _get(
            f"https://raw.githubusercontent.com/{REPO}/{REF}/{UPSTREAM_DIR}/"
            f"{entry['name']}"
        )
        for entry in listing
        if entry["type"] == "file"
    }


def main() -> int:
    files = upstream_files()
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for old in FIXTURES.iterdir():
        if old.is_file() and old.name not in files:
            old.unlink()
            print(f"Removed {old.name}")
    for name, content in sorted(files.items()):
        (FIXTURES / name).write_bytes(content)
    print(f"Copied {len(files)} files from {REPO}@{REF} to {FIXTURES}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
