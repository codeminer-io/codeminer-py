"""Tests for version and limit settings: ``config.*_version`` as a string or a
dict keyed by code type, and ``config.max_traversal_nodes`` / ``max_tree_codes``."""

from unittest.mock import MagicMock, patch

import pytest

import codeminer
from codeminer import config
from codeminer._config import _resolve_version


@pytest.fixture(autouse=True)
def reset_config():
    config.reset()
    yield
    config.reset()


def _sent_body(call):
    with patch("codeminer._helpers.requests.post") as mock_post:
        mock_post.return_value = MagicMock(status_code=200, json=lambda: {"result": []})
        call()
        return mock_post.call_args.kwargs["json"]


class TestResolveVersion:
    def test_unset_and_latest_mean_latest(self):
        assert _resolve_version("latest", "lookup_version", "ICD-10") == "latest"
        config.lookup_version = "latest"
        assert _resolve_version("latest", "lookup_version", "ICD-10") == "latest"

    def test_string_without_a_table_is_refused(self):
        config.lookup_version = "UKB v4"
        with pytest.raises(ValueError, match=r"\{'ICD-10': 'UKB v4'\}"):
            _resolve_version("latest", "lookup_version", "ICD-10")
        config.map_version = "v2"
        with pytest.raises(ValueError, match=r"\{'Read v3 > ICD-10': 'v2'\}"):
            _resolve_version("latest", "map_version", "Read v2 > ICD-10")

    def test_explicit_version_is_not_checked_against_the_config(self):
        config.lookup_version = "UKB v4"
        assert _resolve_version("UKB v5", "lookup_version", "ICD-10") == "UKB v5"

    def test_dict_applies_per_key(self):
        config.lookup_version = {"ICD-10": "UKB v4"}
        assert _resolve_version("latest", "lookup_version", "ICD-10") == "UKB v4"
        assert _resolve_version("latest", "lookup_version", "Read v3") == "latest"
        assert _resolve_version("latest", "lookup_version", None) == "latest"

    def test_explicit_version_wins(self):
        config.lookup_version = {"ICD-10": "UKB v4"}
        assert _resolve_version("UKB v5", "lookup_version", "ICD-10") == "UKB v5"

    def test_mapping_keys_match_either_direction_and_normalise(self):
        config.map_version = {"Read v3>ICD-10": "UKB v4"}
        assert _resolve_version("latest", "map_version", "Read v3 > ICD-10") == "UKB v4"
        assert _resolve_version("latest", "map_version", "ICD-10 > Read v3") == "UKB v4"
        assert _resolve_version("latest", "map_version", "Read v2 > ICD-10") == "latest"

    def test_other_types_raise(self):
        config.lookup_version = ["UKB v4"]
        with pytest.raises(TypeError, match="config.lookup_version"):
            _resolve_version("latest", "lookup_version", "ICD-10")


class TestVersionsInRequests:
    def test_dict_lookup_version_keyed_by_type(self):
        config.lookup_version = {"ICD-10": "UKB v4"}
        body = _sent_body(
            lambda: codeminer.CODES("J45", type="ICD-10", return_raw=True)
        )
        assert body["lookup_version"] == "UKB v4"
        body = _sent_body(lambda: codeminer.CODES("X", type="Read v3", return_raw=True))
        assert body["lookup_version"] == "latest"

    def test_type_from_config_is_the_key(self):
        config.code_type = "ICD-10"
        config.relationship_version = {"ICD-10": "rel-4"}
        body = _sent_body(lambda: codeminer.CHILDREN("J45", return_raw=True))
        assert body["relationship_version"] == "rel-4"
        assert body["lookup_version"] == "latest"

    def test_map_keys(self):
        config.map_version = {"ICD-10 > Read v3": "map-1"}
        config.lookup_version = {"Read v3": "lkp-r3", "ICD-10": "lkp-icd"}
        body = _sent_body(
            lambda: codeminer.MAP(
                "J45", from_type="ICD-10", to_type="Read v3", return_raw=True
            )
        )
        assert body["map_version"] == "map-1"
        # the lookup version is for the target lookup
        assert body["lookup_version"] == "lkp-r3"
        # reverse direction matches too
        body = _sent_body(
            lambda: codeminer.MAP(
                "X", from_type="Read v3", to_type="ICD-10", return_raw=True
            )
        )
        assert body["map_version"] == "map-1"
        assert body["lookup_version"] == "lkp-icd"

    def test_explicit_version_argument_wins(self):
        config.lookup_version = {"ICD-10": "UKB v4"}
        body = _sent_body(
            lambda: codeminer.CODES(
                "J45", type="ICD-10", lookup_version="UKB v5", return_raw=True
            )
        )
        assert body["lookup_version"] == "UKB v5"


class TestLimits:
    def test_defaults(self):
        assert config.max_traversal_nodes == 20000
        assert config.max_tree_codes == 10000
        body = _sent_body(
            lambda: codeminer.CHILDREN("J45", type="ICD-10", return_raw=True)
        )
        assert body["max_nodes"] == 20000
        body = _sent_body(
            lambda: codeminer.get_relationship_tree(
                "J45", type="ICD-10", return_raw=True
            )
        )
        assert body["max_codes"] == 10000

    def test_config_applies_and_explicit_wins(self):
        config.max_traversal_nodes = 500
        config.max_tree_codes = 50
        for name in (
            "CHILDREN",
            "N_CHILDREN",
            "PARENTS",
            "N_PARENTS",
            "ATTRIBUTES_FOR",
            "HAS_ATTRIBUTES",
        ):
            fn = getattr(codeminer, name)
            body = _sent_body(lambda: fn("J45", type="ICD-10", return_raw=True))
            assert body["max_nodes"] == 500, name
            body = _sent_body(
                lambda: fn("J45", type="ICD-10", max_nodes=7, return_raw=True)
            )
            assert body["max_nodes"] == 7, name
        body = _sent_body(
            lambda: codeminer.get_relationship_tree(
                "J45", type="ICD-10", return_raw=True
            )
        )
        assert body["max_codes"] == 50
        body = _sent_body(
            lambda: codeminer.get_relationship_tree(
                "J45", type="ICD-10", max_codes=3, return_raw=True
            )
        )
        assert body["max_codes"] == 3
