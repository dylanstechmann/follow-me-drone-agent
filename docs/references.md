# References

Sources used for design. Add a line for each source actually used.

- PX4 Autopilot documentation: https://docs.px4.io
- ArduPilot documentation: https://ardupilot.org/dev/
- MAVSDK-Python: https://mavsdk.mavlink.io
- Open-Meteo weather API (planned weather source, field names to re-check): https://open-meteo.com/en/docs
- ExpressLRS (open-source 2.4 GHz radio link, planned manual override): https://www.expresslrs.org
- AM32 open-source ESC firmware and its list of supported microcontrollers (planned in-house ESC): https://github.com/am32-firmware/AM32
- PX4 Pixhawk hardware designs, reported as CC BY-SA 3.0. Verify in the official repository before reusing anything: https://github.com/pixhawk/Hardware
- JLCPCB, the low-markup PCB fab used as the planned production route: https://jlcpcb.com/
- Holybro, Heltec, RadioMaster, u-blox, Raspberry Pi, LCSC, DigiKey, Newark, Mouser, JC-Magnetics and other vendors appear in [parts-catalog.md](parts-catalog.md) with their price sources.

Website ([website.md](website.md)):

- GitHub Pages and GitHub Actions host and build the site: https://docs.github.com/en/pages
- three.js 0.186.1 (MIT licence), the 3D view on the parts page: https://threejs.org/
- OpenSCAD 2025.01.19 (GPL-2.0-or-later), the modelling language and renderer for the parts: https://openscad.org/ and https://github.com/openscad/openscad
- openscad-wasm-prebuilt 1.2.0, the WebAssembly build of OpenSCAD the site and `tools/render_parts.mjs` run: https://github.com/lorenzowritescode/openscad-wasm
- Manifold, the geometry engine inside that OpenSCAD build: https://github.com/elalish/manifold
- Pyodide 314.0.7 (MPL-2.0), CPython 3.14 compiled to WebAssembly, which runs the package's Python on the replay page: https://github.com/pyodide/pyodide and https://pyodide.org/. The Python standard library inside it is under the PSF licence: https://docs.python.org/3/license.html
- ISO 178 (plastics, flexural properties) is the source of the test bars' 80 x 10 x 4 mm shape. Only the shape is borrowed; the home test is not the standard's method.
- The chart colours, status colours and freshness ramp follow a colour-blind-checked palette from the data-visualization guidance the coding agent used, checked with its validator on 2026-10-26.

Camera ([camera.md](camera.md)):

- YOLOX (Apache-2.0), and the YOLOX-Nano ONNX model from release 0.1.1rc0. The figures for YOLOX-Nano (25.8 mAP on COCO, 0.91M parameters, 1.08 GFLOPs at 416) are from its README: https://github.com/Megvii-BaseDetection/YOLOX
- Ge, Liu, Wang, Li and Sun, "YOLOX: Exceeding YOLO Series in 2021", arXiv:2107.08430 (2021), checked against arXiv on 2026-10-27: https://arxiv.org/abs/2107.08430
- onnxruntime-web 1.30.0 (MIT), the runtime that runs the model in the browser and in Node.js: https://github.com/microsoft/onnxruntime
- js-aruco2 2.0.0 (MIT), which finds the printed marker and draws it for printing. It ports the ArUco library, and the marker comes from its ARUCO_MIP_36h12 dictionary: https://github.com/damianofalcioni/js-aruco2 and https://www.uco.es/investiga/grupos/ava/portfolio/aruco/
- COCO, the dataset the model was trained and scored on. Its annotations, including the person keypoints used to pick clearly visible people, are CC BY 4.0. Three validation photos were used for a local check, and a seeded sample of 500 for the range measurement in iteration 35. The photos stayed on the agent's machine: https://cocodataset.org/
- ncnn's benchmark results, including the Raspberry Pi Zero 2 W (BCM2710A1, 4 x Cortex-A53 at 1.0 GHz), read on 2026-10-27: https://github.com/Tencent/ncnn/blob/master/benchmark/README.md
- Licences of other detectors, as GitHub reports them, read on 2026-10-27:
  - Ultralytics YOLOv5, YOLOv8 and YOLO11: AGPL-3.0;
  - YOLOv7 and YOLOv9: GPL-3.0;
  - NanoDet: Apache-2.0;
  - Yolo-FastestV2: no licence.

