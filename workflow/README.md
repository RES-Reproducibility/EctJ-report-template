# Form-based report workflow (prototype)

Replicators fill in a pre-filled HTML form instead of editing a docx/odt/qmd.
The Data Editor renders every report centrally from the submitted data, so all
reports look identical.

```
schema.json ──► prefill.py ──► EctJ-2026-0042-R1-form.html ──► (replicator) ──► EctJ-2026-0042-R1-submission.zip
                                                                                          │
                                         EctJ-2026-0042-R1-report.{qmd,html,pdf} ◄── render_report.py
```

Requirements: Python 3 (standard library only) and Quarto (for rendering).
Replicators only need a recent browser (Chrome, Edge, Firefox, Safari).

## 1. Make a form for a package

```bash
python3 workflow/prefill.py --ms EctJ-2026-0042 --round R1 \
    --authors "Ada Lovelace, Charles Babbage" \
    --title "On the Analytical Engine" \
    --replicator "Jane Replicator"          # optional
# -> forms/EctJ-2026-0042-R1-form.html
```

Send that single HTML file to the replicator along with the package.
`--case-id Lastname-20250972-R1` (as RES.jl passes it) names the form, the
replicator's submission zip and the rendered report after the case id instead
of `<MS>-<ROUND>`.

For a **resubmission**, pass the previous round's submission. Only the
computational setup (items marked `carry_over` in the schema) is copied into
the new form; everything else starts empty, so the package is checked afresh.
The problems raised in the previous round (unticked items with their comments,
"No" answers, discrepancies, comments) are listed at the top of the form so the
replicator can check that each one is fixed:

```bash
python3 workflow/prefill.py --ms EctJ-2026-0042 --round R2 ... \
    --previous EctJ-2026-0042-R1-submission.zip
```

## 2. What the replicator does

1. Double-click the HTML file to open it in a browser. It works offline.
2. Fill it in. Work is **autosaved in the browser** as they type, so they can
   close the file and reopen it days later on the same computer and browser.
3. Screenshots: click a box and **paste (Ctrl/Cmd+V)**, drag an image in, or
   choose a file. Discrepancies have side-by-side *Original (paper)* and
   *Replication* boxes; textual output can be pasted instead of or as well as images.
4. Click **Download submission** and email you `<MS>-<ROUND>-submission.zip`.
   *Import…* loads such a zip back into the form, e.g. to continue on another computer.

## 3. Render the report

```bash
python3 workflow/render_report.py EctJ-2026-0042-R1-submission.zip
# -> reports/EctJ-2026-0042-R1/EctJ-2026-0042-R1-report.{qmd,html,pdf}

# Tick Data-Editor-only boxes, or override any answer:
python3 workflow/render_report.py sub.zip --set ds_exemption=true
```

The report opens with a **Data Availability** section: the code (`A`, `S`,
`T`, `N`, combined as e.g. `A; S; T`, plus `P` / `P2` when ticked) and the
matching standard statement. The code is also printed in the terminal, along
with warnings, e.g. when S/T/N is ticked but `ds_exemption` was not set, or when
the combination has no standard statement. `--no-code` leaves the section out.
Submissions made with older forms (template v2.1) are mapped to the new
answers automatically.

The output folder also gets `summary.json` (case id, replicator, software,
whether the package runs and reproduces, data availability code and statement,
warnings), which RES.jl's `ingest_report` uses to find the PDF and print the
code and warnings.

The PDF is made with Typst, which embeds its fonts, so it looks the same on
every machine. The HTML is a single self-contained file. The generated `.qmd`
is kept in case you want to hand-edit before re-rendering
(`quarto render <file>.qmd`).

## Changing the questions

Edit **`schema.json`** only. The form and the renderer both read it.

| type            | form                                     | report                         |
|-----------------|------------------------------------------|--------------------------------|
| `heading`       | sub-heading                              | `###` heading                  |
| `note`          | static Markdown text                     | the same text                  |
| `text`          | one-line input                           | numbered `label: value` list   |
| `textarea`      | multi-line Markdown (`"code": true` → verbatim) | paragraph / code block   |
| `check`         | checkbox; `children` shown when ticked, `note` below | `- [x]` task list  |
| `choice`        | radio buttons; `followup.items` shown when `when` is picked | ticked options + follow-up |
| `table`         | editable rows                            | Markdown table                 |
| `images`        | paste/drop zone with captions            | images                         |
| `discrepancies` | repeatable original-vs-replication cards | side-by-side layout per entry  |

Flags: `required`, `lock_if_prefilled`, `editor_only` (hidden from the
replicator), `omit_from_report`, `hide_label_in_report`, `carry_over` (copied into the
next round's form), `hide_if` (the item
is hidden in the form and left out of the report while the named check box is
ticked), and
`explain_if_unchecked` (on a `check`: an optional "why not?" comment box
appears while it is unticked. It is stored as `<id>__why` and printed under the
unticked item in the report).
Bump `template_version` when you change the schema. The renderer warns if a
submission was made with a different version.

Forms already sent out keep their embedded copy of the schema. Renaming or
removing an `id` means old submissions lose that answer.
