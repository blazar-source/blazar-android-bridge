# BLAZAR Android Bridge

**Self-hosted Android control through Model Context Protocol (MCP).**

[Русский README](README.ru.md) · [Installation (EN)](docs/INSTALL.en.md) · [Установка (RU)](docs/INSTALL.ru.md)

BLAZAR Android Bridge is an independent Android Native agent and HTTPS MCP server for managing devices you own and explicitly authorize. It does not require the desktop BLAZAR MCP Bridge, a Windows computer, USB debugging, root, or Shizuku for ordinary operation.

## What it does

- Device enrollment with a short-lived, one-time pairing code and an Android Keystore signing key.
- Owner-authenticated device management: list devices, authorize a new alias, pause and resume new gateway requests.
- Device status, screen and UI inspection, interaction, app launch and authorized file operations.
- Optional Termux commands, resumable Agent ↔ Termux transfers, durable registered workloads and a local service supervisor.
- Optional, typed Shizuku administration; no root fallback.
- Owner-confirmed APK install/update and uninstall flows for permitted applications.
- Foreground connection, opt-in restart recovery, signed result acknowledgements and bounded delivery diagnostics.

Screen and file permissions are controlled by Android and the owner. Never use this software on a device you do not own or have explicit permission to manage. Pausing access does not cancel already accepted work or revoke the device key.

## Architecture

```text
MCP client ── HTTPS / OAuth ── Android Native gateway
                                  │
                           local Unix IPC
                                  │
                         signed command service
                                  │ HTTPS
                         Android Agent(s)
                         optional Termux / Shizuku
```

The pairing, command and MCP services run on a Linux server, behind HTTPS. Internal ports stay on loopback. The owner supplies their own public DNS name, TLS reverse proxy, password and APK signing key.

This standalone edition deliberately excludes the desktop-integrated peer_transfer routes. It does include Android filesystem operations and local Agent–Termux transfers. It never uses the author's infrastructure as a default server.

## Get started

1. Follow [the English installation guide](docs/INSTALL.en.md) or [русскую инструкцию](docs/INSTALL.ru.md) to deploy the server on a clean Linux VPS.
2. Build the Android APK for the same HTTPS origin. Install it normally on your Android 13+ device.
3. Open the owner page at `https://YOUR-DOMAIN/owner/devices`, authenticate, select a new device alias, and enter the generated code in the Agent.
4. Start the foreground Agent, explicitly enable remote commands, then connect a compatible remote MCP client to `https://YOUR-DOMAIN/mcp` using owner OAuth.

## Release status

**1.0.0 standalone source preview.** Based on the accepted internal 1.0 Agent. The public adaptation makes the server origin configurable at build/deployment time and removes desktop integration. Source regression tests and a separately signed fixture build are checked. The public clean-host installation and first enrollment on a third physical device have not yet been accepted end-to-end. Treat this as a source preview for technically experienced self-hosters, not a hosted service or universal ready-to-install APK.

The published repository contains source and configuration templates, not a private deployment history, production credentials, private signing keys, device databases or the internal APK.

## Licensing

This project is distributed under the **[BLAZAR Personal Use License 1.0](LICENSE)** (source-available, not open source).

Personal, non-commercial use, private learning and modifications for your own needs are free. Commercial, business, organizational or paid professional use requires the author's prior written permission. General redistribution and sublicensing are not granted, except as independently permitted by law or GitHub's applicable terms. See the [full license](LICENSE) and [NOTICE](NOTICE.md). For commercial licensing, contact the owner through [a GitHub issue](https://github.com/blazar-source/blazar-android-bridge/issues/new?title=Commercial%20licensing%20request); keep confidential details private.

## Support the project

If you find BLAZAR useful, you can support its development through [Boosty](https://boosty.to/blazarart/donate). Donations are voluntary and do not grant commercial licensing rights.

[![Boosty donation QR code](docs/assets/boosty-donate-qr.png)](https://boosty.to/blazarart/donate)

## Documentation

- [Installation and usage — English](docs/INSTALL.en.md)
- [Установка и использование — русский](docs/INSTALL.ru.md)
- [Release notes / История выпуска](RELEASE_NOTES.md)
