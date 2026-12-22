#!/usr/bin/env python3
"""Generate a pre-filled report form (a single HTML file) for one replication package.

Examples
--------
    python3 workflow/prefill.py --ms EctJ-2026-1234 --round R1 \
        --authors "Jane Doe, John Roe" --title "A Paper About Things" \
        --replicator "A. Replicator"

    # Second round: start from the replicator's R1 submission
    python3 workflow/prefill.py --ms EctJ-2026-1234 --round R2 \
        --authors "Jane Doe, John Roe" --title "A Paper About Things" \
        --previous EctJ-2026-1234-R1-submission.zip

The output (default: forms/<MS>-<ROUND>-form.html) is sent to the replicator.
They open it in any modern browser, fill it in, and click "Download submission".
Only the Python standard library is required.
"""
import argparse
import datetime as dt
import json
import re
import sys
import zipfile
from pathlib import Path

from render_report import migrate_answers

HERE = Path(__file__).resolve().parent


def script_json(obj):
    """JSON that is safe to embed inside a <script> element."""
    s = json.dumps(obj, ensure_ascii=False)
    return s.replace("</", "<\\/").replace("<!--", "<\\!--")


def walk_items(items):
    for it in items:
        yield it
        yield from walk_items(it.get("children", []))
        yield from walk_items(it.get("followup", {}).get("items", []))


def short(s, n=300):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def lead(label):
    """'Label' -> 'Label: ', but no colon after a label that ends in ? or :"""
    return label + (" " if label.rstrip().endswith(("?", ":")) else ": ")


def previous_issues(schema, a):
    """Problems recorded in the previous round, as short Markdown lines, so the
    replicator can check that each one is fixed. Only what was visible in the
    previous form counts (ticked parents, follow-ups of the chosen option)."""
    out = []

    def walk(items):
        for it in items:
            if it.get("editor_only") or (it.get("hide_if") and a.get(it["hide_if"])):
                continue
            t, v = it["type"], a.get(it.get("id", ""))
            if t == "check":
                if it.get("explain_if_unchecked") and not v:
                    why = short(a.get(it["id"] + "__why"))
                    out.append("Not ticked: " + it["label"] + (f" ({why})" if why else ""))
                if v and it.get("children"):
                    walk(it["children"])
            elif t == "choice":
                fu = it.get("followup")
                if fu and v == fu["when"]:
                    out.append(f"{it['label']} **{v}**")
                    walk(fu["items"])
            elif t == "textarea" and not it.get("code") and str(v or "").strip():
                out.append(lead(it["label"]) + short(v))
            elif t == "table":
                rows = [r for r in (v or []) if any(str(x).strip() for x in r.values())]
                if rows:
                    first = it["columns"][0]["id"]
                    out.append(lead(it["label"]) + "; ".join(short(r.get(first), 80) for r in rows))
            elif t == "discrepancies":
                for d in v or []:
                    c = short(d.get("comment"))
                    out.append("Discrepancy: " + (short(d.get("target"), 80) or "(unspecified)") + (f" ({c})" if c else ""))

    for sec in schema["sections"]:
        walk(sec["items"])
    return out


def load_previous(path, schema):
    """Read a submission zip. Only answers marked carry_over in the schema (the
    computational setup) are copied into the new form; everything else starts
    empty, and the problems raised in that round are listed for checking."""
    with zipfile.ZipFile(path) as z:
        report = json.loads(z.read("report.json").decode("utf-8"))
    answers = migrate_answers(report.get("answers", {}))
    carry = {it["id"] for sec in schema["sections"] for it in walk_items(sec["items"]) if it.get("carry_over")}
    return {
        "round": answers.get("round"),
        "answers": {k: v for k, v in answers.items() if k in carry},
        "images": {},
        "issues": previous_issues(schema, answers),
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--ms", required=True, help="Manuscript number")
    p.add_argument("--round", default="R1", help="Round, e.g. R1, R2 (default R1)")
    p.add_argument("--authors", default="", help="Author list as it should appear in the report")
    p.add_argument("--title", default="", help="Paper title")
    p.add_argument("--replicator", default="", help="Replicator name (optional; they can fill it in)")
    p.add_argument("--case-id", default="", help="Case id, e.g. Lastname-20250972-R1: names the form, the submission zip and the report")
    p.add_argument("--previous", type=Path, help="Submission zip from the previous round, to pre-fill answers")
    p.add_argument("-o", "--output", type=Path, help="Output HTML path")
    a = p.parse_args(argv)

    schema = json.loads((HERE / "schema.json").read_text(encoding="utf-8"))
    template = (HERE / "form-template.html").read_text(encoding="utf-8")

    prefill = {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "case_id": a.case_id or None,
        "values": {k: v for k, v in {
            "ms_number": a.ms, "round": a.round, "authors": a.authors,
            "title": a.title, "replicator": a.replicator,
        }.items() if v},
    }
    if a.previous:
        prefill["previous"] = load_previous(a.previous, schema)

    html = (template
            .replace("__SCHEMA__", script_json(schema), 1)
            .replace("__PREFILL__", script_json(prefill), 1))

    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", a.case_id or f"{a.ms}-{a.round}")
    out = a.output or Path("forms") / f"{safe}-form.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    print(f"Wrote {out}")


if __name__ == "__main__":
    sys.exit(main())
