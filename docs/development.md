# Development & Troubleshooting

## Development and Validation

Sync the locked development environment and run the full local validation:

```powershell
uv sync --locked --extra dev
uv run --locked --extra dev ruff format --check .
uv run --locked --extra dev ruff check .
uv run --locked --extra dev pytest -q
uv build
```

The tests cover callback adaptation, model controls, SoundFont behavior, history UI behavior, and the package import boundary. They do not make live provider calls or require the external audio toolchain.

When a change touches callbacks or layout, also check these in a browser with a slow provider or SoundFont, since the tests cannot run Gradio's browser-side cancels:

- Start **Re-render Audio**, then load another loop from History. The loaded loop's MIDI, audio, and SoundFont stay on screen after the render finishes.
- Click **Generate Loop**, then load another loop during the provider call and again while audio renders. The loaded loop stays on screen and highlighted, Re-render stays enabled, and History status says the new loop is still finishing.
- Click **Generate Loop**, load another loop while audio renders, then click **Re-render Audio** on it before the generation finishes. The re-rendered audio replaces the loaded loop's audio on screen.
- Select a loop, then click **Generate Loop** before it finishes loading. The new loop finishes and stays on screen.
- Select another loop, then click **Re-render Audio** right away. Nothing re-renders until the loop loads, and the render goes to the loop on screen.
- Select one loop, then another before the first finishes loading. The view ends on the highlighted loop.

The package entry point is `conductor_main.app:main`. UI-specific visualization lives in `conductor_main.visualization`; reusable generation behavior belongs in `conductor-core`.

## Troubleshooting Common Problems

### A provider is missing or generation reports an API-key error

- Install Core with the relevant provider extra or `providers`.
- Enter the key in the API Keys accordion or set the environment variable.
- For Ollama, confirm the server is running and has at least one model installed.
- Ollama discovery uses a three-second timeout per network operation. A discovery
  failure leaves cloud providers available; selecting or restoring Ollama reports
  a warning. A model inspection failure hides reasoning controls and reports a
  warning. Core rejects generation if the selected model cannot be inspected.
- Provider and model selections refresh the catalog and selected model metadata.
  Reasoning toggle and effort changes reuse that session's snapshot without
  contacting Ollama. After a discovery or inspection failure, select the provider
  or model again to retry.
  Reasoning edits also preserve an unavailable model restored from history;
  select an installed model to refresh its controls.

### An Ollama model ran out of context

The prompt and response filled the model's context window. Lower or turn off reasoning, pick a model with a larger context, or set **Advanced Settings > Ollama Context Size** to a larger value your machine can load.

### MIDI works but playback is empty

Check FluidSynth, FFmpeg, and SoundFont availability. This is an optional audio failure, not a failed MIDI generation.

### A saved history item names a missing SoundFont

Reinstall that SoundFont, refresh the list, or select another SoundFont and re-render the saved MIDI.

### A saved history item says "No saved audio"

The generation has MIDI but no MP3. Either its audio was never rendered (for example, it finished after **Stop Waiting**), or the MP3 was deleted or moved. The MIDI is intact; click **Re-render Audio** to create a new MP3. If the notice says "Audio unavailable" instead, Re-render Audio is disabled until you install a SoundFont and click **Refresh SoundFonts**, or install FluidSynth and FFmpeg.

## Current Limitations

- Loops are four bars in 4/4 at 120 BPM.
- Output quality varies by model, prompt, and generation settings.
- Cloud generation requires network access and may incur cost.
- Provider requests cannot currently be cancelled after dispatch.
- Playback requires external FluidSynth and FFmpeg installations.
