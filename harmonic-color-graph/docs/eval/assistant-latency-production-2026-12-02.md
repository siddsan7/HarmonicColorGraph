# Assistant latency in production — December 2, 2026

Production and browser follow-up to
[assistant-latency-2026-11-29.md](assistant-latency-2026-11-29.md), whose
"Integrated release verification" section is the local comparison point.

## Summary

Production first ran without `HCG_LLM_FAST_EXPLANATION`, so Sonnet 5.5 wrote
every explanation. On 19 warm requests, full answers took 5.09 s median and
11.97 s p95, and 2 of 5 targets passed. The owner then enabled fast
explanation (Haiku 5.5 draft). The same 19 inputs took 2.60 s median and
5.49 s p95, Haiku was faster on 18 of 19, and cost fell from $0.027 to
$0.0009 per request. The one-to-one set still passes 2 of 5 targets. It
misses the suggestion targets by 17 ms (median) and 22 ms (p95), and the
full-answer p95 by 0.49 s. Across all 38 warm Haiku requests, which add
explain, similar and compare inputs, 4 of 5 pass. Only the 1 s suggestion
median fails, at 1.017 s. Generation suggestions (1.5–2.0 s) are now the
slowest step. A cold function start adds about 6–8 s, measured on two
assistant requests. Details:
[After enabling fast explanation](#after-enabling-fast-explanation-2026-12-03).
The sections between here and that one describe the first, Sonnet-only run
and are kept as history.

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
read (encrypted); this matches the $2.00 default. The production assistant
refused every user from 07:02 UTC until the owner raised the budget and
redeployed at about 07:29 UTC (see the fast-explanation section). This test
changed neither the limit nor the budget.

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
- **Plain recommendation requests never skipped the model (measured).**
  Locally, plain next-chord requests finished from evidence when two
  validated observations existed. In production, 0 of 12 did. *Correction:*
  this run attributed that to missing corpus evidence. That was wrong. The
  plain-recommendation, plain-generation and direct-comparison shortcuts run
  only when the repair model exists (`explanation_repair_model` in
  `app/ai/workflow.py`), so they depend on fast explanation. With the flag
  enabled, they ran in production (next section).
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
analysis evidence. In this production run, both comparisons called Sonnet,
because that shortcut also requires fast explanation. With eight
samples, these numbers show the pattern, not percentiles.

## Cost

Metered model cost in the production audit table: **$0.690** for 29 billed
requests (20 in the first hour, 1 late sample, 8 browser). Two requests
rejected at preflight cost $0. Recommendations and generations cost
$0.011–0.034 each, explanations $0.005–0.008. At about $0.024 per request,
production cost is roughly 20 times the local integrated run's per-request
cost ($0.098 for 90 requests), because Sonnet writes the explanation.

## Limits of the first run

- Small samples: 19 warm API requests from one home connection over 2
  minutes, covering only recommendation and generation inputs. Explain,
  similar, compare and clarify were not measured through the API in warm
  mode. Percentiles from 19 samples are coarse. The p95 equals the maximum.
- No cold assistant request was measured. Cold start was inferred from two
  other requests' arrival and handler times. The next section measured two
  cold assistant requests.
- The production configuration differs from the local runs in the
  explanation model, so the comparison measures deployed behaviour, not the
  code alone.
- The DOM timings record insertion, not paint.
- Generation tool time is inferred from the gap between the logged intent call
  and the `candidates` event.

## After enabling fast explanation (2026-12-03)

**Changes, by the owner:** `HCG_LLM_FAST_EXPLANATION=true` was added to the
production API. `HCG_DAILY_AI_BUDGET_USD` was raised from 2.00 to 3.00 for
this measurement; a scheduled task restores 2.00 at 00:15 UTC on
December 4. The same code (`34cd867`) was redeployed as
`dpl_qaZkmqd3uAuQeyj9rFJPXrmtwX3s` at about 07:29 UTC. This test changed no
settings.

**Runs (UTC, Dec 3):**

- Browser, 07:33–07:34. Eight queries, the same as before, in the remaining
  07:00 window, which also held 10 earlier requests and one check request
  from the owner.
- One-to-one API run, 08:00:34–08:01:36. The same command as the first run:
  warm-up plus inputs 0–18 in the same order.
- Extension, 09:21:09–09:22:05. Warm-up plus inputs 19–37: one generation,
  8 explain, 6 similar and 4 compare inputs.

Every request returned 200, with no fallbacks and no 429s.

### Warm API: Sonnet production, Haiku production, local

| Client metric | Sonnet prod, inputs 0–18 (n=19) | Haiku prod, inputs 0–18 (n=19) | Haiku prod, inputs 0–37 (n=38) | Local integrated |
|---|---:|---:|---:|---:|
| First byte | 0.117 / 0.277 s | 0.088 / 0.149 s | 0.085 / 0.149 s | not reported |
| Suggestions | 1.048 / 2.116 s | 1.017 / 2.022 s | 1.017 / 1.781 s (n=20) | 0.072 / 1.624 s (n=30) |
| First explanation after suggestions | 0.009 / 0.026 s | 0.010 / 0.018 s | 0.010 / 0.015 s (n=20) | 0.004 / 0.007 s (n=30) |
| First explanation from send | 1.056 / 2.118 s | 1.027 / 2.032 s | 1.597 / 3.285 s | not reported |
| Full answer | 5.091 / 11.967 s | 2.603 / 5.485 s | 2.603 / 4.951 s | 2.268 / 3.988 s (n=50) |

All values are median / p95 (nearest rank). On the same 19 inputs, the
Haiku full answer was faster in 18 of 19 pairs. The exception was
`generate-02` (4.889 → 4.951 s). The largest gains came from three plain
recommendations, which now finish from evidence without a model: 4.08 →
0.41 s, 4.04 → 0.32 s and 4.21 → 0.29 s.

| Route (Haiku prod, all 38) | n | Suggestions median / p95 | First text median / p95 | Full answer median / p95 |
|---|---:|---:|---:|---:|
| recommend | 12 | 0.281 / 1.126 s | 0.293 / 1.138 s | 2.358 / 4.861 s |
| generate | 8 | 1.603 / 2.022 s | 1.609 / 2.032 s | 3.143 / 5.485 s |
| explain | 8 | none | 2.230 / 3.365 s | 2.598 / 3.785 s |
| similar | 6 | none | 2.136 / 3.075 s | 2.950 / 3.761 s |
| compare | 4 | none | 0.124 / 0.142 s | 0.173 / 0.185 s |

### Targets

| Target | Sonnet prod (19) | Haiku prod, same 19 | Haiku prod, all 38 | Local integrated |
|---|---|---|---|---|
| Suggestions p50 ≤ 1 s | 1.048 fail | 1.017 fail | 1.017 fail | 0.072 pass |
| Suggestions p95 ≤ 2 s | 2.116 fail | 2.022 fail | 1.781 pass | 1.624 pass |
| First explanation after suggestions p50 ≤ 1.5 s | 0.009 pass | 0.010 pass | 0.010 pass | 0.004 pass |
| First explanation after suggestions p95 ≤ 3 s | 0.026 pass | 0.018 pass | 0.015 pass | 0.007 pass |
| Full answer p95 ≤ 5 s | 11.967 fail | 5.485 fail | 4.951 pass | 3.988 pass |
| Passed | 2 of 5 | 2 of 5 | 4 of 5 | 5 of 5 |

The same 19 inputs give the like-for-like comparison. They contain only
recommendations and generations, which carry the slowest steps. The 38-input
set is closer to the local 40-input cycle but has no second pass over
inputs 0–9, unlike the local 50. Suggestions arrive only for recommendations
and generations. Their median sits at 1.0 s because 8 generations (1.5–2.0 s)
and 3 intent-model recommendations (1.02–1.13 s) make up 11 of 20 samples.

### Model calls and server time (measured from the audit and Vercel logs)

- Haiku drafted every explanation. Across the 48 measured requests and the
  owner's check, the audit records 0 Sonnet calls, so the Sonnet repair never
  ran. Every `ai_llm_latency_ms` log line in the three windows names
  `claude-haiku-5-5`.
- Of the 38 warm API requests, 21 made two Haiku calls (intent and draft),
  10 made one, and 7 made none. The 7 were three plain recommendations and
  four direct comparisons, all answered from validated evidence.
- Warm Haiku intent calls mostly took 0.6–0.9 s (range 0.60–1.37 s). Draft
  calls took 1.41–3.70 s, against 3.6–10.7 s for Sonnet earlier.
- Server time outside model calls was 0.08–0.63 s per request, where every
  call was logged. That covers 22 recommend, explain and similar requests;
  the median was about 0.2 s. Client `final` minus server stream time was
  0.08–0.16 s for all 38 (median 0.088 s).
- Generation suggestions still take 1.5–2.0 s: a 0.6–0.8 s intent call plus,
  by inference, about 1 s of generation against the production database.
  This is now the main miss on the suggestion targets.

### Cold starts (measured)

| Warm-up (clarify input) | Time since my previous request | Arrival to preflight write | First byte | Full answer |
|---|---|---:|---:|---:|
| 08:00:34 | 26 min | 7.6 s | 7.995 s | 9.800 s |
| 09:21:09 | 80 min | 6.4 s | 6.675 s | 8.320 s |

Arrival times come from the Vercel request IDs; preflight times come from
the audit rows. Both warm-ups were cold function starts. A user's first
question after the API has been idle waits about 6–8 s before any byte. This
matches the earlier `/health` and probe measurements.

### Browser (production UI, same 8 queries)

| Route | Query | Suggestions visible (Sonnet → Haiku) | First explanation visible | Full answer rendered |
|---|---|---:|---:|---:|
| recommend | darker after C G Am | 0.515 → 0.680 s | 0.515 → 0.680 s | 7.686 → 3.270 s |
| recommend | common after C G F | 0.882 → 0.804 s | 0.892 → 0.804 s | 4.014 → 2.997 s |
| generate | four-chord in C major | 1.924 → 1.785 s | 1.960 → 1.785 s | 4.921 → 1.819 s |
| generate | gentle four-chord in G major | 1.719 → 1.907 s | 1.729 → 1.907 s | 4.644 → 4.266 s |
| explain | F C plagal | none | 2.631 → 2.235 s | 3.502 → 2.581 s |
| explain | Dm G C resolve | none | 5.717 → 2.012 s | 7.515 → 2.550 s |
| compare | C G Am F vs C F G C | none | 3.192 → 0.208 s | 4.324 → 0.296 s |
| compare | Dm G C Am vs C Am Dm G | none | 7.914 → 0.202 s | 9.145 → 0.224 s |

Haiku medians:

- Suggestions: 1.294 s (n = 4), was 1.300 s.
- First explanation from submit: 1.295 s (n = 8), was 2.295 s.
- First explanation after suggestions: under 1 ms (n = 4), was 0.010 s.
- Full answer: 2.566 s (n = 8), was 4.783 s.

The page showed the final answer 4–43 ms after its event arrived. Eight
queries show the direction of the change, not its size.

### Cost

This round's measured requests cost **$0.0290**: 8 browser queries, two
warm-ups and 38 warm API requests. On the same 19 inputs, cost per request
fell from $0.0270 with Sonnet to $0.00085 with Haiku, about 32 times
lower. Across all 38 warm requests, it averaged $0.00065, with a maximum of
$0.00185. The whole day's metered spend at 09:22 UTC was $0.720, almost all
of it from these two runs. Counting the code alone, the per-request
reservation is now about $1.03: $0.25 for the intent call, a $0.25 floor
for the Haiku draft and $0.53 for a possible Sonnet repair. After the budget
returns to $2.00, requests will be refused once a day's actual spend passes
about $0.97. At this round's Haiku cost, that is roughly 1,100–1,500
requests per day, compared with about 25 under Sonnet.

### Limits of this run

- The one-to-one comparison ran 1 hour 45 minutes after the Sonnet run, so
  model provider latency may have differed between the two.
- Each figure comes from a single run of 19 or 38 requests from one home
  connection, so differences under about 10% are noise. The suggestion misses
  (17 ms and 22 ms) are within that noise.
- The browser run shared its hour window with the owner's check request.
  The API had served that request three minutes earlier, so it was warm.

## Raw data

[`assistant-latency-production-2026-12-02/`](assistant-latency-production-2026-12-02/):

- `api-warm.json`: Sonnet run, warm-up plus 19 warm rows.
- `api-cold2.json`: the 07:00 sample.
- `api-blocked-daily-budget.json`: the 429 that ended the Sonnet run.
- `browser.json`: 8 Sonnet browser rows with DOM and network marks.
- `audit.json`: production audit rows for every request in the first run,
  without IP hashes or query text.
- `haiku-api-warm.json`: Haiku one-to-one run.
- `haiku-api-extension.json`: Haiku extension run, inputs 19–37.
- `haiku-browser.json`: 8 Haiku browser rows.
- `haiku-audit.json`: per-request route, server latency, cost and model call
  counts for the owner's check request and every request in the Haiku round.
