export type ModelInfo = { id: string; name: string; free: boolean };
export type Catalog = Record<string, ModelInfo[]>;
export type Todo = { content: string; status: "pending" | "in_progress" | "completed" };
export type JobEvent = { at: number; text: string };
export type JobResult = {
  filename: string;
  title: string;
  document_type: string;
  assumptions: string[];
  placeholders: string[];
  has_sample_figures: boolean;
  summary: string;
  download_url: string;
  expires_in_minutes?: number;
  partial?: boolean;
};
export type Job = {
  id: string;
  provider: string;
  model: string;
  status: "queued" | "running" | "completed" | "failed";
  todos: Todo[];
  events: JobEvent[];
  stream_text: string;
  result: JobResult | null;
  error: string | null;
  error_type: "rate_limit" | "auth" | "model_unavailable" | "lost" | "unknown" | null;
  elapsed_seconds: number;
  sample?: boolean; // the prepared replay, never a real run
};
export type SampleRun = {
  request: string;
  steps: (
    | { at: number; kind: "event" | "stream"; payload: string }
    | { at: number; kind: "todos"; payload: Todo[] }
  )[];
  result: JobResult;
};

// Set VITE_API_URL when the frontend (Vercel) and backend (Render) are
// deployed separately. Left blank, calls stay relative — used for local dev
// (Vite proxy) and the fallback where FastAPI serves the built frontend itself.
const API_BASE = import.meta.env.VITE_API_URL ?? "";

const WAKING_AFTER_MS = 2500; // slower than this means the server was asleep
const WAKE_LIMIT_MS = 180_000;
const POLL_MS = 800;
const MAX_POLL_FAILURES = 10;

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

export const downloadHref = (job: Job) =>
  job.sample ? job.result!.download_url : `${API_BASE}${job.result!.download_url}`;

export const newJob = (fields: Partial<Job>): Job => ({
  id: "", provider: "", model: "", status: "queued", todos: [], events: [], stream_text: "",
  result: null, error: null, error_type: null, elapsed_seconds: 0, ...fields,
});

/** Wait for the server to answer. Free hosting sleeps when idle, so the first
 * answer can take over a minute; `onWaking` fires once it is clearly slow. */
export async function wakeServer(onWaking: () => void): Promise<boolean> {
  const started = Date.now();
  const timer = setTimeout(onWaking, WAKING_AFTER_MS);
  try {
    while (Date.now() - started < WAKE_LIMIT_MS) {
      try {
        const res = await fetch(`${API_BASE}/health`, { cache: "no-store", signal: AbortSignal.timeout(100_000) });
        if (res.ok && (await res.json()).status === "ok") return true;
      } catch {
        // connection refused or a gateway error page: still starting
      }
      await sleep(3000);
    }
    return false;
  } finally {
    clearTimeout(timer);
  }
}

export async function fetchCatalog(): Promise<Catalog> {
  const res = await fetch(`${API_BASE}/api/models`, { signal: AbortSignal.timeout(30_000) });
  if (!res.ok) throw new Error(`Could not load the model list (${res.status}).`);
  return (await res.json()).providers;
}

export async function createJob(body: { request: string; provider: string; model: string; api_key: string }) {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/agent`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error("Could not reach the server. Check your connection and try again.");
  }
  if (!res.ok) {
    const detail = await res.json().catch(() => null);
    throw new Error(typeof detail?.detail === "string" ? detail.detail : `Request failed (${res.status})`);
  }
  return (await res.json()).job_id as string;
}

/** Poll until the run ends or `signal` aborts. Short network drops are ignored. */
export async function followJob(id: string, signal: AbortSignal, onUpdate: (job: Job) => void, onLost: () => void) {
  let failures = 0;
  while (!signal.aborted) {
    await sleep(POLL_MS);
    try {
      const res = await fetch(`${API_BASE}/api/jobs/${id}`, { signal: AbortSignal.timeout(20_000) });
      if (signal.aborted) return;
      if (res.status === 404) return onLost(); // the server restarted
      if (!res.ok) throw new Error(`status ${res.status}`);
      const job: Job = await res.json();
      if (signal.aborted) return;
      failures = 0;
      onUpdate(job);
      if (job.status === "completed" || job.status === "failed") return;
    } catch {
      if (++failures >= MAX_POLL_FAILURES) return signal.aborted ? undefined : onLost();
      await sleep(1500);
    }
  }
}

/* ------------------------------------------------------- prepared sample */

export async function fetchSample(): Promise<SampleRun> {
  const res = await fetch("/sample/run.json");
  if (!res.ok) throw new Error("Could not load the sample.");
  return res.json();
}

/** The sample as it looks `elapsed` seconds into the replay. */
export function sampleAt(run: SampleRun, elapsed: number): Job {
  const length = run.steps[run.steps.length - 1].at;
  const job = newJob({ status: "running", sample: true, elapsed_seconds: Math.round(Math.min(elapsed, length) * 10) / 10 });
  for (const step of run.steps) {
    if (step.at > elapsed) return job;
    if (step.kind === "todos") job.todos = step.payload;
    else if (step.kind === "stream") job.stream_text += step.payload;
    else job.events.push({ at: step.at, text: step.payload });
  }
  return { ...job, status: "completed", result: run.result };
}
