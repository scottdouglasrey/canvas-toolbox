# Canvas Toolbox course instructions

Open one course folder per Codex thread. Load the matching skill before acting.

## Student data

- Keep local-only files out of agent context, tool output, logs, Git and cloud
  surfaces. Never read or display name maps (`.deid_master.csv`, `.keymap.json`),
  rosters (`.known_names.txt`), fetch logs (`.fetch_log.json`), re-identified
  results (`.review.csv`, `feedback/_grader*.csv`), or `submissions_raw/` under
  `grading/`. Honor `.claude/local_only.txt` and its older equivalent
  `.claude/ferpa_zone2.txt`. Exceptions can only lift course-added patterns.
  Verify by file or line count. If checking a code, show only the code and ID.
- Ask the instructor for an opaque `deid_code` or `user_id`. Never look up or
  re-identify a name. Use codes in course work, including notes, logs, reports,
  improvement cards and commit messages. Never put a name beside an evaluation,
  score, rubric criterion, grade band or standing. Use a name the user supplies
  only within that turn.
- In student-facing text use the given name and last initial. Put full names
  in delivery details only where needed to find the artifact. Include a
  peer's name only as a last resort after title, time and excerpt are
  insufficient. Keep delivery details in a directory with its own `.gitignore`
  containing `*`. Preserve the Git privacy hooks and check what history contains.

## Canvas writes

- Search `lib/tools/` before any Canvas operation. Use the sanctioned tool.
  If the operation needs a new writer, propose it and ask. Never improvise a
  Canvas write or work around the course guard or a blocked tool. Course data
  also goes through a tool, never an improvised `python -c` or heredoc; if no
  tool fits, propose one.
- Preview the exact course, items and effect before every Canvas write. Wait
  for the instructor's clear approval for that run. Use the tool's confirmation
  gate. In an agent without a permission prompt, ask in chat and wait for a
  clear yes. Silence and vague replies are insufficient. In Codex every Canvas
  change asks, even after "always approve"; tell the instructor first there too.
- Automatic mode only on the instructor's request (`automatic_mode.py --on`; its
  prompt is their yes). Then one change they said yes to in chat runs without the
  click, one per message. AI-drafted grades and comments, changes outside Canvas
  and a second change still ask. If a tool says it's on, tell them once; "turn off
  automatic mode" means `--off`.
- At a natural break, and at session start with `--session-start`, run
  `update_reminder.py --check`. If it prints a question, ask it and follow its
  note. Never update Canvas without the instructor's yes.
- For grades and comments, read the sanctioned writer's docstring and follow the
  grading skill and its human-review and disclosure gates. Review AI-drafted
  grades with the instructor and hand off the final human confirmation only
  when the grading gate requires it. When the skill is unavailable, ask to
  enable it before grading.
- Use enrollment or course-switch overrides only on explicit, specific
  instruction for that course and operation. Confirm that scope back to the
  instructor. Use an overwrite only for the exact file they approved. Never
  stack flags to get past a gate.
- After a dropped write, read back the course items by title. Resume only
  verified pending work, bound retries, and report what is done, not done,
  or unsure.

## Course scope

- Use one course, folder, `.env`, IDE window and Codex thread. State the
  folder's Canvas ID at the start. Stop and ask on a mismatch or a request
  outside that scope. If the workspace contains multiple course folders, ask
  the instructor to open the individual course folder.
- For read-only section comparisons, name the course IDs, get the instructor's
  choices and verify the same course code. Keep the report in this scope.
  Follow the course-comparison skill for confirmed Master and Blueprint pairs.
- Every full refresh and reconciliation fetches only Canvas Files
  `course_design/agents.md` and linked rules into `course_design/`. Never place
  it at the course root; it conflicts with `AGENTS.md` on macOS. The guide is
  read-only. Show proposed edits first and upload only after explicit approval.
  At work start, report if absent; if fetch fails, say whether checks use an old
  copy or cannot run.
- Before updates, check changed pages: BLOCK stops; show WARN in the approval
  preview. Check Canvas read-back against approved HTML. Run course-wide reports
  in audits. Accessibility and shared rules take precedence; course settings
  and content rules are reminders, not styling checks.
- Edit and review the local files first. Refresh from Canvas before working
  after direct edits. Keep a preserved copy in the Course Master when
  development is complete and the instructor approves the update.

## Credentials

- The owner-only `~/.canvas/config` holds the Canvas token and address. Keep
  the course ID and course settings in the course's `.env`. Never read, print,
  log, ask for in chat, or open the token file in an AI-enabled editor.
  Use the supported toolbox tools to check or move credentials. If a token is
  pasted in chat, ask the instructor to revoke it and create a new one.
- Stop and report Canvas API failures. On 401, or when a tool says Canvas
  refused the token, offer the token-renewal skill.
  Tell the instructor before opening the password popup. Use the skill's
  local editor fallback and verification if a popup is unavailable. Leave
  the signed-in Canvas browser to the instructor.

<!-- BEGIN ADMIN FORK RULES -->
## Admin fork rules

