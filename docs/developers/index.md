# Developers

campi is made to be built on: from your own scripts through the HTTP API, on the camera with a
pipeline, or inside the server with a plugin. None of these needs a change to campi itself.

| You want to... | Read |
|---|---|
| get frames, depth and data into your own code | [HTTP API](../API.md) |
| run your own code on an OAK camera (a model, a camera setup) | [Writing a pipeline](../PIPELINES.md) |
| add a feature to the server, with a panel and settings | [Writing a plugin](../PLUGINS.md#writing-a-plugin) |
| share a plugin with others | [Sharing a plugin (pip)](../PLUGINS.md#sharing-a-plugin-pip) |
| change campi itself | [Contributing](contributing.md) |
| release a version (maintainers) | [Releasing](releasing.md) |

Plugins and pipelines that use campi only through these APIs can use any licence, including
closed and commercial ones: see [Licence](../project/license.md).

## Getting set up

You don't need a Pi or a camera to work on most of campi:

```bash
git clone https://github.com/mohas95/campi_server.git && cd campi_server
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python3 app.py                       # development server on http://localhost:5000
```

More in [Contributing → Getting set up](contributing.md#getting-set-up).

## Tests

The tests in `tests/` start campi with a **fake webcam** (`tests/fake_camera.py`), so they run
anywhere, in about a second:

```bash
pip install pytest
python -m pytest tests
```

They go through the server's HTTP API: the pages, errors with no camera, configuring a webcam,
lossless frames, raw frames, synchronised captures (npz and zip), keeping the running camera when
a change is rejected, the built-in plugins loading and validating their settings, and the
timelapse plugin saving files. They also check that the version numbers agree. They don't cover
OAK cameras, which need the hardware.

On GitHub, every push and pull request also runs a lint (ruff, shellcheck, the plugin panels'
JavaScript), the tests on Python 3.10 and 3.13 on ARM and x86, and the real installer on fresh
ARM and x86 machines: see [Releasing → Automatic tests](releasing.md#automatic-tests).

## This documentation

This site is built from the repository's `docs/` folder with
[Material for MkDocs](https://squidfunk.github.io/mkdocs-material/). To preview a change:

```bash
pip install -r docs/requirements.txt
python scripts/gen_plugin_docs.py     # the plugin settings pages, generated from the plugins
mkdocs serve                          # http://127.0.0.1:8000, reloads as you edit
```

The guides in `docs/` (Install, Cameras, API, Pipelines, Plugins, Streaming) read well on GitHub
too. The plugin settings pages are generated: change the plugin, then run the script. Publishing
is automatic: see [Releasing → Documentation site](releasing.md#documentation-site).
