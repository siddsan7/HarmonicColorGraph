"""Local server for the assistant latency harness; started by `tests.eval.latency`.

It serves the real FastAPI app and SSE endpoint with three local substitutions:
a SQLite audit/rate-limit store, the seeded F76 tool fixture instead of the
production corpus, and no hourly IP limit. Models come from the environment, so
production's daily assistant budget is never touched. Per-request server
timings are appended to a JSON-lines file keyed by query ID.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID


class _TimedModel:
    """Wrap an injected model call and keep its optional streaming interface."""

    def __init__(self, model: Any, stage: str, calls: list[dict[str, Any]]) -> None:
        self.model = model
        self.stage = stage
        self.calls = calls

    def _record(self, started: float, outcome: str, first_ms: float | None = None) -> None:
        self.calls.append(
            {
                "stage": self.stage,
                "latency_ms": (time.perf_counter() - started) * 1000,
                "first_item_ms": first_ms,
                "outcome": outcome,
            }
        )

    def __call__(self, prompt: str) -> Any:
        started = time.perf_counter()
        outcome = "error"
        try:
            result = self.model(prompt)
            outcome = "returned"
            return result
        finally:
            self._record(started, outcome)

    def __getattr__(self, name: str) -> Any:
        if name != "stream":
            raise AttributeError(name)
        inner = self.model.stream

        def stream(prompt: str) -> Iterator[Any]:
            started = time.perf_counter()
            first_ms: float | None = None
            outcome = "error"
            try:
                for item in inner(prompt):
                    if first_ms is None:
                        first_ms = (time.perf_counter() - started) * 1000
                    yield item
                outcome = "returned"
            finally:
                self._record(started, outcome, first_ms)

        return stream


def build_app(db_path: Path, timings_path: Path):
    from fastapi import FastAPI
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.api.ai_v2 as ai_v2
    from app.ai.logs import metadata
    from app.ai.usage import UsageMeter, request_cost_bound
    from app.ai.workflow import AssistantWorkflow
    from app.main import app
    from tests.eval.fixtures import seeded_tools

    engine = create_engine(
        f"sqlite+pysqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    ).execution_options(schema_translate_map={"hcg": None})
    metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    # Local measurement only: sequential harness requests share one client IP.
    ai_v2._HOUR_LIMIT = 1_000_000

    class TimedRuntime(ai_v2.AIQueryRuntime):
        def __init__(self) -> None:
            super().__init__(
                session_factory=factory,
                workflow_factory=self._workflow,
                budget_usd=Decimal("1000000"),
                reservation_usd=max(request_cost_bound(), Decimal("0.01")),
            )
            self.record: dict[str, Any] = {}

        def _workflow(self, _session, meter: UsageMeter) -> AssistantWorkflow:
            workflow = AssistantWorkflow.from_environment(
                seeded_tools(transition_facts=True), meter=meter
            )
            calls = self.record.setdefault("model_calls", [])
            for attr, stage in (
                ("intent_model", "intent"),
                ("explanation_model", "explanation"),
                ("explanation_repair_model", "explanation"),
            ):
                model = getattr(workflow, attr, None)
                if model is not None:
                    setattr(workflow, attr, _TimedModel(model, stage, calls))
            self.record["meter"] = meter
            return workflow

        def preflight(self, *, query: str, ip_hash: str, query_id: UUID):
            started = time.perf_counter()
            self.record = {"query_id": str(query_id), "started": started}
            rejection = super().preflight(query=query, ip_hash=ip_hash, query_id=query_id)
            self.record["preflight_ms"] = (time.perf_counter() - started) * 1000
            return rejection

        def events(self, *, query: str, query_id: UUID) -> Iterator[str]:
            record = self.record
            started = record.get("started", time.perf_counter())
            events: list[dict[str, Any]] = []
            open_nodes: dict[str, float] = {}
            node_ms: dict[str, float] = {}
            try:
                for frame in super().events(query=query, query_id=query_id):
                    now = time.perf_counter()
                    kind = frame.split("\n", 1)[0].removeprefix("event: ")
                    events.append({"event": kind, "ms": (now - started) * 1000})
                    if kind == "step":
                        payload = json.loads(frame.split("data: ", 1)[1])
                        if payload["status"] == "started":
                            open_nodes[payload["node"]] = now
                        elif payload["node"] in open_nodes:
                            opened = open_nodes.pop(payload["node"])
                            node_ms[payload["node"]] = (now - opened) * 1000
                    yield frame
            finally:
                meter = record.pop("meter", None)
                record.pop("started", None)
                record.update(
                    {
                        "server_total_ms": (time.perf_counter() - started) * 1000,
                        "events": events,
                        "node_ms": node_ms,
                        "usage": meter.as_log() if meter is not None else None,
                        "unknown_usage_calls": meter.unknown_usage_calls if meter else 0,
                    }
                )
                with timings_path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(record, default=str) + "\n")

    runtime = TimedRuntime()
    app.dependency_overrides[ai_v2.get_ai_runtime] = lambda: runtime
    assert isinstance(app, FastAPI)
    return app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--timings", type=Path, required=True)
    parser.add_argument("--startup", type=Path, required=True)
    args = parser.parse_args(argv)
    import uvicorn

    built = time.perf_counter()
    app = build_app(args.db, args.timings)
    args.startup.write_text(
        json.dumps({"app_import_ms": (time.perf_counter() - built) * 1000}), encoding="utf-8"
    )
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