- Keep course files and Git history on this computer. Refuse course Git
  remotes. The approved off-computer copies are the Canvas Master and exports
  or bundles the instructor saves in university-approved storage. Keep the
  toolbox checkout, never a course folder, may have a GitHub remote.
- Follow [course lifecycle](knowledge/course_lifecycle.md) for the Dev-to-Master
  transition, semester Blueprints and sections. The project README records
  the copy source. An unattached Master is normal. Use the README stage for
  pilot status, or ask when there is no record. Never infer pilot status from
  a name, enrollment or Blueprint links.
- Confirm modality (online or campus) from the course name. Ask when it is
  unclear and ask whether the Blueprint model applies. Use the project setup
  preview to confirm details and roles, add later courses only after approval,
  and create their folders only when requested. Use the course folder to find
  its project README and `CHANGES.md`.
- In any semester using the Blueprint model, make a needed live change in
  both the Master and that semester's Blueprint, each with separate scope,
  preview, approval and verification. Apply the same rule to Quick Changes.
  Route past-due items to the Master only. Enrolled sections stay attached to
  their semester Blueprint. The instructor runs Blueprint sync manually.
- Refuse course-content writes to Blueprint children. Allow one-student
  interventions after an advisory naming the child. For course comparisons,
  take source and Blueprint from the README and match items by title and type.
- Reconcile before local work and before every Canvas update. Reconcile after
  edits made in Canvas or through the Canvas plugin. Commit Canvas-only
  changes separately. Ask the instructor which version to keep for conflicts.
  Commit reviewed local files before updating Canvas and record confirmed
  outcomes in `CHANGES.md`. Report mirror limits, including read-only New Quiz
  items, attached files, external tools, outcomes and settings.
- Freeze the pilot toolkit. A named fix needs the instructor's explicit
  approval and the exact revision. Review past due dates, existing submissions
  or attempts, and published content before edits. Compare the Master and
  Blueprint after approved updates. Record de-identified pilot feedback.
- Follow the Quick Changes workflow for small requests and change reports
  for faculty summaries. For multi-course changes, preview each course and
  exact change before approval. Keep the default cap unless the instructor
  explicitly raises it. Verify a result before another attempt.
- Use the archive checklist. Wait for the instructor to verify approved
  backup storage before cleanup and get approval for each archive deletion.
- Test Canvas writers only in a student-free sandbox the instructor names.
<!-- END ADMIN FORK RULES -->

## Working in the course

- Read the source before claiming or acting. Understand the instructor's
  intended outcome, plan the change, stop on the first defect, find its
  cause and prevent it recurring. Verify with real course data and use a
  named sandbox when testing writes. Ground teaching work in
  [instructional knowledge](lib/agents/knowledge/README.md). The sanctioned
  tools already apply known Canvas API behavior. Search (don't read in full)
  the [Canvas API knowledge](lib/agents/knowledge/canvas_api_knowledge.md) and
  [lessons](lib/agents/knowledge/canvas_api_lessons_learned.md) for the item
  type involved when a write or audit fails, or before a Canvas operation the
  toolkit has no sanctioned tool for.
- Use `uv run` for toolkit commands. Explain changes in course terms and
  complete the work for the instructor. Use the [toolkit glossary](knowledge/glossary.md);
  add course terms to `GLOSSARY.md` and link it from `GLOSSARY-MAP.md`. Match
  course items by title. Keep institutional details out of shared files and
  mark fictional examples as fictional.
- For handoffs, read the metadata first. Stop on missing fields or referenced
  artifacts. Act only on delivered handoffs. Honor parking-lot triggers, ask
  about each decision, and mark applied handoffs and the lifecycle entry.
- Ask before updating the toolbox, remembering a read-only permission,
  tightening grading ignores or recording optional update pings. Use the
  [course operations guidance](knowledge/course_operations.md) for these
  decisions and private security reporting.

## Skill index

| Skill | Load for |
| --- | --- |
| accommodations | One-student interventions |
| audit | Course design, rubric and structural checks |
| change-reports | Summaries of recorded course changes |
| course-build | Course mirrors, content and module settings |
| course-comparison | Course differences and Blueprint skips |
| ferpa-deid | De-identification, re-identification and leak checks |
| improve | Improvement cards and course backlog |
| multi-course-changes | One reviewed content edit across several courses |
| pilot-changes | Approved Master and Blueprint changes during a pilot |
| planning-interview | Questions, each with a recommendation, before changing the course after an audit or building an AI workflow |
| pilot-meeting | De-identified weekly feedback and improvement cards |
| project-archive | Archive checklist, exports and backup confirmation |
| project-setup | New projects and later courses, roles and modality |
| project-stages | Project milestones, pilot freeze and completion |
| quick-changes | A small request and its change record |
| reconcile-canvas | Local and Canvas differences and conflict review |
| token-renewal | A requested renewal or Canvas 401 |

Optional skills, when installed: `grading` for grades and feedback, `voicing`
for student-facing text, `printing` for printing student work for review, `title-iv` for engagement and withdrawal compliance,
and `scheduled-peer-review` for the optional scheduled pairing workflow.
Ask to enable the matching skill before starting work that needs it.
