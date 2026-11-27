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
- **Runs, Memory's Runs tab, and the run band over Browse and Triage:** a chip for a run that is out of bounds or not comparable, with the reasons; Triage also spells them out. Nothing for `ok`.

The run record keeps the verdict, kinds and reasons beside the result, so run lists show them without reading results.

Touchstone writes nothing to memory: entries there go to the review queue and into search. Its history stays in its own data-store namespaces.
