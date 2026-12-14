# Course design guide

## What the guide controls

The course guide lives in Canvas Files at `course_design/agents.md` and is mirrored
to the course folder. Treat that local copy as read-only. It controls course-specific
visual styling, layout and voice. It does not authorize changes to course settings,
due dates, grades, or content. The shared BYU-Idaho rules live beside it as
`course_design/BYUI-BASE-AGENTS.md`.

Precedence is: toolbox safety rules, accessibility, shared base rules, then the
course guide for look, layout and voice. Settings and content rules in the guide
are reminders for the instructor and are not styling checks.

## Optional structured block

Guide generators may add this block immediately after the opening introduction.
The checker recognizes only this marked YAML block; when it is absent, it reads
the existing palette tables, heading pattern examples, content-width mentions,
HTML code examples, and human-judgment statements.

````markdown
<!-- course-design-guide -->
```yaml
palette:
  primary: "#2f3a4a"
  secondary:
    hex: "#7a7a7a"
    use: "large text only"
heading_styles:
  h2:
    - "background: #2f3a4a; color: #ffffff; text-align: center"
  h3:
    - "color: #7a7a7a"
content_width: "1000px"
components:
  - H2 heading
  - Table
human_judgments:
  - "The page looks like the current page side by side"
reminders:
  - "Never change due dates"
```
````

`palette` values can be a hex string or a mapping with a `hex` key. A heading level
can have one style string or a list of accepted style strings. The checker also
accepts heading styles from the “As written to the course” list and copy-ready HTML
blocks. It accepts the CSS listed under “Content width” on the outer wrapper div.
It includes colors from these heading examples and copy-ready HTML blocks. `components`
names the approved component patterns; include their copy-ready HTML code blocks in
the guide so the checker can compare each styled element with any pattern. Human
judgments are reported as **REVIEW BY EYE**, never treated as an automated failure.

The checker recognizes CSS font sizes in `px`, `pt`, `em` and `rem`. For `min()` and
`calc()` expressions it uses a readable fixed lower bound when one can be determined.
It checks contrast against the element's background or the nearest background set
by an ancestor. If neither sets a background, it uses Canvas white (`#ffffff`).
If a specified color or background cannot be evaluated, it reports a warning.

Shared base rules are downloaded beside the course guide. Until those rules provide
a structured block for measurable checks, reports say: “base rules downloaded; no
automatic checks.”

## Check levels

- **BLOCK:** DesignPLUS, `kl_` or theme classes; scripts; contrast below 4.5:1 for
  normal text or 3:1 for large text; missing image alt text; table header cells
  without `scope`; skipped heading levels. Fix these before updating Canvas.
- **WARN:** colors outside the guide palette, heading styles or component patterns
  that do not match, and content width that differs from the guide. The instructor
  acknowledges warnings when approving an update.
- **REVIEW BY EYE:** visual judgments such as side-by-side similarity.

Without a course guide, run the BLOCK checks and state that course-specific checks
were skipped. The checker is advisory for human judgment;
it does not replace the institution's accessibility review.
