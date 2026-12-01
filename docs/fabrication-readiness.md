# Fabrication readiness (`fabrication-001`)

AI-assisted personal hobby and learning pipeline for tracking the printable OpenSCAD parts in `cad/` from parametric design (`R0`) through geometry checks (`R1`), PrusaSlicer estimates (`R2`), owner-measured physical prints (`R3`), and print-card tests (`R4`). None of the parts has been printed, weighed, or tested yet, and none of them is a flight part.

## Readiness levels

Tools can set only `R0` through `R2`. `R3` and `R4` come exclusively from owner-created measurement files under `fabrication/measurements/`, and no tool, agent, or measurement file can ever set `R5`.

| Level | Name | Meaning | Set by |
| --- | --- | --- | --- |
| `R0` | Designed | `.scad` file exists and its Customizer parameters validate via `follow_me.parts`. | Tool |
| `R1` | Geometry checked | Binary STL is closed/manifold, fits the assumed printer bed, and flags overhangs (> 45° off vertical) and thin walls. | Tool |
| `R2` | Slicer estimate | PrusaSlicer headless CLI grams and minutes from the labelled assumed printer profile (estimates, never measured hardware). | Tool |
| `R3` | Printed | Owner measurement file records date, printer, material, measured grams, and measured minutes (roles only, no personal contact info). | Owner |
| `R4` | Tested | Owner measurement file records a passing result for the test on the part's print card. | Owner |
| `R5` | Released | Manual owner release only — rejected automatically if claimed in any measurement file. | Owner (manual only) |

## Pinned toolchain and container support

- **Lockfile:** `fabrication/tools.lock.json` pins Ubuntu 24.04 apt packages `prusa-slicer=2.7.2+dfsg-1build2`, `blender=4.0.2+dfsg-1ubuntu8`, and `python3-numpy=1:1.26.4+ds-6ubuntu1` (required by Blender's `io_scene_gltf2` GLB exporter under `--no-install-recommends`). Official `blender.org` downloads return HTTP 403 to automated fetches, so Ubuntu apt is the pinned route.
- **Install script:** `bash tools/install_fab_tools.sh [--slicer-only | --blender-only] [--profile PROFILE] [--dry-run | --check]`.
- **Shared dev container:** `.agent-containers/image/Dockerfile` exposes opt-in `ARG WITH_FAB_TOOLS=0` so the default image stays small. Because that base image uses Debian bookworm, its `prusa-slicer`/`blender` versions are older than Ubuntu 24.04; Blender turntable PNGs are build-time visual previews and are not byte-pinned across OS releases.
- **CI workflow:** `.github/workflows/site.yml` installs the pinned Ubuntu 24.04 tools, builds `_site` with `--vendor --render-parts --render-previews`, and verifies `fabrication/readiness.json` byte-for-byte against the rendered STLs and PrusaSlicer.

## Current status (`fabrication/readiness.json`)

- **Assumed printer profile:** `fabrication/printer-profile.json` (`220 × 220 × 250 mm` bed, `0.4 mm` nozzle, PLA/PETG, clearly labelled `assumed: true` pending real FAU engineering / IEEE club printer specs).
- **Catalog policy:** `bom/catalog.json` estimates are kept untouched alongside PrusaSlicer estimates until physical printed weights exist; discrepancies above 20%, solid-mass overestimates, or material mismatches are flagged in `fabrication/readiness.json` and on `parts.html`.

| Part | Level | Default size (mm) | R2 slicer estimate (assumed profile) | Catalog estimate (kept) | Automated flags |
| --- | --- | --- | --- | --- | --- |
| `flex_test_bars` | `R2` | `80 × 40 × 4` | `7.47 g PLA`, `40.0 min` (`40m 2s`) | None | None |
| `fit_gauge` | `R2` | `48 × 39 × 3` | `4.68 g PLA`, `38.2 min` (`38m 12s`) | None | None |
| `thrust_stand` | `R2` | `103 × 80 × 20` | `36.16 g PETG`, `176.1 min` (`2h 56m 4s`) | `80 g PLA` (`thrust_stand_make`) | `60.07 mm²` counterbore overhangs (90°); catalog > 100% solid (~55.04 g PLA); slicer 54.8% below catalog; PETG card vs PLA catalog |
| `tag_enclosure` | `R2` | `50.6 × 91.2 × 15.7` | `13.33 g PLA`, `79.9 min` (`1h 19m 53s`) | `25 g PLA` (`tag_enclosure_printed`) | `17.1 mm²` USB slot bridge overhang (90°); `1.2 mm` lid lip < 3×0.45 mm perimeter advisory; catalog > 100% solid (~14.41 g PLA); slicer 46.7% below catalog |

## Hole-gauge suggestions and recording prints

1. Print `fit_gauge.scad` first and record your sliding-fit clearances (`M2`, `M2.5`, `M3`, `M4`) using the **Record a print** form on `parts.html` (which runs completely in the browser and downloads `fit_gauge.json` without uploading anything) or by copying `fabrication/measurement-template.json`.
2. Save the file to `fabrication/measurements/fit_gauge.json` and run:
   ```bash
   PYTHONPATH=src python3 -m follow_me.fabrication check
   PYTHONPATH=src python3 -m follow_me.fabrication slice
   PYTHONPATH=src python3 -m follow_me.fabrication report --stl-dir _site/parts --slice --check
   ```
3. Once `fit_gauge.json` exists, `follow_me.fabrication` outputs suggested clearance parameters for `thrust_stand` (`bolt_d`, `motor_screw_d`) and `tag_enclosure` (`fit` and hidden `screw_pilot`) marked `auto_applied: false` — suggestions are never written into `cad/*.scad` automatically.
