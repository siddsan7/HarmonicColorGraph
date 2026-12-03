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

### Change 2: stream the explanation claim by claim

The explanation call now streams. Each claim object is parsed as soon as the
next one starts (or the JSON closes), checked on its own with the existing
`validate_claims`, and sent as an SSE `claim` event (plus a cumulative
`partial` for older clients) only if it passes. Rules:

- A claim that fails validation is dropped and never sent; its codes go into
  `errors` as `explanation_claims_dropped:…`.
- The existing repair call and deterministic fallback run only when no claim
  passed. Previously one invalid claim discarded the whole draft and forced a
  repair.
- If the model call fails after a valid claim was sent, the sent claims are
  kept as the answer and the failure is recorded.
- The final response's claims always equal, in order, the claims streamed.

Warm, 50 requests, $0.91 ([`streaming.json`](assistant-latency-2026-11-29/streaming.json)):

| Client metric | Before p50 / p95 | After p50 / p95 |
|---|---:|---:|
| Suggestions | 1.44 / 3.64 s | 1.41 / 2.47 s |
| Explanation text after suggestions | 3.80 / 5.83 s | 1.53 / 3.05 s |
| First explanation text (from send) | 5.02 / 8.62 s | 3.18 / 6.48 s |
| Full answer | 5.03 / 8.63 s | 4.29 / 6.49 s |

Explanation calls fell from 69 to 49 for 48 requests (repairs 21 → 1) and
deterministic fallbacks from 13 to 3. Validated claims shown rose from 90 to
105; 27 requests had at least one claim dropped (song provenance 15, chord
provenance 12, theory registry 12, figure provenance 3). The first claim
reached the server p50 1.51 s / p95 3.56 s after the explanation call
started. Suggestions did not change by design; their p95 moved with the
run-to-run noise in the intent call.

Quality (F76, 40 cases, seeded tools, one run each): the first streaming run
failed `required_tags` (0.95) on explain-03 and explain-07. Their surviving
model claims lacked the cadence label, where the old all-or-nothing path would
have repaired and then fallen back to the analyzer's registered relationship
claims. Now, in the explain route, a partly invalid draft keeps its valid
model claims and appends the analyzer's validated relationship claims for
relationships those claims do not name. The re-run passed with every metric
equal to `main` (intent match 0.83 in both; all others 1.00), 75 validated
claims instead of 57, and 3 fallbacks instead of 13 (2 are by-design
clarifications). Reports: [`main`](assistant-latency-2026-11-29/f76/main.md),
[`claim streaming`](assistant-latency-2026-11-29/f76/claim-streaming.md). The
latency run above predates this rule, which only adds already-validated
claims after the model's in the explain route.

In the real app behind the Next.js proxy, claims rendered one by one before
the final answer (for one recommend query: suggestions at 2.2 s, claims at
7.9, 8.6 and 9.4 s, final at 9.4 s), so the proxy does not buffer the stream.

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

Measured on December 2–3 against production and in a browser: see
[assistant-latency-production-2026-12-02.md](assistant-latency-production-2026-12-02.md).

## Back-to-back prompt caching comparison

PR 91 (`7dac236`) ran first, followed by prompt caching (`9d4a4d8`).
Both used the same 50 warm inputs in the same order, one extra warm-up,
live Haiku 5.5 and Sonnet 5.5, local SQLite and seeded tools.
All 100 measured requests returned HTTP 200 and a final event.

| Client measurement | Samples per run | PR 91 median / p95 | Caching median / p95 |
|---|---:|---:|---:|
| Suggestions | 30 | 1.43 / 3.38 s | 1.12 / 2.59 s |
| Explanation text after suggestions | 30 | 1.58 / 5.99 s | 1.91 / 6.62 s |
| Full answer | 50 | 4.46 / 8.36 s | 4.34 / 8.48 s |

Caching improved suggestion time at both percentiles. Neither version met
any of the five targets in this pair. The earlier cached suggestions p95
of 1.73 s did not repeat. Explanation text arrived later relative to
suggestions with caching. The full-answer p95 differed by 0.12 s.
One fixed-order comparison cannot isolate the effect of caching on model latency.

The meter recorded $0.9723 for PR 91 and $0.8680 for caching, including
warm-ups. All 50 measured intent requests recorded cache reads, as did 47
of 48 requests that used the explanation model. The explanation model ran
53 times on PR 91 and 50 times with caching. Six responses used fallback on
PR 91 and three with caching. Both runs recorded application diagnostics on
33 responses. These timing runs did not score the F76 quality benchmark.
Raw local reports are labeled `paired-pr91` and `paired-cache`.

## Parallel suggestion lookup

