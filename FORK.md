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
| `AGENTS.md` | Add the marked admin fork rules for toolbox and course-folder work. |
| `knowledge/glossary.md` | Define the admin fork in the shared toolkit vocabulary. |
| `lib/tools/cb_init.py` | Add flat installation into a specified course folder using the local checkout. |
| `lib/tools/cb_flatten.py` | Clone and update the local fork's `main`, ignore course settings and Canvas metadata, and create a course-ID-only settings stub. |
| `lib/tools/cb_update.py` | Route flat updates through the local-source installer and honor the optional Canvas token check setting. |
| `lib/tools/canvas_course_guard.py` | Refuse writes to Blueprint children, including per-student changes, and refuse writes when Canvas cannot verify the destination. |
| `lib/tests/test_accommodation_guard.py` | Verify that a one-student change is refused for a Blueprint child. |
| `lib/tests/test_cb_flatten.py` | Verify local installation, local updates and refusal of network sources. |
| `lib/tests/test_canvas_course_guard.py` | Cover refusals when Blueprint status is unknown or a caller requests an exception. |
| `pyproject.toml`, `uv.lock`, `plugin.json` | Record the local release version for the fork's flat install and update workflow. |
