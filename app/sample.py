"""The prepared sample run that visitors can watch without an API key.

No model is involved: the text and the steps below were written by hand. The
.docx is rendered by the same code as real runs (app.docgen). Both files are
static so the sample works while the server is still waking up. Regenerate them
after changing this file or app/docgen.py:

    python -m app.sample
"""

import json
from pathlib import Path

from app import docgen

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "frontend" / "public" / "sample"
DOCX_NAME = "docsmith-sample-proposal.docx"

DOCUMENT = {
    "title": "Proposal: AI Customer Support Assistant",
    "document_type": "Business Proposal",
    "audience": "Leadership team, online retail",
    "notice": "Prepared sample. Written by hand to show the format, not produced by a live AI run.",
    "assumptions": [
        "The client is a mid-sized online retailer that already offers email and chat support.",
        "Order and delivery data can be read from the existing shop system.",
        "Figures marked as sample figures are illustrations and must be replaced with real data.",
    ],
    "sections": [
        {
            "heading": "Summary",
            "paragraphs": [
                "[Client name] receives many repeat questions about orders, deliveries and returns. "
                "This proposal describes an AI support assistant that answers those questions at any hour "
                "and passes everything else to the support team with the full conversation attached.",
                "We suggest starting with a small pilot on one channel, so the results can be measured "
                "before a wider rollout.",
            ],
            "bullets": [],
        },
        {
            "heading": "What the assistant will do",
            "paragraphs": ["The first version covers the requests that are frequent and low in risk:"],
            "bullets": [
                "Report order status and expected delivery dates",
                "Explain the return and refund policy, and start a return",
                "Answer product questions from the existing catalogue",
                "Hand over to a person on request, or whenever it is not confident",
            ],
        },
        {
            "heading": "Plan and timeline",
            "paragraphs": ["Work starts on [Start date] and runs in three phases:"],
            "bullets": [
                "Phase 1: review past tickets and agree on the questions to cover, 2 weeks (sample figure)",
                "Phase 2: build, connect to the shop system and test with staff, 4 weeks (sample figure)",
                "Phase 3: pilot with a share of visitors, then review the results, 4 weeks (sample figure)",
            ],
        },
        {
            "heading": "Expected results",
            "paragraphs": [
                "The pilot is a success if the assistant resolves 40% (sample figure) of repeat questions "
                "without staff help and customer satisfaction does not fall. Both are measured against "
                "a baseline taken before launch.",
            ],
            "bullets": [],
        },
        {
            "heading": "Risks and how we handle them",
            "paragraphs": [],
            "bullets": [
                "Wrong answers: the assistant only uses approved content and says when it does not know",
                "Privacy: it reads the order data it needs and stores no payment details",
                "Low use: the entry point and wording are tested during the pilot",
            ],
        },
        {
            "heading": "Investment and next steps",
            "paragraphs": [
                "The fixed price for the pilot is [Pilot price]. Running costs depend on the number of "
                "conversations and are reported monthly.",
                "To go ahead, please confirm the pilot channel and name a contact in the support team.",
            ],
            "bullets": [],
        },
    ],
    "facts": [
        "Current monthly support tickets: [Ticket volume]",
        "Pilot target: 40% of repeat questions resolved without staff help (sample figure)",
    ],
}

TASKS = [
    "Decide the document type and audience",
    "List assumptions and missing details",
    "Write the six sections",
    "Create the Word document",
]


def _plan(done: int) -> list[dict]:
    states = ["completed"] * done + ["in_progress"] + ["pending"] * len(TASKS)
    return [{"content": task, "status": state} for task, state in zip(TASKS, states, strict=False)]


def _draft_text() -> str:
    blocks = [DOCUMENT["title"]]
    for section in DOCUMENT["sections"]:
        lines = [section["heading"], *section["paragraphs"], *(f"• {b}" for b in section["bullets"])]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def build_run() -> dict:
    """The steps the UI replays: [{at, kind, payload}], with the same kinds as a real run."""
    steps = [
        {"at": 0.0, "kind": "event", "payload": "Prepared sample started — no AI model is running"},
        {"at": 0.6, "kind": "todos", "payload": _plan(0)},
        {"at": 1.8, "kind": "todos", "payload": _plan(1)},
        {"at": 3.0, "kind": "todos", "payload": _plan(2)},
    ]
    at = 3.2
    draft = _draft_text()
    for i in range(0, len(draft), 30):
        steps.append({"at": round(at, 2), "kind": "stream", "payload": draft[i : i + 30]})
        at += 0.1
    steps += [
        {"at": round(at, 2), "kind": "todos", "payload": _plan(3)},
        {"at": round(at + 0.2, 2), "kind": "event", "payload": "Calling tool: save_word_document"},
        {"at": round(at + 1.0, 2), "kind": "todos", "payload": _plan(4)},
        {"at": round(at + 1.0, 2), "kind": "event", "payload": "Sample finished"},
    ]
    return {
        "request": "Create a business proposal for offering an AI-powered customer support chatbot "
                   "to a mid-sized online retail company.",
        "steps": steps,
        "result": {
            "filename": DOCX_NAME,
            "title": DOCUMENT["title"],
            "document_type": DOCUMENT["document_type"],
            "assumptions": DOCUMENT["assumptions"],
            "placeholders": docgen.find_placeholders(DOCUMENT),
            "has_sample_figures": docgen.has_sample_figures(DOCUMENT),
            "summary": "A six-section proposal with a phased pilot. Missing details are left as "
                       "highlighted placeholders instead of being made up.",
            "download_url": f"/sample/{DOCX_NAME}",
        },
    }


if __name__ == "__main__":
    docgen.build_docx(DOCUMENT, SAMPLE_DIR / DOCX_NAME)
    (SAMPLE_DIR / "run.json").write_text(
        json.dumps(build_run(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    print(f"Wrote {SAMPLE_DIR}")
