"""
Timelapse plugin: saves a capture (one or more streams, plus data outputs and metadata) every
N seconds, e.g. to follow plant growth over weeks. Old captures are removed by age and/or total
size, and capturing pauses when the disk is nearly full.

Files, in <data folder>/timelapse/ (paths.py: DATA_DIR, CAMPI_DATA_DIR):
    2026-12-07/
        143000_rgb.png        one image per stream (PNG: lossless, 16-bit depth stays 16-bit)
        143000_depth.png
        143000.json           metadata: times, camera, stream descriptions, data outputs
                              (e.g. detections) and lens calibration (like GET /capture)

Endpoints (besides the generic /plugins/timelapse ones):
    GET /plugins/timelapse/latest?stream=rgb     JPEG preview of the latest capture
    GET /plugins/timelapse/sets?limit=50         the latest capture sets, newest first
    GET /plugins/timelapse/files/<day>/<file>    download a saved file

It also serves as the second example plugin in docs/PLUGINS.md: it uses settings marked "live"
(no restart), the capture API, its data folder, and its own endpoints.
"""

from campi_plugin import PluginDefinition

from .timelapse import SPEC, Timelapse

PLUGIN = PluginDefinition(
    name="timelapse",
    title="Timelapse",
    description="Saves the selected streams (and data, metadata, calibration) every few minutes. "
                "Old captures are removed by age or total size.",
    version="1.0",
    create=Timelapse,
    settings=SPEC,
    panel="panel.js",
    docs="docs/PLUGINS.md",
)
