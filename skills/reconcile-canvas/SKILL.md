---
name: reconcile-canvas
description: Check for changes between Canvas and a local course mirror, refresh Canvas-only changes into local Git history, and review conflicting versions before updating Canvas.
---

# Reconcile with Canvas

Work from the course folder for one Canvas course. Run the comparison before
editing local course content, after changes in Canvas or the ChatGPT Canvas
plugin, and whenever the user asks what changed.

1. Run `uv run python lib/tools/canvas_sync.py --reconcile`. Report the affected
   items in plain words. The comparison uses the last refresh to identify changes
   in Canvas only, changes locally only, changes in both, and unchanged items.
   Items with a missing baseline or an incomplete comparison need review.
2. Pull Canvas-only changes with `--reconcile --refresh-local`. This records
   the imported mirror files in a separate local commit named
   `Changes made in Canvas, pulled <date>`. Check that the commit succeeded.
3. For each conflict, show the two versions from `.canvas/reconciliation.html`
   side by side. Ask the user which version to keep for that item. To take
   Canvas's copy, run `--reconcile --refresh-local --accept-canvas <exact-local-path>`.
   To send the local version of a writable item, include that file in the preview
   and use `--update --overwrite <exact-local-path>` after confirmation. Build
   any Markdown draft into its Canvas-ready HTML before previewing it. Leave
   unresolved items for the user to decide.

Both `--update` and its older spelling `--push` run reconciliation automatically
before sending course content. They refresh Canvas-only changes and stop if a
conflict still needs a decision. Every Canvas write still needs a preview and
confirmation. A Canvas 401 goes through [token renewal](../token-renewal/SKILL.md).
Report other read failures before continuing.

The comparison covers the files the course mirror writes, including the module
structure, authoring Markdown and available New Quiz sidecars. Changes to files,
external tool settings, or other Canvas data outside the mirror need separate
handling. Course folders and their Git history stay on this computer.
