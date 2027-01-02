# Server and settings

[Desktop guide](desktop-guide.md) · [AI clients](using-agents.md) · [Device lab](device-lab.md)

## Running Ticker on a server

On the box that's always on:

```
ticker --headless --host 0.0.0.0 --allow-remote --token "$(openssl rand -hex 16)"
```

Then open `http://homelab:8477/?token=<token>` from anywhere on your network
— the page keeps the token for that tab and takes it out of the address bar
— and point agents at `http://homelab:8477/mcp` with the token as a Bearer
header. Binding anywhere but loopback needs both `--allow-remote` and a
token, and Ticker refuses to start without them rather than warning.

That plain-HTTP setup is suitable only for a trusted private LAN. A token
authenticates requests but does not encrypt health data or the token itself.
Across an untrusted network, put Ticker behind TLS (a reverse proxy, say) or
reach it through a VPN.

### A strap near a laptop, data on the server

Bluetooth is physically local; the database doesn't have to be. On the
machine near the strap:

```
ticker agent --server http://homelab:8477 --token <the same token>
```

The agent has no database and no page — it scans, connects, and posts. When
the server is unreachable it spools to a local SQLite file and drains when
the server comes back: server rebooting, Wi-Fi gone, laptop lid closed
mid-run, the strap keeps recording and the rows arrive later, in order.
Everything is spooled *before* the network is tried and deleted only once
the server acknowledges it, so a crash mid-post costs nothing and a replay
is harmless — observations upsert on their natural key and sessions carry a
stable id.

```
ticker agent --status      # what's spooled, and whether the server answers
ticker agent --drain       # push what's waiting and exit
```

The spool has a row cap (`TICKER_SPOOL_MAX_ROWS`, two million by default,
about three weeks of 1 Hz heart rate with RR intervals); past it the oldest
rows go first.

### The read API

The programmatic way into the data, served by the same process:

```
GET  /api/metrics                                  the registry
GET  /api/observations?metric=&from=&to=&bucket=   series, bucketed server-side
GET  /api/sessions?from=&to=                       session list
GET  /api/sources                                  configuration and sync health
POST /api/ingest                                   agent push
POST /api/sync/{source_id}                         sync a cloud account now
POST /mcp                                          MCP for agents (read-only)
POST /mcp?profile=compact                          the same, sized for small models
GET  /                                             the page (its data is under /ui)
GET  /health                                       liveness, no token needed
```

```
curl 'http://127.0.0.1:8477/api/observations?metric=heart_rate_bpm&from=-6h&bucket=5m'
```

`from` and `to` take an ISO timestamp, an epoch, or a relative `-6h`.
`bucket` takes `30s`, `5m`, `1h` — or `1d`, which reads `rollups_daily`
rather than recomputing. Bucketing happens in SQLite, because a week of
1 Hz heart rate is 600,000 rows and no chart wants them over the wire.
Buckets align to the epoch, so panning a chart doesn't reshuffle them.
`/api/sources` is cheap enough to poll; `?counts=1` adds row counts, which
cost a scan per source.

The token can arrive as an `X-Ticker-Token` header, `Authorization: Bearer`,
or a `?token=` parameter. Because the page can store credentials and stop
the app, every route but `/health` also refuses what a hostile web page
would send: on a loopback server the `Host` header must name loopback, which
defeats DNS rebinding, a foreign `Origin` is refused, and the page's actions
accept only JSON bodies, which a cross-site form can't send. Agents, curl and
Grafana send none of that and aren't affected.

## Configuration

