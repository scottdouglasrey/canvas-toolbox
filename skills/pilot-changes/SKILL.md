---
name: pilot-changes
description: Plan one pilot course-content edit, update the Master and semester Blueprint in order, and review risks to attached course sections and the frozen toolbox.
---

# Pilot course changes

Use the [course lifecycle](../../knowledge/course_lifecycle.md). Verify the pilot stage in the project README.
If there is no project record, ask the instructor. Get the Master and pilot
semester Blueprint IDs from the README. Use their own
course folders and mirrors. Each retains its own Canvas item IDs and conflict
baseline. Canvas writes run from the corresponding course folder and still use
the course guard.

1. Run `uv run python lib/tools/pilot_change.py sections`. Show every attached
   course section and confirm which courses the request covers. A Blueprint
   update run by the instructor in Canvas reaches all attached sections. If the
   change is for just one section, explain the scope and stop this workflow.
2. Reconcile both mirrors using the [reconciliation skill](../reconcile-canvas/SKILL.md).
   From the Master, run `pilot_change.py check --item <exact-Master-path> --sections <confirmed-IDs>`
   with the usual `uv run python lib/tools/` invocation. Review past due dates
   and recommend the Master only where a due date has passed. Before
   changing points, rubrics, quiz questions, or deleting an item, review any
   submissions or attempts. If Canvas cannot confirm attempts, have the
   instructor check before proceeding. Flag published items for a possible
   announcement and ask separately before sending one.
3. Make the change once in the Master. Build any authoring draft, commit the reviewed
   Canvas-ready file, and keep the pre-edit Master revision. Run
   `pilot_change.py prepare --item <exact-Master-path> --base <pre-edit-revision> --sections <confirmed-IDs>`
   for a local Blueprint preview. Show the proposed changes in both courses,
   surface the risk checks, and ask about the exact Master update. After approval
   use the scoped `canvas_sync.py --update <exact-Master-path>` from the Master folder.
   Read back the requested Master changes. On a partial or uncertain result,
   verify where it landed before continuing.
4. After verifying the Master, rerun the same preparation command with the reviewed
   `--confirm <code>`. Review any fresh preview and get approval again when it
   changes. This prepares only the Blueprint's local file. Review the actual
   diff, recheck the attached sections and affected item before sending, commit
   the Blueprint file, preview the exact Canvas update, and wait
   for approval before updating the Blueprint from its own folder. Preserve
   the Blueprint's separate IDs and settings when a change requires manual
   preparation. This includes conflicting edits, links needing Blueprint IDs,
   and content the normal mirror cannot send safely. Stop on an API failure.
5. Read back the Blueprint update, record the confirmed outcome and reason for
   both courses in the project change log, and run the
   [course comparison](../course-comparison/SKILL.md) for the Master and Blueprint.
   Report remaining differences. The instructor runs the Blueprint update to
   the attached sections manually in Canvas.

## Toolbox freeze

Before starting the pilot, finish installing the intended version in all project
course folders. During the pilot, show the instructor the specific fix and
the local toolbox revision that contains it. With explicit approval for that
fix, revision, and course folder, use `cb_update.py --pull --apply --pilot-fix "<named fix>" --pilot-revision <commit>`.
Record the approval and installed revision in the project's change log.

<!-- canvas-toolbox:tools (generated from agent-packages/*/manifest.yaml by package_catalog.py: edit the manifests, not this table) -->
## Tools for this kind of work

What each tool does for the course, how it changes Canvas (from the course folder, directly, or in another course), and whether it asks the instructor first every time (a tool that changes Canvas asks before each change).

| Tool | What it does | How it changes Canvas | Asks first, every time |
|---|---|---|---|
| `pilot_change.py` | Plans one pilot change for the Master and the semester Blueprint and records its risks. | doesn't | no |
<!-- /canvas-toolbox:tools -->
