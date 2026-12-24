"""Run the real app with the scripted model instead of a provider (UI checks only):

    python -m tests.fake_server

Any API key of 8+ characters works, and no provider is contacted during a run.
Use the key "fail-ratelimit" to see the rate-limit recovery screen.
"""

import os

import uvicorn

from app import jobs
from app.main import app
from tests.fake_model import DOCUMENT, FakeModel, happy_script, save


class RateLimitError(Exception):
    pass


def fake_chat_model(_provider: str, _model: str, api_key: str) -> FakeModel:
    script = happy_script()
    if api_key == "fail-ratelimit":
        script[1] = {**save(DOCUMENT), "fail": RateLimitError("429 rate limit reached"), "chars": 420}
    return FakeModel(script=script, delay=0.05)


if __name__ == "__main__":
    jobs.build_chat_model = fake_chat_model
    uvicorn.run(app, host="127.0.0.1", port=int(os.getenv("PORT") or 8000))
