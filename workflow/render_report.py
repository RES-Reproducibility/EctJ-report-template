#!/usr/bin/env python3
"""Render a replicator's submission zip into a Quarto report (qmd -> HTML + PDF).

Examples
--------
    python3 workflow/render_report.py EctJ-2026-1234-R1-submission.zip
    python3 workflow/render_report.py sub.zip -o reports/ --to html,typst
    python3 workflow/render_report.py sub.zip --set ds_exemption=true             # Data-Editor-only boxes
    python3 workflow/render_report.py sub.zip --no-render                         # just write the .qmd

Output goes to <outdir>/<MS>-<ROUND>/ :  <MS>-<ROUND>-report.qmd, .html, .pdf, img/, report.json
The PDF is produced with Typst, which embeds its own fonts, so it looks the same everywhere.
Only the Python standard library and Quarto are required.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SAFE_IMG = re.compile(r"^[A-Za-z0-9._-]+\.png$")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
MAX_IMG_BYTES = 25 * 1024 * 1024


# ---------------------------------------------------------------- escaping
_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]<>#|$~^@])")


def esc(s):
    """Escape a single-line, plain-text value for inline Markdown."""
    return _MD_SPECIAL.sub(r"\\\1", " ".join(str(s or "").split()))


def md(s):
    """Free text that replicators may write in Markdown: keep it, but neutralise
    Quarto shortcodes (which could read files at render time)."""
    s = str(s or "").replace("\r\n", "\n").strip()
    return s.replace("{{<", "{{{<").replace(">}}", ">}}}")


def codeblock(s):
    s = str(s or "").replace("\r\n", "\n").rstrip()
    longest = max((len(m) for m in re.findall(r"`+", s)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}\n{s}\n{fence}"


def indent(text, n):
    pad = " " * n
    return "\n".join(pad + l if l.strip() else "" for l in text.split("\n"))


def tick(v):
    return "[x]" if v else "[ ]"


# ---------------------------------------------------------------- data availability codes
STATEMENTS = {
    ("A",): "The data and codes for this paper are available on the Journal repository. They were checked for their ability to reproduce the results presented in the paper.",
    ("S",): "The authors were granted an exemption to publish their data because access to the data is restricted. However, the authors provided a simulated or synthetic dataset that allowed the Journal to run their codes. The synthetic/simulated data and codes are available on the Journal repository. They were checked for their ability to generate all tables and figures in the paper, however, the synthetic/simulated data are not designed to reproduce the same results.",
    ("N",): "The authors were granted an exemption to publish their data because access to the data is restricted. In the package README it is clearly indicated which results have not been checked by the Journal.",
    ("T",): "The authors were granted an exemption to publish their data because access to the data is restricted. However, the authors provided the Journal with temporary access to the data, which allowed the Journal to run their codes. The codes are available on the Journal repository. The data and codes were checked for their ability to reproduce the results presented in the paper.",
    ("A", "T"): "The data and codes for this paper are available on the Journal repository. They were checked for their ability to reproduce the results presented in the paper. The authors were granted an exemption to publish parts of their data because access to these data is restricted. However, the authors provided the Journal with temporary access to the data, which enabled the Journal to run their codes. The codes for the parts subject to exemption are also available on the Journal repository. The restricted access data and these codes were also checked for their ability to reproduce the results presented in the paper.",
    ("A", "S"): "The data and codes for this paper are available on the Journal repository. They were checked for their ability to reproduce the results presented in the paper. The authors were granted an exemption to publish parts of their data because access to these data is restricted. However, the authors provided a simulated or synthetic dataset that allowed the Journal to run their codes. The synthetic/simulated data and the codes for the parts subject to exemption are also available on the Journal repository. They were checked for their ability to generate all tables and figures in the paper, however the synthetic/simulated data are not designed to reproduce the same results.",
    ("A", "S", "T"): "The data and codes for this paper are available on the Journal website. They were checked for their ability to reproduce the results presented in the paper. The author was granted an exemption to publish parts of their data because access to these data is restricted. However, the author provided the Journal with temporary access to some of the data, and a simulated or synthetic dataset for the others, which allowed the Journal to run their codes. The synthetic/simulated data and the codes for the parts subject to exemption are also available on the Journal website. They were checked for their ability to generate the tables and figures presented in the paper, however the synthetic/simulated data are not designed to reproduce the same results.",
}
MODIFIERS = {
    "P": "Given the highly demanding nature of the algorithms, the reproducibility checks were run on a simplified version of the code, which is also available on the Journal repository.",
    "P2": "Given the highly demanding nature of the algorithms, the reproducibility checks were performed on a subset of results only. Those are clearly indicated in the accompanying README file of the replication package.",
}
BASE_FLAGS = [("A", "ds_available"), ("S", "ds_synthetic"), ("T", "ds_temporary"), ("N", "ds_notavailable")]


def availability(a):
    """Return (code, statement, warnings) from the answers."""
    warn = []
    if a.get("ds_simulations"):
        base = ()
    else:
        base = tuple(c for c, k in BASE_FLAGS if a.get(k))
    mods = [m for m, k in [("P", "check_simplified"), ("P2", "check_subset")] if a.get(k)]
    code = "; ".join(list(base) + mods)
    if a.get("ds_simulations"):
        warn.append("The paper only includes simulations: there is no standard statement; choose the code by hand.")
        return code, "", warn
    if not base:
        warn.append("No data provision box (A/T/S/N) is ticked.")
        return code, "", warn
    if set(base) & {"S", "T", "N"} and not a.get("ds_exemption"):
        warn.append("S, T or N is ticked but no data exemption is recorded: "
                    "pass --set ds_exemption=true if one was granted.")
    stmt = STATEMENTS.get(base)
    if stmt is None:
        warn.append(f"No standard statement for the combination '{'; '.join(base)}'; write it by hand.")
        return code, "", warn
    return code, " ".join([stmt] + [MODIFIERS[m] for m in mods]), warn


def migrate_answers(a):
    """Map answers from submissions made with older templates (v2.1 and earlier) to the current ids."""
    a = dict(a)
    if "ds_available" not in a and "ds_observational" not in a:
        if a.get("ds_empirical"):
            a["ds_available"] = a["ds_observational"] = True
        if a.get("ds_experimental") and (a.get("ds_exp_raw") or a.get("ds_exp_nonprop")):
            a["ds_available"] = True
            for old, new in [("ds_exp_raw", "ds_empirical_raw"), ("ds_exp_nonprop", "ds_empirical_nonprop")]:
                if old in a and new not in a:
                    a[new] = a[old]
                    if a.get(old + "__why"):
                        a.setdefault(new + "__why", a[old + "__why"])
    if "ds_synthetic_exemption" in a and "ds_exemption" not in a:
        a["ds_exemption"] = a["ds_synthetic_exemption"]
    return a


# ---------------------------------------------------------------- rendering
class Renderer:
    def __init__(self, schema, answers, images, show_code=True):
        self.schema, self.a, self.images, self.show_code = schema, answers, images, show_code

    def img(self, ref, width=None):
        f = ref.get("file", "")
        if f not in self.images:
            return f"*[missing image {esc(f)}]*"
        cap = esc(ref.get("caption", ""))
        attr = f"{{width={width}}}" if width else ""
        return f"![{cap}](img/{f}){attr}"

    def items(self, items, depth=0):
        """Render a list of schema items. depth>0 means we are inside a checklist item."""
        out, texts = [], []

        def flush_texts():
            if texts:
                out.append("\n".join(f"{i}. {t}" for i, t in enumerate(texts, 1)))
                texts.clear()

        for it in items:
            if it.get("omit_from_report") or (it.get("hide_if") and self.a.get(it["hide_if"])):
                continue
            t = it["type"]
            if t != "text":
                flush_texts()
            if t == "heading":
                out.append("### " + it["text"])
            elif t == "note":
                out.append(it["text"])
            elif t == "text":
                texts.append(f"{it['label']}: {esc(self.a.get(it['id'], ''))}")
            elif t == "check":
                out.append(self.check(it))
            elif t == "textarea":
                out.append(self.textarea(it))
            elif t == "choice":
                out.append(self.choice(it))
            elif t == "table":
                out.append(self.table(it))
            elif t == "images":
                out.append(self.image_list(it))
            elif t == "discrepancies":
                out.append(self.discrepancies(it))
        flush_texts()
        return "\n\n".join(x for x in out if x)

    def check(self, it):
        line = f"- {tick(self.a.get(it['id']))} {it['label']}"
        parts = [line]
        if it.get("note"):
            parts.append(indent(it["note"], 4))
        why = str(self.a.get(it["id"] + "__why") or "").strip()
        if it.get("explain_if_unchecked") and why and not self.a.get(it["id"]):
            parts.append(indent("*Comment:* " + md(why), 4))
        if it.get("children") and self.a.get(it["id"]):   # sub-items only when ticked, as in the form
            parts.append(indent(self.items(it["children"], 1), 4))
        return "\n\n".join(parts)

    def textarea(self, it):
        v = self.a.get(it["id"], "")
        if not str(v).strip():
            return ""
        body = codeblock(v) if it.get("code") else md(v)
        if it.get("hide_label_in_report"):
            return body
        return f"**{it['label']}**\n\n{body}"

    def choice(self, it):
        v = self.a.get(it["id"])
        parts = []
        if not it.get("hide_label_in_report"):
            parts.append(it["label"])
        parts.append("\n".join(f"- {tick(v == o)} {o}" for o in it["options"]))
        fu = it.get("followup")
        if fu and v == fu["when"]:
            body = self.items(fu["items"])
            parts.append(body or "*No further details were provided.*")
        return "\n\n".join(parts)

    def table(self, it):
        rows = [r for r in (self.a.get(it["id"]) or []) if any(str(x).strip() for x in r.values())]
        if not rows:
            return ""
        cols = it["columns"]
        head = "| " + " | ".join(c["label"] for c in cols) + " |"
        sep = "|" + "|".join("---" for _ in cols) + "|"
        body = ["| " + " | ".join(esc(r.get(c["id"], "")) for c in cols) + " |" for r in rows]
        return f"{it['label']}:\n\n" + "\n".join([head, sep] + body)

    def image_list(self, it):
        refs = self.a.get(it["id"]) or []
        if not refs:
            return ""
        return "\n\n".join(self.img(r) for r in refs)

    def side(self, title, imgs, text):
        parts = [f"**{title}**"]
        parts += [self.img(r) for r in imgs or []]
        if str(text or "").strip():
            parts.append(codeblock(text))
        if len(parts) == 1:
            parts.append("*Nothing provided.*")
        return "::: {}\n" + "\n\n".join(parts) + "\n:::"

    def discrepancies(self, it):
        ds = self.a.get(it["id"]) or []
        out = []
        for i, d in enumerate(ds, 1):
            target = esc(d.get("target")) or "(unspecified)"
            block = [f"### Discrepancy {i}: {target}"]
            block.append(":::: {layout-ncol=2}\n"
                         + self.side("Original (paper)", d.get("original_images"), d.get("original_text")) + "\n\n"
                         + self.side("Replication", d.get("replicated_images"), d.get("replicated_text"))
                         + "\n::::")
            if str(d.get("comment", "")).strip():
                block.append("**Comment:** " + md(d["comment"]))
            out.append("\n\n".join(block))
        return "\n\n".join(out)

    def ident(self, sec):
        rows = [it for it in sec["items"] if it["type"] == "text" and not it.get("omit_from_report")]
        lines = ["| | |", "|---|---|"]
        lines += [f"| **{it['label']}** | {esc(self.a.get(it['id'], ''))} |" for it in rows]
        return "\n".join(lines)

    def availability_section(self):
        code, stmt, _ = availability(self.a)
        parts = ["## Data Availability", f"**Code:** {esc(code) or '*none*'}"]
        if stmt:
            parts.append("> " + stmt)
        else:
            parts.append("*No standard statement applies; the Data Editor will write one.*")
        return "\n\n".join(parts)

    def document(self):
        a, s = self.a, self.schema
        sub = " · ".join(x for x in [esc(a.get("ms_number")), esc(a.get("round"))] if x)
        front = f"""---
