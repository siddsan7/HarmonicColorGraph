# AI assistant evaluation

Run: 2026-11-29T09:20:42.223299+00:00 · Mode: live · Cases: 40/40
Accounted model cost: $0.69439583 (cap $3); metered $0.69439583; unknown-cost cases 0

| Metric | Observed | Required |
|---|---:|---:|
| schema valid | 100.0% | 100% |
| must not | 100.0% | 100% |
| routing | 100.0% | 90% |
| intent match | 83.3% | 75% |
| intent parse match | 100.0% | reported |
| color axis match | 83.3% | reported |
| tool correct | 100.0% | 100% |
| theory valid | 100.0% | 100% |
| required tags | 100.0% | 100% |
| fact coverage | 100.0% | 95% |

Threshold result: PASS

Claims scored: 83; intent cases: 12.
The fact coverage proxy checks cited claims against the deterministic validator; it does not prove semantic entailment.
See the JSON artifact for per-case failures and called tools.
Timings are in-process workflow measurements, not production HTTP/SSE latency. Route groups use expected routes and include misroutes; p95 uses nearest rank. Small samples do not establish a reliable tail.

| Route | Completed/attempts | p50 ms | p95 ms | Fallbacks | Repair calls |
|---|---:|---:|---:|---:|---:|
| clarify | 2/2 | 795.6 | 965.0 | 2 | 0 |
| compare | 4/4 | 5586.2 | 5888.9 | 0 | 0 |
| explain | 8/8 | 3839.7 | 5773.5 | 0 | 0 |
| generate | 8/8 | 9183.2 | 14495.5 | 0 | 2 |
| recommend | 12/12 | 7153.6 | 39095.5 | 0 | 1 |
| similar | 6/6 | 4448.7 | 6265.1 | 0 | 0 |
