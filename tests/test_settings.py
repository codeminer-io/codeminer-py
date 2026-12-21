"""Tests for settings files: read, write and apply.

The format is defined by the codeminer R package. ``tests/fixtures/settings/``
holds copies of its example files (see ``scripts/sync_settings_fixtures.py``),
and ``README.md`` there lists the expected result of each.
"""

import json
import warnings
from pathlib import Path

import pandas as pd
import pytest

import codeminer
from codeminer import (
    CodeMinerSettings,
    CodeMinerSettingsError,
    CodeMinerSettingsWarning,
    config,
    read_codeminer_settings,
    use_codeminer_settings,
    write_codeminer_settings,
)
from codeminer._settings import _source_label

FIXTURES = Path(__file__).parent / "fixtures" / "settings"


@pytest.fixture(autouse=True)
def reset_config():
    config.reset()
    yield
    config.reset()


def fixture(name):
    return FIXTURES / name


def spec(**columns):
    """A column filter specification, as the metadata stores it (JSON)."""
    return json.dumps(
        {
            col: {"values": values, "defaults": defaults}
            for col, (values, defaults) in columns.items()
        }
    )


def metadata(with_v2=True):
    """Table metadata in the shape ``get_codeminer_metadata()`` returns.

    SNOMED CT lookup version v2 adds a column, ``moduleId``, that is filtered
    by default.
    """
    lookup = [
        {
            "code_type": "SNOMED CT",
            "lookup_version": "v1",
            "col_filters": spec(active_concept=(["0", "1"], ["1"])),
        },
        {"code_type": "ICD-10", "lookup_version": "UKB v4", "col_filters": None},
    ]
    relationship = [
        {
            "code_type": "SNOMED CT",
            "relationship_version": "v1",
            "col_filters": spec(active=(["0", "1"], ["1"])),
        }
    ]
    if with_v2:
        lookup.append(
            {
                "code_type": "SNOMED CT",
                "lookup_version": "v2",
                "col_filters": spec(
                    active_concept=(["0", "1"], ["1"]),
                    moduleId=(["a", "b"], ["a"]),
                ),
            }
        )
    mapping = [
        {
            "from_code_type": "Read v3",
            "to_code_type": "ICD-10",
            "map_version": "UKB v4",
            "col_filters": spec(mapping_status=(["E", "G", "D", "R"], ["E", "G", "D"])),
        }
    ]
    return {
        "lookup": pd.DataFrame(lookup),
        "relationship": pd.DataFrame(relationship),
        "mapping": pd.DataFrame(mapping),
    }


def read_quietly(path):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", CodeMinerSettingsWarning)
        return read_codeminer_settings(path)


def settings_warnings(record):
    return [
        w.message.warning_type
        for w in record
        if isinstance(w.message, CodeMinerSettingsWarning)
    ]


# ---------------------------------------------------------------------------
# Reading the example files (expected results from fixtures/settings/README.md)
# ---------------------------------------------------------------------------


