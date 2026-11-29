# Assistant latency — November 29, 2026

Targets for `POST /v2/ai/query` (SSE), measured from the client:

| Metric | Target |
|---|---|
| Suggestions on screen (`candidates` event) | p50 ≤ 1 s, p95 ≤ 2 s |
| First explanation text after the suggestions | p50 ≤ 1.5 s, p95 ≤ 3 s |
| Full answer (`final` event) | p95 ≤ 5 s |

## Harness

`python -m tests.eval.latency --requests 50 --cold 3 --max-cost-usd 2`
(from `backend/`) starts the real app under uvicorn on 127.0.0.1 via
`tests.eval.latency_server`, with a SQLite audit store, the seeded F76 tool
fixture and models from the environment. Production's database and daily
assistant budget are never used. Requests cycle through the 40 F76 benchmark
inputs. The client records first byte, first `candidates`, first explanation
text (`claim` or `partial`) and `final`; the server writes preflight, per-node
and per-model-call timings joined on the query ID. Cold samples start a fresh
process each and send one request right after `/health` answers. Warm samples
reuse one process after one unrecorded warm-up request.

Limits: seeded tools are in memory, so tool and database time is lower than in
production (production logged `recommend_next` at 636 ms; the fixture takes
about 100 ms). In the fixture, transition facts are treated as stored, as in
the production corpus; otherwise recommendations carry no fact IDs and the
`candidates` event never fires. Each run is one sample of 50 requests from one
home connection, so differences under about 10% are noise.

## Baseline (`main` at `7a95f1f`, Haiku 5.5 + Sonnet 5.5)

Warm, 50 requests (13 deterministic fallbacks, 2 by-design clarifications):

| Client metric | n | p50 | p95 |
|---|---:|---:|---:|
| First byte | 50 | 0.02 s | 0.11 s |
| Suggestions | 30 | 1.44 s | 3.64 s |
| Explanation text after suggestions | 30 | 3.80 s | 5.83 s |
| Full answer | 50 | 5.03 s | 8.63 s |

Server: intent call p50 1.04 s / p95 2.10 s; explanation calls (69 for 48
requests, so 21 repairs) p50 2.64 s / p95 4.19 s; the explain node p50 3.64 s
/ p95 6.63 s; time outside every node p50 32 ms. The explanation arrived in
one piece when the explain node finished. Cost: $1.27 for 51 requests. Raw
rows: [`baseline.json`](assistant-latency-2026-11-29/baseline.json).

An earlier run created a new `httpx.Client` per request; on Windows that
added ~0.3 s (loading the certificate bundle) to every client-side number
before the request was sent (curl saw the first byte in 9 ms). The harness
now reuses one client, as a browser reuses its connection.

## Cold start

A cold process paid a lazy import of `langchain_anthropic` and the Anthropic
SDK inside its first assistant request (`-X importtime`: about 4 s for
`anthropic` on this machine under load, mostly hundreds of beta type
modules). The 3-request cold sample of an earlier run spent 4.3 s of a 4.4 s
first byte outside every workflow node.

### Change 1: import the model client at start-up

`preload_model_client()` (called from `app.main` when `ANTHROPIC_API_KEY` is
set) imports `langchain_anthropic` before the server serves. Compared with
an invalid API key, so model calls failed at once (unbilled 401s) and only
the start-up path was timed; 5 fresh processes per row, machine shared with
other heavy jobs:

| Client import | Start-up to ready | First byte after ready | Spawn to final |
|---|---:|---:|---:|
| Lazy, in the first request (before) | 6.4 s | 6.0 s | 13.6 s |
| Background thread, query at once | 6.7 s | 6.1 s | 13.7 s |
| Background thread, 6 s idle first | 5.8 s | 0.6 s | 7.5 s |
| At start-up (after) | 8.8 s | 0.34 s | 10.0 s |

Importing at start-up shortens a cold assistant request by ~3.6 s end to
end, and the first byte no longer waits for the import. The cost: every cold
start of the API, for any route, takes ~2.5 s longer before it serves. A
background thread avoids that cost but only helps an instance that stayed up
for several seconds before its first assistant query. Warm requests are
unaffected.

## The unaccounted production time

The production request (8.9 s total, 0.24 s first byte, ~3.5 s not covered
by model or tool timings) could not be traced here: Vercel runtime logs were
not readable from this session. Locally, a warm process loses only ~40 ms
outside nodes, and the httpx client for each model is already cached across
requests (`langchain_anthropic._get_default_httpx_client` is an `lru_cache`).
The largest in-code cost that matches the gap is the lazy SDK import above,
paid by the first assistant request on any instance, including one kept warm
by other API routes. Not measured here and still possible in production:
`NullPool` opens a new Supabase connection per session (preflight and stream
each use one), and the audit write before the `final` event.
