from docx import Document
from docx.enum.text import WD_COLOR_INDEX

from app import docgen
from tests.conftest import docx_text
from tests.fake_model import DOCUMENT


def test_placeholders_and_sample_figures_are_highlighted(tmp_path):
    path = tmp_path / "doc.docx"
    docgen.build_docx(DOCUMENT, path)
    document = Document(path)
    cell_paragraphs = [p for t in document.tables for r in t.rows for c in r.cells for p in c.paragraphs]
    highlighted = [
        run.text
        for paragraph in [*document.paragraphs, *cell_paragraphs]
        for run in paragraph.runs
        if run.font.highlight_color == WD_COLOR_INDEX.YELLOW
    ]
    assert highlighted == ["[Client name]", "(sample figure)", "[Start date]"]


def test_number_column_of_the_appendix_is_narrow(tmp_path):
    path = tmp_path / "doc.docx"
    docgen.build_docx(DOCUMENT, path)
    for row in Document(path).tables[0].rows:
        number, text = row.cells
        assert number.width * 5 < text.width


def test_every_document_says_it_is_an_ai_draft(tmp_path):
    path = tmp_path / "doc.docx"
    plain = {**DOCUMENT, "sections": [{"heading": "H", "paragraphs": ["See [1] and [2]."]}], "facts": []}
    docgen.build_docx(plain, path)
    text = docx_text(path.read_bytes())
    assert docgen.AI_NOTICE in text
    assert docgen.HIGHLIGHT_NOTICE not in text  # "[1]" is a reference, not a placeholder


def test_filename_is_safe():
    assert docgen.document_filename("../../etc/passwd").startswith("etc-passwd-")
    assert docgen.document_filename("日本語").startswith("document-")
