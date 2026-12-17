# Security

## Supported versions

Security fixes go into the latest release. Please update before reporting: `git pull && sudo bash scripts/install.sh`.

| Version | Supported |
|---|---|
| 1.0.x | ✅ |
| older (before 1.0.0) | ❌ |

## What campi protects today, and what it doesn't

campi is designed for a camera on **a network you trust**: your home, lab or a private Wi-Fi. It has **no login yet** (it's the first item on the [roadmap](https://github.com/mohas95/campi_server/blob/main/README.md#-roadmap)). Anyone who can reach the Pi's port 5000 can:

- watch every camera stream and download frames and captures;
- change the camera, the pipeline and every plugin's settings, and start or stop streaming;
- change the Pi's Wi-Fi, restart campi and **reboot the Pi**;
- **run the install scripts of installed plugins as root**, when campi's user has passwordless sudo.

MediaMTX (the media server for OBS, VLC and browsers, ports 8554, 8888 and 8889) has no password by default either, so anyone on the network can watch the published stream.

What campi does protect:

- **Stream keys and other plugin secrets** are stored with mode 600, kept out of git, never returned by the API and masked in status and logs.
- Plugins can't add endpoints that hide campi's own, and plugin names and routes are checked.
- Install scripts are only the ones shipped inside installed plugins; the web page can't run arbitrary commands.

## Keeping your Pi safe

- **Don't expose campi to the internet.** Don't port-forward 5000, 8554, 8888 or 8889 on your router.
- **For remote access, use a VPN** such as [Tailscale](https://tailscale.com) or WireGuard, and reach the Pi through it.
- **Turn off web installs** if you don't need them: add `Environment=CAMPI_WEB_INSTALL=0` to `/etc/systemd/system/campi.service`, then `sudo systemctl daemon-reload && sudo systemctl restart campi`.
- **Passwordless sudo** is only needed for Wi-Fi setup, restart / reboot and web installs. Without it, those buttons are disabled and everything else works ([details](https://github.com/mohas95/campi_server/blob/main/docs/INSTALL.md#passwordless-sudo)).
- **Install plugins you trust.** A plugin is Python code that runs inside campi, with campi's permissions.
- On a shared network, consider [MediaMTX's own authentication](https://mediamtx.org/docs/features/authentication) for the published stream.

## Reporting a vulnerability

Please **don't open a public issue** for a security problem.

Report it privately through GitHub: the repository's **Security** tab → **Report a vulnerability**. Include what an attacker could do, the steps to reproduce it, and the campi version.

I aim to reply within a week. Once a fix is released, the report is credited in the change log, unless you'd rather stay anonymous.
