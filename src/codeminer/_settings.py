"""Settings files: save and load query settings as JSON.

A settings file holds the settings that change query results: the table
versions (``config.lookup_version``, ``config.relationship_version``,
``config.map_version``) and ``config.col_filters``. The format is defined by
the codeminer R package (``vignette("settings-files")``), so a file written
in R can be used here and the other way round. This module mirrors R's
``R/settings-file.R``: the reading rules, the error and warning classes, and
the writing rules (sorted keys, two-space indents, UTF-8, a trailing newline).

In R, ``NA`` means "don't filter". Here, as in ``config.col_filters``, it is
``None``. An absent setting is left out of the layer's dict.
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Literal
from urllib.parse import urlsplit

import pandas as pd

from ._config import config
from ._helpers import _get_base_url
from .exceptions import (
    CodeMinerError,
    CodeMinerSettingsError,
    CodeMinerSettingsWarning,
)

# --- Constants ----------------------------------------------------------------

FORMAT_NAME = "codeminer_settings"
FORMAT_VERSION = 1

# The settings a file holds. These are the only config options a file sets.
SETTINGS_FIELDS = (
    "lookup_version",
    "relationship_version",
    "map_version",
    "col_filters",
)

# Each version setting and the table type it applies to
VERSION_TYPES = {
    "lookup_version": "lookup",
    "relationship_version": "relationship",
    "map_version": "mapping",
}
TABLE_TYPES = ("lookup", "relationship", "mapping")

_VERSION_FIELD = {v: k for k, v in VERSION_TYPES.items()}

# The metadata column holding each table type's version
_META_VERSION_COL = {
    "lookup": "lookup_version",
    "relationship": "relationship_version",
    "mapping": "map_version",
}

_TOP_LEVEL_FIELDS = (
    "format",
    "format_version",
    "description",
    "changes",
    "full",
    "provenance",
)

_MISSING = object()


# --- The settings object ------------------------------------------------------


@dataclass
class CodeMinerSettings:
    """A settings file, read and checked by :func:`read_codeminer_settings`.

    Mirrors the ``codeminer_settings`` object of the R package.

    Attributes
    ----------
    changes : dict
        What was changed from the database's defaults. Holds any of ``lookup_version``,
        ``relationship_version`` and ``map_version`` (a dict keyed by code
        type, or ``"from > to"`` for mappings) and ``col_filters`` (``None`` for no filtering, or a
        table-keyed dict). A setting the file leaves out is absent: the
        latest versions, or the default filters.
    full : dict | None
        Every table as it was when the file was written, in the same shape,
        or ``None`` if the file does not record it. Its filters keep columns
        that are not filtered, as ``None``.
    description : str | None
        Free text for people.
    provenance : dict | None
        When and from what the file was written. Never checked.
    path : str | None
        The file the settings were read from.
    """

    changes: dict
    full: dict | None = None
    description: str | None = None
    provenance: dict | None = None
    path: str | None = field(default=None, compare=False)

    def __str__(self) -> str:
        lines = ["<CodeMinerSettings>"]
        if self.description is not None:
            lines.append(f"Description: {self.description}")
        lines.append("Changes:")
        lines.extend(f"  {line}" for line in _summary_lines(self.changes))
        if self.full is not None:
            n = sum(
                len(v) if isinstance(v, dict) else 1
                for k, v in self.full.items()
                if k in VERSION_TYPES
            )
            lines.append(
                f"Full: versions for {n} table{'' if n == 1 else 's'} "
                '(applied with `apply="full"`)'
            )
        provenance = self.provenance or {}
        if provenance.get("written_at") is not None:
            line = f"Written {provenance['written_at']}"
            if provenance.get("source") is not None:
                line += f" from {provenance['source']}"
            if provenance.get("codeminer_version") is not None:
                line += f" with codeminer {provenance['codeminer_version']}"
            if provenance.get("codeminer_py_version") is not None:
                line += f" with codeminer-py {provenance['codeminer_py_version']}"
            lines.append(line)
        return "\n".join(lines)


# --- Public functions ---------------------------------------------------------


def read_codeminer_settings(path: str | os.PathLike) -> CodeMinerSettings:
    """Read and check a settings file, without changing the config.

    Mirrors R's ``read_codeminer_settings()``. The file's format is checked,
    but not whether its tables, versions and filter values exist: that
    needs the database, so :func:`use_codeminer_settings` does it.

    JSON ``null`` is read as ``None`` ("don't filter") and kept, so it is
    never confused with an absent entry ("use the defaults"). One string is
    read as a list of one. A whole number below 2^53 among filter values is
    read as a string, with a :class:`CodeMinerSettingsWarning`; any other
    number is refused, because identifiers such as SNOMED CT's lose digits as
    JSON numbers. Unknown fields are ignored, with a warning.

    Parameters
    ----------
    path : str | os.PathLike
        Path to the settings file.

    Returns
    -------
    CodeMinerSettings
        The file's ``changes``, ``full``, ``description`` and
        ``provenance``.

    Raises
    ------
    CodeMinerSettingsError
        If the file is missing, is not a settings file or is malformed
        (``error_type`` ``"codeminer_settings_invalid"``), or uses a newer
        format version (``"codeminer_settings_too_new"``).

    Examples
    --------
    >>> settings = read_codeminer_settings("settings.json")
    >>> settings.changes
    """
    path = _check_path(path)
    if not os.path.isfile(path):
        raise CodeMinerSettingsError(
            f"{path} does not exist.", error_type="codeminer_settings_invalid"
        )
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise CodeMinerSettingsError(
            f"{path} is not valid UTF-8.", error_type="codeminer_settings_invalid"
        ) from None
    settings = _parse_settings_json(text, path)
    settings.path = path
    return settings


def use_codeminer_settings(
    x: str | os.PathLike | CodeMinerSettings,
    apply: Literal["changes", "full"] = "changes",
    strict: bool = False,
    metadata: dict | None = None,
    database: dict | None = None,
    base_url: str | None = None,
) -> dict:
    """Set the config from a settings file.

    Mirrors R's ``use_codeminer_settings()``. Sets ``config.lookup_version``,
    ``config.relationship_version``, ``config.map_version`` and
    ``config.col_filters``, replacing all four: one the file does not set is
    cleared (``"latest"``, or ``"default"`` filters), so the file is a
    complete statement of the settings. ``config.code_type``,
    ``config.map_from``, ``config.map_to`` and the limits are never changed.

    A file holds the settings twice. ``changes`` is what was changed from
    the database's defaults, and ``full`` is every table as it was when the
    file was written. By default ``changes`` is applied, so a table left on
    ``"latest"`` follows the database, and any table that is now different
    from when the file was written is reported. With ``apply="full"`` the
    file's ``full`` settings are applied instead, so every table uses the
    version and filters it used when the file was written.

    The settings are checked against the tables the API serves (from its
    ``/metadata`` endpoint). Unknown code types, versions or filter values
    warn, and so do columns the database now filters by default that the
    file's entries would leave unfiltered. With ``strict=True`` these are
    errors, and nothing is set.

    Parameters
    ----------
    x : str | os.PathLike | CodeMinerSettings
        A path to a settings file, or the result of
        :func:`read_codeminer_settings`.
    apply : {"changes", "full"}
        Which of the file's two sets of settings to apply: ``"changes"``
        (the default), what was changed from the database's defaults, or
        ``"full"``, the version and filters of every table as they were
        when the file was written.
    strict : bool
        Refuse a file that does not match the database, rather than warn.
        Needs the API to check against.
    metadata : dict | None
        Table metadata to check against, as from
        ``get_codeminer_metadata()`` (a dict of data frames keyed by
        ``"lookup"``, ``"relationship"`` and ``"mapping"``). ``None`` (the
        default) fetches it from the API. If the API cannot be reached, the
        settings are applied unchecked, unless ``strict=True``.
    database : dict | None
        A description of the database build in use (``built_at`` and so on),
        to say when the file was written against another build.
    base_url : str | None
        Override the API base URL.

    Returns
    -------
    dict
        The previous values of the four settings, so
        ``codeminer.config.update(**old)`` restores them.

    Raises
    ------
    CodeMinerSettingsError
        If the file is not a valid settings file, if ``apply="full"`` and it
        has no ``full`` settings, or with ``strict=True`` if it does
        not match the database (``error_type``
        ``"codeminer_settings_unmatched"``).

    Examples
    --------
    >>> old = use_codeminer_settings("settings.json")
    >>> codeminer.config.update(**old)  # restore
    >>> use_codeminer_settings("settings.json", apply="full")
    """
    if isinstance(x, (str, os.PathLike)):
        x = read_codeminer_settings(x)
    if not isinstance(x, CodeMinerSettings):
        raise TypeError(
            "x must be a path or the result of read_codeminer_settings(); "
            f"got {type(x).__name__}"
        )
    if apply not in ("changes", "full"):
        raise ValueError(f'apply must be "changes" or "full"; got {apply!r}')
    apply_full = apply == "full"
    if apply_full and x.full is None:
        raise CodeMinerSettingsError(
            "This settings file has no `full` settings to apply. "
            'Use `apply="changes"` to apply its changes.',
            error_type="codeminer_settings_invalid",
        )
    layer = x.full if apply_full else x.changes

    context = _settings_context(metadata, None, database, base_url, required=strict)
    tables = context["tables"]
    if tables is not None:
        mismatches = _check_tables(layer, tables, warn=not strict)
        new_columns = _new_columns(layer, x.full, tables) if x.full is not None else []
        if strict:
            _abort_strict(mismatches, new_columns)
        else:
            _warn_new_columns(new_columns)

    old = _set_config(layer)

    if tables is not None and not apply_full and x.full is not None:
        _report_drift(x.full, layer, tables)
    _report_database((x.provenance or {}).get("database"), context["database"])
    return old


def write_codeminer_settings(
    path: str | os.PathLike,
    overwrite: bool = False,
    description: str | None = None,
    metadata: dict | None = None,
    source: str | None = None,
    database: dict | None = None,
    base_url: str | None = None,
) -> str:
    """Save the config's settings to a file.

    Mirrors R's ``write_codeminer_settings()``. Writes
    ``config.lookup_version``, ``config.relationship_version``,
    ``config.map_version`` and ``config.col_filters`` as the file's
    ``changes``: a table left on ``"latest"`` or on its default filters is
    left out, so it follows the database. The file also records every table
    as it is now (``full``), read from the API's table metadata, so it can
    be applied with ``apply="full"``. ``config.code_type``,
    ``config.map_from`` and ``config.map_to`` are not saved.

    The file is UTF-8 with sorted keys, two-space indents and a trailing
    newline, as R writes it, so files diff cleanly.

    Parameters
    ----------
    path : str | os.PathLike
        Path to the settings file.
    overwrite : bool
        Whether to replace an existing file.
    description : str | None
        Free text saved in the file, for people.
    metadata : dict | None
        Table metadata, as from ``get_codeminer_metadata()``. ``None`` (the
        default) fetches it from the API.
    source : str | None
        A short label for where the settings came from, saved in the file's
        provenance. Defaults to the API's host and port, never a full URL.
    database : dict | None
        A description of the database build (``built_at``,
        ``schema_version``, ``built_with_codeminer_version``,
        ``built_with_sha``), saved in the provenance.
    base_url : str | None
        Override the API base URL.

    Returns
    -------
    str
        The path written.

    Raises
    ------
    CodeMinerSettingsError
        If the file exists and ``overwrite`` is ``False`` (``error_type``
        ``"codeminer_settings_exists"``), or the config is malformed.
    CodeMinerError
        If the API cannot be reached for the table metadata.

    Examples
    --------
    >>> codeminer.config.map_version = {"Read v3 > ICD-10": "UKB v4"}
    >>> write_codeminer_settings("settings.json", description="Exact maps")
    """
    path = _check_path(path)
    if os.path.exists(path) and not overwrite:
        raise CodeMinerSettingsError(
            f"{path} already exists. Use `overwrite=True` to replace it.",
            error_type="codeminer_settings_exists",
        )
    if description is not None and not isinstance(description, str):
        raise TypeError("description must be a single string.")
    context = _settings_context(metadata, source, database, base_url, required=True)
    settings = _settings_from_config()
    full = _full(
        context["tables"],
        lambda table: _version_for_key(
            settings.get(_VERSION_FIELD[table["type"]]), table["type"], table["key"]
        ),
        settings.get("col_filters", "default"),
    )
    text = _settings_json(
        settings,
        full,
        description=description,
        provenance=_provenance(context["source"], context["database"]),
    )
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path


# --- Settings from the config -------------------------------------------------


def _config_version(field_name):
    value = getattr(config, field_name)
    if value is None or value == "latest":
        return None
    return value


def _settings_from_config() -> dict:
    """The config's settings as a layer, checked for shape only.

    Options on ``"latest"`` or ``"default"`` are left out.
    """
    raw: dict = {}
    for field_name in VERSION_TYPES:
        value = _config_version(field_name)
        if value is not None:
            raw[field_name] = value
    col_filters = config.col_filters
    if not (isinstance(col_filters, str) and col_filters == "default"):
        if isinstance(col_filters, str):
            raise CodeMinerSettingsError(
                'config.col_filters must be "default", None or a table-keyed '
                f"dict; got {col_filters!r}.",
                error_type="codeminer_settings_invalid",
            )
        raw["col_filters"] = col_filters
    try:
        return _layer_from_json(raw, "config", keep_none_columns=False)
    except _ShapeError as e:
        raise CodeMinerSettingsError(
            f"The config's settings cannot be saved. {e}",
            error_type="codeminer_settings_invalid",
        ) from None


def _set_config(layer: dict) -> dict:
    """Set the four settings from a layer, clearing those it leaves out."""
    old = {name: getattr(config, name) for name in SETTINGS_FIELDS}
    for name in VERSION_TYPES:
        value = layer.get(name, "latest")
        config.update(**{name: _copy(value)})
    if "col_filters" in layer:
        col_filters = _without_none_columns(layer["col_filters"])
    else:
        col_filters = "default"
    config.update(col_filters=col_filters)
    return old


def _without_none_columns(col_filters):
    """Drop unfiltered (``None``) columns: absent means the same in a query."""
    if col_filters is None:
        return None
    return {
        table_type: {
            key: (
                None
                if entry is None
                else {col: list(v) for col, v in entry.items() if v is not None}
            )
            for key, entry in entries.items()
        }
        for table_type, entries in col_filters.items()
    }


def _copy(value):
    return dict(value) if isinstance(value, dict) else value


# --- Context: tables, source and database --------------------------------------


def _settings_context(metadata, source, database, base_url, required):
    """The tables, source label and database description to work against."""
    if metadata is not None:
        return {
            "tables": _tables_from_metadata(metadata),
            "source": source,
            "database": database,
        }
    from ._client import get_codeminer_metadata

    try:
        raw = get_codeminer_metadata(
            ["lookup", "mapping", "relationship"],
            return_raw=True,
            base_url=base_url,
        )
    except CodeMinerError:
        if required:
            raise
        _inform(
            "No API server could be reached, so the settings were not "
            "checked against one."
        )
        return {"tables": None, "source": source, "database": database}
    if source is None:
        source = _source_label(_get_base_url(base_url))
    if database is None:
        database = _api_database_description(base_url)
    return {
        "tables": _tables_from_metadata(raw),
        "source": source,
        "database": database,
    }


def _api_database_description(base_url):
    """The database build the API serves, for ``provenance.database``.

    Both :func:`write_codeminer_settings` and :func:`use_codeminer_settings`
    read it through this function. The description is optional in the
    format, so ``None`` (and the provenance leaves ``database`` out) when the
    database records no build, the API cannot be reached, or the API is too
    old to have a ``/database`` endpoint. An error from the API is not
    shown, since nothing fails.
    """
    from ._client import get_database_description
    from ._conditions import _console

    with _console.capture() as captured:
        try:
            database = get_database_description(base_url=base_url)
        except CodeMinerError:
            return None
    # Replay any warnings or messages from a successful request
    sys.stderr.write(captured.get())
    return database or None


def _source_label(url: str) -> str:
    """A short label for an API URL: its host and port, never credentials,
    path or query."""
    parts = urlsplit(url)
    host = parts.hostname or url
    if parts.port is not None:
        return f"{host}:{parts.port}"
    return host


def _provenance(source, database) -> dict:
    from . import __version__

    out = {
        "written_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "codeminer_py_version": __version__,
    }
    if source is not None:
        out["source"] = source
    if database:
        out["database"] = database
    return out


# --- Tables from metadata -----------------------------------------------------


def _metadata_records(value) -> list[dict]:
    """Rows of one type's metadata, from a data frame, records or columns."""
    if value is None:
        return []
    if isinstance(value, pd.DataFrame):
        value = value.to_dict("records")
    if isinstance(value, dict):
        # Column-wise, as the API returns a single type
        columns = {k: v if isinstance(v, list) else [v] for k, v in value.items()}
        n = max((len(v) for v in columns.values()), default=0)
        return [{k: v[i] for k, v in columns.items()} for i in range(n)]
    return list(value)


