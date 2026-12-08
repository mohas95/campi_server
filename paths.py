"""
Where campi_server keeps its files. Every path is absolute, so the server works no matter
which directory it is started from.

    BASE_DIR      the repository folder (where this file is)
    CONFIG_DIR    your configuration: <repo>/config by default, or $CAMPI_CONFIG_DIR if set
                  - last_camera_config.json   the camera to restore at startup (written by the server)
                  - custom_pipelines.json     your pipeline list (optional; replaces the default list)
                  - plugins/<name>/           each plugin's settings (and secrets, mode 600)
    DATA_DIR      files the server produces (e.g. timelapse images): <repo>/data, or $CAMPI_DATA_DIR
    DEFAULT_PIPELINES_CONFIG
                  the built-in pipeline list. Part of the code, so always <repo>/config, even when
                  CAMPI_CONFIG_DIR points elsewhere.

Plugins: BUILTIN_PLUGINS_DIR (<repo>/plugins) and CUSTOM_PLUGINS_DIR (<repo>/custom_plugins, yours).

Set CAMPI_CONFIG_DIR (e.g. in /etc/systemd/system/campi.service: Environment=CAMPI_CONFIG_DIR=/home/pi/.config/campi)
to keep your configuration outside the repository, so it survives re-cloning the code.
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

CONFIG_DIR = Path(os.environ.get("CAMPI_CONFIG_DIR") or BASE_DIR / "config").expanduser().resolve()

CAMERA_CONFIG_PATH = CONFIG_DIR / "last_camera_config.json"
CUSTOM_PIPELINES_CONFIG = CONFIG_DIR / "custom_pipelines.json"
DEFAULT_PIPELINES_CONFIG = BASE_DIR / "config" / "custom_pipelines.default.json"

CUSTOM_PIPELINES_DIR = BASE_DIR / "custom_pipelines"

DATA_DIR = Path(os.environ.get("CAMPI_DATA_DIR") or BASE_DIR / "data").expanduser().resolve()
BUILTIN_PLUGINS_DIR = BASE_DIR / "plugins"
CUSTOM_PLUGINS_DIR = BASE_DIR / "custom_plugins"
