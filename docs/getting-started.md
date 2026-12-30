# Getting started

## Installation

Install Git and [uv](https://docs.astral.sh/uv/getting-started/installation/).
The project requires Python 3.11 or later. uv can install the project's Python
version and creates a local `.venv` with the locked dependencies.

```powershell
git clone https://github.com/laceyp99/conductor-main.git
cd conductor-main
uv run --locked conductor-main
```

For later launches, run the last command from the repository root. Open the
URL printed in the terminal, usually <http://127.0.0.1:7860/>. Pass `--port 7861`
to choose a specific port.

## Provider setup

For cloud generation, expand **API Keys** and enter the key for your provider,
or set the corresponding environment variable before starting the app.
A key entered in the app takes precedence and stays out of generation metadata.
Cloud requests can incur charges.

| API key field | Environment variable |
| --- | --- |
| OpenAI | `OPENAI_API_KEY` |
| Gemini (Google) | `GEMINI_API_KEY` |
| Claude (Anthropic) | `ANTHROPIC_API_KEY` |
| OpenRouter | `OPENROUTER_API_KEY` |

### Ollama

Start Ollama with at least one installed model before launching Conductor Main.
For a server other than `http://localhost:11434`, set `OLLAMA_API_HOST_ADDRESS`
before launch. Select **Ollama** under **Provider** to [generate a loop](usage.md).

If Ollama is missing, check the server address and installed models, then restart
the app. Discovery allows three seconds per network operation. Cloud providers
remain available if discovery fails.

If model inspection fails, reasoning controls disappear and generation can
fail. Reselect the provider or model to retry. Changing reasoning alone reuses
the last inspection.

## Network access

The default host is `127.0.0.1`. Use `--host` to change it. The app ignores
`GRADIO_SERVER_NAME` and disables public share links and Gradio analytics.

| Bind address | Requires `--allow-network` | Login |
| --- | --- | --- |
| Loopback, including `localhost`, `127.0.0.1` and `::1` | No | Disabled even if a password is set |
| IPv4 in `100.64.0.0/10` | Yes | Enabled if `CONDUCTOR_MAIN_PASSWORD` is set |
| All other addresses and hostnames, including Tailscale IPv6, LAN addresses and `0.0.0.0` | Yes | Required or startup fails |

**Anyone with access can spend provider credits using the host's keys, change
the saved system prompt, download files under `generations/` (including prompts
and responses), and delete history.** The app serves plain HTTP. Use an
encrypted connection such as Tailscale or an HTTPS reverse proxy to protect
credentials and traffic.

The app checks only the IPv4 range. Some internet providers use the same
range as Tailscale for shared addressing. Verify the interface before allowing
passwordless access. For example, replace `100.101.102.103` with this machine's
Tailscale IPv4 address in both the command and `http://100.101.102.103:7861/`.

```powershell
uv run --locked conductor-main --host 100.101.102.103 --port 7861 --allow-network
```

To require a login on a network address, set `CONDUCTOR_MAIN_PASSWORD` before
launch. The username is `conductor`. This PowerShell example prompts for the
password and binds to a single interface. Substitute your machine's address.

```powershell
$env:CONDUCTOR_MAIN_PASSWORD = [System.Net.NetworkCredential]::new("", (Read-Host -Prompt "Password" -AsSecureString)).Password
uv run --locked conductor-main --host 192.168.1.23 --port 7861 --allow-network
```

Gradio exposes `/monitoring/summary` without login even when the dashboard
is off. It includes callback names, counts and timings. Pass `--monitoring`
to enable the dashboard and print its private URL at startup.