class TestReadExamples:
    def test_example(self):
        x = read_codeminer_settings(fixture("example.json"))
        assert isinstance(x, CodeMinerSettings)
        assert x.description.startswith("SNOMED CT on one release")
        assert x.settings == {
            "lookup_version": {"SNOMED CT": "uk_sct2mo_43.1.0"},
            "relationship_version": {"SNOMED CT": "uk_sct2mo_43.1.0"},
            "col_filters": {"relationship": {"SNOMED CT": None}},
        }
        assert x.resolved["map_version"] == {"Read v3 > ICD-10": "UKB v4"}
        assert x.resolved["col_filters"]["lookup"]["SNOMED CT"]["moduleId_concept"] == [
            "999000011000001104",
            "900000000000207008",
        ]
        assert x.provenance["database"]["schema_version"] == "5"
        assert x.path == str(fixture("example.json"))

    def test_null_whole(self):
        assert read_codeminer_settings(fixture("null-whole.json")).settings == {
            "col_filters": None
        }

    def test_null_table(self):
        x = read_codeminer_settings(fixture("null-table.json"))
        assert x.settings["col_filters"] == {"relationship": {"SNOMED CT": None}}

    def test_null_column_means_unfiltered(self):
        x = read_codeminer_settings(fixture("null-column.json"))
        assert x.settings["col_filters"] == {
            "lookup": {"SNOMED CT": {"active_concept": ["1"]}}
        }

    def test_null_column_kept_in_resolved(self):
        x = read_codeminer_settings(fixture("example.json"))
        assert x.resolved["col_filters"]["relationship"] == {"SNOMED CT": None}

    def test_absent(self):
        assert read_codeminer_settings(fixture("absent.json")).settings == {}

    def test_absent_table(self):
        x = read_codeminer_settings(fixture("absent-table.json"))
        assert x.settings == {"col_filters": {"relationship": {}}}

    def test_one_value(self):
        entry = read_codeminer_settings(fixture("one-value.json")).settings[
            "col_filters"
        ]["lookup"]["SNOMED CT"]
        assert entry == {"active_concept": ["1"], "active_description": ["1"]}

    def test_empty_array_differs_from_null(self):
        entry = read_codeminer_settings(fixture("empty-array.json")).settings[
            "col_filters"
        ]["lookup"]["SNOMED CT"]
        assert entry == {"active_concept": []}

    def test_large_identifier_kept_exactly(self):
        entry = read_codeminer_settings(fixture("large-identifier.json")).settings[
            "col_filters"
        ]["lookup"]["SNOMED CT"]
        assert entry == {"moduleId_concept": ["999000011000001104"]}

    def test_small_number_read_as_string_with_warning(self):
        with pytest.warns(CodeMinerSettingsWarning, match="Quote values") as record:
            x = read_codeminer_settings(fixture("number-small.json"))
        assert settings_warnings(record) == ["codeminer_settings_number"]
        assert x.settings["col_filters"]["lookup"]["SNOMED CT"] == {
            "active_concept": ["1"]
        }

    def test_large_number_refused(self):
        with pytest.raises(CodeMinerSettingsError, match="Quote them") as e:
            read_codeminer_settings(fixture("number-large.json"))
        assert e.value.error_type == "codeminer_settings_invalid"

    def test_keys_normalised(self):
        x = read_codeminer_settings(fixture("keys.json"))
        assert x.settings["lookup_version"] == {
            "Read v2 drugs": "UKB v4",
            "DM+D": "UKB v4",
        }
        assert set(x.settings["map_version"]) == {
            "ICD-10 > Read v3",
            "Read v2 > ICD-10",
        }
        assert list(x.settings["col_filters"]["mapping"]) == ["ICD-10 > Read v3"]

    def test_empty_table_entry_is_kept(self):
        x = read_codeminer_settings(fixture("empty-table.json"))
        assert x.settings == {"col_filters": {"lookup": {"SNOMED CT": {}}}}

    def test_unnamed_version_is_refused(self):
        with pytest.raises(CodeMinerSettingsError) as e:
            read_codeminer_settings(fixture("unnamed-version.json"))
        assert e.value.error_type == "codeminer_settings_invalid"
        assert 'as in {"ICD-10": "UKB v4"}' in str(e.value)

    def test_latest_version_reads_as_left_out(self):
        x = read_codeminer_settings(fixture("latest-version.json"))
        assert x.settings == {}

    def test_unregistered_reads(self):
        x = read_codeminer_settings(fixture("unregistered.json"))
        assert x.settings["lookup_version"]["Not a code type"] == "v1"

    def test_unknown_fields_warn(self):
        with pytest.warns(CodeMinerSettingsWarning) as record:
            x = read_codeminer_settings(fixture("unknown-field.json"))
        assert x.settings == {}
        messages = [str(w.message) for w in record]
        assert any("future_field" in m for m in messages)
        assert any("future_setting" in m for m in messages)
        assert set(settings_warnings(record)) == {"codeminer_settings_unknown_field"}

    def test_newer_format_refused(self):
        with pytest.raises(CodeMinerSettingsError) as e:
            read_codeminer_settings(fixture("format-version-2.json"))
        assert e.value.error_type == "codeminer_settings_too_new"

    def test_bom_ignored(self):
        assert read_codeminer_settings(fixture("bom.json")).settings == {
            "col_filters": None
        }

    def test_not_settings_refused(self):
        with pytest.raises(CodeMinerSettingsError) as e:
            read_codeminer_settings(fixture("not-settings.json"))
        assert e.value.error_type == "codeminer_settings_invalid"

    def test_every_example_is_covered(self):
        covered = {
            line.split("`")[1]
            for line in (FIXTURES / "README.md").read_text().splitlines()
            if line.startswith("| `")
        }
        examples = {p.name for p in FIXTURES.glob("*.json") if "schema" not in p.name}
        assert examples == covered


