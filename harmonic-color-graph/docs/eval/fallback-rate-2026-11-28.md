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

| Run | Answerable | Rejected | Outage | No evidence | Clarify | Rejected rate | Per arm-repeat |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| before | 176 | 39 | 1 | 0 | 8 | 22.2% | 23.7, 18.4, 16.7, 21.1, 28.9, 16.7% |
| after | 227 | 11 | 0 | 0 | 13 | 4.8% | 5.3, 5.4, 0.0, 10.5, 5.3, 2.6% |

Matching the 184 cases by arm, repeat and case ID gives 39/176 (22.2%)
before and 10/175 (5.7%) after. One matched case was routed to clarification
in the after run, which reduced the answerable count by one.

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

The final repair failed for all 11 rejected responses. Eight had
`chord_provenance` errors, including six on two generation requests.
`generate-06` (E minor) fell back in four of six repeats, and `generate-03`
(A minor) in two of six. An offline check with saved tool evidence reproduced
the same error when a valid bass-motion claim added “in E minor” or “in A
minor”. The validator reads the key root as a chord symbol. The artifacts
preserve the rejection codes and final responses. They do not preserve the
rejected drafts, so the offline example identifies a prompt change to test
rather than the cause of those six failures.

With about 38 answerable cases per repeat, one case moves the rate by 2.6
percentage points. The after run measures the combined effect of #91 and
#92.

Cost: before $5.52, after $4.30, judge $0.86 (total $10.68).


## November 29 follow-up

Commit `eeab75a` gives the explanation model the exact names of evidenced
registered relationships and asks it to copy tool chord and figure spellings.
If a chord claim fails validation, the repair describes an observed feature
using chord positions or harmonic roles. The model can still cite an evidenced
relationship and use its exact name and ID. The validator and one-retry limit
are unchanged.

The seeded fixture ran three separate 40-case repeats per arm. Both arms ran
the same revised code and default-effort Haiku 5.5 and Sonnet 5.5 pair. The
second repeat reversed the configured arm order. Fallback causes use the
classifier from PR #87 at `2ca7e40`.

| Repeat | Arm a rejected | Arm b rejected |
|---|---:|---:|
| 1 | 0/38 (0%) | 1/38 (2.6%) |
| 2 | 1/38 (2.6%) | 0/38 (0%) |
| 3 | 0/38 (0%) | 1/38 (2.6%) |
| Total | 1/114 (0.9%) | 2/114 (1.8%) |

All 240 cases completed. The classifier counted 12 clarifications, zero
outages, zero no-evidence fallbacks and zero prompt-limit fallbacks. Rejected
fallbacks were 3/228 (1.3%) pooled, with a 1.3% median and 2.6% worst repeat.
All six repeats passed the F76 thresholds, including the required theory
tags. The median and per-repeat rejection targets were met on this fixture.

Both minor-key generation cases returned validated explanations in all six
arm-repeats. All three remaining rejected responses were from `compare-03`
and carried `song_provenance` errors. The validator still dropped individual
chord and theory claims in some responses that kept other valid claims.

The previous run measured 11/227 (4.8%) rejected fallbacks. Both follow-up
arms used the revised prompt, so the comparison with the previous run uses
separate model samples. The fixture rates do not establish production daily
rates.

Opus 5.5 graded the first 30 eligible answers from repeat 1 at high effort
(15 per arm). It marked 57 claims supported, 10 partially supported and 0
unsupported, out of 67 claims. The $0.83 metered cost stayed within the $3 cap
($2.9024 upper bound at submission). This sample is model-graded evidence
for the selected answers.

The three follow-up repeats cost $4.11, and the judge cost $0.83. The total
was $4.94.