The assistant starts a read-only lookup for likely recommendation and generation
requests while the intent model runs. The confirmed route and tool arguments
control which results can enter validation and ranking. A changed ranking
preference or count can reuse the unranked recommendation features. A changed
retrieval context or corpus version requires fresh recommendation inputs on
reranking. The production API gives the speculative read its own short-lived
database session.

The first implementation reused only exact matches. Suggestions took
1.160 / 2.147 s (median / p95) across 30 previews. F76 passed all 40 cases,
but all 12 recommendation cases called the tool twice. This led to reuse of
the unranked inputs across those calls.

The final comparison ran the parallel version (`49e9d61`) first and its
serial prompt-caching baseline (`9d4a4d8`) immediately afterward. Each used
the same ordered set of 50 warm requests, local SQLite, seeded tools and
live models. Both completed 50/50, returned 30 suggestion previews and used
3 fallbacks. Local report labels are `parallel-rerank` and `serial-rerank-control`.

| Measurement | Samples per version | Serial median / p95 | Parallel median / p95 |
|---|---:|---:|---:|
| Suggestions | 30 | 1.081 / 3.035 s | 1.095 / 2.340 s |
| First explanation after suggestions | 30 | 2.576 / 6.648 s | 2.054 / 5.208 s |
| Full answer | 50 | 4.789 / 7.819 s | 4.249 / 6.298 s |
| Retrieval node after confirmed intent, on requests with previews | 30 | 111 / 1,113 ms | 5 / 123 ms |
| Intent model call, on requests with previews | 30 | 870 / 1,866 ms | 984 / 2,233 ms |

Suggestion p95 improved by 695 ms. The median rose by 14 ms. Twelve parallel
requests showed suggestions within one second, compared with seven serially.
Both versions showed 26 of 30 previews within two seconds. On the parallel
branch the intent call alone exceeded two seconds at p95. None of the five
client targets passed. The explanation code was identical on both branches,
and live model times varied. This comparison does not establish a production
latency improvement. The latency runs cost $0.8493 (parallel) and $0.8690 (serial).

Final live F76 passed all 40 cases and matched every score on main. The model
matched the requested harmonic intent on 83.3% of the 12 intent cases, as on
main. Across 24 ranking passes in this run, 11 reused existing candidate
features and 13 prepared features. Five of eight generation cases still ran
the generator twice because the confirmed arguments differed. This extra
work matters for production database load. The quality run cost $0.7500. The two
implementation rounds and fresh serial control cost $4.08 in total.
[Final F76 report](assistant-latency-2026-11-29/f76/parallel-lookup.md).

## Grounded first explanation after suggestions

On recommendations and generation, the explain node emits a cited opening
from the first visible suggestion before calling the model. For recommendations,
it uses a measured color change when it supports the requested direction, or
describes the corpus support. For generation, it names a registered relationship
from that progression. Each opening passes the same validator as model claims
and stays first in the final answer, including after provider failure.

The current-branch baseline (`5faa592`) and the corrected version
(`d568478`) each completed the same 50 warm requests in the same order.
Both used live models, local SQLite, and the seeded tools. Both sent 30
suggestion previews. The control ran before the initial change, followed by
a separate corrected run after review of the first results.

| Client measurement | Control median / p95 | Opening claim median / p95 |
|---|---:|---:|
| Suggestions | 1.167 / 1.819 s | 1.200 / 1.762 s |
| First explanation after suggestions | 2.034 / 6.535 s | 0.008 / 0.012 s |
| Full answer | 4.305 / 7.614 s | 4.177 / 8.212 s |

First explanation met the 1.5 s median and 3.0 s p95 targets.
30 of 30 previews showed first text within 100 ms. The first pass had
two slow responses for the same tension request. The validator flagged
subjective wording, so the corrected version describes measured tension.
Raw report labels are `first-explanation-control`, `first-explanation`, and
`first-explanation-final`. Production timing remains unverified.

Final live F76 passed 40/40 and matched the current branch and main on all ten
scores. Standard F76 uses a fixture without recommendation transition facts.
A separate audit with those facts enabled checked all 20 recommendation and
generation inputs for opening content, stream order, cited candidate evidence,
and agreement with the final answer. Backend, AI, and frontend gates passed.
The two implementation rounds and the control cost $4.07 total.
[Final F76 report](assistant-latency-2026-11-29/f76/first-explanation.md).

## Direct parsing for explicit next-chord requests

A local parser handles complete major-key requests with one supported color
direction and a literal chord sequence. It uses the existing recommendation,
validation and ranking tools. Other forms still use the intent model.
The comparison excludes brightness increases, surprise increases and minor
keys from local parsing after held-out checks found different model decisions.
Generation also reuses the speculative search when only the confirmed path
count changes, applying the same shortlist, diversity rules and warnings.
The voice-leading search skips secondary costs when primary motion already
loses. In 68 comparisons it returned exactly the baseline voicings.
No prior model answer or suggestions are cached across requests.

