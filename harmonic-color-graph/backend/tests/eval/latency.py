"""Repeatable assistant latency harness for `POST /v2/ai/query` (SSE).

Run from backend/:

    python -m tests.eval.latency --requests 50 --cold 3 --max-cost-usd 2

Each run starts the real FastAPI app under uvicorn on 127.0.0.1 through
`tests.eval.latency_server` (SQLite audit store, seeded F76 tools, models from
the environment). The client records, per request, the time from sending the
POST to the first response byte, the first `candidates` event, the first
explanation text (`claim` or `partial`) and the `final` event. The server
writes per-node, per-model-call and preflight timings, which are joined on the
query ID. Cold samples each use a fresh server process and include process
start-up; warm samples reuse one process after one unrecorded warm-up request.

Without ANTHROPIC_API_KEY the workflow uses its deterministic fallback, which
is free and useful for checking the harness itself, not for model latency.
Seeded tools are in memory, so tool and DB time is lower than in production.

`--base-url https://… --cold 0` skips the local server and sends the same
inputs to a deployed API (client timings only; read its audit log for cost
and server timings). Deployed rate limits and budgets apply, and the run
stops at the first non-200. Use `--input-offset` to continue a split run.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import socket
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from statistics import mean
from typing import Any

import httpx

from tests.eval.ai import CORPUS, load_cases
from tests.eval.ai_diagnostics import evaluation_models

READY_TIMEOUT_S = 120
REQUEST_TIMEOUT_S = 90
TARGETS_MS = {
    "candidates_ms": (1000, 2000),
    "text_after_candidates_ms": (1500, 3000),
    "final_ms": (None, 5000),
}


def percentile(values: list[float], fraction: float) -> float | None:
    """Nearest-rank percentile; None for an empty sample."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return ordered[rank - 1]


def _stats(values: list[float]) -> dict[str, Any]:
    return {
        "n": len(values),
        "p50": percentile(values, 0.5),
        "p95": percentile(values, 0.95),
        "mean": mean(values) if values else None,
        "max": max(values) if values else None,
    }


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Server:
    """One uvicorn process; `startup_ms` covers spawn until /health answers."""

    def __init__(self, workdir: Path) -> None:
        self.workdir = workdir
        self.port = _free_port()
        self.timings = workdir / "server-timings.jsonl"
        self.startup = workdir / "startup.json"
        self.read = 0
        env = {**os.environ, "DATABASE_URL": f"sqlite+pysqlite:///{workdir / 'hcg.db'}"}
        env.setdefault("REDIS_URL", "")
        started = time.perf_counter()
        self.process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "tests.eval.latency_server",
                "--port",
                str(self.port),
                "--db",
                str(workdir / "hcg.db"),
                "--timings",
                str(self.timings),
                "--startup",
                str(self.startup),
            ],
            cwd=Path(__file__).resolve().parents[2],
            env=env,
        )
        deadline = started + READY_TIMEOUT_S
        while True:
            if self.process.poll() is not None:
                raise RuntimeError("Latency server exited during start-up")
            try:
                if httpx.get(f"{self.url}/health", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if time.perf_counter() > deadline:
                self.stop()
                raise TimeoutError("Latency server did not become ready")
            time.sleep(0.05)
        self.startup_ms = (time.perf_counter() - started) * 1000
        self.app_import_ms = json.loads(self.startup.read_text(encoding="utf-8"))["app_import_ms"]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def server_records(self) -> dict[str, dict[str, Any]]:
        if not self.timings.exists():
            return {}
        rows = [json.loads(line) for line in self.timings.read_text("utf-8").splitlines() if line]
        return {row["query_id"]: row for row in rows}

    def stop(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()


def query(client: httpx.Client, url: str, text: str) -> dict[str, Any]:
    """Send one query and record client-side event times in ms after sending.

    Reuse one client: creating an httpx client loads the certificate bundle,
    which took ~300 ms per request on Windows and is not request latency.
    """
    marks: dict[str, float | None] = {
        "first_byte_ms": None,
        "candidates_ms": None,
        "first_text_ms": None,
        "final_ms": None,
    }
    claims = 0
    query_id = None
    final: dict[str, Any] | None = None
    status = None
    started = time.perf_counter()
    kind = ""
    data: list[str] = []
    with client.stream(
        "POST",
        f"{url}/v2/ai/query",
        json={"query": text},
        headers={"Accept": "text/event-stream"},
        timeout=REQUEST_TIMEOUT_S,
    ) as response:
        status = response.status_code
        buffer = ""
        for chunk in response.iter_text():
            now = (time.perf_counter() - started) * 1000
            if marks["first_byte_ms"] is None:
                marks["first_byte_ms"] = now
            buffer += chunk
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                line = line.rstrip("\r")
                if line.startswith("event:"):
                    kind = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].lstrip())
                elif not line and data:
                    payload = json.loads("\n".join(data))
                    query_id = payload.get("query_id", query_id)
                    if kind == "candidates" and marks["candidates_ms"] is None:
                        marks["candidates_ms"] = now
                    if kind == "claim":
                        claims += 1
                    if (
                        kind in {"claim", "partial"}
                        and (payload.get("text") or payload.get("claim"))
                        and marks["first_text_ms"] is None
                    ):
                        marks["first_text_ms"] = now
                    if kind == "final":
                        marks["final_ms"] = now
                        final = payload["response"]
                    kind, data = "", []
    row: dict[str, Any] = {"status": status, "query_id": query_id, **marks, "claim_events": claims}
    if marks["candidates_ms"] is not None and marks["first_text_ms"] is not None:
        row["text_after_candidates_ms"] = marks["first_text_ms"] - marks["candidates_ms"]
    if final is not None:
        row.update(
            {
                "route": final["route"],
                "fallback": final["fallback"],
                "claims": len(final["claims"]),
                "errors": final["errors"],
            }
        )
    return row


