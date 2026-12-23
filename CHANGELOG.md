# Changelog

User-facing changes to codeminer-py, newest first. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). The package is alpha
software, so a minor version can break its interface.

## Unreleased

### Added

- `get_database_description()` describes the database build the API serves,
  from its new `/database` endpoint.
- `write_codeminer_settings()` records that build in `provenance.database`, so
  `use_codeminer_settings()` can say when a file was written against another
  build. Against an older API without the endpoint, the file leaves it out as
  before.

### Changed

- **Breaking:** a settings file's two sets of settings are named `changes`
  (was `settings`) and `full` (was `resolved`), in the file and on
  `CodeMinerSettings`, following the R package. `changes` is what was changed
  from the database's defaults, and `full` is every table as it was when the
  file was written. A file written with the earlier names is refused.
- **Breaking:** `use_codeminer_settings()` takes `apply="changes"` (the
  default) or `apply="full"` in place of `pinned=False` and `pinned=True`.
- **Breaking:** a version must name the table it applies to, as in the
  codeminer R package. `config.lookup_version`, `config.relationship_version`
  and `config.map_version` take `"latest"` or a dict keyed by code type
  (`"from > to"` for mappings), such as `{"ICD-10": "UKB v4"}`. Any other
  string, which used to apply to every table, now raises `ValueError` at the
  first call that reads it. A settings file with such a string is refused
  with `CodeMinerSettingsError` (`codeminer_settings_invalid`), and one with
  `"latest"` reads as if the field were left out. The `*_version` arguments
  of the query functions are unchanged.

## 0.6.0 - 2026-12-09

### Added

- Settings files: `write_codeminer_settings()`, `read_codeminer_settings()` and
  `use_codeminer_settings()` save and apply `config.lookup_version`,
  `config.relationship_version`, `config.map_version` and `config.col_filters`
  as JSON, in the same format as the codeminer R package.
- `config.update()` sets several options at once, for example to restore the
  settings that `use_codeminer_settings()` returns.

## 0.5.0 - 2026-12-08

### Changed

- `config.type` is renamed `config.code_type`, to match R's
  `codeminer.code_type` option. There is no alias, so setting `config.type`
  raises an unknown-option error. Query functions keep their `type` argument.

## 0.4.0 - 2026-12-08

### Added

- `config.lookup_version`, `config.relationship_version` and
  `config.map_version` accept a dict keyed by code type (or `"from > to"` for
  mappings) as well as a single version.
- `config.max_traversal_nodes` and `config.max_tree_codes` set the defaults for
  `max_nodes` and `max_codes`.
- `with_col_filters()` context manager.
- The codeminer-py logo in the README, and a logo and favicon on the docs site.

## 0.3.0 - 2026-11-18

### Added

- `config.col_filters`, used by every query function when a call passes no
  `col_filters`. `None` turns filtering off.

### Changed

- Setting an unknown `config` option raises an error instead of doing nothing.

## 0.2.0 - 2026-11-02

### Added

- A rewrite that mirrors the codeminer.api R client, with the same function and
  argument names: `DESCRIPTION()`, `CODES()`, `CODES_LIKE()`, `CHILDREN()`,
  `N_CHILDREN()`, `PARENTS()`, `N_PARENTS()`, `MAP()`, the attribute and
  relationship-type functions, `get_relationship_tree()`,
  `check_api_connection()`, `get_codeminer_metadata()`, and the `OR`, `AND` and
  `NOT` combinators.
- The `config` object and the `with_type()` context manager.
- The `CodeList` class, mirroring R's `codeminer_codelist`.
- Authentication strategies: `auth_none()`, `auth_dev_user()`,
  `auth_bearer_token()`, `auth_custom()` and `auth_use()`.
- `config.map_from` and `config.map_to`, so `MAP()` has the same defaults as
  core codeminer.
- MIT licence.

## 0.1.0 - 2025-10-05

- First version of the client.
