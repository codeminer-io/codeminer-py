"""Custom exception classes for the CodeMiner client."""


class CodeMinerError(Exception):
    """Error returned by the CodeMiner API.

    Attributes
    ----------
    error_type : str | None
        The R error class name (e.g. "codeminer_arg_validation_error").
    error_message : list[dict] | None
        The structured message vector from the API, preserving bullet-type
        names ("x", "!", "i", "*", "-").
    """

    def __init__(self, message, error_type=None, error_message=None):
        super().__init__(message)
        self.error_type = error_type
        self.error_message = error_message


class CodeMinerSettingsError(CodeMinerError, ValueError):
    """A settings file that cannot be read, written or applied.

    ``error_type`` names the R condition class, as for :class:`CodeMinerError`:

    - ``"codeminer_settings_invalid"``: not a settings file, or malformed.
    - ``"codeminer_settings_too_new"``: a newer format version than this
      client reads.
    - ``"codeminer_settings_exists"``: the file to write already exists.
    - ``"codeminer_settings_unmatched"``: with ``strict=True``, the settings
      do not match the database.
    """


class CodeMinerSettingsWarning(UserWarning):
    """A warning about a settings file.

    Attributes
    ----------
    warning_type : str
        The R condition class: ``"codeminer_settings_unknown_field"``,
        ``"codeminer_settings_number"``, ``"codeminer_settings_unmatched"``
        or ``"codeminer_settings_new_filters"``.
    """

    def __init__(self, message, warning_type=None):
        super().__init__(message)
        self.warning_type = warning_type
