---
name: quick-changes
description: Complete and record a small course-content request in the course's reusable Quick Changes folder. Check Blueprint status and due dates, reconcile, preview, and update Canvas after approval.
---

# Quick Changes

Use the existing Quick Changes folder for the named course, or use
[project setup](../project-setup/SKILL.md) to prepare it. Work in that course
folder and get the request, who requested it, and the reason. Use the
requester's course role if a name is unnecessary. Keep student names out of
the work and the change log.

Read the [course lifecycle](../../knowledge/course_lifecycle.md). Ask whether the Blueprint model applies and
confirm modality from the Canvas name. Use the project README for the
Master and semester Blueprint, or ask the instructor for both IDs outside
a project. For a live change during any semester using this model, plan the
change in the Master and the current semester Blueprint. Reconcile, preview,
approve, update and verify each course separately in its own folder. The
instructor syncs the Blueprint manually. If an affected item's due date has
passed, route that item to the Master only.

1. Run `uv run python lib/tools/quick_changes.py check` before editing or
   preparing a mirror. If the course is a Blueprint child, stop and tell the
   user which Blueprint the change belongs in, or discuss the Master if
   appropriate. Wait for the user to choose a different course. This skill
   covers course content. Use the accommodations skill for a one-student
   intervention. At the start of work, report if Canvas has no design guide.
2. Follow [reconciliation](../reconcile-canvas/SKILL.md). Refresh Canvas-only
   changes into their own local commit and resolve conflicts on the requested
   items with the user. For an unmirrored section, ask before making the first
   mirror. Run the check again with `--item <exact-local-path>` for each
   affected item. If a due date has passed, tell the user which item is
   affected and route it to the Master only. Stop on an API failure
   and follow [token renewal](../token-renewal/SKILL.md) for a 401.
3. Make the approved local edits and build any Markdown into Canvas-ready
   content. Compare with Canvas and repeat the item check before sending. Show the user the
   affected items and the before and after content or settings. State where
   the change will land and surface any due date warning or mirror limit. Include
   design-check results: BLOCK findings stop the update, and WARN findings are
   acknowledged with the same approval. Check Canvas read-back against approved HTML.
   Wait for an explicit yes to that preview. If either version changes,
   recheck and preview again.
4. Commit only the reviewed local course files. Use the exact item target
   with `canvas_sync.py --update`; use a module target only if the preview
   covered every change it would send. The course guard still applies. Use an
   override only with the specific approval required by the admin fork rules.
5. Read back the affected Canvas items. If Canvas could not verify the
   result or only part landed, tell the user what is confirmed and what
   remains. Record only the confirmed outcome with
   `uv run python lib/tools/quick_changes.py record --requested-by "<role or name>" --what "<what changed>" --why "<reason>"`.
   Use course-level wording suitable for a faculty change report. Commit the
   `CHANGES.md` entry separately after the update and leave unrelated work
   alone.

<!-- canvas-toolbox:tools (generated from agent-packages/*/manifest.yaml by package_catalog.py: edit the manifests, not this table) -->
## Tools for this kind of work

What each tool does for the course, how it changes Canvas (from the course folder, directly, or in another course), and whether it asks the instructor first every time (a tool that changes Canvas asks before each change).

| Tool | What it does | How it changes Canvas | Asks first, every time |
|---|---|---|---|
| `quick_changes.py` | Records a small course request and its outcome in the course's change log. | doesn't | no |
<!-- /canvas-toolbox:tools -->
