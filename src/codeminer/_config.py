"""Global configuration and context managers for the codeminer client.

Mirrors R's ``options()`` system. Set persistent defaults on the ``config``
singleton, or use ``with_type()`` and ``with_col_filters()`` for temporary
overrides::

    import codeminer

    codeminer.config.code_type = "SNOMED CT"
    codeminer.config.map_to = "SNOMED CT"
    DESCRIPTION("diabetes")  # uses SNOMED CT

    with codeminer.with_type("BNF"):
        bnf_codes = CODES("0204")  # uses BNF

    MAP(bnf_codes)  # from_type inferred from DataFrame, to_type from config (SNOMED CT)

    with codeminer.with_col_filters({"relationship": {"SNOMED CT": None}}):
        CHILDREN("372756006")  # inactive relationships included
"""

from __future__ import annotations

from contextlib import contextmanager


class _Unset:
    """Sentinel for 'argument not provided by caller'."""

    def __repr__(self):
        return "<unset>"

    def __bool__(self):
        return False


_unset = _Unset()


_OPTIONS = (
    "code_type",
    "lookup_version",
    "relationship_version",
    "map_version",
    "map_from",
    "map_to",
    "base_url",
    "col_filters",
    "max_traversal_nodes",
    "max_tree_codes",
)


class CodeMinerConfig:
    """Global configuration for the codeminer client.

    Set attributes to change defaults for all subsequent function calls.
    Explicit function arguments always take priority over config values.

    Attributes
    ----------
    code_type : str | None
        Default code type (e.g. ``"ICD-10"``, ``"SNOMED CT"``). Not used by
        :func:`MAP`, which has its own ``map_from`` and ``map_to`` defaults.
        Mirrors R's ``codeminer.code_type`` option.
    lookup_version : str | dict[str, str]
        Default lookup table version: ``"latest"``, or a dict keyed by code
        type such as ``{"ICD-10": "UKB v4"}`` (code types it does not name
        resolve to ``"latest"``). A version must name the table it applies
        to, so any other string is an error at the first call that reads it.
        Mirrors R's ``codeminer.lookup_version`` option.
    relationship_version : str | dict[str, str]
        Default relationship table version.
    map_version : str | dict[str, str]
        Default mapping table version.
    map_from : str | None
        Default ``from_type`` for :func:`MAP`.
    map_to : str | None
        Default ``to_type`` for :func:`MAP`.
    base_url : str | None
        API base URL. If ``None``, falls back to the ``CODEMINER_BASE_URL``
        environment variable, then ``"http://127.0.0.1:8000"``.
    max_traversal_nodes : int
        Default ``max_nodes`` for hierarchy and attribute queries (R option
        ``codeminer.max_traversal_nodes``). The server applies no cap of its
        own.
    max_tree_codes : int
        Default ``max_codes`` for :func:`get_relationship_tree` (R option
        ``codeminer.max_tree_codes``).
    col_filters : str | dict | None
        Column filters sent when a call passes none. ``"default"`` for the
        server's default filters, ``None`` for no filtering, or a table-keyed
        dict such as ``{"relationship": {"SNOMED CT": None}}`` to include
        inactive SNOMED CT relationships in every query. An explicit
        ``col_filters`` argument always wins.
    """

    def __init__(self):
        self.code_type: str | None = None
        self.lookup_version: str | dict[str, str] = "latest"
        self.relationship_version: str | dict[str, str] = "latest"
        self.map_version: str | dict[str, str] = "latest"
        self.map_from: str | None = None
        self.map_to: str | None = None
        self.base_url: str | None = None
        self.col_filters: str | dict | None = "default"
        self.max_traversal_nodes: int = 20000
        self.max_tree_codes: int = 10000

    def __setattr__(self, name, value):
        # Only the options set in __init__ exist, so a misspelt name fails
        # loudly instead of silently creating an attribute nothing reads.
        if name not in _OPTIONS:
            raise AttributeError(
                f"config has no option {name!r}. Options: {', '.join(_OPTIONS)}"
            )
        object.__setattr__(self, name, value)

    def reset(self):
        """Reset all options to their defaults."""
        self.__init__()

    def update(self, **options):
        """Set several options at once.

        Takes the dict :func:`use_codeminer_settings` returns, so
        ``config.update(**old)`` restores the previous settings.

        Examples
        --------
        >>> config.update(code_type="ICD-10", lookup_version={"ICD-10": "UKB v4"})
        """
        unknown = [name for name in options if name not in _OPTIONS]
        if unknown:
            raise AttributeError(
                f"config has no option {unknown[0]!r}. Options: {', '.join(_OPTIONS)}"
            )
        for name, value in options.items():
            setattr(self, name, value)

    def __repr__(self):
        attrs = ", ".join(f"{k}={v!r}" for k, v in self.__dict__.items())
        return f"CodeMinerConfig({attrs})"


config = CodeMinerConfig()


