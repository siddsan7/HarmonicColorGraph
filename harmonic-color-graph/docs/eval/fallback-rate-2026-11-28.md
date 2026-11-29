# Explanation fallback rate — 2026-11-28

Keeping the claims that pass validation, and listing citable facts and song
identities up front, cut template answers caused by rejected claims from 22.2%
to 4.8% of answerable requests. The judge found no unsupported claims. The
validator, benchmark, scorer and thresholds are unchanged. This is development
evidence on the seeded benchmark, not production traffic.

## Protocol

`python -m tests.eval.model_ab --fixture --repeats 3 --judge-samples` with two
identical arms (`a`, `b`: Haiku 5.5 + Sonnet 5.5, production's pair), run on:

- **before**: `main` at `7a95f1f`, cost cap $7;
- **after**: `claude/explanation-citable-hints-v2` (PR #92, on #91's per-claim
  validation, which keeps passing claims), cost cap $7.

Causes come from `python -m tests.eval.fallback_report <cases.jsonl>` (PR #87).
"Answerable" excludes clarifying questions, which fall back by design. Each
arm-repeat (about 38 answerable cases) stands in for one "day" when checking
the daily ceiling.

The before run reached its cap after 184 of 240 cases (two full repeats and
part of the third in each arm). The after run completed all 240.

## Results

| Run | Answerable | Rejected | Outage | Clarify | Rejected rate | Per arm-repeat |
|---|---:|---:|---:|---:|---:|---|
| before | 176 | 39 | 1 | 8 | 22.2% | 23.7, 18.4, 16.7, 21.1, 28.9, 16.7% |
| after | 227 | 11 | 0 | 13 | 4.8% | 5.3, 5.4, 0.0, 10.5, 5.3, 2.6% |

- Rejection codes, before: chord_provenance 19, song_provenance 16,
  theory_registry 12. After: chord_provenance 8, theory_registry 3,
  song_provenance 0.
- The one before outage was `explanation_model_failed:AnthropicTimeoutError`.
- F76 thresholds: after arm `b` passed 3/3 repeats; arm `a` passed 2/3. Its
  failing repeat misrouted one case (routing 97.5%, so tool correctness fell
  below 100%), which is the intent step, not explanation. Theory validity and
  fact coverage stayed 100% in every repeat of both runs.

## Faithfulness judge

`tests.eval.batch_judge` (Opus 5.5, effort high) graded the first 30 after-run
answers (the full set's worst-case bound was $17.57, over the $3 cap).

| Arm | Claims | Supported | Partially | Unsupported |
|---|---:|---:|---:|---:|
| a | 38 | 35 | 3 | 0 |
| b | 27 | 22 | 5 | 0 |

Unsupported claims: 0/65, matching the previous 0/83 for this model pair.

## Targets

| Target | Result | Met |
|---|---|---|
| Rejected-claim fallbacks p50 ≤ 5% | 5.3% median per arm-repeat (4.8% pooled) | No, just above |
| No day above 8% | Worst arm-repeat 10.5% (4 of 38) | No |
| Outage fallbacks 0%, with alert | 0 after; alert on any outage (PR #87) | Yes in this run |
| Unsupported claims about 0 | 0/65 | Yes |

The remaining misses are mostly whole drafts whose every claim names a chord
symbol absent from the tool evidence. With about 38 answerable cases per
repeat, one case moves the rate by 2.6 points, so a single-repeat 8% ceiling
is noisy at this sample size. The after run does not separate #91's partial
answers from #92's hints.

Cost: before $5.52, after $4.30, judge $0.86 (total $10.68).
