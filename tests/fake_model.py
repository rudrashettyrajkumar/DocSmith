"""A scripted chat model: streams tool calls and text like a real provider, offline."""

import json
import time
import uuid

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk, ChatResult
from langchain_core.outputs.chat_generation import ChatGeneration
from langchain_core.utils.function_calling import convert_to_openai_tool

DOCUMENT = {
    "title": "Support Chatbot Proposal",
    "document_type": "Business Proposal",
    "audience": "Retail leadership",
    "assumptions": ["The client already has an online help centre."],
    "sections": [
        {
            "heading": "Overview",
            "paragraphs": ["This proposal is for [Client name]. It could save 20 hours a week (sample figure)."],
            "bullets": ["Answer common questions", "Hand over to a person when needed"],
        },
    ],
    "facts": ["Target start: [Start date]"],
}


def todos(*statuses: str) -> dict:
    names = ["Decide the document type", "Write the sections", "Save the document"]
    items = [{"content": n, "status": s} for n, s in zip(names, statuses, strict=True)]
    return {"tool": "write_todos", "args": {"todos": items}}


def save(document: object) -> dict:
    text = document if isinstance(document, str) else json.dumps(document)
    return {"tool": "save_word_document", "args": {"document_json": text}}


def happy_script(document: object = DOCUMENT) -> list:
    return [
        todos("in_progress", "pending", "pending"),
        save(document),
        todos("completed", "completed", "completed"),
        {"text": "I wrote a proposal and left placeholders for the client name and start date."},
    ]


class FakeModel(BaseChatModel):
    """Plays one `script` step per model turn. An Exception step is raised; a step
    with "fail" streams `chars` characters of its arguments and then raises."""

    script: list
    delay: float = 0.0
    seen: list = []  # (tool definitions, messages) of every turn
    tools: list = []

    @property
    def _llm_type(self) -> str:
        return "fake"

    def bind_tools(self, tools, **_kwargs):
        self.tools = [convert_to_openai_tool(t) for t in tools]
        return self

    def _stream(self, messages, stop=None, run_manager=None, **_kwargs):
        step = self.script[len(self.seen)]
        self.seen.append((self.tools, messages))
        if isinstance(step, Exception):
            raise step
        message_id = f"msg-{uuid.uuid4().hex}"

        def emit(**fields):
            time.sleep(self.delay)
            chunk = ChatGenerationChunk(message=AIMessageChunk(id=message_id, **fields))
            if run_manager:
                run_manager.on_llm_new_token(chunk.text, chunk=chunk)
            return chunk

        if "text" in step:
            for word in step["text"].split(" "):
                yield emit(content=word + " ")
            return
        args = json.dumps(step["args"])
        if "fail" in step:
            args = args[: step["chars"]]
        call_id = f"call-{uuid.uuid4().hex}"
        yield emit(content="", tool_call_chunks=[{"name": step["tool"], "args": "", "id": call_id, "index": 0}])
        for i in range(0, len(args), 24):
            yield emit(
                content="",
                tool_call_chunks=[{"name": None, "args": args[i : i + 24], "id": None, "index": 0}],
            )
        if "fail" in step:
            raise step["fail"]

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        chunks = list(self._stream(messages, stop, run_manager, **kwargs))
        message = chunks[0].message
        for chunk in chunks[1:]:
            message += chunk.message
        return ChatResult(generations=[ChatGeneration(message=message)])
