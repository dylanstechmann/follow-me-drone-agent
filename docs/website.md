# The website

A static website for the project on GitHub Pages: https://dylanstechmann.github.io/follow-me-drone-agent/ (live since 2026-10-26). It shows what the repo's code and data say, in the browser, with nothing to install. Like the rest of the repo, it was written by AI coding agents at the owner's direction, and it keeps the same framing: a personal hobby and learning project, nothing has flown, and nothing is claimed to be safe, autonomous or ready to fly.

## Pages

| Page | What it shows | Where the data comes from |
|---|---|---|
| `index.html` | The project, the six gates, what exists and how it was built | Hand-written text, plus the README's "Status" and "How this was built" sections, copied in at each build |
| `replay.html` | One tick at a time: each source's reading and uncertainty, attention, trust, the gate's decision, the fused estimate, the mode and the command. For a simulated follow, also the distance to the rider over time and a top-down view of both paths | A trace of [examples/replay.example.json](../examples/replay.example.json) from `python -m follow_me.replay --json`, and a made-up ride run through the kinematic simulation, with the controller as it is, with a simulated camera as well, and the original controller for comparison ([simulation.md](simulation.md)) |
| `costs.html` | Each pass's core cost, minimum-order cash and shares; cost per drone by number of drones; price freshness; single-supplier parts | The cost model in `src/follow_me/bom.py`, reading `bom/` |
| `camera.html` | A person detector in the visitor's browser, on their camera or a photo. Only the person holding the printed marker is followed; everything else is blurred before it is drawn. The repo's follow logic says what the drone would do. | YOLOX-Nano in onnxruntime-web, js-aruco2 for the marker, and `follow_me.camera_view` run by Pyodide ([camera.md](camera.md)) |
| `scenario.html` | An interactive 3D/SVG field lab for six synthetic follow and retrieval presets, custom target/setting/surface/waterproof/mass settings, zero-upload local `.trace.json` download, playback, two camera modes, telemetry and event navigation | Six deterministic traces from `follow_me.scenario`, generated at build time; custom settings run the same module in a same-origin Pyodide worker ([scenarios.md](scenarios.md)) |
| `parts.html` | Each printable part in 3D with readiness badges (R0–R5), an assumed 220 × 220 mm printer-bed outline, live overhang shading (> 45°), sliders that re-render in the browser, PrusaSlicer R2 estimates alongside catalog estimates, build-time headless Blender turntable PNG/GLB previews, STL/OpenSCAD downloads, and a local-only "Record a print" measurement JSON generator | `cad/*.scad`, `cad/parts.json`, and `fabrication/readiness.json` through `src/follow_me/parts.py`, `src/follow_me/fabrication.py`, and `src/follow_me/website.py`, with STLs and Blender previews rendered at build time |

The replay viewer can also open a trace file the visitor makes from their own log. The file is read in the browser and is not uploaded anywhere:

```
PYTHONPATH=src python3 -m follow_me.replay --json LOG.json > trace.json
```

A raw log is not enough: the trace carries the council's results, so the page never re-implements the logic.

It can also open a GPX recording from a GPS-logging app, or two recordings of the same walk from two phones (the second stands in for the tag, and the note says how far apart the phones were against their reported accuracy). The page runs the repo's own Python in a web worker with Pyodide, which is possible because the package uses only the standard library:
- The worker calls `follow_me.recording.run_gpx`, the same code the tests check and the command line runs, and the viewer draws the trace it returns.
- The file never leaves the tab. The importer keeps only meters and seconds from the first fix.
- Pyodide is about 6.4 MB to download, compressed (13.5 MB unpacked). It is loaded from this site the first time a recording is opened.
- **Forget opened files** removes imported trace/GPX entries and restores the four built-in examples. During an active GPX parse it invalidates the import generation and resets in place, allowing the local worker to finish while ignoring its late trace; an imported trace cannot reappear. Other file resets retain the page-reload behavior.

## How it is built and published

```
PYTHONPATH=src python3 -m follow_me.website          # build into _site/ (ignored by git)
PYTHONPATH=src python3 -m follow_me.website --render-parts   # also fetch the libraries and render the STLs
PYTHONPATH=src python3 -m follow_me.website --render-previews  # also render headless Blender turntable PNGs and GLBs
python3 -m http.server -d _site 8000                 # preview at http://localhost:8000
```

