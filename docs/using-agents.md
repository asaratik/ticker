# Ask questions about your data

A client can send answers from Ticker to its model provider. Use a local server
to keep model requests on this computer. See [data and privacy](server-and-settings.md#data-and-privacy).

## Asking an agent

```
claude mcp add ticker -- ticker mcp
```

Then ask Claude about your sleep. The native app's Settings offers its HTTP
MCP endpoint; the optional browser UI also has client configuration examples:

**Claude Code**, in every project rather than just this one:
`claude mcp add --scope user ticker -- ticker mcp`

**Codex**, in `~/.codex/config.toml`:

```toml
[mcp_servers.ticker]
command = "ticker"
args = ["mcp"]
```

**Claude Desktop**, in `claude_desktop_config.json`:

```json
{ "mcpServers": { "ticker": { "command": "ticker", "args": ["mcp"] } } }
```

If a client can't find the command — desktop apps often don't inherit your
shell's `PATH` — give it the full path from `which ticker` (`where` on
Windows).

**Over HTTP.** The running app also serves MCP at `/mcp`. That's how an agent
reaches the packaged app, which has no console for `ticker mcp`, and how it
reaches a Ticker on another machine:

```
claude mcp add --transport http ticker http://127.0.0.1:8477/mcp
claude mcp add --transport http ticker http://homelab:8477/mcp \
  --header "Authorization: Bearer <token>"
```

`ticker mcp` bridges into the running app, so an agent sees exactly what the
app does. When nothing is running it answers from the database directly,
read-only, so an agent still works before Ticker has ever been started.
`--server http://homelab:8477` points it at a Ticker elsewhere.

### What the agent gets

| Tool | What it answers |
|---|---|
| `get_overview` | What's connected, which metrics exist, what dates they cover and how fresh they are — the agent's starting point |
| `get_daily_summary` | Day, week or month values of up to eight metrics, with typical, lowest, highest and latest |
| `get_sleep` | Night by night: bedtime, wake, time asleep, efficiency, stages, heart rate and HRV while asleep |
| `list_sessions`, `get_session` | Workouts, recordings and sleeps, and what happened during each |
| `get_timeseries` | Readings through a window — a workout, a night — bucketed to fit |
| `query_sql` | Anything else, as read-only SQL |

The tools are shaped for a model reading them rather than a chart: times
come back in your local zone, every value carries its unit, series are
bucketed to a point budget instead of dumping 600,000 rows into the agent's
context, and anything that would mislead is said outright — a saved device rule can resolve overlapping step counts, and
an account that stopped syncing is flagged. Sleep is rebuilt night by night
from stage data, which is what lets Apple Health (stages, no sessions) and
Oura (sessions and stages) answer the same way.

**Agents can't change your data.** The MCP tools open the database
read-only, SQLite refuses writes on that connection, and an authorizer
allows nothing but reads — no `DELETE`, no `ATTACH`, no state-changing
`PRAGMA`, whatever SQL the agent sends. Every call has a time limit, so a
runaway query fails rather than hangs. Connecting accounts stays out of the
agent's reach on purpose: that happens in Connections, and credentials go to the
OS keyring, never into anything a tool returns.

### Device choices

For a saved device order, call `get_timeseries` with `view="preferred"`.
`get_daily_summary` applies saved selections by default. Set `view="sources"`
to bypass them. Choose `context="workout"` for the saved workout rule.
Use [the device lab](device-lab.md#query-contract) to interpret gaps and fallback counts.

## Asking a local model

The **Ask** screen answers questions with a
model you run yourself, so neither the question nor your data leaves the
machine. Ticker runs the model's tool calls itself, read-only, and lists
each one under the answer.

1. Install [Ollama](https://ollama.com) and pull a model that can call
   tools: `ollama pull qwen3:14b`, or `llama3.1:8b` on a smaller machine.
2. Open **Ask** → **Model settings** and pick it. Ollama at
   `http://127.0.0.1:11434` is the default; for LM Studio, llama.cpp's
   server or vLLM, give their OpenAI-compatible URL, ending in `/v1`.

The same from a terminal:

```
ticker ask "How did I sleep this week?"
ticker ask --model llama3.1:8b "Compare my steps this week with last week"
```

The model needs tool calling — Qwen 3, Llama 3.1/3.3, Mistral and Gemma 4
all have it — and around 14B parameters is where answers get dependable.
Ticker shows it a **compact** tool set, six tools described in a sentence
each and no SQL tool, and asks Ollama for an 8k context window per request
(`TICKER_LLM_CONTEXT`), because Ollama's own default is too small for tool
use.

### Other local-model clients

Anything that runs an Ollama model and speaks MCP can use Ticker as well;
point it at the compact profile.

- **Open WebUI** has native MCP since v0.6.31. Add an MCP server, Streamable
  HTTP, at `http://host.docker.internal:8477/mcp?profile=compact`. Open
  WebUI usually runs in Docker and reaches this machine by that name, so on
  Docker Desktop start Ticker with
  `TICKER_API_ALLOWED_HOSTS=host.docker.internal`. On Linux, where a
  container can't reach 127.0.0.1 at all, run `ticker --host 0.0.0.0
  --allow-remote --token <token>` and give Open WebUI the token as a Bearer
  header.
- **Terminal clients** such as [MCPHost](https://github.com/mark3labs/mcphost)
  or [ollmcp](https://github.com/jonigl/mcp-client-for-ollama): configure
  `ticker mcp --compact` as a stdio server.