Each branch completed the same 50 warm requests in the same order. Both runs
returned previews for the same 30 requests. The control used `6528275` and the
updated version used `8aa6b85`. Of the 30 previews, 16 came from
locally parsed requests. Measurements are local client events, with live
models, seeded tools and SQLite.

| Client measurement | Previous median / p95 | Direct parsing median / p95 |
|---|---:|---:|
| Suggestions | 1.039 / 1.769 s | 0.261 / 1.590 s |
| First explanation after suggestions | 0.005 / 0.007 s | 0.012 / 0.027 s |
| Full answer | 4.225 / 8.242 s | 4.034 / 8.102 s |

An earlier parser-only run in the synced worktree missed both targets under
host load. The integrated generation run without voice-leading pruning also
missed p95 (4.513 s), with a 12.094 s first-byte stall in one sample. The
control and final measurements ran in temporary worktrees
outside that folder. Suggestions met the strict 1 s median and 2 s p95 targets. The control and
final raw reports use labels `fast-suggestions-control` and
`fast-suggestions-voicing`. Coverage and latency with production traffic and
its database remain unmeasured.

The tool-backed response matched for 18 eligible intent samples across two
model passes on the benchmark. Ranked candidates, scores and citations
matched on 15 eligible held-out prompts. The live 40-case F76 evaluation
matched all ten scores on the previous branch and main. The local runs cost
$6.54 total. [Final F76 report](assistant-latency-2026-11-29/f76/fast-suggestions.md).

## Full-answer latency

With `HCG_LLM_FAST_EXPLANATION=true` and Haiku 5.5 configured, the
assistant uses Haiku to draft the explanation. It keeps one attempt with
the configured explanation model if the draft provides no valid claim
or the draft provider fails. Both models use the same claim validator.
Plain comparisons of two literal chord sequences can answer directly from
both analyses when each has a registered, validated observation. A plain
four-chord generation request can finish from two distinct validated
relationships in its suggestion. Plain next-chord requests can finish
from a measured fit and a corpus observation when the confirmed top
recommendation supports both. The confirmed intent still controls recommendations and their ranking.

The previous branch (`208e7a1`, Sonnet 5.5 for explanations) and the final
candidate (`5778f49`, Haiku 5.5 draft with Sonnet 5.5 repair) completed the
same 50 warm requests and returned suggestions for the same 30. The runs
used the live models, the same local seeded fixture and SQLite, in separate
temporary worktrees. Raw report labels are `fast-suggestions-voicing` and
`full-verified`.

| Client measurement | Previous median / p95 | Draft and repair median / p95 |
|---|---:|---:|
| Suggestions | 0.261 / 1.590 s | 0.255 / 1.785 s |
| First explanation after suggestions | 0.012 / 0.027 s | 0.007 / 0.021 s |
| Full answer | 4.034 / 8.102 s | 2.376 / 4.198 s |

All targets passed. Each plain comparison returned two cited claims.
Latency-run fallbacks were 3 on the previous branch and
2 on the final branch, including two clarifications in each.
The intermediate comparison build had one slow, grounded generation fallback
at 9.442 s. The final build answers that plain request from two distinct
registered relationships. The following build missed full-answer p95 at
5.108 s before plain recommendations received the same evidence-backed path.
Production and browser-rendered timing remain unmeasured.

Haiku alone matched the standard quality scores but left two non-clarification
cases without claims in its F76 run. The integrated path retains a second
model and adds guidance to ground each named relationship in the exact move.
Plain comparisons use evidence for both sides. When both models fail and no
cited opening exists, recommendation and similarity responses can retain an
observation from the input analysis. The final live F76 run matched all ten
scores on the previous branch and main. Every non-clarification request had
at least one validated claim. One explanation fell back to five registered
relationship claims when its model drafts failed validation. The experiments
cost $0.98 total.
[Final F76 report](assistant-latency-2026-11-29/f76/full-answer.md).

### Integrated release verification

The reviewed stack at `6d292d3` was tested with main at `cace5a3`, live
Haiku 5.5 drafts, Sonnet 5.5 for repair, and the same seeded local service.

| Client measurement | Median | p95 |
|---|---:|---:|
| Suggestions (30 previews) | 0.072 s | 1.624 s |
| First explanation after suggestions (30 previews) | 0.004 s | 0.007 s |
| Full answer (50 requests) | 2.268 s | 3.988 s |

All 50 warm requests completed and all five latency targets passed. F76
passed 40/40, matched all ten scores on main, and supplied a validated claim
for every non-clarification case. The two clarifications were the only
fallbacks. A separate audit with transition facts enabled checked all 12
recommendations and 8 generations for stream order and cited evidence,
including 7 citations backed by measured changes. The live runs cost $0.098
in total. Browser and production database timing remain unmeasured.