Recordings and simulation ([simulation.md](simulation.md)):

- GPX 1.1, the track format the importer reads: https://www.topografix.com/GPX/1/1/
- GPSLogger for Android writes `hdop` from the receiver's NMEA output, so it is the unitless dilution of precision, and it is sometimes missing (its GPX writer, `Gpx10FileLogger.java`, and its FAQ on missing fields, read on 2026-10-26): https://github.com/mendhak/gpslogger
- OsmAnd stores the phone's location accuracy in meters in the track point's `hdop` field (`SavingTrackHelper.java`, read on 2026-10-26): https://github.com/osmandapp/OsmAnd
- OsmAnd for iPhone does the same, from `horizontalAccuracy`, and names itself "OsmAnd Maps" in the file (`OASavingTrackHelper.mm` and `OAAppVersion.m`, read on 2026-10-26): https://github.com/osmandapp/OsmAnd-iOS
- Open GPX Tracker for iPhone saves position, time and altitude, but no accuracy (`GPXTrackPoint+MapKit.swift`, read on 2026-10-26): https://github.com/merlos/iOS-Open-GPX-Tracker

Rules and places (found by agent web searches on 2026-10-26, not confirmed with the organisations):

- FAU Environmental Health and Safety, drone safety page (undated): https://www.fau.edu/ehs/info/drone-safety.pdf
- Boca Raton Airport, drone notification procedures (LAANC): https://bocaairport.com/drone-notification-procedures/
- Boca Raton Airport overview: https://en.wikipedia.org/wiki/Boca_Raton_Airport
- FAU Lab Schools' drone teams (the only FAU drone club the search found, at K-12 level): https://www.fau.edu/newsdesk/articles/fau-lab-schools-drone-teams-fly-high-in-state-national-competitions.php

Offline handoff export ([scenarios.md](scenarios.md)):

- The owner's separate `aerial-workload-study` project supplies the read-only `synthetic-aerial-handoffs/1` JSON Schema and README consumer semantics, reviewed on 2026-11-26. The exporter records that versioned contract but does not import code, read schema files, or depend on a sibling path at runtime.

Settlement-001 cross-repo ledger ([settlement-001.md](settlement-001.md)):

- The owner's separate `habitat-resource-sandbox` project defines the synthetic `settlement-scenario/1` and `settlement-contribution/1` contract and supplies the vendored `examples/settlement-001/scenario.json` (`settlement-001`, 2026-12-01). `follow_me.settlement` validates against the vendored local file and does not import sibling repository code at runtime.

Settlement-002 multi-site cross-repo ledger ([settlement-002.md](settlement-002.md)):

- The owner's separate `habitat-resource-sandbox` project defines the synthetic 7-site `settlement-scenario/2` and `settlement-contribution/2` contract and supplies the vendored `examples/settlement-002/scenario.json` (`settlement-002`, 2026-12-01). `follow_me.settlement_multisite` validates against the vendored local file, formats the unprinted CAD/BOM fabrication-bay handoff manifest (`follow-me-drone-agent/parts-fab-handoff/1`) targeting `open-construction-equipment`'s `fabrication_bay_time` service, and does not import sibling repository code at runtime.

Settlement-003 operations and longevity cross-repo contract ([settlement-003.md](settlement-003.md)):

- The owner's separate `habitat-resource-sandbox` project defines the synthetic 9-site `settlement-operations-scenario/1` and `operations-contribution/1` contract and supplies the byte-exact vendored `examples/settlement-003/scenario.json` and `src/follow_me/settlement_operations.py` (`settlement-003`, 2026-12-01). `follow_me.settlement_ops` validates against the vendored local files and does not import sibling repository code at runtime. The scenario's hallmarks vocabulary cites López-Otín et al. (2023), *Hallmarks of aging: An expanding universe*, Cell 186(2):243–278, doi:10.1016/j.cell.2022.11.001 (`follow-me-drone-agent` emits `longevity_links: []` with an explanatory `longevity_note`).

