# The camera

The camera is one of the council's sources. A person detector finds people in a frame and draws a box around each. `sources.camera_estimate` turns the rider's box into a position relative to the drone. Like the rest of the repo, this was written by AI coding agents at the owner's direction. No camera has flown, and no detector has been measured on a real ride.

## What exists (2026-10-27)

- **A simulated camera.** `sim.Camera` sees the rider in view and within 60 m using the COCO `MEASURED_RECALL` curve (with opt-in `crop=True` using `MEASURED_RECALL_CROP`, or any of the five immutable permissive-licence profiles in `sim.DETECTOR_PROFILES` via `Camera.for_profile()`), and passes its boxes through `camera_estimate`. By default it is idealised with no other people and no wrong detections; an opt-in synthetic bystander false-positive injection (`false_positive_rate > 0`) exists solely for offline outlier-gate tests. See [simulation.md](simulation.md).
- **A person detector that runs in the browser and in Node.js.** YOLOX-Nano runs in onnxruntime-web, and `site/assets/detector.js` prepares the frame and decodes the model's output. Its decoding is tested with Node's test runner (`tests/js/detector.test.mjs`), also in CI.
- **A timing tool.** `node tools/detect_bench.mjs [VENDOR_DIR]` times the detector on whatever machine runs it, for example a Raspberry Pi.
- **The website's camera page** (`site/camera.html`), described below.
- **A measurement of how far it can see**, on 500 COCO photos (below), and a tool to repeat it.
- **Not yet:** a camera on a drone and detection measured on real rides. Cropping around the expected rider exists in the simulation and the camera page, but it has not run on a drone.

## The detector

| | |
|---|---|
| Model | YOLOX-Nano, the authors' own ONNX export from release 0.1.1rc0 (3.7 MB) |
| Licence | Apache-2.0 |
| Input | 416 x 416 pixels: the frame scaled to fit, pinned to the top left, the rest filled with grey (114), passed as raw BGR values |
| Published quality | 25.8 mAP on COCO, with 0.91 million parameters and 1.08 GFLOPs (the YOLOX README) |
| Runtime | onnxruntime-web 1.30.0 (MIT), WebAssembly, one thread |

Why this model:
- **The licence.** YOLOv5, YOLOv8 and YOLO11 (Ultralytics) are AGPL-3.0, and YOLOv7 and YOLOv9 are GPL-3.0. Either would bind the project's code to those terms. Yolo-FastestV2 has no licence, so it cannot be used. NanoDet (Apache-2.0) is the other good candidate. These licences are as GitHub reports them, read on 2026-10-27.
- **The size.** It is small enough for a Pi-class computer and a browser tab.

The build downloads the model from the YOLOX release, checked against a sha512 hash taken when it was first downloaded, because GitHub publishes none. Neither the model nor the runtime is kept in git.

## Speed

| Where | Time per frame | Source |
|---|---|---|
| This machine (Intel i9-11980HK), Node.js, one thread | About 70 ms | `tools/detect_bench.mjs`, 2026-10-27 |
| The same machine, headless Chromium | 71 to 119 ms | The check below |
| Raspberry Pi Zero 2 W, ncnn, 4 threads | About 250 ms, about 4 frames a second, **an estimate** | ncnn's published benchmark on that board has NanoDet-m at 166 ms for 0.72 GFLOPs. YOLOX-Nano needs 1.08 GFLOPs, so scaling by compute gives about 250 ms. |

onnxruntime or WebAssembly on the Pi would be slower than ncnn. A few frames a second is enough to correct the GPS fixes, with the Kalman filter carrying the estimate between frames. It needs measuring: run the timing tool on a Pi. On a Pi it measures WebAssembly, which gives an upper bound.

## How far it can see (iteration 35)

`tools/detector_recall.py` ran the detector on a seeded sample of 500 COCO validation photos with people (1,950 people; crowd regions do not count). It matched each detection to the hand-drawn boxes, needing an IoU of 0.5 or more. The share found depends on a person's height in the detector's 416-pixel input. For a 1.75 m person in a 4:3 frame from a 70 degree camera, that height is 520 divided by the distance in meters.

