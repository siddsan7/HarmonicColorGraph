"""Pure parts of the assistant latency harness: percentiles and target summaries."""

from tests.eval.latency import percentile, summarize


def test_nearest_rank_percentiles():
    values = [float(value) for value in range(1, 101)]
    assert percentile(values, 0.5) == 50
    assert percentile(values, 0.95) == 95
    assert percentile([3.0], 0.95) == 3
    assert percentile([], 0.5) is None


def test_summary_counts_only_requests_that_reached_each_event():
    rows = [
        {
            "final_ms": 4000.0,
            "first_byte_ms": 100.0,
            "candidates_ms": 900.0,
            "first_text_ms": 2000.0,
            "text_after_candidates_ms": 1100.0,
            "fallback": False,
            "server": {
                "preflight_ms": 5.0,
                "total_ms": 3900.0,
                "outside_nodes_ms": 10.0,
                "node_ms": {"explain": 3000.0},
                "model_calls": [{"stage": "explanation", "latency_ms": 2900.0}],
                "tokens_in": 10,
                "tokens_out": 2,
            },
        },
        {"final_ms": 6000.0, "first_byte_ms": 120.0, "fallback": True},
        {"final_ms": None},
    ]
    summary = summarize(rows)
    assert summary["completed"] == 2
    assert summary["fallbacks"] == 1
    assert summary["client"]["candidates_ms"]["n"] == 1
    assert summary["client"]["final_ms"]["p95"] == 6000
    assert summary["server"]["node_ms"]["explain"]["p50"] == 3000
    assert summary["targets"]["candidates_ms"]["p50_met"] is True
    assert summary["targets"]["final_ms"]["p95_met"] is False
