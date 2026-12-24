"""Server limits, each overridable with an environment variable of the same name."""

import os


def _int(name: str, default: int) -> int:
    return int(os.getenv(name) or default)


# Agent runs
MAX_CONCURRENT_JOBS = _int("MAX_CONCURRENT_JOBS", 3)
MAX_QUEUED_JOBS = _int("MAX_QUEUED_JOBS", 10)
MAX_ACTIVE_JOBS_PER_IP = _int("MAX_ACTIVE_JOBS_PER_IP", 2)
MAX_JOB_SECONDS = _int("MAX_JOB_SECONDS", 600)

# New runs allowed per client IP within the window
RATE_LIMIT_RUNS = _int("RATE_LIMIT_RUNS", 10)
RATE_LIMIT_WINDOW_SECONDS = _int("RATE_LIMIT_WINDOW_SECONDS", 600)

# Finished jobs and their documents are deleted after this long
JOB_TTL_SECONDS = _int("JOB_TTL_SECONDS", 3600)

# 4000 characters of JSON-escaped emoji is ~48 kB, so valid requests always fit
MAX_BODY_BYTES = _int("MAX_BODY_BYTES", 64 * 1024)

# Comma-separated origins. "*" is safe for this API (no cookies, no sessions),
# but it lets any website call the server.
ALLOWED_ORIGINS = [o.strip().rstrip("/") for o in os.getenv("ALLOWED_ORIGINS", "*").split(",") if o.strip()]

# Header holding the real client IP. Only set this when a proxy in front of the
# app always overwrites the header, otherwise clients can fake it. Render sits
# behind Cloudflare, which does overwrite CF-Connecting-IP; X-Forwarded-For is
# only appended to, so its first entry can be forged.
CLIENT_IP_HEADER = os.getenv("CLIENT_IP_HEADER", "cf-connecting-ip" if os.getenv("RENDER") else "")