class TestReadMalformed:
    @pytest.mark.parametrize(
        "doc, match",
        [
            ("[1, 2]", "must be a JSON object"),
            ("{not json", "not a valid"),
            (
                '{"format": "codeminer_settings", "format_version": 1.5, "settings": {}}',
                "whole number",
            ),
            (
                '{"format": "codeminer_settings", "format_version": 0, "settings": {}}',
                "at least 1",
            ),
            ('{"format": "codeminer_settings", "format_version": 1}', "no `settings`"),
            (
                '{"format": "codeminer_settings", "format_version": 1, "settings": []}',
                "must be an object",
            ),
            (
                '{"format": "codeminer_settings", "format_version": 1, "settings": {},'
                ' "description": 1}',
                "description",
            ),
            (
                '{"format": "codeminer_settings", "format_version": 1,'
                ' "settings": {"lookup_version": {}}}',
                "object of version strings",
            ),
            (
                '{"format": "codeminer_settings", "format_version": 1,'
                ' "settings": {"lookup_version": ""}}',
                "empty",
            ),
            (
                '{"format": "codeminer_settings", "format_version": 1,'
                ' "settings": {"map_version": {"ICD-10": "v1"}}}',
                "from > to",
            ),
            (
                '{"format": "codeminer_settings", "format_version": 1,'
                ' "settings": {"col_filters": {"lookups": {}}}}',
                "unknown table type",
            ),
            (
                '{"format": "codeminer_settings", "format_version": 1,'
                ' "settings": {"col_filters": {"lookup": {"ICD-10": ["E"]}}}}',
                "object or null",
            ),
            (
                '{"format": "codeminer_settings", "format_version": 1,'
                ' "settings": {"col_filters": {"lookup": {"ICD-10": {"c": true}}}}}',
                "array of strings",
            ),
            (
                '{"format": "codeminer_settings", "format_version": 1,'
                ' "settings": {"col_filters": {"lookup": {"ICD-10": {"c": [null]}}}}}',
                "array of strings",
            ),
            (
                '{"format": "codeminer_settings", "format_version": 1,'
                ' "settings": {"col_filters": {"lookup": {"ICD-10": {"c": [1.5]}}}}}',
                "holds a number",
            ),
        ],
    )
    def test_refused(self, tmp_path, doc, match):
        path = tmp_path / "bad.json"
        path.write_text(doc, encoding="utf-8")
        with pytest.raises(CodeMinerSettingsError, match=match) as e:
            read_codeminer_settings(path)
        assert e.value.error_type == "codeminer_settings_invalid"

    def test_missing_file(self, tmp_path):
        with pytest.raises(CodeMinerSettingsError, match="does not exist"):
            read_codeminer_settings(tmp_path / "missing.json")

    def test_invalid_utf8(self, tmp_path):
        path = tmp_path / "latin1.json"
        path.write_bytes(b'{"description": "caf\xe9"}')
        with pytest.raises(CodeMinerSettingsError, match="UTF-8"):
            read_codeminer_settings(path)

    def test_str_summarises(self):
        text = str(read_codeminer_settings(fixture("example.json")))
        assert "relationship SNOMED CT: unfiltered" in text
        assert "Resolved: versions for 4 tables" in text


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


