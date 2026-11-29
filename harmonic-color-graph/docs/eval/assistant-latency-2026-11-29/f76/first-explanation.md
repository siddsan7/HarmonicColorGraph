# AI assistant evaluation

Run: 2026-11-29T08:30:30.406426+00:00 · Mode: live · Cases: 40/40
Accounted model cost: $0.72238150 (cap $3); metered $0.72238150; unknown-cost cases 0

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

Claims scored: 80; intent cases: 12.
The fact coverage proxy checks cited claims against the deterministic validator; it does not prove semantic entailment.
See the JSON artifact for per-case failures and called tools.
Timings are in-process workflow measurements, not production HTTP/SSE latency. Route groups use expected routes and include misroutes; p95 uses nearest rank. Small samples do not establish a reliable tail.

| Route | Completed/attempts | p50 ms | p95 ms | Fallbacks | Repair calls |
|---|---:|---:|---:|---:|---:|
| clarify | 2/2 | 766.6 | 830.0 | 2 | 0 |
| compare | 4/4 | 4619.8 | 4891.8 | 0 | 0 |
| explain | 8/8 | 3193.5 | 5579.4 | 0 | 1 |
| generate | 8/8 | 4619.2 | 5279.1 | 0 | 0 |
| recommend | 12/12 | 8205.7 | 16923.5 | 2 | 2 |
| similar | 6/6 | 3302.6 | 6646.9 | 0 | 0 |
