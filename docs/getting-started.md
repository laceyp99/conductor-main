# Getting Started

## Installation

Python 3.11 or newer is required.

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run these commands from the `conductor-main` project directory:

```powershell
uv sync --locked
uv run --locked conductor-main
```

`uv sync` creates the project `.venv` and installs the locked `conductor-core` dependency automatically.

The app opens at [http://127.0.0.1:7860/](http://127.0.0.1:7860/).

## Provider Setup

API keys can be entered in the app's **API Keys** accordion. Values entered there are passed to Core for the current generation and are not written into generation metadata.

Core also recognizes these environment variables:

```powershell
$env:OPENAI_API_KEY = "..."
$env:GEMINI_API_KEY = "..."
$env:ANTHROPIC_API_KEY = "..."
$env:OPENROUTER_API_KEY = "..."
$env:OLLAMA_API_HOST_ADDRESS = "http://localhost:11434"
```

`Ollama` appears as a provider only when its configured server is reachable and reports installed models. Cloud provider usage may incur charges.

## Network Access

By default the app binds to `127.0.0.1`, so only this machine can reach it. Binding to any other address requires `--allow-network`, and the address decides whether a login is required:

| `--host` | Who can reach it | Login |
|---|---|---|
| `127.0.0.1`, `::1`, `localhost` | This machine only | Never |
| Tailscale IPv4 address (`100.64.0.0/10`) | Devices on your tailnet | Only if `CONDUCTOR_MAIN_PASSWORD` is set |
| Tailscale IPv6 address, private LAN address, `0.0.0.0`, `::`, public address, or any other hostname | Anyone on those networks | Required; the app refuses to start without `CONDUCTOR_MAIN_PASSWORD` |

Only Tailscale's IPv4 range is trusted. A Tailscale IPv6 address (`fd7a:115c:a1e0::/48`) is treated like any other network address.

To run on your tailnet without a login, bind to this machine's Tailscale IPv4 address (`100.x.y.z`):

```powershell
uv run --locked conductor-main --host "<tailscale-ip>" --port 7861 --allow-network
```

To require a login, set the password before launching. The username is `conductor`:

```powershell
$env:CONDUCTOR_MAIN_PASSWORD = "choose-a-password"
uv run --locked conductor-main --host 0.0.0.0 --port 7861 --allow-network
```

At startup the app prints which mode it is in.

Anyone who can open the app, with or without a login, can:

- Generate loops using the API keys set in this machine's environment, which may incur provider charges.
- Download any file under the generations folder, including each generation's `messages.json` (the prompts and provider responses) and `metadata.json`.
- Delete generations from history.

Keep these limits in mind:

- **The app serves plain HTTP.** The password and all traffic travel unencrypted, so use a login only on networks you trust, or put the app behind Tailscale or an HTTPS reverse proxy.
- **The `100.64.0.0/10` range is also used for carrier-grade NAT** by some ISPs and mobile hotspots. The app treats it as a Tailscale IPv4 tailnet; if this machine gets such an address from an ISP instead, set `CONDUCTOR_MAIN_PASSWORD` or use firewall rules.
- **Gradio's `/monitoring/summary` endpoint is always reachable**, even behind the login. It shows callback names, request counts, and timings, but no prompts, files, or keys.

Public share links are always off and Gradio analytics are disabled. Gradio's traffic dashboard is off by default; pass `--monitoring` to enable it, and the app prints the dashboard's private URL at startup.

Generation files are served directly from the generations folder. Deleting a generation makes its links stop working, and each audio re-render gets a new link. On Windows, a replaced audio file can stay reachable until the next re-render if another program still has it open.
