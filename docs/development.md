# Development

## Client boundary

The `conductor-main` command calls `conductor_main.app:main`. Keep Gradio
layout, session state, prompt editing and callback adaptation in
`src/conductor_main/app.py`. The Plotly piano roll lives in
`src/conductor_main/visualization.py`.

The client should be replaceable. Delegate generation to Conductor Core's
`LoopGenerationEngine`. Core owns model metadata, provider routing, response
parsing, MIDI conversion, storage and playback helpers. Main decides when to
display the MIDI and request audio.

`pyproject.toml` pins Core with its provider dependencies to a Git commit.
A sibling checkout has no effect. When changing the pin, update `uv.lock`
with `uv lock` and check the selectors against the new metadata.

## Validation

Run from the repository root before committing.

```powershell
uv sync --locked --extra dev
uv run --locked --extra dev ruff format --check .
uv run --locked --extra dev ruff check .
uv run --locked --extra dev pytest -q
uv build
```

The tests run without live provider requests or external audio tools.
`tests/test_app.py` covers callbacks, `tests/test_visualization.py` covers
the piano roll, `tests/test_package_boundary.py` checks imports and
`tests/test_security.py` checks file access. One Windows check requires
Python 3.13 or newer. To run it separately on Windows, use
`uv run --locked --python 3.13 --extra dev pytest -q tests/test_security.py`.

## Browser checks

After a Core update, switch providers and models. Verify the model list,
reasoning options and temperature locks. For layout or callback changes,
also generate a loop. Use a local model or a provider you intend to pay for.

Gradio sends cancellations from the browser. Use a slow generation or render
and two saved loops to check which result stays on screen.

| Actions | Expected result |
| --- | --- |
| Re-render A, then load B | B keeps its MIDI, audio and SoundFont. |
| Generate, then load B during the provider request. Repeat during audio rendering. | B stays highlighted with re-render enabled when available. History reports work still finishing. |
| Load B while a new loop renders, then re-render B immediately after it loads | B's new audio replaces its previous audio. |
| Load A and start a generation before A loads | The new generation stays on screen. |
| Try to re-render while B is loading | Re-render stays disabled until B loads, then targets B. |
| Select A and then B before A loads | B ends up highlighted and displayed. |

## Documentation

Build the MkDocs site with strict link and configuration checks, then preview
it at <http://127.0.0.1:8000/>. Stop the preview with Ctrl+C.

```powershell
uv run --locked --extra docs mkdocs build --strict
uv run --locked --extra docs mkdocs serve
```
