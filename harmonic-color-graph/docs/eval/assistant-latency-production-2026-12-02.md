# Assistant latency in production — December 2, 2026

Production and browser follow-up to
[assistant-latency-2026-11-29.md](assistant-latency-2026-11-29.md), whose
"Integrated release verification" section is the local comparison point.

## Conditions

| | Production run | Local integrated run (Nov 29) |
|---|---|---|
| API revision | `34cd867` (from `/health`; web and API production deployments both on `34cd867`) | stack `6d292d3` on main `cace5a3` |
| Host | `harmonic-color-graph-api.vercel.app` (Vercel, `sfo1`, Python 3.12) | uvicorn on 127.0.0.1 |
| Data | production Supabase Postgres, corpus `cv-2026-10-b` | seeded F76 fixture, SQLite |
| Models | Haiku 5.5 intent; Sonnet 5.5 for every explanation (`HCG_LLM_FAST_EXPLANATION` is not set in production) | Haiku 5.5 draft, Sonnet 5.5 repair |
| Time (UTC, Dec 3) | API 06:15:59–06:18:08; browser 07:01–07:02 (Dec 2, 23:15–00:02 MST) | Nov 29 |
| Network | one home connection, sequential requests | loopback |

Client: `python -m tests.eval.latency --base-url https://harmonic-color-graph-api.vercel.app --cold 0 …`
(new client-only mode, same client code and F76 inputs as the local runs).
Browser: headless Chrome driven through `playwright-core` (already in the app's `node_modules`) on
`https://harmonic-color-graph.vercel.app/assistant`. It timed from the submit
click to the DOM showing each element, and tapped the fetch stream to record
when each SSE event arrived. Server timings come from the production audit
table (`hcg.ai_query_logs.latency_ms`, which spans the stream from start to
the `final` audit write, excluding preflight) and Vercel runtime-log metrics
(`ai_llm_latency_ms`, `ai_tool_latency_ms`, `api_latency_ms`), read-only.

## Why the sample is smaller than planned

Production allows 20 assistant requests per IP per UTC hour
(`_HOUR_LIMIT` in `backend/app/api/ai_v2.py`), and browser requests through
the Next.js proxy count against the same IP (a probe got `ip_rate_limit`).
The planned 50 warm requests therefore became 19, after one warm-up, in the
06:00 UTC hour. In the 07:00 hour, one late sample and 8 browser queries
succeeded. The next request returned 429 `daily_budget`: today's metered
spend ($0.690, all from this test) plus the per-request reservation exceeded
the daily budget. With Sonnet as the explanation draft, `request_cost_bound()`
reserves about $1.31 per request ($0.25 intent floor plus $0.53 for the draft
and $0.53 for the repair). With a $2.00 budget, this blocks all assistant
requests once actual spend passes $0.69. The deployed budget value was not
read (encrypted); this matches the $2.00 default. **The production assistant
refuses every user until 00:00 UTC on December 4.** Neither the limit nor the
budget was changed.

## Results: warm API, production vs local

| Client metric | Production n | Production median / p95 | Local n | Local median / p95 |
|---|---:|---:|---:|---:|
| First byte | 19 | 0.117 / 0.277 s | 50 | not reported |
| Suggestions (`candidates`) | 19 | 1.048 / 2.116 s | 30 | 0.072 / 1.624 s |
| First explanation after suggestions | 19 | 0.009 / 0.026 s | 30 | 0.004 / 0.007 s |
| Full answer (`final`) | 19 | 5.091 / 11.967 s | 50 | 2.268 / 3.988 s |

All 19 warm requests returned 200, with zero fallbacks, clarifications or
failures. The sample covers only F76 inputs 0–18: 12 recommendations and 7
generations. The local cycle also included explain, similar, compare and
clarify requests. Eight answers recorded validation notes: claims dropped
5 times and `explanation_stream_failed:StructuredOutputError` 3 times. Each
still returned validated claims.

| Route (production, warm) | n | Suggestions median / p95 | Full answer median / p95 |
|---|---:|---:|---:|
| recommend | 12 | 0.304 / 1.196 s | 7.175 / 11.967 s |
| generate | 7 | 1.827 / 2.116 s | 4.680 / 9.830 s |

### Targets in production (warm API, n = 19)

| Target | Production | Pass |
|---|---|---|
| Suggestions p50 ≤ 1 s | 1.048 s | no (by 48 ms) |
| Suggestions p95 ≤ 2 s | 2.116 s | no |
| First explanation after suggestions p50 ≤ 1.5 s | 0.009 s | yes |
| First explanation after suggestions p95 ≤ 3 s | 0.026 s | yes |
| Full answer p95 ≤ 5 s | 11.967 s | no |

Two of five pass; locally all five passed.

## Where the time goes

- **Sonnet explanation calls account for most of the full-answer time (measured).**
  Each of the 19 warm requests made exactly one Sonnet 5.5 explanation call,
  with no repair call. The logs show recommendation calls
  taking 3.6–10.7 s. The server's stream time had a median of 4.86 s and a
  p95 of 11.85 s. For logged requests, stream time minus model calls was
  0.13–0.48 s. Locally, Haiku 5.5 drafted explanations. Production lacks
  `HCG_LLM_FAST_EXPLANATION=true`, so it uses the slower model.
- **Plain recommendation requests never skipped the model (measured; inferred
  cause).** Locally, plain next-chord requests finished from evidence when
  two validated observations existed. In production, 0 of 12 did. The code
  path does not depend on the flag. The production corpus likely lacks the
  measured-change and corpus evidence that the fixture provides for these
  inputs.
- **Suggestions: intent call and generation (measured; inferred for the
  generation tool).** Recommendations parsed locally showed suggestions at
  0.27–0.61 s. Three recommendations used the intent model (brighter,
  surprising and open ending; the local parser excludes the first two by design).
  Their suggestions arrived at 1.05–1.20 s; warm Haiku intent calls took
  0.64–1.25 s. All 7 generations showed suggestions at 1.72–2.12 s, after a
  0.64–1.25 s intent call. The generation tool emitted no latency metric. The
  remaining ~1 s is inferred to be generation against the production
  database. `recommend_next` took 37–400 ms, typically 115–155 ms, versus
  about 100 ms in the fixture. `color_profile` took about 5 ms.
- **Network and preflight were small (measured).** Client `final` minus
  server stream time was 86–292 ms in 18 of 19 requests and 1.35 s in one.
  Database queries were mostly 2–5 ms each in the logs.
- **The earlier ~3.5 s unexplained gap did not recur on a warm instance
  (measured); cold function starts did (measured, attribution inferred).**
  Vercel request IDs include the edge arrival time. This session's first
  `/health` arrived at 06:13:06.03, and its 59 ms handler logged
  at 06:13:13.17. An assistant request at 06:24:27.86, after 6 minutes
  idle, logged its 0.54 s handler at 06:24:34.47. About 6–7 s elapsed before
  each handler ran. This fits a cold function start. The 3.5 s gap seen in
  November could have come from a shorter start, but that is unconfirmed.

## Late and cold samples (labelled, n is tiny)

| Sample | Condition | First byte | First text | Full answer |
|---|---|---:|---:|---:|
| Warm-up (clarify input) | first assistant request on an instance my `/health` check started 3 min earlier, first prompt-cache write | 0.761 s | — | 2.500 s |
| `explain-01` at 07:00:35 | no assistant traffic for 36 min, but other routes kept the instance warm (`api_latency_ms` 4.95 s, handler began ~0.1 s after arrival) | 0.281 s | 4.156 s | 5.143 s |

No assistant request hit a cold function. Two non-assistant requests measured
the cold start at about 6–7 s. A cold assistant request would add that time
to every number above. Its total was not measured.

## Browser (production UI, 8 queries, one each per row)

| Route | Query | Suggestions visible | First explanation visible | Full answer rendered |
|---|---|---:|---:|---:|
| recommend | darker after C G Am | 0.515 s | 0.515 s | 7.686 s |
| recommend | common after C G F | 0.882 s | 0.892 s | 4.014 s |
| generate | four-chord in C major | 1.924 s | 1.960 s | 4.921 s |
| generate | gentle four-chord in G major | 1.719 s | 1.729 s | 4.644 s |
| explain | F C plagal | — | 2.631 s | 3.502 s |
| explain | Dm G C resolve | — | 5.717 s | 7.515 s |
| compare | C G Am F vs C F G C | — | 3.192 s | 4.324 s |
| compare | Dm G C Am vs C Am Dm G | — | 7.914 s | 9.145 s |

Medians: suggestions 1.300 s (n = 4), first explanation after suggestions
0.010 s (n = 4), first explanation from submit 2.295 s (n = 8), full answer
4.783 s (n = 8). The browser adds little: the DOM showed each element 1–27 ms
after its SSE event arrived (full answer: median 7 ms). The suggestion preview
and the opening claim rendered within 0–36 ms of each other. Explain and
compare do not send suggestions, and their first text waited for the
Sonnet-written claim (2.6–7.9 s). Locally, plain comparisons could answer from
analysis evidence. In production, both comparisons called Sonnet. With eight
samples, these numbers show the pattern, not percentiles.

## Cost

Metered model cost in the production audit table: **$0.690** for 29 billed
requests (20 in the first hour, 1 late sample, 8 browser). Two requests
rejected at preflight cost $0. Recommendations and generations cost
$0.011–0.034 each, explanations $0.005–0.008. At about $0.024 per request,
production cost is roughly 20 times the local integrated run's per-request
cost ($0.098 for 90 requests), because Sonnet writes the explanation.

## Limits

- Small samples: 19 warm API requests from one home connection over 2
  minutes, covering only recommendation and generation inputs. Explain,
  similar, compare and clarify were not measured through the API in warm
  mode. Percentiles from 19 samples are coarse. The p95 equals the maximum.
- No cold assistant request was measured; cold start is inferred from two
  other requests' arrival and handler times.
- The production configuration differs from the local runs in the
  explanation model, so the comparison measures deployed behaviour, not the
  code alone.
- The DOM timings record insertion, not paint.
- Generation tool time is inferred from the gap between the logged intent call
  and the `candidates` event.

## Raw data

[`assistant-latency-production-2026-12-02/`](assistant-latency-production-2026-12-02/):
`api-warm.json` (warm-up plus 19 warm rows), `api-cold2.json` (07:00 sample),
`api-blocked-daily-budget.json` (the 429 that ended the run), `browser.json`
(8 rows with DOM and network marks), `audit.json` (production audit rows for
every request, without IP hashes or query text).
