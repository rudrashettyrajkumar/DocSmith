import io
import threading
import time

import pytest
from docx import Document
from fastapi.testclient import TestClient

from app import docgen, jobs, main, providers
from tests.fake_model import FakeModel, happy_script

API_KEY = "sk-test-secret-key"
BODY = {
    "request": "Write a proposal for a support chatbot.",
    "provider": "groq",
    "model": "openai/gpt-oss-120b",
    "api_key": API_KEY,
}


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """Fresh state, a temporary output folder, and no way to reach a real provider."""
    monkeypatch.setattr(docgen, "OUTPUT_DIR", tmp_path / "outputs")
    monkeypatch.setattr(jobs, "_jobs", {})
    monkeypatch.setattr(jobs, "_slots", threading.BoundedSemaphore(3))
    monkeypatch.setattr(jobs, "build_chat_model", lambda *_: FakeModel(script=happy_script(), seen=[]))
    monkeypatch.setattr(providers, "_openrouter_cache", {"refresh_at": 0.0, "models": []})

    def no_network(*_args, **_kwargs):
        raise providers.requests.ConnectionError("tests are offline")

    monkeypatch.setattr(providers.requests, "get", no_network)
    main.run_limiter.reset()


@pytest.fixture
def client():
    with TestClient(main.app) as test_client:
        yield test_client


@pytest.fixture
def use_model(monkeypatch):
    def use(script: list, **kwargs) -> FakeModel:
        model = FakeModel(script=script, seen=[], **kwargs)
        monkeypatch.setattr(jobs, "build_chat_model", lambda *_: model)
        return model

    return use


def start(client, **overrides) -> str:
    response = client.post("/agent", json={**BODY, **overrides})
    assert response.status_code == 200, response.text
    return response.json()["job_id"]


def wait(client, job_id: str) -> dict:
    for _ in range(400):
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("completed", "failed"):
            return job
        time.sleep(0.025)
    raise AssertionError("job did not finish")


def run(client, **overrides) -> dict:
    return wait(client, start(client, **overrides))


def docx_text(content: bytes) -> str:
    document = Document(io.BytesIO(content))
    cells = [cell.text for table in document.tables for row in table.rows for cell in row.cells]
    return "\n".join([p.text for p in document.paragraphs] + cells)
