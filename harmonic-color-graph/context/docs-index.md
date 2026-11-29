# Documentation index

Read only the rows relevant to the task. Paths are relative to this document.

| When needed | Reference | Contents |
|---|---|---|
| Need M5 history or corpus caveats | [HANDOFF](HANDOFF.md) | Historical product context; active workstream is the root resume packet |
| Implement a feature | [Plan index](../feature-specs/v2-implementation-plan.md) | Milestones and feature acceptance checks |
| Start M6/F60 | [M6](../feature-specs/v2/M6.md) | Generator, playback, explorer requirements |
| Understand user goals or scope | [Project overview](project-overview.md) | Product requirements |
| Change service, storage, or deployment boundaries | [Architecture](architecture.md), [ADRs](../docs/adr/) | Invariants and decisions |
| Change UI behavior or visuals | [Design guide](../docs/frontend-design-guide.md), [review implementation](../docs/frontend-review-implementation.md), [UI context](ui-context.md) | Shared design, R01–R22 behavior/evidence and existing product conventions |
| Implement code in an unfamiliar area | [Code standards](code-standards.md) | Local implementation conventions |
| Prepare release or PR | [Workflow](ai-workflow-rules.md) | Review and shipping requirements |
| Check a recurring trap or identifier | [Gotchas](brain/gotchas.json), [facts](brain/facts.json) | Search for the affected subsystem |
| Locate implementation topology | [Code map](../docs/codemap.html) | As-built boundaries and flows |
| Select broad milestone scope | [Roadmap](../docs/roadmap-v2.md) | Target architecture and product direction |
| Close M0–M7 gaps | [Completion checklist](../docs/m0-m7-completion-checklist.md) | Ready work, human inputs, live acceptance, and evidence ledger |
| Diagnose assistant intent or recommendation latency | [Intent recovery](../docs/eval/intent-reliability-2026-10-19.md) | Offline before/after evidence, profiling boundaries, residual failures and live acceptance limits |
| Evaluate stronger candidate intent ranking | [Ranking experiment](../docs/eval/ranking-experiment-2026-10-20.md) | Frozen local development/test protocol, quality tradeoffs and promotion decision |
| Improve assistant metrics | [Metric improvement plan](../docs/eval/metric-improvement-plan-2026-10-20.md) | Classic methods, code-specific decisions, metric owners and acceptance limits |
| Measure or reduce assistant response time | [Assistant latency](../docs/eval/assistant-latency-2026-11-29.md) | Latency harness, targets, baseline and per-change before/after numbers |
| Choose assistant models or effort | [Model comparison](../docs/eval/model-comparison-2026-11-28.md) | Paired Haiku/Sonnet 5.5 results, batch judge findings and spend |
| Review current ranking and coverage results | [Ranking and coverage follow-up](../docs/eval/ranking-coverage-followup-2026-10-20.md) | Frozen bounded selection, independent validation, rejected retrieval approaches and intent-score bounds |
| Investigate prior behavior | [Historical tracker](history/2026-09-26/progress-tracker.md) | Completed work and measurements |
| Change corpus load behavior | [Corpus report](../docs/eval/corpus-cv-2026-09-a.md) | Prior load failures, limits, results |
| Change hosted services | [Runbooks](../docs/runbooks/) | Deployment and database operations |

The ignored root `AGENTS.override.md` is the local workstream selector. The
archived plan and handoff record past instructions and observations; they are
not an automatic reading or authorization requirement.
