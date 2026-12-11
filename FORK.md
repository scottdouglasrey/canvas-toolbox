# Canvas Toolbox admin fork

Last merged upstream version is **2.24.0** (`v2.24.0`, commit `357c356546fb`).

The toolbox stays on this computer. `upstream` is the original toolbox's
download-only Git connection, with its push URL set to `DISABLE`. A course
folder has its own local Git history. The hidden `.canvas-toolbox/` in a course
folder is a separate copy of the tooling. Its `origin` points to this checkout
and its push URL is disabled.

New flat installs use the committed local `main` branch. Start a flat install
through `cb-init --course-root` from this toolbox checkout or through `cb_flatten`.
`cb_update --pull --apply` in an installed course folder reads `main` from the
local source recorded during setup. If the source moves, its new location must
be set in the hidden tooling copy before updates can resume. Existing course
folders will be migrated separately.

The [project setup skill](skills/project-setup/SKILL.md) creates new projects and
reusable Quick Changes folders in the local course workspace. Setup reads the
courses' names, codes, terms, Blueprint status, and enrollment from Canvas,
flags mismatched roles, and waits for confirmation before creating folders
or pulling content. Use the `section` role for live courses such as pilot
sections and Blueprint children. Projects record sections by ID, name, and
term in their READMEs. Quick Changes sets up a reusable folder. Section
mirrors require an explicit request, and the existing course guard applies to
Canvas writes. The overview is generated from the status blocks. From inside
a course folder, locate its README and change log with `project_status.py --locate`.

The [Quick Changes skill](skills/quick-changes/SKILL.md) checks the requested
course and item deadlines, uses the existing reconciliation and approval
workflow, and records verified outcomes in `CHANGES.md`. The
[change reports skill](skills/change-reports/SKILL.md) summarizes recorded
course changes by date, from a milestone, or from a prior report's cutoff.
Reports run locally and distinguish confirmed Canvas updates from older or
unsuccessful attempts.

The [course comparison skill](skills/course-comparison/SKILL.md) reports
Canvas versus the local mirror, project Dev or Master versus Blueprint, and
Blueprint versus selected attached course sections. It matches project courses
by item title and type. For attached sections it uses Canvas's copy links and
latest completed import history to distinguish reported skips from possible
section edits.

To bring in upstream changes, fetch `upstream`, review `CHANGELOG.md` since the
version above, and merge on a local feature branch. Record the new upstream
version here, run the test suite, then merge to local `main` after it passes.
The distribution manifest already includes tracked files under `lib/tools/` and
`skills/`, and the flat installer merges the toolkit's `AGENTS.md` separately.
Regenerate runtime adapters with `generate_adapters.py` when canonical skills
change.

## Changes to upstream files

| File | Reason |
| --- | --- |
| `AGENTS.md` | Add the marked admin fork rules and route token renewal, reconciliation, project setup, Quick Changes, change reports, and course comparison to their skills. |
| `knowledge/glossary.md` | Define the admin fork's reconciliation and project vocabulary. |
| `skills/course-build/SKILL.md` and its generated copies | Direct ongoing course edits to the reconciliation workflow. |
| `agent-packages/course-design/manifest.yaml`, `agent-packages/registry.yaml`, `agent-packages/CATALOG.md` | Include reconciliation, project setup, Quick Changes, change reports, and course comparison in the course design package. |
| `lib/tools/cb_enter_token.py` | Require owner-only permissions before the editor fallback opens the token file and remind users to set an expiration date. |
| `lib/tools/cb_init.py` | Add flat installation into a specified course folder using the local checkout. |
| `lib/tools/cb_flatten.py` | Clone and update the local fork's `main`, ignore course settings and Canvas metadata, and create a course-ID-only settings stub. |
| `lib/tools/cb_update.py` | Route flat updates through the local-source installer and honor the optional Canvas token check setting. |
| `lib/tools/canvas_sync.py` | Compare against an isolated Canvas refresh before sending course content. Targeted updates wait only on relevant conflicts. A reviewed, writable local copy can replace Canvas's version even when its earlier baseline is missing. Share complete, term-aware reads with new-course setup. Log confirmed updates separately from attempts, including course-level updates. |
| `lib/tools/canvas_course_guard.py` | Refuse course-content writes to confirmed Blueprint children even with `--allow-enrolled`. One-student interventions and incomplete course checks follow upstream behavior. |
| `lib/tests/test_accommodation_guard.py` | Verify that an allowed one-student intervention names the Blueprint child course in its advisory. |
| `lib/tests/test_cb_flatten.py` | Verify local installation, local updates and refusal of network sources. |
| `lib/tests/test_canvas_course_guard.py` | Cover the fork's refusal of course-content writes to confirmed Blueprint children and upstream's handling of incomplete Blueprint checks. |
| `lib/tests/test_canvas_retry.py`, `lib/tests/test_update_flag.py`, `lib/tests/test_tools_declare_write_flags_585.py`, `lib/tests/data/canvas_writer_other_flags_585.txt` | Keep the retry and write-gate checks in step with reconciliation and verify that the Canvas log distinguishes successful updates from attempts. |
| `lib/tests/test_retired_glossary_words.py` | Recognize the prescribed `Canvas Course Repos` folder name in the vocabulary check. |
| `lib/tests/test_cb_enter_token.py` | Verify that the editor fallback stops when the token file cannot be made owner-only. |
| `pyproject.toml`, `uv.lock`, `plugin.json` | Record the local release version. |
