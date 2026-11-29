"""Break evaluation fallbacks down by cause.

Reads a `tests.eval.model_ab` ledger (`cases.jsonl`, one row per paid case,
with an `arm` field) or a report JSON (`model_ab.json` or `tests.eval.ai`
output). Uses the production classifier, so numbers match the admin metrics.
Rates exclude clarifying questions, which fall back by design.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from app.ai.fallback import CAUSES, CLARIFY, OUTAGE, REJECTED, fallback_cause


def load_rows(path: Path) -> dict[str, list[dict[str, Any]]]:
    """Return rows grouped by arm name."""
    if path.suffix == ".jsonl":
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                grouped[row.get("arm", "run")].append(row)
        return dict(grouped)
    report = json.loads(path.read_text(encoding="utf-8"))
    if "arms" in report:
        return {name: arm["cases"] for name, arm in report["arms"].items()}
    return {"run": report["cases"]}


def _cause(row: dict[str, Any]) -> str | None:
    if "error" in row and "fallback" not in row:
        # Legacy error rows did not distinguish workflow failures from scoring errors.
        return OUTAGE
    return fallback_cause(
        row.get("actual_route"), bool(row.get("fallback")), row.get("error_codes") or []
    )


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [row for row in rows if row.get("error") != "not_run"]
    causes = Counter(cause for row in rows if (cause := _cause(row)))
    # Codes look like "explanation_validation_failed:ClaimValidationError:claim:0:a,claim:1:b".
    codes = Counter(
        part.rsplit(":", 1)[-1]
        for row in rows
        if _cause(row) == REJECTED
        for code in row.get("error_codes") or []
        if code.startswith("explanation_validation_failed")
        for part in code.split(",")
    )
    answerable = len(rows) - causes[CLARIFY]
    by_repeat: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_repeat[row.get("repeat", 0)].append(row)
    repeat_rates = []
    for repeat_rows in by_repeat.values():
        repeat_causes = Counter(_cause(row) for row in repeat_rows)
        denominator = len(repeat_rows) - repeat_causes[CLARIFY]
        repeat_rates.append(
            round(repeat_causes[REJECTED] / denominator, 4) if denominator else None
        )
    return {
        "cases": len(rows),
        "answerable": answerable,
        "by_cause": {cause: causes[cause] for cause in CAUSES},
        "rejected_rate": round(causes[REJECTED] / answerable, 4) if answerable else None,
        "outage_rate": round(causes[OUTAGE] / answerable, 4) if answerable else None,
        "rejected_rate_by_repeat": repeat_rates,
        "rejection_codes": dict(codes.most_common()),
        "claims": sum(row.get("claim_count", 0) for row in rows),
    }


def render_markdown(report: dict[str, dict[str, Any]]) -> str:
    lines = [
        "| Arm | Answerable | Rejected | Outage | No evidence | Prompt limit | Clarify | "
        "Rejected rate | Per repeat |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for arm, data in report.items():
        causes = data["by_cause"]
        rate = data["rejected_rate"]
        per_repeat = [
            "n/a" if value is None else f"{value:.1%}" for value in data["rejected_rate_by_repeat"]
        ]
        lines.append(
            f"| {arm} | {data['answerable']} | {causes['rejected']} | {causes['outage']} | "
            f"{causes['no_evidence']} | {causes['prompt_limit']} | {causes['clarify']} | "
            f"{'n/a' if rate is None else f'{rate:.1%}'} | "
            f"{', '.join(per_repeat)} |"
        )
    for arm, data in report.items():
        if data["rejection_codes"]:
            lines.append(
                f"\n{arm} rejection codes: "
                + ", ".join(f"{code} {count}" for code, count in data["rejection_codes"].items())
            )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m tests.eval.fallback_report")
    parser.add_argument("path", type=Path, help="cases.jsonl, model_ab.json or ai report JSON")
    parser.add_argument("--json", action="store_true", help="Print JSON instead of Markdown")
    args = parser.parse_args(argv)
    report = {arm: summarize(rows) for arm, rows in load_rows(args.path).items()}
    print(json.dumps(report, indent=2) if args.json else render_markdown(report), end="")


if __name__ == "__main__":
    main()
