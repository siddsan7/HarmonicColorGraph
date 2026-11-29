import json

from tests.eval.fallback_report import load_rows, render_markdown, summarize


def test_fallback_report_counts_causes_and_excludes_clarify(tmp_path):
    rejected = (
        "explanation_validation_failed:ClaimValidationError:"
        "claim:0:chord_provenance,claim:1:song_provenance"
    )
    rows = [
        {
            "arm": "new",
            "repeat": 0,
            "actual_route": "explain",
            "fallback": False,
            "error_codes": [],
        },
        {
            "arm": "new",
            "repeat": 0,
            "actual_route": "explain",
            "fallback": True,
            "error_codes": [rejected],
        },
        {"arm": "new", "repeat": 1, "actual_route": "clarify", "fallback": True, "error_codes": []},
        {"arm": "new", "repeat": 1, "error": "TimeoutError"},
    ]
    path = tmp_path / "cases.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    report = {arm: summarize(arm_rows) for arm, arm_rows in load_rows(path).items()}
    data = report["new"]
    assert data["answerable"] == 3
    assert data["by_cause"] == {"clarify": 1, "outage": 1, "rejected": 1, "no_evidence": 0}
    assert data["rejected_rate"] == round(1 / 3, 4)
    assert data["rejected_rate_by_repeat"] == [0.5, 0.0]
    assert data["rejection_codes"] == {"chord_provenance": 1, "song_provenance": 1}
    assert "| new | 3 | 1 | 1 | 0 | 1 | 33.3% |" in render_markdown(report)