Settlement-004 operations, spares fabrication, and solar charging coupling ([settlement-004.md](settlement-004.md)):

- The owner's separate `habitat-resource-sandbox` project defines the synthetic 9-site, 20-repo `settlement-operations-scenario/2` and `operations-contribution/2` contract and supplies the byte-exact vendored `examples/settlement-004/scenario.json` and `src/follow_me/settlement_004_contract.py` (`settlement-004`, 2026-12-02). `follow_me.settlement_004` emits `examples/settlement-004/spares-fab-coupling.json` (`follow-me-drone-spares-fab-coupling/1`, referencing `open-construction-equipment`'s `drone_airframe_and_mount_spares` / `WO-DRN-001` fabrication-bay slot and `rural-florida-agriculture`'s midday `11:30–12:30` `1 kW` `6 kWh/wk` `dry-yard-drone-pad` solar charging block) and `examples/settlement-004/operations-contribution.json` strictly from local repository files without importing sibling code at runtime. The scenario's hallmarks vocabulary cites López-Otín et al. (2023), *Hallmarks of aging: An expanding universe*, Cell 186(2):243–278, doi:10.1016/j.cell.2022.11.001 (`follow-me-drone-agent` emits `longevity_links: []` with an explanatory `longevity_note`).

Settlement-005 operations, spares/solar coupling v2, and blank R3 calibration worksheets ([settlement-005.md](settlement-005.md)):

- The owner's separate `habitat-resource-sandbox` project defines the synthetic 9-site, 14-repo `settlement-operations-scenario/3` and `operations-contribution/3` contract (with 6 pruned `settlement-004` repositories recorded read-only in `retired_repos`) and supplies the byte-exact vendored `examples/settlement-005/scenario.json` and `src/follow_me/settlement_005_contract.py` (`settlement-005`, 2026-12-02). `follow_me.settlement_005` emits `examples/settlement-005/spares-fab-coupling-v2.json` (`follow-me-drone-spares-fab-coupling/2`, reconciling `open-construction-equipment`'s `WO-DRN-001` recurring schedule separately from the setup-inclusive one-time 4-part CAD commissioning kit alongside `rural-florida-agriculture`'s midday `6 kWh/wk` solar dock block), `examples/settlement-005/r3-calibration-worksheets.json` (`follow-me-drone-r3-calibration-worksheets/1`, owner-ready blank non-authorizing `follow-me-drone-agent/print-measurement/1` templates), and `examples/settlement-005/operations-contribution.json` strictly from local repository files without importing sibling code at runtime. The scenario's hallmarks vocabulary cites López-Otín et al. (2023), *Hallmarks of aging: An expanding universe*, Cell 186(2):243–278, doi:10.1016/j.cell.2022.11.001 (`follow-me-drone-agent` emits `longevity_links: []` with an explanatory `longevity_note`).
- The owner's separate `habitat-resource-sandbox` project defines the synthetic 9-site, 14-active-repo (plus 6 retired `settlement-004` repos pinned read-only in `retired_repos`) `settlement-operations-scenario/4` and `operations-contribution/4` contract (primary tie-break policy `prefer_non_humanoid_stationary_first`) and supplies the byte-exact vendored `examples/settlement-006/scenario.json` and `src/follow_me/settlement_006_contract.py` (`settlement-006`, 2026-12-02). `follow_me.r3_tolerance_analyzer` and `follow_me.settlement_006` emit `examples/settlement-006/r3-tolerance-and-weather-analysis.json` (`follow-me-drone-r3-tolerance-and-weather-analysis/1`) and `examples/settlement-006/operations-contribution.json` strictly from local repository files without importing sibling code at runtime.
- The owner's separate `habitat-resource-sandbox` project defines the synthetic 9-site, 14-active-repo (plus 6 retired `settlement-004` repos pinned read-only in `retired_repos`) `settlement-operations-scenario/5` and `operations-contribution/5` contract (primary tie-break policy `prefer_non_humanoid_stationary_first`) and supplies the byte-exact vendored `examples/settlement-007/scenario.json` and `src/follow_me/settlement_007_contract.py` (`settlement-007`, 2026-12-03). `follow_me.r3_spc_batch_harness` and `follow_me.settlement_007` emit `examples/settlement-007/r3-spc-batch-and-lip-trade.json` (`follow-me-drone-r3-spc-batch-and-lip-trade/1`) and `examples/settlement-007/operations-contribution.json` strictly from local repository files without importing sibling code at runtime.

