"""Settings files agree with the codeminer R package, byte for byte.

Runs ``tests/r/settings_files.R`` with the installed codeminer R package, so
it is skipped when R or a codeminer with settings files is not installed.
"""

import json
import shutil
import subprocess
import warnings
from pathlib import Path

import pytest

from codeminer import (
    CodeMinerSettingsError,
    CodeMinerSettingsWarning,
    config,
    read_codeminer_settings,
    write_codeminer_settings,
)
from codeminer._settings import _settings_json

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "r" / "settings_files.R"
FIXTURES = HERE / "fixtures" / "settings"
RSCRIPT = shutil.which("Rscript")


def _has_r_settings_files():
    if RSCRIPT is None:
        return False
    result = subprocess.run(
        [
            RSCRIPT,
            "-e",
            'cat(requireNamespace("codeminer", quietly = TRUE) && '
            'exists("write_codeminer_settings", asNamespace("codeminer")))',
        ],
        capture_output=True,
        text=True,
    )
    return result.stdout.strip() == "TRUE"


pytestmark = pytest.mark.skipif(
    not _has_r_settings_files(),
    reason="needs R with a codeminer that has settings files",
)


def rscript(*args):
    subprocess.run([RSCRIPT, str(SCRIPT), *map(str, args)], check=True)


@pytest.fixture(autouse=True)
def reset_config():
    config.reset()
    yield
    config.reset()


@pytest.fixture(scope="module")
def r_written(tmp_path_factory):
    """A file written by R from the dummy database, and its metadata."""
    out = tmp_path_factory.mktemp("r")
    rscript("write", out)
    return out


def _python_redump(path):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", CodeMinerSettingsWarning)
        try:
            x = read_codeminer_settings(path)
        except CodeMinerSettingsError:
            return "ERROR"
    return _settings_json(x.settings, x.resolved, x.description, x.provenance)


@pytest.mark.parametrize(
    "name",
    sorted(p.name for p in FIXTURES.glob("*.json") if "schema" not in p.name),
)
def test_examples_read_the_same(tmp_path, name):
    """Each example reads to the same settings in R and Python: both write
    it back identically, or both refuse it."""
    out = tmp_path / "r.json"
    rscript("redump", FIXTURES / name, out)
    r_text = out.read_text(encoding="utf-8")
    py_text = _python_redump(FIXTURES / name)
    if r_text.startswith("ERROR"):
        assert py_text == "ERROR"
    else:
        assert py_text == r_text


def test_r_file_reads_in_python(r_written):
    path = r_written / "settings.json"
    x = read_codeminer_settings(path)
    assert x.settings["map_version"] == {"ICD-10 > Read v3": "UKB v4"}
    # Python writes the same layers back byte for byte
    assert _settings_json(
        x.settings, x.resolved, x.description, x.provenance
    ) == path.read_text(encoding="utf-8")


def test_python_writes_what_r_writes(r_written, tmp_path):
    """The same settings and tables give the same file, apart from provenance."""
    config.lookup_version = {"ICD-10": "UKB v4"}
    config.map_version = {"ICD-10 > Read v3": "UKB v4"}
    config.col_filters = {
        "mapping": {
            "Read v3 > ICD-10": {
                "mapping_status": ["E", "G"],
                "refine_flag": None,
                "element_num": [],
            }
        },
        "relationship": {"ICD-10": None},
    }
    metadata = json.loads((r_written / "metadata.json").read_text(encoding="utf-8"))
    r_doc = json.loads((r_written / "settings.json").read_text(encoding="utf-8"))
    path = write_codeminer_settings(
        tmp_path / "py.json",
        description=r_doc["description"],
        metadata=metadata,
        source=r_doc["provenance"]["source"],
    )
    py_doc = json.loads(Path(path).read_text(encoding="utf-8"))
    for doc in (r_doc, py_doc):
        del doc["provenance"]
    assert py_doc == r_doc


def test_python_file_reads_in_r(r_written, tmp_path):
    metadata = json.loads((r_written / "metadata.json").read_text(encoding="utf-8"))
    config.map_version = {"Read v3 > ICD-10": "UKB v4"}
    config.col_filters = {
        "mapping": {"Read v3 > ICD-10": {"mapping_status": ["E"]}},
        "lookup": {"ICD-10": None},
    }
    path = write_codeminer_settings(
        tmp_path / "py.json",
        description="Café – {braces}",
        metadata=metadata,
        source="py-test",
        database={"built_at": "2026-12-01T09:00:00Z", "schema_version": "5"},
    )
    out = tmp_path / "r.json"
    rscript("redump", path, out)
    assert out.read_bytes() == Path(path).read_bytes()
