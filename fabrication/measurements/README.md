# Owner print measurements (`R3` / `R4`)

No physical prints have been recorded yet, so this folder contains no measurement JSON files.

## How to record a real print

1. Either copy `../measurement-template.json` or fill out the **Record a print** form on the website's `parts.html` page (it runs completely in your browser and downloads a JSON file without uploading anything).
2. Save the completed file here as `<part_id>.json` (for example `fit_gauge.json`, `flex_test_bars.json`, `thrust_stand.json`, or `tag_enclosure.json`).
3. Use roles only (`owner`, `ieee-member`, etc.) — never add personal names, email addresses, phone numbers, or addresses.
4. Run the readiness checker to verify the measurement and regenerate `fabrication/readiness.json`:

```bash
PYTHONPATH=src python3 -m follow_me.fabrication check
```

## Level rules

- Tools can advance a part only through **R0** (Designed), **R1** (Geometry checked), and **R2** (Slicer estimate).
- A valid file in this directory with `printed.measured_grams`, `printed.measured_minutes`, `printed.date`, `printed.printer`, and `printed.material` advances that part to **R3 (Printed)**.
- Setting `test.completed: true`, `test.passed: true`, and `test.date` (after running the test on the part's print card) advances that part to **R4 (Tested)**.
- **R5 (Released)** can never be set by a tool, an agent, or a measurement file; release is strictly a manual owner decision.
- Once `fit_gauge.json` records `hole_gauge_results` (`M2`, `M2.5`, `M3`, `M4` sliding-fit clearances in mm), the checker emits non-automatic hole-size suggestions for `thrust_stand` and `tag_enclosure`.