Fabrication readiness and headless previews ([fabrication-readiness.md](fabrication-readiness.md)):

- PrusaSlicer 2.7.2 (Ubuntu 24.04 package `2.7.2+dfsg-1build2`, AGPL-3.0-only), used headlessly for R2 filament-mass and print-time estimates: https://github.com/prusa3d/PrusaSlicer
- Blender 4.0.2 (Ubuntu 24.04 package `4.0.2+dfsg-1ubuntu8`, GPL-2.0-or-later), used headlessly with Cycles CPU and its built-in glTF 2.0 exporter for build-time turntable PNG previews and GLB models: https://www.blender.org/

MAVLink 2 bridge and live SITL harness ([sitl-bridge.md](sitl-bridge.md)):

- MAVLink packet serialization, framing, CRC-16/MCRF4XX, CRC_EXTRA, field order, payload truncation and incompatibility flags, read 2026-12-09: https://mavlink.io/en/guide/serialization.html
- MAVLink common message set for HEARTBEAT (0), LOCAL_POSITION_NED (32), RC_CHANNELS (65), SET_POSITION_TARGET_LOCAL_NED (84) and ALTITUDE (141), read 2026-12-09: https://mavlink.io/en/messages/common.html
- MAVLink GUIDED custom mode, `MAV_CMD_COMPONENT_ARM_DISARM` parameter 2 (force magic 21196), EKF status flags and message-definition intervals, read 2026-12-11: https://mavlink.io/en/messages/common.html
- ArduPilot `SRx_` stream-rate parameters and MAVLink data requests, read 2026-12-11: https://ardupilot.org/dev/docs/mavlink-requesting-data.html
- ArduPilot Copter `Copter-4.6.3` SITL source at commit `92b0cd788ec29406f26c6f9c31d5ceedbd1cc538`, built under `/tmp` and used only by the opt-in harness, read 2026-12-11: https://github.com/ArduPilot/ardupilot/tree/92b0cd788ec29406f26c6f9c31d5ceedbd1cc538
- `pymavlink` 2.4.50 from PyPI, used only by the GCS side of the opt-in harness, imported by the setup script for its version guard, and optionally imported by the offline regression test, read 2026-12-11: https://pypi.org/project/pymavlink/2.4.50/
- MAVLink 2 message signing (`MAVLINK_IFLAG_SIGNED`, 13-byte link_id + 48-bit 10 µs 2015-01-01 epoch timestamp + 48-bit SHA-256 signature, 60 s new-stream window, `SETUP_SIGNING` ID 256), `STATUSTEXT` (ID 253), `SYS_STATUS` (ID 1), `ATTITUDE` (ID 30), `COMMAND_LONG` (ID 76), `COMMAND_ACK` (ID 77), `FENCE_STATUS` (ID 162), and polygon inclusion/exclusion fence items (`MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION` 5001, `MAV_CMD_NAV_FENCE_POLYGON_VERTEX_EXCLUSION` 5002), cross-checked against pinned `pymavlink==2.4.50` and `Copter-4.6.3` source, 2026-12-13: https://mavlink.io/en/guide/message_signing.html and https://mavlink.io/en/services/fence.html
- MAVLink common message definitions for `GPS_RAW_INT` (ID 24, `CRC_EXTRA=24`), `GLOBAL_POSITION_INT` (ID 33, `CRC_EXTRA=104`), `EXTENDED_SYS_STATE` (ID 245, `CRC_EXTRA=130`, `MAV_LANDED_STATE`), and `COMMAND_LONG` commands `MAV_CMD_NAV_LAND` (21), `MAV_CMD_DO_SET_MODE` (176), and `MAV_CMD_SET_MESSAGE_INTERVAL` (511), plus ArduPilot `FS_EKF_ACTION`, `FENCE_ACTION=4` (`BRAKE`), and `BATT_FS_CRT_ACT` parameters, cross-checked against pinned `pymavlink==2.4.50` and `Copter-4.6.3` source, 2026-12-13: https://mavlink.io/en/messages/common.html and https://ardupilot.org/copter/docs/parameters.html
- MAVLink common message definitions for `DISTANCE_SENSOR` (ID 132, `CRC_EXTRA=85`, `MAV_SENSOR_ROTATION_PITCH_270=25`), `HOME_POSITION` (ID 242, `CRC_EXTRA=104`, `q=NaN` unknown-orientation convention), `OBSTACLE_DISTANCE` (ID 330, `CRC_EXTRA=23`, 72-bin `MAV_FRAME_BODY_FRD=12`), `MAV_CMD_REQUEST_MESSAGE` (512), and `MAV_SYS_STATUS_SENSOR_PROXIMITY` (`0x4000000`), plus ArduPilot `PRX1_TYPE=2`, `AVOID_ENABLE=2`, `AVOID_MARGIN`, `AVOID_BEHAVE`, `RNGFND1_TYPE=100`, `FENCE_ACTION=0`, and disarmed `SETUP_SIGNING` key rotation (`GCS_Signing.cpp`), cross-checked against pinned `pymavlink==2.4.50` and `Copter-4.6.3` source, 2026-12-14: https://mavlink.io/en/messages/common.html and https://ardupilot.org/copter/docs/parameters.html

