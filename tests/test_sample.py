"""The checked-in sample files must match the code that generates them."""

import json
import re

from app import docgen, sample
from tests.conftest import docx_text


def _without_date(content: bytes) -> str:
    return re.sub(r"\d{2} \w+ \d{4}", "DATE", docx_text(content))


def test_sample_files_are_up_to_date(tmp_path):
    docgen.build_docx(sample.DOCUMENT, tmp_path / "sample.docx")
    expected = _without_date((tmp_path / "sample.docx").read_bytes())
    message = "run: python -m app.sample"
    assert _without_date((sample.SAMPLE_DIR / sample.DOCX_NAME).read_bytes()) == expected, message
    assert json.loads((sample.SAMPLE_DIR / "run.json").read_text(encoding="utf-8")) == sample.build_run(), message


def test_sample_does_not_pretend_to_be_an_ai_run():
    text = docx_text((sample.SAMPLE_DIR / sample.DOCX_NAME).read_bytes())
    assert "not produced by a live AI run" in text
    assert docgen.AI_NOTICE not in text
    assert "no AI model" in sample.build_run()["steps"][0]["payload"]


def test_sample_replay_ends_complete():
    steps = sample.build_run()["steps"]
    assert [s["at"] for s in steps] == sorted(s["at"] for s in steps)
    final_plan = [s["payload"] for s in steps if s["kind"] == "todos"][-1]
    assert all(task["status"] == "completed" for task in final_plan)
    assert steps[-1]["at"] < 20