def _parse_spec(value) -> dict:
    """One table version's column filter specification."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return {}
    if isinstance(value, str):
        if value == "":
            return {}
        value = json.loads(value)
    if not isinstance(value, dict):
        return {}
    out = {}
    for col, entry in value.items():
        values = entry.get("values", [])
        defaults = entry.get("defaults", [])
        out[col] = {
            "values": [str(v) for v in _as_list(values)],
            "defaults": [str(v) for v in _as_list(defaults)],
        }
    return out


def _as_list(x):
    if x is None:
        return []
    if isinstance(x, (list, tuple)):
        return list(x)
    return [x]


def _tables_from_metadata(metadata) -> list[dict]:
    """The registered tables, one per lookup, relationship and mapping key.

    Mirrors R's ``config_app_tables(local = FALSE)``: each has ``type``,
    ``key``, ``versions``, ``latest`` (what ``"latest"`` resolves to) and
    ``specs`` (each version's filter specification).
    """
    if isinstance(metadata, dict) and "result" in metadata:
        metadata = metadata["result"]
    if not isinstance(metadata, dict):
        raise TypeError(
            "metadata must be a dict keyed by lookup / relationship / mapping, "
            "as from get_codeminer_metadata()."
        )
    tables = []
    for table_type in TABLE_TYPES:
        rows = _metadata_records(metadata.get(table_type))
        version_col = _META_VERSION_COL[table_type]
        by_key: dict[str, dict] = {}
        for row in rows:
            if table_type == "mapping":
                key = f"{row['from_code_type']} > {row['to_code_type']}"
            else:
                key = row["code_type"]
            version = row[version_col]
            table = by_key.setdefault(
                key, {"type": table_type, "key": key, "versions": [], "specs": {}}
            )
            if version not in table["specs"]:
                table["versions"].append(version)
                table["specs"][version] = _parse_spec(row.get("col_filters"))
        for table in by_key.values():
            table["latest"] = _select_latest_version(table["versions"])
            tables.append(table)
    return tables


def _select_latest_version(versions: list[str]) -> str:
    """The "latest" rule, as R's ``select_latest_version()``: the version
    whose first run of digits is largest, or alphabetical order when any
    version has none."""
    numbers = []
    for v in versions:
        m = re.search(r"\d+", v)
        if m is None:
            return max(versions)
        numbers.append(int(m.group()))
    return versions[numbers.index(max(numbers))]


def _resolve_table_version(table, version):
    return table["latest"] if version == "latest" else version


def _table_spec(table, version) -> dict:
    return table["specs"].get(_resolve_table_version(table, version), {})


# --- Resolving: what every table uses ------------------------------------------


def _normalise_mapping_key(key: str) -> str:
    parts = [p.strip() for p in key.split(">")]
    if len(parts) != 2 or not all(parts):
        raise _ShapeError(f'Mapping key "{key}" must be in "from > to" format.')
    return " > ".join(parts)


def _reverse_mapping_key(key: str) -> str | None:
    parts = [p.strip() for p in key.split(">")]
    if len(parts) != 2:
        return None
    return f"{parts[1]} > {parts[0]}"


def _candidate_keys(table_type, key):
    if table_type != "mapping":
        return [key]
    keys = [_normalise_mapping_key(key)]
    reverse = _reverse_mapping_key(key)
    if reverse is not None:
        keys.append(reverse)
    return keys


def _version_for_key(value, table_type, key) -> str:
    """A table's version from a version setting, or ``"latest"``."""
    if value is None:
        return "latest"
    if table_type == "mapping":
        value = {_normalise_mapping_key(k): v for k, v in value.items()}
    for candidate in _candidate_keys(table_type, key):
        if candidate in value:
            return value[candidate].strip()
    return "latest"


def _option_entry(col_filters, table):
    """A table's entry in a layer's filters, or ``_MISSING``."""
    entries = col_filters.get(table["type"])
    if not isinstance(entries, dict):
        return _MISSING
    for candidate in _candidate_keys(table["type"], table["key"]):
        if candidate in entries:
            return entries[candidate]
    return _MISSING


def _table_entry(table, version, col_filters):
    """The filter entry a table applies: ``None`` if unfiltered, else every
    column of its specification, with ``None`` for an unfiltered column.

    Mirrors R's ``config_entry(table, config_record(...))``.
    """
    spec = _table_spec(table, version)
    if col_filters is None:
        return None
    entry = _MISSING
    if isinstance(col_filters, dict):
        entry = _option_entry(col_filters, table)
    if entry is _MISSING:
        return {col: list(s["defaults"]) for col, s in spec.items()}
    if entry is None:
        return None
    return {
        col: (list(entry[col]) if entry.get(col) is not None else None) for col in spec
    }


def _full(tables, version_of: Callable, col_filters) -> dict:
    """What every table resolves to, as a layer.

    Each version field names every table's concrete version, and
    ``col_filters`` holds every table with a filter specification in full.
    Mirrors R's ``settings_resolved()``.

    Parameters
    ----------
    version_of
        A function giving a table's chosen version, or ``"latest"``.
    col_filters
        ``"default"``, ``None`` (nothing filtered) or a layer's filters.
    """
    versions: dict[str, dict] = {}
    filters: dict[str, dict] = {}
    for table in tables:
        version = version_of(table)
        if version != "latest" and version not in table["versions"]:
            version = "latest"
        field_name = _VERSION_FIELD[table["type"]]
        versions.setdefault(field_name, {})[table["key"]] = _resolve_table_version(
            table, version
        )
        entry = _table_entry(table, version, col_filters)
        if entry is None or len(entry) > 0:
            filters.setdefault(table["type"], {})[table["key"]] = entry
    out = {k: v for k, v in versions.items() if v}
    if filters:
        out["col_filters"] = filters
    return out


# --- Checking against the database ---------------------------------------------


def _find_table(tables, table_type, key):
    try:
        keys = _candidate_keys(table_type, key)
    except _ShapeError:
        return None
    for table in tables:
        if table["type"] == table_type and table["key"] in keys:
            return table
    return None


def _quoted(values):
    return ", ".join(f'"{v}"' for v in values)


def _check_tables(layer, tables, warn=True) -> list[str]:
    """Entries that do not match the registered tables.

    Checks each code type or mapping key, each version, and each filter
    value against the specification of the version the layer selects for
    that table. Columns a version registers no filter for are not checked.
    Mirrors R's ``settings_check_tables()``.
    """
    bullets = []
    for field_name, table_type in VERSION_TYPES.items():
        value = layer.get(field_name)
        if value is None:
            continue
        for key, version in value.items():
            table = _find_table(tables, table_type, key)
            if table is None:
                bullets.append(f'{field_name}: no {table_type} table for "{key}".')
            elif version != "latest" and version not in table["versions"]:
                bullets.append(
                    f'{field_name}: "{key}" has no version "{version}" '
                    f"(registered: {_quoted(table['versions'])})."
                )

    col_filters = layer.get("col_filters")
    if isinstance(col_filters, dict):
        for table_type, entries in col_filters.items():
            for key, entry in entries.items():
                table = _find_table(tables, table_type, key)
                if table is None:
                    bullets.append(f'col_filters: no {table_type} table for "{key}".')
                    continue
                if entry is None:
                    continue
                version = _version_for_key(
                    layer.get(_VERSION_FIELD[table_type]), table_type, key
                )
                if version not in table["versions"]:
                    version = "latest"
                spec = _table_spec(table, version)
                for col, values in entry.items():
                    if values is None or col not in spec:
                        continue
                    unknown = [v for v in values if v not in spec[col]["values"]]
                    if unknown:
                        bullets.append(
                            f'col_filters: "{key}" column {col} has no registered '
                            f"value {_quoted(unknown)} in version "
                            f'"{_resolve_table_version(table, version)}".'
                        )

    if warn and bullets:
        _warn(
            "Some settings do not match the database's registered tables:\n"
            + "\n".join(f"  x {b}" for b in bullets)
            + "\nAn unknown table is ignored and an unknown version errors at "
            "the query. An unknown value matches no rows.",
            "codeminer_settings_unmatched",
        )
    return bullets


def _new_columns(layer, full, tables) -> list[str]:
    """Columns the database now filters by default that the layer's entries
    leave out.

    A table's entry replaces its default filters as a whole, so a column it
    leaves out is not filtered. The file's ``full`` record names every
    column a table could be filtered on when the file was written, so a
    column missing from it is new to the database since. Only columns whose
    defaults leave some value out are reported. Mirrors R's
    ``settings_new_columns()``.
    """
    col_filters = layer.get("col_filters")
    if not isinstance(col_filters, dict):
        return []
    written = full.get("col_filters")
    out = []
    for table_type, entries in col_filters.items():
        field_name = _VERSION_FIELD[table_type]
        for key, entry in entries.items():
            if entry is None:
                continue
            keys = _candidate_keys(table_type, key)
            table = _find_table(tables, table_type, key)
            written_versions = full.get(field_name)
            written_keys = (
                [k for k in keys if k in written_versions]
                if isinstance(written_versions, dict)
                else []
            )
            if table is None or not written_keys:
                # A table the file did not know about at all
                continue
            written_layer = (
                written.get(table_type, {}) if isinstance(written, dict) else {}
            )
            written_entries = [written_layer[k] for k in keys if k in written_layer]
            if not written_entries or written_entries[0] is None:
                # The file did not record this table's columns
                continue
            known = set(entry) | {c for e in written_entries if e for c in e}
            version = _version_for_key(layer.get(field_name), table_type, key)
            if version not in table["versions"]:
                version = "latest"
            spec = _table_spec(table, version)
            for col, col_spec in spec.items():
                restrictive = set(col_spec["values"]) - set(col_spec["defaults"])
                if restrictive and col not in known:
                    out.append(
                        f'"{table["key"]}" ({table_type}): {col}, filtered by '
                        f"default to {_quoted(col_spec['defaults'])}"
                    )
    return out


def _warn_new_columns(new_columns):
    if new_columns:
        _warn(
            "The database now filters columns this file does not mention, so "
            "they will not be filtered:\n"
            + "\n".join(f"  * {c}" for c in new_columns)
            + "\nA table's entry replaces its default filters as a whole. To "
            "filter these columns, add them to the file.",
            "codeminer_settings_new_filters",
        )


def _abort_strict(mismatches, new_columns):
    if not mismatches and not new_columns:
        return
    bullets = list(mismatches) + [
        f"{c}: new since the file was written, and would not be filtered."
        for c in new_columns
    ]
    raise CodeMinerSettingsError(
        "The settings do not match the database, so they were not applied:\n"
        + "\n".join(f"  x {b}" for b in bullets)
        + "\nUse `strict=False` to apply them with a warning.",
        error_type="codeminer_settings_unmatched",
    )


def _normalise_entry(entry):
    """A filter entry in a comparable form: only filtered columns, with
    sorted unique values."""
    if entry is None:
        return None
    return {
        col: sorted(set(values)) for col, values in entry.items() if values is not None
    }


def _report_drift(full, layer, tables):
    """Report tables that now resolve differently from the file's record."""
    now = _full(
        tables,
        lambda table: _version_for_key(
            layer.get(_VERSION_FIELD[table["type"]]), table["type"], table["key"]
        ),
        layer.get("col_filters", "default"),
    )
    bullets = []
    for field_name, table_type in VERSION_TYPES.items():
        then = full.get(field_name)
        if not isinstance(then, dict):
            continue
        for key, version in then.items():
            current = (now.get(field_name) or {}).get(key)
            if current is None or current == version:
                continue
            bullets.append(
                f'{key} ({table_type}): version "{version}" then, "{current}" now.'
            )
    then_filters = full.get("col_filters")
    then_filters = then_filters if isinstance(then_filters, dict) else {}
    now_filters = now.get("col_filters") or {}
    for field_name, table_type in VERSION_TYPES.items():
        then = then_filters.get(table_type) or {}
        current = now_filters.get(table_type) or {}
        for key in list(dict.fromkeys([*then, *current])):
            then_version = (
                full.get(field_name).get(key)
                if isinstance(full.get(field_name), dict)
                else None
            )
            now_version = (now.get(field_name) or {}).get(key)
            if then_version != now_version:
                continue
            if _normalise_entry(then.get(key, {})) == _normalise_entry(
                current.get(key, {})
            ):
                continue
            bullets.append(f"{key} ({table_type}): the filters differ.")
    if bullets:
        _inform(
            "Some tables now resolve differently from when the file was written:\n"
            + "\n".join(f"  * {b}" for b in bullets)
            + '\nUse `apply="full"` to apply the settings as they were.'
        )
    return bullets


def _report_database(then, now):
    """Say when a file was written against another build of the database."""
    then_built = (then or {}).get("built_at") if isinstance(then, dict) else None
    now_built = (now or {}).get("built_at") if isinstance(now, dict) else None
    if then_built is None or now_built is None:
        return
    if then_built != now_built:
        _inform(
            f'The file was written against a database built at "{then_built}"; '
            f'the database in use was built at "{now_built}".'
        )


# --- Conditions ---------------------------------------------------------------


def _warn(message, warning_type):
    import warnings

    warnings.warn(CodeMinerSettingsWarning(message, warning_type), stacklevel=3)


def _inform(message):
    print(f"ℹ {message}", file=sys.stderr)


# --- Writing JSON -------------------------------------------------------------


def _sorted(d: dict) -> dict:
    return {k: d[k] for k in sorted(d)}


def _sorted_deep(x):
    if isinstance(x, dict):
        return {k: _sorted_deep(x[k]) for k in sorted(x)}
    if isinstance(x, list):
        return [_sorted_deep(v) for v in x]
    return x


def _layer_to_json(layer: dict) -> dict:
    """A layer in the shape the file format writes, with sorted keys and
    filter values always as arrays of strings."""
    out = {}
    for field_name in VERSION_TYPES:
        value = layer.get(field_name)
        if value is None:
            continue
        out[field_name] = _sorted(value)
    if "col_filters" in layer:
        col_filters = layer["col_filters"]
        if col_filters is None:
            out["col_filters"] = None
        else:
            out["col_filters"] = {
                table_type: {
                    key: (
                        None
                        if entry is None
                        else {
                            col: (
                                None
                                if values is None
                                else [str(v) for v in _as_list(values)]
                            )
                            for col, values in _sorted(entry).items()
                        }
                    )
                    for key, entry in _sorted(entries).items()
                }
                for table_type, entries in _sorted(col_filters).items()
            }
    return _sorted(out)


def _settings_json(settings, full=None, description=None, provenance=None) -> str:
    """A settings file's text, as R's ``settings_json()`` writes it."""
    doc: dict[str, Any] = {"format": FORMAT_NAME, "format_version": FORMAT_VERSION}
    if description is not None:
        doc["description"] = description
    doc["changes"] = _layer_to_json(settings)
    if full is not None:
        doc["full"] = _layer_to_json(full)
    if provenance is not None:
        doc["provenance"] = _sorted_deep(provenance)
    return _dump(doc) + "\n"


def _dump(x, indent: int = 0) -> str:
    """JSON text laid out as R's ``jsonlite::toJSON(pretty = TRUE)`` writes
    it, so files written in R and Python are byte for byte the same: objects
    one member per line with two-space indents, arrays of values on one line
    (``["E", "G"]``), and UTF-8 text rather than ``\\u`` escapes."""
    if isinstance(x, dict):
        if not x:
            return "{}"
        inner = " " * (indent + 2)
        members = ",\n".join(
            f"{inner}{_dump(str(k))}: {_dump(v, indent + 2)}" for k, v in x.items()
        )
        return "{\n" + members + "\n" + " " * indent + "}"
    if isinstance(x, (list, tuple)):
        return "[" + ", ".join(_dump(v, indent) for v in x) + "]"
    return json.dumps(x, ensure_ascii=False)


# --- Reading JSON -------------------------------------------------------------


class _ShapeError(Exception):
    """A malformed value, reported under the file's header."""


def _check_path(path) -> str:
    if isinstance(path, os.PathLike):
        path = os.fspath(path)
    if not isinstance(path, str) or not path:
        raise TypeError("path must be a single file path.")
    return path


def _reject_constant(name):
    raise ValueError(f"{name} is not valid JSON")


def _parse_settings_json(text: str, path: str = "<text>") -> CodeMinerSettings:
    """Parse and check a settings file's text."""
    header = f"{path} is not a valid codeminer settings file."

    def invalid(message):
        return CodeMinerSettingsError(
            f"{header} {message}", error_type="codeminer_settings_invalid"
        )

    try:
        doc = json.loads(text, parse_constant=_reject_constant)
    except ValueError as e:
        raise invalid(str(e)) from None
    if not isinstance(doc, dict):
        raise invalid("It must be a JSON object.")
    if doc.get("format") != FORMAT_NAME:
        raise invalid(f'Its `format` must be "{FORMAT_NAME}".')
    version = doc.get("format_version")
    if not _is_whole_number(version):
        raise invalid("Its `format_version` must be a whole number.")
    if version > FORMAT_VERSION:
        raise CodeMinerSettingsError(
            f"{path} uses settings format version {int(version)}. This "
            f"codeminer reads version {FORMAT_VERSION}. Update codeminer to "
            "read it.",
            error_type="codeminer_settings_too_new",
        )
    if version < 1:
        raise invalid("Its `format_version` must be at least 1.")
    _warn_unknown_fields([k for k in doc if k not in _TOP_LEVEL_FIELDS], "the file")
    if "changes" not in doc:
        raise invalid("It has no `changes`.")
    description = doc.get("description")
    if description is not None and not isinstance(description, str):
        raise invalid("Its `description` must be a string.")
    provenance = doc.get("provenance")
    if provenance is not None and not isinstance(provenance, dict):
        raise invalid("Its `provenance` must be an object.")
    try:
        settings = _layer_from_json(doc["changes"], "changes", keep_none_columns=False)
        full = None
        if doc.get("full") is not None:
            full = _layer_from_json(doc["full"], "full", keep_none_columns=True)
    except _ShapeError as e:
        raise invalid(str(e)) from None
    return CodeMinerSettings(
        changes=settings,
        full=full,
        description=description,
        provenance=provenance,
    )


def _is_whole_number(x) -> bool:
    if isinstance(x, bool):
        return False
    if isinstance(x, int):
        return True
    return isinstance(x, float) and x.is_integer()


def _warn_unknown_fields(fields, where):
    if fields:
        s = "" if len(fields) == 1 else "s"
        _warn(
            f"Ignoring unknown field{s} in {where}: {', '.join(fields)}.",
            "codeminer_settings_unknown_field",
        )


def _layer_from_json(x, where: str, keep_none_columns: bool) -> dict:
    """A layer (``changes`` or ``full``) from parsed JSON.

    JSON ``null`` stays ``None`` ("don't filter"): it is never dropped, which
    would turn it into "use the defaults". A column that is ``null`` is
    dropped from ``settings``, where absent means the same, but kept in
    ``full``, to tell a column left unfiltered from one that is new.
    """
    if not isinstance(x, dict):
        raise _ShapeError(f"`{where}` must be an object.")
    _warn_unknown_fields([k for k in x if k not in SETTINGS_FIELDS], f"`{where}`")
    out = {}
    for field_name, table_type in VERSION_TYPES.items():
        if field_name in x:
            versions = _version_from_json(
                x[field_name], table_type, f"{where}.{field_name}"
            )
            if versions is not None:
                out[field_name] = versions
    if "col_filters" in x:
        out["col_filters"] = _col_filters_from_json(
            x["col_filters"], f"{where}.col_filters", keep_none_columns
        )
    return out


def _version_from_json(value, table_type, where):
    """Versions keyed by table, or ``None`` for the string ``"latest"``,
    which means the same as leaving the field out."""
    hint = (
        f"`{where}` must be an object of version strings, keyed by "
        + ('"from > to"' if table_type == "mapping" else "code type")
        + ". Leave it out for the latest versions."
    )
    if isinstance(value, str):
        if not value.strip():
            raise _ShapeError(f"`{where}`: version strings must not be empty.")
        if value.strip() == "latest":
            return None
        example = "Read v3 > ICD-10" if table_type == "mapping" else "ICD-10"
        raise _ShapeError(
            f'`{where}` is the version "{value.strip()}" on its own. A version '
            "must name the table it applies to, as in "
            f'{{"{example}": "{value.strip()}"}}.'
        )
    if not (
        isinstance(value, dict)
        and value
        and all(isinstance(v, str) for v in value.values())
    ):
        raise _ShapeError(hint)
    out = {}
    for key, version in value.items():
        key = key.strip()
        if not key:
            raise _ShapeError(f"`{where}`: every entry must be keyed by a code type.")
        if not version.strip():
            raise _ShapeError(f"`{where}`: version strings must not be empty.")
        if table_type == "mapping":
            key = _normalise_mapping_key(key)
        if key in out:
            raise _ShapeError(f'`{where}`: keys must be unique: "{key}".')
        out[key] = version.strip()
    return out


def _col_filters_from_json(value, where, keep_none_columns):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _ShapeError(f"`{where}` must be an object or null.")
    unknown = [k for k in value if k not in TABLE_TYPES]
    if unknown:
        s = "" if len(unknown) == 1 else "s"
        raise _ShapeError(
            f"`{where}` has unknown table type{s} {_quoted(unknown)}. "
            f"Use {_quoted(TABLE_TYPES)}."
        )
    out = {}
    for table_type, layer in value.items():
        layer_where = f"{where}.{table_type}"
        if layer is None:
            continue
        if not isinstance(layer, dict):
            raise _ShapeError(f"`{layer_where}` must be an object.")
        entries = {}
        for key, entry in layer.items():
            entry_where = f'{layer_where}["{key}"]'
            if table_type == "mapping":
                key = _normalise_mapping_key(key)
            if entry is None:
                entries[key] = None
                continue
            if not isinstance(entry, dict):
                raise _ShapeError(f"`{entry_where}` must be an object or null.")
            columns = {}
            for col, values in entry.items():
                parsed = _filter_values_from_json(values, f'{entry_where}["{col}"]')
                if parsed is None and not keep_none_columns:
                    continue
                columns[col] = parsed
            entries[key] = columns
        out[table_type] = entries
    return out


def _filter_values_from_json(values, where):
    """One column's values: ``null`` is ``None``, and values must be strings."""
    message = f"`{where}` must be an array of strings or null."
    if values is None:
        return None
    if isinstance(values, (list, tuple)):
        values = list(values)
    elif isinstance(values, dict):
        raise _ShapeError(message)
    else:
        values = [values]
    if any(v is None or isinstance(v, (bool, list, tuple, dict)) for v in values):
        raise _ShapeError(message)
    numbers = [i for i, v in enumerate(values) if isinstance(v, (int, float))]
    if numbers:
        for i in numbers:
            v = values[i]
            if not _is_whole_number(v) or abs(v) >= 2**53:
                raise _ShapeError(
                    f"`{where}` holds a number; codes and identifiers must be "
                    "strings. Large identifiers, such as SNOMED CT ones, lose "
                    "digits as JSON numbers. Quote them."
                )
        what = (
            "a number; read as a string"
            if len(numbers) == 1
            else ("numbers; read as strings")
        )
        _warn(
            f"`{where}` holds {what}. Quote values in settings files.",
            "codeminer_settings_number",
        )
        for i in numbers:
            values[i] = str(int(values[i]))
    if not all(isinstance(v, str) for v in values):
        raise _ShapeError(message)
    return values


# --- Summaries ----------------------------------------------------------------


def _summary_lines(settings: dict) -> list[str]:
    if not settings:
        return ["(none: every table on its latest version and default filters)"]
    lines = []
    for field_name in VERSION_TYPES:
        value = settings.get(field_name)
        if value is None:
            continue
        if isinstance(value, str):
            lines.append(f"{field_name}: {value} (every table)")
        else:
            lines.append(
                f"{field_name}: " + ", ".join(f"{k} = {v}" for k, v in value.items())
            )
    if "col_filters" in settings:
        col_filters = settings["col_filters"]
        if col_filters is None:
            lines.append("col_filters: none (every table unfiltered)")
        else:
            lines.append("col_filters:")
            for table_type, entries in col_filters.items():
                for key, entry in entries.items():
                    if entry is None:
                        text = "unfiltered"
                    elif not entry:
                        text = "no columns filtered"
                    else:
                        text = "; ".join(
                            f"{col}: "
                            + (
                                "unfiltered"
                                if values is None
                                else (", ".join(values) if values else "(none)")
                            )
                            for col, values in entry.items()
                        )
                    lines.append(f"  {table_type} {key}: {text}")
    return lines
