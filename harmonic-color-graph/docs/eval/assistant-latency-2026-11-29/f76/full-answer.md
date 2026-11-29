# AI assistant evaluation

Run: 2026-11-29T10:22:14.890560+00:00 · Mode: live · Cases: 40/40
Accounted model cost: $0.05556000 (cap $2); metered $0.05556000; unknown-cost cases 0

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

Claims scored: 81; intent cases: 12.
The fact coverage proxy checks cited claims against the deterministic validator; it does not prove semantic entailment.
See the JSON artifact for per-case failures and called tools.
Timings are in-process workflow measurements, not production HTTP/SSE latency. Route groups use expected routes and include misroutes; p95 uses nearest rank. Small samples do not establish a reliable tail.

| Route | Completed/attempts | p50 ms | p95 ms | Fallbacks | Repair calls |
|---|---:|---:|---:|---:|---:|
| clarify | 2/2 | 861.7 | 1001.0 | 2 | 0 |
| compare | 4/4 | 60.5 | 73.0 | 0 | 0 |
| explain | 8/8 | 2600.0 | 4445.8 | 1 | 1 |
| generate | 8/8 | 3125.4 | 3869.0 | 0 | 0 |
| recommend | 12/12 | 2966.9 | 10681.1 | 0 | 1 |
| similar | 6/6 | 2933.4 | 3950.2 | 0 | 0 |