def _cost(record: dict[str, Any] | None) -> Decimal:
    usage = (record or {}).get("usage") or {}
    return Decimal(str(usage.get("cost_usd") or "0"))


def _join(row: dict[str, Any], record: dict[str, Any] | None) -> dict[str, Any]:
    if record is None:
        return row
    usage = record.get("usage") or {}
    node_total = sum(record.get("node_ms", {}).values())
    return {
        **row,
        "server": {
            "preflight_ms": record.get("preflight_ms"),
            "total_ms": record.get("server_total_ms"),
            "node_ms": record.get("node_ms", {}),
            "outside_nodes_ms": record.get("server_total_ms", 0) - node_total,
            "model_calls": record.get("model_calls", []),
            "events": record.get("events", []),
            "tokens_in": usage.get("tokens_in"),
            "tokens_out": usage.get("tokens_out"),
            "model_usage": usage.get("model_usage"),
            "cost_usd": str(_cost(record)),
        },
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = [row for row in rows if row.get("final_ms") is not None]

    def values(name: str) -> list[float]:
        return [row[name] for row in ok if row.get(name) is not None]

    summary: dict[str, Any] = {
        "requests": len(rows),
        "completed": len(ok),
        "fallbacks": sum(bool(row.get("fallback")) for row in ok),
        "client": {
            name: _stats(values(name))
            for name in (
                "first_byte_ms",
                "candidates_ms",
                "first_text_ms",
                "text_after_candidates_ms",
                "final_ms",
            )
        },
    }
    servers = [row["server"] for row in ok if "server" in row]
    nodes = sorted({node for server in servers for node in server["node_ms"]})
    summary["server"] = {
        "preflight_ms": _stats([s["preflight_ms"] for s in servers if s["preflight_ms"]]),
        "total_ms": _stats([s["total_ms"] for s in servers if s["total_ms"]]),
        "outside_nodes_ms": _stats([s["outside_nodes_ms"] for s in servers]),
        "node_ms": {
            node: _stats([s["node_ms"][node] for s in servers if node in s["node_ms"]])
            for node in nodes
        },
        "model_calls": {
            stage: {
                "latency_ms": _stats(
                    [
                        call["latency_ms"]
                        for s in servers
                        for call in s["model_calls"]
                        if call["stage"] == stage
                    ]
                ),
                "first_item_ms": _stats(
                    [
                        call["first_item_ms"]
                        for s in servers
                        for call in s["model_calls"]
                        if call["stage"] == stage and call.get("first_item_ms") is not None
                    ]
                ),
            }
            for stage in ("intent", "explanation")
        },
        "tokens_in": _stats([s["tokens_in"] for s in servers if s["tokens_in"] is not None]),
        "tokens_out": _stats([s["tokens_out"] for s in servers if s["tokens_out"] is not None]),
    }
    summary["targets"] = {}
    for name, (p50_target, p95_target) in TARGETS_MS.items():
        stats = summary["client"][name]
        summary["targets"][name] = {
            "p50_target": p50_target,
            "p95_target": p95_target,
            "p50_met": None
            if p50_target is None or stats["p50"] is None
            else stats["p50"] <= p50_target,
            "p95_met": None if stats["p95"] is None else stats["p95"] <= p95_target,
        }
    return summary


def _fmt(value: float | None) -> str:
    return "-" if value is None else f"{value:,.0f}"


def render_markdown(report: dict[str, Any]) -> str:
    base_url = report.get("base_url")
    if base_url:
        data = f"Data: deployed API at {base_url}; no server timings."
        cost = f"Charged against the cap: ${report['cost_usd']} (estimate, cap "
        cost += f"${report['max_cost_usd']}); read the deployed audit log for metered cost."
    else:
        data = "Data: seeded F76 fixture, local SQLite, uvicorn on 127.0.0.1."
        cost = f"Metered model cost: ${report['cost_usd']} (cap ${report['max_cost_usd']}). "
        cost += f"Cold idle before first query: {report['cold_idle_s']} s."
    lines = [
        f"# Assistant latency - {report['ran_at']}",
        "",
        f"Label: `{report['label']}`. Mode: {report['mode']}. Models: {report['models']}. {data}",
        cost,
        "",
    ]
    if report.get("stopped_for_status"):
        lines += [f"Stopped at HTTP {report['stopped_for_status']}.", ""]
    for phase in ("warm", "cold"):
        summary = report[phase]["summary"]
        lines += [
            f"## {phase.title()} ({summary['completed']}/{summary['requests']} completed, "
            f"{summary['fallbacks']} fallbacks)",
            "",
            "| Client metric (ms) | n | p50 | p95 | max |",
            "|---|---:|---:|---:|---:|",
        ]
        for name, stats in summary["client"].items():
            lines.append(
                f"| {name} | {stats['n']} | {_fmt(stats['p50'])} | {_fmt(stats['p95'])} "
                f"| {_fmt(stats['max'])} |"
            )
        server = summary["server"]
        lines += ["", "| Server timing (ms) | n | p50 | p95 |", "|---|---:|---:|---:|"]
        for name in ("preflight_ms", "total_ms", "outside_nodes_ms"):
            stats = server[name]
            lines.append(f"| {name} | {stats['n']} | {_fmt(stats['p50'])} | {_fmt(stats['p95'])} |")
        for node, stats in server["node_ms"].items():
            lines.append(
                f"| node {node} | {stats['n']} | {_fmt(stats['p50'])} | {_fmt(stats['p95'])} |"
            )
        for stage, calls in server["model_calls"].items():
            for metric, stats in calls.items():
                lines.append(
                    f"| model {stage} {metric} | {stats['n']} | {_fmt(stats['p50'])} "
                    f"| {_fmt(stats['p95'])} |"
                )
        lines.append("")
    cold = report["cold"]
    if cold["startup_ms"]:
        startup = _fmt(percentile(cold["startup_ms"], 0.5))
        imports = _fmt(percentile(cold["app_import_ms"], 0.5))
        lines += [
            f"Cold process start (spawn to /health): p50 {startup} ms; "
            f"app import p50 {imports} ms.",
            "",
        ]
    lines += ["## Targets (warm)", "", "| Metric | p50 target | p50 met | p95 target | p95 met |"]
    lines.append("|---|---:|---|---:|---|")
    for name, target in report["warm"]["summary"]["targets"].items():
        lines.append(
            f"| {name} | {_fmt(target['p50_target'])} | {target['p50_met']} "
            f"| {_fmt(target['p95_target'])} | {target['p95_met']} |"
        )
    return "\n".join(lines) + "\n"


def run(
    *,
    requests: int,
    cold: int,
    max_cost_usd: Decimal,
    label: str,
    inputs: list[str],
    cold_idle_s: float = 0,
    base_url: str | None = None,
    input_offset: int = 0,
    warmup: bool = True,
    remote_cost_usd: Decimal = Decimal("0.05"),
) -> dict[str, Any]:
    """Run cold then warm samples; with `base_url`, only query that API.

    A remote API exposes no per-request timings or usage, so each remote
    request is charged `remote_cost_usd` against the cap; read the deployed
    audit log for the metered cost. Remote runs stop at the first non-200.
    """
    if max_cost_usd <= 0:
        raise ValueError("Cost cap must be positive")
    if base_url and cold:
        raise ValueError("Cold samples start local processes; use --cold 0 with --base-url")
    spent = Decimal(0)
    worst = Decimal("0.05")
    stopped_for_cost = False
    stopped_for_status: int | None = None

    def affordable() -> bool:
        # Next request may cost up to twice the most expensive one seen so far.
        return spent + 2 * worst <= max_cost_usd

    def account(record: dict[str, Any] | None) -> None:
        nonlocal spent, worst
        cost = remote_cost_usd if base_url else _cost(record)
        if record and record.get("unknown_usage_calls"):
            cost = max(cost, Decimal("0.25"))
        spent += cost
        worst = max(worst, cost)

    cold_rows: list[dict[str, Any]] = []
    startup_ms: list[float] = []
    import_ms: list[float] = []
    for index in range(cold):
        if not affordable():
            stopped_for_cost = True
            break
        with tempfile.TemporaryDirectory(prefix="hcg-latency-") as workdir:
            server = Server(Path(workdir))
            try:
                startup_ms.append(server.startup_ms)
                import_ms.append(server.app_import_ms)
                # An instance often answers other routes before its first assistant query.
                time.sleep(cold_idle_s)
                with httpx.Client() as client:
                    row = query(client, server.url, inputs[index % len(inputs)])
                record = server.server_records().get(row["query_id"])
                account(record)
                cold_rows.append({"input_index": index % len(inputs), **_join(row, record)})
            finally:
                server.stop()

    warm_rows: list[dict[str, Any]] = []
    warmup_row: dict[str, Any] | None = None
    with contextlib.ExitStack() as stack:
        server: Server | None = None
        if base_url:
            url = base_url.rstrip("/")
        else:
            workdir = stack.enter_context(tempfile.TemporaryDirectory(prefix="hcg-latency-"))
            server = Server(Path(workdir))
            stack.callback(server.stop)
            url = server.url
        client = stack.enter_context(httpx.Client())

        def record_for(row: dict[str, Any]) -> dict[str, Any] | None:
            return server.server_records().get(row["query_id"]) if server else None

        if warmup and affordable():
            warmup_row = query(client, url, inputs[-1])
            account(record_for(warmup_row))
            if base_url and warmup_row["status"] != 200:
                stopped_for_status = warmup_row["status"]
        for index in range(input_offset, input_offset + requests):
            if stopped_for_status is not None:
                break
            if not affordable():
                stopped_for_cost = True
                break
            row = query(client, url, inputs[index % len(inputs)])
            if base_url and row["status"] != 200:
                # A 429 is not latency; it is the deployed rate limit or budget.
                stopped_for_status = row["status"]
                break
            record = record_for(row)
            account(record)
            warm_rows.append({"input_index": index % len(inputs), **_join(row, record)})

    if base_url:
        mode, models = "remote", "as deployed"
    elif os.getenv("ANTHROPIC_API_KEY"):
        mode, models = "live", evaluation_models()
    else:
        mode, models = "offline", "none (deterministic fallback)"
    return {
        "ran_at": datetime.now(UTC).isoformat(),
        "label": label,
        "mode": mode,
        "models": models,
        "base_url": base_url,
        "max_cost_usd": str(max_cost_usd),
        "cost_usd": str(spent),
        "cold_idle_s": cold_idle_s,
        "stopped_for_cost": stopped_for_cost,
        "stopped_for_status": stopped_for_status,
        "warmup": warmup_row,
        "cold": {
            "startup_ms": startup_ms,
            "app_import_ms": import_ms,
            "summary": summarize(cold_rows),
            "rows": cold_rows,
        },
        "warm": {"summary": summarize(warm_rows), "rows": warm_rows},
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m tests.eval.latency", description=__doc__)
    parser.add_argument("--requests", type=int, default=50)
    parser.add_argument("--cold", type=int, default=3)
    parser.add_argument(
        "--cold-idle-s",
        type=float,
        default=0,
        help="Seconds a cold process stays idle after /health before its first query",
    )
    parser.add_argument("--max-cost-usd", type=Decimal, default=Decimal("2"))
    parser.add_argument("--label", default="local")
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--output-dir", type=Path, default=Path(".agent-logs/latency"))
    parser.add_argument(
        "--base-url",
        help="Query this deployed API instead of starting a local server (needs --cold 0)",
    )
    parser.add_argument(
        "--input-offset",
        type=int,
        default=0,
        help="Start the benchmark input cycle here, to continue a run split by rate limits",
    )
    parser.add_argument("--no-warmup", action="store_true", help="Skip the warm-up request")
    parser.add_argument(
        "--remote-cost-usd",
        type=Decimal,
        default=Decimal("0.05"),
        help="Cost charged against the cap per remote request, which reports no usage "
        "(production measured up to $0.034 with Sonnet explanations)",
    )
    args = parser.parse_args(argv)
    inputs = [case["input"] for case in load_cases(args.corpus)]
    report = run(
        requests=args.requests,
        cold=args.cold,
        max_cost_usd=args.max_cost_usd,
        label=args.label,
        inputs=inputs,
        cold_idle_s=args.cold_idle_s,
        base_url=args.base_url,
        input_offset=args.input_offset,
        warmup=not args.no_warmup,
        remote_cost_usd=args.remote_cost_usd,
    )
    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"latency-{args.label}"
    (args.output_dir / f"{stem}.json").write_text(json.dumps(report, indent=2) + "\n", "utf-8")
    (args.output_dir / f"{stem}.md").write_text(render_markdown(report), encoding="utf-8")
    print(render_markdown(report))


if __name__ == "__main__":
    main()