Colab offline benchmarks ([colab-benchmarks.md](colab-benchmarks.md)):

- Megvii YOLOX release `0.1.1rc0` official Apache-2.0 ONNX exports (`yolox_nano.onnx`, `yolox_tiny.onnx`, `yolox_s.onnx`), cryptographically pinned by SHA-256 in `tools/colab/detector_bakeoff.py` and evaluated ephemerally on Colab on 2026-12-29: https://github.com/Megvii-BaseDetection/YOLOX/releases/tag/0.1.1rc0
- Torchvision `0.29.1` `SSDLite320-MobileNetV3-Large` pretrained COCO detector (BSD-3-Clause), evaluated ephemerally on Colab on 2026-12-29: https://pytorch.org/vision/stable/models/generated/torchvision.models.detection.ssdlite320_mobilenet_v3_large.html
- ONNXRuntime `1.32.0` (MIT) CPU inference, `onnxruntime.quantization.quantize_dynamic` (`QUInt8`), and `onnxruntime.quantization.quantize_static` (`QuantFormat.QDQ`, `CalibrationMethod.MinMax`), plus `onnx` (Apache-2.0) for selective depthwise/head Conv node inspection during Decision D58 static QDQ follow-up, used offline on Colab on 2026-12-29 and 2027-01-02: https://github.com/microsoft/onnxruntime and https://github.com/onnx/onnx
- PyTorch `2.14.1` (BSD-3-Clause), used offline on Colab for vectorized 150,000-episode wind/dropout Monte Carlo screening and 300,000-episode paired altitude-hold & ±30 m corridor Monte Carlo ablation (re-verified bit-for-bit against pure-stdlib `follow_me.safety_wind.simulate_3d_wind()` on the worst-50 baseline and worst-25 corridor+altitude-hold seeds): https://pytorch.org/
- COCO `val2017` `person_keypoints_val2017.json` (CC BY 4.0 annotations; 500-photo seeded test sample `seed=2026`, `1,950` people, plus a disjoint 100-photo calibration subset for Decision D58 static QDQ calibration; images stayed strictly on ephemeral Colab disk and were deleted on teardown): https://cocodataset.org/
