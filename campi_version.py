"""campi's version (semantic versioning: MAJOR.MINOR.PATCH).

MAJOR: a change that breaks existing setups, clients or plugins.
MINOR: new features, everything that worked still works.
PATCH: bug fixes only.

The plugin API has its own number (campi_plugin.API_VERSION), which changes only when plugins
need updating. Shown on Settings → Server and in GET /server ("version").
"""
__version__ = "1.0.1"
