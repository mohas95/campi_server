# Releasing and maintaining

For maintainers of campi. To install or update campi, see the
[installation guide](https://mohas95.github.io/campi_server/latest/getting-started/install/).

**Contents:** [Versions](#versions) · [Automatic tests](#automatic-tests) ·
[Releasing a new version](#releasing-a-new-version) · [When a release fails](#when-a-release-fails) ·
[Publishing an existing tag](#publishing-an-existing-tag) · [How the workflows work](#how-the-workflows-work) ·
[Documentation site](#documentation-site)

## Versions

campi uses [semantic versioning](https://semver.org/), as the README explains for users:

| Change | Example | Bump |
|---|---|---|
| Existing setups, clients or plugins have to change: an endpoint or response changed or removed, the plugin API changed, a Python version or OS dropped | `API_VERSION` 2; `/capture` returns another format | major: 1.4.2 → 2.0.0 |
| A new feature; everything that worked still works | microphone sound; a new pipeline or endpoint | minor: 1.4.2 → 1.5.0 |
| A fix with nothing new to learn | a reconnect that didn't happen | patch: 1.4.2 → 1.4.3 |

The version is written in two places, which the tests check agree:

- `__version__` in `campi_version.py`: shown on Settings → Server and in `GET /server`;
- `version:` in `CITATION.cff`: the "Cite this repository" citation (with `date-released:`).

The plugin API has its own number, `API_VERSION` in `campi_plugin.py`. Raise it only when plugins
written for the old one would break, and that is a major campi version too.

## Automatic tests

Every push to `main` and every pull request runs [`.github/workflows/tests.yml`](https://github.com/mohas95/campi_server/blob/main/.github/workflows/tests.yml):

- **Lint**: ruff for Python errors (undefined names, unused imports...), shellcheck on the install
  scripts, and a syntax check of each plugin's `panel.js`.
- **Tests**: the test suite in `tests/`, four times: Python 3.10 (the oldest campi supports) and
  3.13, on 64-bit ARM (the processor family of a Raspberry Pi 4 / 5) and on x86. The tests use a
  fake webcam (`tests/fake_camera.py`), so they cover the web pages, the API with and without a
  camera, configuring a camera, frames, captures, the plugins and the timelapse plugin saving
  files, without any hardware. They don't cover OAK cameras.
- **Installer**: `sudo bash scripts/install.sh --with-streaming` on a fresh Ubuntu 24.04 machine,
  ARM and x86, as on a Pi. Then the campi and MediaMTX services must be running, campi must
  answer with the right version and all its plugins loaded, the tests must pass in its `venv/`,
  running the installer again (an update) must work, and `--uninstall` must remove the service.

The results appear as a ✓ or ✗ next to each commit and pull request, and in the **Actions** tab.
A red ✗ means: don't pull that commit onto a Pi. Open the run to see which check failed. **Run
workflow** in the Actions tab runs it on any branch by hand.

To run the tests on your computer (no camera needed):

```bash
venv/bin/pip install pytest
venv/bin/python -m pytest tests
```

When the supported Python range changes, change the `python` list in tests.yml and the Python
badge in the README together.

## Releasing a new version

1. Change the version in `campi_version.py`, and `version:` and `date-released:` in
   `CITATION.cff`.
2. Rename `## Unreleased` at the top of `CHANGES.md` to `## vX.Y.Z — YYYY-MM-DD`, and start it
   with a short summary in bold, as earlier versions do. It becomes the release notes, so write it
   for the people who run campi, including anything they must do when updating. Link files with
   full GitHub addresses (`https://github.com/mohas95/campi_server/blob/main/...`) or write them
   in backticks: relative links break on the release page and on the documentation site.
3. If the README mentions the version (the `--branch v1.0.3` example), update it.
4. Commit, tag and push:
   ```bash
   git commit -am "Release vX.Y.Z"
   git tag -a vX.Y.Z -m "vX.Y.Z"
   git push && git push --tags
   ```
5. Follow the **Release** run in the Actions tab. It checks the version, runs all the tests, then
   publishes the release under **Releases**, titled "campi X.Y.Z", with the CHANGES.md section
   and update instructions, and then this version's documentation.
6. Update one Pi to it and check Settings → Server shows the new version.

A tag with a suffix (`v1.1.0-rc1`) makes a **pre-release** of that version, for trying it on a Pi
first. It isn't shown as the latest release, and the documentation isn't published for it. The
version in `campi_version.py` stays `1.1.0`.

The release notes are read from `CHANGES.md` on `main` (or from the tag, if `main` has no section
for the version), so a typo fixed on `main` after tagging still reaches the release if it is
published later. Once published, edit the text on GitHub directly.

## When a release fails

The Release workflow stops, and publishes nothing, when:

- the tag doesn't match `campi_version.py` or `CITATION.cff` (tag `v1.0.4`, version `1.0.3`);
- a test fails (on any Python or processor, or the installer);
- `CHANGES.md` has no `## vX.Y.Z` section for the version.

The run in the Actions tab shows which. Fix the cause on `main`, then move the tag to the fixed
commit, which starts the release again:

```bash
git tag -fa vX.Y.Z -m "vX.Y.Z"
git push --force origin vX.Y.Z
```

Only move a tag that has no published release yet. Once a Pi may have been updated to a version,
release a new patch version instead.

If everything passes but publishing fails with a permission error, check **Settings → Actions →
General → Workflow permissions**: the release and docs jobs ask for `contents: write`. Then
re-run the failed job.

## Publishing an existing tag

A tag whose release was deleted, or that was pushed while the workflow was broken, can be
published by hand: **Actions → Release → Run workflow**, enter the tag and run. It checks and
tests the code at that tag, so the tag needs the `tests/` folder: this works for versions after
1.0.2. For a tag that already has a release, it changes nothing. (v1.0.0 to v1.0.2 were released
by hand, before the workflows.)

## How the workflows work

**tests.yml** has three jobs, which run side by side on GitHub's machines, each starting from
nothing:

- **lint** runs once;
- **test** runs four times (the "matrix": Python 3.10 / 3.13 × ARM / x86): install the Python
  version and `requirements.txt`, then run `pytest`;
- **install** runs twice (ARM / x86) with Ubuntu's own Python, as a Pi would: it runs the
  installer and checks the result, as described above. It prints the service's log at the end,
  which helps when something fails.

**release.yml** runs when a `v*` tag is pushed (or by hand) and has four jobs in a row:

1. **check**: the tag must look like `v1.2.3` and match `campi_version.py` and `CITATION.cff`;
2. **tests**: runs tests.yml on the tagged code (all of it);
3. **release**: takes the version's section of `CHANGES.md`, adds the update commands, and
   creates the GitHub release with GitHub's own token. Nothing is attached: campi is installed
   from the repository, and GitHub adds the source archives itself;
4. **docs**: publishes this version's documentation (see below). Skipped for pre-releases.

None of them needs secrets. The ARM machines (`ubuntu-24.04-arm`) are free for public
repositories; for a private one, GitHub charges for them or they need a paid plan. Remove the
`arm64` lines from tests.yml if they aren't available.

## Documentation site

The documentation at <https://mohas95.github.io/campi_server/> is built from `docs/` and
`mkdocs.yml` on `main`, with [Material for MkDocs](https://squidfunk.github.io/mkdocs-material/),
and versioned with [mike](https://github.com/jimporter/mike). Nobody edits the `gh-pages`
branch: the workflows write it, one folder per version.

| Version in the site's menu | What it is | Updated by |
|---|---|---|
| `1.0`, `1.1`, … | the docs as they were at that release (patch releases update their `X.Y`) | release.yml, **docs** job |
| `latest` | an alias for the newest release; the site's address opens it | release.yml, **docs** job |
| `dev (unreleased)` | `main` as it is now, including changes not released yet | docs.yml, every push to `main` |

**docs.yml** runs on every pull request and every push to `main`. It installs campi and
`docs/requirements.txt`, checks that the generated plugin pages are up to date
(`scripts/gen_plugin_docs.py --check`) and builds the site with `mkdocs build --strict`, so a
broken link or a missing image fails the check. On `main` it then publishes `dev`. Run it by hand
(**Actions → Docs → Run workflow**) with a version, such as `1.0`, to publish the docs of an
existing tag, or after fixing a release's docs.

### Turning the site on (once)

1. Push `main` with the docs, and let docs.yml run once: it creates the `gh-pages` branch.
2. In the repository, **Settings → Pages**: Source **Deploy from a branch**, branch
   **gh-pages**, folder **/ (root)**. Save. The site appears a minute later.
3. Release a version (v1.0.3 was the first): release.yml publishes its docs as `1.0` and points
   `latest` to it, which the site's address opens. Until then, the address shows nothing: open
   `…/campi_server/dev/`. To publish the docs of a tag made before the docs site existed, use
   **Actions → Docs → Run workflow** with ref `main`, the version (e.g. `1.0`) and latest ticked.
4. Optionally, add the site's address to the repository's **About** box (the ⚙ next to it,
   "Use your GitHub Pages website").

### Previewing and checking locally

```bash
venv/bin/pip install -r docs/requirements.txt
venv/bin/python scripts/gen_plugin_docs.py           # rewrite the plugin pages
NO_MKDOCS_2_WARNING=1 venv/bin/mkdocs serve          # http://127.0.0.1:8000
NO_MKDOCS_2_WARNING=1 venv/bin/mkdocs build --strict # what the check runs
```

Writing the pages:

- The guides (`docs/*.md`) are written to read well on GitHub too. Files outside `docs/`
  (`CHANGES.md`, `CONTRIBUTING.md`, `SECURITY.md`, `PLUGIN-EXCEPTION.md`, this file) are
  included into the site with `--8<--`, so they are written once. Their links must work in both
  places: link to files outside `docs/` with a full GitHub address.
- The plugin pages under `docs/plugins/` (except `index.md`) are generated from each plugin's
  `PluginDefinition` and settings by `scripts/gen_plugin_docs.py`: change the plugin, not the page,
  and run the script. A pull request fails if they are out of date.
- Screenshots are in `docs/assets/screenshots/`, taken at 1280 × 820 with the fake webcam from
  `tests/fake_camera.py`. Photos go in `docs/assets/photos/`; each `!!! photo` box names the file it
  is waiting for. When you add the photo, replace the box with `![…](assets/photos/name.jpg)`
  (with `../` in front from a page in a subfolder).
- `NO_MKDOCS_2_WARNING=1` hides a notice Material prints about MkDocs 2.

If the repository moves (for example to an organisation), change `site_url`, `repo_url` and
`repo_name` in `mkdocs.yml`, and the addresses in this file and the README.

### Keeping the site maintainable

Material for MkDocs is in maintenance mode (fixes until May 2027). Its authors' successor,
[Zensical](https://zensical.org/), reads the same `mkdocs.yml` and has a version of mike. So the
site uses only Material's own features and the `pymdownx` extensions: no extra MkDocs plugins and
no hooks. When moving to Zensical, change `docs/requirements.txt` and the build commands in
docs.yml; the pages should not need to change.
