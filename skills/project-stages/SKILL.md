---
name: project-stages
description: Review and advance an admin-fork development project through planning, development, pilot preparation, pilot, post-pilot, and completion.
---

# Advance a project

Use the [course lifecycle](../../knowledge/course_lifecycle.md). Work from the Dev or Master folder. Use the [project setup skill](../project-setup/SKILL.md)
to find the project README and its course IDs. Run
`uv run python lib/tools/project_stage.py --to <stage>` to check the next step.
Show the instructor the checklist and milestone, then wait for their approval.
Rerun the same command with `--confirm <code from the preview>` after approval.

| Next stage | Exit checklist |
|---|---|
| `development` | The Dev course has its own local mirror and history. |
| `pilot-prep` | Run the course audit and course-wide design report. Log findings using the [improve skill](../improve/SKILL.md). Close verified cards and mark deliberate deferrals `deferred: post-pilot`. Resolve or deliberately defer design BLOCK findings. Confirm the findings review with `--audit-reviewed` and `--design-reviewed`. Reconcile Dev with Canvas and commit the reviewed course files. The tool records a local pilot-preparation tag. |
| `pilot` | Record the semester Blueprint and prepare its own mirror using project setup. Install the same toolbox revision in the Master and Blueprint before the freeze. Supply `--pilot-instructor` and `--pilot-term` if the README needs them. The tool verifies the Blueprint in Canvas and records the installed toolbox revision. |
| `post-pilot` | Confirm the pilot ended and its feedback was classified with `--pilot-ended`. |
| `complete` | Close the remaining improvement cards, confirm the Master is ready for future semesters with `--master-ready`, reconcile it, and commit the reviewed course files. The tool records a final local tag. |

When the first semester Blueprint appears, use the project setup
`add-course` preview to record its source and confirm that Dev becomes the
Master. Request a Blueprint folder for the pilot checklist. Record each
section with `add-course` and ask before creating its folder. Use the README
stage for pilot status. Ask the instructor when there is no project record.

The tool refreshes `PROJECTS.md` after a transition. Archiving is a separate step.

<!-- canvas-toolbox:tools (generated from agent-packages/*/manifest.yaml by package_catalog.py: edit the manifests, not this table) -->
## Tools for this kind of work

What each tool does for the course, how it changes Canvas (from the course folder, directly, or in another course), and whether it asks the instructor first every time (a tool that changes Canvas asks before each change).

| Tool | What it does | How it changes Canvas | Asks first, every time |
|---|---|---|---|
| `project_stage.py` | Moves a development project to its next stage after its checklist passes. | doesn't | no |
<!-- /canvas-toolbox:tools -->
