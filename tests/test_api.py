import threading
import time

import pytest

from app import config, docgen, jobs, main
from tests.conftest import API_KEY, BODY, docx_text, run, start, wait
from tests.fake_model import DOCUMENT, happy_script, save


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


# ---------------------------------------------------------------- documents


def test_run_and_download(client):
    job = run(client)
    assert job["status"] == "completed", job["error"]
    response = client.get(job["result"]["download_url"])
    assert response.status_code == 200
    assert "support-chatbot-proposal" in response.headers["content-disposition"]
    assert response.headers["cache-control"] == "no-store"
    assert "[Client name]" in docx_text(response.content)
    assert API_KEY not in str(job)


def test_same_title_does_not_overwrite_another_users_document(client, use_model):
    """Regression: files were named title + date, so the second job replaced the first."""
    results = []
    for owner in ("Alice", "Bob"):
        document = {**DOCUMENT, "sections": [{"heading": "Private", "paragraphs": [f"Written for {owner}."]}]}
        use_model(happy_script(document))
        results.append(run(client)["result"])
    assert results[0]["filename"] == results[1]["filename"]
    assert results[0]["download_url"] != results[1]["download_url"]
    first, second = (docx_text(client.get(r["download_url"]).content) for r in results)
    assert "Written for Alice." in first and "Written for Bob." not in first
    assert "Written for Bob." in second


def test_documents_cannot_be_guessed(client):
    """Regression: /download/<title>-<date>.docx was open to anyone."""
    first, second = run(client), run(client)
    file_id = first["result"]["download_url"].rsplit("/", 1)[1]
    assert len(first["id"]) >= 32 and len(file_id) == 32
    assert client.get(f"/download/{first['result']['filename']}").status_code == 404
    for path in (
        f"/api/jobs/{second['id']}/files/{file_id}",  # right file, wrong job
        f"/api/jobs/{first['id']}/files/{first['result']['filename']}",
        f"/api/jobs/{first['id']}/files/..%2F..%2Fapp%2Fmain.py",
        f"/api/jobs/{first['id']}/files/%C3%A9",
        f"/api/jobs/unknown/files/{file_id}",
    ):
        assert client.get(path).status_code == 404, path


def test_expired_jobs_and_files_are_deleted(client):
    """Regression: generated files were never deleted."""
    job_id = start(client)
    result = wait(client, job_id)["result"]
    job = jobs.get_job(job_id)
    assert job.path.is_file()
    jobs.cleanup()
    assert job.path.is_file()  # not old enough yet

    job.finished_at -= config.JOB_TTL_SECONDS
    assert client.get(result["download_url"]).status_code == 404
    jobs.cleanup()
    assert not job.path.exists() and jobs._jobs == {}


def test_cleanup_removes_files_left_by_a_restart_only(monkeypatch):
    monkeypatch.setattr(config, "JOB_TTL_SECONDS", 0)
    docgen.OUTPUT_DIR.mkdir()
    orphan, unrelated = docgen.OUTPUT_DIR / f"{'a' * 32}.docx", docgen.OUTPUT_DIR / "my-notes.docx"
    orphan.touch()
    unrelated.touch()
    jobs.cleanup()
    assert not orphan.exists() and unrelated.exists()


# ------------------------------------------------------------------- limits


@pytest.fixture
def blocked_runs(monkeypatch):
    """Runs that start but do not finish until the test ends."""
    release = threading.Event()

    def blocked(*_args, **_kwargs):
        release.wait(10)
        raise RuntimeError("released")

    monkeypatch.setattr(jobs, "run_agent_job", blocked)
    yield
    release.set()


def test_rate_limit_per_ip(client, monkeypatch):
    """Regression: 40 rapid jobs were all accepted."""
    monkeypatch.setattr(main.run_limiter, "limit", 2)
    monkeypatch.setattr(config, "MAX_ACTIVE_JOBS_PER_IP", 99)
    monkeypatch.setattr(config, "CLIENT_IP_HEADER", "cf-connecting-ip")
    visitor, other = {"CF-Connecting-IP": "203.0.113.5"}, {"CF-Connecting-IP": "203.0.113.6"}
    for _ in range(2):
        assert client.post("/agent", json=BODY, headers=visitor).status_code == 200
    refused = client.post("/agent", json=BODY, headers=visitor)
    assert refused.status_code == 429 and int(refused.headers["retry-after"]) > 0
    assert client.post("/agent", json=BODY, headers=other).status_code == 200


def test_forged_forwarding_headers_do_not_dodge_the_limit(client, monkeypatch):
    monkeypatch.setattr(main.run_limiter, "limit", 1)
    codes = [
        client.post("/agent", json=BODY, headers={"X-Forwarded-For": ip, "CF-Connecting-IP": ip}).status_code
        for ip in ("198.51.100.1", "198.51.100.2")
    ]
    assert codes == [200, 429]


