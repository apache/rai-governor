# Evaluating scans (Touchstone)

Touchstone scores an ASVS scan against maintainers' labels for the same commit. Governor shows its verdict; it doesn't compute it.

## What a run returns

The ASVS orchestrator returns Touchstone's evaluation in its result, as `touchstone`:

```json
{
  "touchstone": {
    "verdict": "out_of_bounds",
    "kinds": ["broken", "range"],
    "reasons": ["3 sections skipped", "recall 0.41 below its usual 0.62-0.80"],
    "metrics": {
      "recall":      {"value": 0.41, "low": 0.33, "high": 0.50, "held_out": {"value": 0.38, "low": 0.20, "high": 0.55}},
      "repeat_rate": {"value": 0.12, "low": 0.05, "high": 0.20},
      "precision":   {"value": 0.70, "low": 0.61, "high": 0.78},
      "stability":   {"value": 0.88, "low": 0.80, "high": 0.94}
    },
    "canaries_regressed": ["session-fixation"],
    "config_hash": "a1b2c3d4e5f6a7b8",
    "labels": {"commit": "bc814c4", "count": 150}
  }
}
```

| Field | Values |
|---|---|
| `verdict` | `ok`, `out_of_bounds` or `not_comparable`. Anything else and Governor shows nothing |
| `kinds` | any of `broken` (too many sections failed; decided automatically), `drift` (labels for another commit; automatic, verdict `not_comparable`), `range` (recall, repeat rate or findings count outside earlier same-configuration runs; a person confirms), `canary` (a known-valid finding the last same-configuration run found is missing; a person confirms). Others are dropped |
| `reasons` | short sentences; lists show the first eight, cut to 200 characters |
| `metrics` | each optional: `value`, `low`, `high`, and `held_out` with the same three |
| `canaries_regressed`, `config_hash`, `labels` | optional |

## Where Governor shows it

- **Run page:** a Touchstone card with the verdict, kinds, reasons, metrics with their intervals, the known-valid findings it missed, the configuration and the labels.
- **Runs, and the run band over Findings and Browse when they are filtered to a run:** a chip for a run that is out of bounds or not comparable, with the reasons. Nothing for `ok`. A run's own page shows the card on its Report tab when the verdict isn't `ok`, and always under Details.

The run record keeps the verdict, kinds and reasons beside the result, so run lists show them without reading results.

## Verdicts in memory

Touchstone also writes each verdict to memory, one entry per run, with origin `touchstone:verdict:<owner/repo>`. Its body is numbers only: the verdict, reasons, metrics, configuration and run id. Known-valid findings it missed stay in Touchstone's data store, since they name findings.

An entry whose origin starts `touchstone:` is kept apart:

- Not in Review or its count: it's a score, so there's nothing to curate.
- Not in Ask, and not in any search, a person's or an agent's, unless an origin in it names `touchstone:` (`origins=["touchstone:*"]`). So no prompt picks one up by accident.
- In Browse under **Touchstone verdicts**.

## Holding decisions out

A scan is told earlier decisions: the "already decided" list of findings marked false positive, duplicate or by design, and the guidance digest. So a scan that repeats fewer dismissed findings may have learned, or may only have obeyed the list. To tell them apart, hold some decisions out.

Under **More options** on a finding, **Hold out from scans (evaluation)** records the decision as usual, with `holdout: true` in it, and writes no guidance, since scans would read that. Findings shows it as held out, and the digest panel doesn't count it.

What the pipeline does with it:

- The "already decided" list, the digest and the digest's trigger skip a decision with `holdout`. Compare's matching and Findings treat it as any other decision.
- Touchstone reports held-out and shown decisions apart (`held_out` in each metric).
- A held-out decision counts as shown once its finding has been found again by three later scans (`seen_in_runs`), so a false positive isn't reported for ever.

To lift a hold-out sooner, reopen the decision in Findings and record it again without the box ticked.
