---
name: check-core-update
description: Migrate conductor-main to the latest stable conductor-core release or a specified version. Use for explicit skill invocations and Core upgrade requests. Answer standalone version or release-note questions without upgrading.
---

# Upgrade conductor-core

Invoking this skill requests a migration. Use the latest stable release unless
the user specifies a target. Proceed without asking for separate confirmation.
If the user explicitly requests a check only, report findings after step 3
and leave the repository unchanged.

1. Read the Core Git commit in `pyproject.toml` and confirm the resolved
   revision and package version in `uv.lock`. Preserve the `providers` extra.
2. Check releases and tags in `laceyp99/conductor-core`. Resolve the target
   release tag to its commit. For annotated tags use the peeled `^{}` entry
   from `git ls-remote --tags https://github.com/laceyp99/conductor-core.git`.
   Compare commits, since a version alone can cover multiple revisions.
   If they match, report that the target is already pinned and stop.
3. Review intervening release notes, the changelog if present, and the diff
   from the current commit. Check imported APIs, model metadata, routing,
   generation, MIDI, storage and playback. Flag breaking changes and explain
   any required client adaptations.
4. Pin the full target commit in `pyproject.toml`, run `uv lock` and review
   the lockfile diff. Make the required client changes within the
   [client boundary](../../../docs/development.md#client-boundary).
5. Follow [repository guidance](../../../AGENTS.md) for validation and the
   selector check. Avoid live provider calls. Report the old and new revisions,
   release changes, client impact, validation results and any skipped checks.
