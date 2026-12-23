# Progress log

Working loop: plan (write it here), do it (code plus tests), commit and push, record the result, then plan the next iteration. The loop repeats until the owner says stop.

## Plan 0: documentation (done)

- architecture, sensors and companion, build plan, privacy and rules.
- Location data kept out of the repo.

## Iteration 1: council fusion core (done: 28 tests pass)

- `Estimate`, `Reading`, and `fuse()` with a robust median gate and inverse-variance weighting.
- `camera_estimate()` converts a person box to a body-frame estimate using the geometry in [sensors-and-companion.md](sensors-and-companion.md).
- Tests for agreement, outlier rejection, total disagreement, zero reliability, and camera geometry.

## Iteration 2: context and attention (done: 42 tests pass)

- `Conditions`, `attention()` multipliers for weather, link and GNSS quality, and overrides from places.
- `WeatherProvider` interface, an Open-Meteo adapter (fetch injected, so tests make no network calls), and a TTL cache.

## Iteration 3: places (done: 55 tests pass)

- `geo.py` with haversine, local east/north offsets and bearing.
- `places.py` with a `Place` model, JSON loading, and approach detection (inside the radius or ahead on heading).
- `examples/places.example.json` with fake coordinates only.

## Iteration 4: mode machine and integration (done: 67 tests pass)

- `mode.py` with TRACKING, DEGRADED, DEAD_RECKONING, HOLD and RETURN_HOME_REQUESTED.
- One integration test that chains readings → attention → fusion → mode.

## Iteration 5: replay harness, gate 2 (done: 76 tests pass)

- `council.py` runs one tick end to end: attention, fusion, mode, controller, mode gain.
- `replay.py` runs a JSON sensor log through the council and prints one line per tick (`python -m follow_me.replay LOG.json`).
- Found and fixed a flaw from iteration 1 while writing the replay scenario. With two sources, the median reference was their midpoint, so both were rejected even when one was far more reliable. The gate now uses a reliability-weighted median.
- The example log is synthetic (fake numbers) and exercises tracking, rain, link loss, dead reckoning, hold, return-home request, and recovery.
- Limitation: the controller still expects image-style boxes. Fused estimates are converted back to boxes with the inverse camera geometry, which loses vertical information.

## Iteration 6: companion GNSS, phone and tag (done: 92 tests pass)

- Owner decision: both a dedicated tag and the phone app, plus other devices only when they earn their place (see [companion-tiers.md](companion-tiers.md) once written).
- `companion.py`: a rider GNSS fix becomes a body-frame `Estimate` using the drone's heading. Stale or future fixes return `None`. Heading error adds variance.
- Source names split into `phone_gnss` and `tag_gnss`, so two independent receivers can disagree and be weighed. Link and GNSS quality are now per source.
- Tests: geometry for each heading, stale and future fixes, variance terms, and a council run with phone, tag and camera.
- Found while testing: the default degraded threshold was 4 m² (2 m one-sigma). A single 2 m GNSS fix at 10 m would be called "degraded". The default is now 9 m² (3 m one-sigma). This is a guess to tune on real logs, not a measured value.
- The replay example now has both companions, a phone-link dropout where the tag carries the estimate, and the full fallback ladder.

## Iteration 7: parts catalog and cost passes (done: 119 tests pass)

- `bom/catalog.json` lists each priced part with a status: snapshot, official, estimate, placeholder, owned, or unpriced. Prices came from web searches on 2026-10-10. Most are undated snapshots, so each one needs checking at the seller.
- `bom/passes.json` records five cost passes as deltas on a base pass, each with the reason and the risk it adds.
- `follow_me.bom` resolves the passes, totals core and optional costs, counts placeholders and unpriced items, reports the change against each pass's base, and checks the $100 budget.
- Results (core, USD, low to high):
  - pass0 retail autopilot: $571 to $1,004
  - pass1 used autopilot, Pi Zero streams video: $509 to $778
  - pass2 printed frame and guards: $482 to $725
  - pass3 bench-first kit: $78 to $130, fits $100 at low prices only (optional Tello $79 to $139)
  - pass4 owned phone as the drone computer: $447 to $685
- Finding: the autopilot flight controller and the transmitter are most of the cost. A flying drone does not fit in $100 with any pass so far. The $100 budget covers the bench kit and one tag.
- Found while checking: the report compared each pass with the line above it. Pass 4 is based on pass 2, so it now compares against its base.

## Iteration 8: documentation from the data (done: 119 tests pass)

- `docs/parts-catalog.md` is generated from the catalog (`python -m follow_me.bom --markdown`). Regenerate it after any catalog change.
- `docs/cost-reduction.md` covers the method, the five passes with their risks, the findings, and the steps for repeating the loop.
- `docs/3d-printing.md` covers printer access, materials, parts with the test each one needs before flight, starting settings, costing, and safety.
- `docs/companion-tiers.md` records the tag-plus-phone decision, the tier costs, the rule that a device must earn its place, and the safety limits on the board.
- Updated the sensors, build-plan, budget and README docs to match. Corrected the README, which claimed uv and Docker Compose were in use.
- Corrected three claims while checking the numbers: the printing saving is net of the added guards, the transmitter is a placeholder rather than unpriced, and tier 2 exceeds the budget at the high end.

## Iteration 9: the owned pipeline (done: 137 tests pass)

- Results, from the model:
  - The bench kit with a made tag fits $100 at both ends: pass 5, $64.00 to $99.59. The saving over the retail tag is only $1.77 to $3.49.
  - The owned pipeline (pass 7) is 12 percent made in-house by cost. The flight hardware is the rest.
  - The Pixel 8a costs $210 to $215 more than the Pi and camera it would replace (pass 4).
  - DIY motors cost $7.01 to $26.42 each, excluding the unpriced steel core, against $10 to $13.50 for a retail motor (pass 6).
  - An outsourced 2-layer board is $0.40 to $0.70. An in-house 100 cm2 single-sided board is $1.82 to $15.48.
- Dependency check: the used autopilot, the 2-layer board and the patch-antenna board each have only one listed supplier. The ESC, props, charger, transmitter, tag battery and passives have none.
- Code: `bom/materials.json` holds raw inputs. Catalog items have a path (retail, bulk, used, service, make, owned, salvage). Made items are costed from materials. The report shows made-in-house share, already-owned cost, and the dependency check. `--passes-markdown` and `--markdown` generate the docs tables.
- Docs: [pipeline.md](pipeline.md), [pcb-plan.md](pcb-plan.md), [motors-plan.md](motors-plan.md), [lab-access.md](lab-access.md), and updates to the printing, cost, companion, budget and README docs.
- Found and fixed while checking: the made-share metric counted the Pixel as "made or owned", which made pass 4 look 32 percent self-made. It now counts only made and salvaged parts. A test had also forgotten the waste factor; fixed.
- Not done: no KiCad or OpenSCAD file, because neither is installed here. The PCB and enclosure plans are written instead.

## Iteration 9 plan (kept for the record)

- Owner input: 3D printers are available at FAU's engineering building and the IEEE club. The owner bought a used Pixel 8a for $250. The owner wants to own design, fabrication and assembly, and to avoid supplier markups. The earlier prices were retail and marketplace prices, so they overstate the raw parts.
- Research: raw and bulk prices for printing material, PCB blanks and etchant, magnet wire and magnets, a load cell, the chips for a tag and for a DIY ESC or flight controller, whether PX4 hardware designs are open, whether an open ESC firmware exists, the Pixel 8a's weight, and a desktop CNC PCB mill. Each price keeps its source.
- Code: a `bom/materials.json` of raw inputs. Catalog items can be made (`path: make`), and their cost is computed from those inputs. The report splits totals by path (retail, bulk, used, purchased, make, owned) and shows the share that is made or owned. New passes cover a made tag, a DIY motor research track and an owned-pipeline pass. Pass 4 uses the Pixel 8a at its purchase price, not $0.
- Docs: `docs/pipeline.md` (make-or-buy table, feasibility, savings and effort, and what cannot be owned), `docs/pcb-plan.md`, `docs/motors-plan.md`, `docs/lab-access.md` (what to ask FAU and IEEE for), and updates to the printing, cost, companion and budget docs.
- Constraint: OpenSCAD and KiCad are not installed in this environment. CAD and PCB files cannot be rendered or checked here, so any design file is marked unverified until it is opened and rendered at the lab.
- Stop point: none. Iteration 9 is complete.

## Iteration 10: price audit and the make-own ladder (done: 146 tests pass)

- Results:
  - Only 9 of 39 sourced prices are dated within 12 months. Sixteen inputs are placeholders. The earlier "searched 2026-10-10" label on the catalog was wrong, and is removed.
  - Re-checked and dated: ESP32-C3-MINI-1 (LCSC page fetched 2026-10-10, $2.01 to $3.06), the ICM-42688-P (reseller guide dated 2026-08-23, $6.50; DigiKey and Mouser lead times of 45 to 53 weeks), the TP4056 module (August 2026 listings), electrical steel (Q2 2026 benchmark, $1.44 to $2.09 per kg), skate bearings (February 2026), magnet wire (March 2026 listing), and the RTL-SDR V4.
  - Pass 8 (own most) is $267 to $594 core, 45 percent made in-house, still over budget. Its largest items are the DIY motors at retail magnet prices, the Holybro GPS, the ESC, and placeholders for the charger and LiPo bag.
  - Pass 9 (by-weight magnets and salvage) is $253 to $524.
- Code: each price has a `checked` date. Freshness needs month precision and a date within 12 months. `--audit` lists every input and its freshness. Made items now take a `checked` date from their materials. Pass 8 replaces the bought autopilot, ESC, transmitter and tag battery with four made designs. Pass 9 is the motor what-if.
- Docs: [make-own-ladder.md](make-own-ladder.md) (each part on the list: buy, own, salvage, verdict), [price-audit.md](price-audit.md), and the updated cost, budget, pipeline and README docs.
- Not done: no KiCad or OpenSCAD files (tools not installed). The MOSFET and gate-driver bulk prices, the magnet quote by weight, the laser cutter, and the clone GNSS field test are the next research items.
- Licence claims for PX4, ArduPilot, ELRS, EdgeTX, AM32 and GNSS-SDR come from forum and index summaries. Read each LICENSE file before reuse.

- Correction: the catalog said "searched 2026-10-10", which made old listings look current. Many sources were years old (a DigiKey page flagged about 2,349 days old, a Sunlu page about 5 years, a review about 9.5 years). Each price will now carry its own checked date, or "undated". The report flags any price not seen in the last 12 months before 2026-10-10.
- Re-search, with 2026 cues, the prices that decide the plan: MCU and radio chips (ESP32, SX1262 or similar), IMU and barometer, MOSFETs and gate drivers, 18650 and 21700 cells, electrical steel for laminations, N52 magnets, magnet wire, PLA and PETG, SDR hardware for GNSS and LoRa, PCB fabrication, and the cheapest GNSS chip. Record each source's date where the page shows one.
- Make-own ladder for each named item: chips, lithium cells, autopilot, GNSS, ESC, transmitter, motors, steel core, ESP32 and LoRa. For each: buy in bulk, salvage, or make. Record the cost, effort, safety and what cannot be made at home.
- Model: items for the owned routes (DIY ESC, DIY ELRS-style transmitter, own autopilot board, cells from bulk or salvage, GNSS software receiver, laminated steel cores). New pass for "own most" with the made share.
- Docs: `docs/make-own-ladder.md`, `docs/price-audit.md` (generated), and updates to pipeline and cost docs.
- Note: the Pixel 8a was an example of a cheap used phone. It is a parts source too (GNSS, IMU, camera, Wi-Fi and cells), not a decided drone computer.

## Iteration 11: closer to the supply side (done: 151 tests pass)

- Results, from the model:
  - Pass 10 (factory-assembled own boards, factory magnets and bearings, lab-etched stators, BLE tag): $207.86 to $534.21 per drone, $67 to $89 below pass 8. Cash at minimum orders is $332.20 to $934.98. 20 percent made in-house, 51 percent the owner's design.
  - Pass 11 (factory stator cores): about the same per drone, but $1,319.96 to $2,918.89 of cash at the 1,000-piece minimum.
  - Largest single saving: the own GNSS board, factory-assembled with a bare M9N, at $15.54 to $28.59 against $54.99 to $74.90 retail.
  - Motors beat retail only with factory parts: $2.57 to $12.40 each, against $11.91 to $35.17 with retail parts and $10 to $13.50 for a T-Motor.
  - No gain upstream for complete motors, props, cells (shipping rules) or filament from pellets (extruder payback of 55 to 150 kg).
- Corrections: the motor model used 608 skateboard bearings, which are too large for a 2207 motor. It now uses 4 x 9 x 4 mm miniature bearings. "Laser-cut stator" now notes that most makerspace CO2 lasers cannot cut steel.
- Code: a `moq` (minimum order) on items and materials, `moq_per_item` for boards and assembly fees, the `buy_factory` path, composed service and factory items, the cash-at-minimum-orders figure, and an owner-designed share.
- Docs: [supply-side.md](supply-side.md), plus updates to the make-own ladder, cost, motor and lab docs.
- Data quality: 10 of 51 sourced prices are dated within 12 months, and 16 inputs are placeholders. The ESC MOSFET bulk price is the largest open placeholder.
- The licence and import-duty claims come from summaries and trade guides. Verify them with the LICENSE files and with CBP.

## Iteration 11 plan (kept for the record)

- Owner input: make it cheaper, own more, and get closer to the factory, fab and lab.
- Goal: move each part one step up its supply chain, from retail to distributor to factory or fab to in-house lab, and show what each step costs in cash and minimum orders.
- Research (with 2026 cues and dates): factory and OEM prices with minimum orders for motors, stators, magnets, props, cells and packs. Bare chips instead of modules (an ESP32-C3 with in-package flash, a low-cost BLE SoC, GNSS chips). The ESC power parts commonly used in factory ESCs (MOSFETs, three-phase gate drivers). PCB assembly fees at a factory that stocks the parts. Raw plastic pellets and filament extrusion. Import duties and the end of US de minimis for small parcels. Lithium shipping rules. FAU lab facilities.
- Model: a minimum order quantity (`moq`) on items and materials, and a `buy_factory` path. The report shows both the per-unit cost and the cash outlay at the minimum order, so cheaper per unit is never confused with cheaper to start.
- New pass: factory-direct parts and factory-assembled boards.
- Docs: `docs/supply-side.md`: who makes each part, how close the project can get, minimum orders, duties and shipping, group buys through the IEEE club, and the lab steps.

## Iteration 12: IEEE group order plan, kept in sync (done: 184 tests pass)

- Results:
  - The plan has 14 lines in three waves. Wave 1, the factory parts that are ready now, totals $159.20 to $540.44. At 10 members that is $15.92 to $54.04 each. Wave 2 (assembled boards, blocked by designs) totals $576.90 to $1,843.10. Wave 3 (deferred) totals $991.44 to $1,992.09.
  - Nothing has been ordered, no supplier has been contacted, and there are no quotes (0 of 14 lines). The club's ability to run group orders is owner-reported and unconfirmed.
  - Nine open decisions are listed, led by the coordinator role, payment and custody, the importer and address, quote requests, and the duty quote.
- How it stays current: the plan is data (`bom/group_order.json`). The doc is generated from it. `follow_me.docs_sync` rewrites every generated table in the docs, and the test suite fails if one is stale. AGENTS.md tells every future session to update the line states, quotes and `last_updated` as the order moves, and to run the sync.
- Privacy: the plan uses roles only. A test scans the plan files for emails and phone numbers.
- Moved to the same mechanism: the parts catalog, the price audit and the pass table in the cost doc, which had been hand-copied.
- Code: `follow_me.group_order` (loading, validation, totals, per-member shares, drones covered) and `follow_me.docs_sync`.

## Iteration 12 plan (kept for the record)

- Owner input: the IEEE club can do group orders. Put the details on GitHub and keep them updated.
- Data: `bom/group_order.json` holds the plan: waves of order lines, quantities, minimum orders, states (blocked, needs quote, quoted, ordered, received, inspected), supplier quotes when they arrive, open decisions, and facts with their provenance. Prices come from the cost model until a quote replaces them, so a change to a material price moves the plan.
- Code: `follow_me.group_order` loads and validates the plan and computes totals, per-member shares for 5, 10 and 20 members, and how many drones each line covers. `follow_me.docs_sync` rewrites generated blocks in the docs from the data, and `--check` fails when a block is stale.
- Docs: `docs/group-order.md` (a human part plus a generated block), with the generated tables in the parts catalog, price audit and cost docs moved to the same mechanism.
- Keep-updated rules: the test suite fails if a generated block is stale. AGENTS.md tells every future session to run the sync after changing the data and to update line states, quotes and `last_updated` as the order moves.
- Privacy: this repo is public. The plan uses roles only. No names, contact details, addresses, payment records or order screenshots. A test scans for email-like text.
- Not claimed: the club's ability to run group orders is owner-reported, not confirmed with the club's officers. No supplier has been contacted and no quote exists.

## Iteration 13: agent-readable project record and the owner's vision (done: 190 tests pass)

- Results:
  - Wrote [project-context.md](project-context.md) (the briefing for any agent), [vision.md](vision.md) (the owner's stance and ambition), [decisions.md](decisions.md) (16 decisions, 12 corrections, lessons) and [history.md](history.md) (what happened, in order, with who did what).
  - Rewrote the README with a start-here list, the direction and the money stance. AGENTS.md now has a reading order and the owner's preferences as hard rules.
  - Funding mentions in the budget and lab-access docs are now optional and marked as not part of the plan. Group orders are described as cost-sharing, not fundraising.
  - Found and fixed C12: three docs said the code was "reviewed by the owner", and no review is recorded.
  - Added tests that the briefing lists every doc, that the entry points exist, that the money stance is where agents will read it, and that no doc claims owner review.
- Not claimed: no fleet size, revenue plan or product plan. The owner said "tons" of drones and "money" as an expected benefit; both are recorded as the owner's words, with open questions in [vision.md](vision.md).

## Iteration 13 plan (kept for the record)

- Owner input (2026-10-24): save everything discussed in documents in the repo, so other AI agents can understand the project. Also record the owner's stance and ambition: the owner does not like asking for money, and is curious about building many drones, and the software that may power them, by getting each part oneself rather than from off-the-shelf components. The owner expects that process to bring more control, power, money, understanding and capabilities.
- Docs to write: `docs/project-context.md` (a briefing for any agent: what this is, what exists, how it fits together, rules, caveats, how to continue, glossary, doc map), `docs/vision.md` (the owner's stance and ambition, what each claimed benefit means in practice, what the evidence supports, the fleet question, risks and legal checks), `docs/decisions.md` (decision log and corrections log), `docs/history.md` (what was discussed and done, in order).
- Updates for consistency: AGENTS.md gets a "start here" list and the owner's preferences. Funding mentions in the README, budget and lab-access docs become optional and are marked as not part of the plan. Group orders are described as cost-sharing, not fundraising.
- Tests: a check that the doc map lists every file in docs/, so the briefing cannot silently fall behind.
- Honesty rules for the new docs: report the owner's statements as the owner's. Mark what the model supports and what it does not. Do not turn an aspiration into a plan, and do not add a business case or a number of drones the owner has not given.

## Iteration 14: KiCad board and OpenSCAD enclosure (enclosure done in iteration 19; the board still needs KiCad)

- The tag board plan is written in [pcb-plan.md](pcb-plan.md). The KiCad project needs a tool that is not installed here. The enclosure was done in iteration 19 with OpenSCAD's WebAssembly build.

## Iteration 15: range-only sources, such as BLE RSSI (done offline in Wave A, 2026-12-08; BLE/ToF hardware unmeasured)

- A BLE or RSSI reading gives range but no bearing, so it cannot be a fused position vote. Implemented offline in `src/follow_me/range_only.py` during Wave A (2026-12-08) with a log-distance path-loss model (`companion_ble`), short-range ToF (`tof`), consistency checks that inflate fused uncertainty without pulling bearing, opt-in council/replay/sim integration, and tests in `tests/test_range_only.py`. Real BLE/ToF range measurements remain uncollected.

## Iterations 16 to 19 plan (2026-10-26)

- Owner input (2026-10-26): the owner asked what could be added: visualizations and easy dashboards, 3D, databases, AI models, and a website on GitHub Pages where the 3D runs in the visitor's browser, with heavy work on the owner's laptop or a cloud sandbox if needed. The owner said "ok" to the first batch proposed: the site with a status page, a replay viewer and a cost explorer; printable parts shown in 3D and ready for FAU's printers; and recording the new facts. New facts from the owner: the printers are in FAU's engineering building, and the owner can work with a drone club.
- Iteration 16, facts and the replay example:
  - Record the rules found by an agent web search, to verify with FAU and the FAA: FAU's environmental health and safety drone page (undated) says recreational drone use on university property is strictly prohibited, and other flights need approval through FAU Risk Management. The Boca Raton campus borders Boca Raton Airport, which has Class D airspace with LAANC available to recreational flyers. Recreational flyers also need the free TRUST test, FAA registration for drones over 250 g, and Remote ID.
  - Record the drone club as owner-reported. The same search found no university-level FAU drone club, only the K-12 club at FAU's lab schools.
  - Fix: this log says the replay example exercises hold, return-home and the full fallback ladder. At default settings the replay tool shows only tracking and dead reckoning: the example has 4 empty ticks against a 10-tick dead-reckoning window. Only the tests, with shortened thresholds, reach hold and return-home, and degraded never appears. Extend the example so it reaches every mode at default settings, test that it does, and record the correction.
- Iteration 17, the cost model:
  - Fix: cash at minimum orders leaves out the waste allowance on the high end, while the per-drone cost includes it. Passes 6 to 11 understate the high end by $24 to $57.
  - Add cash and cost per drone for any number of drones, honouring minimum orders. Fees paid once per order (the PCB assembly setup fee, the extended-part loading fee, and the import-duty allowance per consolidated entry) get a `per_order` flag and do not grow with the count. This is for exploring only: the owner has not set a number of drones.
- Iteration 18, the website:
  - A static site on GitHub Pages, built from the repo's data by `python -m follow_me.site` (standard library only) and deployed by a GitHub Actions workflow on each push to main. No backend, analytics or cookies, and nothing a visitor opens is uploaded.
  - Pages: an overview with the gates, what is built and what is not, the AI disclosure and credits; a replay viewer for the example log and for trace files a visitor opens locally; and a cost explorer with the passes, the drone-count view, price freshness and single-supplier parts.
  - Code: a JSON trace from the replay tool, and a fusion report (the gate centre and which readings were kept, rejected or switched off), exposed through the council without changing its results.
  - Tests: the site builds, its data matches the model and the replay, every local link resolves, there is no email-like or phone-like text, and the honesty statements are present.
- Iteration 19, printable parts:
  - The enclosure half of iteration 14, now possible with OpenSCAD's WebAssembly build: parametric test coupons, a thrust-stand jig and the tag enclosure, each with a print card.
  - A parts page: each part in 3D in the browser (three.js), sliders that re-render it with OpenSCAD in the browser, and STL downloads for the printers.
  - Every part stays unprinted and untested until it is printed and measured. Measured grams and times replace the catalog estimates when the owner reports them.
- Stop point: ask the owner before pushing and before turning on GitHub Pages, because both publish.

## Iteration 16: owner facts and the replay example (done: 191 tests pass)

- Recorded, as rules to confirm with FAU and the FAA: FAU's safety page prohibits recreational drone use on university property, and the Boca Raton campus borders Boca Raton Airport's Class D airspace. Added TRUST, LAANC and the FAU rule to [privacy-and-rules.md](privacy-and-rules.md), [lab-access.md](lab-access.md) and the safety plan. Public text names "FAU's engineering building", not a more exact place, following the location rule.
- Recorded the drone club as owner-reported, with the questions worth asking it, none of them money.
- Fixed C13: the example log now walks tracking (5 ticks), degraded (2), dead reckoning (10), hold (90), return-home requested (4) and tracking again (2) at default settings. A test checks the whole sequence, and a second test keeps the shortened-threshold case.
- Found while doing it: the mode thresholds count ticks, not seconds. At this log's 2 ticks per second, return-home is requested after 50 s without an estimate; at 30 ticks per second it would be under 4 s. Listed under the next candidates.

## Iteration 17: the cost model (done: 198 tests pass)

- Fixed C14: the cash at minimum orders now includes the waste allowance at the high end. Pass 10 is $332.20 to $960.45 (was $934.98 at the high end), pass 11 is $1,319.96 to $2,943.16 (was $2,918.89), and passes 6 to 9 rise by $29 to $57 at the high end. Per-drone costs did not change.
- Added the cost per drone for any number of drones: `cash_outlay(..., drones=N)` and `per_drone_cost()`, with a generated table in [cost-reduction.md](cost-reduction.md) (`python -m follow_me.bom --drones-markdown`). The PCB assembly setup and extended-part loading fees are marked `per_order` and paid once per order.
- Changed from the plan: the import-duty allowance is not marked `per_order`. Duty grows with an order's value, so keeping it per drone is the cautious choice; only an entry fee would be paid once.
- Results, at the 2026-10-10 prices, per drone, low to high: pass 10 goes from $332 to $960 for one drone to $197 to $519 at 100 drones, below its core cost because the setup fees spread out. Pass 11's 1,000 stator cores make one drone cost $1,320 to $2,943, and wash out to $200 to $523 at 500. The bench kit (pass 5) costs $72 to $116 for one, because minimum orders round up, against its $63.87 to $98.99 core cost.
- Not claimed: no number of drones, no volume discounts, and no labour, tooling, failures, storage or shipping.

## Iteration 18: the website (done: 212 tests pass)

- Built a static site in `site/`: an overview, a replay viewer and a cost explorer, in plain HTML, CSS and JavaScript with no libraries. `follow_me.website` writes the data from the cost model and the replay tool and copies the README's status into the overview, using only the standard library. See [website.md](website.md).
- Named the builder `follow_me.website`, not the planned `follow_me.site`, so it cannot be confused with Python's own `site` module.
- Fusion now returns a report (the gate centre, and each reading kept, rejected or off) through the council without changing any result; the existing tests pass unchanged. `python -m follow_me.replay --json` writes a trace.
- A GitHub Actions workflow runs the tests on every push and pull request, and on main builds and publishes the site. GitHub Pages is not turned on yet. It is a repo setting that publishes the site, so it waits for the owner.
- Checked in a headless browser (Chromium through Playwright, in the agent's scratch space) at 1280, 1024, 900 and 390 px wide, in light and dark themes: no script errors and no sideways scrolling. Fixed what the screenshots showed: a cramped plot, colliding labels, a mode strip where dead reckoning and hold looked like one bar, and a drop-down wider than a phone.
- Tests: the site builds; its data matches the cost model and the replay; every local link and import resolves; every page carries the hobby framing, the AI disclosure and the no-review statement; there is no email-like or phone-like text and no place data.
- Not done: a playground that runs raw logs in the browser (Pyodide), a group-order page, and a 3D view of the replay.

## Iteration 19: printable parts (done: 229 tests pass)

- Wrote four parts as adjustable OpenSCAD models in `cad/`, each with a print card in `cad/parts.json`: test bars for a break test, a hole-size gauge for M2 to M4 screws, a thrust-stand jig for a bar load cell and one motor, and the tag case. All are unprinted and untested, and each card names the test to do before relying on the part.
- Unblocked the enclosure half of iteration 14 without installing anything: OpenSCAD's WebAssembly build (openscad-wasm-prebuilt 1.2.0, OpenSCAD 2025.01.19) runs under Node.js here and in browsers. Its Manifold engine renders each part in about 0.15 s, against 10 to 17 s with the older engine, which makes live sliders practical.
- Added a parts page: each part in 3D (three.js), sliders that re-render it in a web worker in the visitor's browser, its print card, the solid-volume mass, and STL and OpenSCAD downloads. The build fetches three.js and OpenSCAD from the npm registry, pinned and hash-checked, so no library code is kept in git; `tools/render_parts.mjs` renders the default STLs. Checked in a headless browser: the prebuilt STLs load, a slider change re-renders in 0.2 to 0.3 s, and the size follows the values (a 60 mm board gives a 65.6 mm case).
- `follow_me.parts` reads each file's Customizer values and checks that every default sits on its slider's steps. A printed part must record its measured grams, minutes, material and date.
- Finding to check: the catalog costs the tag case at 25 g of PLA and the thrust stand at 80 g. These designs come to at most about 14 g and 55 g of PLA even printed solid, so the estimates look high. The catalog keeps them until a slicer or a scale gives real numbers.
- Not done: the KiCad tag board (iteration 14's other half, still needs KiCad), a camera mount for the bench kit, and any print. The workflow's build step runs Node.js on GitHub's runner, which has not run yet.

## Iteration 20 plan: publish the site (2026-10-26)

- Owner input (2026-10-26): the owner asked what to do next and said "ok" to the agent's recommendation: publish now with an MIT licence; the owner prints the hole-size gauge and the test bars at FAU's engineering building; then a batch that runs the owner's own phone recording through the council; then a camera batch. The GPU question is deferred, because nothing planned needs training.
- Update the workflow's GitHub actions from v4, written from memory in iteration 18, to the current versions: checkout v7, setup-node v7, upload-pages-artifact v5 and deploy-pages v5. The v4 versions run on Node 20, which GitHub is retiring; the new ones run on Node 24. Build with Node 24, the version the parts renderer was tested with.
- Add the MIT licence, with the same copyright line as the owner's other repos, and record it as a decision.
- Turn on GitHub Pages with source "GitHub Actions", push iterations 16 to 20, and watch the first workflow run. Fix whatever it fails on, check the live site in a headless browser, and put the site link in the repo's About box.

## Iteration 20: publishing the site (done: 229 tests pass)

- Turned on GitHub Pages with source "GitHub Actions" and pushed iterations 16 to 20 (`f95e757`). The first workflow run passed in about a minute: 229 tests on GitHub's Ubuntu 24.04 runner, the four parts rendered with Node 24 in 157 to 190 ms each, and the deploy published https://dylanstechmann.github.io/follow-me-drone-agent/.
- Checked the live site in a headless browser (Chromium through Playwright, in the agent's scratch space). All four pages, at 1280 px in the light theme and 390 px in the dark theme, load with no script errors, no failed requests and no sideways scrolling. The parts page draws the prebuilt STL in 3D, and a slider change re-rendered the thrust stand in the browser in 0.3 s. Every built file returns 200 except `.nojekyll`, which the upload action skips as a hidden file; Pages does not run Jekyll on Actions deploys, so it is not needed.
- Added the MIT licence (D19), which GitHub now detects, and set the repo's homepage link to the site.
- The deploy step prints a Node.js deprecation warning (`punycode`) from inside GitHub's deploy action, not from this repo's code.
- Not done: nothing has been printed or measured. The phone-data batch does not depend on the prints, so it can start before them.

## Iterations 21 to 24 plan: the owner's own recording through the council (2026-10-26)

- Owner input (2026-10-26): the owner asked whether anything else could be done before going to the printers. The agent listed what to bring and record, and started this batch, which does not depend on the prints.
- Iteration 21, a kinematic follow simulation (`sim.py`):
  - A point drone in a flat local frame that turns and moves along its nose as the council commands, within placeholder limits (10 m/s, 90 degrees per second), following a rider who moves.
  - It closes the loop, so the follow logic can be tested against a moving rider and a recorded track can be replayed. It is not a flight simulator: there is no physics, wind, autopilot or camera, and it does not stand in for the SITL gate.
  - Phone fixes become readings through the same body-frame math as `companion.py`.
  - Tests: a standing rider is approached and held in the follow band; a rider to one side is turned toward; a rider moving at a steady speed is trailed at the distance the controller's gain predicts; the same input gives the same output.
- Iteration 22, mode thresholds in seconds:
  - The mode machine counts seconds since the last estimate, so its timing no longer depends on the loop rate: dead reckoning up to 5 s, then hold, then a return-home request after 50 s, the same as today's 10 and 100 ticks at 2 ticks per second.
  - The example log keeps its runs.
  - The change is checked in the simulation at two loop rates, as the safety rule asks for any change to this logic.
- Iteration 23, importing a recording (`recording.py`):
  - Read a GPX track from a GPS-logging app. Turn each fix into an offset in metres from the first fix and a time in seconds from the first fix, and drop the coordinates and clock times at once.
  - A CLI runs the track through the simulation and prints a summary or a trace for the replay viewer. It writes no files.
  - `*.gpx` is ignored by git, so a recording dropped into the repo cannot be committed by accident. Tests use made-up tracks generated in the tests.
- Iteration 24, in the browser:
  - The replay page opens a GPX file and runs the same Python in the visitor's browser with Pyodide, in a web worker. Nothing is uploaded.
  - A made-up example ride, computed at build time, shows a follow-distance chart with the follow band, and a top-down view of both paths relative to the start, with no map.
- Stop point: ask the owner before pushing.

## Iteration 21: a kinematic follow simulation (done: 249 tests pass)

- Added `sim.py`: a point drone that turns and moves as the council commands, after a rider given as timed fixes, with placeholder limits of 10 m/s and 90 degrees per second. Fixes become `phone_gnss` readings through `companion.offset_estimate`, split out of `companion_estimate` so both use one rotation. The council now passes on the mode machine's dead-reckoning hold, and the simulation honours it. `trace_track` writes a trace in the replay viewer's format, with the drone's world added. See [simulation.md](simulation.md) and decision D20.
- Findings, from the model with placeholder limits:
  - The drone trails a moving rider, because the controller has no feed-forward of the rider's speed: 7.6 m behind at 2 m/s, 10.1 m at 3 m/s, 15.2 m at 4 m/s, about 30 m at 5 m/s.
  - The forward command tops out at 0.6, so the drone never passes 6 m/s.
  - A phone alone, at 4 m accuracy, is degraded on every tick (16 m² against the 9 m² threshold). That halves the gain, so the drone tops out at 3 m/s.
  - Past about 54 m, the heading term makes even a 1 m fix degraded.
- Not changed: the controller and the threshold. Each is a change to the follow logic, so it is listed in [simulation.md](simulation.md) as a candidate needing its own simulation tests.

## Iteration 22: mode thresholds in seconds (done: 257 tests pass)

- The mode machine now times a loss in seconds since the last estimate, from each tick's timestamp: dead reckoning up to 5 s, hold up to 50 s, then a return-home request. `ModeMachine(dead_reckon_s, return_home_s)` replaces the tick counts, and `Council.tick` and `ModeMachine.step` take the tick's time. Times that go backwards are refused.
- At the example log's 2 ticks per second the windows match the old 10 and 100 ticks, so the example walks the same runs, and its test passes unchanged. The mode tests check the windows at 0.1, 0.5 and 2.5 s per tick, and a simulation test checks that a 10 Hz and a 2 Hz loop reach hold and return-home at the same time, within one tick. This is the simulation test the safety rule asks for, for a change to this logic.
- One difference from counting ticks: a loss with no estimate before it is timed from its first tick, so a log that starts with no readings gets one extra dead-reckoning tick.
- The replay page now says that modes are timed in seconds, and the trace settings carry `dead_reckon_s` and `return_home_s`.

## Iteration 23: importing a recording (done: 278 tests pass)

- Added `recording.py`. It reads the track points of a GPX file (1.0 or 1.1), sorts them by time, skips points with no usable time or position, and keeps only seconds and meters from the first fix and each fix's accuracy. The coordinates, dates and names are dropped as each point is read. It refuses files with a document type (no entity tricks), files over 50 MB, tracks spanning over 200 km, and, for simulation, recordings over 2 hours.
- Found while checking the apps' code: GPX has no standard accuracy field, and `hdop` means different things. GPSLogger writes the unitless dilution of precision from NMEA, sometimes missing; OsmAnd writes the phone's accuracy in meters. The importer reads an accuracy extension first, then `hdop` as meters for OsmAnd files or HDOP times 4 m for others (a guess), then a 5 m default (a guess), and reports how many fixes used each. Recorded as a lesson in [decisions.md](decisions.md), with the sources in [references.md](references.md).
- `python -m follow_me.recording FILE.gpx` prints a summary of the simulated follow, and `--json` prints a trace for the replay viewer. It writes no files. `.gitignore` now excludes `*.gpx` and `*.trace.json`, and [privacy-and-rules.md](privacy-and-rules.md) says recordings and their traces stay off the repo.
- Tried on a made-up 4 m/s ride with turns, a stop and a 15 s gap, at HDOP 1.2 (about 5 m): degraded for 176 s, dead reckoning for 5 s and hold for 8.5 s, with the drone a median 54 m behind. That matches the iteration 21 findings.
- Tests use made-up tracks near 0 degrees north, 0 degrees east, written inside the tests. No recording is committed.

## Iteration 24: recordings in the browser (done: 281 tests pass)

- The replay page opens a GPX recording, by button or by dropping the file. A module worker (`site/assets/replay-worker.js`) loads Pyodide 314.0.7 (Python 3.14) from the site itself, writes the twelve modules the simulation needs into it, and calls `follow_me.recording.run_gpx`, the same code the command line runs. The page draws the trace. Nothing is uploaded, and no logic is rewritten in JavaScript (decision D21).
- `follow_me.website`:
  - adds Pyodide to the pinned, hash-checked downloads;
  - copies the modules under `py/follow_me/`, with a manifest;
  - writes `data/sim-example.json`, a made-up 145 s ride run through the simulation. It passes through tracking, degraded, dead reckoning and hold;
  - adds `python` to `data/build.json`, so a build without Pyodide points to the command line instead.

  The tests check:
  - that the example is the simulation's output;
  - that the browser's modules are byte-identical to `src/`;
  - that those modules import nothing outside the set.
- For a simulated trace, the page adds:
  - four tiles: the median distance, the share of time in the follow band, the share below full tracking, and whether return-home was requested;
  - a distance-over-time chart with the band shaded, a moving marker, hover and click to jump;
  - a top-down view of both paths from the start, with no map;
  - a distance column in the table view.
- Checked in a headless browser (Chromium through Playwright, in the agent's scratch space) against a local build with the libraries:
  - Both examples load at 1280 px in the light theme and 390 px in the dark theme, with no script errors, failed requests or sideways scrolling.
  - A made-up GPX opened in 2.7 s, including loading Python, and matched the command line's result.
  - A second file reused the loaded Python. A bad file showed "not a GPX file".
  - Under Node.js, Pyodide gave the same trace as CPython, in 480 ms for 379 ticks.
- Fixed what the screenshots showed:
  - The "time below full tracking" tile compared the summed mode times (one tick longer) with the track's duration, giving "189.5 s of 189.0 s". It now shows a share.
  - The band label collided with the line.
  - The scale bar sat on the start label.
  - In a deep frame, the existing "camera view" label of the drone plot was clipped at the left edge.
- To check after publishing: that GitHub Pages serves Pyodide's `.mjs` files with a JavaScript type, which module workers need.

## Iteration 25: published, checked live, and iPhone apps (done: 281 tests pass)

- Owner input (2026-10-26): the owner said yes to pushing iterations 21 to 24, and that they have both an Android phone and an iPhone.
- Pushed `e404662`, and the workflow run passed and deployed.
- Checked on the live site:
  - GitHub Pages serves `.mjs` as `text/javascript` and `.wasm` as `application/wasm`, both compressed.
  - In a headless browser, the made-up recording opened in 4.2 s, including downloading Pyodide from the site, and gave the same result as the local build. A bad file was refused with a readable message.
  - Both examples render at 1280 px in the light theme and 390 px in the dark theme, with no errors or sideways scrolling.
- Corrected the page: Pyodide is about 6.4 MB to download, compressed, not the 13 MB it said, which is its unpacked size.
- Read the iPhone apps' GPX writers:
  - OsmAnd for iPhone stores the phone's accuracy in meters in `hdop`, like the Android app, and writes "OsmAnd Maps" as the file's creator, so the importer's OsmAnd rule holds on both.
  - Open GPX Tracker stores no accuracy, so its files get the 5 m guess.
  - [simulation.md](simulation.md) now has a table of the three apps.
- Next candidate, from having two phones: record the same walk on both at once, and run one as `phone_gnss` and the other as a stand-in for `tag_gnss`. Two receivers with independent errors would test the gate on real disagreement, which `companion.py` was designed for. Not started.

## Iterations 26 to 28 plan: make the simulated drone keep up (2026-10-26)

- Owner input (2026-10-26): the owner asked what else could be done before work away from the computer. The agent recommended fixing the follow logic the simulation exposed in iteration 21, then the camera batch, then two-phone support, and started the first. Everything stays local until the owner says to push.
- Iteration 26, the rider's motion (`motion.py`):
  - A constant-velocity Kalman filter estimates the rider's position and velocity in a local frame. It uses the drone's own pose, which a real autopilot reports and the simulation knows.
  - `Council.tick` takes the pose as an optional input. Without it, as in every existing log, nothing changes.
  - The trace carries the rider's estimated speed.
- Iteration 27, feed-forward:
  - The controller adds the rider's estimated speed along the drone's nose, as a share of the full-scale speed, to the forward command. The share shrinks toward zero when the speed estimate is uncertain.
  - The mode's gain still scales the whole command, so degraded still means half authority.
  - Simulation tests, as the safety rule asks for a change to control code:
    - a rider at 2 to 5 m/s is followed near the follow band instead of 7.6 to 30 m behind;
    - a rider who stops suddenly is never approached closer than a set distance;
    - a turning rider is followed without large overshoot;
    - noisy fixes from a standing rider do not make the drone wander;
    - with no pose, the commands are unchanged.
- Iteration 28, the website and docs:
  - The simulated follow example uses the new logic, with the old logic kept beside it for comparison.
  - [simulation.md](simulation.md) gets before and after numbers.
- Not in scope: the degraded threshold. A phone alone is still degraded at half authority, and that needs real data.
- Stop point: ask the owner before pushing.

## Iteration 26: the rider's motion (done: 293 tests pass)

- Added `motion.py`. It places each fused estimate in a local frame using the drone's pose, and filters east and north with a constant-velocity Kalman filter. The filter uses a 1.5 m/s² acceleration sigma, a guess. It reports the rider's velocity over the ground in the drone's frame, with its uncertainty, or nothing before the first estimate and after 5 s without one.
- `Council.tick` takes an optional `pose`. The simulation passes its drone's pose. Logs have no pose, so the replay tool, its example and its tests are unchanged. Traces carry `motion` only when there is one.
- Found while testing: the simulation ticks every 0.5 s and a phone fixes once a second, so every other tick repeats the last fix. A filter that took each tick's estimate as new would see the rider stop every other tick. Readings now carry `age_s`, the measurement's age; fusion reports the kept readings' weighted age; and the filter uses each measurement once, at the time it was taken. Logs may give `age_s`; it defaults to 0.
- Tests:
  - frame rotations;
  - convergence to the rider's speed;
  - the drone's own motion taken out, both when it flies alongside the rider and when it spins on the spot;
  - a repeated measurement adding nothing, and a steady speed from a 1 Hz fix on a 2 Hz loop;
  - restarting after a gap;
  - fusion's weighted age.
- The controller does not use the motion yet. Iteration 27 does.

## Iteration 27: feed-forward (done: 309 tests pass)

- The controller adds the rider's estimated speed along the drone's nose to its forward command, as a share of a 10 m/s full-scale speed. The council computes the share from the motion estimate, shrunk by its uncertainty, and the mode's gain still scales the whole command (decision D22). `Council(feed_forward=False)` gives the old controller, for comparison.
- Results from the simulation, with 1 Hz fixes:
  - A rider at 2 to 7 m/s is followed 6.2 to 10.0 m behind, against 8.0 to 31.6 m and losing a 7 m/s rider before.
  - A 90 degree turn stays within 5.1 to 7.6 m.
  - The example ride's median distance falls from 20.4 m to 7.0 m.
  - The full table is in [simulation.md](simulation.md).
- Found and fixed while testing: a rider who stops suddenly from 4 m/s was approached to about 2 m, because the speed estimate takes a moment to fall. The approaching part of the feed-forward now fades out across the follow band, and the closest approach is 3.4 m. Backing away from a rider who comes toward the drone is never faded.
- Found, not fixed, and present before this change too: with made-up 3 m errors on a standing rider's fixes, the drone came within 0.3 to 1.8 m of the true rider in five runs. A 4 to 5 m follow band needs better than metre-level positions. Candidates are listed in [simulation.md](simulation.md). Each needs simulation tests first.
- The simulation can add seeded noise to fixes while keeping the track as the truth, and its summary reports the closest approach.
- Tests:
  - feed-forward keeps 2 to 5 m/s riders within 8.5 m, and closer than the old controller ever got;
  - a 7 m/s rider is kept within 12 m;
  - a sudden stop is never closer than 3 m and settles in the band;
  - a turn stays within 3.5 to 9 m;
  - noisy fixes make the drone move at most 25% more than before;
  - degraded still halves the whole command;
  - with no pose, the commands are unchanged.

  The iteration 21 findings stay as tests of the old controller.

## Iteration 28: the website and docs (done: 309 tests pass)

- The replay page has a third example: the same made-up ride with the controller as it was before feed-forward (`data/sim-example-before.json`). The median distance is 20.4 m before and 7.0 m after, and the time in the band is 7% and 17%. A test checks that the new controller is closer.
- The tick panel shows the rider's estimated speed over the ground, its uncertainty, and the share fed forward. The first tile adds the closest approach.
- Checked in a headless browser at 1280 px in the light theme and 390 px in the dark theme: all three examples load with no errors or sideways scrolling, and the made-up GPX opens. Feed-forward brought the GPX ride's median distance from 53.5 m to 21.3 m; it is still degraded throughout at a phone's accuracy.
- Fixed what the screenshots and code review showed:
  - The distance chart's axis labels used quarter steps such as 37.5 m, which were clipped. They now use round steps.
  - The tick panel would have printed "null" for ticks without motion, because the DOM's `append` turns a null into text.
- [simulation.md](simulation.md) has the before and after table, and the history has a new phase.

## Iterations 29 and 30 plan: hold back when the position is uncertain (2026-10-26)

- Owner input (2026-10-26): the owner replied "yeah" to the agent's question about pushing iterations 26 to 28 and its proposed next step: fixing the close approach with noisy fixes.
- Iteration 29, a safety margin:
  - The council shows the controller the rider closer than estimated, by 2.5 times the estimate's one-sigma uncertainty, so the drone holds back further when it is less sure where the rider is.
  - If the reported accuracy is honest, 2.5 one-sided sigmas keep the real rider outside the band's near edge about 99% of the time.
  - `margin_sigmas=0` gives the iteration 27 controller.
  - Tried in a prototype first:
    - With honest 3 m fixes on a standing rider, the closest approach after the start rises from 0.2 to 1.5 m to 8 to 10 m.
    - With 3 m errors reported as 2 m, it is 3 to 5 m. The margin is only as good as the reported accuracy.
    - Clean following moves about 2.7 m further back.
  - Tests in the simulation, as the safety rule asks.
- Iteration 30, the website and docs:
  - The distance chart shows the band the controller aims for, pushed out by the margin.
  - A tile shows the time spent closer than the band's near edge.
  - The panel shows each tick's margin.
  - The "before" example becomes the controller without feed-forward or the margin.
- Stop point: ask the owner before pushing.

## Iteration 29: a safety margin (done: 317 tests pass)

- The council shows the controller the rider closer than estimated, by 2.5 times the estimate's one-sigma uncertainty, but never closer than 0.25 m (decision D23). The drone holds back further when it is less sure. `Council(margin_sigmas=0)` gives the iteration 27 controller. Each tick's margin goes into the trace, the settings record `margin_sigmas`, and the simulation summary reports the share of time closer than the band's near edge.
- Results, with the full tables in [simulation.md](simulation.md):
  - **Honest 3 m errors:** a standing rider is no longer approached closer than 8.2 m after the start, against 0.3 to 1.8 m before.
  - **The same errors reported as 2 m:** 2.9 to 4.9 m. The margin is only as good as the reported accuracy. Feed-forward alone had made this case worse, at 0.0 to 0.7 m.
  - **A sudden stop:** stays 6.1 m clear.
  - **The cost:** clean following sits at 9 to 12.5 m instead of 6 to 10 m, and the example ride's median distance is 12.2 m, against 7.0 m with feed-forward alone and 20.4 m originally.
- Tests:
  - the earlier controllers are pinned with `P_ONLY` and `FEED_ONLY`, so their findings stay checked;
  - new tests cover noisy fixes with honest and under-reported accuracy, following and stopping with the margin, the margin's size, and the geometry of moving the estimate closer.
- Also changed: the replay tool's commands for the example log now include the margin, as every caller of the council does.

## Iteration 30: the website and docs for the margin (done: 317 tests pass)

- The distance chart shades the band the controller aims for, pushed out by each tick's margin, and draws the band's near edge (3.79 m) as a dashed too-close line, with a legend.
- The second tile is now the time spent closer than the band. It is 0% for both examples and the made-up recording.
- The panel shows the tick's margin, and "How to read it" explains it.
- The comparison example is the original controller, with neither feed-forward nor the margin.
- Checked in a headless browser at 1280 px in the light theme and 390 px in the dark theme: all pages, links and the parts slider work, with no errors or sideways scrolling. The made-up GPX ride, at a phone's accuracy, is now followed at a median of 36.9 m, the price of holding back when the position is uncertain.

## Iterations 31 to 34 plan: the camera (2026-10-26)

- Owner input (2026-10-26): the owner replied "ok" to the agent's question about pushing iterations 29 and 30 and its proposed next step, the camera batch agreed earlier.
- Iteration 31, a simulated camera:
  - The kinematic simulation gets a camera source with a 90 degree field of view and a range limit. It uses the error model already in `sources.camera_estimate` (0.05 rad of bearing, 15% of range), with seeded noise, and gives a reading only when the rider is in view.
  - Fused with the phone, it should show how a camera shrinks the uncertainty and so the safety margin. The error model is a placeholder, not a measurement.
- Iteration 32, a person detector:
  - YOLOX-Nano (Apache-2.0, the authors' own ONNX export, 3.7 MB), run with onnxruntime-web 1.30.0 (MIT) in Node.js for tests and timing.
  - Box decoding and overlap removal go in a small JavaScript module, tested with Node's own test runner, in CI too.
  - Measure the time per frame here, and estimate the Pi Zero 2 W, labelled as an estimate, with a script the owner can run on a Pi.
  - No AGPL or GPL models.
- Iteration 33, a camera page on the website:
  - The visitor's webcam, or a photo they choose, goes through the detector in their browser.
  - The person holding a printed ArUco marker (js-aruco2, MIT) is the rider. Everyone else is blurred before anything is drawn, and is never tracked.
  - The rider's box goes through the repo's own Python (Pyodide) for the camera estimate and the follow command.
  - Nothing is recorded or uploaded, and the page has a marker to print.
  - Consent and bystander privacy: only a person showing the marker is followed, and the page says to point it only at people who agree.
- Iteration 34: docs and checks.
- Stop point: ask the owner before pushing.

## Iteration 31: a simulated camera (done: 323 tests pass)

- `sim.Camera` stands in for a person detector:
  - It sees the rider only inside the council's 90 degree view and within 30 m, and misses at random 10% of the time.
  - It makes the box a detector would, with the error model already in `sources.camera_estimate`, and passes the box through that function.
  - It is idealised: no other people, no wrong detections, nothing in the way. Its numbers are placeholders.
  - The summary reports the share of ticks the camera saw the rider.
- Results, with the table in [simulation.md](simulation.md):
  - With a phone at 4 m accuracy, adding the camera takes the follow from degraded the whole time, 21 to 38 m behind, to tracking about 87% of the time, about 11 m behind.
  - On the example ride, it bridges the 15 s gap in the fixes, so there is no hold, and the median distance falls from 12.2 m to 9.7 m.
  - In no case did the drone come closer than the band's near edge.
- Tests:
  - the camera sees only in view and in range, and its readings carry `camera_estimate`'s error model;
  - a degraded phone follow becomes tracking, and the gap is bridged;
  - noisy fixes still never bring the drone too close;
  - the miss rate holds, and the seed repeats.
- The website has a third simulated example, the same ride with the camera (`data/sim-example-camera.json`).

## Iteration 32: a person detector (done: 324 Python and 7 JavaScript tests pass)

- Chose YOLOX-Nano: Apache-2.0, the authors' own ONNX export (3.7 MB), 25.8 mAP on COCO. The common alternatives' licences were checked on GitHub: Ultralytics' YOLOv5, v8 and 11 are AGPL-3.0, YOLOv7 and v9 are GPL-3.0, and Yolo-FastestV2 has no licence.
- The model runs with onnxruntime-web 1.30.0 (MIT). That release is from 2026-09-14; the 1.31.1 released that day was passed over as too new.
- The build pins both pieces: the runtime by npm's hash, and the model by a sha512 hash taken on first download, because GitHub publishes none. `fetch_vendor` can now copy a single file as well as files from a tarball.
- `site/assets/detector.js` prepares the frame, decodes the 3,549 candidate boxes, keeps people and removes overlaps. It runs unchanged in the browser and in Node.js. Seven tests run with Node's own test runner, and CI now runs them.
- Timing on this machine (Intel i9-11980HK): about 70 ms per frame on one thread in Node.js. On the Raspberry Pi Zero 2 W, the estimate is about 250 ms, or 4 frames a second, with ncnn. That scales ncnn's published Pi Zero 2 W result for NanoDet-m (166 ms for 0.72 GFLOPs) to YOLOX-Nano's 1.08 GFLOPs. `node tools/detect_bench.mjs` measures it on a real Pi, as an upper bound.
- Checked on three COCO validation photos in a headless browser: 1, 11 and 4 people found, with the boxes in place, at 71 to 119 ms per frame. This confirms the input format: raw BGR values, padded at the top left. The photos stayed on the agent's machine.
- Found while testing: this onnxruntime-web build cannot use threads in Node.js, so the timing tool uses one.
- See [camera.md](camera.md).

## Iteration 33: the camera page (done: 329 Python and 12 JavaScript tests pass)

- Added `camera.html`, linked from every page and from the overview:
  - The visitor's camera, or a photo they choose, goes through the detector in a worker, and js-aruco2 (MIT, pinned) finds the printed marker.
  - The person whose box holds the marker is the rider (`rider.js`). If the marker is hidden, the same person is kept for one second by overlap.
  - The whole picture is blurred and only the rider's box is drawn sharp, so missed people stay blurred too (decision D24).
  - The rider's box goes to `follow_me.camera_view` in Pyodide, which keeps a council between frames: the estimate, the safety margin, the mode and the command.
  - The camera stops when the page is hidden, and nothing is recorded or uploaded.
- The two workers that run Python now share `python.js`, and the build reports `camera` in `data/build.json`.
- Tests:
  - `test_camera_view.py`: the estimate is `camera_estimate`'s, the commands follow from it, and a lost rider walks down the modes in seconds;
  - `rider.test.mjs`: the holder is the smallest box around the marker, only the right marker counts, and the hold works and then lets go.
- Checked in a headless browser with a COCO photo of 11 people and the marker pasted onto one, kept on the agent's machine only:
  - **Photo mode:** found all 11, followed only the marked person, and blurred a bystander's region from 12.5 to 1.9 on a sharpness measure, while the rider's stayed at 14.5 of 15.1.
  - **Live camera mode:** with Chromium's fake camera playing the same picture, it ran at 73 ms a frame and stopped cleanly.
  - **Layout:** no errors or sideways scrolling at desktop width in the light theme and phone width in the dark theme.

## Iteration 34: checks and docs (done: 329 Python and 12 JavaScript tests pass)

- Checked a full build in a headless browser:
  - all five pages at 1280 px in the light theme and 390 px in the dark theme, with no errors, failed requests or sideways scrolling;
  - every same-site link loads;
  - the parts page still re-renders in 0.3 s;
  - the replay page's four examples load, and a GPX still opens through the refactored worker.
- Docs: [camera.md](camera.md) covers the detector, its speed and the camera page; [privacy-and-rules.md](privacy-and-rules.md) covers the page's rules; decision D24 records the blur-everything design. The history has a new phase.
- Not done: a camera on a drone, detection measured on real rides, and the Pi Zero 2 W timing measured on a real board (`tools/detect_bench.mjs` is ready for it).
- Published `ed81598` on 2026-10-27 after the owner's "ok". The workflow run passed, including the 12 JavaScript tests in CI.
- The live check:
  - GitHub Pages serves the runtime's `.mjs` as JavaScript and its `.wasm` as `application/wasm`.
  - A first start downloads about 13.6 MB compressed; the page says about 15 MB.
  - In a headless browser, the live camera page followed only the marked person in a test photo, at desktop and phone widths, and blurred the bystander, at 102 to 107 ms a frame.
  - Chromium's fake camera ran and stopped cleanly.
  - There were no errors.

## Next candidates (not started)

- In the order the owner agreed on 2026-10-26:
  1. The owner prints the hole-size gauge and the test bars and reports which hole fits each screw, the measured grams, and the printer and settings. These set the hole sizes for the tag case and the thrust stand before those are printed.
  2. (Started as iterations 21 to 24.) Run the owner's own phone recording through the council: express the mode machine's thresholds in seconds rather than ticks, so their timing does not depend on the loop rate (found in iteration 16; a phone logging once a second would double every timeout); add a simple simulated drone that follows the controller's commands; and import a recording from a GPS-logging app in the browser with Pyodide, turning positions into offsets and never uploading or committing them.
  3. A camera batch: a person detector under an open licence (not AGPL), tested on recordings; an estimate of whether the bench kit's Pi Zero 2 W runs it fast enough; and a browser demo that locks onto only the person holding a printed marker and blurs everyone else.
- Start the bench kit from pass 3: a Pi Zero 2 W with its camera cable, one tag, and a measurement of real tag range and battery life. Then log real data for the replay tool.

## Open questions for the owner

- What is the Pixel 8a for? The model assumes the drone's onboard computer and camera (pass 4). Confirm, because the rider's companion is your existing phone.
- Does the $100 budget include the Pixel? The model keeps it outside the budget. The $250 is already more than the budget.
- Do you already own an ELRS-compatible transmitter? It is the largest placeholder in the drone passes ($60 to $120).
- What tools can FAU engineering and IEEE lend or book: a PCB mill or etching setup, soldering and hot-air stations, a bench power supply, a load cell, a laser cutter? See [lab-access.md](lab-access.md). (Money is not on this list: the owner does not like asking for it.)
- How many is "tons" of drones, what would count as success, and how should the first flying drone be paid for without asking for money? See [vision.md](vision.md).

## Iteration 35: how far the detector can see (planned and done 2026-10-27)

- Owner input (2026-10-27): the owner asked what else could be done before work away from the computer. The agent recommended measuring the detector's range and putting it into the simulated camera, then two-phone support, then refreshing stale prices. It started the first. The plan was given in the conversation and is written here with the result.
- `tools/detector_recall.py` and `tools/detector_recall.html` measure recall on a seeded sample of COCO validation photos. The detector runs in a browser on photos placed inside a site build, and the script matches its detections to the drawn boxes.
  - The first run was a prototype in the agent's scratch space. Re-run through the committed tool, it gave identical detections, 500 photos in 43 s.
  - The photos stay on the machine that runs the tool and are never committed.
- Result, at the camera page's 0.35 score, for all 1,950 people:
  - 89% found when 128 px or taller in the input (under 4 m with a 70 degree camera);
  - 66 to 69% at 48 to 96 px (5 to 11 m);
  - 47% at 32 to 48 px (11 to 16 m);
  - 31% at 24 to 32 px;
  - 12% at 16 to 24 px;
  - under 5% below 16 px.

  It made 0.33 wrong detections per photo. Clearly visible people (10 or more of 17 body points marked) were found about 10 points more often. The table is in [camera.md](camera.md).
- The simulated camera now sees the rider only as often as this measured curve gives (`MEASURED_RECALL`, by height on screen). That replaces the placeholder of 90% out to 30 m, which was far too optimistic.
- Found:
  - At phone accuracy, the safety margin keeps the drone 15 to 40 m back, where the rider is seldom found. With the measured camera, a 4 m/s follow stays at 36.8 m with 4% tracking, a trap.
  - A 2x crop around where the council expects the rider breaks it: 15.8 m with 64% tracking.
  - A narrower lens did worse, but that is confounded, because the box-height controller moves the follow distance out with a narrower lens.
  - Cropping is listed as the next camera candidate.
- Tests:
  - the recall curve and its sampling;
  - mechanism tests use a camera that always sees;
  - the measured camera helps a degraded follow only a little, and the crop breaks the trap.
- The camera page now states the detector's range.

## Iteration 36: two phones on the same walk (planned and done 2026-10-27)

- The plan, from the owner's earlier "both" (they have an Android phone and an iPhone) and the agent's recommendation on 2026-10-27: run two recordings of the same walk as phone and tag, and check the phones' reported accuracy, which the safety margin relies on.
- `recording.read_gpx_pair` reads two GPX files onto one origin: the first recording's first fix, and the earlier start time. They must overlap in time. The parsing was split from the offsetting so both files share it, and the coordinates and times still go no further than the importer.
- `recording.apart` compares the phones:
  - the median and 95% separation over their shared time;
  - the median their reported accuracies predict if honest, read as 68% radii as Android reports them;
  - a verdict: optimistic above a 1.5 ratio, cautious below 0.67.

  Errors both phones share cancel, so the separation is a lower bound on each phone's error.
- `sim.simulate(..., second=...)` adds the second phone as `tag_gnss` readings, and takes the rider to be midway between the phones. Traces carry the second track. The CLI accepts two files, and the replay page opens one or two and draws the second phone's track.
- Made-up check, two walks with 2 m of error per axis:
  - **Honestly reported:** "about right", ratio 1.05; median distance 11.7 m and never too close.
  - **Understated as 1 m:** "optimistic", ratio 3.18; median 7.7 m, 2% of the time closer than the band, and 11.5 s of dead reckoning where the gate threw out readings that disagreed more than their claimed accuracy allowed.
- Tests:
  - a shared origin and clock, and recordings that do not overlap refused;
  - honest pairs called about right and understated ones optimistic;
  - the phone and tag sources;
  - the gate rejecting a phone 15 m off;
  - the CLI with two files.
- Checked in a headless browser: two files opened together, the note gave the verdict, and the second track was drawn, with no errors.

## Iterations 37 to 39 plan: crop around the rider (2026-10-27)

- Owner input (2026-10-27): the owner replied "ok" to the agent's question about pushing iterations 35 and 36, and to its proposed next step, cropping.
- Iteration 37, measure a crop on COCO:
  - For each drawn person, crop a square around them, three times their height and inside the photo. Scale it to the detector's input, and check whether the detector finds them.
  - This measures the gain for a camera with no spare pixels, such as a 640 x 480 webcam, where the crop is only enlarged. A camera with spare pixels would gain more.
  - Crops centred on the drawn box are kinder than crops centred on an estimate, so the result is an upper bound for that camera.
- Iteration 38, the crop in the simulation:
  - The camera crops around where the council last placed the rider, when it has an estimate.
  - It falls back to the whole frame when there is no estimate, when the rider would not fit in the crop, or when the rider is outside it.
  - Two settings: a camera with spare pixels (the rider's height times the zoom), and one without (the curve measured in iteration 37).
- Iteration 39, the camera page:
  - The marker starts the follow. A 15 cm marker is only about 7 pixels wide at 10 m on a 640-pixel webcam, too small to read. So after that, the same person is followed by box overlap from frame to frame.
  - The follow stops if the person is lost for a second, or if two people overlap the rider's last box. It does not guess between people.
  - The detector runs on a crop around the rider's last box.
  - Tests and a headless check.
- Stop point: ask the owner before pushing.

## Iteration 37: a crop, measured on COCO (done)

- `tools/detector_recall.html` has a crop mode, `?mode=crop`. It runs the detector once per drawn person, on a square crop three times their height (at least 160 pixels, inside the photo), enlarged to the input. `tools/detector_recall.py crop` compares that with the whole photo for people of the same height.
- On the same 500 photos, 1,950 crops, at a score of 0.35, cropping found people of 16 to 48 px far more often: 57 to 70%, against 12 to 46% in the whole photo. People 96 px and taller gained nothing. No camera detail was added, so this is what a webcam can get. Crops centred on the drawn box make it an upper bound. Full table in [camera.md](camera.md).
- The tool now draws the whole-photo mode through the same function as the crops, so its numbers moved by up to 2 points. The simulation's `MEASURED_RECALL` was updated to match.

## Iteration 38: the crop in the simulation (done: 339 tests pass)

- `sim.Camera(crop=True)` crops around where the council last placed the rider: three times the expected height, at least a third of the frame. When that crop holds the rider (`sim.crop_holds`: centred near them, and they fit), the measured crop recall applies. Otherwise the whole frame's applies.
- Results: at phone accuracy, cropping takes a 4 m/s follow from 36.8 m behind with 4% tracking to 15.7 m with 65%, and a 2 m/s follow from 17.6 m and 29% to 14.2 m and 66%. The example ride tracks 89% of the time at 10.7 m. A camera zooming 2x into spare pixels does about as well.
- Tests: the trap broken by the measured crop and by a 2x zoom; when a crop holds the rider.

## Iteration 39: cropping on the camera page (done: 339 Python and 15 JavaScript tests pass)

- `rider.js`:
  - The marker starts a follow, and box overlap from frame to frame continues it, even when the marker is too small to read. Before, overlap kept a rider for one second.
  - The follow stops after a second lost, or at once when two people overlap the rider's last box. It never guesses between people (decision D25).
  - While a lost rider is waited for, the page neither draws their old box sharp nor sends it on.
  - `cropAround` gives the crop: three times the rider's height, at least 160 pixels, inside the frame.
- `camera.js`:
  - While there is a rider, followed or waited for, the detector looks at the crop around their last box, enlarged, and the page draws the crop dashed. Otherwise it looks at the whole frame.
  - Found while testing: switching back to the whole frame after a single missed detection lost a small rider within a second, because the whole frame finds them far less often. Waiting now keeps the crop.
- Checked in a headless browser:
  - The photo mode is unchanged.
  - With a fake camera playing a made-up video, a lone rider shrinking from 332 to 93 pixels tall was followed throughout: by the marker, then by overlap once the marker could not be read, through the crop. That held for over 10 seconds at a size where the whole frame no longer found them.
- Also found while testing:
  - My first test image had a marker covering most of the torso, which hid the person from the detector at a distance. The page now advises a 15 to 20 cm marker.
  - A dense group shrunk this far stops the follow as intended.
  - After JPEG compression this rider was found down to 93 pixels tall, not at 66.
- JavaScript tests: following by overlap for as long as it lasts, waiting unseen and letting go, stopping when two people overlap, and the crop's geometry.

## Iteration 40 plan: re-check the out-of-date prices (2026-10-27)

- Owner input (2026-10-27): the owner replied "ok" to the agent's question about pushing iterations 37 to 39, and to its proposed next step, refreshing the cost model's out-of-date prices.
- Only 10 of the 51 sourced prices (snapshot or official) were dated within 12 months of the 2026-10-10 cutoff. The other 41 were undated or year-only.
- Re-check each of the 41 on its listed sources, through the agent's web access:
  - Record what a source shows today, with `checked` set to 2026-10-27. Low and high become the lowest and highest prices seen today across the row's sources.
  - Replace a source that is gone with one selling the same thing, and say so in the note.
  - Leave a row undated when none of its sources could be read, and say which were tried.
- Move `AS_OF` to 2026-10-27, so today's dates count, and update the docs that quote the cutoff.
- Placeholders stay guesses: this iteration re-checks sourced prices only.
- Stop point: ask the owner before pushing.

## Iteration 40: the prices re-checked (done: 339 Python and 15 JavaScript tests pass)

- Read on 2026-10-27 through the agent's web access: stores' own product data, LCSC's product pages, and fetched pages. 37 of the 41 rows now carry that date. With the 10 already fresh, 47 of 51 sourced prices are dated within 12 months of the new cutoff, `AS_OF` = 2026-10-27.
- Not re-checked, still undated:
  - the used Pix32 v5 (eBay blocked automated reading);
  - single-sided FR4 (Newark and Mouser timed out);
  - N52 magnets by weight (the vendor page would not load);
  - factory stator cores (the listing blocked automated reading).
- How rows were set: low and high are the lowest and highest prices seen that day across a row's sources. Sources that are gone were removed. Sources that could not be read were kept, and the note names them.
- Notable changes:
  - **Raspberry Pi 5 4 GB:** $110, not $70. Raspberry Pi raised it by $15 on 2026-02-02 and by $25 on 2026-04-01 (correction C15).
  - **ESC gate driver:** the cheaper JSMSEMI FD6288Q is no longer listed at LCSC (its page says "Part not found"), and JLCPCB's page shows no stock or price. The Fortior original is $1.15 to $2.37 and out of stock at LCSC. A search engine's cached page still showed the JSMSEMI part in stock, which LCSC's own page and API contradict. Iteration 41 looked for alternatives.
  - **Bare NEO-M9N:** $16.15 to $16.55 at LCSC, against $10.99 to $16.04 before. Symmetry's cheaper price could not be re-read: its page now redirects to Braemac.
  - **2207 motor:** the T-Motor V2207 V2 was sold out at Pyrodrone ($16.99), and T-Motor's store blocked reading. The row is now a known-brand 2207, priced from the EMAX E3 at $14.99 to $17.99, against $10 to $13.50 before.
  - **Pix32 v6:** $189.00 to $252.97, so a used v5 at $149 now saves $40 to $104.
  - **Others:**
    - STM32H743: $7.86 to $10.78.
    - JLCPCB's loading fee per extended part: $3.07.
    - Cells from a US distributor: $4.99 to $6.99, against $1.00 to $3.20 wholesale before.
    - The load cell set: $7.45 to $13.90.
    - PLA: $10.29 to $17.99 per kg.
    - ELRS nano receivers: $9.99 to $18.99.
  - **Factory magnets:** the listing's $0.01 tier (5,000 or more) was left out, because a 1.2 g N52 disc holds about $0.05 of rare earth at September 2026 metal prices. The minimum is now 10 pieces, as the listing says. The Alibaba listing is gone.
  - **Single prices:** where only one seller could be read, a range became one price: the Tello ($79), the 3018 mill ($169), and the 2-layer board ($0.40 before shipping).
- Results:
  - Pass 0: $668.18 to $977.10, against $557.91 to $964.58 before.
  - Pass 5, the bench kit with a made tag: $69.13 to $99.20, still inside $100.
  - Pass 10: $239.66 to $544.96, against $207.86 to $534.21, with $361.63 to $841.62 of cash at minimum orders.
  - The motors' factory parts now save more than the own GPS board.
- Docs:
  - The generated tables were re-synced.
  - The prices quoted in the text of these docs were updated: cost reduction, supply side, make-or-own, motors, pipeline, PCB plan, companion tiers, vision, build plan and project context.
  - The group-order plan's two sample prices are dated, and its magnet line gives the price tiers.
  - The website's cost page says prices were seen up to the cutoff, instead of "many are older".
  - Older entries in this log and in the history keep the old figures as records of their time.
- A test pinned the shipped PLA price. It now expects $10.29.
- Pushed 2026-10-27 (c611e7e) after the owner's "ok". The workflow passed. The live site reports commit c611e7e, the 2026-10-27 cutoff and 47 of 51 sourced prices dated, and its cost page carries the new banner.

## Iteration 41: the ESC gate driver (planned and done 2026-10-27)

- Owner input: the owner replied "ok" to the question about pushing iteration 40. The one open computer-only item was a source for the gate driver, so the agent looked for one.
- Read live at LCSC through its product API, which returns nothing for a part that is no longer listed:

  | Part | Package | In stock | Price, one piece to the largest break |
  |---|---|---|---|
  | Fortior FD6288Q (the part the model prices) | QFN-24 | 0 | $2.37 to $1.15 at 1,000 |
  | Fortior FD6288T (same family) | TSSOP-20 | 0 | $0.88 to $0.49 at 1,000 |
  | JSMSEMI FD6288Q and FD6288T | | not listed | |
  | EG Micro EG2133 (C190343) | TSSOP-20 | 3,996 | $0.46 to $0.27 at 2,000 |
  | TI DRV8300DIPWR | TSSOP-20 | 203 | $1.23 to $0.71 at 1,000 |

- The EG2133's datasheet reportedly has active-low low-side inputs (found in a search summary of a Chinese datasheet, version 1.0, 2017; not read in full), so it may not be a drop-in. The DRV8300 is a different family: 100 V, 750 mA and 1.5 A drive. Neither is checked against an ESC design, because none is drawn yet.
- The model still prices the FD6288Q. Swapping to either alternative would lower an ESC by about $2 to $8, so the totals stand. The material's note lists the alternatives.
- Search snippets disagreed with the live pages on stock: one cached page showed 61,569 FD6288T in stock, and another showed the JSMSEMI part in stock. Stock here is what the LCSC API said on 2026-10-27. LCSC's stock is not JLCPCB's assembly library: stock for factory assembly needs a check on JLCPCB's parts page.


## Iteration 42 plan: independent 3D scenario sandbox (2026-11-15)

- Owner input: expand the hobby simulator to synthetic outdoor ball and board retrieval, shallow-water pickup with waterproof tentacles, an indoor soda-can mission, and footage following a consenting synthetic pennyboard rider.
- Add only `src/follow_me/scenario.py` and focused `tests/test_scenario.py`: serializable 3D data types, six stable presets, a deterministic trace runner, pickup/drop-off phases, water and capability checks, onboard-camera framing, events and summaries.
- Keep this standard-library, local-offset, z-up kinematic sandbox independent of the existing 2D controller and simulation. It is not flight validation, fluid physics, or a hardware capability claim. A later UI wave may consume its `asdict`/JSON-compatible output; do not change website code in this wave.
- Test preset determinism and successful defaults, attachment/release, dry-drone water retrieval and waterproof refusal, payload rejection, sandbox combinations, consent/framing, serialization and invalid settings. Run the focused tests and the existing sim/controller/motion tests. Do not commit or push in this wave.


## Iteration 42 result: independent scenario core (done: 61 focused + 78 regression tests pass)

- Added `src/follow_me/scenario.py` and `tests/test_scenario.py` without changing the old 2D controller or simulation. The six stable preset IDs are `follow_ride`, `soccer_land`, `soccer_water`, `indoor_soda`, `pennyboard_land`, and `object_sandbox`.
- The deterministic z-up trace contract carries config, frames, events and a summary; retrieval covers approach through release/complete, and follow mode records explicit synthetic consent and ideal framing statistics. Waterproof-off water missions and excessive payloads stop visibly before pickup.
- All 61 focused scenario tests and 78 requested regression tests passed in the core wave. No website files were changed in that wave and no commit or push was made.

## Iteration 43: interactive website and documentation (done: 401 Python and 26 JavaScript tests pass)

- Added `site/scenario.html`, a focused industrial field-lab stylesheet, the scenario controller/worker, pure tested helpers, and a procedural z-up three.js renderer with a top-down SVG fallback. The page includes preset and independent sandbox controls, run/reset, manual playback and scrubbing, speed, camera selection/reset plus native orbit/zoom alternatives, telemetry, textual descriptions, and an event table with keyboard-accessible time navigation.
- Preset traces are generated by `follow_me.website` under `data/scenario-*.json`, so defaults load paused without Pyodide. Custom settings use the same core in the existing same-origin `loadPython()` pattern. Busy state and stale responses are handled. Non-waterproof water runs retain `waterproof=false` and surface the core's stopped reason. No autoplay, backend, upload, analytics, external runtime request, or new vendor dependency was added.
- Added `scenario` to the browser Python modules and `scenario.html` to every page's navigation and the overview cards. Old replay trace generation is unchanged. The build reports whether the scenario's three.js view is available.
- Added 11 pure JavaScript scenario tests and website coverage for every generated preset. The final suite is 401 Python tests and 26 JavaScript tests passing. `follow_me.docs_sync --check` and `git diff --check` pass. Both `PYTHONPATH=src .venv/bin/python -m follow_me.website _site` and the full `--vendor --render-parts` build succeeded.
- Added [scenarios.md](scenarios.md) and updated the project context, simulation, website, privacy, decisions, history and README records. No new source or dependency required a references update.
- Final verification found and fixed a fallback-specific bug: activating the SVG view after scrubbing used to reset the drawing to frame zero while telemetry stayed on the selected frame. Viewer restoration now reapplies the selected frame, with a mocked-viewer regression test.
- Caveat: an interactive browser check could not be run in this environment because the configured Playwright Chrome executable is absent. Syntax checks, unit tests, link/import checks, both static builds, and a direct vendored-Pyodide custom non-waterproof run pass; visual/browser behavior still needs a browser check before publication. No commit, push, deployment, owner review, or hardware test was performed.

## Iteration 44 plan: offline replay outage report (2026-11-26)

- Preserve the uncommitted independent 3D scenario core, viewer, tests, documentation, and untracked files; reconcile the outage-report patch with them rather than replacing those edits.
- Add a replay `--outages` JSON report that validates finite, nondecreasing timestamps before replay, groups consecutive missing-estimate ticks, and records the preceding estimate, sampled fallback transitions, recovery estimate/mode, startup loss, and outages still open at end of log.
- Reject simultaneous `--json` and `--outages`; cover the shipped synthetic example, startup/recovery/open outages, invalid times, and conflicting formats with focused tests.
- Merge the replay command and limitations into the existing scenario-aware documentation, then run the full Python and JavaScript suites, generated-docs check, and synthetic outage example. Consider a narrow existing-scenario browser smoke check only if the repository's Playwright setup and a browser are already available. No commit, push, deployment, hardware, or SITL flight action.

## Iteration 44 result: offline replay outage report (done: 406 Python and 26 JavaScript tests pass)

- `follow_me.replay --outages` emits `follow-me-outages/1` JSON. It validates every timestamp as finite and nondecreasing before calling the stateful replay, then groups each consecutive missing-estimate interval with its last preceding estimate time, first/last missing sample, missing-tick count, sampled mode transitions, and first recovered estimate time/mode. Startup loss and an open end-of-log outage use explicit `null` boundaries; degraded recovery counts as an estimate.
- The CLI rejects `--json` combined with `--outages`. Five focused tests cover the complete fallback sequence in the existing synthetic example, startup/recovery/open intervals, invalid times before replay, empty logs, and conflicting formats.
- Focused scenario baselines remained green: 80 Python tests (`test_scenario.py` plus `test_website.py`) and 11 JavaScript scenario tests. Focused replay tests passed 18 tests. The final full run passed 406 Python and 26 JavaScript tests; `follow_me.docs_sync --check` passed, and the synthetic example reported one 104-tick outage from 3.5 through 55.0 s, recovery at 55.5 s in tracking, and dead-reckoning/hold/return-home transitions at 3.5/8.5/53.5 s.
- Merged the command and sampling/privacy limitations into the existing scenario-aware project records without replacing the uncommitted 3D work. No browser smoke harness was added and no interactive WebGL/browser check was run because the repo's direct environment has no locally resolvable Playwright package or browser executable. No commit, push, deployment, owner review, hardware, or SITL flight action was performed.


## Iteration 45 plan: offline synthetic handoff export (2026-11-26)

- Preserve all uncommitted scenario, website, and replay-outage work. Read the aerial workload study schema and README only as the versioned `synthetic-aerial-handoffs/1` consumer contract; do not edit or import the sibling repository.
- Add a separate versioned synthetic handoff report with anonymous IDs, source format and canonical SHA-256 provenance, consent/privacy labels, and explicit non-physical-validation limitations. Map only actual retrieval approach/release/complete events; do not invent prerequisites, evidence receipts, deadlines, delivery, inspection, readiness, or physical grasp outcomes.
- Add an offline conversion CLI with explicit output paths and a caller-supplied synthetic deadline. Convert scenario seconds to nonnegative integer minutes by a tested ceiling rule, and emit only fields allowed by the consumer schema.
- Test required fields, deadline and absent-evidence timing, duplicate/missing events, deterministic bytes, privacy/consent, incomplete traces, and rejection of follow/phase-only physical interpretations. Update the existing scenario/project records, then run focused and full Python/JavaScript tests, docs sync check, an offline export example, and `git diff --check`. No commit, push, deployment, hardware, SITL, or flight action.


## Iteration 45 result: offline synthetic handoff export (done: 434 Python and 26 JavaScript tests pass)

- Added `src/follow_me/handoff.py` and `tests/test_handoff.py`. The versioned `follow-me-synthetic-handoffs/1` report keeps anonymous IDs, canonical source SHA-256/`follow-me-scenario-v1` provenance, and fixed consent/privacy/limitation labels. Only actual retrieval approach/release/complete events support readiness and synthetic handoff completion; an incomplete retrieval exports no handoff, and duplicates or contradictory lifecycle events fail.
- The offline `report` and `convert` CLI commands require explicit output paths. Conversion to `synthetic-aerial-handoffs/1` requires an explicit synthetic `--due-minute`, uses tested ceiling seconds-to-minutes conversion, and emits only consumer-schema fields. It omits prerequisites and evidence timestamps, keeps `evidence_recorded=false`, and rejects unsupported report fields, changed safety/privacy labels, follow traces, malformed times, and false physical interpretations.
- The documented `soccer_land` example wrote a 980-byte report and 381-byte consumer document under ignored `_site/`; release at 15.3 s became minute 1 with deadline minute 1. No aerial repository file was edited, imported, or used as a runtime dependency.
- Verification passed 28 focused export tests, 126 focused export/scenario/replay/website tests, the full 434-test Python suite, all 26 JavaScript tests, `follow_me.docs_sync --check`, and the deterministic export example. No commit, push, deployment, owner review, hardware, SITL, or flight action was performed.


## Replay file privacy, 2026-11-27

Plan: add a way to discard local trace and GPX imports while keeping the replay viewer open. Check the normal file picker and a pending or failed import with synthetic files.

An agent-run Chromium check opened a synthetic JSON trace, discarded it, repeated the check on malformed JSON and interrupted a synthetic GPX import while its test worker was pending. Each reset returned to the built-in example, removed the imported filename and hid the reset button. The browser made only local GET requests during the check.

To repeat the basic check, save a copy of the built site's data/replay-example.json with a distinctive synthetic filename. Open that copy in the viewer and choose **Forget opened files**. The log selector should show the built-in example, and reopening the picker should allow the same file to be selected again.


## Iteration 46 plan: Forget while the Python GPX worker is parsing (2026-11-27)

- Preserve all existing scenario, handoff, replay-outage, and replay-privacy work. This orchestration explicitly prohibits commits and pushes, superseding the usual commit/push loop for this task.
- Reproduce the existing synthetic offline JSON checks, then add a deterministic regression that invalidates an import before its worker completion is delivered. Add an offline Chromium check using the existing replay reproducer pattern, cached static Pyodide fixtures, and a fake GPX recording only.
- Exercise Forget after the real Python worker reports that it is running, wait for that worker to finish, and require only the four built-in traces to remain. Retain valid two-tick stepping, malformed-JSON rejection, local-static-GET-only request accounting, and no page errors.
- If the race fails, change only the replay import/reset path: invalidate pending file and worker completions and restore the built-in example without reloading or resurrecting imported data. Do not alter flight, controller, recording, or simulation behavior.
- Run the focused JavaScript regression, offline browser checks, full `python3 -m pytest`, JavaScript suite, generated-docs check, and diff checks. Record exact measured request scope, environment limits, and the unchanged HEAD; no commit, push, deployment, external request, hardware, SITL, or flight action.

## Iteration 46 result: Forget during real GPX parsing (done: 434 Python and 28 JavaScript tests pass)

- The new offline browser check failed before the fix with `GPX worker did not finish after Forget`: the existing page reload terminated the active worker. A two-test `ImportRace` regression now pins stale-completion rejection and a fresh generation for a later import.
- `replay.js` generation-checks JSON reads, GPX file reads, and worker responses. Forget during an active worker parse now removes imported entries, clears both file inputs and the hash, hides Forget, and restores the built-in example in place. The worker finishes, but its stale trace is ignored. Ordinary JSON and pending-file resets retain the reload behavior required by the unchanged original reproducer.
- The real-worker check exposed and fixed one additional narrow worker bug: Pyodide 314 treated JavaScript `null` as `JsNull`, so a single GPX did not reach Python's `second is None` branch. The worker now maps no second file to Python `None`; no recording or simulation Python code changed.
- Final offline Chromium 156.0.8078.4 evidence used only a static synthetic two-tick JSON trace, malformed JSON, and a three-fix fake GPX at 0,0. The worker reported running before Forget and returned a nonempty trace afterward; the imported trace stayed absent and exactly four built-ins remained. Valid stepping, malformed rejection, three complete built-in restorations, and no page errors all passed.
- Request scope: the unchanged original `evidence/drone-replay/check.cjs` run passed with 55 attempted requests, all loopback static GETs over its 10 allowed paths. The extended `tests/browser/replay-forget.cjs` run recorded 66 attempted requests, all loopback static GETs across 33 unique replay/Pyodide/module paths, with zero unexpected requests, request bodies, WebSockets, or page errors. The vendored build used only the existing hash-pinned local cache; no external request was made.
- Final checks: 434 Python tests, 28 JavaScript tests, generated-docs check, and `git diff --check` passed. HEAD remains `b727254782321e2b2a080e08234ffa395951cce7`; pre-existing scenario, handoff, replay-outage, privacy, documentation, and untracked work remains in place.
- Environment limitation: the workspace reported no active lease, but the host has no Docker CLI, so the managed project shell/reservation could not start. Checks ran directly with the repository's existing `.venv` (Python 3.12.16), installed Node 24.18.1, Playwright, and Chromium. This is synthetic browser simulation only: no hardware, real coordinates/routes/people, external requests, SITL, flight, commit, push, deployment, or owner review.

## Publication and evidence status (2026-11-27)

- The owner explicitly authorized committing and pushing the completed replay-race work, superseding iteration 46's earlier no-commit constraint. Publication is limited to the race fix, its regression/browser harness, the directly supporting Forget control and replay documentation, and [FRONTIER_VS_ESTABLISHED.md](FRONTIER_VS_ESTABLISHED.md).
- The evidence boundary now distinguishes reproduced offline software behavior from hardware, flight safety/autonomy, real routes, outdoor operation, SITL/hardware validation, and privacy outside synthetic fixtures. None of those frontier items is claimed.
- Post-reconciliation validation used an index-only checkout, excluding all unstaged local differences: 443 Python tests and 28 JavaScript tests passed, generated docs were current, and both offline browser checks retained the previously recorded loopback-only outcomes.
- Fresh `origin/main` history was fetched and merged without rebase, force, or reset. The selected revision was committed to `main`, pushed non-force/fast-forward-only, and checked with `git ls-remote origin main` so the remote SHA equals local HEAD. Unrelated local scenario/handoff/privacy differences and generated `_site/` output are intentionally excluded from publication.


## Iteration 47 plan: synthetic survey fixture and replay-input regression restoration (2026-11-27)

- Preserve the existing survey, replay-outage, scenario, handoff, and Forget work and the unchanged synthetic GPX fixture; make no commit, push, install, network, hardware, or flight action.
- Apply only the prepared `.gitignore` exception for the declared synthetic fixture, retaining the broad GPX/trace exclusions. Restore the accidentally removed replay input-error exit-2 behavior and nine regression cases, plus incidental Markdown executable-bit changes only.
- Run the repository virtual-environment Python suite, JavaScript suite, generated-docs check, synthetic survey parser and offline replay checks, and diff checks. Record fresh counts, fixture SHA-256, and synthetic/privacy boundaries; no browser check is required.

## Iteration 47 result: synthetic survey fixture and replay-input restoration (done: 445 Python and 28 JavaScript tests pass)

- The existing fixture remained byte-identical, with SHA-256 `e2c24b83bff41d9d713852874418d272c7e90fcc0307f36ce7dda60701346d22`. `git apply --exclude=examples/bunker-corridor-survey.gpx` applied only the exact-path `.gitignore` exception; `*.gpx` and `*.trace.json` remain broadly excluded.
- Restored the replay loader's `OSError`/`ValueError` diagnostic and exit 2, plus all nine parameterized missing-file, invalid-UTF-8, and malformed-JSON cases across text, `--json`, and `--outages`. Both replay files now match HEAD, so newer outage and Forget work is unchanged. Reverted only the four incidental Markdown executable-bit changes.
- Fresh `.venv/bin/python -m pytest -q` passed **445 tests**; `node --test "tests/js/*.test.mjs"` passed **28 tests**; `PYTHONPATH=src .venv/bin/python -m follow_me.docs_sync --check` passed.
- The survey command parsed **10 fixes with 0 skipped** and offline simulation produced a **9 s, 901.9 m** synthetic track sampled every **0.5 s**, with **9.5 s degraded** and all fixes using the default accuracy guess. The existing replay example still reported one **104-tick** outage from **3.5 through 55.0 s**, recovering at **55.5 s in tracking**.
- These are agent-run synthetic parser/simulation results only. No real route or site, browser, network, hardware, flight, SITL, commit, push, installation, deployment, or owner review was involved.

## Iteration 48 plan: summary receipt for the invented survey (2026-11-28)

- Build an offline JSON receipt from the fixed synthetic corridor fixture through
  the existing parser and simulator. Require the known fixture hash before parsing
  and export only aggregate replay statistics.
- Cover reproducibility and tampered input in pytest. Use the managed project dev
  service for runtime verification when Docker is available.

## Iteration 48 preparation: summary receipt for the invented survey (2026-11-28)

- Prepared a patch with the deterministic aggregate receipt, pin rejection
  case, CRLF portability case, and a note about sampled mode durations.
- The host launcher reported that Docker CLI is unavailable. The pytest
  regression cases await a managed project dev run.

## Iteration 49 plan: versioned trace receipt for the invented survey (2026-11-28)

- Preserve every existing uncommitted survey-replay, scenario, handoff, and replay change. Edit only the survey receipt, its focused tests, and the requested evidence documents; do not stage, commit, push, access the network, or touch hardware or flight behavior.
- Upgrade the fixed-fixture aggregate receipt to `follow-me-synthetic-survey-receipt/2`. Hash the complete in-memory trace with compact sorted-key JSON and `allow_nan=False`; include the existing trace settings, complete aggregate distance/mode summary, and explicit sample count without exporting ticks, routes, coordinates, filenames, paths, readings, or absolute timestamps.
- Independently recompute every receipt field in tests, compare separate CLI processes byte for byte, mutate settings and results to prove digest sensitivity, recursively reject tick/route-shaped fields, and retain CRLF, tamper, and oversize rejection.
- Run focused survey/recording/simulation tests, full Python and JavaScript suites when feasible, generated-docs check, deterministic CLI smoke, and `git diff --check`. Record actual counts, digest, and the sampled 2D point-model diagnostic limitation; do not extend this receipt to private GPX.


## Iteration 49 result: versioned trace receipt for the invented survey (2026-11-28)

- `follow_me.survey_receipt` now emits `follow-me-synthetic-survey-receipt/2`. It retains the sole-fixture LF-normalized SHA-256 pin, 4,096-byte input bound, and rejection of all other inputs. The new `trace_sha256` covers the complete in-memory trace using compact sorted-key JSON with `allow_nan=False`; only the digest and aggregate receipt fields leave the process.
- The receipt includes the complete trace settings (0.5 s sampling, follow geometry/margin, 5 s dead-reckoning and 50 s return-home fallback, and placeholder 10 m/s and 90 degree/s motion limits), explicit 19-sample count, 3.79–5.05 m band, 4.42/252.12/489.8 m minimum/median/maximum distances, 0.0526 in-band share, 0.0 too-close share, 9.5 s degraded, and `return_home_requested=false`. **These distances are sampled 2D point-model diagnostics, not physical clearance or flight safety.** No controller, kinematics, score, or pass/fail rule changed.
- Tests independently reconstruct the fixture trace, canonical digest, and every emitted field; require byte-identical output from separate CLI processes; prove changed settings, summary results, and an internal tick each change the digest; recursively reject tick/route/coordinate/path/timestamp-shaped output; and retain tamper, CRLF, and oversize rejection.
- Fresh checks passed 85 focused survey/recording/simulation tests, the full 453-test Python suite, and all 28 JavaScript tests. Two CLI processes returned identical 1,276-byte stdout with trace SHA-256 `be08325f83cfb019deeb311ed0ea3dbd7684b2dd2d6fd0dcbed61ddd43a73582`. `follow_me.docs_sync --check` and `git diff --check` passed.
- The digest and receipt remain safe only for the fixed invented fixture. Do not expand them to private GPX. No real route/site, network, hardware, flight, SITL, commit, push, deployment, staging, or owner review occurred.

## Iteration 50 result: real CRLF canonicalization for the survey receipt (2026-11-28)

- Inspection found that the prepared receipt and its test helpers used no-op `LF -> LF` replacements. The receipt now performs `CRLF -> LF` before hashing and parsing, and the tests construct actual CRLF bytes with `LF -> CRLF` replacement.
- LF, CRLF, and mixed LF/CRLF inputs produce the same reviewed receipt. A bare CR, including one in an otherwise mixed-ending file, is rejected explicitly rather than silently reinterpreted. The policy is documented in [survey-replay.md](survey-replay.md).
- Fresh checks passed 14 focused survey tests, the full 457-test Python suite, all 28 JavaScript tests, and generated-docs validation. Two independent CLI processes produced byte-identical 1,276-byte stdout. The LF fixture SHA-256 remains `e2c24b83bff41d9d713852874418d272c7e90fcc0307f36ce7dda60701346d22`, trace SHA-256 remains `be08325f83cfb019deeb311ed0ea3dbd7684b2dd2d6fd0dcbed61ddd43a73582`, and receipt stdout SHA-256 remains `6be4cf94785f865b84f008bccf9c9bd20b970fb8af8fdb189c709c87b5a9e272`.
- Existing work was preserved. No staging, commit, push, network, hardware, flight, deployment, or owner review occurred.

## Iteration 51 plan for archived survey receipts (2026-11-28)

Add an offline comparison between an archived receipt and a fresh replay of the
pinned, invented GPX. Exercise success and drift through the CLI and check that
the input receipt stays byte-identical after verification.

The AI agent tested the patch in a scratch copy. Verification accepted the
generated receipt in LF, CRLF and mixed forms. It rejected a bare CR, an edited
sample count, a truncated or extended file, invalid UTF-8 and an absent file.
An unwritten FIFO returned an error immediately. The full Python suite
passed 466 tests, the JavaScript suite passed 28, and generated docs
passed the consistency check. The generated receipt's SHA-256 remains
`6be4cf94785f865b84f008bccf9c9bd20b970fb8af8fdb189c709c87b5a9e272`.

## Iteration 52 plan: aggregate survey evidence manifest (2026-11-28)

Add an opt-in `--evidence-out PATH` to the fixed-fixture survey receipt so a
downstream consumer can carry aggregate provenance without any location data.
Emit `follow-me-synthetic-survey-evidence/1` with the fixture ID, receipt and
trace digests, sample and distance aggregates, mode durations, synthetic flag,
and explicit boundaries that the artifact is not survey control, gate
acceptance, or flight evidence. Keep the default receipt on standard output
byte-identical when the flag is absent. Write only a new regular file, fail
closed if the destination exists, and bound the payload. Cover deterministic
bytes, the receipt digest cross-check, privacy-field absence, flag-absence
identity, and destination refusal in pytest. Document a later wave that may
attach the manifest as synthetic provenance for OCE BW-005 and BW-021 without
resolving any BG gate or claiming survey acceptance.

## Iteration 52 result: aggregate survey evidence manifest (2026-11-28)

- `follow_me.survey_receipt --evidence-out PATH` now writes
  `follow-me-synthetic-survey-evidence/1`. It carries `fixture_id`,
  `receipt_sha256` (SHA-256 of the exact default receipt text, so it equals the
  pinned stdout digest), `trace_sha256`, `sample_count`, `sample_interval_s`,
  `fixes`, `skipped`, `duration_s`, `path_m`, `band_m`, minimum/median/maximum
  distance, in-band and too-close shares, `return_home_requested`,
  `seconds_in_mode`, `degraded_s`, `accuracy_from`, `synthetic: true`, and
  `boundaries` with `not_survey_control`, `not_gate_acceptance`, and
  `not_flight_evidence` all true.
- The manifest contains no ticks, coordinates, route or world data, filenames,
  relative or absolute paths, or absolute timestamps. The destination is opened
  exclusively, must be a new regular file, and the payload is bounded at 16 KiB;
  an existing destination is refused and left unchanged. The receipt printed to
  standard output is byte-identical with or without the flag.
- The agent-run manifest was 856 bytes with SHA-256
  `e75cb33acd935201ad55d92549a81b07e7c70f14111c198fe1cb1ad7e2efe973`.
  The default 1,276-byte receipt digest remains
  `6be4cf94785f865b84f008bccf9c9bd20b970fb8af8fdb189c709c87b5a9e272`.
- Focused survey tests (30), the full Python suite (473), the JavaScript
  suite (28), generated docs, and deterministic CLI checks passed. A later wave
  may let
  `aerial-workload-study` attach the manifest as synthetic provenance for OCE
  BW-005 and BW-021; that would not resolve any BG gate and would not claim
  survey control, acceptance, or flight evidence.
- Existing work was preserved. No staging, commit, push, network, hardware,
  flight, deployment, or owner review occurred.

## 2026-11-29 downstream survey manifest verification

- Plan an offline check of an archived downstream aggregate against a replay of the pinned fixture.
- Added `--check-evidence` to compare every byte of the canonical aggregate
  after line-ending normalization. The agent-run check matched the manifest
  archived by the aerial workload study. Its freshly generated counterpart
  also passed the aerial adapter against the two-package excerpt and full OCE
  result. The 474 Python tests, 28 JavaScript tests and generated-docs check
  passed on the isolated source copy.

### Prepared replay validation port (2026-11-30)

- Restore complete local file-selection validation and detailed trace-structure diagnostics from the earlier portfolio branch, while retaining the newer worker generation and Forget behavior. Rejected selections invalidate older imports. Forget can still stop a worker whose result is stale.
- Simulation traces are checked against the structure the follow view draws: the summary needs an ordered two-number follow band, finite per-mode seconds and a finite follow share, and every tick needs a world with a finite distance, a two-number rider, a drone east/north/heading and, when present, a two-number second-phone position. A malformed simulation import now shows a diagnostic instead of replacing the current replay and crashing the follow view.
- Local playback and synthetic traces only. Run the Python and JavaScript suites and the browser Forget regression in the reserved project service to verify file handling and browser behavior. This work was agent-run.

## 2026-11-30 gap-distribution survey fixtures (clustered vs spread skips)

- Plan: add two additive synthetic gap fixtures that replay to identical
  aggregate gap counts with different skip distributions, keep them out of the
  consumer-pinned fleet registry, and document that aggregate counts alone
  cannot localize or confirm unlocated coverage gaps.
- Added `examples/bunker-corridor-gap-cluster-survey.gpx` (one contiguous
  two-point loss) and `examples/bunker-corridor-gap-spread-survey.gpx` (two
  isolated losses with a two-second sampling step), pinned in a new additive
  `GAP_DISTRIBUTION_FIXTURES` registry in `follow_me.survey_receipt`. Both
  replay to `fixes: 10`, `skipped: 2`, `gap_count_over_threshold: 1` and
  `max_inter_fix_gap_s: 3.0`, carry `has_unlocated_skips: true`, and are never
  confirmed. The `FIXTURES` fleet registry, the fleet document, and the three
  existing fixture receipts, manifests, and coverage summaries stay
  byte-identical; the downstream `humanoid-robotics` fleet audit accepted the
  regenerated fleet document with no blockers.
- The 9 new focused tests brought the full Python suite to 503 passed; the
  JavaScript suite passed 35. This work was agent-run.

## 2026-12-01 farm screenhouse yard gap fixture and replay-port verification

- Plan: verify the prepared replay-validation port in the browser, add one
  additive agriculture-yard coverage-gap fixture without disturbing the
  consumer-pinned fleet registry, and keep the pinned receipt and manifest
  byte-identical.
- Verified the port end to end: the 7 focused and 35 full JavaScript tests, the
  full Python suite, and the offline Chromium Forget regression passed,
  including a malformed simulation trace (`band_m` `[5, 3]`) rejected with the
  follow-band diagnostic before it could replace the current replay. `_site`
  was rebuilt with vendored assets from the local cache; no network install,
  hardware, flight, or owner review was involved.
- Added `examples/farm-screenhouse-yard-gap-survey.gpx` (one contiguous
  two-point telemetry loss on a screenhouse yard loop) pinned in the additive
  `GAP_DISTRIBUTION_FIXTURES` registry with domain target `agriculture-yard`.
  It replays to `fixes: 11`, `skipped: 2`, `max_inter_fix_gap_s: 3.0` and
  `gap_count_over_threshold: 1`, carries `has_unlocated_skips: true`, stays
  unconfirmed, and exposes no per-skip location information.
- The `FIXTURES` fleet registry still holds exactly three entries; the fleet
  document, the pinned 1,276-byte default receipt, the 856-byte evidence
  manifest, and the three existing fixture digests are unchanged. The 8 new
  focused tests brought the full Python suite to 511 passed; the JavaScript
  suite passed 35. This work was agent-run.

## 2026-12-01 fabrication-001 readiness checker, pinned slicer/Blender tooling, and parts page upgrades

- Plan: implement the approved `fabrication-001` wave (Steps 1–3) on local branch
  `agy/fabrication-001` (nothing pushed): pin PrusaSlicer and Blender tooling
  (`fabrication/tools.lock.json`, `tools/install_fab_tools.sh`, opt-in
  `WITH_FAB_TOOLS` in `.agent-containers/image/Dockerfile`, CI workflow updates),
  add a pure-stdlib `follow_me.fabrication` R0–R5 readiness checker with generic
  assumed printer profile, blank measurement template, non-automatic hole-gauge
  suggestions, and catalog discrepancy flags, upgrade `site/parts.html` with
  readiness badges, assumed printer-bed outline, live overhang shading, and a
  local-only "Record a print" form, and add build-time headless Blender turntable
  PNGs and GLB exports.
- Toolchain pinning: installed and verified Ubuntu 24.04 apt packages
  `prusa-slicer=2.7.2+dfsg-1build2`, `blender=4.0.2+dfsg-1ubuntu8`, and
  `python3-numpy=1:1.26.4+ds-6ubuntu1` (needed by Blender's `io_scene_gltf2`
  under `--no-install-recommends`), locked in `fabrication/tools.lock.json` and
  `tools/install_fab_tools.sh`, and wired into `.github/workflows/site.yml`.
- Readiness checker (`src/follow_me/fabrication.py`, stdlib only): generated and
  byte-pinned `fabrication/readiness.json` (`17,884` bytes, SHA-256
  `a2236f6a29098979b5ff26821ad4c0e4786116e09ecec57a19e41122d44460de`). All four
  parts reach `R2` (`Slicer estimate`) under the labelled assumed generic profile
  (`220 × 220 × 250 mm`, `0.4 mm` nozzle, PLA/PETG); `R3`/`R4` require owner
  measurement files in `fabrication/measurements/` (currently empty because
  nothing has been printed) and `R5` is strictly manual owner release only.
  Real findings flagged: `thrust_stand` (`36.16 g PETG`, `176.1 min` vs kept
  `80 g PLA` catalog estimate, `60.07 mm²` counterbore overhangs) and
  `tag_enclosure` (`13.33 g PLA`, `79.9 min` vs kept `25 g PLA` catalog estimate,
  `17.1 mm²` USB bridge overhang, `1.2 mm` lid-lip perimeter advisory).
- Browser UI and headless Blender previews: added `site/assets/parts-readiness.js`,
  live `analyzeMesh` overhang/bed-fit checks in `site/assets/stl.js`, 3D printer
  bed outline and red overhang vertex shading in `site/assets/parts.js`,
  accessible post-interaction validation on the local-only Record a Print form,
  and `tools/render_blender_previews.py` (`--render-previews` in
  `follow_me.website`, build-time only, not committed).
- Verification: `cad/parts.json`, `bom/catalog.json`, `settlement-001`, and
  `settlement-002` byte pins remain untouched. Full Python suite `545 passed`,
  JavaScript suite `37 passed`, `docs_sync --check` clean, `.agent-containers`
  `18 passed`, and offline headless Chromium regressions
  (`tests/browser/parts-readiness.cjs` and `tests/browser/replay-forget.cjs`)
  passed with zero errors or external requests. This work was agent-run; no part
  has been printed, tested, or reviewed by the owner.

## 2026-12-01 to 2026-12-02 settlement-003 through settlement-007 synthetic operations & R3 dry-run waves (recorded backfill)

- `settlement-003` (`b95d4b0`, 2026-12-01): vendored `settlement_operations.py` and added `settlement_ops.py` emitting and verifying synthetic 9-site `operations-contribution/1` (`drone-ops` weekly `R0` capabilities/tasks). See [settlement-003.md](settlement-003.md).
- `settlement-004` (`58e6c1b`, 2026-12-01): vendored `settlement_004_contract.py` and added `settlement_004.py` emitting `spares-fab-coupling.json` and `operations-contribution/2` linking unprinted spares fabrication (`WO-DRN-001`) and rural-Florida midday solar charging. See [settlement-004.md](settlement-004.md).
- `settlement-005` (`5bf9cc7`, 2026-12-02): vendored `settlement_005_contract.py` and added `settlement_005.py` emitting `spares-fab-coupling-v2.json`, blank non-authorizing R3 calibration intake worksheets (`r3-calibration-worksheets.json`), and `operations-contribution/3`. See [settlement-005.md](settlement-005.md).
- `settlement-006` (`46012f3`, 2026-12-02): added `r3_tolerance_analyzer.py`, vendored `settlement_006_contract.py`, and added `settlement_006.py` emitting R3 benchtop pass-fail tolerance envelopes, offline candidate measurement validation (blocking PII and `R5` claims), solid-STL mass/DFM proofs, and Florida Day-2 convective storm charging/scouting coupling (`operations-contribution/4`). See [settlement-006.md](settlement-006.md).
- `settlement-007` (`394f43e`, 2026-12-02): added `r3_spc_batch_harness.py`, vendored `settlement_007_contract.py`, and added `settlement_007.py` emitting `r3-spc-batch-and-lip-trade.json` (`48` seeded SPC batches / `720` samples across `N in {5, 10, 30}`, `180/180` adversarial fail-closed rejections, and 15-row `tag_enclosure` lip-thickness × extrusion-width trade table) and `operations-contribution/5`. All four OpenSCAD parts remained `status: "unprinted"`, `r5_released=false`, `physical_flight_ready=false`, and `BG-001..015` remained `UNRESOLVED` (agent-run; no owner review recorded; baseline verified `581` pytest, `37` node tests). See [settlement-007.md](settlement-007.md).

## 2026-12-08 Wave A plan (`agy/autonomy-prep-001`): fusion/replay hardening, Iteration 15 range-only consistency, opt-in Kalman follow & pre-SITL safety supervisor, and R3 SPC site panel + docs sync

- Scope: isolated single-repo wave on local branch `agy/autonomy-prep-001` off `agy/settlement-007` (`394f43e`), leaving `main`, `agy/settlement-007`, and all pinned files/hashes (`docs/survey-replay.md`, `src/follow_me/fleet_survey.py`, `examples/bunker-corridor-gap-survey.gpx`, `examples/farm-screenhouse-yard-survey.gpx`, `examples/settlement-007/r3-spc-batch-and-lip-trade.json`, `cad/parts.json`, `fabrication/readiness.json`, and all 6 survey fixture `trace_sha256` hashes) byte-identical. No commit, tag, push, network deploy, or hardware/flight action.
- **Component A0 (Core Fusion & Replay Hardening):**
  - Validate finite coordinates and finite positive variance in `fusion.Estimate.__post_init__`, plus finite non-negative `reliability` and `age_s` in `fusion.Reading.__post_init__`.
  - Align `replay.main` default text and `--json` branches with `--outages` (catching `(KeyError, OverflowError, TypeError, ValueError)` and exiting with code `2` and a clean stderr message instead of tracebacks), validate finite tick times, and serialize `--json` with `allow_nan=False`.
  - Add regression tests in `tests/test_fusion.py` and `tests/test_replay.py`.
- **Component A1 (Iteration 15 — Range-Only Consistency Source):**
  - Add pure-stdlib `src/follow_me/range_only.py` (`RangeReading`, log-distance path-loss `rssi_to_range`, short-range `tof_range`, `RangeCheckResult`, `check_range_consistency`) reusing existing `BASE_RELIABILITY` keys (`"companion_ble"`, `"tof"`) without adding new keys to `BASE_RELIABILITY`.
  - Integrate opt-in `range_readings` into `Council.tick` (inflating fused uncertainty rather than pulling 2D bearing when range-inconsistent), emit `"range_check"` in `replay.trace_tick` only when present, add `"range_only"` to `website.PY_MODULES`, and add opt-in closed-loop range-sensor simulation support in `sim.py`.
  - Add `tests/test_range_only.py` covering path-loss monotonicity, variance propagation, ToF max-range cutoff, divergence inflation, attention weighting, closed-loop overconfident-GNSS holdback, and default-trace byte-identity.
- **Component A2 (Opt-In Kalman Filtered Tracking & Pre-SITL Safety Supervisor):**
  - Add read-only `RiderTracker.predicted_estimate(now, pose) -> Estimate | None` in `src/follow_me/motion.py` without changing `step()`.
  - Add opt-in `follow_filtered: bool = False` and `close_approach_camera_gate_m: float | None = None` on `Council.__init__`, preserving all default behaviors and `trace_settings()` keys.
  - Add opt-in synthetic bystander/false-positive injection to `sim.Camera` (default disabled, preserving existing RNG streams and explicitly documenting bystander privacy boundaries per `AGENTS.md`).
  - Add pure-stdlib standalone pre-SITL `src/follow_me/safety_supervisor.py` (`AutopilotAdapter` `Protocol`, `SafetyEnvelope`, `SafeCommand`, `SafetySupervisor` with geofence radius/polygon, altitude floor/ceiling, and latching manual-kill override, plus isolated 3D climb + constant/gust wind kinematic verification harness). Clearly label everything synthetic / pre-SITL and not flight-ready.
  - Add `tests/test_safety_supervisor.py` and extend `tests/test_motion.py`.
- **Component A3 (Website R3 SPC / Lip-Trade Panel & Docs Sync):**
  - Export compact read-only `data/spc_summary.json` from `examples/settlement-007/r3-spc-batch-and-lip-trade.json` in `follow_me.website` and render a read-only "Synthetic R3 SPC & Lip Trade (Unprinted Dry-Run)" section on `site/parts.html` while keeping the 4 interactive part tabs (`tabs.length == 4`) intact.
  - Sync `docs/project-context.md` (Section 4 module table and Section 12 doc map), `docs/progress.md`, `docs/history.md`, and `docs/FRONTIER_VS_ESTABLISHED.md`. Never edit `docs/survey-replay.md`.
- **Verification:** run `.venv/bin/python -B -m pytest -p no:cacheprovider -q`, `node --test "tests/js/*.test.mjs"`, `docs_sync --check`, `settlement_007 check`, offline website build `--vendor --render-parts --render-previews`, headless Chromium regressions (`parts-readiness.cjs`, `replay-forget.cjs`), and pin SHA-256 verification.

## 2026-12-08 Wave A result (`agy/autonomy-prep-001`, agent-run)

- **Component A0 (Fusion & Replay Hardening):**
  - `fusion.Estimate.__post_init__` now enforces finite coordinates and finite positive variance (preventing `ZeroDivisionError` on `variance=0` and `math.sqrt` crashes on negative variance), `fusion.Reading.__post_init__` enforces finite non-negative `reliability` and `age_s`, `fuse_report` rejects invalid `gate` values, and `_inside_gate`/`_combine`/`_age` guard extreme finite magnitudes against intermediate overflow without altering normal-range arithmetic.
  - `replay.main` now handles `(KeyError, OverflowError, TypeError, ValueError)` cleanly across text, `--json`, and `--outages` modes (exit code `2`, clean stderr message, no traceback), rejects raw non-finite JSON constants and overflowing float literals (`parse_float`), aligns `trace()` root validation with `replay()`/`outage_report()`, and passes `allow_nan=False` to `json.dumps` in `--json` mode. Valid logs stay byte-identical.
- **Component A1 (Iteration 15 — Range-Only Consistency Source):**
  - Added pure-stdlib `src/follow_me/range_only.py` (`RangeReading`, `rssi_to_range`, `tof_range`, `RangeCheckResult`, `check_range_consistency`) reusing existing `BASE_RELIABILITY` keys (`"companion_ble": 0.5`, `"tof": 0.8`) unchanged, with normalized consensus weights and overflow-safe variance scaling capped at `MAX_VARIANCE_SCALE`.
  - Wired opt-in `range_readings` into `Council.tick` (inflating fused variance with finite overflow cap to widen the safety margin and allow `Mode.DEGRADED` without pulling 2D bearing), conditional `"range_check"` trace emission in `replay.trace_tick`, opt-in `RangeSensor` and `gnss_bias_en` in `sim.py`, and `"range_only"` in `website.PY_MODULES`.
  - Closed-loop simulation finding: on an overconfident `+8 m` biased standing GNSS fix (`accuracy=1.0 m`), unchecked following closed to `0.07 m` (`0.25 m` late median), whereas BLE+ToF range consistency held back (`2.72 m` min, `4.12 m` late median, oscillating near the stateless 4 m ToF cutoff); on a `+15 m` bias, BLE-only held back `> 3.5 m`.
- **Component A2 (Opt-In Kalman Filtered Tracking & Pre-SITL Safety Supervisor):**
  - Added read-only `RiderTracker.predicted_estimate(now, pose)` in `src/follow_me/motion.py` without changing `step()`.
  - Added opt-in `follow_filtered: bool = False` and `close_approach_camera_gate_m: float | None = None` on `Council.__init__` (defaults preserve all existing behavior and `trace_settings()` keys). Verified `follow_filtered=True` reduces path jitter on noisy standing GNSS, recovers cleanly on sudden stops and U-turns, and cannot bypass `close_approach_camera_gate_m` when raw `fused.range` is inside the gate (`min(control_est.range, fused.range)`).
  - Added opt-in synthetic bystander/false-positive camera injection (`false_positive_rate=0.0` default) to `sim.Camera` with explicit bystander privacy boundaries per `AGENTS.md`; verified fusion outlier rejection against agreeing companion fixes.
  - Added standalone pure-stdlib `src/follow_me/safety_supervisor.py` (`SYNTHETIC_PRE_SITL=True`, `FLIGHT_READY=False`, `AutopilotAdapter` `Protocol`, `SafetyEnvelope` enforcing simple non-self-intersecting polygons, `SafeCommand`, `SafetySupervisor` with exact concave-safe `segment_in_polygon`, optional step-aware proportional clamping on radius/polygon/altitude bounds, and latching manual-kill override requiring explicit disarm confirmation, plus isolated 3D climb + constant/gust wind kinematic verification harness).
- **Component A3 (Website R3 SPC Panel & Docs Sync):**
  - `follow_me.website` now exports compact read-only `data/spc_summary.json` summarizing `examples/settlement-007/r3-spc-batch-and-lip-trade.json` (`48` seeded batches / `720` samples, `180/180` adversarial rejections, 15-row `tag_enclosure` lip trade) with all unprinted/fail-closed flags preserved.
  - `site/parts.html`, `site/assets/parts.js`, and `site/assets/style.css` render a read-only "Synthetic R3 SPC & Lip Trade (Unprinted Dry-Run)" section using responsive sticky-header tables (including pinned top-left corner headers for mobile horizontal scroll) without altering the 4 interactive part tabs (`tabs.length == 4`). Extended `tests/browser/parts-readiness.cjs` to check the new panel, 390 px mobile sticky-header alignment and zero-overflow, and dark-theme rendering.
  - Synced `docs/project-context.md` (all 40 `src/follow_me/` modules covered in Section 4), `docs/progress.md`, `docs/history.md`, and `docs/FRONTIER_VS_ESTABLISHED.md`. `docs/survey-replay.md` was left untouched.
- **Verification (agent-run, offline):**
  - `.venv/bin/python -B -m pytest -p no:cacheprovider -q`: **713 passed** (up from 581 baseline).
  - `node --test "tests/js/*.test.mjs"`: **37 passed, 0 failed**.
  - `PYTHONPATH=src .venv/bin/python -B -m follow_me.docs_sync --check`: passed.
  - `PYTHONPATH=src .venv/bin/python -B -m follow_me.settlement_007 check`: passed (`r3-spc-batch-and-lip-trade.json` SHA-256 unchanged `7e3c5911...`).
  - `PYTHONPATH=src .venv/bin/python -B -m follow_me.website --vendor --render-parts --render-previews`: built `99` files into `_site` offline from cached vendor archives with all 4 STLs, GLBs, and Blender previews.
  - Offline headless Chromium (`parts-readiness.cjs` in light & dark themes at 1280 px & 390 px + `replay-forget.cjs` with real vendored Pyodide loading `range_only.py`): both passed with zero page/console errors, zero unexpected requests, aligned sticky headers, and zero horizontal overflow.
  - All pinned file SHA-256 digests (`docs/survey-replay.md`, `src/follow_me/fleet_survey.py`, `examples/bunker-corridor-gap-survey.gpx`, `examples/farm-screenhouse-yard-survey.gpx`, `examples/settlement-007/r3-spc-batch-and-lip-trade.json`, `cad/parts.json`, `fabrication/readiness.json`, and all 6 survey fixture `trace_sha256` hashes) remain byte-identical.
  - Strictly synthetic offline software work only: nothing has flown, no hardware/part has been printed or tested, no PX4/ArduPilot SITL or field test has run, `origin/main` remains untouched (no live Pages deployment), and no owner review is recorded.

## 2026-12-09 sitl-bridge-001 plan (`agy/sitl-bridge-001`): offline MAVLink v2 bridge skeleton implementing the pre-SITL `AutopilotAdapter`

- Scope: isolated single-repo wave on local branch `agy/sitl-bridge-001` from `main` (`bedc197`), leaving `main` and all pinned files/hashes byte-identical. No SITL run, hardware, network beyond loopback UDP in tests, commit, tag, or push until verification passes.
- Add pure-stdlib `src/follow_me/sitl_bridge.py` marked SYNTHETIC / PRE-SITL ONLY — NEVER FLIGHT-READY: CRC-16/MCRF4XX, strict MAVLink 2 encode/decode for HEARTBEAT (0), LOCAL_POSITION_NED (32), RC_CHANNELS (65), SET_POSITION_TARGET_LOCAL_NED (84), and ALTITUDE (141), a loopback-only UDP transport, and a `MavlinkAdapter` implementing the `AutopilotAdapter` contract.
- Safety behavior: fail-closed staleness on separate heartbeat/position/altitude timestamps, latching RC kill-channel override (including the 0xFFFF invalid value), normalized body-frame velocity + yaw-rate mapping with `type_mask=0x05C7`, and no MAVLink signing support.
- Add `tests/test_sitl_bridge.py` (CRC reference agreement, golden bytes, truncation, strict decode rejections, adapter state/kill/staleness, supervisor integration, loopback UDP) and `docs/sitl-bridge.md`, and sync `docs/project-context.md`, `docs/architecture.md`, `docs/progress.md`, `docs/history.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/references.md`, `README.md`, and `docs/decisions.md` (D27).
- **Verification:** full pytest, JS tests, `docs_sync --check`, `settlement_007 check`, `compileall`, and pinned-file `git diff --stat`, then one commit and the `checkpoint/sitl-bridge-001-2026-12-09` portfolio checkpoint.

## 2026-12-09 sitl-bridge-001 result (`agy/sitl-bridge-001`, agent-run)

- **Module:** added `src/follow_me/sitl_bridge.py` (pure stdlib, no pymavlink/MAVSDK) with `SYNTHETIC_PRE_SITL=True` / `FLIGHT_READY=False`, CRC-16/MCRF4XX, strict MAVLink 2 encode/decode for HEARTBEAT (0), LOCAL_POSITION_NED (32), RC_CHANNELS (65), SET_POSITION_TARGET_LOCAL_NED (84) and ALTITUDE (141), exact-length/frame/CRC/flag rejection, trailing-zero truncation to a minimum of one byte, loopback-only non-blocking UDP, and a fail-closed `MavlinkAdapter` implementing `AutopilotAdapter`. `send()` maps normalized body-frame yaw/forward/climb to `vx`/`vz`/`yaw_rate` with `type_mask=0x05C7` and frame 8; RC kill latches above 1500 us and on `0xFFFF`; heartbeat, position and altitude freshness are tracked separately and stale or missing state reports a kill.
- **Tests:** added `tests/test_sitl_bridge.py` covering the five-message CRC_EXTRA table against an independently written bitwise CRC, a byte-exact hand-built golden SET_POSITION_TARGET_LOCAL_NED frame, the hand-built `0x0DC7` HEARTBEAT vector (not an external reference), heartbeat round-trip, all-zero truncation and zero-padding, bad magic/short/long/bad-CRC/unknown-ID/padding-overrun/incompatible-flag rejection, pose/heading/altitude updates, RC kill including `0xFFFF` and short `chancount`, latching, stale fail-closed `fresh()`/`manual_kill_active()`, counted garbage frames, send clamping (with explicit 255→0 sequence-wrap acceptance and a non-finite-`ALTITUDE` keep-previous/freshness test added in fix2), `SafetySupervisor.step_adapter` kill integration and reset rules, constructor validation, and a loopback UDP round trip.
- **Docs:** added `docs/sitl-bridge.md` and synced `docs/project-context.md`, `docs/architecture.md`, `docs/progress.md`, `docs/history.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/references.md`, `README.md`, and D27 in `docs/decisions.md`.
- **Verification (offline, agent-run):**
  - `.venv/bin/python -B -m pytest -p no:cacheprovider -q`: **742 passed** (713 baseline plus 29 new bridge tests).
  - `node --test "tests/js/*.test.mjs"`: **37 passed, 0 failed**.
  - `PYTHONPATH=src .venv/bin/python -B -m follow_me.docs_sync --check`: passed.
  - `PYTHONPATH=src .venv/bin/python -B -m follow_me.settlement_007 check`: passed (existing `r3-spc-batch-and-lip-trade.json` SHA-256 `7e3c5911...` unchanged).
  - `.venv/bin/python -m compileall -q src/follow_me/sitl_bridge.py`: passed.
  - All pinned files (`docs/survey-replay.md`, `src/follow_me/fleet_survey.py`, the two pinned survey GPX files, `examples/settlement-007/r3-spc-batch-and-lip-trade.json`, `cad/parts.json`, `fabrication/readiness.json`) show no diff against `main`.
- **Not claimed:** no PX4/ArduPilot SITL process ran, no mode/offboard handshake, arming, packet-loss or simulator kill test happened, no MAVLink signing exists, no hardware was attached, nothing flew, and no owner review is recorded. The byte layer is ready; the actual SITL gate remains open.

## 2026-12-09 sitl-bridge-001 fix1 (`agy/sitl-bridge-001`): NED axis mapping and link hardening

- **Correctness:** fixed the swapped `LOCAL_POSITION_NED` axis mapping in `_apply` — `x` is north and `y` is east, so `Pose` gets `east=y, north=x`, and heading is now course over ground `atan2(vy, vx)` clockwise from north above 0.3 m/s. Added a north-only heading test and a `SafetySupervisor.step_adapter` integration test proving an in-corridor northbound command at 10 m north is not clamped.
- **Altitude:** documented and tested the existing relative-then-local-then-keep-previous fallback, including a truncated 1-byte `ALTITUDE` frame (padded zeros; finite relative 0.0 replaces an old offset) and the NaN-relative local fallback.
- **Link handling:** added optional `accept_system_id`/`accept_component_id` filtering, per-`(sysid, compid)` sequence tracking that drops duplicates and older frames with `frames_dropped_stale`, `send_heartbeat()` plus a rate-limited automatic heartbeat (`heartbeat_interval_s`, default 1 s, `0` disables), and rejection of zero-length payloads in `decode_frame`.
- **Docs:** corrected `docs/sitl-bridge.md` to state the NED axes, heading convention, receive conventions, and the unsupported-message `decode_error_count` inflation limitation; updated this log and `FRONTIER_VS_ESTABLISHED.md` to call the vectors hand-built golden data reproduced by a separate bitwise CRC.
- **Not claimed:** still no PX4/ArduPilot SITL process, mode/offboard handshake, arming, hardware, or flight; no MAVLink signing; no owner review.

## 2026-12-09 sitl-bridge-001 fix2 (`agy/sitl-bridge-001`): bridge test and counter gaps

- **Tests:** added explicit coverage for sequence wrap 255→0 (sent through a fake transport and fed back to `poll`, both accepted with `frames_dropped_stale == 0`), the `ALTITUDE` keep-previous branch (both altitude fields NaN after a valid 6.5 m frame; the value is kept and `_last_altitude_s` is not refreshed), and `heartbeat_interval_s=None` sending no automatic heartbeat.
- **Counters and validation:** added `frames_filtered`, incremented once per decoded known frame dropped by `accept_system_id`/`accept_component_id`, documented in the adapter docstring and `docs/sitl-bridge.md`, and asserted in the filtering test (which now also includes a component-only mismatch). Unsupported or unknown message IDs are decode errors and count in `decode_error_count`, not `frames_filtered`. `poll(max_datagrams=N)` now validates `N` in 1..4096 with `ValueError`; `poll(max_datagrams=0)` is documented as invalid and covered by a test.
- **Docs:** `docs/sitl-bridge.md` now says `None` or `0` disables the automatic heartbeat and that a non-finite `ALTITUDE` pair does not refresh altitude freshness; this log's earlier "now-tested seq wrapping" wording now names the actual wrap and keep-previous tests, and `docs/history.md` records fix2.
- **Verification (offline, agent-run):** full pytest, JS tests, `docs_sync --check`, `settlement_007 check`, and `compileall` passed; all pinned files showed no diff. One commit on `agy/sitl-bridge-001` plus checkpoint tag `checkpoint/sitl-bridge-001-fix2-2026-12-09`; `origin/main` untouched.
- **Not claimed:** still no PX4/ArduPilot SITL process, mode/offboard handshake, arming, packet-loss measurement, hardware, or flight; no MAVLink signing; no owner review.

## 2026-12-09 sitl-bridge-001 fix3 (`agy/sitl-bridge-001`): poll batch and counter semantics accuracy

- **Docs:** `docs/sitl-bridge.md` now states that `poll(max_datagrams=N)` processes at most `N` datagrams already drained from the transport and discards any extras in that batch (they are not carried to the next poll), and that `frames_filtered` counts only decoded known frames dropped by the optional sysid/compid filter while unsupported or unknown message IDs count in `decode_error_count`. The fix2 counter wording above was corrected to match.
- **Test:** added a fake-transport test that queues two valid position frames, proves `poll(max_datagrams=1)` decodes the first and discards the second (pose stays at the first frame, second poll returns 0), then proves an unknown message ID increments `decode_error_count` without touching `frames_filtered` or `frames_decoded`.
- **Verification (offline, agent-run):** full pytest, JS tests, `docs_sync --check`, `settlement_007 check`, and `compileall` passed; all pinned files showed no diff. One commit on `agy/sitl-bridge-001` plus checkpoint tag `checkpoint/sitl-bridge-001-fix3-2026-12-09`; `origin/main` untouched.
- **Not claimed:** still no PX4/ArduPilot SITL process, mode/offboard handshake, arming, packet-loss measurement, hardware, or flight; no MAVLink signing; no owner review.

## 2026-12-10 sitl-bridge-001 fleet-review fixes plan (`agy/sitl-bridge-001`)

- Scope: fix the independent fleet review of the pre-SITL bridge on the existing local branch, adding regression tests that fail on the old behavior. No push, tag, `main` update, SITL run, or hardware.

## 2026-12-10 sitl-bridge-001 fleet-review fixes result (`agy/sitl-bridge-001`)

- **Sequence (H1):** per-`(sysid, compid)` handling now accepts modular deltas 0..128, counts duplicates in `frames_duplicate`, drops only true older frames (`frames_dropped_stale`), and re-synchronises after two consecutive out-of-window frames so a sender restart is tolerated from its second frame. Constant/repeated `seq` stays live. The sender contract is documented in the module and `docs/sitl-bridge.md`. The old duplicate test expectation was genuinely wrong under the new contract and was updated with the reason.
- **Lifecycle (H2):** added `poll()`, `close()` (idempotent, never raises) and `kill_reason()` to the `AutopilotAdapter` contract, added `MavlinkAdapter.close()`, made `step_adapter` drain telemetry before reading state (guarding fakes without `poll`), and rewrote the Quickstart so it binds a sender socket and runs verbatim end-to-end; a test executes that exact pattern.
- **Kill cause (H3):** split `manual_kill_active()`'s fail-closed result from its cause. `manual_kill_latched()`, `telemetry_fresh()` and `kill_reason()` (`rc`, `rc_invalid`, `stale`, `None`) are explicit; the supervisor reports `manual_kill_latched` versus `telemetry_stale`, upgrades a stale latch to an RC cause, keeps the latch, and clears both on explicit disarm reset.
- **Command scaling (H4):** `step_adapter` now predicts with the adapter's `hover_speed_mps`/`climb_speed_mps`/`yaw_rate_dps` and a real elapsed step from the adapter clock or explicit `dt`, so geofence/altitude clipping uses the transmitted m/s scale. Fakes without limits keep the old path.
- **Observability and source trust (H5, medium):** added `transport_error_count`/`last_transport_error`, `last_decode_error`, `link_state`, `frames_source_rejected`, and `UdpTransport.source_rejected`/`last_error`; explicit UDP peers reject and count spoofed senders; transport `OSError`s are counted without escaping `poll()`/`send()`.
- **Tests (medium):** pinned the `0xFFFF` sentinel as `rc_invalid`, the 0.3 m/s heading gate both ways, altitude-relative fallback, stale position/altitude freshness edges, and the Quickstart/lifecycle/limit regressions.
- **Docs:** rewrote the sequence contract, lifecycle, kill semantics, transport/source behavior, counters, and Quickstart in `docs/sitl-bridge.md`; removed the contradiction that the Quickstart could raise `no peer yet`; synced this log, `docs/history.md`, and `docs/project-context.md`. The then-current "not SITL/not flight-ready" claims stood at that point.
- **Verification:** full pytest, JS tests, `docs_sync --check`, `settlement_007 check`, and `git diff --check` all pass.

## 2026-12-11 sitl-bridge-001 live SITL gate plan (`agy/sitl-bridge-001`)

- Scope: implement and execute an opt-in live ArduPilot SITL gate for the bridge on the existing local branch. No commit, push, tag, or `origin/main` change.
- Add `AltitudeRefreshTransport` to `sitl_bridge.py` (pure stdlib). ArduPilot sends no `ALTITUDE` (141); on poll it appends a synthetic `ALTITUDE` every at most 100 ms from the first `LOCAL_POSITION_NED`, with component 190 and its own sequence. It counts synthetic altitudes, known-frame decode failures, unknown frames, and outbound decode failures, and delegates transport state and close.
- Add `tools/sitl_bridge_live_harness.py` (the only tool/runtime Python module that requires pymavlink; the regression test imports it only optionally): source/hash pins fatal by default and `pymavlink` always exact, fresh `/tmp` workdir, explicit reserved loopback ports, SITL launch with stdout/stderr logs, GCS heartbeat/EKF/GUIDED/arm/takeoff, the real council -> supervisor -> adapter pipeline, temporary radius and altitude clamps, RC kill and release, adapter-B staleness via `SIGSTOP`/`SIGCONT`, recovery, injected old/duplicate/spoofed frames, clean close, and one JSON pass/fail report.
- Add `tests/test_sitl_bridge_live.py` (skipped unless `FOLLOW_ME_SITL=1` and POSIX; wrapper runs the harness under `/tmp/sitl-venv/bin/python` with `PYTHONPATH=<repo>/src`, a 480 s timeout, and its own process group; dumps the report and both SITL logs on failure; one external-SIGTERM cleanup test) and `tools/setup_sitl_live.sh` (pinned one-time setup/check under `/tmp`, `--allow-other`, `--check` nonzero on mismatch in the default mode and warnings under `--allow-other`).
- Add the five variable names only to `.env.example`.
- Run focused dry checks, then the real harness. Fix harness bugs rather than weakening assertions. Rerun once for reproducibility, then document only measured results in `docs/sitl-bridge.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, this log, and the other context docs. Keep the human flight review and hardware/council-in-real-flight work in frontier.

## 2026-12-11 sitl-bridge-001 live SITL gate result (`agy/sitl-bridge-001`, agent-run)

- **Implemented:** `AltitudeRefreshTransport` in `sitl_bridge.py` (synthetic `ALTITUDE` at most every 100 ms from `LOCAL_POSITION_NED`, clamped at 0 with a host-monotonic timestamp, dedicated component 190 and sequence under a shared lock, counters for synthetic altitudes, known-frame decode failures, unsupported frames and malformed outbound frames, delegated state/close), `tools/sitl_bridge_live_harness.py` (the only tool/runtime Python module that requires pymavlink, and the regression test imports it only optionally; fatal pins by default, fresh `/tmp` work directory, reserved port block, SITL stdout/stderr logs, TERM/INT cleanup, GCS/EKF/GUIDED/arm/takeoff, real council -> supervisor -> adapter ticks, temporary radius/altitude clamps, raw-RC kill and release, adapter-B `SIGSTOP`/`SIGCONT` staleness and recovery, injected old/duplicate/spoofed frames, clean close, one JSON report), `tests/test_sitl_bridge_live.py` (opt-in skip, 480 s wrapper under `/tmp/sitl-venv/bin/python`, `PYTHONPATH=<repo>/src`, own process group, report plus both SITL logs on failure, external-SIGTERM cleanup and early-SIGTERM report tests), and `tools/setup_sitl_live.sh` (pinned setup/check under `/tmp`, uv-based, `--allow-other`, `--check` nonzero on mismatch in the default mode and warnings under `--allow-other`). `.env.example` gained the names only.
- **Measured pass:** two consecutive live harness runs passed **88 checks** each (the two wrapper tests, gate plus external `SIGTERM`, also passed) on pinned ArduPilot Copter `Copter-4.6.3` (`92b0cd788ec29406f26c6f9c31d5ceedbd1cc538`, binary SHA-256 `373f7ab8f3b5e843aebbe6a925b7a1c74e76785d20ab293c32df2023d45d778f`), `pymavlink` 2.4.50, Python 3.12.16, Linux 5.15 WSL2. Reports: `/tmp/follow-me-sitl-final1/report.json` and `/tmp/follow-me-sitl-final2/report.json`; 67.6 s and 66.6 s of report wall time.
- **Measured metrics (first run):** 255 synthetic altitudes (245 on the reproduction); zero known-frame and zero outbound decode failures; EKF ready about 41 s; measured hover 4.996 m over a 0.052 m range (0.058 m); 1.935 m along track (1.936 m) with mask `0x05C7`, `vx` 0.5205 m/s, `vy` 0 and `yaw_rate` 0; radius clamp forward 0.5 and altitude clamp climb 0; kill velocity 0.489–0.490 m/s; first zero 0.1012/0.1019 s after the kill request; 0.290 m drift in 1 s on both; first stale zero at 2.0032/2.0038 s; fresh 1.0018/1.0022 s after `SIGCONT`; 1.912 m and 1.909 m recovery motion in 2 s; 1,040 adapter-A + 148 adapter-B frames (1,033 / 123); one rejected spoof and one each of an injected older/duplicate frame; zero transport errors; clean `SIGTERM`, no spawned arducopter process left. Adapter decode errors (1,601 / 108; 1,594 / 90) are nonzero because unsupported message IDs and short non-frame startup fragments count there.
- **Harness bug fixes during bring-up (assertions unchanged otherwise):** connect the GCS before waiting for position telemetry; retry the TCP connect; use the adapter component id 190 because ArduPilot drops packets whose sysid+compid equal its own 1/1; count short non-frame fragments as unsupported rather than known-frame failures; distinguish staleness zeros from healthy zeros; make the wrapper's closed poll empty; wait for the adapter's own RC frame to latch; tune only SITL braking (`WPNAV_ACCEL 3000`, `PSC_JERK_XY 500`, `PSC_VELXY_P 12`) and halve the transmitted setpoint scale after takeoff to 1 m/s for the drift budget.
- **Ordinary gates (live skipped):** `.venv/bin/python -m pytest` **782 passed, 2 skipped** (both live tests skip without `FOLLOW_ME_SITL`); `node --test "tests/js/*.test.mjs"` **37 passed**; `follow_me.docs_sync --check` passed; `follow_me.settlement_007 check` passed with SHA-256 `7e3c5911...` unchanged; `git diff --check` passed.
- **Not claimed:** hardware, a real receiver or bench kill, PX4 or another ArduPilot version, aerodynamic/radio/packet-loss validation, real flight, or human review. The safety gate is not fully closed. Branch HEAD `29946e1` is unchanged; changes are uncommitted.

## 2026-12-11 sitl-bridge-001 remaining audit fixes (`agy/sitl-bridge-001`, agent-run)

- **Setup rerun:** `tools/setup_sitl_live.sh` now uses `uv venv "$VENV" --python 3.12 --allow-existing`, keeps every package pin exact, runs `waf` from the source checkout, and survives a rerun with the venv and build cache preserved. The header/help document that `--check` exits nonzero on a mismatch in the default mode, while `--allow-other` warns and exits 0 (pymavlink still exact). A rebuild at a custom root changes the path-dependent binary hash, so that root needs `--allow-other`. The final hint is `FOLLOW_ME_SITL=1 .venv/bin/python -m pytest -q tests/test_sitl_bridge_live.py`.
- **Harness:** the base-port block is documented as defensive, since serial0..2 are overridden and only serial0/serial2 bind in the observed run. A 9555 TCP or UDP bind failure now warns either way, and the probe binds without `SO_REUSEADDR` so reuse-masked UDP occupancy also warns; 9555 is SITL's Irlock port for instance 55 (`9005 + 55*10`). `non_fatal` is serialized in the report. Both `Poller.error` values are hard checks after the poller stops.
- **Bridge:** `AltitudeRefreshTransport.poll()` no longer exceeds `max_datagrams`; a due synthetic frame is skipped when the inner batch already filled the cap. A regression test holds that. `sent_log` already appended after the send and the `MavlinkTransport.poll` protocol already took `max_datagrams`.
- **Docs:** replaced stale current-state "pre-SITL" wording, recorded the module imports, optional roots, `--check` semantics, defensive ports, persistent-position synthesis with its freshness caveat, the `accept_component_id=1` filter (offline regression only; the harness leaves the component filter unset), the two component-190 reasons, hash-based run identity (then harness `952bf19f…`, setup `60f706e9…`; now `9f0618960cdc79b887acf7e86324b7503de576bc78cc15338ec79da10b3f624a` / `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`), short-fragment decode errors, the no-landing/armed termination, and two passes. Fixed the progress counts (`five`, `TERM/INT`, the only tool/runtime module that requires pymavlink and the regression test imports it only optionally, default-mode `--check`, actual decode errors), the history heading (Phase 28), README testable/not-built framing, project-context commands/two passes/gate caveat/supervisor status, D27/D28, and references (live harness heading, common.html, ArduPilot stream-rate page, commit-pinned source URL, setup version guard).
- **Setup checks:** `--check` twice passed after a full rerun that reused the venv and rebuilt with the same binary hash `373f7ab8…`. A fake wrong root failed the default mode (exit 1) and warned with exit 0 under `--allow-other` (2 warnings, pymavlink still checked).
- **Live runs after fixes (pre-current):** `/tmp/follow-me-sitl-audit1/report.json` and `/tmp/follow-me-sitl-audit2/report.json`, 90 of 90 checks true both, 66.5 s; 245 synthetic altitudes on both, zero known-frame and zero outbound decode failures, `non_fatal=[]`, both poller checks true, 1,594/90 decode errors both (unsupported IDs and short fragments), 0.290/0.289 m kill drift, 2.0030/2.0031 s stale zero, 1.0018/1.0019 s recovery. The wrapper suite passed twice under `FOLLOW_ME_SITL=1`; ordinary pytest still skips both live tests.
- **Offline gates:** `pytest` 783 passed, 2 skipped; 37 JavaScript tests; `docs_sync --check`; `settlement_007 check`; `git diff --check`.
- **Not claimed:** no commit, push, tag or `main` change; no hardware, real flight or owner review.

## 2026-12-11 sitl-bridge-001 residual audit fixes (`agy/sitl-bridge-001`, agent-run)

- **Wording:** `sitl_bridge.py` and `safety_supervisor.py` now call the adapter and command filter SITL-exercised/pre-flight instead of pre-SITL/future; the retained `SYNTHETIC_PRE_SITL` name is commented as legacy. This log's fix-wave wording now says stood at that point, the harness is the only tool/runtime Python module that requires pymavlink and the regression test imports it only optionally, source/hash pins are fatal by default, and `--check` is nonzero by default with warnings only under `--allow-other`. The `accept_component_id=1` filtering is marked as offline-regression-only because the harness leaves the component filter unset. 9555 is documented as SITL's Irlock port for instance 55 (`9005 + 55*10`). The first-run first zero is corrected to 0.1011 s (0.1012 s is the RC report time), and README no longer claims a hardware-facing adapter exists.
- **Robustness:** temporary clamp `step_adapter` calls hold the shared lock; setup `verify_common` requires an executable binary; `Report.write` raises an explicit `RuntimeError` when no path exists; `pgrep` is preflighted and degrades to empty process lists; the report path and handlers are installed before setup so an early `SIGTERM` still writes a report; `sitl_stopped` is set before both `SIGSTOP`s; and the 9555 probe binds without `SO_REUSEADDR`, so reuse-masked UDP occupancy still warns. A third wrapper test sends `SIGTERM` as soon as `HANDLERS_READY=1` and requires a report.
- **Hashes:** harness `9f0618960cdc79b887acf7e86324b7503de576bc78cc15338ec79da10b3f624a`, setup `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`; all doc references updated.
- **Setup evidence:** `--check` passed, the full rerun rebuilt to the same binary hash `373f7ab8…`, `--check` passed twice more, and a `chmod -x` binary failed both default mode and `--allow-other` with the executable error.
- **9555 evidence:** holding 9555 with a UDP socket that sets `SO_REUSEADDR` produced the UDP warning only; a TCP listener produced the TCP warning only.
- **Live evidence (earlier pair, predating the current hash and clamp-margin fix):** `/tmp/follow-me-sitl-final3/report.json` and `/tmp/follow-me-sitl-final4/report.json`, 90 of 90 checks true both, 66.5 s and 66.6 s respectively, `non_fatal=[]`, both poller checks true, 245 synthetic altitudes both, zero known/outbound decode failures, 0.340/0.325 m kill drift, 2.0028/2.0031 s stale zero, 1.0018/1.0021 s recovery, clean `SIGTERM`, no spawned arducopter left. Early-`SIGTERM` proof: `/tmp/follow-me-sitl-report-82665.json` with fatal `interrupted by SIGTERM`. The wrapper suite passed 3 of 3 under `FOLLOW_ME_SITL=1` at that time; rerun on the current hash later, it passed 3 of 3 in 72.63 s (79.7 s overall) with a 90 of 90 gate and a 12 of 12 cleanup report.
- **Offline gates:** `pytest` 783 passed, 3 skipped; 37 JavaScript tests; `docs_sync --check`; `settlement_007 check`; `git diff --check`.
- **Not claimed:** no commit, push, tag or `main` change; no hardware, real flight or owner review.

## 2026-12-11 sitl-bridge-001 thread-stop race fix (`agy/sitl-bridge-001`, agent-run)

- **Race:** a `SIGTERM` between constructing a worker thread and calling `start()` made the cleanup `finally` join an unstarted thread, which raises `RuntimeError` and skipped the rest of cleanup. `RcSender` and `Poller` now track `_was_started` (renamed from `_started` because `threading.Thread` already uses that name), set the stop event first, join only after `start()`, and `RcSender.stop()` closes its socket exactly once. Repeated `stop()` is safe, and `rc` construction/start moved inside the `try` with a `None` guard in `finally`.
- **Regression test:** `test_harness_threads_stop_safely_before_start_and_stop_twice` calls both stops twice before `start()` and asserts the event is set and the socket is closed; it stubs an absent pymavlink, so the ordinary suite still never needs it.
- **Docs:** `tests/test_sitl_bridge.py` now says offline, synthetic and live-gate-separate/opt-in; the project-context snapshot date is 2026-12-11; harness hash references updated (setup hash unchanged).
- **Evidence (pre-margin):** the external-`SIGTERM` wrapper test passed 8 of 8; every report had `sitl_terminated` and `no_spawned_sitl_remains` true, `sitl_returncode` -15 and no surviving arducopter. The full wrapper passed 3 of 3 in 69.2 s. One fresh live gate passed 90 of 90 in 66.5 s (`/tmp/follow-me-sitl-q2xl4bk6/report.json`, clean `SIGTERM`, returncode 0), before the later clamp-margin fix; the q2xl gate and the final3/final4 pair are historical and predate the current hash. Rerun on the current hash, the wrapper passed 3 of 3 in 72.63 s (79.7 s overall) with a 90 of 90 gate (`/tmp/follow-me-sitl-jo0lix1s/report.json`), a 12 of 12 cleanup report (`/tmp/follow-me-sitl-3kxxqdf5/report.json`) and an early-`SIGTERM` report, every cleanup field true/0/false as applicable, no arducopter; the external-`SIGTERM` test also passed 8 of 8 on the current hash.
- **Hashes:** harness `9f0618960cdc79b887acf7e86324b7503de576bc78cc15338ec79da10b3f624a`, setup `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`.
- **Offline gates:** `pytest` 784 passed, 3 skipped (the live tests); 37 JavaScript tests; `docs_sync --check`; `settlement_007 check`; `bom`; `compileall`; `git diff --check`.
- **Setup:** `tools/setup_sitl_live.sh --check` verified the pinned assets (exit 0).
- **Not claimed:** no commit, push, tag or `main` change; no hardware, real flight or owner review.

## 2026-12-11 sitl-bridge-001 ceiling-snapshot jitter fix (`agy/sitl-bridge-001`, agent-run)

- **Race, not a supervisor bug:** `/tmp/follow-me-sitl-final5/report.json` pinned the temporary live altitude ceiling exactly to the sampled altitude, so a hover jitter drop of less than 0.06 m produced a tiny nonzero proportional climb. `step_adapter` was correct.
- **Fix:** the harness now sets the temporary ceiling 0.25 m below the sampled live altitude and records the full-precision ceiling; the zero-climb assertion is unchanged.
- **Previous-hash evidence:** `/tmp/follow-me-sitl-final6/report.json`, 90 of 90 checks true on harness `8c7a609e2245607477862425fcbd103b080820f9d46199807bfe51208699d969` (the docstring-only predecessor to final7), report span 69.7 s (`started_at` 15:55:07.884579Z, `finished_at` 15:56:17.622487Z), `non_fatal=[]`, clean `SIGTERM`, returncode 0, no spawned arducopter. 252 synthetic altitudes, zero known-frame and zero outbound decode failures, adapter decode errors 1,603 / 106; hover 4.997 m over 0.052 m; 1.964 m along track at mask `0x05C7`, `vx` 0.5206 m/s, `vy` 0 and `yaw_rate` 0; radius clamp forward 0.245; ceiling 4.7175 m from a sampled 4.968 m with climb 0; kill velocity 0.489 m/s, first zero 0.1144 s after RC, 0.318 m drift in 1 s; first stale zero 2.0268 s, fresh 1.0078 s after `SIGCONT`, 1.857 m recovery in 2 s, 236 recovered position frames; 1,040 adapter-A and 144 adapter-B frames, zero transport errors, one injected older frame dropped, one duplicate counted, one spoofed sender rejected.
- **Hashes at that run:** harness `8c7a609e2245607477862425fcbd103b080820f9d46199807bfe51208699d969`, setup `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`.
- **Wrapper:** the pre-margin full wrapper 3 of 3 (69.2 s) and external-`SIGTERM` test 8 of 8 predate this harness-only margin edit and the docstring edit; rerun on the current hash, the wrapper passed 3 of 3 in 72.63 s (79.7 s overall; 90 of 90 gate, 12 of 12 cleanup report, early-report test passed) and external-`SIGTERM` passed 8 of 8, all with `sitl_terminated`/`no_spawned_sitl_remains` true, `sitl_returncode -15`, `sigterm_clean=true`, `sigkill_used=false` and no arducopter.
- **Not claimed:** no commit, push, tag or `main` change; no hardware, real flight or owner review.

## 2026-12-11 sitl-bridge-001 harness docstring refresh (`agy/sitl-bridge-001`, agent-run)

- **Docstring only:** corrected the stale harness docstring; no behavior change. Harness SHA-256 moved to `9f0618960cdc79b887acf7e86324b7503de576bc78cc15338ec79da10b3f624a`; setup stays `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`. `/tmp/follow-me-sitl-final6/report.json` remains the previous-hash, docstring-only predecessor.
- **Current evidence:** `/tmp/follow-me-sitl-final7/report.json`, 90 of 90 checks true on the byte-identical code, 68.3 s report span (`started_at` 16:13:03.055219Z, `finished_at` 16:14:11.344380Z; 69.5 s external process time), `non_fatal=[]`, clean `SIGTERM`, returncode 0, `sigkill_used=false`, no spawned arducopter. 251 synthetic altitudes, zero known-frame and zero outbound decode failures, adapter decode errors 1,603 / 106; hover 4.997 m over 0.052 m; 1.952 m along track at mask `0x05C7`, `vx` 0.5206 m/s, `vy` 0 and `yaw_rate` 0; radius clamp forward 0.5; ceiling 4.7177 m from a sampled 4.968 m with climb 0; kill velocity 0.489 m/s, first zero 0.1031 s after RC, 0.290 m drift in 1 s; first stale zero 2.0073 s, fresh 1.0052 s after `SIGCONT`, 1.915 m recovery in 2 s, 236 recovered position frames; 1,039 adapter-A and 145 adapter-B frames, zero transport errors, one injected older frame dropped, one duplicate counted, one spoofed sender rejected.
- **Wrapper:** the full wrapper and external-`SIGTERM` test were rerun on the current hash. The wrapper passed 3 in 72.63 s (79.7 s overall) with a 90 of 90 gate (`/tmp/follow-me-sitl-jo0lix1s/report.json`), a 12 of 12 cleanup report (`/tmp/follow-me-sitl-3kxxqdf5/report.json`) and a passing early-report test; the external-`SIGTERM` test passed 8 of 8. Every cleanup report recorded `sitl_terminated` and `no_spawned_sitl_remains` true, `sitl_returncode` -15 (0 for the gate), `sigterm_clean=true`, `sigkill_used=false`, empty post-run PID lists and no surviving arducopter.
- **Hashes:** harness `9f0618960cdc79b887acf7e86324b7503de576bc78cc15338ec79da10b3f624a`, setup `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`.
- **Offline gates:** `docs_sync --check`; `git diff --check`.
- **Not claimed:** no commit, push, tag or `main` change; no hardware, real flight or owner review.

## 2026-12-11 sitl-fence-001 plan and documentation housekeeping (`agy/sitl-fence-001`)

- **Scope:** Wave 0 and Wave 1A on a fresh branch from `origin/main` `c52a87daacbcb900a554a4d3fd785e1a6b0963dc`. Correct stale documentation, restore the replay log's `role="status"`, and keep this as its own local commit. Then add an additive opt-in autopilot-fence SITL scenario without changing the default 90-of-90 gate or its `FENCE_ENABLE 0` configuration. No push, PR, tag, or merge.
- **Housekeeping:** `architecture.md` now says the adapter and opt-in SITL harness exist; `sitl-bridge.md` and `FRONTIER_VS_ESTABLISHED.md` say the harness and setup script are tracked and still use hashes for run identity; `camera.md` moves cropping out of the missing list; `site/replay.html` restores `role="status"` on the log note.
- **Not claimed:** no fence behavior or gate closure is claimed until the new live scenario passes.

## 2026-12-11 sitl-fence-001 autopilot fence scenario result (`agy/sitl-fence-001`, agent-run)

- **Implemented:** additive `--scenario fence` in `tools/sitl_bridge_live_harness.py` with a distinct parameter block (circle `FENCE_TYPE 2`, `FENCE_ACTION 1` RTL, `FENCE_RADIUS 30`, `FENCE_MARGIN 2`, `FENCE_ALT_MAX 30`, `FENCE_AUTOENABLE 0`, `AVOID_ENABLE 0`, `RTL_ALT 500` cm, `RTL_SPEED 500` cm/s), a 500 m supervisor envelope, exact parameter read-back, FENCE_STATUS/STATUSTEXT observation, and fail-closed boundary/type/count/distance/RTL/armed/no-clamp/forward-frame/return/clear/inside checks. The default scenario and its `FENCE_ENABLE 0` parameter base are untouched and the default report still passes 90 of 90.
- **Unit coverage:** parsing (`--scenario` choices), additive parameter generation and replacement, read-back mismatch detection, FENCE_STATUS/STATUSTEXT parsing, a passing observation, one fail-closed mutation per required observation, a missing report path, `require` raising, and a serialized failing report. Added the opt-in `test_live_sitl_fence_gate` wrapper; ordinary pytest still skips all four live tests.
- **Bug found by the live scenario:** the first implementation used `FENCE_TYPE 1`, which is the altitude bit, not circle. The vehicle flew 214.8 m with no breach. `FENCE_TYPE 2` enabled the circle and the next runs breached correctly. A later run sampled the first breach pose at 29.983 m, just under the radius because status and pose samples straddle the boundary; the distance check now allows 0.25 m while still requiring status/type/count. Assertions were not weakened.
- **Live evidence (agent-run, pinned binary/host above, `pymavlink` 2.4.50):** two consecutive final-hash fence runs passed **69 of 69 checks** each, `/tmp/follow-me-fence-14/report.json` in 76.8 s external and `/tmp/follow-me-fence-15/report.json` in 76.8 s; both `non_fatal=[]`, breach at 30.399 m / 30.400 m, one boundary breach each, RTL in 0.9120 s / 0.4019 s, return 2.451 m / 2.625 m, final 27.948 m / 27.776 m, `fence_supervisor_clamped=false`, forward 1.0 at breach, `Circle fence breached` and `Manual recovery started` STATUSTEXTs, zero transport errors, clean `SIGTERM`, returncode 0, no spawned arducopter.
- **Default gate unchanged:** the final wrapper run passed the default 90 of 90 (`/tmp/follow-me-sitl-_5mha00x/report.json`, clean `SIGTERM`, returncode 0, no orphan) and the fence 69 of 69 (`/tmp/follow-me-sitl-p0gjhyf1/report.json`). The full wrapper was 4 passed in 147.20 s. The external-`SIGTERM` cleanup test passed 8 of 8 final-hash repetitions with returncode -15, `sitl_terminated`/`no_spawned_sitl_remains` true, `sigterm_clean=true`, `sigkill_used=false`, and no surviving arducopter; `pgrep -a arducopter` was empty.
- **Hashes:** harness `38d7fad195174290eccfa661f307ef73d8bf67f3bbe7defdb94fe6378d0c2185`, setup unchanged `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`. Report SHA-256 `c2a90fe457d03e37d15cd224a048eed573078a8a6e89330e1d212ef28da17080` and `add48c46c515c802dfe9e3bca972ae4be6abdc65ea350a6b4d07fb6ecabbd301`.
- **Gates:** `tools/setup_sitl_live.sh --check` passed; `.venv/bin/python -B -m pytest -p no:cacheprovider -q` **807 passed, 4 skipped**; `node --test "tests/js/*.test.mjs"` **37 passed**; `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, and `git diff --check` passed.
- **Gate status (superseded by the review-fix result below):** gate 2 was then met only for this pinned synthetic circle/RTL scenario. Gate 1 remains met only for the pinned SITL run; gate 3 remains half-tested from the software side. No PX4, other fence type/action, hardware fence, hardware-in-the-loop, real flight, or human review exists; the safety gate is not fully closed.

## 2026-12-11 sitl-fence-001 independent-review fixes plan (`agy/sitl-fence-001`)

- **Major:** add a separate opt-in `--scenario altitude` that enables only the Copter `ALT_MAX` fence bit at a 12 m cap, places the supervisor ceiling at 50 m, climbs through the cap, and fail-closed requires a `MAXALT` FENCE_STATUS, `Max Alt fence breached`, component-1 RTL, no supervisor clamp/kill, descent, breach clearing and a final altitude below the cap. Gate 2 stays partial unless both circle and altitude pass on the final hash.
- **Other fixes:** label the 9f06/final7 material as previous pre-fence history and update current run identity only after the code stabilizes; emit one `FENCE_ENABLE 1`; restrict mode checks to component 1 and remove the mixed `gcs_flightmode_final` metric; replace the sampled radius tolerance with maximum-observed tracking through the mode response; stop the poller before closing; set `report.scenario` before temp creation; call action 1 `RTL_AND_LAND` while claiming only observed RTL; read back every emitted parameter; add focused tests for each altitude and failure path.
- **Verification:** full standard gates, setup check, default 90/90, circle and altitude live gates at least twice, full opt-in wrappers, external SIGTERM/no-orphan repetitions, and final hashes/report identities recorded.

## 2026-12-11 sitl-fence-001 independent-review fixes result (`agy/sitl-fence-001`, agent-run)

- **Major finding:** added additive `--scenario altitude`, separate from the passing circle scenario. It enables altitude-only `FENCE_TYPE 1` at a 12 m cap, puts the supervisor ceiling at 50 m, commands climb through the cap, and fail-closed requires a MAXALT `FENCE_STATUS` (type 2), the `Max Alt fence breached` STATUSTEXT, component-1 RTL, no supervisor clamp/kill, a climb frame, 2 m of descent, breach clearing and a final altitude below the cap. Gate 2 now requires both scenarios.
- **Other fixes:** one `FENCE_ENABLE 1` emission (the base `FENCE_ENABLE 0` is removed, not replaced in place); `report.scenario` set before temp creation through `new_report`; mode checks filtered to system 1/component 1 and the mixed `gcs_flightmode_final` metric removed; the 0.25 m sampled-radius tolerance replaced with maximum-observed distance through the mode response; `finish_adapter_a` stops the poller before closing; action 1 called `RTL_AND_LAND` while claiming only observed RTL; `FENCE_AUTOENABLE` and `RTL_CONE_SLOPE` read back; pre-fence 9f06/final7 labelled historical and current identities updated.
- **Unit coverage added:** altitude parameter generation/read-back, no duplicate enable, MAXALT STATUSTEXT, a passing altitude observation, one fail-closed mutation for every altitude check, `new_report` scenario, and poller-stop-before-close ordering. The bridge test file now has 113 passing tests.
- **Live evidence (pinned binary/host, `pymavlink` 2.4.50):** circle passed 71/71 three times (`/tmp/follow-me-fence-21`, `-22`, `-23`, 77.6/77.1/78.4 s, breaches 30.587/31.464/31.364 m). Altitude passed 71/71 three times (`/tmp/follow-me-alt-3`, `-4`, and wrapper `/tmp/follow-me-sitl-br5g713v`, 75.7/76.2/75.8 s, MAXALT breaches 12.373/12.370/12.289 m, descent 2.048/2.047/2.086 m, finals 10.325/10.323/10.202 m). Every run: `non_fatal=[]`, `supervisor_clamped=false`, component-1 RTL, zero transport errors, clean `SIGTERM`, returncode 0, no spawned arducopter.
- **Default unchanged:** full wrapper **5 passed in 226.91 s**, default **90/90** (`/tmp/follow-me-sitl-0_r91d3y`), circle **71/71** (`/tmp/follow-me-sitl-87xjcymb`), altitude **71/71** (`/tmp/follow-me-sitl-br5g713v`), both SIGTERM tests. External SIGTERM **8 of 8** final-hash repetitions: rc -15, `sitl_terminated`/`no_spawned_sitl_remains` true, `sigterm_clean=true`, `sigkill_used=false`, no arducopter.
- **Hashes:** harness `826ac5774ca5e9887d33589e54cfbf7d13bef5a76523cff2f01084a024a199ac`, setup unchanged `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`. Report SHA-256 `0c5f95a3952810d3b9f16a6c4a43a910432a21d500bd78741d32666a51dc7a5d`, `81432f86a4195b957ce788fdbba020971697e204d44d6b870a8a5f49f9d57b4c`, `6f20fa326b1569bca594be1f48a81d9d1caa1b2c7b4607eb1299c4f268fd788d` (wrapper default/circle/altitude).
- **Gates:** `tools/setup_sitl_live.sh --check` passed; full pytest **826 passed, 5 skipped**; 37 JavaScript tests; `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `git diff --check` passed.
- **Gate status:** with both live scenarios passing on the final hash, gate 2 is met only for these pinned synthetic radius and altitude scenarios. Gate 1 remains pinned-SITL-only; gate 3 remains software-half-tested. No PX4, other fence action/type, hardware fence, hardware-in-the-loop, real flight or human review exists; the safety gate is not fully closed.

## 2026-12-11 sitl-failsafe-001 plan (`agy/sitl-failsafe-001`)

- **Scope:** fresh branch from `origin/main` `02d0fca285ff6bb6abd14a1c7045277f3a33467d` (which includes PR #7). Additive, separately runnable opt-in SITL scenarios for an autopilot RC-loss/throttle failsafe and a GCS-loss failsafe; enable `ARMING_CHECK` in those scenarios and prove a valid checked arm plus a negative checked-arm rejection while each failsafe is active. RC loss uses a supported pinned-Copter mechanism, not a faked supervisor event; GCS loss stops a real GCS heartbeat while non-GCS processes keep running. Keep default/circle/altitude unchanged, fail closed if the autopilot reaction is not observed, and keep ordinary live tests skipped. Update safety/SITL/frontier/progress/history/project context precisely: software-only partial gate-3 evidence exists, while a real receiver, bench kill, hardware/HITL and human review remain open. No push, tag, PR or merge.
- **Gates:** full offline suite, docs/JS/settlement checks, default 90/90, circle 71/71, altitude 71/71, each failsafe twice, full opt-in wrapper, external SIGTERM repetitions, setup pin check, then local commit.

## 2026-12-11 sitl-failsafe-001 result (`agy/sitl-failsafe-001`, agent-run)

- **Implemented:** additive `--scenario rc_loss` and `--scenario gcs_loss` in `tools/sitl_bridge_live_harness.py`. Both replace `ARMING_CHECK 0` with `ARMING_CHECK 1`, disable the other failsafe, read back every emitted parameter, use a 500 m/50 m zero-setpoint supervisor envelope, and fail closed on any missing autopilot reaction. On the ground each induces its failsafe, requires the component-1 STATUSTEXT and critical heartbeat status, proves a checked (non-forced) arm is rejected with the matching `PreArm` text, clears the failsafe and proves a checked arm is accepted. In the air each requires the failsafe STATUSTEXT, critical status, component-1 RTL, the mode staying RTL, still-armed, no supervisor clamp/kill, a still-ticking supervisor, a fresh adapter with no kill reason, and a bounded response; the adapter's channel-6 kill is not involved.
- **Mechanisms:** RC loss flips SITL's supported `SIM_RC_FAIL 1` no-pulse switch with `FS_THR_ENABLE 1` (RTL), `FS_THR_VALUE 975` and `RC_FS_TIMEOUT 1`; GCS loss pauses a dedicated system-255 GCS heartbeat with `FS_GCS_ENABLE 1` (RTL), `FS_GCS_TIMEOUT 2` and `SYSID_MYGCS 255`, leaving the TCP link, RC sender, bridge, supervisor and poller running.
- **Unit coverage:** parser choices and report scenario, additive parameter generation and exact one-failsafe invariant, read-back mismatch detection, STATUSTEXT marker/pre-arm/clear parsing, component-1 heartbeat filtering and RTL tracking, passing negative/clear/in-air observations, one fail-closed mutation per check, the heartbeat pause/resume thread, supervisor reaction recording, and failed-report serialization. Ordinary pytest still skips all seven live tests.
- **Final evidence (harness SHA-256 `e93edca90d116e4598c684ccd0bc665372db24d306064cd6bb53dbf42bbd293b`, same pins, `pymavlink` 2.4.50):** RC loss passed **74 of 74** three times: `/tmp/follow-me-sitl-u5j5i8yi/report.json` (66.3 s, 1.0041 s response, SHA-256 `a44d5a33e0e6c4e646946a334c5f9ca8c22da57607bd909280db81e8c72a28b1`), `/tmp/fm-rc-final1.json` (66.3 s, 1.0045 s, SHA-256 `4cb0e4047e5d0b3ca240f9295086ffbbf187bfe716fdf70af588461361671c45`) and `/tmp/fm-rc-final2.json` (66.31 s, 1.0048 s, SHA-256 `9e8afc1650cc24e2ceecc60d00f556232c5756ead0ebc8a04b0734396c9a611b`). GCS loss passed **71 of 71** three times: `/tmp/follow-me-sitl-8agof9b5/report.json` (67.06 s, 1.7559 s, SHA-256 `1016736c2180050e39616172381875849d925a1ded87ffafb72416ae5e6ce800`), `/tmp/fm-gcs-final1.json` (68.06 s, 1.7569 s, SHA-256 `fc6dfcb66f56d6b63bf6347be92e027d4ac822993bb5a9c1bc8189340d49c69b`) and `/tmp/fm-gcs-final2.json` (68.07 s, 1.7584 s, SHA-256 `ac89c3b5ef242c285acd5199dac555158fea85447e4b50d4304ec19cb7f22766`). Every run: `non_fatal=[]`, all checks true, component-1 mode 6 RTL, no clamp/kill, fresh adapter with no kill reason, zero transport errors, clean `SIGTERM`, returncode 0 and no spawned arducopter.
- **Unchanged gates:** the full final wrapper passed **7 of 7 in 355.37 s** on that hash, including default **90 of 90** (`/tmp/follow-me-sitl-p_asigrq/report.json`, 67.58 s), circle **71 of 71** (`/tmp/follow-me-sitl-wzwyna_a/report.json`, 74.85 s) and altitude **71 of 71** (`/tmp/follow-me-sitl-8v1swdcp/report.json`, 74.72 s). The external-`SIGTERM` cleanup test passed 8 of 8 additional repetitions (12 or 11 cleanup checks, returncode -15, `sigkill_used=false`, empty surviving PID list, no arducopter); the early-`SIGTERM` test wrote its report. Offline: `848 passed, 7 skipped`; JavaScript 37 passed; docs sync, settlement-007, BOM, compileall, `git diff --check` and setup `--check` passed.
- **Gate status:** gate 1 remains pinned-SITL-only and gate 2 remains the separate pinned circle/altitude scenarios. Gate 3 is now partly met from the software side only. A real receiver, bench kill, hardware/HITL, other failsafe actions/FS_OPTIONS, landing outcomes, original-mode recovery, real radio timing, real flight and human review remain open. The safety gate is not fully closed and nothing flew.

## 2026-12-13 sitl-combined-001 plan (`agy/sitl-combined-001`)

- **Scope:** stacked wave branch `agy/sitl-combined-001` on `agy/sitl-failsafe-001` (`08df7ea`), keeping `origin/main` and all 33 directly pinned files untouched. No push, tag, PR, or merge until all local gates pass.
- **Bridge telemetry & transport hardening (`src/follow_me/sitl_bridge.py`, `tests/test_sitl_bridge.py`):**
  - Add strict encode/decode support for `ATTITUDE` (MAVLink message ID 30, common dialect `CRC_EXTRA = 39`, `<I6f`, 28 bytes) to supply true nose yaw (`[0, 360)` clockwise from north) in `Pose.heading_deg`, falling back seamlessly to `LOCAL_POSITION_NED` course over ground (`>= 0.3 m/s`) when no fresh `ATTITUDE` frame has arrived; ignore non-finite yaw without refreshing attitude freshness.
  - Expose read-only decoded `HEARTBEAT` autopilot state (`AutopilotState`: `armed`, `custom_mode`, `system_status`, `base_mode`, `updated_s`) from the accepted autopilot component (filtering out non-autopilot components and GCS/invalid-autopilot heartbeats) without changing `manual_kill_active()`, `kill_reason()`, `fresh()`, or default `SafetySupervisor` behavior.
  - Forward `max_datagrams` from `MavlinkAdapter.poll()` to `self._transport.poll(...)` while preserving backward compatibility with zero-argument custom/fake transports.
  - Keep `sitl_bridge.py` 100% pure stdlib, loopback-only, fail-closed, and keep `AltitudeRefreshTransport` semantics intact while adding `recent_frames` to close the latent `default` duplicate-injection sequence race.
- **Live SITL harness race fix & additive `--scenario combined` gate (`tools/sitl_bridge_live_harness.py`, `tests/test_sitl_bridge_live.py`):**
  - Fix the latent `duplicate_frame` sequence lookup in `default` so decoding additional `(1, 1)` messages (`ATTITUDE`) cannot break `injection_frames_available`; keep all 5 existing scenarios (`default`, `fence`, `altitude`, `rc_loss`, `gcs_loss`) and their parameter sets and check counts unchanged.
  - Run a read-only probe against pinned `Copter-4.6.3` to confirm exact low-battery RTL, descent, touchdown, and auto-disarm behavior before finalizing assertions.
  - Add additive `--scenario combined` enabling `ARMING_CHECK 1`, circle + altitude fence (`FENCE_TYPE 3`, `FENCE_ACTION 1`), `FS_THR_ENABLE 1`, `FS_GCS_ENABLE 1`, and `BATT_FS_LOW_ACT 2` (`BATT_LOW_TIMER 1`, `BATT_LOW_VOLT`, `BATT_ARM_VOLT`) concurrently under live `Council -> SafetySupervisor -> MavlinkAdapter` follow control, verifying exact parameter read-back, checked arming, active follow with decoded `ATTITUDE` yaw + read-only `HEARTBEAT` state, autopilot-driven RTL through descent, touchdown, and auto-disarm, zero transport/known-decode failures, clean `SIGTERM`, and zero surviving `arducopter` processes.
  - Add unit tests for all new parsing, parameter generation, state-tracking, and fail-closed mutation cases; refresh the stale docstring in `tests/test_sitl_bridge_live.py`; keep ordinary pytest skipping all live tests unless `FOLLOW_ME_SITL=1`.
- **Site contradiction fix & docs sync:** fix the stale "not run in a flight simulator / Gate 3 Not started" contradiction in `site/index.html` while keeping "Nothing has flown / no hardware / not flight-ready" prominent; add Decisions D30 (PR #8 failsafe gate) and D31 (bridge `ATTITUDE`/read-only `HEARTBEAT` & combined SITL gate) in `docs/decisions.md`; sync `docs/sitl-bridge.md`, `docs/safety.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/project-context.md`, `docs/history.md`, `docs/progress.md`, and `README.md`.
- **Verification:** full offline pytest, JS tests, `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check`, full `FOLLOW_ME_SITL=1` live wrapper suite, at least 2 consecutive standalone `--scenario combined` runs, zero surviving `arducopter` processes, website build, offline headless Chromium check on `_site/index.html`, `git diff --check`, and byte-identical verification of all 33 pinned files.

## 2026-12-13 sitl-combined-001 result (`agy/sitl-combined-001`, agent-run)

- **Bridge hardening (`src/follow_me/sitl_bridge.py`, SHA-256 `a91f6a35c17e0617c89acd93f80430422ee245fbc2a9496139a2aeab40f02a24`):**
  - Added strict encode/decode support for `ATTITUDE` (ID 30, `CRC_EXTRA = 39`, `<I6f`, 28 bytes) plus `encode_attitude(...)`, supplying true nose yaw normalized to `[0, 360)` clockwise from north in `Pose.heading_deg` from the accepted autopilot source while fresh (`attitude_fresh()`) and falling back seamlessly to `LOCAL_POSITION_NED` course over ground (`>= 0.3 m/s`, finite velocities) when stale or absent; non-autopilot components and non-finite yaw/position values do not overwrite pose or refresh freshness.
  - Added frozen read-only `AutopilotState(armed, custom_mode, system_status, base_mode, updated_s)` exposed via `autopilot_state()` / `autopilot_state_fresh()` from accepted autopilot `HEARTBEAT` frames (filtering out non-autopilot components and GCS/invalid-autopilot heartbeats) without altering `manual_kill_active()`, `kill_reason()`, `fresh()`, or default `SafetySupervisor` semantics.
  - Fixed `MavlinkAdapter.poll(max_datagrams=...)` via cached callable-identity signature dispatch so `max_datagrams` is forwarded cleanly to `self._transport.poll(...)` (preserving unread datagrams on `UdpTransport`, `AltitudeRefreshTransport`, keyword-only, and mixed-signature transports) while keeping zero-argument custom/fake transport compatibility and never swallowing internal `TypeError`s.
  - Added `AltitudeRefreshTransport.recent_frames` recording all decoded known inbound frames while keeping `recent_positions` intact.
- **Harness race fix & combined-safety gate (`tools/sitl_bridge_live_harness.py`, SHA-256 `010fd9d096e5d666852957a864981e3b0f1fb69ec3b9b664dd95065664c796c3`; setup unchanged `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`):**
  - Fixed the latent `default` duplicate-injection race using `select_injection_frames(transport.recent_frames, last_seq)`; kept all 5 earlier scenarios (`default`, `fence`, `altitude`, `rc_loss`, `gcs_loss`) and their parameter sets and check counts unchanged.
  - Probed pinned `Copter-4.6.3` read-only first, then added additive `--scenario combined` enabling `ARMING_CHECK 1`, circle + altitude fences (`FENCE_TYPE 3`, `FENCE_ACTION 1`), `FS_THR_ENABLE 1`, `FS_GCS_ENABLE 1`, and low-battery RTL (`BATT_FS_LOW_ACT 2`, `BATT_LOW_TIMER 1`, `BATT_LOW_VOLT 10.5`, `BATT_ARM_VOLT 11.2`, `RTL_ALT_FINAL 0`, `RTL_LOIT_TIME 0`) concurrently under live `Council -> SafetySupervisor -> MavlinkAdapter` control, verifying 26/26 parameter read-back, `BATT_ARM_VOLT` negative/positive checked arming, decoded `ATTITUDE` nose yaw + read-only `HEARTBEAT` state, active follow (`>= 2 m`), and low-battery RTL through return, descent, touchdown, and auto-disarm on both GCS and bridge `AutopilotState` (latching any RTL exit, post-disarm re-arm, or `breach_count > 0` transient fence breach fail-closed).
  - Refreshed the stale module docstring in `tests/test_sitl_bridge_live.py` and added `test_live_sitl_combined_gate` (opt-in, skipped by default) plus 63 new offline unit/mutation tests across `tests/test_sitl_bridge.py` and `tests/test_website.py`.
- **Live SITL evidence (pinned `Copter-4.6.3`, commit `92b0cd788ec29406f26c6f9c31d5ceedbd1cc538`, binary SHA-256 `373f7ab8f3b5e843aebbe6a925b7a1c74e76785d20ab293c32df2023d45d778f`, `pymavlink==2.4.50`):**
  - Standalone `--scenario combined` (2 consecutive passes): `/tmp/fm-combined-review1.json` **104 of 104** (`91.04 s`, SHA-256 `2b3333031767bcafcc953f9689f306efc7e9f723cb7c33736b45ee92f71a99f8`, `177` `ATTITUDE` frames, `352.747°` takeoff heading, `2.071 m` follow, RTL `1.2567 s`, auto-disarm `20.5076 s` at `-0.014 m` altitude and `0.013 m` from home) and `/tmp/fm-combined-review2.json` **104 of 104** (`90.09 s`, SHA-256 `ed036f5c639e75a7aa92eb137788c83855fef3793083487d53b85c66af4dddad`, `175` `ATTITUDE` frames, `352.75°`, `2.072 m` follow, RTL `1.2555 s`, auto-disarm `19.7552 s` at `0.0 m` altitude and `0.013 m` from home).
  - Full opt-in wrapper (`FOLLOW_ME_SITL=1`): **8 of 8 passed in 444.59 s** on the same final hashes — unchanged `default` **90/90** (`/tmp/follow-me-sitl-x5o74o1f/report.json`, confirming `dup_len=40` `ATTITUDE` duplicate injection), `fence` **71/71** (`/tmp/follow-me-sitl-_5d3u01q/report.json`), `altitude` **71/71** (`/tmp/follow-me-sitl-b21rzfbv/report.json`), `rc_loss` **74/74** (`/tmp/follow-me-sitl-bjyu4aiw/report.json`), `gcs_loss` **71/71** (`/tmp/follow-me-sitl-qo1ty2wy/report.json`), `combined` **104/104** (`/tmp/follow-me-sitl-owh8lfad/report.json`, SHA-256 `521f24ec0dabf1f526e959efffa3f15d57691b8c0af407607219484111b4974c`), plus both SIGTERM tests; `pgrep -a arducopter` empty.
- **Website & docs sync:** resolved the stale simulator contradiction in `site/index.html` (notice + Gate 3 `Simulator` chip updated to `Pinned ArduPilot SITL only` while keeping `Nothing has flown` and `not flight-ready` prominent); recorded Decisions D30 and D31 in `docs/decisions.md`; synced `docs/sitl-bridge.md`, `docs/safety.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/project-context.md`, `docs/history.md`, and `README.md`.
- **Offline gates:** `.venv/bin/python -B -m pytest -p no:cacheprovider -q` **911 passed, 8 skipped**; `node --test "tests/js/*.test.mjs"` **37 passed, 0 failed**; `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check`, and `git diff --check` passed; `follow_me.website` built `68` files into `_site/`; offline headless Chromium (`chromium-1247`) verified `_site/index.html` across 4 desktop/mobile light/dark viewports (`28` loopback-only GETs, zero console/page errors, zero overflow). All 33 directly pinned files remain byte-identical.
- **Not claimed:** PX4, other ArduPilot versions/tags, MAVLink signing, real receiver/bench kill, hardware/HITL, real battery discharge dynamics, real flight, or human review. Local branch commit only; no push, tag, PR, or `origin/main` change.

## 2026-12-13 sitl-mission-001 plan (`agy/sitl-mission-001`)

- **Scope:** stacked wave branch `agy/sitl-mission-001` on `agy/sitl-combined-001` (`d9b32d8`), keeping `origin/main` and all 33 directly SHA-256-pinned files untouched. Local commit only; no push, tag, PR, or merge until coordinator verification.
- **Initial isolated `/tmp` `Copter-4.6.3` probe:** confirm `MAV_MISSION_TYPE_FENCE` 4-vertex inclusion polygon upload sequence before checked arming, `SR1_EXT_STAT` stream rate vs `max_datagrams=64` headroom, `FENCE_STATUS`/`SYS_STATUS`/`COMMAND_ACK` wire lengths on serial1, and `SIM_WIND_SPD`/`SIM_WIND_TURB` + turning/stopping rider + serial1 `COMMAND_LONG(MAV_CMD_NAV_RETURN_TO_LAUNCH)` behavior.
- **Pure-stdlib MAVLink 2 bridge & opt-in supervisor escalation (`src/follow_me/sitl_bridge.py`, `src/follow_me/safety_supervisor.py`):**
  - Extend D31's 6-message subset to 10 messages matching compiled `Copter-4.6.3` headers and `pymavlink==2.4.50` wire parity: `SYS_STATUS` (ID 1, `CRC_EXTRA` 124, 43-byte MAVLink 2 common layout `<3IHHhHHHHHHb3I` so both `Copter-4.6.3`'s 31-byte base frames and `pymavlink==2.4.50`'s 43-byte extended frames decode cleanly), `COMMAND_LONG` (ID 76, `CRC_EXTRA` 152, 33B, `<7fHBBB`), `COMMAND_ACK` (ID 77, `CRC_EXTRA` 143, 10B, `<HBBiBB`), and `FENCE_STATUS` (ID 162, `CRC_EXTRA` 189, 9B, `<IHBBB`).
  - Introduce `UnknownMessageError(MavlinkError)` so `MavlinkAdapter` separates `unknown_msgid_count` from `framing_error_count` while preserving `decode_error_count == unknown_msgid_count + framing_error_count`.
  - Add opt-in `MavlinkAdapter.request_return_to_launch(confirmation=0)` (`COMMAND_LONG` `MAV_CMD_NAV_RETURN_TO_LAUNCH = 20`) and read-only `last_command_ack()`, `fence_status()` / `fence_status_fresh()`, and `sys_status()` / `sys_status_fresh()`, gated on accepted autopilot source identity.
  - Add opt-in mission-RTL escalation / non-GUIDED velocity suppression in `SafetySupervisor` (default `False`, leaving all existing callers and scenarios 100% unchanged).
- **Additive live SITL gates (`tools/sitl_bridge_live_harness.py`, `tests/test_sitl_bridge_live.py`):**
  - Leave all 6 existing scenarios (`default`, `fence`, `altitude`, `rc_loss`, `gcs_loss`, `combined`) and their checks untouched.
  - Add `--scenario polygon`: `ARMING_CHECK 1`, `FENCE_ENABLE 1`, `FENCE_TYPE 4`, `FENCE_ACTION 1`, `AVOID_ENABLE 0`, `SR1_EXT_STAT 2`, 4-vertex inclusion polygon upload before checked arming, autopilot-enforced boundary breach with supervisor out of range, direct `MavlinkAdapter` `FENCE_STATUS` (`breach_type=3`) observation, `"Polygon fence breached"`, component-1 RTL, return inside, `"Fence breach cleared"`, zero framing/transport errors, clean `SIGTERM`.
  - Add `--scenario dynamic_rtl`: `ARMING_CHECK 1`, `FENCE_ENABLE 1`, `FENCE_TYPE 3`, `FS_THR_ENABLE 1`, `FS_GCS_ENABLE 1`, `SR1_EXT_STAT 2`, `SIM_WIND_SPD`/`SIM_WIND_TURB`, live `Council(follow_filtered=True)` tracking a turning and stopping rider verifying nonzero `yaw_rate` and `ATTITUDE` nose yaw rotation, followed by sensor dropout escalating `DEAD_RECKONING -> HOLD -> RETURN_HOME_REQUESTED -> MavlinkAdapter.request_return_to_launch() -> COMMAND_ACK(MAV_RESULT_ACCEPTED)` on serial1 -> autonomous RTL descent, `SIM Hit ground`, and persistent auto-disarm.
- **Site Safety Gate Matrix & stale-doc sync:** add compact read-only SITL Safety Gate Matrix table to `site/index.html` (+ `tests/test_website.py`), fix stale claims in `docs/simulation.md`, `docs/camera.md`, and `docs/build-plan.md`, record Decision D32 in `docs/decisions.md`, and sync `docs/sitl-bridge.md`, `docs/safety.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/project-context.md`, `docs/history.md`, `docs/progress.md`, and `README.md`.
- **Verification:** full offline pytest, JS tests, `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check`, full `FOLLOW_ME_SITL=1` 10-test wrapper, 2 consecutive standalone runs each of `--scenario polygon` and `--scenario dynamic_rtl`, zero surviving `arducopter` processes, website build + offline headless Chromium (`chromium-1247`) check on `_site/index.html`, `secrets-guard`, `git diff --check`, and 33/33 pin-immutability verification.

## 2026-12-13 sitl-mission-001 result (`agy/sitl-mission-001`, agent-run)

- **Bridge & opt-in supervisor (`src/follow_me/sitl_bridge.py` SHA-256 `d37c2ae0dcdfb3d0ceda8ca75147ef04ef34351060ee6c10b6773023f277ad72`; `src/follow_me/safety_supervisor.py` SHA-256 `591fc3a692323334bcad10b14f98e478dd69925c480d4882c7354b12d68465d8`):**
  - Extended the pure-stdlib MAVLink 2 subset from 6 to 10 messages (`SYS_STATUS` ID 1, `COMMAND_LONG` ID 76, `COMMAND_ACK` ID 77, `FENCE_STATUS` ID 162) with byte-exact `pymavlink==2.4.50` parity and strict `_check_int` encoder bounds. Implemented `SYS_STATUS` with the full 43-byte MAVLink 2 common layout (`<3IHHhHHHHHHb3I`, `CRC_EXTRA=124`) rather than a 31-byte cap so both `Copter-4.6.3`'s 31-byte base frames (via zero-extension) and `pymavlink==2.4.50`'s 43-byte extended frames decode cleanly without `FrameError`.
  - Introduced `UnknownMessageError(MavlinkError)` splitting `unknown_msgid_count` from `framing_error_count` while preserving `decode_error_count == unknown_msgid_count + framing_error_count`.
  - Added source/target-gated read-only `CommandAck`, `FenceStatus`, and `SysStatus` getters plus opt-in `MavlinkAdapter.request_return_to_launch()`.
  - Added opt-in `SafetySupervisor` flags (`escalate_return_home`, `suppress_non_guided`, `guided_custom_mode`, default `False`/`None`) issuing single-shot mission-RTL escalation (always outranked by manual kill, retrying on a later tick only if local transmit fails with a transport error or raises) and failing closed to zero velocity setpoints whenever the adapter does not report a fresh `custom_mode == guided_custom_mode`, while keeping all legacy/default callers 100% unchanged.
- **Harness & live SITL evidence (`tools/sitl_bridge_live_harness.py` SHA-256 `d7e6883f46f9cc689913a393cc936129dad871d63fc10b5549d070a9fd568457`; setup unchanged `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`; pinned `Copter-4.6.3` / `pymavlink==2.4.50`):**
  - Initial isolated `/tmp` runtime probe confirmed `Copter-4.6.3` emits `MISSION_REQUEST` during `MAV_MISSION_TYPE_FENCE` polygon uploads, streams 9B `FENCE_STATUS` and 31B `SYS_STATUS` under `SR1_EXT_STAT 2`, replies on serial1 with 10B `COMMAND_ACK` to `COMMAND_LONG(RTL)` from `(1, 190)`, and emits 3 boot fragments (`0x30 0x20`) before EKF ready with strictly `0` post-fresh framing errors.
  - Standalone `--scenario polygon` (2 consecutive passes, **82 of 82** each): `/tmp/fm-polygon-review1.json` (`69.46 s`, SHA-256 `6e39ad9adf298bf6b5681f670214549991de7a28ec7a9d6facd647da8f6ea62e`, peak `26.280 m`, return `2.786 m`, `FENCE_STATUS=134` with fail-closed `breach_mitigation=1`, `SYS_STATUS=134` at `12.6 V`, `framing_startup=3`, `framing_delta=0`) and `/tmp/fm-polygon-review2.json` (`69.25 s`, SHA-256 `4fdcd7c20a9cb6282175b5b8952ee878aa588c4bcedb2cc2626b21e0c6ca8397`, peak `26.272 m`, return `2.631 m`, `FENCE_STATUS=133`, `SYS_STATUS=133`, `framing_startup=3`, `framing_delta=0`).
  - Standalone `--scenario dynamic_rtl` (2 consecutive passes, **106 of 106** each): `/tmp/fm-dynamic-rtl-review1.json` (`95.14 s`, SHA-256 `6dcf33321f8e0cb114cf5b81865e18cff9791c1a94443a4d3cbed3886eac84e7`, `4.375 m` follow, `max_abs_yaw_rate=0.259 rad/s`, `max_yaw_change=94.543°`, `COMMAND_LONG=1`, `COMMAND_ACK` in `0.2495 s`, RTL in `0.0003 s`, `post_rtl_nonzero=0`, `SIM Hit ground at 0.476963 m/s`, auto-disarm `19.7507 s` at `0.0 m` alt / `0.080 m` from home) and `/tmp/fm-dynamic-rtl-review2.json` (`95.13 s`, SHA-256 `ef1b230e25404501801dcbe4be572be08781fb83526d21f5e1a0b0ea8a06d471`, `4.378 m` follow, `max_abs_yaw_rate=0.2587 rad/s`, `max_yaw_change=94.583°`, `COMMAND_LONG=1`, `COMMAND_ACK` in `0.2501 s`, RTL in `0.2512 s`, `SIM Hit ground at 0.509173 m/s`, auto-disarm `19.7508 s` at `-0.008 m` alt / `0.077 m` from home).
  - Full opt-in live wrapper (`FOLLOW_ME_SITL=1`): **10 of 10 passed in 611.71 s** — unchanged `default` **90/90**, `fence` **71/71**, `altitude` **71/71**, `rc_loss` **74/74**, `gcs_loss` **71/71**, `combined` **104/104**, `polygon` **82/82** (`/tmp/follow-me-sitl-jww9m43y/report.json`), `dynamic_rtl` **106/106** (`/tmp/follow-me-sitl-xtuct8y5/report.json`), and both SIGTERM tests; `pgrep -a arducopter` empty.
- **Website, docs & offline gates:** added read-only `#sitl-safety-matrix` to `site/index.html`; updated stale docs (`docs/simulation.md`, `docs/camera.md`, `docs/build-plan.md`); recorded Decision D32 in `docs/decisions.md`; synced `docs/sitl-bridge.md`, `docs/safety.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/project-context.md`, `docs/history.md`, and `README.md`. Offline pytest **1010 passed, 10 skipped**; Node JS **37 passed, 0 failed**; `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check`, and `git diff --check` passed; `follow_me.website` built `68` files; offline headless Chromium (`chromium-1247`) verified `_site/index.html` across 4 desktop/mobile light/dark viewports (zero console/page errors, zero external requests, zero viewport overflow). All 33 directly pinned files remain byte-identical.
- **Not claimed:** PX4, other ArduPilot versions/tags, MAVLink signing, exclusion/multi-polygon fences, real receiver/bench kill, hardware/HITL, real wind/battery dynamics, real flight, or human review. Local branch commit only; no push, tag, PR, or `origin/main` change.

## 2026-12-13 sitl-security-001 plan (`agy/sitl-security-001`)

- **Scope:** stacked Wave 3 branch `agy/sitl-security-001` off `agy/sitl-mission-001` (`ce0e33a`), keeping `origin/main` and all 33 directly SHA-256-pinned files byte-identical. Local commit only; no push, tag, PR, or merge until coordinator verification.
- **Empirical `/tmp` `Copter-4.6.3` probe (completed before code edits):** confirmed `SETUP_SIGNING` on serial1 activates MAVLink 2 SHA-256-48 signing across channels (`link_id=1`, `+60 s` timestamp jump, `147/147` verified), causes `Copter-4.6.3` to reject unsigned `COMMAND_LONG(RTL)` on serial1 while accepting signed `COMMAND_LONG(RTL)` with signed `COMMAND_ACK`, rejects armed `SETUP_SIGNING` with signed `STATUSTEXT` `"ERROR: Won't setup signing when armed"`, and accepts an 8-item `MAV_MISSION_TYPE_FENCE` upload (`4` inclusion + `4` exclusion vertices) breaching on interior exclusion entry (`breach_type=3`, `breach_mitigation=1`, `"Polygon fence breached"`).
- **Pure-stdlib MAVLink 2 signing, 12-message subset & deeper link stats (`src/follow_me/sitl_bridge.py`, `tests/test_sitl_bridge.py`):**
  - Extend the pure-stdlib subset from 10 to 12 messages: `STATUSTEXT` (ID 253, `CRC_EXTRA=83`, `<B50sHB`, 54B) with read-only source-gated `StatusText` history (`last_status_text()`, `status_texts()`) and `SETUP_SIGNING` (ID 256, `CRC_EXTRA=71`, `<QBB32s`, 42B).
  - Add pure-stdlib opt-in `MavlinkSigning` (SHA-256-48 with `hashlib.sha256` + `hmac.compare_digest`, `SignatureError(FrameError)`, `signing_timestamp_now()`, `derive_link()`, monotonic per-`(link_id, sysid, compid)` replay protection, MAC verified BEFORE timestamp mutation to prevent unauthenticated timestamp-poisoning DoS, fail-closed `allow_unsigned=False` by default, redacted `repr`, all-zero key rejection) while leaving default unsigned (`signing=None`) behavior 100% unchanged.
  - Add `MavlinkAdapter.setup_signing(...)`, `signing_active`, `signature_error_count`/`last_signature_error`, `frames_signed_verified`, `frames_signed_sent`, `frames_seq_restarts`, `seq_gap_events`, `seq_gap_frames`, and optional `signing` / `set_signing()` on `AltitudeRefreshTransport` (signing synthetic `ALTITUDE` on its dedicated `link_id` and verifying diagnostics read-only without advancing the adapter's replay window).
- **Software exclusion polygons (`src/follow_me/safety_supervisor.py`, `tests/test_safety_supervisor.py`):**
  - Add opt-in `exclusion_polygons_en: tuple[tuple[tuple[float, float], ...], ...] = ()` to `SafetyEnvelope` with simple-polygon validation, exact ray-splitting `_max_safe_exclusion_distance` / `segment_outside_polygon` (handling convex and concave exclusion zones, chord tunneling, edge grazing, boundary recovery, and multiple zones in both step-aware and lookahead modes), reporting `"geofence_exclusion"` while keeping all existing default/inclusion callers unchanged.
- **Additive live SITL gates (`tools/sitl_bridge_live_harness.py`, `tests/test_sitl_bridge_live.py`):**
  - Leave all 8 existing scenarios (`default`, `fence`, `altitude`, `rc_loss`, `gcs_loss`, `combined`, `polygon`, `dynamic_rtl`) and their parameters and check counts untouched.
  - Add `--scenario exclusion`: uploads 4-vertex outer inclusion square `[-40, +40] m` (`5001`) + 4-vertex interior exclusion polygon `[-10, +10] x [+12, +24] m` (`5002`), proves a temporary software exclusion-polygon clamp (`"geofence_exclusion"`), then flies northbound into the interior exclusion box with the main supervisor out of range while staying strictly inside the outer inclusion square, verifying direct `MavlinkAdapter` `FENCE_STATUS`, `STATUSTEXT`, `SYS_STATUS`, component-1 RTL, return outside exclusion, breach clearing, and zero post-fresh framing errors.
  - Add `--scenario signed_rtl`: provisions MAVLink 2 signing over serial1 via `MavlinkAdapter.setup_signing(...)` (`allow_unsigned=False`), verifies bidirectional SHA-256-48 signed telemetry and commands, proves fail-closed rejection of injected unsigned/tampered/replayed frames (without timestamp poisoning), proves `Copter-4.6.3` rejects unsigned `COMMAND_LONG(RTL)` on serial1 and rejects armed `SETUP_SIGNING` via signed serial1 `STATUSTEXT`, exercises live multi-sensor signed follow (`phone_gnss` + `tag_gnss` + `range_only` BLE/ToF consistency + `close_approach_camera_gate_m`), and completes signed `COMMAND_LONG(RTL)` -> signed `COMMAND_ACK` -> non-GUIDED suppression -> touchdown -> signed `"Disarming motors"` `STATUSTEXT` -> persistent auto-disarm.
- **Website & docs sync:** update `site/index.html` (`#sitl-safety-matrix` + Gate 3 summary to 10 scenarios) and `tests/test_website.py`; record Decision D33 in `docs/decisions.md`; sync `docs/sitl-bridge.md`, `docs/safety.md`, `docs/build-plan.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/project-context.md`, `docs/history.md`, `docs/progress.md`, `docs/references.md`, and `README.md`.
- **Verification:** full offline pytest, JS tests, `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check`, 2 consecutive standalone runs each of `--scenario exclusion` and `--scenario signed_rtl`, full 12-test `FOLLOW_ME_SITL=1` live wrapper suite, zero surviving `arducopter` processes, website build + offline headless Chromium verification of `_site/index.html`, `secrets-guard`, `git diff --check`, and byte-identical pin check.

## 2026-12-13 sitl-security-001 result (`agy/sitl-security-001`, agent-run)

- **Bridge signing, 12-message subset & software exclusion polygons (`src/follow_me/sitl_bridge.py` SHA-256 `ff014185c9c2e1ec87f975c8a685c0091c51bc8043257dbfcabc1fbf955e86e9`; `src/follow_me/safety_supervisor.py` SHA-256 `570d5d459d90a9b63889f9bf095bce05721d07575388ac98c2c313c4df5d5c60`):**
  - Extended the pure-stdlib MAVLink 2 subset from 10 to 12 messages (`STATUSTEXT` ID 253 `<B50sHB` 54B `CRC_EXTRA=83`, `SETUP_SIGNING` ID 256 `<QBB32s` 42B `CRC_EXTRA=71`) with byte-exact `pymavlink==2.4.50` parity.
  - Added pure-stdlib opt-in MAVLink 2 SHA-256-48 signing (`MavlinkSigning`, `SignatureError(FrameError)`, `signing_timestamp_now()`, `derive_link()`, `MavlinkAdapter.setup_signing()`, `AltitudeRefreshTransport.set_signing()`), verifying MAC via `hmac.compare_digest` before updating per-`(link_id, sysid, compid)` replay timestamps (avoiding unauthenticated future-timestamp replay-window DoS), rejecting unsigned frames fail-closed by default (`allow_unsigned=False`), rejecting all-zero keys, redacting `repr`, and splitting `decode_error_count == unknown_msgid_count + framing_error_count + signature_error_count` while keeping default unsigned behavior (`signing=None`) 100% unchanged.
  - Adversarial review hardening: added private `_inbound_stream_timestamps` replay tracking on `AltitudeRefreshTransport` (blocking replay-to-synthetic-`ALTITUDE` laundering even when sharing a `MavlinkSigning` object with `MavlinkAdapter`), guarded `AltitudeRefreshTransport` against non-finite `LOCAL_POSITION_NED` `z`/velocity values (preventing `-inf` crashes and `NaN` zeroing), deferred `outbound_msg_counts` until inner `send()` succeeds, enforced strict bounds validation on `verify_frame`/`commit_frame`, raised `SignatureError` on 48-bit timestamp exhaustion in `derive_link`/`setup_signing_payload`/`setup_signing`, synced explicit `initial_timestamp` when `send_setup=False`, preserved `_seq` on `no peer yet` `MavlinkError`, and separated tuple vs vertex-count error messages in `SafetyEnvelope._validate_polygon`.
  - Added read-only source-gated `StatusText` (`last_status_text()`, bounded 64-entry `status_texts()`) and deeper sequence counters (`frames_seq_restarts`, `seq_gap_events`, `seq_gap_frames`).
  - Added opt-in `SafetyEnvelope.exclusion_polygons_en` with shared simple-polygon validation and exact ray-split `"geofence_exclusion"` clamping across step-aware and lookahead paths.
- **Harness & live SITL evidence (`tools/sitl_bridge_live_harness.py` SHA-256 `1a6eda22b21437c400bcfa866c0ccd0d488a13c23b713097b020bc415e224fba`; setup unchanged `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`; pinned `Copter-4.6.3` / `pymavlink==2.4.50`):**
  - First dev live run of `--scenario signed_rtl` surfaced two real protocol/harness insights fixed without weakening checks: (1) unsigned `(255, 190)` `GcsHeartbeat` frames on serial0 were forwarded unsigned by ArduPilot onto serial1; enabling matching signed `link_id=3` on `master` (with thread-safe send locking) alongside serial1 `link_id=2` made both channels cryptographically signed end-to-end; (2) jumping the rider from `14 m` to `8 m` on the same Kalman `RiderTracker` induced a negative velocity transient; replacing Phase 4b with a paired counter-factual probe on the live pose (`ungated.forward > 0` vs `gated.forward == 0.0` + signed outbound `vx == 0.0`) proved the close-approach camera gate deterministically. Adversarial review further hardened `GcsHeartbeat.pause()` with a `_send_lock` (eliminating sleep-based races), restored `master.mav.send` on setup failure, moved `adapter_a._seq` and `sent_log` marks under `runner.lock`, and asserted dual transport + adapter rejection on Negative Proof 3.
  - Standalone `--scenario exclusion` (2 consecutive passes, **86 of 86** each): `/tmp/fm-exclusion-review1.json` (`64.97 s`, SHA-256 `f8914fcd55fc5861cfe40899296b233118a2c46a0b52f9c78fd1b491de6cc6e1`, peak `12.861 m`, `max_abs_coord=14.548 m < 35 m`, return `2.116 m`, final `[-1.357, 10.659]`, `FENCE_STATUS=125`, `SYS_STATUS=125` at `12.6 V`, `STATUSTEXT=28`, `framing_startup=3`, `framing_delta=0`) and `/tmp/fm-exclusion-review2.json` (`64.99 s`, SHA-256 `ac4e12403e888b3dca6d16f3d6984237fa4fa0b9eba2f9a27c85c627cccf1046`, peak `12.861 m`, `max_abs_coord=14.545 m`, return `2.485 m`, final `[-1.316, 10.292]`, `FENCE_STATUS=125`, `SYS_STATUS=125`, `STATUSTEXT=28`).
  - Standalone `--scenario signed_rtl` (2 consecutive passes, **111 of 111** each): `/tmp/fm-signed-rtl-review1.json` (`88.95 s`, SHA-256 `c1f91701cf727f8469e074559a279b0eecdc787cc675d4fc4561a737543be5d6`, verified `1636`, sent `208`, `sig_errors_transition=14`, `signature_errors_delta=3`, follow `2.079 m`, close gate `0.1835 -> 0.0`, signed `COMMAND_ACK` `0.25 s`, RTL `0.2503 s`, `SIM Hit ground at 0.497212 m/s`, auto-disarm `17.0005 s` at `0.0 m` alt / `0.013 m` home, `framing_startup=3`, `framing_delta=0`) and `/tmp/fm-signed-rtl-review2.json` (`88.89 s`, SHA-256 `1cf56ac7e5642b375346257d062cab92b22cc41e73cf675a43816fe221f44d98`, verified `1635`, sent `207`, `sig_errors_transition=14`, `signature_errors_delta=3`, follow `2.082 m`, close gate `0.1832 -> 0.0`, signed `COMMAND_ACK` `0.2501 s`, RTL `0.2512 s`, `SIM Hit ground at 0.497305 m/s`, auto-disarm `16.7505 s` at `-0.012 m` alt / `0.013 m` home).
  - Full opt-in live wrapper (`FOLLOW_ME_SITL=1`): **12 of 12 passed in 769.40 s** — unchanged `default` **90/90**, `fence` **71/71**, `altitude` **71/71**, `rc_loss` **74/74**, `gcs_loss` **71/71**, `combined` **104/104**, `polygon` **82/82**, `dynamic_rtl` **106/106**, `exclusion` **86/86** (`/tmp/follow-me-sitl-nb54508v/report.json`), `signed_rtl` **111/111** (`/tmp/follow-me-sitl-pygiytgl/report.json`), plus both SIGTERM tests; `pgrep -a arducopter` empty.
- **Website, docs & offline gates:** updated `site/index.html` (`#sitl-safety-matrix` + Gate 3 to 10 scenarios) and `tests/test_website.py`; recorded Decision D33 in `docs/decisions.md`; removed duplicate Wave 3 section in `docs/sitl-bridge.md` and stale Wave 2 wording in `docs/project-context.md`; synced `docs/safety.md`, `docs/build-plan.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/history.md`, `docs/references.md`, and `README.md`. Offline pytest **1109 passed, 12 skipped**; Node JS **37 passed, 0 failed**; `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check`, and `git diff --check` passed; `follow_me.website` built `68` files; offline headless Chromium (`chromium-1247`) verified `_site/index.html` across 4 desktop/mobile light/dark viewports (`28` loopback GETs, zero console/page errors, zero external requests, zero overflow). All 33+ directly pinned files remain byte-identical.
- **Not claimed:** PX4, other ArduPilot versions/tags, hardware key storage/provisioning security, real receiver/bench kill, hardware/HITL, real wind/battery dynamics, real flight, or human review. Local branch commit only; no push, tag, PR, or `origin/main` change.

## 2026-12-13 sitl-resilience-001 plan (`agy/sitl-resilience-001`)

- **Scope:** stacked Wave 4 branch `agy/sitl-resilience-001` off `agy/sitl-security-001` (`faadd08`), keeping `origin/main` and all pinned files byte-identical. Local commit only; no push, tag, PR, or merge until coordinator verification.
- **Empirical `/tmp` `Copter-4.6.3` probes (completed before code edits):**
  - Probe 1 confirmed `SR1_POSITION`/`SR1_EXT_STAT` stream `GPS_RAW_INT` (ID 24, payload lengths `24`/`40` <= 52B) and `GLOBAL_POSITION_INT` (ID 33, payload lengths `2`/`25`/`28` <= 28B); serial1 `COMMAND_LONG(MAV_CMD_SET_MESSAGE_INTERVAL=511, 245, 500000)` returns `COMMAND_ACK(511, 0, target=1/190)` and streams 2B `EXTENDED_SYS_STATE` (ID 245, `ON_GROUND=1 -> TAKEOFF=3 -> IN_AIR=2`); and `SIM_GPS_DISABLE 1` drops `GPS_RAW_INT.fix_type` from `6` to `1` in `0.46 s` (~7.6 s ahead of Copter's EKF failsafe), followed by `EKF Failsafe: changed to LAND Mode` (mode `9`) at `8.1 s`, `EXTENDED_SYS_STATE` `IN_AIR(2) -> LANDING(4) -> ON_GROUND(1)`, `SIM Hit ground`, `Disarming motors`, and auto-disarm at `25.01 s`.
  - Probe 2 confirmed `FENCE_ACTION 4` (`BRAKE`) switches to mode `17` on a 15 m circle breach (`FENCE_STATUS` breach `status=1, type=3`), serial1 `COMMAND_LONG(MAV_CMD_DO_SET_MODE=176, 1, 4)` returns `COMMAND_ACK(176, 0, target=1/190)` and recovers cleanly to `GUIDED (4)` with `"Fence breach cleared"` in `2.02 s`, and two-tier battery failsafe (`BATT_FS_LOW_ACT 2` `RTL` at `10.8 V` + `BATT_FS_CRT_ACT 1` `LAND` at `10.0 V`) transitions `GUIDED(4) -> RTL(6)` at `10.40 V`, escalates `RTL(6) -> LAND(9)` at `9.60 V`, tracks `EXTENDED_SYS_STATE` `IN_AIR(2) -> LANDING(4) -> ON_GROUND(1)`, hits ground, and auto-disarms.
- **Pure-stdlib MAVLink 2 bridge expansion & link-impairment aid (`src/follow_me/sitl_bridge.py`, `tests/test_sitl_bridge.py`):**
  - Extend D33's 12-message subset to 15 common messages with byte-exact `pymavlink==2.4.50` parity: `GPS_RAW_INT` (ID 24, `CRC_EXTRA=24`, `<QiiiHHHHBBiIIIIH`, 52B full layout), `GLOBAL_POSITION_INT` (ID 33, `CRC_EXTRA=104`, `<IiiiihhhH`, 28B), and `EXTENDED_SYS_STATE` (ID 245, `CRC_EXTRA=130`, `<BB`, 2B), exposing read-only source-gated `GpsRaw` (`gps_raw()`, `gps_raw_fresh()`, `has_3d_fix`), `GlobalPosition` (`global_position()`, `global_position_fresh()`, `drone_pose()` returning `companion.DronePose`), and `ExtendedSysState` (`extended_sys_state()`, `extended_sys_state_fresh()`) without altering default freshness, kill, or supervisor semantics.
  - Add opt-in outbound `COMMAND_LONG` primitives on `MavlinkAdapter`: `request_land()` (`MAV_CMD_NAV_LAND=21`), `request_mode()` (`MAV_CMD_DO_SET_MODE=176`), and `request_message_interval()` (`MAV_CMD_SET_MESSAGE_INTERVAL=511`), sharing a unified `_send_command_long` helper and preserving `_seq` on `no peer yet` `MavlinkError`.
  - Add pure-stdlib deterministic `LinkImpairmentTransport` (test/SITL aid) supporting seeded inbound/outbound packet drop, inbound reordering, and timed RF blackout intervals with full counters while respecting `max_datagrams` and transport delegation.
- **Opt-in `SafetySupervisor` fail-closed health & LAND escalation (`src/follow_me/safety_supervisor.py`, `tests/test_safety_supervisor.py`):**
  - Add opt-in keyword-only flags (all off/default-compatible): `escalate_action="rtl"|"land"`, `require_gps_3d_fix=False`, `escalate_on_gps_loss=False` (latching single-shot `request_land()`, never RTL), and `min_battery_voltage_v=None` (`"battery_low"` / `"battery_telemetry_stale"`), while keeping manual kill highest-priority and default callers 100% unchanged.
- **Additive live SITL gates (`tools/sitl_bridge_live_harness.py`, `tests/test_sitl_bridge_live.py`):**
  - Leave all 10 existing scenarios (`default`, `fence`, `altitude`, `rc_loss`, `gcs_loss`, `combined`, `polygon`, `dynamic_rtl`, `exclusion`, `signed_rtl`) and their parameters and check counts untouched.
  - Add `--scenario gnss_land`: live `EXTENDED_SYS_STATE` stream request via `request_message_interval()`, live `GLOBAL_POSITION_INT` -> `adapter.drone_pose()` -> `companion_estimate()` + `places.active_places()` / `combined_attention()` follow, `SIM_GPS_DISABLE 1` caught early by `SafetySupervisor(require_gps_3d_fix=True)` (`"gps_no_3d_fix"`), followed by autopilot `FS_EKF_ACTION 1` (`LAND`), `EXTENDED_SYS_STATE` `IN_AIR -> LANDING -> ON_GROUND`, touchdown, and persistent auto-disarm.
  - Add `--scenario link_recovery`: signed MAVLink 2 link over `LinkImpairmentTransport` exercising deterministic packet loss + reordering + 0.8 s burst fade during signed follow, circle fence `FENCE_ACTION 4` (`BRAKE`, mode `17`) + controlled recovery back to `GUIDED (4)` via signed `adapter.request_mode(4)` and breach clear, two-tier battery failsafe (`LOW -> RTL (6)`, `CRITICAL -> LAND (9)`) with `SafetySupervisor(min_battery_voltage_v=10.6)` check, `EXTENDED_SYS_STATE` landing/auto-disarm, and transport-layer 2.6 s RF blackout proving fail-closed `telemetry_stale` kill & recovery without `SIGSTOP`.
- **Website & docs sync:** update `site/index.html` (`#sitl-safety-matrix` + Gate 3 to 12 scenarios) and `tests/test_website.py`; record Decision D34 in `docs/decisions.md`; sync `docs/sitl-bridge.md`, `docs/safety.md`, `docs/build-plan.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/project-context.md`, `docs/history.md`, `docs/progress.md`, `docs/references.md`, and `README.md`.
- **Verification:** full offline pytest, JS tests, `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check`, 2 consecutive standalone runs each of `--scenario gnss_land` and `--scenario link_recovery`, full 14-test `FOLLOW_ME_SITL=1` live wrapper suite, zero surviving `arducopter` processes, website build + offline headless Chromium verification of `_site/index.html`, `git diff --check`, and byte-identical pin check.

## 2026-12-13 sitl-resilience-001 result (`agy/sitl-resilience-001`)

- **Bridge & supervisor (`src/follow_me/sitl_bridge.py` SHA-256 `93052aced9d74bf0349ff3b836df3fc49f73a4c0d5436bbeafeba5490cbf730d`; `src/follow_me/safety_supervisor.py` SHA-256 `df55234a6bbdb5b643917de005f663b2544127b237d9d7052ebcf3b49bdf0579`):**
  - Extended pure-stdlib MAVLink 2 subset from 12 to 15 messages (`GPS_RAW_INT` ID 24 `<QiiiHHHHBBiIIIIH` 52B `CRC_EXTRA=24`, `GLOBAL_POSITION_INT` ID 33 `<IiiiihhhH` 28B `CRC_EXTRA=104`, `EXTENDED_SYS_STATE` ID 245 `<BB` 2B `CRC_EXTRA=130`) with verified byte-exact `pymavlink==2.4.50` parity (including `MAV_CMD_NAV_LAND=21`, `MAV_CMD_DO_SET_MODE=176`, `MAV_CMD_SET_MESSAGE_INTERVAL=511`).
  - Added read-only source-gated `GpsRaw`, `GlobalPosition` (with fail-closed `> 36000` centidegree rejection on `cog_deg`/`hdg_deg`), fail-closed `drone_pose(now=..., require_gps_3d_fix=...)` (with dedicated `_attitude_yaw_deg` preservation and opt-in GPS 3D-fix gating against Null-Island/no-fix frames), and `ExtendedSysState`; added opt-in `request_land()`, `request_mode()`, and `request_message_interval()` sharing `_send_command_long()` with float32-exact integer bounds and `_seq` preservation on `no peer yet`.
  - Added pure-stdlib deterministic `LinkImpairmentTransport` (seeded drops, reordering, timed blackouts draining UDP buffers and clearing delayed queues, pure side-effect-free `blackout_active(now=...)`, atomic partial `set_impairment()`, closed/overflow guards, strict `max_datagrams` cap, `no_peer`/`closed` delegation, finite clock validation).
  - Added opt-in `SafetySupervisor` flags (`escalate_action="rtl"|"land"` with `land_requested` reflecting both mission-LAND and GPS-loss-LAND latches, `require_gps_3d_fix` with strict `is True` check, `escalate_on_gps_loss`, `min_battery_voltage_v` with fail-closed non-numeric guard, `reset_escalation()`); adversarial review caught and fixed `blackout_active(now=...)` state mutation, `set_impairment()` partial-update TOCTOU, `send()` closed-inner-transport swallowing, `start_blackout()` overflow/closed guards, `land_requested` reporting `False` under `escalate_action="land"`, non-numeric `voltage_battery_v` `TypeError`, out-of-range centidegree wrapping, and `load_harness()` test-suite runtime bloat.
- **Harness & live SITL evidence (`tools/sitl_bridge_live_harness.py` SHA-256 `464a6eb344526eb1f10130014e25209a2de6404b145d4d868f0483abb57fa7e4`; setup unchanged `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`; pinned `Copter-4.6.3` / `pymavlink==2.4.50`):**
  - Bring-up & adversarial review hardened both scenarios without weakening checks: (1) aligned both short and long blackouts to a fresh `HEARTBEAT` edge (`long_blackout_stale_s = 2.0066–2.0076 s`) and used `stale_after_s=4.5 s` only during Phase 2's 15%-drop/5%-reorder follow (because 1 Hz `HEARTBEAT` has zero single-drop margin at `2.0 s`), restoring `2.0 s` in `finally:`; (2) replaced `gnss_land`'s synthetic `filter()` probe with a real live `step_adapter()` non-GUIDED suppression check and added `gnss_land_drone_pose_gated_on_loss`; (3) added live signed `MavlinkAdapter.request_land()` verification (`COMMAND_ACK(21, 0, target=1/190)` in `~0.050 s` -> `LAND (9)` -> `GUIDED (4)` restore) inside `link_recovery`, tightened ACK target/timestamp checks, moved shared counter reads/writes under `runner.lock`, and verified Phase 5 blackout via public `SafeCommand` instead of private `_kill_cause`. A standalone live probe on `Copter-4.6.3` also confirmed `SafetySupervisor(require_gps_3d_fix=True, escalate_on_gps_loss=True)` sending single-shot `request_land()` on `SIM_GPS_DISABLE 1` (`ACK + LAND` at `1.009 s`, auto-disarm `13.787 s`).
  - Standalone `--scenario gnss_land` (2 consecutive passes, **108 of 108** each): `/tmp/fm-gnss-land-review1.json` (`89.13 s`, SHA-256 `5d5d4ecbbab2d15e74687cb1ca1cc31558a680005beac261da420c776e426bec`, `GPS_RAW_INT=173`, `GLOBAL_POSITION_INT=865`, `EXTENDED_SYS_STATE=88`, `place_camera_weight=0.2`, `follow=2.037 m`, `gps_loss=0.7563 s`, `ekf_land=8.2600 s`, `post_loss_nonzero=0`, `final_alt=0.012 m`, `auto_disarm=25.2572 s`, `framing_delta=0`) and `/tmp/fm-gnss-land-review2.json` (`88.85 s`, SHA-256 `9a05717788ed3c4ad7514a40240e009c72799ef3d7ee21402176edcdff8cbdcd`, `follow=2.104 m`, `gps_loss=0.7550 s`, `ekf_land=8.2560 s`, `final_alt=0.004 m`, `auto_disarm=25.2556 s`).
  - Standalone `--scenario link_recovery` (2 consecutive passes, **119 of 119** each): `/tmp/fm-link-recovery-review1.json` (`98.33 s`, SHA-256 `c33e54602ee63aafcf407cf51c19beca878445118b5e3b58809a5ea8144bf1b4`, `verified=2547`, `sent=194`, `follow=2.002 m`, `in_drop=37`, `out_drop=4`, `reord=14`, `reordered_sig_errors=12`, `seq_gap_events=80`, `short_bo=47`, `mode_ack=0.2506 s`, `signed_land_ack=0.0503 s`, `batt_low_rtl=1.1277 s`, `batt_crt_land=1.1655 s`, `auto_disarm=18.4938 s`, `long_bo_stale=2.0066 s`, `framing_delta=0`) and `/tmp/fm-link-recovery-review2.json` (`99.34 s`, SHA-256 `484e8b81264397cfad088301f50b816cf51cde820d754ffad603a4f573cb053a`, `verified=2597`, `sent=195`, `follow=2.143 m`, `in_drop=40`, `out_drop=4`, `reord=13`, `reordered_sig_errors=10`, `seq_gap_events=89`, `short_bo=52`, `mode_ack=0.2513 s`, `signed_land_ack=0.0504 s`, `batt_low_rtl=1.1363 s`, `batt_crt_land=1.1300 s`, `auto_disarm=18.7054 s`, `long_bo_stale=2.0076 s`).
  - Full opt-in live wrapper (`FOLLOW_ME_SITL=1`): **14 of 14 passed in 971.55 s** — unchanged `default` **90/90**, `fence` **71/71**, `altitude` **71/71**, `rc_loss` **74/74**, `gcs_loss` **71/71**, `combined` **104/104**, `polygon` **82/82**, `dynamic_rtl` **106/106**, `exclusion` **86/86**, `signed_rtl` **111/111**, `gnss_land` **108/108** (`/tmp/follow-me-sitl-r7ks9xex/report.json`), `link_recovery` **119/119** (`/tmp/follow-me-sitl-ro28ak0i/report.json`), plus both SIGTERM tests; `pgrep -a arducopter` empty.
- **Website, docs & offline gates:** updated `site/index.html` (`#sitl-safety-matrix` + Gate 3 to 12 scenarios) and `tests/test_website.py`; recorded Decision D34 in `docs/decisions.md`; fixed stale ten-scenarios wording in `docs/project-context.md`; synced `docs/sitl-bridge.md`, `docs/safety.md`, `docs/build-plan.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/history.md`, `docs/references.md`, and `README.md`. Offline pytest **1217 passed, 14 skipped**; Node JS **37 passed, 0 failed**; `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check`, and `git diff --check` passed; `follow_me.website` built `68` files; offline headless Chromium verified `_site/index.html` across 4 desktop/mobile light/dark viewports (`28` loopback GETs, `13` matrix rows, zero console/page errors, zero external requests, zero overflow). All pinned files remain byte-identical.
- **Not claimed:** PX4, other ArduPilot versions/tags, hardware key storage/provisioning security, real RF/GPS/IMU hardware, real receiver/bench kill, hardware/HITL, real wind/battery dynamics, real flight, or human review. Local branch commit only; no push, tag, PR, or `origin/main` change.

## 2026-12-14 sitl-avoidance-001 plan (`agy/sitl-avoidance-001`)

- **Scope:** stacked Wave 5 branch `agy/sitl-avoidance-001` off `agy/sitl-resilience-001` (`e844886`), keeping `origin/main` and all pinned files byte-identical. Local commit only; no push, tag, PR, or merge until coordinator verification.
- **Empirical `/tmp` `Copter-4.6.3` probes (completed before code edits):**
  - Probe A/A2 confirmed `PRX1_TYPE=2` (MAVLink proximity) + `AVOID_ENABLE=2` + `AVOID_MARGIN=4.0` + `AVOID_BEHAVE=1` rejects checked arming (`result=4`, `"Arm: PRX1: No Data"`) before `OBSTACLE_DISTANCE` streams and accepts checked arming (`result=0`) once clear `OBSTACLE_DISTANCE` (ID 330, 72 bins, `MAV_FRAME_BODY_FRD=12`) streams; `RNGFND1_TYPE=100` streams `DISTANCE_SENSOR` (ID 132, 13B zero-trimmed, orientation `25` downward) tracking hover (`4.99 m`) and climb (`8.21 m`); `MAV_CMD_REQUEST_MESSAGE` (512) for `HOME_POSITION` (ID 242, 56B zero-trimmed) returns serial1 `COMMAND_ACK(512, 0, target=1/190)` + `HOME_POSITION`; streaming a virtual wall at `10.0 m` via `OBSTACLE_DISTANCE` stops/backs off the drone (`max_x=7.20 m`, settled `5.87 m`) under full forward velocity commands; and clearing the wall resumes flight across a `15 m` `FENCE_ACTION=0` (Report Only) circle fence emitting `FENCE_STATUS(breach_status=1, breach_type=3, breach_count=1)` while staying in `GUIDED (4)`.
  - Probe B confirmed disarmed MAVLink 2 cryptographic key rotation (`key_a -> key_b` via `SETUP_SIGNING(key_b)` signed under `key_a`): `Copter-4.6.3` immediately transitions to `key_b`, rejects commands signed with retired `key_a`, and accepts commands signed with active `key_b`.
- **Pure-stdlib MAVLink 2 bridge expansion (`src/follow_me/sitl_bridge.py`, `tests/test_sitl_bridge.py`):**
  - Add fixed-length array-field support to `_MessageDef` / `_coerce_fields` / `decode_frame` and extend D34's 15-message subset to 18 common messages with byte-exact `pymavlink==2.4.50` parity: `DISTANCE_SENSOR` (ID 132, `CRC_EXTRA=85`, `<IHHHBBBBff4fB`, 39B), `HOME_POSITION` (ID 242, `CRC_EXTRA=104`, `<iiifff4ffffQ`, 60B), and `OBSTACLE_DISTANCE` (ID 330, `CRC_EXTRA=23`, `<Q72HHHBBffB`, 167B).
  - Expose read-only source-gated `AttitudeState` (`attitude()`, `attitude_state_fresh()`, `max_tilt_deg` from already-decoded `ATTITUDE`), `DistanceSensor` (`distance_sensor()`, `distance_sensor_fresh()`, `distance_sensors()`, fail-closed `downward_range_m()` / `forward_obstacle_m()`), `HomePosition` (`home_position()`, `home_position_fresh()`), and `SysStatus.sensor_healthy(bit)` (`MAV_SYS_STATUS_SENSOR_PROXIMITY=0x4000000`) without altering default freshness, kill, or supervisor semantics.
  - Add opt-in outbound `MavlinkAdapter.request_message()` (`MAV_CMD_REQUEST_MESSAGE=512`) and `MavlinkAdapter.send_obstacle_distance()` (signing-aware, `_seq`-preserving on `no peer yet`).
- **Opt-in `SafetySupervisor` obstacle, clearance, fence-breach & tilt gates (`src/follow_me/safety_supervisor.py`, `tests/test_safety_supervisor.py`):**
  - Add opt-in keyword-only flags (all off/default-compatible, manual kill always highest priority): `suppress_on_fence_breach=False` (`"autopilot_fence_breach"` / `"fence_status_stale"`), `min_obstacle_distance_m=None` (proportional forward-only `"obstacle_proximity"` braking while permitting backing away, turning, and climb), `min_ground_clearance_m=None` (proportional downward-only `"ground_clearance_floor"` / fail-closed `"ground_clearance_stale"` while permitting climb), and `max_tilt_deg=None` (`"excessive_tilt"` / `"attitude_telemetry_stale"`).
- **Additive live SITL gates (`tools/sitl_bridge_live_harness.py`, `tests/test_sitl_bridge_live.py`):**
  - Leave all 12 existing scenarios (`default`, `fence`, `altitude`, `rc_loss`, `gcs_loss`, `combined`, `polygon`, `dynamic_rtl`, `exclusion`, `signed_rtl`, `gnss_land`, `link_recovery`) and their parameters and check counts untouched.
  - Add `--scenario avoidance`: live `HOME_POSITION` via `request_message(242)`, `PRX1_TYPE=2` negative/positive checked arming + `SYS_STATUS` proximity health bit, live downward `DISTANCE_SENSOR` AGL tracking across 3D climb/descent + `min_ground_clearance_m` floor clamp probe, autopilot-enforced `OBSTACLE_DISTANCE` (ID 330) + `AVOID_ENABLE=2` braking short of a virtual wall + software `min_obstacle_distance_m` clamp probe, wall-clear resumption across `FENCE_ACTION=0` Report-Only fence + live `SafetySupervisor(suppress_on_fence_breach=True)` fail-closed clamping while staying in `GUIDED`, and RTL return/breach-clear/touchdown/auto-disarm.
  - Add `--scenario gps_land_escalation`: disarmed MAVLink 2 key rotation (`key_a -> key_b` revoking `key_a` on both adapter and autopilot + signed `request_message(242)` `HOME_POSITION` proof), live camera-in-the-loop (`camera_estimate`) + `WeatherReport` attention weighting + bystander false-positive camera outlier rejection, live `SafetySupervisor(require_gps_3d_fix=True, escalate_on_gps_loss=True)` sending single-shot signed `request_land()` ahead of EKF failsafe through `EXTENDED_SYS_STATE` touchdown/auto-disarm, and live manual RC-kill priority overriding active LAND escalation.
- **Website & docs sync:** update `site/index.html` (`#sitl-safety-matrix` + Gate 3 to 14 scenarios) and `tests/test_website.py`; record Decision D35 in `docs/decisions.md`; sync `docs/sitl-bridge.md`, `docs/safety.md`, `docs/build-plan.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/project-context.md`, `docs/history.md`, `docs/progress.md`, `docs/references.md`, and `README.md`.
- **Verification:** full offline pytest, JS tests, `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check`, 2 consecutive standalone runs each of `--scenario avoidance` and `--scenario gps_land_escalation`, full 16-test `FOLLOW_ME_SITL=1` live wrapper suite, zero surviving `arducopter` processes, website build + offline headless Chromium verification of `_site/index.html`, `git diff --check`, unused-import check, and byte-identical pin check.

## 2026-12-14 sitl-avoidance-001 result (`agy/sitl-avoidance-001`)

- **Bridge & supervisor (`src/follow_me/sitl_bridge.py` SHA-256 `f5759649db67de608f593eafb4bd398dec2f2943dfb2b65a2f1b827ba7373220`; `src/follow_me/safety_supervisor.py` SHA-256 `8d89419c9e1082450e1315b907cd9d89809a1336411e381561e57613e3926678`):**
  - Added general fixed-length `array_fields` codec support and extended the pure-stdlib MAVLink 2 subset from 15 to 18 messages (`DISTANCE_SENSOR` ID 132 `<IHHHBBBBff4fB` 39B `CRC_EXTRA=85`, `HOME_POSITION` ID 242 `<iiifff4ffffQ` 60B `CRC_EXTRA=104`, `OBSTACLE_DISTANCE` ID 330 `<Q72HHHBBffB` 167B `CRC_EXTRA=23`) with verified byte-exact `pymavlink==2.4.50` parity. Live bring-up caught that ArduPilot `GCS_MAVLINK::send_home_position()` transmits `q=(NaN, NaN, NaN, NaN)` per MAVLink spec; `HomePosition` maps `NaN` orientation/NED floats to `None` while rejecting `+/-inf` fail-closed.
  - Exposed read-only source-gated `AttitudeState` (`attitude()`, `attitude_state_fresh()`, `max_tilt_deg`, and true 3D `total_tilt_deg`), `DistanceSensor` (`distance_sensor()`, `distance_sensor_fresh()`, `distance_sensors()`, fail-closed `downward_range_m()` / `forward_obstacle_m()`), `HomePosition` (`home_position()`, `home_position_fresh()`), and all-bits `SysStatus.sensor_healthy(bit)` (`MAV_SYS_STATUS_SENSOR_PROXIMITY=0x4000000`), plus opt-in `MavlinkAdapter.request_message()` (`512`) and `send_obstacle_distance()` (`330`, signing-aware, `_seq`-preserving on `no peer yet`, with finite/overflow clock guards).
  - Added opt-in `SafetySupervisor` keyword-only flags (`suppress_on_fence_breach=False`, fail-closed `min_obstacle_distance_m=None`, `min_ground_clearance_m=None`, and 3D `max_tilt_deg=None`, all default off while manual kill remains highest priority).
  - Adversarial review hardening: closed fail-open `min_obstacle_distance_m` gaps (`obstacle_telemetry_stale` on missing/stale/`0xFFFF` forward sensor, `"obstacle_proximity"` on dead-zone `< min_distance` obstacles, conservative `max_distance_cm / 100.0` lower bound on out-of-range-high readings so short-range sensors cannot bypass longer safety margins); added true 3D `AttitudeState.total_tilt_deg` (with `>=180°` anti-wrap guard) used by `SafetySupervisor(max_tilt_deg=...)` so diagonal roll+pitch tilt (e.g. `30°+30° = 41.41°`) is caught; fixed `SysStatus.sensor_healthy()` to require ALL mask bits instead of any single bit; rejected `memoryview` alongside `str`/`bytes`/`bytearray` across all `array_fields` validators; and guarded `send_obstacle_distance()`/`send()` against huge-clock `OverflowError` and `bool` clocks.
- **Harness & live SITL evidence (`tools/sitl_bridge_live_harness.py` SHA-256 `3c8abaa8e7ccbca67d61df77a1d490485fa3399785cf38a0d37f4ef423b206d4`; setup unchanged `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`; pinned `Copter-4.6.3` / `pymavlink==2.4.50`):**
  - Bring-up & adversarial review hardened both new scenarios without weakening checks: (1) required fresh post-request `hp.updated_s >= t_home_req` on `HOME_POSITION` and `last_command_ack(512)` timestamp gating for retired `key_a` command rejection; (2) tightened `avoidance` with `FENCE_MITIGATE_NONE=1`, strict `report_only_left_guided` latching, `rtl_mode_stays_rtl` + `not rtl_mode_exited` + `not adapter_rtl_exited` RTL stability latching, wire `vz < 0` / `vx < 0` checks on climb/back-off probes, locked `obs_before` access, and timestamp-gated adapter `STATUSTEXT`; (3) tightened `gps_land_escalation` by closing the Phase 1 `framing_errors_delta` blind spot (now measured against `framing_errors_before` across the entire run including key rotation), bounding `signature_errors_transition <= 60`, requiring dual transport+adapter rejection on Negative Proof 1, reading `gps_now` after `step_adapter()` to include the exact first post-loss tick in `post_loss_frames`, proving `not ekf_failsafe_seen`, and verifying wire all-zero ID 84 frames plus a fresh `SafetySupervisor(require_gps_3d_fix=True, escalate_on_gps_loss=True)` under live RC kill with zero extra `COMMAND_LONG`.
  - Standalone `--scenario avoidance` (2 consecutive passes, **103 of 103** each): `/tmp/fm-avoidance-harden1.json` (`111.88 s`, SHA-256 `d81bcd6769e7e6ff8e1b018ebee1e42bd1e6dc92503b413b6f40a729232d9ab4`, `home_dist=0.009 m`, neg arm `4` `"Arm: PRX1: No Data"`, pos arm `0`, `hover_rng=4.91 m`, `peak_rng=7.13 m`, `post_descent_rng=5.02 m`, `max_tilt=19.29°`, `obs_frames=109`, `max_along=7.349 m`, `final_along=3.918 m`, `report_only_r=15.047 m`, `rtl_ack=0.1009 s`, `auto_disarm=23.9311 s`, `framing_delta=0`) and `/tmp/fm-avoidance-harden2.json` (`110.86 s`, SHA-256 `01d3c73e9812c0c9e9c6d0e721f6be6016c094edb71c735d9f7529ba42cedee8`, `peak_rng=7.12 m`, `post_descent_rng=5.02 m`, `max_tilt=9.92°`, `max_along=7.198 m`, `final_along=3.794 m`, `report_only_r=15.014 m`, `rtl_ack=0.1013 s`, `auto_disarm=23.1223 s`).
  - Standalone `--scenario gps_land_escalation` (2 consecutive passes, **106 of 106** each): `/tmp/fm-gps-land-esc-harden1.json` (`80.01 s`, SHA-256 `d1c4ceeb6107bdc5d5afc7dc1af4ffa3669938669dc012397927496d7d6bb59e`, `key_a=5`, `key_b=12`, `signed_home=0.009 m`, `clear_cam=1.0`, `rain_wind_cam=0.28`, `follow=2.134 m`, `max_tilt=5.23°`, `gps_loss=0.5056 s`, `signed_land_cmds=1`, `land_ack=0.7567 s`, `land_mode=0.757 s`, `post_loss_nonzero=0`, `auto_disarm=14.0654 s`, `sig_trans=0`, `sig_delta=1`, `framing_delta=0`) and `/tmp/fm-gps-land-esc-harden2.json` (`80.11 s`, SHA-256 `d6169d526ca554ffd86917d132dfa729f343fbcebcee36d69ae18113da9acd1f`, `key_a=8`, `key_b=13`, `signed_home=0.009 m`, `follow=2.134 m`, `max_tilt=6.05°`, `gps_loss=0.7584 s`, `land_ack=1.0095 s`, `land_mode=1.0097 s`, `auto_disarm=14.315 s`, `sig_trans=0`, `sig_delta=1`).
  - Full opt-in live wrapper (`FOLLOW_ME_SITL=1`): **16 of 16 passed in 1148.06 s** — unchanged `default` **90/90**, `fence` **71/71**, `altitude` **71/71**, `rc_loss` **74/74**, `gcs_loss` **71/71**, `combined` **104/104**, `polygon` **82/82**, `dynamic_rtl` **106/106**, `exclusion` **86/86**, `signed_rtl` **111/111**, `gnss_land` **108/108**, `link_recovery` **119/119**, `avoidance` **103/103** (`/tmp/follow-me-sitl-szaua_f8/report.json`), `gps_land_escalation` **106/106** (`/tmp/follow-me-sitl-7_y1zicm/report.json`), plus both SIGTERM tests; `pgrep -a arducopter` empty.
- **Website, docs & offline gates:** updated `site/index.html` (`#sitl-safety-matrix` + Gate 3 to 14 scenarios) and `tests/test_website.py`; recorded Decision D35 in `docs/decisions.md`; synced `docs/sitl-bridge.md`, `docs/safety.md`, `docs/build-plan.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/project-context.md`, `docs/history.md`, `docs/references.md`, and `README.md`. Offline pytest **1345 passed, 16 skipped**; Node JS **37 passed, 0 failed**; `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check`, and `git diff --check` passed; `follow_me.website` built `68` files; offline headless Chromium (`chromium-1247`) verified `_site/index.html` across 4 desktop/mobile light/dark viewports (`28` loopback GETs, `15` matrix rows, zero console/page errors, zero external requests, zero overflow). All pinned files remain byte-identical.
- **Not claimed:** PX4, other ArduPilot versions/tags, hardware key storage/provisioning security, real lidar/rangefinder/camera/RF/GPS/IMU hardware, real receiver/bench kill, hardware/HITL, real wind/battery dynamics, real flight, or human review. Local branch commit only; no push, tag, PR, or `origin/main` change.

## 2026-12-14 sitl-reliable-escalation-001 plan (`agy/sitl-reliable-escalation-001`)

- **Scope:** stacked Wave 6 branch `agy/sitl-reliable-escalation-001` off `agy/sitl-avoidance-001` (`33632fe`), keeping `origin/main` and all 33 directly SHA-256-pinned files byte-identical. Local commit only; no push, tag, PR, or merge until coordinator verification.
- **Empirical `/tmp` `Copter-4.6.3` probe (completed before harness edits):** confirmed `wire_seq_gap_events == 0` and `wire_seq_gap_frames == 0` under 0%-impairment signed live follow while legacy `seq_gap_events == 48` / `seq_gap_frames == 66` matched `unknown_msgid_delta == 66` exactly; confirmed dropping outbound `COMMAND_LONG(20)` attempts `confirmation=0, 1` keeps Copter in `GUIDED (4)` and retry attempt `confirmation=2` returns signed `COMMAND_ACK(20, 0, target=1/190)` and enters `RTL (6)` (`1.084 s`); and confirmed after `GUIDED (4)` recovery, dropping inbound `COMMAND_ACK(21)` under `SIM_GPS_DISABLE 1` transitions Copter to `LAND (9)` and confirms via fresh `autopilot_state().custom_mode == 9` (`attempts=1`, `last_ack_land=None`, auto-disarm `14.025 s`).
- **Bridge protocol hardening (`src/follow_me/sitl_bridge.py`, `tests/test_sitl_bridge.py`):**
  - Harden `MavlinkAdapter._now(now)` so `bool` and non-numeric inputs are rejected before `float()`, raising `MavlinkError("now must be finite")`, and add optional `now: float | None = None` on `send()`, `_send_command_long()`, and all five `request_*` helpers.
  - Add `MAV_RESULT_*` constants (`0..9`), frozen `PendingCommand`, `pending_command()`/`pending_commands()`, timestamp-gated `COMMAND_ACK` correlation (`now >= pending.sent_s`), and `_seq`/`_pending_commands` preservation on `no peer yet` or local `OSError`, keeping `last_command_ack` 100% backward compatible.
  - Add MAVLink 2 multi-chunk `STATUSTEXT` reassembly (`ReassembledStatusText`, `reassembled_status_texts()`, `last_reassembled_status_text()`, `statustext_incomplete_dropped`) accumulating raw 50B chunks per `(sysid, compid, chunk_id)` before a single UTF-8 decode (handling out-of-order chunks and split multi-byte UTF-8 across bytes 49–50 under strict 16-entry / 16-chunk / timeout bounds) while keeping legacy `status_texts()`/`last_status_text()` unchanged.
  - Populate read-only `(msgid, sysid, compid, seq, signed)` metadata on `UnknownMessageError` in `decode_frame()` and add wire-level sequence counters (`wire_seq_gap_events`, `wire_seq_gap_frames`, `wire_frames_seq_restarts`, `wire_frames_duplicate`, `wire_frames_dropped_stale`) updated for decoded frames and eligible `UnknownMessageError` frames (`self._signing is None or exc.signed`, passing accept-ID filters) while keeping legacy `seq_gap_*` unchanged.
- **Opt-in ACK-/mode-confirmed bounded escalation retries (`src/follow_me/safety_supervisor.py`, `tests/test_safety_supervisor.py`):**
  - Add opt-in keyword-only parameters (`escalation_retry_interval_s`, `escalation_max_attempts`, `rtl_custom_mode`, `land_custom_mode`) with strict validation and read-only properties (`escalation_attempts`, `escalation_confirmed`, `escalation_exhausted`, `escalation_last_ack_result`), all reset cleanly by `reset_escalation()`/`reset_rtl()`, preserving legacy single-shot behavior when `escalation_retry_interval_s is None`.
  - Implement bounded retries with incrementing `confirmation = attempt_index` (falling back safely for 0-arg fakes), manual-kill priority at every tick, `MAV_RESULT_IN_PROGRESS` deferral, stale-ACK isolation (`ack.updated_s >= first_attempt_s`), fresh-mode confirmation (`custom_mode == target_mode`), clean `RTL -> LAND` preemption on GPS loss, and signature-safe `now` forwarding to `poll`/`kill_reason`/`manual_kill_active`.
- **Additive live SITL gate (`tools/sitl_bridge_live_harness.py`, `tests/test_sitl_bridge_live.py`, offline tests in `tests/test_sitl_bridge.py`):**
  - Leave all 14 existing scenarios untouched and add `--scenario impaired_escalation` (15th scenario, 104 checks) and `test_live_sitl_impaired_escalation_gate` (17th live test, opt-in via `FOLLOW_ME_SITL=1`) using test-only `SelectiveDropTransport` composed over `LinkImpairmentTransport`.
- **Website & docs sync:** update `site/index.html` (`#sitl-safety-matrix` to 16 rows / 15 scenarios + Gate 3 summary) and `tests/test_website.py`; record Decision D36 in `docs/decisions.md`; sync `docs/sitl-bridge.md`, `docs/safety.md`, `docs/build-plan.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/project-context.md`, `docs/history.md`, `docs/progress.md`, and `README.md`.
- **Verification:** full offline pytest, Node JS tests, `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check`, 2 consecutive standalone runs of `--scenario impaired_escalation`, full 17-test `FOLLOW_ME_SITL=1` live wrapper suite on the final code hashes, zero surviving `arducopter` processes, website build + offline headless Chromium (`chromium-1247`) verification of `_site/index.html`, `git diff --check`, 0 unused imports, and byte-identical pin check.

## 2026-12-14 sitl-reliable-escalation-001 result (`agy/sitl-reliable-escalation-001`)

- **Bridge & supervisor (`src/follow_me/sitl_bridge.py` SHA-256 `ce19b28e7b43ebaa865e68941353c6766e6a2b0a2eaac7d90f7e4035a7630d30`; `src/follow_me/safety_supervisor.py` SHA-256 `82721bbf3127a16662343c4301756129c381451d71513bd04e43b4f1cbfe5234`):**
  - Hardened `MavlinkAdapter._now(now)` so `bool`, non-numeric, and huge overflowing integer (`10**400`) inputs are rejected before `float()`, raising `MavlinkError("now must be finite")`, and added optional keyword-only `now: float | None = None` on `send()`, `_send_command_long()`, and all 5 `request_*` helpers.
  - Added `MAV_RESULT_*` constants (`0..9`), frozen `PendingCommand`, `pending_command()`/`pending_commands()`, monotonic non-downgrading timestamp-gated `COMMAND_ACK` correlation (`now >= pending.sent_s`, never overwriting newer ACKs or downgrading `MAV_RESULT_ACCEPTED` until a fresh `COMMAND_LONG` is sent), and clean `_seq`/`_pending_commands` preservation on `no peer yet` or local `OSError`, keeping `last_command_ack` 100% backward compatible.
  - Added bounded MAVLink 2 multi-chunk `STATUSTEXT` raw-byte reassembly (`ReassembledStatusText`, `reassembled_status_texts()`, `last_reassembled_status_text()`, `statustext_incomplete_dropped`, max 16 pending assemblies / 16 chunks, expiry on `first_s`/`last_s > max(stale_after_s * 4.0, 10.0)`, rollback-safe `max(last_s, now)`, and stray/duplicate chunk rejection) accumulating raw 50B chunks per `(sysid, compid, chunk_id)` before a single UTF-8 decode while leaving legacy `status_texts()`/`last_status_text()` unchanged.
  - Populated read-only `(msgid, sysid, compid, seq, signed)` metadata on `UnknownMessageError` in `decode_frame()` and added wire-level sequence counters (`wire_seq_gap_events`, `wire_seq_gap_frames`, `wire_frames_seq_restarts`, `wire_frames_duplicate`, `wire_frames_dropped_stale`) updated on decoded frames passing accept-ID filters AND eligible `UnknownMessageError` frames (`self._signing is None or exc.signed`, passing accept-ID filters) so unsigned/bad-MAC unknown frames cannot poison wire-seq tracking under signing while legacy `seq_gap_*` stays unchanged.
  - Added opt-in `SafetySupervisor` bounded escalation retries (`escalation_retry_interval_s`, `escalation_max_attempts`, `rtl_custom_mode`, `land_custom_mode`) with strict validation (catching `10**400` `OverflowError`) and read-only diagnostic properties (`escalation_attempts`, `escalation_confirmed`, `escalation_exhausted`, `escalation_last_ack_result`), all reset cleanly in `reset_escalation()`/`reset_rtl()`: preserves legacy single-shot behavior when `escalation_retry_interval_s is None`; sends incrementing `confirmation = attempt_index` (falling back safely for 0-arg fakes); defers retry while fresh `MAV_RESULT_IN_PROGRESS`; rejects stale historical ACKs (`ack_time < first_attempt_s`, plus baseline ACK snapshotting & `pending.sent_s` adoption when attempt 0 has `current is None`, `dt`-driven clockless retries, and finite-clock anchoring on clock glitches while preserving `4db1f00`'s non-finite float baseline-no-poison contract); confirms on fresh `autopilot_state().custom_mode == target_mode` (rejecting `bool` `custom_mode`); leaves attempt count unburned on local transport `OSError`; aborts retries immediately on manual kill; cleanly preempts `RTL -> LAND` at `confirmation=0` when GPS loss fires mid-RTL; and forwards `current` safely to `poll`/`kill_reason`/`manual_kill_active`/`send`/`autopilot_state_fresh` (handling 0-arg, keyword-only, and positional signatures).
- **Harness & live SITL evidence (`tools/sitl_bridge_live_harness.py` SHA-256 `ce2113b17d81625886d44989b35c6cb62acb540bb183b1f633b8fab1fbd92e94`; setup unchanged `039c68a81fe17abbf0521ffcb540dcc58180b0a2cfe5af64c6f8931c7fa06ab3`; pinned `Copter-4.6.3` / `pymavlink==2.4.50`):**
  - Left all 14 existing scenarios untouched and added `--scenario impaired_escalation` (104 checks) and `test_live_sitl_impaired_escalation_gate` (17th live test, opt-in via `FOLLOW_ME_SITL=1`) plus offline unit/mutation tests in `tests/test_sitl_bridge.py`. Adversarial hardening isolated Phase 1c's signed 3-chunk UTF-8 `STATUSTEXT` self-check onto a derived-session-key `MavlinkAdapter` (eliminating live-UDP sequence races and leaving `adapter_a` wire-seq counters unpolluted), added live `statustext_incomplete_dropped == 0` assertions, removed the unlocked `adapter_a.fresh()` call, required non-empty post-dropout/post-loss ID 84 setpoint slices alongside `nonzero == 0`, and guarded altitude metrics with finite checks before rounding.
  - Standalone `--scenario impaired_escalation` (2 consecutive passes, **104 of 104** each):
    - `/tmp/fm-impaired-esc-harden1.json` (`86.06 s`, SHA-256 `17aed0c7afafacc8464cc3f7c2232559784d9667dd56ac5cae0225d4aa85dbc1`): `follow=2.039 m`, `wire_seq_gap_events_clean=0`, `wire_seq_gap_frames_clean=0`, `legacy_seq_gap_events_clean=57`, `legacy_seq_gap_frames_clean=80 == unknown_msgid_delta_clean=80`, `statustext_incomplete_dropped=0`, `rtl_dropped=[0, 1]`, `rtl_attempts=3`, `rtl_pending_confirmation=2`, `rtl_cmds=3`, `rtl_response=1.7508 s`, `gps_loss=0.7607 s`, `land_dropped_acks=1`, `wire_seq_gap_post_ack_drop=1`, `land_attempts=1`, `land_cmds=1`, `land_mode=1.0137 s`, `auto_disarm=14.3361 s` (`final_alt=0.005 m`), `sig_trans=0`, `sig_delta=0`, `framing_startup=3`, `framing_delta=0`, `non_fatal=[]`.
    - `/tmp/fm-impaired-esc-harden2.json` (`85.84 s`, SHA-256 `dbd0e8e0c9ef0657374ac763113c99d96fcfc5bc674051f043e8ec2787908d8b`): `follow=2.198 m`, `wire_seq_gap_events_clean=0`, `wire_seq_gap_frames_clean=0`, `legacy_seq_gap_events_clean=63`, `legacy_seq_gap_frames_clean=89 == unknown_msgid_delta_clean=89`, `statustext_incomplete_dropped=0`, `rtl_dropped=[0, 1]`, `rtl_attempts=3`, `rtl_pending_confirmation=2`, `rtl_cmds=3`, `rtl_response=1.2512 s`, `gps_loss=0.7615 s`, `land_dropped_acks=1`, `wire_seq_gap_post_ack_drop=1`, `land_attempts=1`, `land_cmds=1`, `land_mode=1.0145 s`, `auto_disarm=14.1556 s` (`final_alt=0.005 m`), `sig_trans=0`, `sig_delta=0`, `framing_startup=3`, `framing_delta=0`, `non_fatal=[]`.
  - Full opt-in live wrapper (`FOLLOW_ME_SITL=1`): **17 of 17 passed in 1246.69 s** on the same final hashes — unchanged `default` **90/90**, `fence` **71/71**, `altitude` **71/71**, `rc_loss` **74/74**, `gcs_loss` **71/71**, `combined` **104/104**, `polygon` **82/82**, `dynamic_rtl` **106/106**, `exclusion` **86/86**, `signed_rtl` **111/111**, `gnss_land` **108/108**, `link_recovery` **119/119**, `avoidance` **103/103**, `gps_land_escalation` **106/106**, `impaired_escalation` **104/104** (`/tmp/follow-me-sitl-afil6e8n/report.json`, `85.99 s`, SHA-256 `812526dd349d6347d180093cfda166943170f4ed2cf4319712e9e792caa8be95`), plus both SIGTERM tests; `pgrep -a arducopter` empty.
- **Website, docs & offline gates:** updated `site/index.html` (`#sitl-safety-matrix` to 16 rows / 15 scenarios + Gate 3 summary) and `tests/test_website.py`; recorded Decision D36 in `docs/decisions.md`; synced `docs/sitl-bridge.md`, `docs/safety.md`, `docs/build-plan.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/project-context.md`, `docs/history.md`, `docs/progress.md`, and `README.md`. Offline pytest **1421 passed, 17 skipped**; Node JS **37 passed, 0 failed**; `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check`, `git diff --check`, and 0 unused imports passed; `follow_me.website` built `68` files; offline headless Chromium (`chromium-1247`) verified `_site/index.html` across 4 desktop/mobile light/dark viewports (`28` loopback GETs, `16` matrix rows, zero console/page errors, zero external requests, zero overflow). All 33 directly pinned files remain byte-identical.
- **Not claimed:** PX4, other ArduPilot versions/tags, hardware key storage/provisioning security, real lidar/rangefinder/camera/RF/GPS/IMU hardware, real receiver/bench kill, hardware/HITL, real wind/battery dynamics, real flight, or human review. Local branch commit only; no push, tag, PR, or `origin/main` change.

## 2026-12-14 sitl-multi-version-001 plan (`agy/sitl-multi-version-001`, agent-run)

- **Scope:** stacked wave branch `agy/sitl-multi-version-001` directly off `agy/sitl-reliable-escalation-001` (`ee95831`), leaving `origin/main`, `/tmp/ardupilot-sitl` (`Copter-4.6.3`, binary SHA-256 `373f7ab8f3b5e843aebbe6a925b7a1c74e76785d20ab293c32df2023d45d778f`), and all 33 directly pinned files byte-identical. Advance safety gate 1 off a single ArduPilot version by adding pinned `Copter-4.5.7` parity alongside default `Copter-4.6.3` across all 15 scenarios (17 live tests). No push, tag, PR, or merge.
- **Setup & build (`tools/setup_sitl_live.sh`):** add `--profile <name>` / `FOLLOW_ME_SITL_PROFILE` (`copter-4.6.3` default under `/tmp/ardupilot-sitl`, `copter-4.5.7` at tag `Copter-4.5.7` / commit `2a3dc4b7bf2507120f7378a7b2fde73185e0c325` under `/tmp/ardupilot-sitl-45`, reusing `/tmp/sitl-venv` with `pymavlink==2.4.50` when exact pinned packages already match), exit 2 on unknown profiles, keep `--check` and `--allow-other` working for both profiles, and pin the exact compiled `Copter-4.5.7` binary SHA-256.
- **Harness, empirical probes & offline TDD (`tools/sitl_bridge_live_harness.py`, `tests/test_sitl_bridge_live.py`, `tests/test_sitl_bridge.py`):** add `SitlProfile` / `SITL_PROFILES` registry, `--profile` / `FOLLOW_ME_SITL_PROFILE` resolution (CLI overrides env; unknown profile exits 2), top-level `"profile"` + expected pins in every JSON report, and backward-compatible `FOLLOW_ME_SITL_ROOT`/`ARDUPILOT_ROOT`/`FOLLOW_ME_SITL_ALLOW_OTHER=1`. Empirically probe `Copter-4.5.7` across all scenarios, resolve any genuine upstream 4.5.7 vs 4.6.3 behavioral differences via explicit profile capability flags (strict TDD) without weakening any assertion on `Copter-4.6.3` or lowering any safety check on `Copter-4.5.7`, and keep pure Python stdlib in `src/follow_me/`.
- **Live & offline verification + site/docs sync:** run the full 17-test live SITL wrapper on BOTH `copter-4.5.7` and `copter-4.6.3` on the exact final hashes (`non_fatal=[]` across every scenario, zero surviving `arducopter` processes); update `site/index.html` (Gate 3 & `#sitl-safety-matrix` recording both release lines while keeping PX4, hardware, radio/bench kill, flight, and human review open), `site/assets/style.css`, `tests/test_website.py`, Decision D37 in `docs/decisions.md`, and sync `docs/sitl-bridge.md`, `docs/safety.md`, `docs/build-plan.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/project-context.md`, `docs/history.md`, `docs/progress.md`, and `README.md`; verify full offline pytest, Node JS tests, `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check` (both profiles), `follow_me.website` build + offline headless Chromium (`chromium-1247`) on `_site/index.html` across desktop/mobile light/dark viewports, `git diff --check`, 0 unused imports, and 33/33 pinned files byte-identical.

## 2026-12-14 sitl-multi-version-001 result (`agy/sitl-multi-version-001`, agent-run)

- **Multi-profile setup, harness & wrapper (`tools/setup_sitl_live.sh` SHA-256 `3d62cc7543b8906ad53342608fc7fb4f67c0505e38df69a346136f986f378e43`; `tools/sitl_bridge_live_harness.py` SHA-256 `50af824cd538df070bc2c39e119d0357824c7e7e30212c03967c7cb1bb17cfdf`; `tests/test_sitl_bridge_live.py` SHA-256 `df54b4f1dafffc09842f02ec964d59838c44d7b6ba28b8f1fbdda5571f95e70d`; `src/follow_me/sitl_bridge.py` unchanged `ce19b28e7b43ebaa865e68941353c6766e6a2b0a2eaac7d90f7e4035a7630d30`; `src/follow_me/safety_supervisor.py` unchanged `82721bbf3127a16662343c4301756129c381451d71513bd04e43b4f1cbfe5234`):**
  - Built `Copter-4.5.7` (`2a3dc4b7bf2507120f7378a7b2fde73185e0c325`) cleanly under `/tmp/ardupilot-sitl-45` reusing `/tmp/sitl-venv` (`pymavlink==2.4.50`) and pinned its compiled `arducopter` binary SHA-256 `22ebd264c5e1f565f4d7d88699be85c060e70248f21baf4c570d01ec46187b4a` alongside untouched `/tmp/ardupilot-sitl` (`Copter-4.6.3`, `92b0cd788ec29406f26c6f9c31d5ceedbd1cc538`, binary SHA-256 `373f7ab8f3b5e843aebbe6a925b7a1c74e76785d20ab293c32df2023d45d778f`). Both `tools/setup_sitl_live.sh --check` and `tools/setup_sitl_live.sh --check --profile copter-4.5.7` verify with `0` warnings.
  - Added `SitlProfile`, `SITL_PROFILES`, `DEFAULT_PROFILE = "copter-4.6.3"`, `resolve_profile()`, `resolve_sitl_paths()`, `verify_profile_pins()`, `--profile` / `FOLLOW_ME_SITL_PROFILE` precedence (explicit CLI overrides env; unknown, empty, or flag-like `--profile` values such as `--profile --check` exit 2), backward-compatible `FOLLOW_ME_SITL_ROOT`/`ARDUPILOT_ROOT`/`--allow-other`, top-level `"profile"` + expected pins in every JSON report, and profile verification in `tests/test_sitl_bridge_live.py` (including `_child_env()` allowing `copter-4.5.7` to resolve `/tmp/ardupilot-sitl-45` when `FOLLOW_ME_SITL_ROOT` is unset).
- **Empirical `Copter-4.5.7` vs `Copter-4.6.3` probe findings (all 15 scenarios):**
  - Zero `src/follow_me/` bridge or supervisor changes were required: `known_decode_failures == 0`, `outbound_decode_failures == 0`, `framing_errors_startup == 3` / `framing_errors_delta == 0`, and clean `wire_seq_gap_events == 0` matched across both release lines. Ten of fifteen scenarios (`default`, `fence`, `rc_loss`, `gcs_loss`, `combined`, `dynamic_rtl`, `signed_rtl`, `gnss_land`, `gps_land_escalation`, `impaired_escalation`) passed unmodified on `Copter-4.5.7` on the very first probe.
  - All five remaining scenarios (`altitude`, `polygon`, `exclusion`, `link_recovery`, `avoidance`) surfaced one genuine upstream `ArduCopter/fence.cpp` change between 4.5.7 and 4.6.3: (1) `Copter-4.5.7` (`ArduCopter/fence.cpp:27`) sends generic `"Fence Breached"` instead of `Copter-4.6.3`'s `fence.print_fence_message("breached", new_breaches)` (`"Max alt/Circle/Polygon fence breached"`), while still emitting exact structured `FENCE_STATUS.breach_type` (`2 = MAXALT`, `3 = BOUNDARY`) and `breach_mitigation` (`1 = RTL`); (2) `Copter-4.5.7` (`ArduCopter/fence.cpp:84-87`) clears breaches via `FENCE_STATUS.breach_status == 0` + DataFlash `ERROR_RESOLVED` without emitting `"Fence breach cleared"` `STATUSTEXT` (added in `Copter-4.6.3` `ArduCopter/fence.cpp:86-91`), causing loops awaiting clear text to run on until disarm (`polygon`/`exclusion`) or opposite-boundary exit (`link_recovery`). Minor informational differences: `Copter-4.5.7` emitted `588` / `904–913` startup unknown frames vs `602` / `922` on `4.6.3` and `"GPS 1: detected as u-blox at 230400 baud"` vs `"GPS 1: probing for u-blox..."` + `"GPS 1: detected u-blox"`.
  - Modeled cleanly via explicit `SitlProfile` capability flags (`fence_breach_type_in_statustext`, `fence_clear_statustext` — both `True` on `copter-4.6.3`, both `False` on `copter-4.5.7`) with 10 new offline TDD unit tests in `tests/test_sitl_bridge.py` (`679` tests in `test_sitl_bridge.py`). On `copter-4.6.3`, every assertion stays 100% strict; on `copter-4.5.7`, all 5 fence scenarios fail closed on `"Fence Breached"`, structured `FENCE_STATUS.breach_type` / `breach_status == 0`, and geometric return inside the fence.
- **Full live wrapper verification on BOTH pinned ArduPilot release lines (exact same final code hashes, `non_fatal=[]` across all 30 scenario reports, `pgrep -a arducopter` empty):**
  - `FOLLOW_ME_SITL=1 FOLLOW_ME_SITL_PROFILE=copter-4.5.7`: **17 of 17 passed in 1266.11 s (0:21:06)** — `default` **90/90** (`/tmp/follow-me-sitl-stcrail7/report.json`, SHA-256 `b3e2a82a0486e6e349595984f0300bd0ac693c4416dd61e2ccf9f8a9bf2c0144`), `fence` **71/71** (`/tmp/follow-me-sitl-eq_c8709/report.json`, SHA-256 `3799cc820b28a51e008eb4e0157870a5a2e310be34d5332e7cca763ad1cd6278`), `altitude` **71/71** (`/tmp/follow-me-sitl-ypy77t4d/report.json`, SHA-256 `dce0d7a880b82adc034b10bf4f06756223331528002c0700b00e76718fcd470f`), `rc_loss` **74/74** (`/tmp/follow-me-sitl-o5_gwsac/report.json`, SHA-256 `abdbd1e6569b7a1809863f53b5d74655c9f1ce45d4505a62fe1e6765cc567b05`), `gcs_loss` **71/71** (`/tmp/follow-me-sitl-msr6j8if/report.json`, SHA-256 `0fb07c3b3972d88dd5f9e1cfa25b227da02e98d81e847f95ce599874c58877f9`), `combined` **104/104** (`/tmp/follow-me-sitl-xruy3zyo/report.json`, SHA-256 `17e212767fed03411bfb9b7c88c80cb2a2923a3724d520a90c9e5ee6de173305`), `polygon` **82/82** (`/tmp/follow-me-sitl-0guo4ry5/report.json`, SHA-256 `b7fb9a5af9075d061adaf45ae1300769f63d1f6d463ffc6c72816dc5e21b9318`), `dynamic_rtl` **106/106** (`/tmp/follow-me-sitl-inu_lpg_/report.json`, SHA-256 `11eef3678f5d6285ffbb792eff72ed96b01195390fbc4209e7f31958d1fb7c28`), `exclusion` **86/86** (`/tmp/follow-me-sitl-39h_b7jb/report.json`, SHA-256 `670bde7907c359303109a10bcaab9d2dfb34650f4308a5230170777af925b032`), `signed_rtl` **111/111** (`/tmp/follow-me-sitl-g0nmfyw3/report.json`, SHA-256 `a3d2819764cb8382c87605e56dce61da2377d51457d2dc912e89563a546ddfad`), `gnss_land` **108/108** (`/tmp/follow-me-sitl-zqq1i0tc/report.json`, SHA-256 `79bf5e6fbba5cddbb498f6dd74d1cd539bff2b58fba7ee38681244b4c59487e8`), `link_recovery` **119/119** (`/tmp/follow-me-sitl-8kpgi10f/report.json`, SHA-256 `5a07ad565236ea36a489c358b7d8665f067343ebf4e38bae3f242144dcda4473`), `avoidance` **103/103** (`/tmp/follow-me-sitl-ispk3tb4/report.json`, SHA-256 `3a6f7912154d907f0fea5ef2d6bfef184a00c71f87e0982d0f125cc6448b90e2`), `gps_land_escalation` **106/106** (`/tmp/follow-me-sitl-_3qjfr9g/report.json`, SHA-256 `8c4d6cab0046d7af22a2a036be89db9dcd4c372d13a53900d0b72bf744e0301b`), `impaired_escalation` **104/104** (`/tmp/follow-me-sitl-xf5cegpf/report.json`, SHA-256 `b9862c9b1e516ff56d2b8fdeef5c03ffc962bc4c305da498d177e34e59a8d28d`), plus both SIGTERM tests.
  - `FOLLOW_ME_SITL=1` (`copter-4.6.3` default): **17 of 17 passed in 1265.57 s (0:21:05)** — `default` **90/90** (`/tmp/follow-me-sitl-xts63e5n/report.json`, SHA-256 `9000a003a21967914e4320f7ef9babcfa903b2999f47151122256e93764f2665`), `fence` **71/71** (`/tmp/follow-me-sitl-lp6e5qed/report.json`, SHA-256 `f20c183784940a5791a294abea70a44909b0551612071b02067645dd3545328e`), `altitude` **71/71** (`/tmp/follow-me-sitl-c7hsm6iz/report.json`, SHA-256 `a30ac3048eed42d20e1d1d160ece983171c669ac5b9a0070284daa6022f2c009`), `rc_loss` **74/74** (`/tmp/follow-me-sitl-keb89cxj/report.json`, SHA-256 `e9bf84d4cc8341829f11b6b02d1d434b547b5a321639dd4ac411004908d2f7db`), `gcs_loss` **71/71** (`/tmp/follow-me-sitl-5tpaeyzv/report.json`, SHA-256 `30e68f674d20b7d8030c3d2cd10f984775f8b4fa4ad66353aeb2f8dd7868f1cc`), `combined` **104/104** (`/tmp/follow-me-sitl-jxkzf06o/report.json`, SHA-256 `483cc55ef21ede51a6ad2ac209956fb80fdb8e1834c88243c066b6e9873911d1`), `polygon` **82/82** (`/tmp/follow-me-sitl-hxca4efn/report.json`, SHA-256 `9d18ef9b3ab3fe8f553ff0ac49a6d4367c10b1cd42ec562ba8d7e19c7f4e1502`), `dynamic_rtl` **106/106** (`/tmp/follow-me-sitl-b3pbfzfc/report.json`, SHA-256 `6eae09fb1a10481d138d367116011d57f311ac4c30ef86898bfcaef2e489ced4`), `exclusion` **86/86** (`/tmp/follow-me-sitl-u15kmpdy/report.json`, SHA-256 `e7f7638a7f6f9321249eb46048c1fa1a13fb8926f490e95b3fc4d63f0b216563`), `signed_rtl` **111/111** (`/tmp/follow-me-sitl-cs2a_ow7/report.json`, SHA-256 `fd45838e22ec1f17ad5bbcfa162aa17cbbd7ca1abd6be06a53ef69c6016baa0c`), `gnss_land` **108/108** (`/tmp/follow-me-sitl-qdg1jksl/report.json`, SHA-256 `2c22bff3db6b7cc83c157c7f04d1055db07f1324b11c08186669f522ec7eab7c`), `link_recovery` **119/119** (`/tmp/follow-me-sitl-zlhtmddm/report.json`, SHA-256 `a18bcb3b13141eb5b5cf415da760958764f476b0f64972e5fcff7f509a12986d`), `avoidance` **103/103** (`/tmp/follow-me-sitl-nnc47dhe/report.json`, SHA-256 `b2a192f30aece740e893c3954754ba3d101ef37e868e98eb1f18777590cd8927`), `gps_land_escalation` **106/106** (`/tmp/follow-me-sitl-axuothpu/report.json`, SHA-256 `8e75c6ff74a0e38c9918b37235e014697bbcdded37ac9a2cd76ce46a64d4f38b`), `impaired_escalation` **104/104** (`/tmp/follow-me-sitl-npcp3mhj/report.json`, SHA-256 `1c8a02058ff2d10f5a84f74e50118ca942357a534392d7edd5cf17c5d7b004a2`), plus both SIGTERM tests.
- **Website, docs & offline gates:** updated `site/index.html` (Gate 3 & `#sitl-safety-matrix` recording both `Copter-4.6.3` and `Copter-4.5.7`), `site/assets/style.css` (responsive wrapping for `.gates .chip` at `<= 780px` after initial `chromium-1247` check caught 96 px mobile overflow and adversarial review widened the breakpoint for landscape phones / split panes), and `tests/test_website.py`; recorded Decision D37 in `docs/decisions.md`; synced `docs/sitl-bridge.md`, `docs/safety.md`, `docs/build-plan.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/project-context.md`, `docs/history.md`, `docs/progress.md`, and `README.md`. Offline pytest **1431 passed, 17 skipped**; Node JS **37 passed, 0 failed**; `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `setup_sitl_live.sh --check` (both profiles), `git diff --check`, and 0 unused imports passed; `follow_me.website` built `68` files; offline headless Chromium (`chromium-1247`) verified `_site/index.html` across 6 viewports (`1280x900`, `600x900`, `390x844` in light & dark themes; `42` loopback GETs, `16` matrix rows, zero console/page errors, zero external requests, zero overflow). All 33 directly pinned files remain byte-identical.
- **Not claimed:** PX4, other ArduPilot versions/tags beyond pinned `Copter-4.6.3` and `Copter-4.5.7`, hardware key storage/provisioning security, real lidar/rangefinder/camera/RF/GPS/IMU hardware, real receiver/bench kill, hardware/HITL, real wind/battery dynamics, real flight, or human review. Local branch commit only; no push, tag, PR, or `origin/main` change.

## 2026-12-15 replay-sim-options-001 plan (`agy/replay-sim-options-001`, agent-run)

- **Scope:** stacked local branch `agy/replay-sim-options-001` off `agy/sitl-multi-version-001` (`236dae3`), leaving `origin/main`, `src/follow_me/sitl_bridge.py`, `src/follow_me/safety_supervisor.py`, `tools/*`, `website.py` `PY_MODULES` (16 modules) and every pinned file byte-identical. No push, tag, PR or merge.
- **Component 1 (`recording.py`, `sim.py`):** `run_gpx()` gains keyword-only `follow_filtered`, `close_approach_camera_gate_m`, `camera` and `range_sensor` (an object), checked as untrusted input; `trace_track()` adds `settings["camera"]` / `settings["range_sensor"]` only when set. Default traces stay byte-identical.
- **Component 2 (`replay-worker.js`, `replay-files.js`):** whitelisted options passthrough (default call string and the `running` status line unchanged), a pure `buildSimOptions()`, and `traceProblem()` checks for `settings` and `tick.range_check`.
- **Component 3 (`replay.html`, `replay.js`, `style.css`):** collapsed, default-off "Simulation options (GPX recordings only)", a conditional "Range-only check" block, settings pills, a "Range check inconsistent" tile, and a reset of every option by Forget (including the non-reload active-worker path).
- **Component 4:** Decision D38 and docs. Deferred: CLI flags for `recording.py`, bias/noise/limit sliders, auto-re-simulate on toggle, and `SafetySupervisor` replay metrics (they would put ~5,800 lines into every Pyodide load).

## 2026-12-15 replay-sim-options-001 result (`agy/replay-sim-options-001`, hardened 2026-12-17, agent-run)

- **Python (`src/follow_me/recording.py` SHA-256 `834774ac472932dbe75f3e4e87beff80ecd79eb6e627eff25242ddf356897218`; `src/follow_me/sim.py` SHA-256 `8cacff5c26f66acf200c927fc07d3deda4fa54fd91944fd5e42e97e921bb581a`):** `_plain_number()` catches `OverflowError` around `math.isfinite()` so overflowing integers (`10**400`) raise `ValueError`; `_parse_range_sensor_options()` requires a plain `dict` with string keys and refuses unknown keys, non-`bool` `ble`/`tof`, both sensors off, `bool`/non-finite/negative/`> 100.0` noise (`ble_noise_db`, `tof_noise_m` bounded to `[0, 100]`) and `bool`/non-integer `seed`; `run_gpx()` refuses non-`bool` `follow_filtered`/`camera` and a `bool`, non-finite, non-numeric or `<= 0` gate, and passes `council=None` when no council option is set. `run_gpx(text)` with no option equals plain `trace_track(...)` plus `recording`, byte for byte for both single- and two-phone recordings (`test_run_gpx_defaults_match_plain_trace_track`); `sim-example` and `sim-example-before` remain byte-identical (neither `camera` nor `range_sensor` in `settings`), while `sim-example-camera` gains `settings["camera"] = {"simulated": True}` and displays the `"Simulated camera"` pill. A dedicated test confirms `camera=False` with a gate zeroes forward motion inside the gate distance.
- **Worker, labels and trace checks (`site/assets/replay-worker.js` SHA-256 `e08d99737329c69df1a13cbfb5efc48ead696b2d878289eae066dd52943cd4e9`; `site/assets/replay-files.js` SHA-256 `f6095a42faa0b1386e7789b668f4680fd6cae158c7d50a8315f0390a348a906d`; `site/assets/common.js` SHA-256 `ee1fe458bfc05011833d7423c22c3398145a7032e150d8794fa28ff49c70ccdd`):** `serializeWorkerOptions()` validates whitelisted option keys/value types (including requiring `ble || tof` and safe-integer `seed`) by copying single-read values into fresh clean plain objects (closing getter TOCTOU and non-enumerable `toJSON()` traps) and serializing with a strict `JSON.stringify` replacer rejecting non-finite numbers (`NaN`/`Infinity`) before loading Pyodide or setting `gpx_text`; `handleWorkerMessage()` guards non-object `event.data`, `createPyodideLoader()` resets cached startup on any `start()` failure (including `PythonError`) while preserving a healthy runtime across post-load errors, and a JS `finally` block deletes `gpx_text`, `gpx_second` and `gpx_options` from `pyodide.globals` (ignoring missing keys) alongside Python's own `finally`; the default Python call string (without `gpx_options`) and `self.postMessage({ id, status: "running" });` stay verbatim. `sourceInfo()` uses `Object.hasOwn(SOURCES, key)` with a safe fallback (blocking `"constructor"`/`"__proto__"` collisions) and adds `"Companion BLE"` (`companion_ble`) and `"ToF"` (`tof`). `buildSimOptions()` requires camera gates `>= 0.01` m (accepting `0.01`, `6.04`, `1e2`, `.5`, `5.`, `+5`, rejecting `0.004`, `0.009`, `0`, `-1`, `"not a number"`, etc.).
- **UI (`site/replay.html` SHA-256 `afad055250dc3b98c88c97a472c2ef39d180c6bd1703b11dda839e65af735094`; `site/assets/replay.js` SHA-256 `e8625a56a05134b18eeb548066e82f4b47b4f6ccee7e092359826e4e930492ae`; `site/assets/style.css` SHA-256 `742294f156cf29424cf70e0cb7d90e1a2444f6b1b2b65217cb0695b94a5073ac`):** no `innerHTML`, still exactly four built-in `#log-select` options, no query strings, and the page keeps its hobby/AI-written/no-owner-review lines. `#sim-options` notes *"Applies to every GPX recording you open until you change or forget it."*, disables and explains its controls when `data/build.json` has `python: false`, sets `min="0.01" step="0.01"` and `aria-describedby="opt-camera-gate-note"` on `#opt-camera-gate` (preventing HTML5 `stepMismatch`), validates options before `importRace.begin()` in `openRecording()`, renders the camera-gate badge with `fixed(gate, 2)` and adds `role="group"` on `.settings-badges`.
- **Offline gates (after Round 1 & Round 2 adversarial hardening):** `.venv/bin/python -B -m pytest -p no:cacheprovider -q` **1479 passed, 17 skipped** (1431 before this wave); `node --test "tests/js/*.test.mjs"` **51 passed, 0 failed** (37 before); `docs_sync --check`, `settlement_007 check`, `bom`, `compileall`, `follow_me.website` (68 files without vendoring; 87 files with `--vendor`) and `git diff --check` passed.
- **Chromium (`chromium-1247`, 155.0.8059.12, offline, loopback only) on a `--vendor` build with the cached Pyodide 314.0.7 (`tests/browser/replay-forget.cjs` SHA-256 `b5630a2cfc5a31b53d3452561e51bfdd75b441bff412e5ca0f3e071f024134d8`):** `tests/browser/replay-forget.cjs` passed with all hardened assertions (options start collapsed and off; gate box is disabled until camera is checked and satisfies HTML5 step validity for `"5"` and `"6.04"`; `Worker.prototype.postMessage` count stays unchanged after a bad gate of `0`; non-live-worker Forgets await `page.waitForEvent("load")`; live-worker Forget preserves a page sentinel proving `resetSimOptions()` runs without reload; a real Pyodide run with follow-filtered, a `6.04` m camera gate and BLE + ToF renders the `"Range-only check"` block and `role="group"` settings pills including `"Camera gate ≤ 6.04 m"`): `114` same-origin GET requests, no query strings, no unexpected requests, no page errors. A separate layout audit across `1280x900`, `600x900` and `390x844` in light and dark on both vendored (`python: true`) and non-vendored (`python: false`) builds (12 configurations) verified `0` console/page errors, `0` external/query requests, `0 px` horizontal overflow, `"Simulated camera"` pill on `sim-example-camera` only, disabled/explained `#sim-options` on non-vendored builds, and `"Checked sources: Companion BLE, ToF."`; full-page PNG screenshots were inspected directly.
- **Honest limits:** the BLE and ToF readings are computed from the simulation's true distance, so this checks only that the viewer and the Python agree on synthetic data. All 44 pinned/cad/bom/survey files, `sitl_bridge.py` (`ce19b28e7b43ebaa865e68941353c6766e6a2b0a2eaac7d90f7e4035a7630d30`), `safety_supervisor.py` (`82721bbf3127a16662343c4301756129c381451d71513bd04e43b4f1cbfe5234`), `website.py` (`aa33aaff32bd8675f6c86acd659747357a15b7b6ea5f44e9c70700814de1a8c1`), and `tools/*` remain byte-identical. No SITL rerun, because no SITL or bridge code changed. Not claimed: any hardware, real BLE/ToF/camera measurement, real route, flight, or human review. Local branch commits only; no push, tag, PR, or `origin/main` change.

## 2026-12-19 sitl-health-telemetry-001 plan & result (`agy/sitl-health-telemetry-001`, agent-run)

- **Scope:** stacked Wave 10 branch `agy/sitl-health-telemetry-001` off `agy/replay-cli-export-001` (`195692b`), keeping `origin/main`, all 44 protected files (`examples/`, `fabrication/`, `cad/`, `bom/`, `docs/survey-replay.md`, `src/follow_me/fleet_survey.py`), `website.py` (`PY_MODULES = 16`), `sim.py`, `recording.py`, `site/replay.html`, `site/assets/replay*.js`, and `pyproject.toml` (`dependencies = []`) byte-identical. Local commits only; no push, tag, PR, or merge.
- **Bridge telemetry (`src/follow_me/sitl_bridge.py` SHA-256 `57dd54a48a54ca75a63e151ed5e982778b02e7bad0b0caaae61854795f52c3be`):**
  - Extended the pure-stdlib MAVLink 2 subset from 18 to 21 messages: `BATTERY_STATUS` (ID 147, `common`, `<iih10HhBBBbiB4HBI`, 54B, `CRC_EXTRA=154`, `array_fields=(("voltages", 10), ("voltages_ext", 4))`, per-`battery_id` snapshots, sentinel exclusion for `65534`/`65535` in `voltages` and `0`/`65534`/`65535` in `voltages_ext`, `battery_remaining == -1 -> None` and out-of-range `101`/`-2 -> None`, unknown `charge_state=8 -> is_healthy=False`), `EKF_STATUS_REPORT` (ID 193, `<5fHf`, 26B, `CRC_EXTRA=71`, documented as the bridge's first `ardupilotmega`-dialect message because ArduCopter 4.5.7 and 4.6.3 emit ID 193 rather than PX4-only `ESTIMATOR_STATUS` 230), and `VIBRATION` (ID 241, `common`, `<Q3f3I`, 32B, `CRC_EXTRA=90`).
  - Verified MAVLink 2 zero-trimmed base payloads (36B `BATTERY_STATUS`, 22B `EKF_STATUS_REPORT`), multi-battery ID isolation, fail-closed rejection of `NaN`/`Inf`/negative variances and vibrations (both on wire decode and on direct snapshot properties `EkfStatusReport.max_variance` / `VibrationState.max_vibration_mps2`), source/signing filtering, thread-safe getters/freshness helpers (`battery_status`, `battery_statuses`, `battery_status_fresh`, `ekf_status`, `ekf_status_fresh`, `vibration`, `vibration_fresh`), and byte-exact `pymavlink.dialects.v20` (`common` + `ardupilotmega`) parity.
- **Supervisor gates (`src/follow_me/safety_supervisor.py` SHA-256 `e917ec36eef65fca7b925a39b7ea14830c8659f1a8083b7b4d899dc97bddd153`):**
  - Added six opt-in keyword-only fail-closed health gates: `require_ekf_healthy`, `max_ekf_variance`, `escalate_on_ekf_unhealthy` (latches `LAND` including on non-finite `ekf_variance` in `filter()`, outranking `RTL`, compatible with Wave 6 bounded retries and confirmation, always outranked by `manual_kill`), `require_battery_ok`, `min_battery_remaining_pct`, and `max_vibration_mps2` — all validated strictly (`bool`/`NaN`/`Inf`/`10**400` rejected) and invoking custom-adapter freshness helpers via signature-safe `_call_health_fresh()`.
- **Harness polish & live dual-profile SITL verification (`tools/sitl_bridge_live_harness.py` SHA-256 `9d0b3dbc6ecacc316616e62a16747369cbab64e503b3c019908a699a8e5d5de6`; `tests/test_sitl_bridge_live.py` SHA-256 `91555e4ab65b44254c5d09972fd82c3d7bb89b8102e9c8435a31e1b57355acde`):**
  - Fixed `is_fence_breach_text("Fence breach cleared")` to return `False` across all 6 callers; hardened `avoidance` RTL breach-clear to require `fs_now.updated_s >= t_rtl_cmd`, `fs_now.breach_count >= 1`, and geometric radius `< AVOIDANCE_FENCE_RADIUS_M`; kept `SR1_EXTRA3 = 0` untouched on all 15 existing scenarios; added additive 16th live SITL scenario `--scenario health_gates` (**109** checks after Round 1 hardening: `SIM_VIB_MOT_MAX=120.0` + `SIM_ACC1_RND=5.0` vibration elevation, `FS_EKF_ACTION=2` `AltHold` + `mode_before_land_cmd == 4` causal attribution, `no_fence_breach`, `armed_last`/`gcs_rearmed_after_disarm`/`gcs_land_mode_exited`, and finite lower bounds) and `test_live_sitl_health_gates`.
  - Sequential dual-profile live SITL passes (`fence`, `link_recovery`, `avoidance`, and hardened `health_gates`, `non_fatal=[]` on every report, `sigterm_clean=True`, zero surviving `arducopter` processes):
    - `copter-4.6.3`: `fence` **71/71**, `link_recovery` **119/119**, `avoidance` **103/103**, hardened `health_gates` **109/109** (`84.75 s`: `batt=12.6->10.4->9.6 V`, `vib=0.0029->8.6423 m/s²`, `ekf_flags=167`, `FS_EKF_ACTION=2`, `mode_before_land_cmd=4`, `ekf_fs_txt=False`, `land_cmds=1`, `no_fence_breach=True`, `disarm_s=20.59 s`, `framing_err=0`, `unknown_id=1888`).
    - `copter-4.5.7`: `fence` **71/71**, `link_recovery` **119/119**, `avoidance` **103/103**, hardened `health_gates` **109/109** (`83.73 s`: `batt=12.6->10.4->9.6 V`, `vib=0.0030->11.3360 m/s²`, `ekf_flags=167`, `FS_EKF_ACTION=2`, `mode_before_land_cmd=4`, `ekf_fs_txt=False`, `land_cmds=1`, `no_fence_breach=True`, `disarm_s=20.59 s`, `framing_err=0`, `unknown_id=1857`).
- **Website, docs & offline verification:** updated `site/index.html` (`#sitl-safety-matrix` 16 -> 17 rows + Gate 3 summary), `tests/test_website.py`, Decision D40 in `docs/decisions.md`, `docs/sitl-bridge.md`, `docs/safety.md`, `docs/project-context.md`, and `docs/progress.md`. Verified full offline pytest, `pymavlink` byte-exact parity, Node JS tests, `docs_sync --check`, `settlement_007 check`, `bom --check`, `compileall`, `follow_me.website` build, and offline Chromium `1247` layout audit across `1280x900`, `600x900`, and `390x844` light & dark (`0` errors, `0 px` overflow). Not claimed: PX4, other ArduPilot versions, hardware, flight readiness, or owner review.

## 2026-12-20 cli-workers-hardening-001 plan & result (`agy/cli-workers-hardening-001`, agent-run)

- **Scope:** stacked Wave 11 branch `agy/cli-workers-hardening-001` off `agy/sitl-health-telemetry-001` (`22b1f33`), keeping `origin/main`, all 44 protected files (`examples/`, `fabrication/`, `cad/`, `bom/`, `docs/survey-replay.md`, `src/follow_me/fleet_survey.py`), `website.py` (`PY_MODULES = 16`), `sitl_bridge.py`, `safety_supervisor.py`, `sim.py`, `recording.py`, `tools/*`, `site/replay.html`, `site/assets/replay*.js`, `pyproject.toml` (`dependencies = []`), and all 15 generated `data/*.json` files byte-identical. Local commits only; no push, tag, PR, or merge.
- **Task A1 (`src/follow_me/replay.py`, `tests/test_replay.py`):** added optional per-tick `"pose"` (`Pose`) parsing with strict finite/non-bool/overflow rejection, added `council` support to `outage_report(log, council=None)` (calling 1-arg `replay(log)` when `council is None` to preserve existing monkeypatch tests), and brought `main()` to full non-exiting `argparse` CLI parity (`--degraded-variance`, `--dead-reckon-s`, `--return-home-s`, `--margin-sigmas`, `--no-feed-forward`, `--follow-filtered`, `--camera-gate`, negative numeric value binding, exit `0` on `--help`, exit `2` on invalid bounds without `SystemExit`), while keeping `trace_settings()` free of `"feed_forward"` so `sim-example-before.json` stays byte-identical.
- **Task A2 (`src/follow_me/scenario.py`, `site/assets/python.js`, `site/assets/scenario-utils.js`, `site/assets/scenario-worker.js`, `site/scenario.html`, `site/assets/scenario.js`, `site/assets/scenario.css`, `tests/test_scenario.py`, `tests/js/scenario.test.mjs`, `tests/js/scenario-worker.test.mjs`, `tests/browser/scenario-sandbox.cjs`, `tests/test_website.py`):** hardened `Vec3` and `ScenarioConfig` against `bool`, non-finite, `10**400` overflow, and truthy-string flags (`waterproof="false"`); added a pure-stdlib `scenario.main()` CLI (`--list`, presets, sandbox overrides, `--json`, `--output PATH` matching `handoff.json_bytes` byte-for-byte without importing `handoff`); extracted shared browser-safe worker helpers into `site/assets/python.js` (`stringifyStrictJson`, `clearPyodideGlobals`, `createPyodideLoader`, `askWorker`); hardened `scenario-worker.js` with pre-load single-read validation, `allow_nan=False`, boot retry, and `finally` global cleanup; added zero-upload `#download-trace` (`scenarioDownloadName()`, disabled when dirty/busy/loading) and stale-worker/`messageerror` guards to `scenario.html`/`scenario.js`; and added an offline Chromium + real vendored Pyodide E2E test (`tests/browser/scenario-sandbox.cjs`).
- **Task A3 (`src/follow_me/camera_view.py`, `site/assets/follow-worker.js`, `site/assets/camera.js`, `tests/test_camera_view.py`, `tests/js/follow-worker.test.mjs`, `tests/test_website.py`):** hardened `vertical_fov_deg()`, `CameraView.__init__()`, and `CameraView.step()` against `bool`, non-finite, underflowing `vfov_deg`, overflowing tiny heights (`1e-308`/`1e-160`), and negative heights while preserving `height == 0.0 -> readings == []`; hardened `follow-worker.js` with pre-load `kind` and single-read payload validation, `allow_nan=False`, `createPyodideLoader`, and `finally` cleanup of `setup_json`/`s`/`frame_json`/`f`; and fixed `camera.js` to use `askWorker()` with fatal worker reset, guard `#fov` aspect (`|| 4 / 3`) + `.catch(...)`, move `video.play()` inside `try` to prevent track leaks on failure, and terminate workers on `pagehide`.
- **Task A4 (docs & full verification):** replaced `python3 -c` one-liners in `docs/scenarios.md`, documented CLI/worker/camera hardening in `docs/camera.md`, `docs/simulation.md`, `docs/website.md`, `docs/project-context.md`, and `docs/progress.md`, and recorded Decision **D41** in `docs/decisions.md`. Round 1 adversarial hardening additionally closed tiny-aspect `180°` saturation / `half_tan=inf` (`camera_view.py`, `follow-worker.js`), stale-session async races via `state.session` (`camera.js`), `dt_s * max_frames` / step-distance overflow (`scenario.py`), boxed `Number(NaN)` / empty-error / `removeEventListener` guards (`python.js`), `--margin-sigmas -0.0` normalization (`replay.py`), and `"use strict"` / stdout / regex polish (`tests/browser/scenario-sandbox.cjs`). Verified: `pytest -q` **1734 passed, 18 skipped**; `node --test tests/js/*.test.mjs` **69 passed, 0 failed**; `docs_sync --check`, `settlement_007 check`, `bom --check`, and `compileall` exit `0`; `follow_me.website --vendor` built `87` files with all `15` generated `data/*.json` files 100% byte-identical to Wave 10; both `tests/browser/replay-forget.cjs` (`153` loopback GETs) and `tests/browser/scenario-sandbox.cjs` (`41` loopback GETs, real vendored Pyodide) passed with `0` unexpected requests / `0` page errors / `0` console errors; and offline Chromium (`155.0.8059.12`) layout audit across `scenario.html` and `camera.html` (`1280x900`, `600x900`, `390x844` × light & dark, `12/12` configs) passed with `0` errors and `0 px` horizontal overflow. Not claimed: hardware testing, flight readiness, or owner review.

## 2026-12-21 core-math-browser-e2e-001 plan & result (`agy/core-math-browser-e2e-001`, agent-run)

- **Scope:** stacked Wave 12 branch `agy/core-math-browser-e2e-001` off `agy/cli-workers-hardening-001` (`3d566e1`), keeping `origin/main`, all 44 protected files (`examples/`, `fabrication/`, `cad/`, `bom/`, `docs/survey-replay.md`, `src/follow_me/fleet_survey.py`), `website.py` (`PY_MODULES = 16`), `sitl_bridge.py`, `safety_supervisor.py`, `sim.py`, `recording.py`, `replay.py`, `tools/*`, `site/replay.html`, `site/assets/replay*.js`, `site/scenario.html`, `site/assets/scenario*.js`, `pyproject.toml` (`dependencies = []`), and all 15 generated `data/*.json` files byte-identical. Local commits only; no push, tag, PR, or merge.
- **Component A1 (Core Flight-Control Math Fail-Closed Hardening):** hardened `controller.py` (strict finite non-bool `Detection`/`Command`/`FollowController.__init__`/unconditional `forward_feed`, `deadband == 0.0` zero-division guard, fail-closed `_clamp()` returning `0.0` on non-finite/bool while keeping finite outputs byte-identical to `3d566e1`), `context.py` (`WeatherReport`, `_clamp01()` closing `_clamp01(NaN) == 1.0`, `attention()` validating `link_quality`/`gnss_quality`/`overrides` while preserving finite `[0.0, 2.0]` clamping, `apply_attention()`, `OpenMeteoProvider`, and `WeatherCache(ttl_s >= 0)`), `mode.py` (`ModeMachine.__init__` and pre-mutation `step()` timestamp validation), `motion.py` (`Pose`, `Motion`, `RiderTracker.__init__` with finite squared variances, pre-mutation `step()` `now`/`measured_at` checks, and non-negative variance clamping before `math.sqrt`), `companion.py` (`DronePose`, `CompanionFix`, `offset_estimate()`, `companion_estimate()`), `sources.py` (`camera_estimate()` and `estimate_to_detection()` raising `ValueError("estimate range must be positive")` on `est.range <= 0`), `council.py` (`Council.__init__`, `closer()`, `forward_feed()`), `geo.py` (finite non-bool validation + `haversine_m` domain clamping), `places.py` (`Place.__post_init__`, strict `load_places()`, `is_approaching()`), and `scenario.py` (`Vec3.length` `OverflowError` fallback for huge finite Python `int` coordinates), with TDD regression coverage across `tests/test_{controller,context,mode,motion,companion,fusion,places,scenario}.py` and defense-in-depth updates in `tests/test_{safety_supervisor,sitl_bridge}.py`.
- **Component A2 (Final 2 Browser Workers & Page Lifecycle Hardening):** refactored `site/assets/camera-worker.js` (`createDetectorLoader` boot-only reset preserving healthy ONNX sessions across per-frame errors, single-read `validateCameraPayload` enforcing exact `416*416*4 = 692,224` bytes + finite positive `scale`, `handleCameraMessage`, Worker-global guard) and `site/assets/parts-worker.js` (`createOpenScadLoader`, `validatePartsPayload` rejecting `NaN`/`Inf`/nested/`__proto__`/`constructor`/`prototype` overrides, `handlePartsMessage`, Worker-global guard), adding `tests/js/camera-worker.test.mjs` and `tests/js/parts-worker.test.mjs` (5/5 browser workers unit-tested in Node); hardened `site/assets/camera.js` (`!build.camera` disabling `#start`/`#photo`/`.file-btn`/`#fov`, zero-dimension/extreme-aspect photo rejection, live `#fov` photo re-evaluation guarded by `state.session`), `site/assets/parts.js` (migrated `renderInBrowser()` to shared `askWorker()` with `resetWorker()` on fatal errors/`pagehide`, cleared `state.timer` and bumped `state.renderId` in `selectPart()`, safe `decodeURIComponent` hash decoding), `site/assets/costs.js` (safe `decodeURIComponent` hash decoding), and `site/assets/style.css` (`.disabled`/`aria-disabled="true"` styles for `.btn`/`.file-btn`), with assertions in `tests/test_website.py`.
- **Component A3 (Offline Chromium `camera-photo.cjs` E2E & Docs):** added `tests/browser/camera-photo.cjs` (`"use strict";`, 4/4 interactive pages now covered by offline Chromium E2E) verifying `#marker svg`, synthetic PNG inference through real vendored `onnxruntime-web` + `yolox_nano.onnx` (fetched once) + `js-aruco2` + `Pyodide` (`camera_view.py`), `#fov` live photo re-run, corrupt/empty photo rejection and worker-preserving recovery, non-vendored (`build.camera: false`) disabled controls, and zero external requests; recorded Decision **D42** in `docs/decisions.md` and updated `docs/camera.md`, `docs/website.md`, `docs/project-context.md`, and `docs/progress.md`.
- **Round 1 & Round 2 adversarial hardening:** hardened `motion.py` (`to_local`/`to_body` finiteness checks, atomic staged predict/update with `dt**2`/`dt**3` `OverflowError` guards, `p00` catastrophic-cancellation fallback `(r / s) * p00`, and post-finite 2×2 PSD enforcement `p11 >= 0` + Cauchy–Schwarz `|p01| <= sqrt(p00) * sqrt(p11)`), `council.py` (subnormal `closer()` overflow fallback and `1e-100..1e100` fast-path + reordered overflow fallback in `forward_feed()`), `controller.py` (float coercion on huge finite Python `int`s), `geo.py` (float coercion after `_require_finite`), `places.py` (finiteness guard in `combined_attention()`), `camera-worker.js` (`Number.isFinite(INPUT / scale)`, single-read typed-array view validation, `isArrayBufferValue(buffer)` + `rgba.byteLength` checks), `camera.js` (clear `state.photo = null` on `start()` and guard `getUserMedia` error `#start` re-enable via `!state.cameraAvailable`), and `parts.js` (per-call `renderId` allocation in `rerender()` and `loadPrebuilt()` plus worker-identity-scoped `onFatal`).
- **Verification (agent-run, offline):** `compileall`, `docs_sync --check`, `settlement_007 check`, and `bom --check` all exit `0`; `node --test tests/js/*.test.mjs` **75 passed, 0 failed**; `pytest -q` **1967 passed, 18 skipped**; `follow_me.website --vendor` built `87` files with all `15/15` generated `data/*.json` files 100% byte-identical to `3d566e1`; all four offline Chromium (`155.0.8059.12`) E2E suites passed with `0` unexpected requests / `0` page errors / `0` console errors (`replay-forget.cjs` `154` GETs, `scenario-sandbox.cjs` `41` GETs, `camera-photo.cjs` `56` GETs, `parts-readiness.cjs` `25` GETs on `--render-previews` `99`-file build); and an 18-config Chromium layout + malformed-hash (`#%E0%A4%A`) audit across `camera.html`, `parts.html`, and `costs.html` (`1280x900`, `600x900`, `390x844` × light/dark) passed with `0` errors and `0 px` overflow. Not claimed: hardware testing, flight readiness, or owner review.

## 2026-12-21 sitl-param-audit-replay-001 plan & result (`agy/sitl-param-audit-replay-001`, agent-run)

- **Scope:** stacked Wave 13 branch `agy/sitl-param-audit-replay-001` off `agy/core-math-browser-e2e-001` (`4a75e1c`), keeping `origin/main`, all 44 protected files (`examples/`, `fabrication/`, `cad/`, `bom/`, `docs/survey-replay.md`, `src/follow_me/fleet_survey.py`), `website.py` (`PY_MODULES = 16`), `pyproject.toml` (`dependencies = []`), `sim.py`, `recording.py`, `replay.py`, `scenario.py`, `controller.py`, `council.py`, `context.py`, `mode.py`, `motion.py`, and `site/{replay,scenario,camera,parts,costs}.html` byte-identical. Local commits only; no push, tag, PR, or merge.
- **Component A1 (`src/follow_me/sitl_bridge.py` SHA-256 `0e38ed7ff06017dc46dbb6873ef0908d0bd9dc86e8e430a583d0ddb5b4a8946e`; `tests/test_sitl_bridge.py`):**
  - Expanded the pure-stdlib MAVLink 2 subset from 21 to 25 messages with four `common`-dialect messages (`PARAM_REQUEST_READ` 20, `CRC_EXTRA=214`, `<hBB16s`, 20B; `PARAM_VALUE` 22, `CRC_EXTRA=220`, `<fHH16sB`, 25B, documenting ArduPilot's `AP_ParamT::cast_to_float` numeric float-cast rather than PX4 bit-packing and non-NUL-terminated 16-byte ASCII `param_id` decoding; `VFR_HUD` 74, `CRC_EXTRA=20`, `<ffffhH`, 20B; `POWER_STATUS` 125, `CRC_EXTRA=203`, `<HHH`, 6B), verified byte-exact against `pymavlink.dialects.v20.common`.
  - Added `PARAM_ID_MAX_LEN = 16`, `MAV_PARAM_TYPE_*` (`1..10`), `MAV_POWER_STATUS_*` (`1, 2, 4, 8, 16, 32`), frozen snapshots `ParamValue`, `VfrHud`, and `PowerStatus` (`vcc_v`/`vservo_v` returning `None` on `<= 0` or `>= 65535`, bitflag properties), strict encoders (rejecting NUL in `str` `param_id`), and `MavlinkAdapter` decoding/getters (`param_value`, `param_values`, `param_value_fresh`, `vfr_hud`, `vfr_hud_fresh`, `power_status`, `power_status_fresh`, 4,096-entry parameter cache bound, fail-closed non-finite/empty rejection) plus `request_param_read()` (signing-aware, `_seq`-preserving on `no peer yet` / `OSError`).
  - Added black-box wire capture and deterministic offline replay (`CAPTURE_SCHEMA = "follow-me-mavlink-capture/1"`, `DEFAULT_MAX_CAPTURED_FRAMES = 50_000`, `_GLOBAL_POSITION_MSGIDS = {24, 33, 242}`, `CapturedFrame`, thread-safe bounded `RecordingTransport`, `export_capture_dict`, `dumps_capture_json` with `allow_nan=False`, cycle detection, `-0.0` normalization, and multi-frame MAVLink 1/2 `strip_global_position_frames`, strict `loads_capture_json` rejecting overflow floats, duplicate JSON keys, and contradictory strip flags, and `ReplayTransport` with monotonic non-negative external clock validation and strict bytes-only `send()`).
- **Component A2 (`src/follow_me/safety_supervisor.py` SHA-256 `dc129442b371d1ebf3c40e3f9c4699b1112f2f900aea4da932b913ee33e6bbb6`; `tests/test_safety_supervisor.py`):**
  - Added four opt-in default-off fail-closed GNSS/board-voltage gates (`min_gps_satellites` in `1..254`, `max_gps_hdop`, `max_gps_h_acc_m`, `min_board_voltage_v`, 9 fail-closed reason codes, reading `gps_raw()` / `power_status()` via `_call_health_fresh()` only when enabled).
  - Added opt-in local-only bounded decision audit trail (`SAFETY_AUDIT_SCHEMA = "follow-me-safety-audit/1"`, `SafetyDecisionRecord` storing strictly local EN + altitude + normalized commands with zero `lat`/`lon` and non-finite sanitization, `record_decisions=False`, `max_decision_log=10_000`, recording on every return path of `filter()`, `decision_log()`, `clear_decision_log()`, `audit_summary(include_decisions=False)` with `synthetic: True, flight_ready: False`).
- **Component A3 (`tools/sitl_bridge_live_harness.py` SHA-256 `ffcb15a5d50936a23cc8220cd8812b2e6b7fd7383475da6451c8457408a3a1ca`; `tests/test_sitl_bridge_live.py` SHA-256 `55a24247937f898dd2a10144dc39c4c01a5a87109cc58af6ff937a87c627e1b5`; `site/index.html`; `tests/test_website.py`):**
  - Added additive 17th live SITL scenario `--scenario param_audit_replay` (keeping `SR1_EXTRA2`/`SR1_EXTRA3` absent on all scenarios, with `param_audit_replay_decisions_match` verifying both aggregate and step-by-step per-decision parity), 19th live test `test_live_sitl_param_audit_replay_gate`, and 18th `#sitl-safety-matrix` row on `site/index.html`.
  - Sequential dual-profile live SITL passes after Round 1 hardening (`non_fatal=[]` on both reports, `sigterm_clean=True`, zero surviving `arducopter` processes):
    - `copter-4.6.3`: `param_audit_replay` **93/93** (`/tmp/follow-me-sitl-9mckmhp0/report.json`, `77.45 s` report span / `82.98 s` pytest wall, SHA-256 `d19c8295208629bd546f14cc96b917c1bcaae5c44d515a33309916d33324763d`: 7 safety params audited over serial1 with `count=1388`, `vcc_v=5.0`, `sats_low=7`, `h_acc_high=3.5 m`, `hdop=1.21`, `par_auto_disarm_s=15.4628 s`, `2705` captured frames / `0` dropped / `389` stripped on privacy export, exact live-vs-replay aggregate & per-decision `audit_summary()` parity `5` total / `3` passed / `2` clamped / `{"gps_h_acc_high": 1, "gps_satellites_low": 1}`, `framing_errors_delta=0`, `replay_framing_errors=0`, `unknown_msgid_count=1503`).
    - `copter-4.5.7`: `param_audit_replay` **93/93** (`/tmp/follow-me-sitl-hh4uiqxa/report.json`, `76.47 s` report span / `81.57 s` pytest wall, SHA-256 `caf849eca99add5d23339407d073e7063f42a27d4924ac0168ccd596d546d37d`: 7 safety params audited over serial1 with `count=1381`, `vcc_v=5.0`, `sats_low=7`, `h_acc_high=3.5 m`, `hdop=1.21`, `par_auto_disarm_s=15.4636 s`, `2670` captured frames / `0` dropped / `384` stripped on privacy export, exact live-vs-replay aggregate & per-decision `audit_summary()` parity `5` total / `3` passed / `2` clamped / `{"gps_h_acc_high": 1, "gps_satellites_low": 1}`, `framing_errors_delta=0`, `replay_framing_errors=0`, `unknown_msgid_count=1485`).
- **Verification (agent-run) & docs:** recorded Decision **D43** in `docs/decisions.md` and synced `docs/sitl-bridge.md`, `docs/safety.md`, `docs/project-context.md`, `docs/history.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/progress.md`, and `README.md`. Verified `compileall`, `docs_sync --check`, `settlement_007 check`, and `bom --check` all exit `0`; `node --test tests/js/*.test.mjs` **75 passed, 0 failed**; offline `pytest -q` **2004 passed, 19 skipped**; `pymavlink` byte-exact parity **4 passed** (`tests/test_sitl_bridge.py -k pymavlink`); and sequential dual-profile live `param_audit_replay` **93/93** on both `Copter-4.6.3` and `Copter-4.5.7`. Not claimed: PX4, other ArduPilot versions, hardware, flight readiness, or owner review.

### Wave 14 — Offline black-box audit CLI (`follow_me.blackbox`) & live harness export flags (`agy/blackbox-audit-cli-001`, 2026-12-21, agent-run)

- **Scope & hard invariants:** stacked on `agy/sitl-param-audit-replay-001` (`5afaf8d`, leaving `origin/main`, all 44 protected files, `sitl_bridge.py`, `safety_supervisor.py`, `website.py` `PY_MODULES = 16`, `site/*`, `pyproject.toml`, `tests/js/*`, and `tests/browser/*` byte-identical). Pure Python stdlib only; `flight_ready: false`; zero `lat`/`lon`/`latitude`/`longitude`/`lat_deg`/`lon_deg` keys in any `blackbox` JSON output; zero `SR1_EXTRA2`/`SR1_EXTRA3` added.
- **Component A1 (`src/follow_me/blackbox.py` SHA-256 `96fd161f46911d646c46850a772f590ea753705401a5e3e0e66c0230c619e9e1`; `tests/test_blackbox.py` — 30 tests):**
  - Added pure-stdlib offline black-box CLI (`python3 -m follow_me.blackbox`) composing unmodified public APIs of `sitl_bridge.py`, `safety_supervisor.py`, and `controller.Command` with bounded regular-file reads (`32`/`16`/`8` MiB + `256 B` key-file caps, `O_NOFOLLOW`, `O_NONBLOCK`, `O_BINARY`, rejecting symlinks, symlink parents, dirs, FIFOs, invalid UTF-8, duplicate JSON keys, `NaN`/`Inf`, `1e400`, and depth `> 256`), POSIX `dir_fd` staged atomic writes (`atomic_write_pairs` with compact-JSON output-cap fallback and bounded temp prefixes), and iterative O(1)-path forbidden-geo-key guards (`assert_no_forbidden_geo_keys`).
  - Subcommands: `inspect` (`follow-me-mavlink-inspect/1`, single/concatenated v1/v2 wire summary, chronological `ReplayTransport -> MavlinkAdapter` replay with optional `--signing-key-hex`/`--signing-key-file` via `MavlinkSigning(initial_timestamp=0)`, parameter cache, bounded 200-entry reassembled `STATUSTEXT`, manual-kill and sequence/stale/duplicate diagnostics, strictly local/health `telemetry_bounds`, geo-metadata redaction), `strip` (`follow-me-mavlink-strip/1`, fail-closed privacy/secret allowlist `filter_capture_frames_for_strip()` dropping IDs `24`/`33`/`242`, plaintext `256` `SETUP_SIGNING`, unknown/dialect frames like `178`/`164`/`49`, geo-bearing `COMMAND_LONG`, malformed frames, and forbidden geo metadata keys, round-trip verified; warns that stripping ID `24` removes GNSS telemetry needed for GNSS-gated `evaluate`), `evaluate` (`follow-me-safety-audit/1`, deterministic counterfactual `SafetySupervisor` replay from `--schedule` audit/4-or-5-key step JSON or mutually exclusive `--sample-hz`/`--probe-*` grids including `--probe-request-return-home`, exposing CLI circular/altitude `SafetyEnvelope` + all opt-in `SafetySupervisor` gates and Python `envelope=SafetyEnvelope(...)` for polygon/exclusion geofences), and `diff` (`follow-me-safety-audit-diff/1`, strict audit validation, exact swap antisymmetry on `record_decisions_change`/integer deltas/`before`/`after`, bounded step-by-step divergences comparing 5 outcome fields within `--float-tol` while ignoring 4 context fields, and CI `--fail-on-diff` exit `1`).
- **Component A2 (`tools/sitl_bridge_live_harness.py` SHA-256 `fcb59c42bc236650c9365617003f216d564c6d4792be188973c0bb50b31cd68f`; `tests/test_sitl_bridge.py` — 4 new tests):**
  - Added minimal additive `--capture-out`, `--capture-strip-global`, and `--audit-out` flags to `parse_args()` (fail-closed exit `2` on non-`param_audit_replay` scenarios, orphan `--capture-strip-global`, colliding/alias/hardlinked paths, or symlink/directory targets) reusing `filter_capture_frames_for_strip()`, `validate_output_destination()`, `check_distinct_output_paths()`, `assert_no_forbidden_geo_keys()`, and `atomic_write_pairs()` from `follow_me.blackbox`, with `build_exportable_live_audit()` timestamp alignment and pre-export report metric recording in `run_param_audit_replay_phase()`.
- **Verification (agent-run, offline) & docs:** recorded Decision **D44** in `docs/decisions.md` and synced `docs/sitl-bridge.md`, `docs/safety.md`, `docs/project-context.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/progress.md`, `docs/history.md`, and `README.md`. Verified `py_compile`, `docs_sync --check`, `settlement_007 check`, `node --test "tests/js/*.test.mjs"` (**75/75**), `pymavlink` parity (**4/4**), and full offline `pytest -q` (**2038 passed, 19 skipped**). Live dual-profile SITL round-trip verification runs separately via the opt-in harness. Not claimed: PX4, other ArduPilot versions, hardware, flight readiness, or owner review.

### Wave 15 — 29-message MAVLink 2 bridge, upstream black-box contracts & pilot RC takeover / motor saturation SITL gate (`agy/sitl-29msg-takeover-contracts-001`, 2026-12-22, agent-run)

- **Scope & hard invariants:** stacked on `agy/blackbox-audit-cli-001` (`922f54c`, leaving `origin/main`, all 44 protected files, `pyproject.toml`, `website.py` `PY_MODULES = 16`, `site/assets/*`, `tests/js/*`, and `tests/browser/*` byte-identical). Pure Python stdlib only; `flight_ready: false`; zero `lat`/`lon`/`uid`/`uid2`/`time_unix_usec` keys in `inspect`/`audit` JSON; `AUTOPILOT_VERSION` (148) & `SYSTEM_TIME` (2) excluded from `_STRIP_SAFE_MSGIDS`; zero `SR1_EXTRA2`/`SR1_EXTRA3` in harness params.
- **Component 1 (`src/follow_me/sitl_bridge.py` SHA-256 `4b7b00fe8647b80995a81f9834b6ffc713ae73217653a9c5f8f5a5dabdd990ed`; `tests/test_sitl_bridge.py`):** expanded the pure-stdlib MAVLink 2 subset from 25 to 29 messages (`SYSTEM_TIME` 2 `<QI` 12B `CRC_EXTRA=137`, `SERVO_OUTPUT_RAW` 36 `<I8HB8H` 37B/21B `CRC_EXTRA=222`, `NAV_CONTROLLER_OUTPUT` 62 `<5fhhH` 26B `CRC_EXTRA=183`, `AUTOPILOT_VERSION` 148 `<QQIIIIHH8s8s8s18s` 78B/60B `CRC_EXTRA=178` with `bytes_fields`), verified byte-exact against `pymavlink==2.4.50` (**5/5** parity tests); added `ServoOutputRaw`, `AutopilotVersion` (omitting `uid`/`uid2`), `NavControllerOutput`, `SystemTime` (tracking monotonic `time_boot_ms` rollbacks), `MAV_MODE_FLAG_GUIDED_ENABLED`, and `MAV_PROTOCOL_CAPABILITY_*`; promoted `CaptureEnvelope` + single-parse `loads_capture_envelope()`, unified MAVLink v1/v2 `WirePacket` + `iter_wire_packets()` + `MAVLINK_V1_STX`/`MAVLINK_V1_HEADER_LEN`, and `AltitudeSnapshot` + `MavlinkAdapter.altitude_snapshot()`.
- **Component 2 (`src/follow_me/safety_supervisor.py` SHA-256 `13e13e6b7ae27416bbab71a592d2b78284344bc8ca8e2e3a8d07cf94ce5d5c8c`; `tests/test_safety_supervisor.py`):** co-located public `validate_safety_audit()` beside `audit_summary()` and added 3 opt-in keyword-only gates (`max_servo_saturation_us` / `max_saturated_motors` / `servo_motor_channels`, `require_firmware_capabilities`, `max_system_time_rollback_ms`, all default `None`).
- **Component 3 (`src/follow_me/blackbox.py` SHA-256 `d473dacf11b86d8f907bd5060c0d340b4a9e2f4a5e0901b93ce9f4d7b328037c`; `tests/test_blackbox.py`):** refactored onto single-parse `loads_capture_envelope()`, unified `iter_wire_packets()`, `adapter.altitude_snapshot()`, public `MAV_MODE_FLAG_GUIDED_ENABLED`, and `validate_safety_audit()`, folded in `os.supports_dir_fd` capability checking, `os.fsync(entry.dir_fd)`, and escaped `reason_counts` keys, added IDs `36`/`62` to `_STRIP_SAFE_MSGIDS` while keeping `148`/`2` stripped, extended `inspect` with `autopilot_version` and servo/nav/clock-rollback bounds (omitting `uid`/`uid2`/`time_unix_usec`), and exposed all 5 new CLI flags in `evaluate`.
- **Component 4 (`tools/sitl_bridge_live_harness.py` SHA-256 `b4a24eb6dd7d5a1753924b62d9a7123d8d62710e9c8570ec368e356da0a79fc3`, `site/index.html`, `tests/test_website.py`, `tests/test_sitl_bridge_live.py` `7774d4d2184a148e44cebb04200a6cb6a1b69962b7afc4460b6b9362386bacbb`):** added opt-in `RcSender.mode_pwm = 1500` (ch 5), Scenario #18 `pilot_takeover_actuator` (also supporting `--capture-out`/`--audit-out`), Row #19 in `#sitl-safety-matrix`, and 20th live test `test_live_sitl_pilot_takeover_actuator_gate`.
- **Live dual-profile SITL & offline verification (agent-run):**
  - `pilot_takeover_actuator` passed **98/98** on both `copter-4.6.3` (`/tmp/follow-me-sitl-22rro125/report.json`, `80.24 s`, motor 1 `1592 -> 1935 -> 1794 us`) and `copter-4.5.7` (`/tmp/follow-me-sitl-r4x1ih29/report.json`, `79.23 s`, motor 1 `1593 -> 1879 -> 1803 us`), plus sequential dual-profile regressions `fence`/`altitude`/`polygon`/`exclusion`/`impaired_escalation`/`param_audit_replay` (**6/6** on `copter-4.6.3` in `486.33 s`; **6/6** on `copter-4.5.7` in `502.49 s`) and live `--capture-out`/`--audit-out` export piped through `follow_me.blackbox inspect`/`strip`/`evaluate`/`diff --fail-on-diff` (`identical: true`, `7/7` matching steps), with `0` orphan `arducopter` processes.
  - Recorded Decision **D45** in `docs/decisions.md` and synced `README.md`, `docs/sitl-bridge.md`, `docs/safety.md`, `docs/project-context.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/progress.md`, and `docs/history.md`. Verified `py_compile`, `pytest -q` (**2047 passed, 20 skipped**), `pymavlink` parity (**5/5**), `node --test "tests/js/*.test.mjs"` (**75/75**), `docs_sync --check`, and `settlement_007 check`. Not claimed: PX4, other ArduPilot versions, hardware, flight readiness, or owner review.

### Wave 16 — `blackbox` CLI `--envelope-file` & `gate` policy suite + zero-upload offline Safety-Audit Inspector (`agy/browser-audit-blackbox-gate-001`, 2026-12-22, agent-run)

- **Scope & hard invariants:** stacked on `agy/sitl-29msg-takeover-contracts-001` (`2b13f4c`, leaving `origin/main`, all 44 protected files, `pyproject.toml`, `src/follow_me/sitl_bridge.py`, `src/follow_me/safety_supervisor.py`, `tools/sitl_bridge_live_harness.py`, and `website.py` `PY_MODULES = 16` byte-identical). Pure Python stdlib + vanilla ES modules only; `flight_ready: false`; zero `lat`/`lon`/`latitude`/`longitude`/`lat_deg`/`lon_deg`/`uid`/`uid2`/`time_unix_usec` keys in generated JSON or `blackbox` output; zero `innerHTML`/`outerHTML`/`insertAdjacentHTML`/`document.write` in JS; zero external network requests.
- **Component A1 (`src/follow_me/blackbox.py` SHA-256 `2a01fb448d292c24d321e637361dfbdef5e962c19b7a0956715b3d851d8b2db8`; `tests/test_blackbox.py` — 39 tests):**
  - Added `ENVELOPE_SCHEMA = "follow-me-safety-envelope/1"`, `load_envelope_file()` (bounded `1 MiB` regular-file reader, `O_NOFOLLOW | O_NONBLOCK`, strict JSON rejecting duplicates/`NaN`/`Inf`/`1e400`/depth `> 256`, zero geo/privacy keys, `3..256` vertices per polygon, `<= 32` exclusion polygons), and `--envelope-file PATH` on `evaluate` strictly mutually exclusive with explicitly passed scalar envelope flags (`--max-radius-m`, `--min-altitude-m`, `--max-altitude-m`, `--home-east-m`, `--home-north-m` via `None` sentinel defaults), plus upfront `check_distinct_output_paths()` input-collision checks against `capture`, `schedule`, `envelope_file`, and `signing_key_file`.
  - Added `GATE_SCHEMA = "follow-me-blackbox-gate/1"`, `GATE_SUITE_SCHEMA = "follow-me-blackbox-gate-suite/1"`, `run_gate_suite()`, and `blackbox gate SUITE.json [--output PATH] [--json] [--max-frames N]` (bounded `<= 1 MiB` suite with `1..32` unique `id` cases, strict suite-directory relative regular-file path confinement rejecting absolutes/traversals/symlinks/non-regular files, upfront `check_distinct_output_paths()` input-collision checks across `suite` and every case input/baseline, whitelisted `gates` + `expect` checks including optional `baseline_audit` diff parity, public `assert_no_forbidden_privacy_keys()`, zero host paths, zero geo/privacy keys, `synthetic: True, flight_ready: False`, atomic `atomic_write_pairs()` output, exit `0`/`1`/`2`).
  - Fixed `--min-battery-remaining-pct` help string `(0..100)` + `0` CLI test, and folded in Wave 15 R3 minor test strengthenings (`strip_capture.__doc__` full token assertions and direct monkeypatch check for `evaluate_capture(..., output_path=None)` privacy guard).
- **Component A2 (`src/follow_me/website.py` SHA-256 `2a6e1c2f2c933b728f5e1a2bbedada0ccd1d9cc2eb2c4d34853b0e7b4a85e121`, `site/audit.html`, `site/assets/audit-files.js` `1de837fcbbea3f8bca1c6ce7f09b0169042b10ebba09296e1a4e4c0a50eac250`, `site/assets/audit.js` `3325c453286b92637f135b7a1213942082d0baa591ef12ad5874017c21b1f0ef`, `site/assets/style.css`, nav updates on all 7 `site/*.html` pages + Explore card on `site/index.html`, `tests/test_website.py`, `tests/js/audit-files.test.mjs`, `tests/browser/audit-viewer.cjs`):**
  - Added build-time `audit_examples_data()` (resolving `$TMPDIR` for symlinked temp dirs) generating three deterministic synthetic JSONs (`data/audit-example-inspect.json`, `data/audit-example-baseline.json`, `data/audit-example-diff.json`) while keeping `PY_MODULES = 16` unchanged (obeying D17).
  - Shipped pure ES module `audit-files.js` (`16 MiB` & pre-`JSON.parse` iterative strict JSON scanner enforcing depth `<= 256`, rejecting duplicate keys and shadowed/escaped forbidden geo & privacy keys, `Object.create(null)` prototype safety, exact schema/count/verdict reconciliation across all 4 schemas, ring-buffer `escalatedExact`, plus 2-file compare & `formatBlackboxDiffCommand()`) and zero-upload DOM-only `audit.js` (`<= 600`-node `NaN`-proof SVG local EN top-down + altitude plots, filterable/paginated decision, inspect, and divergence tables, synchronous `#forget-audit` DOM wipe, and `ImportRace` cancellation on invalid file selection).
- **Verification (agent-run, offline) & Component A3 docs:** recorded Decision **D46** in `docs/decisions.md` and synced `README.md`, `docs/website.md`, `docs/sitl-bridge.md`, `docs/safety.md`, `docs/project-context.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/progress.md`, and `docs/history.md`. Verified `py_compile`, `pytest -q` (**2059 passed, 20 skipped**), `node --test "tests/js/*.test.mjs"` (**82/82**), `docs_sync --check`, `settlement_007 check`, site build (`74` files), and offline Chromium E2E `tests/browser/audit-viewer.cjs` (`46/46` layout checks, `0px` overflow across `1280x900`/`600x900`/`390x844` light & dark on all 7 pages, zero console/page/network errors, light/dark desktop screenshots inspected). Not claimed: PX4, other ArduPilot versions, hardware, flight readiness, or owner review.

### Wave 17 — Modular `tools/sitl_harness/` package, universal 18-scenario `--capture-out` & Wave 16 R2 JS polish (`agy/sitl-harness-modular-capture-001`, 2026-12-23, agent-run)

- **Scope & hard invariants:** stacked on `agy/browser-audit-blackbox-gate-001` (`7204578`), leaving `origin/main`, all 44 protected files, `pyproject.toml` (`dependencies = []`), and **every file under `src/follow_me/*`** (including `website.py` `PY_MODULES = 16`, `sitl_bridge.py`, `safety_supervisor.py`, and `blackbox.py`) 100% byte-identical. `SR1_EXTRA2`/`SR1_EXTRA3` remain absent (`0`) across all 18 scenarios, and `Report` preserves verbatim `"harness": "follow-me-drone-agent/tools/sitl_bridge_live_harness.py"`.
- **Component A1 (`tools/sitl_harness/` package + 174-line shim `tools/sitl_bridge_live_harness.py` `7dee3e1d33eebdf552b3f6c03e26e7a5f35ea6378c6698bda35d83e34393bdab`):** decomposed the `15,537`-line monolith into an acyclic modular package (`__init__.py`, `config.py`, `params.py`, `helpers.py`, `observations_core.py`, `observations_advanced.py`, `runtime.py`, `cli.py`, and 7 scenario modules under `scenarios/`: `default.py`, `fences.py`, `failsafes.py`, `navigation.py`, `security_resilience.py`, `avoidance_health.py`, `audit_takeover.py`), preserving safe offline `getattr(_MAVLINK, ..., fallback)` (zero top-level `mavutil.mavlink.X`) and 100% of all 130 symbols accessed by `tests/test_sitl_bridge.py`.
- **Component A2 (Universal `--capture-out` & `--capture-strip-global` across all 18 scenarios + `tests/test_sitl_harness.py`):** unlocked `--capture-out` and `--capture-strip-global` across all 18 scenarios while keeping `--audit-out` strictly gated to `AUDIT_EXPORT_SCENARIOS = ("param_audit_replay", "pilot_takeover_actuator")` (`EXPORT_CAPABLE_SCENARIOS` preserved as alias), added upfront fail-closed destination & collision checks across `--capture-out`, `--audit-out`, and `--report`, cleared boot fragments after `startup_fresh`, passed `recorder or transport` to `default`'s `adapter_b`, snapshotted `recorder.frames()` before adapter close, and documented signed-scenario `SETUP_SIGNING` (256) retention vs fail-closed stripping in `--help`. Added 6 offline test suites in `tests/test_sitl_harness.py` covering the 130-symbol shim contract, acyclic DAG, 18-scenario CLI acceptance & collision rejection, capture-only signed/stripped round-trip, and `Report` path invariance.
- **Component A3 (Wave 16 R2 minor JS polish — `site/assets/audit-files.js` `a6594b586cbbd1a7f916e4fb455ba773d5828e24b3e497c7718f18fefc70a5ba`, `site/assets/audit.js` `92de9fe5885362321c33461b2159cc2e32b704e02f59694922`, `tests/js/audit-files.test.mjs`):** enforced `matching_steps <= compared_steps` and explicit own `before`/`after` properties + mismatch/length_mismatch side and index bounds in `validateDiff`, rejected `baseline_identical === false && passed === true` in `validateGate`, added direct-call `text`/`maxDepth` argument guards in `scanStrictJson`, and changed `drawAltitudePlot` ticks to overflow-safe `(spanAlt / 2) * i`.
- **Verification (agent-run) & Component A4 docs:** recorded Decision **D47** in `docs/decisions.md` and synced `README.md`, `docs/sitl-bridge.md`, `docs/project-context.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/progress.md`, and `docs/history.md`. Verified sequential dual-profile live SITL matrix (`default`, `fence`, `link_recovery`, `pilot_takeover_actuator`: **4/4** on `copter-4.6.3` in `329.57 s`, **4/4** on `copter-4.5.7`), live CLI universal `--capture-out --capture-strip-global` on both `default` (`1085` stripped frames, `0` framing/unknown errors) and `link_recovery` (`3181` stripped frames, `2788` signed frames verified, `0` framing/unknown errors, `0` `SETUP_SIGNING`/key leaks) with `0` orphan `arducopter` processes, `py_compile`, `pytest -q` (**2065 passed, 20 skipped**), `node --test "tests/js/*.test.mjs"` (**83/83**), `docs_sync --check`, `settlement_007 check`, site build (`74` files), and offline Chromium E2E `tests/browser/audit-viewer.cjs` (`46/46` layout checks, `0px` overflow across all 7 pages, zero console/page/network errors). Not claimed: PX4, other ArduPilot versions, hardware, flight readiness, or owner review.

### Wave 18 — 34-message MAVLink 2 bridge, sensor-health / pilot-stick-override / AHRS gates, Scenario #19 & Wave 17 R1 minor fixes (`agy/sitl-34msg-sensor-stick-override-001`, 2026-12-23, agent-run)

- **Scope & hard invariants:** stacked on `agy/sitl-harness-modular-capture-001` (`18f6fdc`), leaving `origin/main`, all 44 protected files, `pyproject.toml` (`dependencies = []`), and `website.py` `PY_MODULES = 16` untouched. Pure Python stdlib + vanilla ES modules only; `SR1_EXTRA2`/`SR1_EXTRA3` remain absent (`0`) across all 19 scenarios; zero geo/privacy/secret fields in any of the 5 new messages.
- **Component A1 (`src/follow_me/sitl_bridge.py` `dbb8ceecacd57f5d55302b95245a421aabf65bcce4697c0fe27f22e1dc07f1a1`; `tests/test_sitl_bridge.py`):** expanded MAVLink 2 subset from 29 to 34 messages (`SCALED_IMU` 26 `<Ihhhhhhhhhh` 24B `CRC_EXTRA=170`, `SCALED_PRESSURE` 29 `<Iffhh` 16B `CRC_EXTRA=115`, `MISSION_CURRENT` 42 `<HHBB` 6B `CRC_EXTRA=28`, `ATTITUDE_TARGET` 83 `<I4fffffB` 37B `CRC_EXTRA=22` `array_fields=(("q", 4),)`, `AHRS` 163 `ardupilotmega` `<7f` 28B `CRC_EXTRA=127` with zero `lat`/`lon`) verified byte-exact against `pymavlink==2.4.50` (**6/6** parity tests across all 34 messages); added frozen dataclasses (`ScaledImu` with `accel_norm_g`, `ScaledPressure`, `MissionCurrent`, `AttitudeTarget`, `AhrsStatus`, `RcChannels` with `channel_pwm(ch)`), exported `MAV_SYS_STATUS_SENSOR_*` constants + `CORE_SENSOR_HEALTH_MASK = 0x0020002F`, and added thread-safe getters/`*_fresh()` checks on `MavlinkAdapter` while leaving `RC_CHANNELS` kill-channel latching untouched.
- **Component A2 (`safety_supervisor.py` `1b77cb6ebbc42806aa447436571fd91271fa4732c58ef0622a2a78faf2908a1d`, `blackbox.py` `ca620ada3c3b6a73ad5e9f60b2999c7e24303712332134f29f88dc23afc43048`, `website.py` `00689c718c4c6015ec01f313377c87c38589d5d40edb64eef8cdfe535795354f`, `site/audit.html`, `site/assets/audit-files.js` `9d2404a733a61f17b2a22be6fa5aede6b8141abc4fa5ca6437c683445af68feb`, `site/assets/audit.js` `84b52ff25610902b63f4f0d5479692b08c20f7e25978b0393aa3ebc7c66395b0`, `tests/test_safety_supervisor.py`, `tests/test_blackbox.py`, `tests/js/audit-files.test.mjs`):** added 3 opt-in keyword-only `SafetySupervisor` gates (`require_sensor_health_mask`, `pilot_stick_deadband_us`/`pilot_stick_channels`/`pilot_stick_trim_us`, `max_ahrs_error_rp`, zero change to `follow-me-safety-audit/1` keys), added `{26, 29, 42, 83, 163}` to `_STRIP_SAFE_MSGIDS`, wired all 5 parameters into `blackbox.py` envelopes/evaluation/gate suites/CLI flags, extended `inspect_capture()` `telemetry_bounds` with 6 aggregate metrics (`imu_max_accel_g`, `baro_pressure_hpa`, `ahrs_max_error_rp`, `attitude_target_max_thrust`, `rc_max_stick_deflection_us`, `sys_status_unhealthy_samples`), and added optional strict validation + conditional UI cards in `audit-files.js`/`audit.js` preserving 100% compatibility with Wave 15–17 18-key inspect JSONs.
- **Component A3 (`tools/sitl_harness/scenarios/sensor_health.py` `70bdac9457e8e30515d2f3e6f194f3f209156287cd6f8379556802f9e5ee7b54`, `tools/sitl_harness/`, `tools/sitl_bridge_live_harness.py` `a78c5f60335dc3a797ac63d1e60aebd684dc91621760e392ea8eb34ee1f5d3c9`, `tests/test_sitl_harness.py`, `tests/test_sitl_bridge_live.py`):** added modular Scenario #19 (`sensor_health_stick_override`, `SCENARIOS` `18 -> 19`, `AUDIT_EXPORT_SCENARIOS` `2 -> 3`, `RcSender` `roll_pwm`/`pitch_pwm`/`yaw_pwm` defaulting to `1500`, 21st live test `test_live_sitl_sensor_health_stick_override_gate`), and closed all 6 Wave 17 R1 minor items with offline regression tests (`_load_shim_offline()` stub cleanup, acyclicity root/absolute intra-package checks, unconditional `args.report` validation, `reset_stop_state()`, `transport if recorder is None else recorder`, and post-phase `finally:` `--capture-out` export).
- **Component A4 & verification (agent-run):** added Row #20 (`sensor_health_stick_override`) to `site/index.html` `#sitl-safety-matrix` (`tests/test_website.py` `len(matrix_rows) == 20`), recorded Decision **D48** in `docs/decisions.md`, and synced `README.md`, `docs/sitl-bridge.md`, `docs/project-context.md`, `docs/FRONTIER_VS_ESTABLISHED.md`, `docs/progress.md`, and `docs/history.md`. Verified sequential dual-profile live `test_live_sitl_sensor_health_stick_override_gate` (**94/94** on both `copter-4.6.3` and `copter-4.5.7`, `0` orphan `arducopter` processes), live CLI `--capture-out --capture-strip-global --audit-out` piped through `follow_me.blackbox inspect`/`evaluate`/`diff --fail-on-diff` (`2588` stripped frames, all 5 new messages & 6 new `telemetry_bounds`, `0` framing/unknown errors, `identical: true` `7/7`), `py_compile`, `pytest -q` (**2070 passed, 21 skipped**), `pymavlink` parity (**6/6**), `node --test "tests/js/*.test.mjs"` (**84/84**), `docs_sync --check`, `settlement_007 check`, site build (`74` files), and offline Chromium E2E `tests/browser/audit-viewer.cjs` (`46/46` layout checks, `0px` overflow across all 7 pages, zero console/page/network errors). Not claimed: PX4, other ArduPilot versions, hardware, flight readiness, or owner review.
