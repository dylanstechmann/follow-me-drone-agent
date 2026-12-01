# Aggregate fleet coverage over the pinned survey fixtures

`follow_me.fleet_survey` is a synthetic bookkeeping increment over the three
fixed invented fixtures described in [survey-replay.md](survey-replay.md). It
does not change the pinned receipt, manifest, or fixture bytes, and it never
controls a vehicle or a flight.

Each fixture in the fixed registry is assigned one deterministic synthetic
vehicle ID (`synthetic-vehicle-01` through `synthetic-vehicle-03`). The module
replays every fixture through the same offline point-model diagnostics as
`follow_me.survey_receipt.survey_coverage()` and aggregates the per-vehicle
results into one fleet document:

```sh
PYTHONPATH=src python3 -m follow_me.fleet_survey --out fleet-coverage.json
PYTHONPATH=src python3 -m follow_me.fleet_survey --out fleet-coverage.json --json
```

`--out PATH` is required and writes a new file exclusively: the destination
must not already exist, must be a regular file, and the write is bounded to
16,384 bytes. Without `--json` the command prints a one-line deterministic
summary; with `--json` it prints the exact document text that was written.
Exit status 0 means the document was written, and status 1 reports a read or
write failure. The default fixture's receipt and manifest digests are
unchanged by this aggregation.

The document schema is `follow-me-synthetic-fleet-coverage/1`. It contains:

- `vehicles`: one entry per fixture with `vehicle_id`, `fixture_id`,
  `domain_target`, `receipt_sha256`, `evidence_sha256`, `gpx_sha256`, `fixes`,
  `skipped`, `duration_s`, `gap_threshold_s`, `max_inter_fix_gap_s`,
  `gap_count_over_threshold`, `has_unlocated_skips`, `coverage_confirmed`, and
  `aggregate_only_scope`.
- `fleet_totals`: descriptive sums only (vehicle count, fixes, skipped,
  duration, gap count over threshold, maximum inter-fix gap, and counts of
  vehicles with unlocated skips or synthetic coverage confirmation).
- Explicit flags: `controls_robot_or_flight`, `resolves_human_gate`,
  `physical_operation_authorized`, and `fleet_autonomy_validated` are all
  `false`; `aggregate_only_scope` is `true`.

`coverage_confirmed` is a synthetic bookkeeping state, true only when a
fixture's replay skipped no input points. A survey with
`has_unlocated_skips: true` is never marked confirmed and always needs review,
because the skipped points are not located. The totals never upgrade an
unlocated-gap survey into a confirmed one.

**The fleet document is aggregate simulation bookkeeping.** It is not survey
control, physical coverage, flight evidence, fleet-autonomy validation, or
authorization for any real operation.

## Gap-distribution fixtures: identical aggregate counts, different skip distributions

Two additive synthetic fixtures exercise the coverage-gap summary without
joining the fleet document:

- `bunker-corridor-gap-cluster-survey.gpx`: two adjacent dropped points, one
  contiguous loss, leaving a single 3.0 s inter-fix gap.
- `bunker-corridor-gap-spread-survey.gpx`: two separated dropped points with a
  two-second sampling step, two isolated losses, leaving a 3.0 s gap at one
  place and a 2.0 s gap at another.

Both fixtures replay to the same aggregate gap counts under the default
2-second threshold: `fixes: 10`, `skipped: 2`, `gap_count_over_threshold: 1`,
and `max_inter_fix_gap_s: 3.0`. Their underlying inter-fix gap vectors differ
(`[1, 1, 1, 3, 1, 1, 1, 1, 1]` versus `[1, 1, 1, 3, 1, 2, 1, 1, 1]`), but the
receipt, evidence manifest, and coverage summary expose only the aggregate
counts: no gap vector, no per-skip entries, and no skip locations. An aggregate
count therefore cannot localize a gap or tell a single contiguous loss from
spread losses, and both surveys carry `has_unlocated_skips: true`, so neither
is ever marked confirmed.

The two fixtures are deliberately not part of the fleet document. The
`FIXTURES` registry stays at the three pinned fixtures above, so the fleet
document and the downstream `humanoid-robotics` fleet audit (which expects
`synthetic-vehicle-01` through `synthetic-vehicle-03` for exactly those three
fixture IDs) are unchanged. Replay the new fixtures through the same receipt
and coverage commands:

```sh
PYTHONPATH=src python3 -m follow_me.survey_receipt --fixture bunker-corridor-gap-cluster --coverage-out cluster-coverage.json
PYTHONPATH=src python3 -m follow_me.survey_receipt --fixture bunker-corridor-gap-spread --coverage-out spread-coverage.json
```

**The same limitation applies to the fleet document**: equal `skipped` or
`gap_count_over_threshold` totals across surveys do not show where missing
coverage is, and never upgrade an unlocated-gap survey to confirmed.
