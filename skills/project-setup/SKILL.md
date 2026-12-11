---
name: project-setup
description: Set up a local Canvas development project or reusable Quick Changes course folder, refresh PROJECTS.md, or find a course's project README and CHANGES.md.
---

# Set up a Canvas project

Get the project name and each Canvas course ID with its role (`dev`,
`blueprint`, `master`, `sandbox`, or `section`). Use `section` for a live pilot
course, a Blueprint child, or another live course that fills none of the other
roles. For Quick Changes, get one course ID and its role. Use the `Canvas Course
Repos` folder beside the local toolbox checkout, or use the workspace the user
specifies. Existing course folders have their own migration process.

## Preview and confirm the courses

- Run `uv run python lib/tools/project_setup.py project "<name>" --course <id>:<role>`.
  Repeat `--course` for each course and include `--brief` if the user supplies a
  project brief. Use `--workspace <path>` for a different workspace.
- For Quick Changes, run
  `uv run python lib/tools/project_setup.py quick --course <id>:<role>`.
- The first run reads only Canvas course details. Show the user each course ID,
  name, code, term, whether it is a Blueprint or Blueprint child, and whether
  students are enrolled. Surface all role warnings and describe which courses
  will be recorded or mirrored. If the user changes a role, preview again.
- Ask the user to confirm the courses and wait for their answer. After a clear
  yes, rerun the same command with `--confirm <code from the preview>`. If the
  details changed, show the new preview and ask again before proceeding.

On an API failure, stop and report the course ID. On a 401, offer
[token renewal](../token-renewal/SKILL.md) and wait for the user to accept.

## Course folders and mirrors

Setup installs the local toolbox into each new course folder and records the
initial mirror in local Git. A project starts at `planning`, and a new Quick
Changes folder starts at `open`. Keep the workspace and course Git histories local.

A project section goes in the README status block with its ID, name, and term
for comparison and pilot tracking. Quick Changes prepares a reusable course
folder for a section and leaves its content unmirrored. Only when the user asks
for a section mirror, include `--mirror-section <id>` in the preview and
confirmed setup. A project section mirror can be added to an existing project
by using the same project name and course roles.

Reuse existing Quick Changes folders. For a section already set up without a
mirror, refresh it from inside its course folder only if the user asks for its
first mirror. Once a mirror exists, start content work with the
[reconciliation skill](../reconcile-canvas/SKILL.md). The course guard decides
which Canvas writes are allowed.

Open one **course folder** per Codex thread for Canvas work. From that folder,
`uv run python lib/tools/project_status.py --locate` finds `README.md` and
`CHANGES.md` after checking its Canvas course ID against the README. For a
development project they are one directory up. For Quick Changes they are in the
course folder itself.

Run `uv run python lib/tools/project_status.py` to rebuild the local `PROJECTS.md`
from status blocks, or pass `--workspace <path>` to select a workspace. Share
the resulting workspace, project, and course-folder links with the user.
