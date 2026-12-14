---
name: multi-course-changes
description: Apply the same reviewed text or HTML replacement to existing Canvas content across explicitly selected course folders. Preview each target, confirm enrollment and Blueprint scope, and verify per-course outcomes.
---

# Multi-course changes

Use this workflow for a single exact text or HTML replacement in an existing
page, assignment, or discussion. Get the affected course IDs and their existing
local course folders. Verify the requested title, the exact old and new text,
who requested the change, and the reason. Keep student names out of snippets,
previews, and notes. A write runs from that course's own local folder.

1. Confirm the courses before reading their content. Make two local text or
   HTML files with the exact original fragment and replacement. The original
   must occur once in each eligible item. Use the same item title and type in
   each course. Use the [reconciliation skill](../reconcile-canvas/SKILL.md)
   first wherever a local mirror or authoring draft needs review. Check each
   resulting HTML body against that course folder's own guide and base rules.
   BLOCK findings make that course ineligible; show WARN and visual-review
   findings in that course's preview.
2. Run the preview with the approved course folders, without the apply flag:

   ```text
   uv run python lib/tools/multi_course_change.py \
     --course "<folder>" --course "<other-folder>" \
     --kind Page --title "<exact title>" \
     --old-file "<original>" --new-file "<replacement>" \
     --requested-by "<requester or role>" --reason "<reason>" \
     --log "<new private local result log.json>"
   ```

   Use `Assignment` or `Discussion` for those types. The default cap is ten
   course folders, including refused targets. Raise it with `--max-courses <n>`
   only if the user explicitly requests that cap. If students are enrolled,
   ask for approval by course ID before adding `--allow-enrolled <id>`
   and preview again.
3. Show the exact replacement and every affected course. Also show blocked
   courses and their Blueprint names where available. Let the user decide
   whether to proceed with the eligible courses. For an active pilot use the
   [pilot workflow](../pilot-changes/SKILL.md). A later manual Blueprint
   update reaches every attached section listed in the preview. Review
   published items and past due dates before asking for approval.
4. After explicit approval of the preview, rerun the same command with
   `--apply --confirm <preview-code>`. The tool commits reviewed local
   files, updates one course at a time, reads each result back, and records
   it in the local log. Compare every read-back with the approved body and
   report any difference. If course details, the item, or the files changed,
   preview again before sending.
5. Report which courses are **done**, **not done**, or **unsure**. After a
   lost reply the tool reads Canvas and stops the batch. Use
   `uv run python lib/tools/multi_course_change.py --read-back --log <path>`
   to check remaining uncertain results. Reconcile any leftover local
   changes, then make a fresh preview for verified remaining courses and
   get approval again. On HTTP 401 use [token renewal](../token-renewal/SKILL.md).

This workflow edits item content only. Use the course's usual workflow for
creating or publishing items, settings, quiz questions, grading, or individual
interventions.

<!-- canvas-toolbox:tools (generated from agent-packages/*/manifest.yaml by package_catalog.py: edit the manifests, not this table) -->
## Tools for this kind of work

What each tool does for the course, how it changes Canvas (from the course folder, directly, or in another course), and whether it asks the instructor first every time (a tool that changes Canvas asks before each change).

| Tool | What it does | How it changes Canvas | Asks first, every time |
|---|---|---|---|
| `multi_course_change.py` | Applies one reviewed text change to existing content in several selected courses, checking each course before and after. | in another course | yes |
<!-- /canvas-toolbox:tools -->
