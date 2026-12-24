"""Builds the final polished Word (.docx) document with python-docx."""

import re
from datetime import date
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_COLOR_INDEX
from docx.shared import Inches, Pt, RGBColor
from docx.text.paragraph import Paragraph

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "outputs"
ACCENT = RGBColor(0x1F, 0x4E, 0x79)  # corporate dark blue
GREY = RGBColor(0x59, 0x59, 0x59)

AI_NOTICE = "AI-generated draft. Check every fact and figure before you use it."
HIGHLIGHT_NOTICE = "Highlighted text marks details you need to fill in and sample figures you need to replace."

# "[Client name]" but not a "[1]" style reference
_PLACEHOLDER = re.compile(r"\[[A-Za-z][^\[\]\n]{1,80}\]")
_SAMPLE_FIGURE = re.compile(r"\(sample figures?\)", re.IGNORECASE)
_MARKED = re.compile(f"({_PLACEHOLDER.pattern}|{_SAMPLE_FIGURE.pattern})", re.IGNORECASE)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:60] or "document"


def document_filename(title: str) -> str:
    """The name the user sees on download (never used as a path on the server)."""
    return f"{_slugify(title)}-{date.today():%Y%m%d}.docx"


def _all_text(ctx: dict) -> str:
    parts = [ctx["title"], ctx["audience"], *ctx.get("assumptions", [])]
    for section in ctx.get("sections", []):
        parts += [section["heading"], *section.get("paragraphs", []), *section.get("bullets", [])]
    return "\n".join([*parts, *ctx.get("facts", [])])


def find_placeholders(ctx: dict) -> list[str]:
    """Unique [placeholders] in reading order — what the user still has to supply."""
    return list(dict.fromkeys(_PLACEHOLDER.findall(_all_text(ctx))))


def has_sample_figures(ctx: dict) -> bool:
    return bool(_SAMPLE_FIGURE.search(_all_text(ctx)))


def _add_marked_text(paragraph: Paragraph, text: str) -> None:
    """Add text, highlighting placeholders and sample figures so nobody misses them."""
    for i, part in enumerate(_MARKED.split(text)):
        if part:
            run = paragraph.add_run(part)
            if i % 2:  # re.split puts the captured matches at odd positions
                run.font.highlight_color = WD_COLOR_INDEX.YELLOW


def _style_headings(doc: Document) -> None:
    for level, size in (("Heading 1", 15), ("Heading 2", 12)):
        style = doc.styles[level]
        style.font.color.rgb = ACCENT
        style.font.size = Pt(size)


def build_docx(ctx: dict, path: Path) -> None:
    """Render the agent's context (title, assumptions, sections) into a .docx."""
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    _style_headings(doc)
    doc.core_properties.title = ctx["title"][:255]
    doc.core_properties.author = "Docsmith"
    doc.core_properties.comments = ctx.get("notice", AI_NOTICE)

    # --- cover block
    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run(ctx["title"])
    run.font.size = Pt(24)
    run.font.bold = True
    run.font.color.rgb = ACCENT

    subtitle = doc.add_paragraph()
    subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = subtitle.add_run(
        f"{ctx['document_type']}  |  Audience: {ctx['audience']}  |  {date.today():%d %B %Y}"
    )
    run.font.size = Pt(10)
    run.font.color.rgb = GREY

    notice = ctx.get("notice", AI_NOTICE)
    if find_placeholders(ctx) or has_sample_figures(ctx):
        notice = f"{notice} {HIGHLIGHT_NOTICE}"
    meta = doc.add_paragraph()
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = meta.add_run(notice)
    run.font.size = Pt(9)
    run.font.italic = True
    run.font.color.rgb = GREY

    # --- assumptions the agent made (transparency for the reader)
    if ctx.get("assumptions"):
        doc.add_heading("Assumptions", level=2)
        for assumption in ctx["assumptions"]:
            _add_marked_text(doc.add_paragraph(style="List Bullet"), assumption)

    # --- body sections
    for section in ctx.get("sections", []):
        doc.add_heading(section["heading"], level=1)
        for paragraph in section.get("paragraphs", []):
            _add_marked_text(doc.add_paragraph(), paragraph)
        for bullet in section.get("bullets", []):
            _add_marked_text(doc.add_paragraph(style="List Bullet"), bullet)

    # --- supporting data table
    if ctx.get("facts"):
        doc.add_heading("Appendix: Key Data Points", level=1)
        table = doc.add_table(rows=1, cols=2)
        table.style = "Light Grid Accent 1"
        header = table.rows[0].cells
        header[0].text, header[1].text = "#", "Data point"
        for i, fact in enumerate(ctx["facts"], start=1):
            row = table.add_row().cells
            row[0].text = str(i)
            _add_marked_text(row[1].paragraphs[0], fact)
        # Word reads the cell widths, other programs the column widths
        for column, width in zip(table.columns, (Inches(0.5), Inches(5.5)), strict=True):
            column.width = width
            for cell in column.cells:
                cell.width = width

    doc.save(path)