def test_ipv6_visitors_are_limited_by_network(client, monkeypatch):
    monkeypatch.setattr(main.run_limiter, "limit", 1)
    monkeypatch.setattr(config, "CLIENT_IP_HEADER", "cf-connecting-ip")
    codes = [
        client.post("/agent", json=BODY, headers={"CF-Connecting-IP": ip}).status_code
        for ip in ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9")
    ]
    assert codes == [200, 429]


def test_active_runs_per_visitor_are_capped(client, blocked_runs):
    for _ in range(config.MAX_ACTIVE_JOBS_PER_IP):
        start(client)
    refused = client.post("/agent", json=BODY)
    assert refused.status_code == 503 and "already" in refused.json()["detail"]


def test_concurrency_and_queue_are_capped(client, blocked_runs, monkeypatch):
    monkeypatch.setattr(config, "MAX_CONCURRENT_JOBS", 1)
    monkeypatch.setattr(config, "MAX_QUEUED_JOBS", 2)
    monkeypatch.setattr(config, "MAX_ACTIVE_JOBS_PER_IP", 99)
    monkeypatch.setattr(jobs, "_slots", threading.BoundedSemaphore(1))
    ids = [start(client) for _ in range(3)]
    time.sleep(0.2)
    assert sorted(client.get(f"/api/jobs/{i}").json()["status"] for i in ids) == ["queued", "queued", "running"]
    refused = client.post("/agent", json=BODY)
    assert refused.status_code == 503 and refused.headers["retry-after"] == "60"


@pytest.mark.parametrize("chunked", [False, True])
def test_oversized_bodies_are_refused(client, chunked):
    data = b"x" * (config.MAX_BODY_BYTES + 1)
    response = client.post(
        "/agent", content=iter([data[:100], data[100:]]) if chunked else data, headers={"Origin": "https://a.example"},
    )
    assert response.status_code == 413
    assert response.headers["access-control-allow-origin"] == "*"  # or the browser hides the message


def test_longest_valid_request_fits(client):
    assert client.post("/agent", json={**BODY, "request": "\U0001f600" * 4000}).status_code == 200


# --------------------------------------------------------- errors and models


def test_retired_model_gets_a_clear_message(client):
    response = client.post("/agent", json={**BODY, "model": "llama-3.3-70b-versatile"})
    assert response.status_code == 400
    assert "retired" in response.json()["detail"] and "openai/gpt-oss-120b" in response.json()["detail"]


@pytest.mark.parametrize(("message", "error_type"), [
    ("Error code: 429 - rate limit reached", "rate_limit"),
    ("Error code: 401 - invalid api key", "auth"),
    ("Error code: 400 - model_decommissioned", "model_unavailable"),
    ("Error code: 404 - model_not_found", "model_unavailable"),
    ("something else", "unknown"),
])
def test_provider_errors_are_classified(client, use_model, message, error_type):
    use_model([RuntimeError(message)])
    job = run(client)
    assert (job["status"], job["error_type"], job["result"]) == ("failed", error_type, None)
    if error_type == "model_unavailable":
        assert "Choose another model" in job["error"]


def test_interrupted_run_offers_the_partial_document(client, use_model):
    use_model([{**save(DOCUMENT), "fail": RuntimeError("429 rate limit"), "chars": 420}])
    job = run(client)
    assert job["status"] == "failed" and job["result"]["partial"] is True
    assert client.get(job["result"]["download_url"]).status_code == 200


def test_api_key_is_redacted_from_errors_and_logs(client, use_model, caplog):
    use_model([RuntimeError(f"bad key {API_KEY}")])
    job = run(client)
    assert "[api key]" in job["error"]
    assert API_KEY not in str(job) and API_KEY not in caplog.text


def test_validation_errors_are_readable_and_do_not_echo_the_key(client):
    response = client.post("/agent", json={**BODY, "request": "   short   "})
    assert response.status_code == 422
    assert response.json()["detail"].startswith("request: ")
    assert API_KEY not in response.text
    assert client.post("/agent", json={**BODY, "api_key": 5}).status_code == 422
    assert client.post("/agent", content=b"not json").status_code == 422


def test_unknown_job(client):
    assert client.get("/api/jobs/nope").status_code == 404


def test_catalog_comes_from_providers(client):
    catalog = client.get("/api/models").json()["providers"]
    assert set(catalog) == {"openai", "anthropic", "groq", "openrouter"}
    assert catalog["groq"][0]["id"] == "openai/gpt-oss-120b"


def test_cors_allows_the_frontend_without_credentials(client):
    response = client.options("/agent", headers={
        "Origin": "https://docs.example", "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    })
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-credentials" not in response.headers
