---
name: check-core-update
description: Use when the user asks to check for a new conductor-core version, upgrade the conductor-core dependency, sync conductor-main with a new core release, or review core release notes/changelog. Triggers include "check version of core", "update conductor-core", or "did core release anything new".
---

# Check conductor-core for updates

1. Read the Core Git commit in `pyproject.toml` and confirm the resolved
   revision and package version in `uv.lock`. Preserve the `providers` extra.
2. Check releases and tags in `laceyp99/conductor-core`. Resolve the target
   release tag to its commit. For annotated tags use the peeled `^{}` entry
   from `git ls-remote --tags https://github.com/laceyp99/conductor-core.git`.
   Compare commits, since a version alone can cover multiple revisions.
   If they match, report that the pin is current and stop.
3. Review intervening release notes, the changelog if present, and the diff
   from the current commit. Check imported APIs, model metadata, routing,
   generation, MIDI, storage and playback. Flag breaking changes and explain
   any required client adaptations. For a check-only request, report findings
   without changing the pin.
4. For an authorized upgrade, pin the full target commit in `pyproject.toml`,
   run `uv lock` and review the lockfile diff. Keep changes within the
   [client boundary](../../../docs/development.md#client-boundary).
5. Follow [repository guidance](../../../AGENTS.md) for validation and the
   selector check. Avoid live provider calls. Report the old and new revisions,
   release changes, client impact, validation results and any skipped checks.