At the camera page's score threshold of 0.35, with 0.33 wrong detections per photo:

| Height in the input | Distance, 70 degree camera | All people | Clearly visible |
|---|---|---|---|
| 128 px and up | Under 4 m | 89% of 497 | 92% of 355 |
| 96 to 128 px | 4 to 5 m | 82% of 165 | 91% of 115 |
| 64 to 96 px | 5 to 8 m | 69% of 270 | 80% of 157 |
| 48 to 64 px | 8 to 11 m | 66% of 163 | 80% of 75 |
| 32 to 48 px | 11 to 16 m | 47% of 231 | 59% of 49 |
| 24 to 32 px | 16 to 22 m | 31% of 131 | Too few |
| 16 to 24 px | 22 to 32 m | 12% of 183 | Too few |
| 12 to 16 px | 32 to 43 m | 5% of 118 | Too few |
| Under 12 px | Over 43 m | 1% of 192 | Too few |

"Clearly visible" means 10 or more of COCO's 17 body points marked, a proxy for a person not hidden behind something.

Limits of this measurement:
- COCO photos are not a drone's view of a skater from behind.
- Small people in COCO are often partly hidden, so the all-people figures are cautious for a rider in clear view.
- A score threshold of 0.25 finds a few points more, with 0.51 wrong detections per photo. A threshold of 0.5 finds fewer, with 0.15.

What it means:
- The simulated camera's first numbers (seen 90% of the time out to 30 m) were far too optimistic. The simulation now uses the all-people column ([simulation.md](simulation.md)).
- At phone accuracy, the safety margin keeps the drone 15 to 40 m back, where the rider is seldom found, so the estimate stays uncertain. That is a trap.
- Running the detector on a crop around the rider breaks the trap, measured below.
- A narrower lens did worse in the simulation. That result is confounded: the controller sets its distance from how much of the frame the rider fills, so a narrower lens also moves the follow distance out.

To repeat the measurement, see the steps at the top of `tools/detector_recall.py`. The photos stay on the machine that runs it.

### Cropping around the rider (iteration 37)

The same 500 photos were run once per drawn person, on a square crop around them: three times their height, at least 160 pixels, inside the photo. Each crop was enlarged to the detector's input. No camera detail is added, which is what a 640 x 480 webcam can do.

At a score of 0.35:

| Height in the whole-photo input | Whole photo | Crop |
|---|---|---|
| 128 px and up | 89% | 89% |
| 96 to 128 px | 84% | 84% |
| 64 to 96 px | 68% | 79% |
| 48 to 64 px | 64% | 73% |
| 32 to 48 px | 46% | 70% |
| 24 to 32 px | 31% | 66% |
| 16 to 24 px | 12% | 57% |
| 12 to 16 px | 5% | 47% |
| 8 to 12 px | 1% | 53% |
| Under 8 px | 1% | 22% |

The whole-photo column differs from the table above by up to 2 points, because the tool now draws both modes through one function.

How to read it:
- **Small people gain most.** At the detector's coarsest grid, 8 pixels, a small person covers one or two cells, and enlarging gives it more to see.
- **It is an upper bound.** The crops were centred on the drawn box. On the drone, a crop would centre on the council's estimate. The simulation applies the gain only when the rider falls inside such a crop.
- **More pixels would help more.** A camera with spare pixels, cropping from a 1080p or larger frame, would add real detail as well.

In the simulation (iteration 38), cropping took a 4 m/s follow at phone accuracy from 36.8 m behind with 4% tracking to 15.7 m with 65% tracking. See [simulation.md](simulation.md).

### Permissive-licence model bake-off & INT8 quantization (2026-12-29 / 2027-01-02, Colab offline)