- The pages, styles and scripts live in `site/`. They are plain HTML, CSS and JavaScript modules with no build step. Several pages use libraries. The scenario page and parts page use three.js 0.186.1 (MIT) for their 3D views; the parts page also uses openscad-wasm-prebuilt 1.2.0, an unmodified WebAssembly build of OpenSCAD 2025.01.19 (GPL-2.0-or-later), for rendering. The replay and scenario pages use Pyodide 314.0.7 (MPL-2.0, with CPython 3.14's standard library under the PSF licence), unmodified, to run the package's Python for recordings and custom scenarios.
- `follow_me.website` copies `site/` and the `.scad` files, writes `data/costs.json`, `data/replay-example.json`, `data/sim-example.json`, `data/sim-example-camera.json`, `data/sim-example-before.json`, `data/scenario-follow_ride.json` and the five other stable scenario traces, `data/scenario-catalog.json`, `data/parts.json` and `data/build.json` (the commit, the build time and whether Pyodide is included), copies the example log and the sixteen modules the browser runs (`PY_MODULES`, under `py/follow_me/` with a manifest), and fills the README sections into `index.html`. It uses only the standard library.
- `--vendor` downloads the pinned browser libraries and detector model from their pinned sources, pinned to exact versions and checked against the registry's sha512 hashes, caches them under `~/.cache/follow-me-site`, and copies only the files the page needs into `assets/vendor/`. No library code is kept in git, and the published site makes no requests to other servers. `--render-parts` (which implies `--vendor`) then runs `tools/render_parts.mjs` with Node.js to render each part's default STL with that same OpenSCAD build. Without these flags the parts page still lists the parts and offers the `.scad` downloads, but has no 3D view, and the replay page points to the command line for recordings. All six scenario presets remain playable with a top-down SVG fallback; custom scenario settings need the vendored Pyodide runtime.
- The workflow in [.github/workflows/site.yml](../.github/workflows/site.yml) runs the tests and builds the site, with the libraries and the rendered parts, on every push and pull request. On `main` it publishes the site to GitHub Pages. The data is regenerated at every build, so the published site cannot fall behind the repo, and nothing generated is committed.
- **Pages** was turned on on 2026-10-26, with the owner's agreement, with source "GitHub Actions" (Settings, Pages). Turning it off unpublishes the site, and the deploy step then fails while the tests still run. The upload action skips hidden files, so `.nojekyll` is not published; it is not needed, because Pages does not run Jekyll on Actions deploys.
- `tests/js/` holds the JavaScript tests, run with `node --test "tests/js/*.test.mjs"` locally and in CI. They cover the person detector's decoding in `site/assets/detector.js`, rider selection/cropping, the replay file/worker helpers, shared Pyodide/worker helpers in `site/assets/python.js`, the scenario page's pure helpers (`scenarioDownloadName`, configuration, timeline, description, validation, formatting) and `site/assets/scenario-worker.js`, `site/assets/follow-worker.js` plus `askWorker()`, `site/assets/camera-worker.js` (`tests/js/camera-worker.test.mjs`), and `site/assets/parts-worker.js` (`tests/js/parts-worker.test.mjs`) — all five browser workers unit-tested in Node.
- `tests/js/replay-imports.test.mjs` deterministically checks that Forget invalidates a pending worker completion and that a later import receives a fresh generation. All four interactive pages have offline Chromium integration checks: `tests/browser/replay-forget.cjs` (`replay.html` JSON/GPX import, simulation options, trace export/re-import, and Forget racing real Pyodide), `tests/browser/scenario-sandbox.cjs` (`scenario.html` prebuilt presets without worker startup, dirty-settings download guard, pre-worker invalid-mass refusal, live vendored Pyodide stopped/waterproof runs, and local `.trace.json` downloads), `tests/browser/parts-readiness.cjs` (`parts.html` 3D viewer bed outline, live OpenSCAD-WASM slider overhang updates, readiness badges, Blender turntable preview, and local-only Record a Print form validation), and `tests/browser/camera-photo.cjs` (`camera.html` marker SVG rendering, synthetic PNG photo inference through real vendored `onnxruntime-web` + `yolox_nano.onnx` + `js-aruco2` + Pyodide `camera_view.py`, live `#fov` photo re-run, corrupt/empty photo rejection and recovery, and non-vendored disabled controls), all with zero uploads or external requests. Run any browser check against a cached vendored build with `PW_CORE=/path/to/playwright-core CHROME=/path/to/chrome node tests/browser/replay-forget.cjs _site _site/replay-forget-receipt.json`, `node tests/browser/scenario-sandbox.cjs _site`, `node tests/browser/camera-photo.cjs _site`, or `node tests/browser/parts-readiness.cjs _site` (with `--render-previews`).
- `tests/test_website.py` builds the site and checks that the data matches the model and the replay, every local link and import resolves, the honesty statements are on every page, there is no email-like or phone-like text, and no place data or coordinates are shipped.

## Rules for the site

- **Privacy.** No analytics, cookies, trackers or third-party requests: the libraries are served from the site itself. The camera page keeps camera frames in the tab, draws everything blurred except the person holding the marker, stops the camera when the page is hidden, and records nothing. The theme choice is kept in the browser's local storage. The parts page renders in the visitor's browser and sends nothing anywhere. The scenario page uses build-generated traces or a same-origin Python worker, with no backend, uploads, analytics, or external runtime requests. Its rider is synthetic and explicitly consenting; no bystanders or real footage are represented. Never put real coordinates, routes, names, contact details or order records on the site; the tests check for some of these.
- **Honesty.** Keep the hobby framing, the AI disclosure and "nothing has flown" on every page. Label made-up data as made up. Every price on the site carries the model's cutoff date and its freshness. The scenario page must say that it is simplified synthetic kinematics, not PX4/ArduPilot SITL, that no tentacle or hardware exists or is tested, and that onboard footage is simulated rather than recorded.
- **No money asks.** No donate buttons, sponsorship links or funding appeals.
- **No fleet or product claims.** The drone-count view is for exploring. The owner has not set a number of drones.
- **Parts are unprinted and untested** until a card records a print. Never call a part a flight part, and keep the safety notes on the cards.
- **Licences.** Keep OpenSCAD's GPL licence file next to its build and the links to its source on the parts page. Keep three.js's MIT licence file next to it. Pyodide's package has no licence file, so the replay page names its licence and links to its source.

## Design notes

- Colours are roles defined once in `site/assets/style.css`, with light and dark values. The three source colours, the four status colours for the modes and the four-step freshness ramp come from a colour-blind-checked palette in the data-visualization guidance the coding agent used. The source colours and the ramp were run through its validator for both themes on 2026-10-26. One light-mode source colour is below 3:1 contrast, so the plot labels its readings directly and each chart has a table view.
- Status colours always come with an icon and a label, because colour alone cannot carry meaning, and dead reckoning and hold share a colour.
- Text from data files is inserted with `textContent`, never as HTML, so a trace a visitor opens cannot inject markup.

## Adding a page

1. Write it in `site/` with the same header, footer and honesty lines as the other pages.
2. If it needs data, add a function in `src/follow_me/website.py` that writes it under `data/`, computed by the tested modules rather than in JavaScript.
3. Add the page to `PAGES` in `tests/test_website.py`, build, preview, and look at it at phone width and in both themes before committing.

The replay page also has a **Download trace JSON** button (disabled until a trace is loaded) that serializes the active trace with a strict finite-number check and saves a sanitized `<stem>.trace.json` locally via `Blob` and `URL.createObjectURL` with zero uploads or network requests; exported traces re-import cleanly through the trace picker. The scenario page offers the same zero-upload **Download trace JSON** control (`#download-trace`, disabled while loading, running, or editing settings so stale traces are never exported under modified controls) backed by `scenarioDownloadName()` and `stringifyStrictJson()`. Shared pure helpers in `site/assets/python.js` (`stringifyStrictJson`, `clearPyodideGlobals`, `createPyodideLoader`, `askWorker`) harden `scenario-worker.js`, `follow-worker.js`, `camera.js`, and `parts.js` against non-finite payloads, TOCTOU/`toJSON` traps, startup `PythonError` Promise poisoning, hung worker Promises, fatal worker crashes, and leaked camera tracks; `camera-worker.js` and `parts-worker.js` enforce single-read payload validation and boot-only loader resets (preserving healthy ONNX/OpenSCAD runtimes across per-frame/per-render errors); `parts.js` terminates its worker on `pagehide` and cancels stale debounced slider timers on part switch; and `parts.js` and `costs.js` safely decode URL hashes without throwing `URIError`.

The replay page also has a collapsed **Simulation options (GPX recordings only)** section, off by default,
that applies to every GPX recording you open until you change or forget it (disabling and explaining its
controls in `#sim-options-python-note` when `data/build.json` reports no browser Python runtime, while
`formatRecordingCommand()` formats the matching `follow_me.recording` CLI hint in the status note when
browser Python is unavailable or fails to start): follow the filtered position, a simulated camera with optional
cropping around the expected rider (`Camera(crop=True)`) and an optional gate distance of at least `0.01` m
(both crop and the gate stay disabled until the camera is checked, with `aria-describedby` explaining the
camera requirement), synthetic BLE and/or ToF range checks, and synthetic phone-GNSS disturbance (noise σ
`0` to `100` m and east/north bias `−500` to `500` m, linked via `aria-describedby` to an explanation note).
The readings are computed from the simulation's true distance, so the page says they are synthetic and that
nothing has flown. A trace made with them (as well as `sim-example-camera`, which carries
`settings.camera = {"simulated": True}`) shows setting pills inside a `role="group"` container (`Simulated camera`
or `Simulated camera (crop)`, 2-decimal gate formatting, `GNSS noise X.X m`, `GNSS bias ±X.X E, ±Y.Y N m`) and,
per tick when range checks are present, a "Range-only check" block with readable labels (`Companion BLE`,
`ToF`); the check only inflates uncertainty and never steers. Invalid gate, noise, or bias inputs are reported
in the page's note before `importRace.begin()` or messaging the worker, and "Forget opened files" resets every
option in both reload and active-worker paths. The options go to `run_gpx()` through the worker after strict
type/finite-number/single-read validation and serialization, with JS `finally` cleanup of Pyodide globals;
`PY_MODULES` is unchanged.

Local replay imports validate the entire file selection and check required trace
structure before replacing the current replay, including simulation summaries
(ordered follow band, finite per-mode seconds and follow share) and per-tick
simulated worlds, plus a `settings` object (including optional `camera`, `gnss_noise`,
and `gnss_bias_en`) and each tick's `range_check` (boolean `consistent`, finite or
null `z_score`, positive finite `variance_scale`, string `checked_sources`). These
checks concern offline viewer input handling in the local replay viewer.