class TestWrite:
    def test_writes_settings_and_resolved(self, tmp_path):
        config.lookup_version = {"SNOMED CT": "v1"}
        config.map_version = {"ICD-10>Read v3": "UKB v4"}
        config.col_filters = {
            "lookup": {"SNOMED CT": {"active_concept": "1", "unused": None}},
            "relationship": {"SNOMED CT": None},
        }
        path = write_codeminer_settings(
            tmp_path / "s.json", description="Test", metadata=metadata(), source="x"
        )
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        assert list(doc) == [
            "format",
            "format_version",
            "description",
            "settings",
            "resolved",
            "provenance",
        ]
        assert doc["settings"] == {
            "col_filters": {
                "lookup": {"SNOMED CT": {"active_concept": ["1"]}},
                "relationship": {"SNOMED CT": None},
            },
            "lookup_version": {"SNOMED CT": "v1"},
            "map_version": {"ICD-10 > Read v3": "UKB v4"},
        }
        resolved = doc["resolved"]
        assert resolved["lookup_version"] == {"ICD-10": "UKB v4", "SNOMED CT": "v1"}
        assert resolved["relationship_version"] == {"SNOMED CT": "v1"}
        assert resolved["map_version"] == {"Read v3 > ICD-10": "UKB v4"}
        assert resolved["col_filters"] == {
            "lookup": {"SNOMED CT": {"active_concept": ["1"]}},
            "mapping": {"Read v3 > ICD-10": {"mapping_status": ["E", "G", "D"]}},
            "relationship": {"SNOMED CT": None},
        }
        assert doc["provenance"]["source"] == "x"
        assert doc["provenance"]["codeminer_py_version"] == codeminer.__version__
        assert doc["provenance"]["written_at"].endswith("Z")

    def test_latest_and_default_left_out(self, tmp_path):
        path = write_codeminer_settings(tmp_path / "s.json", metadata=metadata())
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        assert doc["settings"] == {}
        assert doc["resolved"]["lookup_version"]["SNOMED CT"] == "v2"
        assert doc["resolved"]["col_filters"]["lookup"]["SNOMED CT"] == {
            "active_concept": ["1"],
            "moduleId": ["a"],
        }
        assert "description" not in doc
        assert "source" not in doc["provenance"]

    def test_no_filtering_written_as_null(self, tmp_path):
        config.col_filters = None
        path = write_codeminer_settings(tmp_path / "s.json", metadata=metadata())
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        assert doc["settings"] == {"col_filters": None}
        assert doc["resolved"]["col_filters"]["lookup"]["SNOMED CT"] is None

    def test_text_layout(self, tmp_path):
        config.col_filters = {
            "lookup": {"SNOMED CT": {"active_concept": ["1", "0"], "b": []}}
        }
        path = write_codeminer_settings(
            tmp_path / "s.json", description="Café", metadata=metadata()
        )
        raw = Path(path).read_bytes()
        assert raw.endswith(b"}\n") and not raw.endswith(b"\n\n")
        text = raw.decode("utf-8")
        assert '"description": "Café"' in text
        assert '          "active_concept": ["1", "0"],\n          "b": []' in text
        assert "\r" not in text

    def test_refuses_to_overwrite(self, tmp_path):
        path = tmp_path / "s.json"
        path.write_text("{}")
        with pytest.raises(CodeMinerSettingsError) as e:
            write_codeminer_settings(path, metadata=metadata())
        assert e.value.error_type == "codeminer_settings_exists"
        write_codeminer_settings(path, overwrite=True, metadata=metadata())
        assert read_codeminer_settings(path).settings == {}

    def test_round_trip(self, tmp_path):
        config.lookup_version = {"ICD-10": "UKB v4"}
        config.col_filters = {
            "mapping": {"Read v3 > ICD-10": {"mapping_status": []}},
            "relationship": {"SNOMED CT": None},
        }
        path = write_codeminer_settings(tmp_path / "s.json", metadata=metadata())
        config.reset()
        use_codeminer_settings(path, metadata=metadata())
        assert config.lookup_version == {"ICD-10": "UKB v4"}
        assert config.col_filters == {
            "mapping": {"Read v3 > ICD-10": {"mapping_status": []}},
            "relationship": {"SNOMED CT": None},
        }

    def test_bad_config_refused(self, tmp_path):
        config.col_filters = {"lookups": {}}
        with pytest.raises(CodeMinerSettingsError, match="unknown table type"):
            write_codeminer_settings(tmp_path / "s.json", metadata=metadata())

    def test_matches_json_schema(self, tmp_path):
        jsonschema = pytest.importorskip("jsonschema")
        schema = json.loads((FIXTURES / "codeminer-settings.schema.json").read_text())
        config.map_version = {"Read v3 > ICD-10": "UKB v4"}
        config.col_filters = {
            "lookup": {"SNOMED CT": {"active_concept": ["1"]}},
            "relationship": {"SNOMED CT": None},
        }
        path = write_codeminer_settings(
            tmp_path / "s.json",
            description="d",
            metadata=metadata(),
            source="s",
            database={"built_at": "2026-12-01T09:00:00Z", "schema_version": "5"},
        )
        jsonschema.validate(json.loads(Path(path).read_text()), schema)

    def test_examples_match_json_schema(self):
        jsonschema = pytest.importorskip("jsonschema")
        schema = json.loads((FIXTURES / "codeminer-settings.schema.json").read_text())
        jsonschema.validate(json.loads((FIXTURES / "example.json").read_text()), schema)

    def test_source_label_has_no_credentials(self):
        assert _source_label("https://user:secret@api.example.org/v1?t=x") == (
            "api.example.org"
        )
        assert _source_label("http://127.0.0.1:8000") == "127.0.0.1:8000"


