# Contributing to campi

Thanks for wanting to help! campi is a small project, so every bug report, docs fix, pipeline and plugin makes a real difference.

**Contents:** [Ways to help](#ways-to-help) · [Reporting a bug](#reporting-a-bug) · [Getting set up](#getting-set-up) · [Project layout](#project-layout) · [Making a change](#making-a-change) · [Pull requests](#pull-requests) · [Licence and CLA](#licence-and-cla) · [Be kind](#be-kind)

## Ways to help

- **Report what happens on your hardware.** campi is mostly tested on a Raspberry Pi 5 with Raspberry Pi OS, an OAK-D Pro and a few USB webcams. Results from a Pi 4, other OAK models, other webcams or other Linux machines are very useful, even when everything works.
- **Fix the docs.** If something confused you, it will confuse the next person too.
- **Write a plugin** ([docs/PLUGINS.md](https://github.com/mohas95/campi_server/blob/main/docs/PLUGINS.md)). Most new features belong in a plugin. A niche plugin is best shared as its own pip package, under any licence you like ([plugin exception](https://github.com/mohas95/campi_server/blob/main/PLUGIN-EXCEPTION.md)). A widely useful one can come into `plugins/`.
- **Write a pipeline** for OAK cameras ([docs/PIPELINES.md](https://github.com/mohas95/campi_server/blob/main/docs/PIPELINES.md)).
- **Pick an item from the [roadmap](https://github.com/mohas95/campi_server/blob/main/README.md#-roadmap)** or an open [issue](https://github.com/mohas95/campi_server/issues). Comment first, so two people don't build the same thing.
- **Add automated tests.** The repository has no test suite yet; a first set (for example for the plugin manager and the data API, using a fake camera) would be a great contribution.

## Reporting a bug

Open an [issue](https://github.com/mohas95/campi_server/issues/new/choose) with:

- the campi version (⚙ Settings → Server, or `curl http://<pi>:5000/server`);
- the Pi model and OS (`cat /etc/os-release`), and the camera;
- what you did, what you expected, and what happened;
- the log around the problem: `journalctl -u campi -n 200 --no-pager`.

**Security problems:** please don't open a public issue. See [SECURITY.md](https://github.com/mohas95/campi_server/blob/main/SECURITY.md).

## Getting set up

You don't need a Pi to work on most of campi: any Linux machine with a USB webcam works, and the server also starts with no camera at all.

```bash
git clone https://github.com/<you>/campi_server.git && cd campi_server
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python3 app.py                       # development server on http://localhost:5000
```

On Debian or Ubuntu you'll also want `sudo apt install v4l-utils libgl1` (webcam formats, OpenCV). For OAK cameras, add the udev rule from [docs/INSTALL.md](https://github.com/mohas95/campi_server/blob/main/docs/INSTALL.md#manual-install). For streaming, run `sudo bash plugins/publish/install.sh` (ffmpeg and MediaMTX).

Your configuration goes in `config/` and files campi makes go in `data/`. Both are git-ignored, as are your own pipelines (`custom_pipelines/`) and plugins (`custom_plugins/`).

## Project layout

| Path | What's there |
|---|---|
| `app.py` | the Flask app: web page, HTTP API, camera configuration |
| `camera/` | camera drivers (`v4l2_camera.py`, `depthai_camera.py`), health and reconnect (`health.py`), the pipeline API (`pipeline_definition.py`) |
| `camera/pipelines/` | built-in OAK pipelines (listed in `config/custom_pipelines.default.json`) |
| `campi_plugin.py` | the public plugin API (versioned: `API_VERSION`) |
| `plugin_manager.py` | finding, loading, activating and running plugins |
| `plugins/` | built-in plugins: `publish`, `timelapse`, `monitor` |
| `system.py`, `paths.py`, `campi_version.py` | server info, restart / reboot, folders, version |
| `templates/` | the main page and the Settings page |
| `scripts/install.sh` | the installer |
| `scripts/gen_plugin_docs.py` | writes the plugin settings pages of the documentation site |
| `docs/` | the guides, and the documentation site's pages (`mkdocs.yml`) |
| `tests/` | the automated tests, with a fake webcam (`pytest tests`) |
| `test/` | example clients for the API |
| `.github/workflows/` | the checks run on every pull request, releases and the documentation site |

## Making a change

Some things matter more than usual in campi, because it runs unattended:

- **Never block or crash the camera.** Request handlers and plugins read frames; they don't hold the camera's lock for long, and they never let an exception escape into the camera's thread.
- **Fail clearly.** Return JSON errors with the right HTTP code. Reject bad input *before* changing anything that's running.
- **Plugins use only `campi_plugin`** (the context, `Frame`, `Capture`, `Unavailable`), never `app.py` internals. If a plugin needs something the API doesn't offer, propose adding it to the API.
- **Keep the plugin API compatible.** Changing or removing something in `campi_plugin.py` means a new `API_VERSION` and a major campi version, so add rather than change.
- **Secrets stay secret.** Stream keys and passwords are written with mode 600 and never returned by the API or shown in logs.
- **Run the tests** (`pip install pytest && python -m pytest tests`, no camera needed), and add one for what you changed when you can. They run on every pull request too.
- **Update the docs** that describe what you changed (README, `docs/`), and add an entry at the top of [CHANGES.md](https://github.com/mohas95/campi_server/blob/main/CHANGES.md).
- **Write for people.** Plain, direct sentences in docs and in messages on the page; say what to do, not just what went wrong.

## Pull requests

1. Fork, then create a branch: `git checkout -b fix-webcam-reconnect`.
2. Make the change, run the tests, and test it on real hardware if it touches cameras, streaming or the installer.
3. Open a pull request against `main`. Say **what** changed, **why**, and **what you tested it on** (Pi model, OS, camera). Screenshots help for anything on the page.
4. Tick the **CLA** box in the pull request (see below).
5. Keep it focused: one feature or fix per pull request is much easier to review.

## Licence and CLA

campi is licensed under the [GNU GPL v3](https://github.com/mohas95/campi_server/blob/main/LICENSE) with a [plugin exception](https://github.com/mohas95/campi_server/blob/main/PLUGIN-EXCEPTION.md). Plugins and pipelines you publish **separately** can use any licence; this section is about contributions to campi itself.

Contributions to this repository need the **[Contributor License Agreement](https://github.com/mohas95/campi_server/blob/main/CLA.md)** (CLA). You agree to it by ticking the box in your pull request. In plain words:

- **You keep the copyright** to what you wrote.
- You let the maintainer use your contribution under any licence, so campi can be relicensed or offered commercially in the future without tracking down every past contributor.
- In return, your contribution will **always also stay available under campi's open-source licence**.
- You confirm the work is yours to give (and that your employer agrees, if they have rights to it).

Small fixes such as typos are covered too: the same box, one tick per pull request.

## Be kind

Be patient and respectful in issues, reviews and discussions. Everyone here is giving their time, and many people are new to Raspberry Pis, cameras or open source. Assume good intent, explain rather than dismiss, and keep criticism about the code, not the person.
