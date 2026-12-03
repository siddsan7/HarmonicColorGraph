"""Pure parts of the assistant latency harness: percentiles, summaries, remote mode."""

from decimal import Decimal

import pytest

from tests.eval import latency
from tests.eval.latency import percentile, render_markdown, run, summarize


def _fake_query(statuses: list[int], seen: list[tuple[str, str]]):
    def query(client, url, text):
        seen.append((url, text))
        status = statuses.pop(0)
        row = {"status": status, "query_id": f"q{len(seen)}", "first_byte_ms": 50.0}
        if status == 200:
            row.update({"final_ms": 900.0, "route": "explain", "fallback": False, "claims": 1})
        return row

    return query


def test_remote_mode_queries_the_given_url_without_a_local_server(monkeypatch):
    seen: list[tuple[str, str]] = []
    monkeypatch.setattr(latency, "query", _fake_query([200, 200, 200], seen))
    monkeypatch.setattr(latency, "Server", None)  # any local start-up would fail
    report = run(
        requests=2,
        cold=0,
        max_cost_usd=Decimal("1"),
        label="remote",
        inputs=["a", "b", "c"],
        base_url="https://api.example.test/",
        input_offset=2,
    )
    assert {url for url, _ in seen} == {"https://api.example.test"}
    # Warm-up uses the last input; measured requests start at the offset and wrap.
    assert [text for _, text in seen] == ["c", "c", "a"]
    assert [row["input_index"] for row in report["warm"]["rows"]] == [2, 0]
    assert report["warmup"]["status"] == 200
    assert report["mode"] == "remote"
    assert report["cost_usd"] == "0.15"
    assert "deployed API at https://api.example.test/" in render_markdown(report)


def test_remote_mode_stops_at_a_rate_limit_and_rejects_cold_samples(monkeypatch):
    seen: list[tuple[str, str]] = []
    monkeypatch.setattr(latency, "query", _fake_query([200, 429, 200], seen))
    report = run(
        requests=3,
        cold=0,
        max_cost_usd=Decimal("1"),
        label="remote",
        inputs=["a", "b"],
        base_url="https://api.example.test",
        warmup=False,
    )
    assert len(seen) == 2
    assert report["stopped_for_status"] == 429
    assert report["warm"]["summary"]["completed"] == 1
    assert "Stopped at HTTP 429." in render_markdown(report)
    with pytest.raises(ValueError, match="--cold 0"):
        run(
            requests=1,
            cold=1,
            max_cost_usd=Decimal("1"),
            label="remote",
            inputs=["a"],
            base_url="https://api.example.test",
        )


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
