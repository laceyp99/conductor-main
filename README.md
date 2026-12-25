# Conductor Main

`conductor-main` is the interactive Gradio client for `conductor-core`. It turns
the reusable engine into a browser-based workflow for generating, auditioning,
visualizing, editing, and revisiting four-bar MIDI loops.

![conductor-main - Screenshot](app/conductor-main-screenshot.png)

The app owns UI layout, callback adaptation, UI state, prompt editing, and its
Plotly piano roll. Core owns provider routing, generation, MIDI conversion,
audio helpers, and persisted artifacts. This separation allows another UI or
service to replace Conductor Main without rewriting the engine.

## Quick Start

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run:

```powershell
uv sync --locked
uv run --locked conductor-main
```

The app opens at [http://127.0.0.1:7860/](http://127.0.0.1:7860/).

Conductor Main installs Conductor Core v0.27.0 from the immutable commit below,
never from a sibling checkout or mutable branch:

```text
https://github.com/laceyp99/conductor-core.git
8c6ae0427f52c5accb4db1218e35d436efd78706
```

To bind to a specific network interface and port:

```powershell
uv run --locked conductor-main --host "<tailscale-ip>" --port 7861 --allow-network
```

Replace `<tailscale-ip>` with this machine's Tailscale IPv4 address
(`100.x.y.z`), then open `http://<tailscale-ip>:7861/` from a machine that can
reach that interface. Network binding requires `--allow-network`. Tailscale
IPv4 addresses need no login unless `CONDUCTOR_MAIN_PASSWORD` is set; any other
network address, including a Tailscale IPv6 address, requires it. See
[Network Access](docs/getting-started.md#network-access) for what a connected
user can do. `GRADIO_SERVER_NAME` is ignored; use `--host` to select the bind
address.

## Key Features

- Natural-language four-bar MIDI loop generation across multiple LLM providers (OpenAI, Anthropic, Google, OpenRouter, Ollama).
- Interactive Plotly piano roll visualization and MIDI download for DAW import.
- Built-in looping audio rendering and playback via FluidSynth and SoundFonts.
- Model-adaptive controls (temperature, reasoning toggles, reasoning effort, Ollama context size).
- Session history that loads generations on selection, with audio re-rendering.
- Customizable prompt overrides.

## Documentation

To browse the documentation locally with MkDocs:

```powershell
uv sync --locked --extra docs
uv run --locked --extra docs mkdocs serve
```

The documentation server opens at [http://127.0.0.1:8000/](http://127.0.0.1:8000/).

Full documentation formatted for MkDocs is available in the [`docs/`](docs/) directory:

- [Getting Started & Provider Setup](docs/getting-started.md)
- [Usage Guide & Controls](docs/usage.md)
- [Audio, SoundFonts & Data Management](docs/audio-and-data.md)
- [Development, Validation & Troubleshooting](docs/development.md)

## Development and Validation

```powershell
uv sync --locked --extra dev
uv run --locked --extra dev ruff format --check .
uv run --locked --extra dev ruff check .
uv run --locked --extra dev pytest -q
uv build
```