# ---------------------------------------------------------------------------
# Applying
# ---------------------------------------------------------------------------


class TestUse:
    def test_replaces_all_four_and_returns_old(self):
        config.code_type = "ICD-10"
        config.map_to = "Read v3"
        config.max_tree_codes = 5
        config.relationship_version = "v1"
        config.col_filters = {"lookup": {"ICD-10": None}}
        old = use_codeminer_settings(fixture("null-whole.json"), metadata=metadata())
        assert config.col_filters is None
        assert config.relationship_version == "latest"
        assert config.code_type == "ICD-10"
        assert config.map_to == "Read v3"
        assert config.max_tree_codes == 5
        assert old == {
            "lookup_version": "latest",
            "relationship_version": "v1",
            "map_version": "latest",
            "col_filters": {"lookup": {"ICD-10": None}},
        }
        config.update(**old)
        assert config.relationship_version == "v1"
        assert config.col_filters == {"lookup": {"ICD-10": None}}

    def test_absent_clears(self):
        config.lookup_version = "v1"
        config.col_filters = None
        use_codeminer_settings(fixture("absent.json"), metadata=metadata())
        assert config.lookup_version == "latest"
        assert config.col_filters == "default"

    def test_accepts_settings_object(self):
        x = read_codeminer_settings(fixture("null-table.json"))
        use_codeminer_settings(x, metadata=metadata())
        assert config.col_filters == {"relationship": {"SNOMED CT": None}}

    def test_pinned_applies_resolved(self):
        with pytest.warns(CodeMinerSettingsWarning):
            use_codeminer_settings(
                fixture("example.json"), pinned=True, metadata=metadata()
            )
        assert config.map_version == {"Read v3 > ICD-10": "UKB v4"}
        # Unfiltered columns are dropped from the config: absent means the same
        assert config.col_filters["relationship"] == {"SNOMED CT": None}

    def test_pinned_needs_resolved(self):
        with pytest.raises(CodeMinerSettingsError, match="no `resolved`"):
            use_codeminer_settings(fixture("absent.json"), pinned=True)

    def test_unmatched_warns_and_applies(self):
        with pytest.warns(CodeMinerSettingsWarning) as record:
            use_codeminer_settings(fixture("unregistered.json"), metadata=metadata())
        assert settings_warnings(record) == ["codeminer_settings_unmatched"]
        message = str(record[0].message)
        assert 'no lookup table for "Not a code type"' in message
        assert '"ICD-10" has no version "not a version"' in message
        assert 'col_filters: no relationship table for "Not a code type"' in message
        assert config.lookup_version["ICD-10"] == "not a version"

    def test_unknown_value_warns(self):
        x = CodeMinerSettings(
            settings={
                "lookup_version": {"SNOMED CT": "v1"},
                "col_filters": {"lookup": {"SNOMED CT": {"active_concept": ["9"]}}},
            }
        )
        with pytest.warns(CodeMinerSettingsWarning, match='no registered value "9"'):
            use_codeminer_settings(x, metadata=metadata())

    def test_strict_refuses_and_sets_nothing(self):
        config.lookup_version = "v1"
        with pytest.raises(CodeMinerSettingsError) as e:
            use_codeminer_settings(
                fixture("unregistered.json"), strict=True, metadata=metadata()
            )
        assert e.value.error_type == "codeminer_settings_unmatched"
        assert config.lookup_version == "v1"

    def test_mapping_matched_in_either_direction(self):
        x = CodeMinerSettings(settings={"map_version": {"ICD-10 > Read v3": "UKB v4"}})
        with warnings.catch_warnings():
            warnings.simplefilter("error", CodeMinerSettingsWarning)
            use_codeminer_settings(x, strict=True, metadata=metadata())


