---
name: project-archive
description: Archive a completed Canvas project after checking the course mirrors, making local course-history bundles and a Master export, and confirming the user's approved backup storage.
---

# Archive a completed project

Open the Master course folder. If the completed project still labels the
former Dev course as Dev, confirm it is the current Master. Show the user
the project and all course IDs with local mirrors. Keep each read, final
commit, and export in the scope of its own course folder.

1. Use the [project stages skill](../project-stages/SKILL.md) to finish the
   project. Use [reconciliation](../reconcile-canvas/SKILL.md) for each
   mirror. Resolve differences and commit the reviewed final files in each
   course history. A section recorded only for reference stays in the README.
2. Write or update the project's `PROJECT_SUMMARY.md`. Include nonempty
   sections headed `## What was built`, `## Key decisions`, and
   `## Pilot changes`. Base the text on the project records and keep student
   names out. The archive tool adds the course list and verified backup details.
3. Run `uv run python lib/tools/project_archive.py prepare --master <id> --staging <local-directory>`.
   Use a fresh private local staging directory outside the workspace. The
   tool checks Canvas, records the final milestone in each course's local
   history, and makes and verifies a bundle for each folder. Stop on a
   Canvas error. On 401 follow [token renewal](../token-renewal/SKILL.md).
4. Preview the Master export and ask the user to approve starting it in
   Canvas. After approval run
   `uv run python lib/tools/export_imscc.py --output <staging>/master-<id>.imscc --archive-receipt`
   from the Master folder. If Canvas already started an export and reports
   its ID, check that export before starting another. Use `--resume <export-id>`
   to retrieve an existing export.
5. Show the user the cartridge and bundles. The user saves the files in
   university-approved storage and confirms where. Run
   `uv run python lib/tools/project_archive.py finish --staging <directory> --saved-at <saved-directory>`
   to verify readable copies. If the storage is inaccessible to the tool,
   use `--confirmed-storage <location>` only after the user confirms they
   verified and saved all the files there. Present the move destination and
   cleanup preview. Apply the same command with `--confirm <code>` after
   the user approves. It removes verified reinstallable files, moves the
   project into `_Archive/`, and updates `PROJECTS.md`.

## Optional local compression or deletion

On request, run `project_archive.py compress --project <archived-project>`
to make a local compressed copy. The original remains in the archive.
To delete a local archive, first run `project_archive.py delete --project
<archived-project>` with the recorded storage option. Show the exact
folder and verify the backup evidence. Ask for explicit approval for that
deletion and apply with its current confirmation code. Check whether the
folder contains local-only material the user needs to retain. Treat each
deletion as a separate decision. There is no automatic retention schedule.
