---
name: change-reports
description: Summarize recorded changes to one Canvas course in plain language for faculty and course leads, for a date range, since a named milestone, or since the last report.
---

# Course change reports

From the identified course folder, run
`uv run python lib/tools/course_change_report.py`. Use `--from YYYY-MM-DD`
and `--through YYYY-MM-DD` for an inclusive date range, `--since-tag <tag>`
for a named milestone, or `--since-last-report <timestamp>` with the
“Next report starts at” value from the previous report. Use the last report
already available to the user or in the thread. If its cutoff is unavailable,
get a start date before calling the new report incremental.

The tool reads the local course history, `CHANGES.md`, and the Canvas update log.
It reports course-level notes and groups other recorded changes by date and
activity. Keep an older update attempt separate from a confirmed Canvas
update. If the logs give no reason, leave it unstated. Explain limitations
when an item was outside the mirror or an activity is missing from the
records. Keep student names and Git jargon out of the report. Preserve the
cutoff in the answer so it can be used again. Share or send a report externally
only on the user's instruction.
