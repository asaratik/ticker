# Ticker

Ticker collects heart rate, HRV, sleep, steps and workouts in one SQLite file on your computer.
Compare your devices, choose which readings to trust, and keep every original recording.
Runs on Windows, macOS 13+ and Linux. No Ticker account required.

## Try a workout without a device

From a terminal with Git and Python 3.12 or newer, run the following commands.

```sh
git clone https://github.com/asaratik/ticker.git
cd ticker
python -m venv .venv
```

Activate the environment with `source .venv/bin/activate` on macOS or Linux,
or `.\.venv\Scripts\Activate.ps1` in Windows PowerShell. Then run

```sh
python -m pip install .
ticker --demo
```

1. Open **Overview → Trends**. The watch fills a ten-second gap in the strap recording.
2. Switch to **Compare** to see both traces or **Data quality** to check the gap and delay.
3. In **Live recording**, choose **Virtual strap + watch**, record a few seconds and stop.
   **History** shows two new recordings linked to one activity.

The demo runs offline. Closing it clears the sample database. Files you export stay on disk.

## Use your own data

Run `ticker` to open your regular database.

- **Connections** imports Garmin FIT and Apple Health exports or syncs Garmin Connect, Oura and Fitbit.
- **Live recording** accepts a Bluetooth heart-rate sensor, a watch over HTTP, or both together.
- **Overview** lets you save device priorities for heart rate and steps. **Daily insights** compares your latest completed day with your recent history.
- **History** lets you review overlapping workouts, undo a link, preview a FIT route and export heart rate.

Your database and backups contain unencrypted health data. Cloud sync contacts the providers
you connect. If you use a remote AI model, it receives the data included in the conversation.

## Guides

- [Connect devices, import data and make backups](docs/desktop-guide.md)
- [Run the simulator and understand device selection](docs/device-lab.md)
- [Validate a build with simulated and real devices](docs/validation.md)
- [Use a local model or an MCP client](docs/using-agents.md)
- [Configure the server, API and Grafana](docs/server-and-settings.md)
- [Build, test and release Ticker](docs/build-and-release.md)
