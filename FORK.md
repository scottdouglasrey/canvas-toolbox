# Canvas Toolbox admin fork

Adapted from [chaz-clark/canvas-toolbox](https://github.com/chaz-clark/canvas-toolbox)
by Chaz Clark, under its MIT license; the original `LICENSE` and copyright notice
are kept unchanged. Published at
[scottdouglasrey/canvas-toolbox](https://github.com/scottdouglasrey/canvas-toolbox).

Last merged upstream version is **2.37.1** (commit `3688c62`), merged 2026-12-11.
The fork's own version is the upstream version plus `+admin.N`.

`origin` is this fork's GitHub repo. `upstream` is the original toolbox's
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

New flat installs use a [compact course constitution](scaffold/COURSE_AGENTS.md).
The full toolbox `AGENTS.md` stays in the checkout. The [instruction checklist](docs/course-instruction-checklist.md)
maps the original course rules to the compact instructions and supporting skills.
New installs omit the grading, voicing, Title IV, and scheduled peer review
skills. To select them, use `--optional-skills all`, `--optional-skills none`,
or a comma-separated list of their skill names with the flat installer
or updater. An update keeps the previous selection unless a new one is given.
The Canvas write guard and privacy protections apply in all selections.
Use the local checkout's installer for the first update of an older course
that needs to switch to the compact instructions.

The [project setup skill](skills/project-setup/SKILL.md) creates new projects and
reusable Quick Changes folders in the local course workspace. Setup reads the
courses' names, codes, terms, Blueprint status, and enrollment from Canvas,
flags mismatched roles, and waits for confirmation before creating folders
or pulling content. Use the `section` role for live courses such as pilot
sections and Blueprint children. Projects record sections by ID, name, and
term in their READMEs. Quick Changes sets up a reusable folder. Section
mirrors require an explicit request, and the existing course guard applies to
Canvas writes.
The project status records each course's confirmed modality. Use the
project setup `add-course` preview to record a later semester Blueprint
or section without creating a folder unless asked. The first confirmed
semester Blueprint records the Dev course as its source and changes
its role to Master. The [course lifecycle](knowledge/course_lifecycle.md)
defines the Master, semester Blueprint, and section relationships. The overview is generated from the status blocks. From inside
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

The [project stages skill](skills/project-stages/SKILL.md) checks exit
criteria, records local milestones, and refreshes the project overview. The
[pilot changes skill](skills/pilot-changes/SKILL.md) carries a reviewed Dev edit
into the separate Blueprint mirror and uses each course's own writer. It
previews affected sections, past due dates, whether students have submitted
work, and which items are published.
The [pilot meeting skill](skills/pilot-meeting/SKILL.md) records de-identified
feedback on the improvement board with the pilot week and timing.

The [project archive skill](skills/project-archive/SKILL.md) checks each
existing mirror, records a final local milestone, verifies Git bundles and
the Master export, and records the backup location. After confirmation it
removes reproducible toolbox files, preserves course files and history, and
moves the project to `_Archive/`. Archived projects stay visible in the
overview. Compression and deletion are separate local operations.

The [multi-course changes skill](skills/multi-course-changes/SKILL.md)
applies an exact replacement to existing pages, assignment descriptions,
or discussion prompts in named course folders. It previews every target,
caps the batch at ten by default, and sends each reviewed body once.
Blueprint children are routed to their parent for review. A local result
log distinguishes done, not done, and unsure. After a failed request the
tool reads back the item and stops before later courses.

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
| `README.md` | Credit the original toolbox and link to `FORK.md`. |
| `AGENTS.md` | Add the marked admin fork rules and route token renewal, reconciliation, projects, Quick Changes, reports, course comparison, and pilot work to their skills. |
| `knowledge/glossary.md` | Define the admin fork's reconciliation and project vocabulary. |
| `skills/course-build/SKILL.md` and its generated copies | Direct ongoing course edits to reconciliation and pilot work to the pilot rules. |
| `agent-packages/course-design/manifest.yaml`, `agent-packages/registry.yaml`, `agent-packages/CATALOG.md` | Include the admin fork's reconciliation, project, Quick Changes, report, comparison, and pilot workflows in the course design package. |
| `lib/tools/cb_enter_token.py` | Require owner-only permissions before the editor fallback opens the token file and remind users to set an expiration date. |
| `lib/tools/cb_init.py` | Add flat installation into a specified course folder using the local checkout. |
| `lib/tools/cb_flatten.py`, `lib/tools/merge_cleanup.py` | Install from local `main`, use the compact constitution, honor the optional skill choice, preserve course guidance during merges, and enforce the pilot toolbox freeze. |
| `lib/tools/cb_update.py` | Route flat updates through the local-source installer, including approved pilot fixes, and honor the optional Canvas token check setting. List the fork's skills in `SKILLS` so nested installs link them. |
| `lib/tools/export_imscc.py` | Use the shared token, verify the cartridge, and record the source course and export for the archive checklist. |
| `lib/tools/canvas_sync.py` | Reconcile before sending course content, scope targeted conflicts, support reviewed overwrites, and check mirror equality for project milestones. Provide single-attempt reviewed body writes for multi-course changes and distinguish confirmed updates in the log. Since 2.37.1, one target rule (`_matches_update_target`, built on upstream's whole-name matching, #816) serves both updates and reconciliation. |
| `lib/tools/grade_guardian.py`, `lib/tools/README.md` | Register the multi-course tool as an approval-gated Canvas writer. Keep it out of automatic mode: a change across several courses always asks. |
| `lib/tools/course_agents_md.py` | Nested course folders also get the compact course rules (`scaffold/COURSE_AGENTS.md`). |
| `distribution/manifest.yaml` | Ship `knowledge/course_lifecycle.md` and `knowledge/course_operations.md`, which the compact course rules link to. |
| `agent-packages/course-design/manifest.yaml` | Declare the fork's skills and tools, each with a one-sentence summary, skill and Canvas route. |
| `lib/tests/test_course_constitution_704.py`, `lib/tests/test_course_agents_md_705.py`, `lib/tests/test_cb_init.py`, `lib/tests/test_cb_update.py`, `lib/tests/test_canvas_route_814.py` | Expect the compact course rules, the fork's skills, and the multi-course tool's route. |
| `lib/tools/canvas_course_guard.py` | Refuse course-content writes to confirmed Blueprint children and require each pilot Canvas write to use the target course's own folder. One-student interventions and incomplete course checks follow upstream behavior. |
| `lib/tests/test_accommodation_guard.py` | Verify that an allowed one-student intervention names the Blueprint child course in its advisory. |
| `lib/tests/test_cb_flatten.py` | Verify local installation, local updates and refusal of network sources. |
| `lib/tests/test_canvas_course_guard.py` | Cover the fork's refusal of course-content writes to confirmed Blueprint children and upstream's handling of incomplete Blueprint checks. |
| `lib/tests/test_canvas_retry.py`, `lib/tests/test_update_flag.py`, `lib/tests/test_tools_declare_write_flags_585.py`, `lib/tests/data/canvas_writer_other_flags_585.txt` | Keep the retry and write-gate checks in step with reconciliation, including the read-only milestone check, and distinguish successful updates from attempts in the log. |
| `lib/tests/test_retired_glossary_words.py` | Recognize the prescribed `Canvas Course Repos` folder name in the vocabulary check. |
| `lib/tests/test_cb_enter_token.py` | Verify that the editor fallback stops when the token file cannot be made owner-only. |
| `pyproject.toml`, `uv.lock`, `plugin.json` | Record the local release version. |