An offline Colab comparison ([colab-benchmarks.md](colab-benchmarks.md), Decision D56) re-evaluated the exact same seeded 500-photo `COCO val2017` sample (`1,950` people) across six strictly Apache-2.0 / BSD-3-Clause configurations (`YOLOX-Nano` FP32 & dynamic INT8, `YOLOX-Tiny` FP32 & dynamic INT8, `YOLOX-S 640` FP32, and `SSDLite320-MobileNetV3-Large` FP32; zero AGPL/GPL models). It replicated the browser `YOLOX-Nano` whole-frame bins within `~1.6` percentage points (`±2%`) and crop bins within `~3` percentage points, confirmed that `YOLOX-Nano` (`3.66 MB`) with `3×` crop-zoom (`59.0%` at `16–24 px`, `52.9%` at `8–12 px`) outperforms whole-frame `YOLOX-S 640` (`47.0%` / `21.8%`) on distant people, showed that naive ONNX dynamic QUInt8 collapses depthwise-separable `YOLOX-Nano` (`53.79% -> 0.15%`) while compressing standard-conv `YOLOX-Tiny` `3.9×` (`20.22 -> 5.16 MB`, retaining `60.10%` recall and extending `>= 50%` whole-frame range to `16.25 m`), and confirmed `SSDLite320` drops to `0.0%–6.1%` in `16–48 px`. A follow-up Colab quantization study (Decision **D58**, [colab-benchmarks.md](colab-benchmarks.md) Section 4) measured `3×` crop-zoom on `YOLOX-Tiny` dynamic INT8 at **`76.05%`** overall (`64.48%` at `16–24 px`, matching FP32 `YOLOX-Tiny`'s `75.95%` at `1/4` the file size) and tested static QDQ INT8 on `YOLOX-Nano` calibrated with `100` disjoint COCO photos, yielding an honest negative finding (`0.05%` full QDQ, `0.41%` selective QDQ keeping `36` depthwise/head nodes in FP32 — keep `YOLOX-Nano` FP32 or use `YOLOX-Tiny` INT8). Decisions **D57–D58** wire the five operational profiles (`yolox_nano`, `yolox_tiny`, `yolox_tiny_int8` now with `crop_recall` unlocked, `yolox_s`, `ssdlite320` whole-frame-only) into `sim.DETECTOR_PROFILES` / `Camera.for_profile()` / `recording.py` / `site/replay.html` and render all six models plus the static QDQ follow-up in a read-only DOM-only comparison table (`#colab-benchmarks-section`, loaded from build-generated `data/colab-benchmarks.json`) at the bottom of `site/camera.html`. Target Raspberry Pi / Pixel 8a latency and real aerial footage remain unmeasured.

## A check on real photos

In a headless browser, the detector ran on three photos from COCO's validation set, the set its published score comes from:
- It found 1, 11 and 4 people, with the boxes where the people were. One photo was a crowded group of 11.
- That confirms the input format: raw BGR values, padded at the top left.

The photos were used only on the agent's machine and are not in the repo.

## The camera page

On the website, the visitor starts their camera or chooses a photo:
1. A worker runs the detector on each frame (`site/assets/camera-worker.js`).
2. js-aruco2 (MIT) looks for the printed marker: ArUco marker 0 from the `ARUCO_MIP_36h12` dictionary, which the page draws for printing.
3. The marker starts the follow, for the person whose box holds the marker's centre (`site/assets/rider.js`). After that, the same person is followed by box overlap from frame to frame, even when the marker is too small to read: a 15 cm marker is about 7 pixels wide at 10 m on a 640-pixel webcam. The follow stops if the person is lost for a second, or if two people overlap the rider's last box; it never guesses between people. Without the marker, nobody is followed.
   - While the rider is followed, or briefly waited for, the detector looks at a crop around their last box: three times their height, at least 160 pixels, enlarged. Otherwise it looks at the whole frame.
   - A rider who is lost this frame is not drawn sharp and gets no box sent on, because someone else may stand where they were.
4. The picture is drawn blurred, by shrinking and enlarging it, and only the rider's box is drawn sharp on top. A person the detector missed stays blurred.
5. The rider's box, as shares of the frame, goes to the repo's own Python, run in the tab by Pyodide. `follow_me.camera_view.CameraView` keeps one council between frames, so a hidden marker walks down the modes in seconds, as on the drone. The page shows the estimate, the safety margin, the mode and the command.
   - `camera_view.py` validates finite non-boolean inputs (`hfov_deg`, `aspect`, `now`, and `box` fields), rejects underflowing vertical fields of view, negative heights, and tiny-height numeric overflows (while preserving `height == 0.0 -> readings == []`).
   - `site/assets/camera-worker.js` validates single-read pixel payloads (allowing warmup `pixels == null` and requiring exact `416 * 416 * 4 = 692,224` byte buffers with finite positive `scale` pre-load) and uses `createDetectorLoader` so only boot failures reset startup while healthy ONNX sessions survive per-frame errors (unit-tested in `tests/js/camera-worker.test.mjs`).
   - `site/assets/follow-worker.js` validates `kind` (`"setup"` or `"step"`) and single-read payloads before loading Pyodide, serializes with `allow_nan=False`, resets failed startup Promises cleanly via `createPyodideLoader`, and clears temporary globals in both Python and JavaScript `finally` blocks.
   - `site/assets/camera.js` uses `askWorker()` so worker `"error"`, `"messageerror"`, or `postMessage` failures reject cleanly and reset crashed workers instead of hanging, disables `#start`, `#photo` (marking `.file-btn` `.disabled` and `aria-disabled="true"`), and `#fov` when `data/build.json` has `camera: false`, rejects zero-dimension or extreme-aspect photos cleanly, guards `video.play()` inside `try` so failed starts release active camera tracks and re-enable **Start**, guards `#fov` aspect calculations (`|| 4 / 3`) with `.catch(...)` while also re-running photo follow logic when `#fov` changes on a loaded photo, and terminates workers on `pagehide`.
   - `tests/browser/camera-photo.cjs` verifies photo mode end-to-end in offline headless Chromium against real vendored `onnxruntime-web`, `yolox_nano.onnx`, `js-aruco2`, and Pyodide (`camera_view.py`), covering marker SVG rendering, synthetic PNG inference, `#fov` live re-evaluation, corrupt/empty upload rejection and recovery without reloading the ONNX model, non-vendored disabled controls, and zero external requests.

The first start downloads about 15 MB from the site: the runtime, the model and Python. The field of view defaults to 70 degrees across, a guess for laptop cameras that the page lets the visitor change. The distance assumes a 1.75 m person, so it is rough.

Checked in a headless browser on 2026-10-27, with a COCO photo of 11 people and the marker pasted onto one of them:
- **Photo mode:** it found all 11, followed only the marked person, and blurred the rest. A bystander's region fell from 12.5 to 1.9 on a sharpness measure, and the rider's stayed at 14.5 of 15.1.
- **Live camera mode:** Chromium's fake camera played the same image. It ran at 73 ms a frame, followed the marked person, and stopped cleanly.
- **Layout:** no errors or sideways scrolling, at desktop width in the light theme and phone width in the dark theme.

Checked again on 2026-10-27 with a fake camera playing a made-up video. It used the rider cut out of the test photo, alone on a plain background, with a bystander to the side, shrinking from 332 to 93 pixels tall:
- The marker started the follow, then could no longer be read once the rider was under about 266 pixels tall.
- The page kept following the same person by overlap through the crop.
- At 93 pixels, where the whole frame no longer found the rider, the crop kept finding them for over 10 seconds. The bystander stayed blurred.

Two lessons from building this check:
- **A dense group shrunk this far stops the follow,** because the people's boxes overlap and the page will not guess. That is intended.
- **A marker that covers most of the torso hides the person from the detector at a distance.** My first test image had one, and the rider vanished below about 150 pixels. A 15 to 20 cm marker on an adult is about the right size, and the page now says so.
- Through JPEG, as a camera sends it, this rider was found by the crop down to 93 pixels tall, but not at 66.

## Privacy

The detector runs where the frames are: in the visitor's browser on the website, or on the drone later. Frames are never uploaded. The camera page (iteration 33) follows only the person who shows a printed marker, and blurs everyone else before anything is drawn. Do not point it at people who have not agreed. See [privacy-and-rules.md](privacy-and-rules.md).
