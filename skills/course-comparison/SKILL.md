---
name: course-comparison
description: Compare Canvas with its local copy, a Dev or Master course with its Blueprint, or a Blueprint with selected attached course sections. Report content differences and Canvas-recorded skipped changes.
---

# Compare courses

Follow the [course lifecycle](../../knowledge/course_lifecycle.md). Use one course folder per thread. Work from the Blueprint or the selected Dev
or Master folder for the project. Confirm the course IDs the user wants to
compare before reading their content.

- For **Canvas versus its local copy**, run
  `uv run python lib/tools/canvas_sync.py --reconcile` and report the results
  using the [reconciliation skill](../reconcile-canvas/SKILL.md). Use the
  comparison without a refresh when the user asks for a report.
- For **Dev or Master versus its Blueprint**, use the source and semester Blueprint recorded in the project README.
  The Master and Blueprint are independent Canvas courses. Run
  `uv run python lib/tools/course_compare.py project --source <id> --blueprint <id>`.
  The report matches by title and type and flags ambiguous titles for review.
  Compare each course's `course_design/agents.md` and report whether both guides
  exist and whether the guide and shared base-rule contents still match.
- For **the Blueprint versus attached course sections**, open the Blueprint
  folder and run
  `uv run python lib/tools/course_compare.py sections --blueprint <id>`.
  Show the user the attached courses with their IDs and terms. When the user
  chooses courses, repeat the command with `--section <id>` for each one.
  A section recorded in the project can be compared without a local mirror.

Explain what changed and where. The section report shows skips Canvas recorded
for the latest completed Blueprint import and separately flags current
differences that may be section edits. An unlocked item edited in the section
may be skipped in a later Blueprint update. Differences can also come from
pending Blueprint edits or intentionally different dates. Use the evidence
shown in the report before attributing an edit to the section.

Keep the results in the thread or the open course folder. Report limits
including quiz questions, files and their contents, external tools, other
course settings, and differentiated due dates. If a Canvas read fails, stop
and report the affected course. On 401 follow
[token renewal](../token-renewal/SKILL.md).

<!-- canvas-toolbox:tools (generated from agent-packages/*/manifest.yaml by package_catalog.py: edit the manifests, not this table) -->
## Tools for this kind of work

What each tool does for the course, how it changes Canvas (from the course folder, directly, or in another course), and whether it asks the instructor first every time (a tool that changes Canvas asks before each change).

| Tool | What it does | How it changes Canvas | Asks first, every time |
|---|---|---|---|
| `course_compare.py` | Compares a Master course with its semester Blueprint, or a Blueprint with its attached sections. | doesn't | no |
<!-- /canvas-toolbox:tools -->
