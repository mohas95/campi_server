# Updating

campi is updated with git, from the folder you cloned it into. The installer then updates the
Python packages and the service, and restarts campi. Your camera, plugin settings, secrets and
data are kept: they live in the [configuration and data folders](../INSTALL.md#configuration-files),
which git doesn't touch.

## To the latest release (recommended)

Releases are tested versions, listed with their changes on the
[Releases page](https://github.com/mohas95/campi_server/releases) and in the
[Changelog](../project/changelog.md).

```bash
cd ~/campi_server
git fetch --tags
git checkout v1.2.0              # the release you want
sudo bash scripts/install.sh     # add --with-streaming if you use the publish plugin
```

Then check ⚙ Settings → Server: it shows the version now running.

**If you stream with the publish plugin**, add `--with-streaming`: it also updates ffmpeg and
MediaMTX and installs what new publishing features need (such as the overlay fonts), before campi
restarts.

## To the newest code on `main`

`main` has the latest fixes and features before they're released. Every change on it has passed
the [automatic tests](../developers/index.md#tests), but hasn't been tried on as many Pis as a release.

```bash
cd ~/campi_server
git checkout main
git pull
sudo bash scripts/install.sh     # add --with-streaming if you use the publish plugin
```

## Going back

Check out the previous version's tag and run the installer again, the same way:

```bash
git checkout v1.0.2 && sudo bash scripts/install.sh
```

A newer version may have added settings: an older one ignores them. Read the
[Changelog](../project/changelog.md) before skipping several versions, for anything to do by hand.

## Which version am I on?

- **⚙ Settings → Server** in the browser, or `curl http://<pi>:5000/server` (`"version"`).
- `git describe --tags` in the folder: `v1.0.3` on a release, or `v1.0.3-5-g1a2b3c4` when
  you're 5 commits past it on `main`.

campi uses [semantic versioning](https://semver.org): a **patch** version (1.0.1 → 1.0.2) only
fixes things, a **minor** version (1.0 → 1.1) adds features and keeps everything working, and a
**major** version (1.x → 2.0) can need changes to your setup, scripts or plugins. The changelog
says which.
