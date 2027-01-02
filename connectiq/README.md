# Ticker Bridge (Connect IQ watch app)

Ticker Bridge sends heart rate from a Garmin watch to Ticker over HTTP.
Choose **Watch / HTTP** or **Strap + watch** on the desktop. For a headless
service use `HRM_SOURCE=http` or `HRM_SOURCE=both`. Each push goes through
the phone or the watch network to the displayed endpoint. Use a trusted
private network because HTTP sends readings and the pairing token in plain text.

**Validation pending.** The manifest includes the Forerunner 970 (`fr970`).
Compilation, sideloading and network behavior on a real watch still need
the [watch checks](../docs/validation.md#watch-and-strap). Test whether
the watch can record its native activity at the same time as the bridge.
You can always record the strap on Ticker and import the watch FIT separately.

## Building and sideloading

1. Install the [Connect IQ SDK](https://developer.garmin.com/connect-iq/sdk/)
   and the **Monkey C** extension for VS Code.
2. Open this folder (`connectiq/TickerBridge`) in VS Code.
3. Add your watch: **Monkey C: Edit Products**. The `<iq:products>` list in
   `manifest.xml` is a starting guess — if your model isn't in it, the build
   won't produce anything that runs on it.
4. **Monkey C: Build for Device** → produces `TickerBridge.prg`.
5. Plug the watch in over USB and copy the `.prg` into `GARMIN/APPS/` on it.
6. Unplug. The app appears in the watch's app list.

To try it without a watch, **Monkey C: Run** starts the simulator; in the
simulator turn off *Settings → Use Device HTTPS Requirements* so plain HTTP
to your PC is allowed.

## Settings

Set in Garmin Connect Mobile: **Connect IQ Apps → Ticker Bridge → Settings**.

| Setting | What to put in it |
|---|---|
| Ticker URL | The URL Ticker prints on its status line, e.g. `http://192.168.1.10:8476/hr` |
| Shared token | Use the pairing token shown by Ticker or the value configured in `HRM_HTTP_TOKEN` |
| Seconds between sends | `2` is a good default; `1` matches a chest strap's rate and costs more battery |
| Name to report | Recorded against the session in Ticker's database |
| Recorder ID | Choose a distinct, stable ID for each watch, e.g. `watch1`. Leave blank for legacy IP-based recording. |

Two watches that use one phone can share its IP. Set a unique Recorder ID
on **each** watch to keep their sessions separate. This ID travels as
`device_id` with every reading. Use 1–64 ASCII letters, digits, dots, hyphens
or underscores. The ID is a label and anyone with the pairing token can
send it. Avoid personal details. Changing the ID starts a new recorder
history. Old readings retain their original recorder.

## What the watch screen shows

Current bpm in the middle, and above it the state of the last push:

| Shown | Means |
|---|---|
| `Connecting…` (yellow) | No response yet — nothing has been sent, or the first one is in flight |
| `Sent 47` (green) | 47 readings accepted |
| `Token rejected` (red) | Check the current pairing token in Ticker or `HRM_HTTP_TOKEN` |
| `Error -104` (red) | Connect IQ's own code: no phone or no network |
| `Error -403` (red) | The watch refused the URL, usually the HTTPS rule |
| `Error 404` (red) | Reached a server, wrong path — the URL must end in `/hr` |

## If it doesn't work

Check reachability first, from a browser on any machine on the same network
as the watch: `http://<pc-ip>:8476/health` should answer `{"ok": true}`. If
that fails, the watch was never going to get through either, and the problem
is on the PC (firewall, wrong IP) rather than in this app.

- **Nothing arrives, `Error -104`.** The watch has no route to the network:
  phone out of range, Bluetooth off, or the watch's Wi-Fi isn't connected.
- **Nothing arrives, `/health` works from a browser.** Almost certainly the
  Windows Firewall prompt on the first run of Ticker was dismissed. Allow
  Python on private networks, or add a rule for TCP 8476.
- **`Error -403`.** The watch is enforcing HTTPS. Confirm the URL is an IP
  address on your LAN (`192.168.x.x`, `10.x.x.x`) and not a hostname that
  resolves somewhere public.
- **Build fails on `Application.Properties`.** It needs API level 3.1+. On
  an older watch, use `getApp().getProperty("endpoint")` instead.
- **Build fails on the products list.** Your device id isn't in
  `manifest.xml` — add it with **Monkey C: Edit Products**.