Choices made on the page (the live source and the Ask box's model) are kept
in `settings.json` beside the database. Environment variables configure the
rest, and an environment variable that is set always wins over the page.

| Variable | Default | What it does |
|---|---|---|
| `HRM_DB_PATH` | see below | Where the database lives |
| `HRM_SOURCE` | unset | Pins the live source (`ble`, `http`, `both` or `off`). Leave unset to choose in the app |
| `HRM_GRAPH_WINDOW_SEC` | `300` | How much history the live chart shows |
| `TICKER_TZ` | OS timezone | IANA zone for local calendar days and the times agents see; stored timestamps stay UTC |
| `TICKER_RAW_RETENTION_DAYS` | `90` | Days to keep compressed vendor API responses; `0` keeps them indefinitely |
| `TICKER_BUSY_TIMEOUT_MS` | `5000` | How long a database writer waits for another connection's lock |
| `TICKER_FITBIT_CLIENT_ID` | unset | Your Fitbit application's client id |
| `TICKER_FITBIT_TZ` | OS timezone | The zone your Fitbit account reports in |
| `TICKER_OURA_REDIRECT_PORT` | `8478` | Fixed loopback port registered as the Oura OAuth redirect |

The app's server:

| Variable | Default | What it does |
|---|---|---|
| `TICKER_API_HOST` | `127.0.0.1` | Interface to listen on (`--host`). Anything but loopback also needs the flag below *and* a token |
| `TICKER_API_PORT` | `8477` | Port for the page, the API and MCP (`--port`) |
| `TICKER_API_TOKEN` | unset | Shared secret (`--token`). Optional on loopback, required off it |
| `TICKER_API_ALLOW_REMOTE` | `0` | Permit listening off loopback (`--allow-remote`) |
| `TICKER_API_ALLOWED_HOSTS` | unset | Extra host names a token-less loopback server answers to, comma-separated — `host.docker.internal` for Open WebUI in Docker |
| `TICKER_API_MAX_BATCH` | `5000` | Most observations one `/api/ingest` call may carry |

The Ask box:

| Variable | Default | What it does |
|---|---|---|
| `TICKER_LLM_URL` | chosen on the page | The model server, `http://127.0.0.1:11434` until chosen; a URL ending in `/v1` is spoken to as OpenAI-compatible. Setting it pins it |
| `TICKER_LLM_MODEL` | chosen on the page | The model. Setting it pins it |
| `TICKER_LLM_CONTEXT` | `8192` | Context window asked of Ollama per request |
| `TICKER_LLM_TIMEOUT_SEC` | `300` | How long one model reply may take |

Bluetooth strap:

| Variable | Default | What it does |
|---|---|---|
| `HRM_DEVICE_ADDRESS` | auto-discover | Pin a specific device by BLE address, skip scanning. Pinned means pinned: if it isn't there, Ticker says so rather than connecting to some other strap in range |
| `HRM_SCAN_TIMEOUT_SEC` | `10` | How long each scan attempt runs |
| `HRM_RECONNECT_DELAY_SEC` | `5` | Delay before retrying a dropped connection |

Watch over Wi-Fi:

| Variable | Default | What it does |
|---|---|---|
| `HRM_HTTP_HOST` | `0.0.0.0` | Interface to listen on. The default is what a watch on the LAN needs; `127.0.0.1` only ever hears from this machine |
| `HRM_HTTP_PORT` | `8476` | Port to listen on |
| `HRM_HTTP_TOKEN` | unset | Shared secret the watch must send. When listening on the LAN, Ticker generates a pairing token if this is unset and shows it in the live-source status |
| `HRM_HTTP_TIMEOUT_SEC` | `15` | Silence before the watch stops counting as connected |

`ticker agent`:

| Variable | Default | What it does |
|---|---|---|
| `TICKER_SERVER_URL` | `http://127.0.0.1:8477` | Where the agent posts |
| `TICKER_SPOOL_PATH` | beside the database | The agent's local spool file |
| `TICKER_AGENT_BATCH` | `500` | Observations per uplink POST |
| `TICKER_AGENT_TIMEOUT_SEC` | `10` | How long a post may take before it counts as unreachable |
| `TICKER_SPOOL_MAX_ROWS` | `2000000` | Spool cap; past it the oldest rows go first. `0` means no limit |

Advanced ingest tuning: `TICKER_COALESCE_ROWS` (`200`) and
`TICKER_COALESCE_MS` (`2000`) bound how long live rows wait before a commit;
`TICKER_NORMALIZE_BATCH` (`1000`) is how many observations are handed to the
writer at once.

Default database location:

| OS | Path |
|---|---|
| Windows | `%LOCALAPPDATA%\Ticker\hrm_data.sqlite3` |
| macOS | `~/Library/Application Support/Ticker/hrm_data.sqlite3` |
| Linux | `$XDG_DATA_HOME/Ticker/hrm_data.sqlite3` (or `~/.local/share/...`) |

## Data and privacy

Ticker is single-user and local-first: it does not host your database or
send observations to a Ticker-operated service. Cloud connectors contact the
vendor you configure, and `ticker agent` sends data only to the server you
give it. The page is served on 127.0.0.1 unless you choose otherwise.

An AI agent is the one exception worth spelling out. The MCP tools run on
your machine and only read, but whatever a tool returns becomes part of the
agent's conversation, and so goes to the model provider behind that agent —
Anthropic for Claude, OpenAI for Codex — under that provider's terms. The
tools return summaries and bounded series rather than whole tables, but
treat an agent session over your health data the way you would pasting the
same numbers into a chat. To keep model requests on this machine, choose a local model server in Ask.

The database contains health observations and compressed vendor responses;
it is not encrypted at rest, so protect it and its backups like any other
sensitive file. Vendor tokens live in the OS keyring, never in the database
or the environment, and raw responses are removed after 90 days by default.

Ticker is data plumbing, not a medical device: it does not diagnose,
interpret clinical thresholds, or make medical claims.

## Looking at the data yourself

Everything lands in one `observations` table, so a query doesn't care which
device produced a row — only which metric it is:

```python
import sqlite3, pandas as pd
import config
conn = sqlite3.connect(str(config.DB_PATH))

sessions = pd.read_sql_query("SELECT * FROM sessions", conn)
hr = pd.read_sql_query("""
    SELECT o.ts, o.value AS bpm, o.session_id
    FROM observations o JOIN metrics m ON m.id = o.metric_id
    WHERE m.name = 'heart_rate_bpm'
    ORDER BY o.ts
""", conn)
```

`SELECT name FROM metrics` lists what's available. Timestamps are ISO 8601
UTC at millisecond resolution, stored as text, so they sort correctly as
strings. `ticker/db/queries.py` has helpers for the common reads.

## Dashboards

[The Grafana directory](../grafana/) has a provisioned Grafana setup — datasource, two dashboards, and
a compose file — so there's nothing to click through to get a working view:

```
cd grafana
TICKER_DB_DIR="$HOME/.local/share/Ticker" docker compose up
```

PowerShell:

```powershell
cd grafana
$env:TICKER_DB_DIR = "$env:LOCALAPPDATA\Ticker"; docker compose up
```

Then <http://localhost:3000> — anonymous Viewer access, bound to loopback so
it is reachable only from this computer. Point `TICKER_DB_DIR` at
the directory holding `hrm_data.sqlite3`. It's the directory, not the file:
SQLite in WAL mode needs its `-wal` and `-shm` siblings, which is also why
that mount isn't read-only.

**Ticker — Overview** reads `rollups_daily` and shows daily heart rate with
a min/max band, HRV, and how much data each day holds; its **Resolution**
variable switches the same panel to raw `observations`. **Ticker — Session
detail** reads raw `observations` over whatever window is selected.
Dashboards are JSON files in the repo; edit a panel in Grafana and save the
change back to the file, or the next provisioning reload overwrites it.

Rollups are maintained while Ticker runs. Data that predates that —
anything migrated from v1 — needs one pass:

```
ticker backfill --hrv     # derive HRV from stored RR intervals
ticker rollup --all       # then build the daily rollups
```

Both are idempotent.
