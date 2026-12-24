# Docsmith — Autonomous Document Agent (v2, Deep Agents)

An autonomous AI agent built on **LangChain Deep Agents**: you describe
a document in natural language, the agent **writes its own task plan**, executes it,
and delivers a polished **Microsoft Word (.docx)** file — through a polished animated
web UI (React + Tailwind + Framer Motion).

**Bring your own key, choose any model:**

| Provider   | Type        | Models offered                                      |
|------------|-------------|-----------------------------------------------------|
| Groq       | Free tier   | GPT-OSS 120B (default), GPT-OSS 20B, Qwen3.8 27B    |
| OpenRouter | Free + paid | live catalog, limited to models that can call tools |
| OpenAI     | Paid        | GPT-6 Luna, GPT-6.2 Sol, GPT-6.3 Astra              |
| Anthropic  | Paid        | Claude Sonnet 5.6, Claude Haiku 5.5, Claude Opus 5.6 |

The list lives in `app/providers.py`, together with models that providers have shut down.
Choosing one of those gives a clear message and a suggested replacement.

**No key?** Choose **Watch a sample run**. It replays a prepared example, is labelled as
such, and gives you a real Word file made by the same code. No AI model is involved.

The OpenRouter catalog is fetched **live** from its public API and can be filtered to free
models.

## Architecture

```
Browser (React + Framer Motion UI)
   │  POST /agent {request, provider, model, api_key}   ← key used once, never stored
   │  GET  /api/jobs/{id}   (poll: live todos, events, result)
   ▼
FastAPI (app/main.py) ── app/jobs.py (background jobs, in-memory store)
   ▼
LangChain Deep Agent (app/agent.py)
   ├─ write_todos        ← built-in planning tool: the agent's own TODO list
   ├─ virtual filesystem ← built-in drafting space
   └─ save_word_document ← our tool → python-docx renderer (app/docgen.py)
   ▼
app/providers.py ── ChatOpenAI / ChatAnthropic / ChatGroq / ChatOpenAI(OpenRouter)
                    (max_retries=2 → automatic backoff on 429/5xx)
```

Key production behaviors:
- **BYOK security** — the API key travels with one request, builds the model client,
  and is never persisted or logged by the server. The browser forgets it when the page
  closes, unless you tick **Remember on this device**.
- **Private documents** — job and file ids are random, a file can only be downloaded through
  its own job, and jobs and files are deleted an hour after the run ends. There are no
  accounts: anyone who has a job's full link can open it until then.
- **Honest drafts** — the agent is told to use only facts from your request. Missing details
  become highlighted `[placeholders]` and illustrative numbers are marked "(sample figure)".
  A model can still get this wrong, so every document says it is an AI draft to be checked.
- **Limits** — runs per visitor, parallel and queued runs, run time and request size are
  capped (see [Settings](#settings)).
- **Cold starts** — free hosting sleeps when idle. The page shows that the server is waking
  up and connects by itself.
- **Async jobs** — agent runs take 15–90s, so the API returns a `job_id` instantly
  and the UI polls; the server stays responsive.
- **Live agent transparency** — the UI streams the agent's self-written TODO list
  (with per-task status), tool calls, assumptions, timing, and the document text
  itself token-by-token as the model writes it ("Live draft" pane).
- **Error handling & recovery** — invalid keys/models fail as a clean job error;
  malformed tool JSON is bounced back to the model to self-correct; if the agent
  forgets to call the docx tool, a recovery path builds the document from its answer.
- **Rate-limit survival (free tiers)** — if the provider dies mid-run (e.g. Groq
  free-tier 429), the truncated document JSON is repaired from the live token
  stream into a partial `.docx` the user can download, and the UI shows a
  dedicated "API limit reached — use a premium key" screen instead of a raw error.

## Run it

Needs Python 3.12 and Node.js 22.

```bash
# backend
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# frontend (only needed once, or after UI changes)
cd frontend && npm ci && npm run build && cd ..

# start
uvicorn app.main:app --port 8000
```

Or with Docker (the server runs as a non-root user):

```bash
docker build -t docsmith . && docker run --rm -p 8000:8000 docsmith
```

Open **http://localhost:8000** — pick a provider, paste your key, choose a model
(toggle "Free models only" for OpenRouter), and run one of the sample prompts.

For UI development with hot reload: `cd frontend && npm run dev` (proxies to :8000).

## API

```bash
curl -s http://localhost:8000/agent -H "Content-Type: application/json" -d '{
  "request": "Create a business proposal for an AI chatbot for a retail company.",
  "provider": "openrouter",
  "model": "nvidia/nemotron-3-super-120b-a12b:free",
  "api_key": "sk-or-..."
}'
# -> {"job_id": "...", "poll_url": "/api/jobs/..."}

curl -s http://localhost:8000/api/jobs/<job_id>          # todos, events, result
curl -s "http://localhost:8000/api/models?free_only=true" # live model catalog
curl -sOJ "http://localhost:8000<download_url>"           # result.download_url of the job
```

## Settings

All optional, set as environment variables on the server:

| Variable | Default | Meaning |
|----------|---------|---------|
| `RATE_LIMIT_RUNS` / `RATE_LIMIT_WINDOW_SECONDS` | 10 / 600 | new runs per visitor in that time |
| `MAX_ACTIVE_JOBS_PER_IP` | 2 | unfinished runs per visitor |
| `MAX_CONCURRENT_JOBS` / `MAX_QUEUED_JOBS` | 3 / 10 | runs at once, and waiting |
| `MAX_JOB_SECONDS` | 600 | a run is stopped after this |
| `JOB_TTL_SECONDS` | 3600 | when finished jobs and files are deleted |
| `MAX_BODY_BYTES` | 65536 | largest request |
| `ALLOWED_ORIGINS` | `*` | websites allowed to call the API, comma-separated |
| `CLIENT_IP_HEADER` | `cf-connecting-ip` on Render, else none | header with the visitor's address; set it only behind a proxy that always overwrites it |

The frontend needs `VITE_API_URL` at build time when it is hosted separately
(`frontend/.env.example`).

Jobs and limits are kept in memory, so run **one** server process. A restart ends running
jobs and forgets finished ones.

## Tests

```bash
pip install -r requirements-dev.txt
pytest                                  # a scripted model, no network and no key
ruff check app tests
cd frontend && npm run lint && npm test

python -m tests.fake_server             # the real app with the scripted model, for UI checks
python -m app.sample                    # rebuild the sample after changing its text or docgen
```

## Project layout

| Path               | Responsibility                                              |
|--------------------|-------------------------------------------------------------|
| `app/main.py`      | FastAPI routes, validation, CORS, static UI serving         |
| `app/agent.py`     | Deep agent: system prompt, docx tool, stream → live events  |
| `app/providers.py` | Provider registry + live OpenRouter catalog (cached)        |
| `app/jobs.py`      | Background job execution + in-memory job store              |
| `app/docgen.py`    | Word document rendering (python-docx)                       |
| `app/limits.py`    | Visitor address, rate limit, request size                   |
| `app/config.py`    | Settings and their defaults                                 |
| `app/sample.py`    | The prepared sample run                                     |
| `frontend/`        | React + TypeScript + Tailwind v4 + Framer Motion UI         |