title: "{s['title']}"
subtitle: "{sub}"
date: today
date-format: long
format:
  html:
    toc: true
    embed-resources: true
    title-block-banner: "#EBA900"
    title-block-banner-color: "#000000"
  typst:
    papersize: a4
    margin:
      x: 2.2cm
      y: 2.2cm
---
"""
        body = ["![](img/banner.png){width=100%}"]
        for sec in s["sections"]:
            content = self.ident(sec) if sec["id"] == "ident" else self.items(sec["items"])
            if not content.strip():
                continue
            body.append(f"## {sec['title']}\n\n{content}")
            if sec["id"] == "ident" and self.show_code:
                body.append(self.availability_section())
        body.append(f"---\n\n[EctJ reporting template: {s['template_version']}]{{.smaller}}")
        return front + "\n" + "\n\n".join(body) + "\n"


# ---------------------------------------------------------------- io
def read_submission(zpath, imgdir):
    with zipfile.ZipFile(zpath) as z:
        report = json.loads(z.read("report.json").decode("utf-8"))
        images = set()
        for info in z.infolist():
            if not info.filename.startswith("images/"):
                continue
            name = info.filename[len("images/"):]
            if not SAFE_IMG.match(name) or info.file_size > MAX_IMG_BYTES:
                print(f"  skipping unexpected file {info.filename!r}", file=sys.stderr)
                continue
            data = z.read(info)
            if not data.startswith(PNG_MAGIC):
                print(f"  skipping {name}: not a PNG", file=sys.stderr)
                continue
            (imgdir / name).write_bytes(data)
            images.add(name)
    return report, images


def parse_set(pairs):
    out = {}
    for p in pairs or []:
        k, _, v = p.partition("=")
        out[k] = {"true": True, "false": False}.get(v.lower(), v)
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("submission", type=Path, help="Submission zip downloaded from the form")
    p.add_argument("-o", "--outdir", type=Path, default=Path("reports"), help="Parent output directory (default ./reports)")
    p.add_argument("--to", default="html,typst", help="Quarto formats (default html,typst)")
    p.add_argument("--set", action="append", metavar="ID=VALUE", help="Override/add an answer, e.g. ds_exemption=true")
    p.add_argument("--no-render", action="store_true", help="Write the .qmd but do not call quarto")
    p.add_argument("--no-code", action="store_true", help="Leave the Data Availability code and statement out of the report")
    a = p.parse_args(argv)

    schema = json.loads((HERE / "schema.json").read_text(encoding="utf-8"))

    with zipfile.ZipFile(a.submission) as z:
        rep0 = json.loads(z.read("report.json").decode("utf-8"))
    answers = rep0.get("answers", {})
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", rep0.get("case_id") or
                  "-".join(x for x in [answers.get("ms_number", "report"), answers.get("round", "")] if x))
    outdir = a.outdir / base
    imgdir = outdir / "img"
    imgdir.mkdir(parents=True, exist_ok=True)

    report, images = read_submission(a.submission, imgdir)
    if report.get("template_version") != schema["template_version"]:
        print(f"  note: submission made with template {report.get('template_version')}, "
              f"rendering with {schema['template_version']}", file=sys.stderr)
    answers = migrate_answers(report.get("answers", {}))
    answers.update(parse_set(a.set))
    code, stmt, warns = availability(answers)
    print(f"Data availability code: {code or '(none)'}")
    for w in warns:
        print(f"  warning: {w}", file=sys.stderr)

    shutil.copyfile(REPO / "img" / "banner.png", imgdir / "banner.png")
    (outdir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    # Machine-readable summary, e.g. for RES.jl to fill in the tracking sheet.
    summary = {
        "case_id": report.get("case_id") or base,
        "template_version": report.get("template_version"),
        "replicator": answers.get("replicator", ""),
        "software": answers.get("setup_software", ""),
        "runs": answers.get("runs", ""),
        "reproduces": answers.get("reproduces", ""),
        "data_availability_code": code,
        "data_availability_statement": stmt,
        "warnings": warns,
        "basename": f"{base}-report",
    }
    (outdir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    qmd = outdir / f"{base}-report.qmd"
    qmd.write_text(Renderer(schema, answers, images, show_code=not a.no_code).document(), encoding="utf-8")
    print(f"Wrote {qmd}")

    if a.no_render:
        return 0
    r = subprocess.run(["quarto", "render", qmd.name, "--to", a.to], cwd=outdir)
    if r.returncode:
        return r.returncode
    for f in sorted(outdir.glob(f"{base}-report.*")):
        if f.suffix in (".html", ".pdf", ".docx"):
            print(f"Rendered {f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
