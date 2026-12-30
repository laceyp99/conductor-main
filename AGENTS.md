# Conductor Main agent guide

Conductor Main is a local Gradio client for musicians sketching loops for a
DAW. Protect saved work under `~/.conductor/main`. Keep credentials out of logs
and metadata, and avoid unexpected provider charges.

## Working rules

- Follow the [client boundary](docs/development.md#client-boundary). Keep
  callbacks thin and derive provider and model controls from Core metadata.
- Preserve MIDI generation and downloads when audio tools are missing.
- Importing the package must never launch Gradio.
- Keep tests isolated from personal data and live providers.
- Keep user instructions in `docs/` in sync with behavior. Use the
  [documentation index](docs/index.md) to find the relevant guide.
- Never commit keys, prompt experiments, saved loops, build output or
  workspace notes such as `plan.md` and `review.md`.

## Validation and pull requests

Run `uv run --locked --extra dev ruff format` on changed Python
files before reviewing the diff. Follow the
[validation checklist](docs/development.md#validation) before every commit and
the [browser checks](docs/development.md#browser-checks) for Core, callback or
layout changes. Passing tests alone can miss changes to model metadata.

Use a short lowercase Conventional Commit title describing the user-visible
effect. Keep each PR focused. Ship a Core bump and any required client
adaptations together.
