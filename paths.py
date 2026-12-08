"""
Where campi_server keeps its files. Every path is absolute, so the server works no matter
which directory it is started from.

    BASE_DIR      the repository folder (where this file is)
    CONFIG_DIR    your configuration: <repo>/config by default, or $CAMPI_CONFIG_DIR if set
                  - last_camera_config.json   the camera to restore at startup (written by the server)
                  - custom_pipelines.json     your pipeline list (optional; replaces the default list)
    DEFAULT_PIPELINES_CONFIG
                  the built-in pipeline list. Part of the code, so always <repo>/config, even when
                  CAMPI_CONFIG_DIR points elsewhere.

Set CAMPI_CONFIG_DIR (e.g. in the service file: Environment=CAMPI_CONFIG_DIR=/home/pi/.config/campi)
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
