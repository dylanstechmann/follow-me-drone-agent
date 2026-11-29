# Offline survey replay review

`examples/bunker-corridor-survey.gpx` is a synthetic subsurface-corridor
survey track invented for this repository: every coordinate and timestamp is
made up, it records no real flight, route, person or place, and it was never
flown. It exists so the offline replay viewer can be exercised end to end for
site-survey-shaped traces without any field data.

Review it like any other local trace, under the rules in
[privacy-and-rules.md](privacy-and-rules.md): open the file in the replay
viewer from your own machine, step or scrub the ticks, and use Forget to
discard the opened file and its results. Nothing is uploaded; the viewer makes
no external requests.

A habitat site survey reviewed this way stays a bookkeeping exercise: replay
confirms only that a track's bytes parse and display. It says nothing about
flight safety, vehicle airworthiness, corridor accessibility or any real site.

## Command-line parser and offline simulation

Run the declared fixture through the same GPX parser and kinematic simulation
without a browser or network:

```sh
PYTHONPATH=src .venv/bin/python -m follow_me.recording examples/bunker-corridor-survey.gpx
```

The 2026-11-27 agent-run check parsed 10 fixes and skipped none. It produced a
9-second, 901.9-metre synthetic track sampled every 0.5 seconds, with 9.5
seconds in degraded mode. All 10 fixes used the parser's 5-metre default
accuracy guess because the fixture declares no accuracy field. These numbers
are deterministic software outputs, not measurements of a drone or site.

The parser immediately reduces the invented coordinates and timestamps to
relative offsets and elapsed seconds. This one file is the only exception to
the repository's broad `*.gpx` ignore rule; real GPX recordings and all
`*.trace.json` files remain excluded. Do not generalize the exception to real
survey, home, regular-place, or other location data.

## Course and research evidence receipt

From the project checkout, generate a JSON receipt for the fixed fixture.

```sh
PYTHONPATH=src python3 -m follow_me.survey_receipt
```

To compare a saved copy with the current replay, use the receipt checker. It
reads a regular UTF-8 file and checks the complete generated text, including
the trace digest and aggregate fields. An archive can contain LF, CRLF, or a
mixture. A bare CR fails verification. The command
leaves the archive untouched. Exit status 0 means the copies match and status 1
reports a mismatch or a read error.

```sh
PYTHONPATH=src python3 -m follow_me.survey_receipt > survey-receipt.json
PYTHONPATH=src python3 -m follow_me.survey_receipt --check survey-receipt.json
```

The version-2 receipt (`follow-me-synthetic-survey-receipt/2`) accepts LF, CRLF,
or a mixture of those two line endings. It replaces every CRLF pair with LF
before hashing or parsing, so all accepted forms have the same pinned digest and
receipt. Any CR left after that replacement is a bare CR and is rejected rather
than silently reinterpreted; any other content or oversize input is also refused.
Its `trace_sha256` is SHA-256 over the **complete in-memory trace**, serialized
as compact JSON with sorted keys and `allow_nan=False`. The digest commits to
all internal ticks as well as settings and results, but the receipt emits only
the digest and aggregate fields. It does not emit ticks, coordinates,
route/world/readings, filenames, relative paths, or absolute timestamps.

`trace_settings` records the 0.5-second sampling interval, camera geometry and
margin that determine the follow band, 5-second dead-reckoning and 50-second
return-home fallback thresholds, and the placeholder 10 m/s speed and 90
degree/s yaw-rate limits. `simulation` reports the explicit sample count,
mode durations, follow band, minimum/median/maximum distance, in-band and
too-close shares, and whether return-home was requested.

The 2026-11-28 agent-run receipt had trace SHA-256
`be08325f83cfb019deeb311ed0ea3dbd7684b2dd2d6fd0dcbed61ddd43a73582`,
19 samples, a 3.79–5.05 m band, and minimum/median/maximum distances of
4.42/252.12/489.8 m. Its in-band share was 0.0526, too-close share was 0.0,
and return-home was not requested. Two separate CLI processes produced
byte-identical 1,276-byte standard output. Mode time counts sampled intervals,
including the final sample's interval, so the reported 9.5 seconds in mode and
the 9-second interval between first and last fixes describe separate quantities.

**The distances are sampled 2D point-model diagnostics, not physical clearance
or flight safety.** They do not measure a vehicle, obstacle, corridor, or real
site. The trace digest is safe only for this fixed invented fixture; do not
expand the receipt command or its hash-pin exception to private GPX recordings.
Keep real recordings and their traces private.

## Aggregate evidence manifest for downstream provenance

`--evidence-out PATH` writes an aggregate-only manifest for a later consumer
without changing the receipt on standard output. The destination must not
already exist: the command opens it exclusively and fails closed rather than
replacing an archive. The write is bounded, and only a regular file is
accepted. The receipt text printed to standard output is byte-identical to the
run without the flag.

```sh
PYTHONPATH=src python3 -m follow_me.survey_receipt --evidence-out survey-evidence.json
```

The manifest schema is `follow-me-synthetic-survey-evidence/1`. It carries
`fixture_id`, `receipt_sha256`, `trace_sha256`, `sample_count`,
`sample_interval_s`, `fixes`, `skipped`, `duration_s`, `path_m`, `band_m`,
minimum/median/maximum distance, in-band and too-close shares,
`return_home_requested`, `seconds_in_mode`, `degraded_s`, `accuracy_from`,
`synthetic: true`, and a `boundaries` object with `not_survey_control`,
`not_gate_acceptance`, and `not_flight_evidence` all true. `receipt_sha256` is
SHA-256 over the exact default receipt text in UTF-8 with its single trailing
newline, so it equals the pinned receipt digest above. The manifest contains no
ticks, coordinates, route or world data, filenames, relative or absolute paths,
or absolute timestamps.

The 2026-11-28 agent-run manifest was 856 bytes with SHA-256
`e75cb33acd935201ad55d92549a81b07e7c70f14111c198fe1cb1ad7e2efe973`.
A later wave may let `aerial-workload-study` attach this manifest as synthetic
provenance for OCE work packages BW-005 and BW-021. That attachment would not
resolve any BG quality gate and would not claim survey control, gate
acceptance, flight evidence, or any real-site finding.

Focused survey/recording/simulation testing passed 85 tests on 2026-11-28;
the full Python suite passed 453 tests and the JavaScript suite passed 28.
The subsequent line-ending regression fix passed 14 focused survey tests, the
full 457-test Python suite, and the same 28 JavaScript tests. The archive
checker and this evidence manifest brought the focused survey file to 30 tests,
the full Python suite to 473 tests, and the JavaScript suite to 28 tests.

Downstream consumers can check their archived copy against a fresh replay. For
example, pass the archived `examples/survey-evidence.json` from
`aerial-workload-study` to this command from the drone checkout.

```sh
PYTHONPATH=src python3 -m follow_me.survey_receipt --check-evidence /path/to/survey-evidence.json
```

The checker compares every field and the serialized text, allowing LF and
CRLF. Its exit status is 0 for a match and 1 for unreadable or differing
content. An exact match identifies the aggregate generated by this fixture.