class TestNewColumnsAndDrift:
    """A file written when SNOMED CT had only v1, used once v2 adds a column
    filtered by default."""

    @pytest.fixture
    def old_file(self, tmp_path):
        config.col_filters = {"lookup": {"SNOMED CT": {"active_concept": ["0", "1"]}}}
        path = write_codeminer_settings(
            tmp_path / "s.json", metadata=metadata(with_v2=False)
        )
        config.reset()
        return path

    def test_new_column_warns(self, old_file, capsys):
        with pytest.warns(CodeMinerSettingsWarning) as record:
            use_codeminer_settings(old_file, metadata=metadata())
        assert settings_warnings(record) == ["codeminer_settings_new_filters"]
        assert '"SNOMED CT" (lookup): moduleId, filtered by default to "a"' in str(
            record[0].message
        )
        err = capsys.readouterr().err
        assert 'SNOMED CT (lookup): version "v1" then, "v2" now.' in err
        assert "pinned=True" in err

    def test_new_column_strict_refuses(self, old_file):
        with pytest.raises(CodeMinerSettingsError, match="would not be filtered"):
            use_codeminer_settings(old_file, strict=True, metadata=metadata())
        assert config.col_filters == "default"

    def test_pinned_has_no_new_column(self, old_file):
        with warnings.catch_warnings():
            warnings.simplefilter("error", CodeMinerSettingsWarning)
            use_codeminer_settings(old_file, pinned=True, metadata=metadata())
        assert config.lookup_version["SNOMED CT"] == "v1"

    def test_column_left_unfiltered_on_purpose_is_not_new(self, tmp_path):
        config.lookup_version = {"SNOMED CT": "v2"}
        config.col_filters = {
            "lookup": {"SNOMED CT": {"active_concept": ["1"], "moduleId": None}}
        }
        path = write_codeminer_settings(tmp_path / "s.json", metadata=metadata())
        with warnings.catch_warnings():
            warnings.simplefilter("error", CodeMinerSettingsWarning)
            use_codeminer_settings(path, strict=True, metadata=metadata())

    def test_same_database_reports_nothing(self, tmp_path, capsys):
        config.col_filters = {"lookup": {"SNOMED CT": {"active_concept": ["1"]}}}
        config.lookup_version = {"SNOMED CT": "v2"}
        path = write_codeminer_settings(tmp_path / "s.json", metadata=metadata())
        capsys.readouterr()
        use_codeminer_settings(path, metadata=metadata())
        assert capsys.readouterr().err == ""

    def test_other_database_build_reported(self, capsys):
        use_codeminer_settings(
            fixture("null-whole.json"),
            metadata=metadata(),
            database={"built_at": "2027-01-01T00:00:00Z"},
        )
        assert capsys.readouterr().err == ""
        x = read_codeminer_settings(fixture("example.json"))
        with pytest.warns(CodeMinerSettingsWarning):
            use_codeminer_settings(
                x, metadata=metadata(), database={"built_at": "2027-01-01T00:00:00Z"}
            )
        assert "2026-12-01T09:00:00Z" in capsys.readouterr().err