def _resolve(value, config_attr, default=None):
    """Resolve a parameter value: explicit arg > config > default.

    Parameters
    ----------
    value
        The value passed by the caller. If ``_unset``, look up the config.
    config_attr : str
        Attribute name on the ``config`` singleton.
    default
        Fallback if both the caller and config provide no value.

    Returns
    -------
    The resolved value.
    """
    if not isinstance(value, _Unset):
        return value
    config_value = getattr(config, config_attr)
    if config_value is not None:
        return config_value
    return default


def _resolve_raw(value, config_attr):
    """Resolve a parameter value: explicit arg > config, with ``None`` kept.

    For options where ``None`` is a meaningful value (``col_filters``: no
    filtering), so unlike :func:`_resolve` a ``None`` in the config is
    returned as is rather than treated as unset.
    """
    if not isinstance(value, _Unset):
        return value
    return getattr(config, config_attr)


def _normalise_mapping_key(key: str) -> str:
    """Canonical ``"from > to"`` spacing for a mapping key."""
    parts = [p.strip() for p in key.split(">")]
    return " > ".join(parts)


def _resolve_version(value, config_attr, key):
    """Resolve a table version: explicit version > config entry for ``key`` > ``"latest"``.

    ``"latest"`` (the argument default) means "use the config". The config
    attribute is ``"latest"`` or a dict keyed by code type, or by
    ``"from > to"`` for ``map_version`` (matched in either direction). Keys
    the dict does not name resolve to ``"latest"``, which the server turns
    into the latest registered version. Any other string is refused, as R
    refuses it: a version must name the table it applies to.
    """
    if not isinstance(value, _Unset) and value != "latest":
        return value
    option = getattr(config, config_attr)
    if option is None or option == "latest":
        return "latest"
    if isinstance(option, str):
        example = "Read v3 > ICD-10" if config_attr == "map_version" else "ICD-10"
        raise ValueError(
            f"config.{config_attr} = {option!r} does not say which table it "
            "applies to. Use a dict keyed by "
            + ('"from > to"' if config_attr == "map_version" else "code type")
            + f", such as {{{example!r}: {option!r}}}."
        )
    if isinstance(option, dict):
        if key is None:
            return "latest"
        if config_attr == "map_version":
            option = {_normalise_mapping_key(k): v for k, v in option.items()}
            key = _normalise_mapping_key(key)
            a, _, b = key.partition(" > ")
            candidates = [key, f"{b} > {a}"]
        else:
            candidates = [key]
        for candidate in candidates:
            if candidate in option:
                return option[candidate]
        return "latest"
    raise TypeError(
        f'config.{config_attr} must be "latest" or a dict keyed by '
        f"code type; got {type(option).__name__}"
    )


@contextmanager
def with_type(type: str):
    """Temporarily set the default code type and :func:`MAP` target.

    Mirrors R's ``with_type()``, which sets both ``codeminer.code_type`` and
    ``codeminer.map_to``. The previous values are restored when the block
    exits, even on exception.

    Parameters
    ----------
    type : str
        The code type to use within the block.

    Examples
    --------
    >>> with with_type("BNF"):
    ...     bnf_codes = CODES("0204")
    """
    old_type = config.code_type
    old_map_to = config.map_to
    config.code_type = type
    config.map_to = type
    try:
        yield
    finally:
        config.code_type = old_type
        config.map_to = old_map_to


@contextmanager
def with_col_filters(col_filters: dict | None):
    """Temporarily set the column filters sent when a call passes none.

    Mirrors R's ``with_col_filters()``. A dict is merged into
    ``config.col_filters`` by table key: each ``lookup`` / ``relationship`` /
    ``mapping`` entry it names replaces that table's current entry, and tables
    it does not name keep theirs. ``None`` turns filtering off for the block.
    The previous value is restored when the block exits, even on exception.

    Parameters
    ----------
    col_filters : dict | None
        Table-keyed filters, e.g. ``{"relationship": {"SNOMED CT": None}}``,
        or ``None`` for no filtering.

    Examples
    --------
    >>> with with_col_filters({"relationship": {"SNOMED CT": None}}):
    ...     edges = HAS_ATTRIBUTES("372756006", type="SNOMED CT")
    """
    old = config.col_filters
    if col_filters is None:
        new = None
    else:
        if not isinstance(col_filters, dict):
            raise TypeError(
                "col_filters must be a dict keyed by lookup / relationship / "
                f"mapping, or None; got {type(col_filters).__name__}"
            )
        new = {k: dict(v) for k, v in old.items()} if isinstance(old, dict) else {}
        for table_type, entries in col_filters.items():
            merged = new.setdefault(table_type, {})
            if isinstance(entries, dict) and isinstance(merged, dict):
                merged.update(entries)
            else:
                new[table_type] = entries
    config.col_filters = new
    try:
        yield
    finally:
        config.col_filters = old
