---
name: project-setup
description: Set up a local Canvas development project or reusable Quick Changes course folder, refresh PROJECTS.md, or find a course's project README and CHANGES.md.
---

# Set up a Canvas project

Get the project name and each Canvas course ID with its role (`dev`,
`blueprint`, `master`, or `sandbox`). For Quick Changes, get one course ID and
its role. Confirm those IDs are the intended courses. Use the `Canvas Course
Repos` folder beside the local toolbox checkout, or use the workspace the user
specifies. Existing course folders have their own migration process.

- Run `uv run python lib/tools/project_setup.py project "<name>" --course <id>:<role>`.
  Repeat `--course` for each course and include `--brief` if the user supplies a
  project brief. Use `--workspace <path>` for a different workspace.
- For Quick Changes, run
  `uv run python lib/tools/project_setup.py quick --course <id>:<role>`.
  If a folder already exists for that Canvas course, use it. Begin later content
  work with the [reconciliation skill](../reconcile-canvas/SKILL.md).

The setup installs the local toolbox into each new course folder and reads
Canvas to make the first local commit. A project starts at `planning`, and a new
Quick Changes folder starts at `open`. On an API failure, stop and report the
course ID. On a 401, offer [token renewal](../token-renewal/SKILL.md) and wait
for the user to accept. Keep the workspace and course Git histories local.

Open one **course folder** per Codex thread for Canvas work. From that folder,
`uv run python lib/tools/project_status.py --locate` finds `README.md` and
`CHANGES.md` after checking its Canvas course ID against the README. For a
development project they are one directory up. For Quick Changes they are in the
course folder itself.

Run `uv run python lib/tools/project_status.py` to rebuild the local `PROJECTS.md`
from status blocks, or pass `--workspace <path>` to select a workspace. Share
the resulting workspace, project, and course-folder links with the user.