class TestApi:
    """With no metadata given, the tables come from the API's /metadata."""

    def test_unreachable_api_applies_unchecked(self, capsys):
        use_codeminer_settings(
            fixture("unregistered.json"), base_url="http://127.0.0.1:9"
        )
        assert "not checked" in capsys.readouterr().err
        assert config.lookup_version["Not a code type"] == "v1"

    def test_unreachable_api_strict_errors(self):
        with pytest.raises(codeminer.CodeMinerError):
            use_codeminer_settings(
                fixture("absent.json"), strict=True, base_url="http://127.0.0.1:9"
            )

    def test_write_uses_api_metadata_and_host(self, tmp_path, monkeypatch):
        raw = {"result": {k: v.to_dict("records") for k, v in metadata().items()}}
        monkeypatch.setattr(
            "codeminer._client.get_codeminer_metadata", lambda *a, **k: raw
        )
        monkeypatch.setattr(
            "codeminer._client.get_database_description", lambda *a, **k: {}
        )
        path = write_codeminer_settings(
            tmp_path / "s.json", base_url="https://u:p@api.example.org:8443/x"
        )
        doc = json.loads(Path(path).read_text())
        assert doc["provenance"]["source"] == "api.example.org:8443"
        assert doc["resolved"]["lookup_version"]["SNOMED CT"] == "v2"


class TestApiDatabase:
    """provenance.database comes from the API's /database endpoint."""

    @pytest.fixture
    def api(self, monkeypatch):
        """Serve /metadata from the dummy tables and /database from ``responses``."""
        from unittest.mock import MagicMock

        responses = {}
        raw = {"result": {k: v.to_dict("records") for k, v in metadata().items()}}
        monkeypatch.setattr(
            "codeminer._client.get_codeminer_metadata", lambda *a, **k: raw
        )

        def get(url, **kwargs):
            assert url.endswith("/database")
            status, body = responses["database"]
            resp = MagicMock(status_code=status, text=json.dumps(body))
            resp.json.return_value = body
            return resp

        monkeypatch.setattr("codeminer._helpers.requests.get", get)
        return responses

    def written(self, tmp_path):
        path = write_codeminer_settings(
            tmp_path / "s.json", base_url="http://api.example.org"
        )
        return json.loads(Path(path).read_text())["provenance"]

    def test_records_database(self, tmp_path, api):
        api["database"] = (
            200,
            {
                "result": {"schema_version": "5", "built_at": "2026-12-01T09:00:00Z"},
                "warnings": [["Warnings: 0"]],
                "messages": [["Messages: 0"]],
            },
        )
        database = self.written(tmp_path)["database"]
        assert database == {"built_at": "2026-12-01T09:00:00Z", "schema_version": "5"}
        assert list(database) == ["built_at", "schema_version"]

    def test_empty_database_left_out(self, tmp_path, api):
        api["database"] = (200, {"result": {}, "warnings": [], "messages": []})
        assert "database" not in self.written(tmp_path)

    def test_older_api_without_endpoint(self, tmp_path, api, capsys):
        api["database"] = (404, {"error": "404 - Resource Not Found"})
        assert "database" not in self.written(tmp_path)
        assert "404" not in capsys.readouterr().err

    def test_use_reports_other_build(self, api, capsys):
        api["database"] = (200, {"result": {"built_at": "2027-01-01T00:00:00Z"}})
        with pytest.warns(CodeMinerSettingsWarning):
            use_codeminer_settings(fixture("example.json"))
        err = capsys.readouterr().err
        assert "2026-12-01T09:00:00Z" in err and "2027-01-01T00:00:00Z" in err

    def test_unreachable_database_is_none(self, monkeypatch):
        import requests

        from codeminer._settings import _api_database_description

        def refuse(*a, **k):
            raise requests.ConnectionError("refused")

        monkeypatch.setattr("codeminer._helpers.requests.get", refuse)
        assert _api_database_description("http://127.0.0.1:9") is None


def test_get_database_description_unboxes():
    from unittest.mock import MagicMock, patch

    body = {"result": {"built_with_sha": ["abc123"]}, "warnings": [], "messages": []}
    resp = MagicMock(status_code=200, text=json.dumps(body))
    resp.json.return_value = body
    with patch("codeminer._helpers.requests.get", return_value=resp) as get:
        assert codeminer.get_database_description() == {"built_with_sha": "abc123"}
    assert get.call_args.args[0].endswith("/database")
