# Build, test and release

For local setup, see [the README](../README.md). Use the [validation checklist](validation.md)
for each build and [native desktop notes](native-desktop.md) for the Qt implementation.

## Run the tests

```sh
python -m pip install ".[dev]"
python -m pyflakes ticker
python -m ticker.db.schema_snapshot --check
python -m pytest -q
python -m ticker.app.main --smoke-test smoke.json
```

Run from a Git checkout. The suite uses synthetic measurements, real loopback
requests, SQLite files in temporary directories and an MCP subprocess. The
packaged smoke test renders all six screens offscreen. CI builds on Windows,
macOS and Linux. See [the device lab](device-lab.md) for standalone replays.

## How it works

```
ticker/app/       shared runtime, native Qt Widgets, optional browser UI
ticker/api/       the HTTP server: /api, /mcp, the page's routes
ticker/mcp/       MCP: protocol, read-only tools, stdio transport
ticker/ingest/    scheduler, normalizer, importer, derived metrics
ticker/sources/   connectors: BLE, Oura, Fitbit, Apple Health
ticker/db/        schema, migrations, the writer, queries, rollups
```

Connectors yield observations. A single writer thread commits batches to SQLite
in WAL mode. Each active transport has its own queue, session logger, and RR
history. The live coordinator starts and stops them together and groups their
recordings through the writer. Cloud accounts run as separate tasks in one
event loop. The desktop and MCP use read-only connections for reports.

## Building a standalone app

```
python build.py
```

Produces `dist/Ticker` — a folder containing `Ticker.exe` (Windows),
`Ticker.app` (macOS), or a `Ticker` binary (Linux), with the Python runtime
beside it. Opening it starts Ticker's native desktop window; being a windowed
build it has no console, so it logs to `ticker.log` beside the database, and
agents reach it over HTTP (`claude mcp add --transport http ticker
http://127.0.0.1:8477/mcp`) rather than through `ticker mcp`.

A folder rather than a single file on purpose: PyInstaller's one-file
bootloader unpacks itself to a temp directory and runs from there, which
antivirus heuristics treat as dropper behaviour. On Windows, `python build.py
--installer` also builds a per-user installer (needs
[Inno Setup](https://jrsoftware.org/isdl.php)); uninstalling leaves your
database alone. On Linux, `--appimage-only --version 1.2.3` wraps the folder
in an AppImage (needs `appimagetool`); on macOS, `--dmg-only` wraps the
signed bundle in a disk image.

Every release publishes uniquely named archives/installers, a platform
checksum file and a build manifest containing its version, commit, sizes and
signing status. The workflow signs Windows and macOS when credentials are
configured, and can enforce signing with `SIGN_RELEASES=true`. It creates a
draft only after all three platform builds pass, verifies uploaded sizes, and
then publishes.

## Releasing

Push a tag like `v1.0.0` and the release workflow builds all three platforms
and attaches the binaries to a GitHub Release. It can also be triggered by
hand from the Actions tab, but the tag has to exist already — the build
checks out the tag itself, so a manual run can't ship untagged code under a
version number.

On Windows it also builds an installer, publishes checksums, and attaches
ready-to-submit winget manifests — filled in with the release's version, URL
and installer hash, so publishing to winget is a copy of those three files
into a `winget-pkgs` fork with nothing to edit by hand.

On macOS it signs the app with the hardened runtime, notarizes it, staples
the ticket, and does the same again for the `.dmg` it wraps it in — two
submissions, because stapling the disk image doesn't staple the app inside
it and both get downloaded. Order matters more than usual here: every way of
getting it wrong produces a green build and an app that won't open, so
`tests/test_macos_packaging.py` asserts the sequence.

Code signing is wired into the workflow on both platforms but inactive:
Windows signing is skipped unless the Azure credentials are configured, and
macOS signing and notarization unless a Developer ID certificate is, so
releases build unsigned rather than failing. [The packaging guide](../packaging/README.md) covers
what turning either on involves.
