# Conductor Main

Describe a musical idea, choose a key and scale, and generate a four-bar MIDI
loop in your browser.

![Conductor Main showing a loop in the piano roll](docs/assets/conductor-main-screenshot.png)

## Features

- Generate with OpenAI, Anthropic, Google, OpenRouter or local Ollama models.
- Inspect notes in the piano roll and download MIDI for your digital audio workstation (DAW).
- Audition different SoundFonts without another provider request.
- Adjust model settings and customize the system prompt.
- Reopen saved loops and restore their generation settings.

## Quick start

With [uv](https://docs.astral.sh/uv/getting-started/installation/) and Git
installed, run this from the repository root. The first run installs the locked
dependencies, including [Conductor Core](https://github.com/laceyp99/conductor-core).

```powershell
uv run --locked conductor-main
```

Open the local URL printed in the terminal, usually <http://127.0.0.1:7860/>.
Choose an installed Ollama model or enter a cloud provider key under **API Keys**.
Cloud requests can incur charges. Playback is optional and requires FluidSynth
and FFmpeg. Saved loops stay in **History** across restarts.

## Guides

- [Installation, provider keys and network access](docs/getting-started.md)
- [Generate a loop, adjust reasoning and edit the system prompt](docs/usage.md)
- [Set up playback, restore loops and back up your data](docs/audio-and-data.md)
- [Develop the client, run checks and preview the docs](docs/development.md)
