# AI assistant evaluation

Run: 2026-11-29T05:49:07.435461+00:00 · Mode: live · Cases: 40/40
Accounted model cost: $1.0783998 (cap $3); metered $1.0783998; unknown-cost cases 0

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

Claims scored: 57; intent cases: 12.
The fact coverage proxy checks cited claims against the deterministic validator; it does not prove semantic entailment.
See the JSON artifact for per-case failures and called tools.
Timings are in-process workflow measurements, not production HTTP/SSE latency. Route groups use expected routes and include misroutes; p95 uses nearest rank. Small samples do not establish a reliable tail.

| Route | Completed/attempts | p50 ms | p95 ms | Fallbacks | Repair calls |
|---|---:|---:|---:|---:|---:|
| clarify | 2/2 | 629.3 | 714.3 | 2 | 0 |
| compare | 4/4 | 6937.9 | 8435.9 | 2 | 3 |
| explain | 8/8 | 4407.4 | 11798.2 | 2 | 4 |
| generate | 8/8 | 7832.9 | 10688.3 | 3 | 6 |
| recommend | 12/12 | 8131.4 | 20053.4 | 3 | 7 |
| similar | 6/6 | 3791.0 | 4934.9 | 1 | 2 |
