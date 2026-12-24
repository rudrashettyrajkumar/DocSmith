"""The real deep agent driven by the scripted model."""

import json
import time

import pytest

from app import agent
from app.agent import AgentInterrupted, run_agent_job
from tests.conftest import docx_text
from tests.fake_model import DOCUMENT, FakeModel, happy_script, save, todos

REQUEST = "Write a proposal for a support chatbot."


@pytest.fixture
def run_agent(tmp_path):
    events = []

    def run(script, seconds=60, **kwargs):
        model = FakeModel(script=script, seen=[], **kwargs)
        path = tmp_path / "out.docx"
        result = run_agent_job(model, REQUEST, lambda *e: events.append(e), path, time.monotonic() + seconds)
        return result, model

    run.events = events
    run.path = tmp_path / "out.docx"
    return run


def test_full_run_plans_streams_and_saves(run_agent):
    result, _ = run_agent(happy_script())
    assert result["title"] == DOCUMENT["title"]
    assert result["partial"] is False
    assert result["placeholders"] == ["[Client name]", "[Start date]"]
    assert result["has_sample_figures"] is True

    todo_updates = [payload for kind, payload in run_agent.events if kind == "todos"]
    assert todo_updates[0][0]["status"] == "in_progress"
    assert all(t["status"] == "completed" for t in todo_updates[-1])
    streamed = "".join(payload for kind, payload in run_agent.events if kind == "stream")
    assert "support" in streamed.lower() and "Decide the document type" not in streamed
    logged = [payload for kind, payload in run_agent.events if kind == "event"]
    assert logged == ["Calling tool: save_word_document"]
    assert "Hand over to a person" in docx_text(run_agent.path.read_bytes())


def test_model_only_sees_the_tools_it_needs(run_agent):
    """Regression: framework tools used ~6K tokens per call, close to Groq's free 8K per minute."""
    _, model = run_agent(happy_script())
    tools, messages = model.seen[0]
    assert {t["function"]["name"] for t in tools} == {"write_todos", "save_word_document"}
    overhead = len(json.dumps(tools)) + sum(len(str(m.content)) for m in messages)
    assert overhead < 6000  # characters, roughly 1.5K tokens


def test_prompt_forbids_silent_invention():
    """Regression: the prompt told the model to "Invent realistic mock facts and figures"."""
    assert "invent realistic" not in agent.SYSTEM_PROMPT.lower()
    assert "(sample figure)" in agent.SYSTEM_PROMPT
    assert "[Client name]" in agent.SYSTEM_PROMPT


def test_invalid_json_is_sent_back_and_retried(run_agent):
    result, _ = run_agent([save("{not json"), save(DOCUMENT), {"text": "Done."}])
    assert result["title"] == DOCUMENT["title"]
    assert any("Tool error" in str(payload) for _, payload in run_agent.events)


@pytest.mark.parametrize(("document", "expected"), [
    ({"title": "T", "sections": [{"paragraphs": "one string", "bullets": None}]}, "\none string"),
    ({"title": "T", "sections": [{"heading": None}, "junk"], "assumptions": "just one"}, "\njust one\nSection"),
    ({"title": "T", "sections": [{"heading": "H"}], "facts": [{"name": "Cost", "value": 5}]}, "Cost: 5"),
    ({"title": "Bad\x00", "sections": [{"heading": "H\x0b", "paragraphs": ["a\x07b", 42]}]}, "H\nab\n42"),
])
def test_sloppy_model_json_still_renders(run_agent, document, expected):
    result, _ = run_agent([save(document), {"text": "Done."}])
    assert result["partial"] is False
    assert expected in docx_text(run_agent.path.read_bytes())


def test_prose_answer_without_the_tool_becomes_a_document(run_agent):
    result, _ = run_agent([{"text": "First part.\n\nSecond part."}])
    text = docx_text(run_agent.path.read_bytes())
    assert "First part." in text and "Second part." in text
    assert "recovery path" in result["assumptions"][0]


def test_empty_answer_is_a_failure_not_an_empty_document(run_agent):
    with pytest.raises(RuntimeError, match="no document"):
        run_agent([{"text": ""}])
    assert not run_agent.path.exists()


def test_failure_mid_document_recovers_a_partial_draft(run_agent):
    step = {**save(DOCUMENT), "fail": ConnectionError("dropped"), "chars": 420}
    with pytest.raises(AgentInterrupted) as info:
        run_agent([todos("in_progress", "pending", "pending"), step])
    assert info.value.partial["partial"] is True
    assert info.value.partial["title"] == DOCUMENT["title"]
    assert "interrupted (ConnectionError)" in docx_text(run_agent.path.read_bytes())


def test_failure_during_a_retry_recovers_the_retry(run_agent):
    step = {**save(DOCUMENT), "fail": ConnectionError("dropped"), "chars": 420}
    with pytest.raises(AgentInterrupted) as info:
        run_agent([save("{not json"), step])
    assert info.value.partial["title"] == DOCUMENT["title"]


def test_failure_before_any_text_has_nothing_to_recover(run_agent):
    with pytest.raises(AgentInterrupted) as info:
        run_agent([ConnectionError("dropped")])
    assert info.value.partial is None


def test_failure_after_saving_still_delivers(run_agent):
    result, _ = run_agent([save(DOCUMENT), ConnectionError("dropped")])
    assert result["partial"] is False and run_agent.path.is_file()


def test_run_stops_at_its_deadline(run_agent):
    with pytest.raises(AgentInterrupted) as info:
        run_agent(happy_script(), seconds=0.2, delay=0.05)
    assert isinstance(info.value.original, TimeoutError)
