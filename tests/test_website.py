"""The website builds from the repo data, matches the model, and keeps the repo's rules."""

import base64
import copy
import hashlib
import io
import json
import re
import subprocess
import tarfile
from html.parser import HTMLParser
from pathlib import Path

import pytest

from follow_me import blackbox, bom
from follow_me.replay import trace
from follow_me.council import Council
from follow_me.sim import EXAMPLE_NOTE, Camera, example_track, trace_track
from follow_me.scenario import PRESET_IDS, trace_scenario
from follow_me.website import (
    MARKER, PY_MODULES, VENDOR, audit_examples_data, build, check_integrity, colab_benchmarks_data,
    costs_data, fetch_vendor, main, markdown_section, replay_data, scenario_catalog, scenario_data,
    sim_example_data, spc_summary_data,
)

REPO = Path(__file__).resolve().parents[1]
PAGES = ("index.html", "replay.html", "camera.html", "scenario.html", "audit.html", "costs.html", "parts.html")
# Stricter than the group-order check: a package@version string is not an email.
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)*\.[A-Za-z]{2,}\b")
PHONE = re.compile(r"\(?\b\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b")


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    out = tmp_path_factory.mktemp("site") / "out"
    build(out)
    return out


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name in ("href", "src") and value:
                self.links.append(value)


def test_site_builds_every_page_and_its_data(site):
    for name in (*PAGES, "assets/style.css", "assets/common.js", "data/costs.json",
                 "data/colab-benchmarks.json",
                 "data/replay-example.json", "data/replay.example.json", "data/sim-example.json",
                 "data/audit-example-inspect.json", "data/audit-example-baseline.json",
                 "data/audit-example-diff.json", "data/audit-example-gate.json",
                 "assets/audit.js", "assets/audit-files.js",
                 "data/build.json", "assets/replay-worker.js", "assets/scenario-worker.js",
                 "assets/scenario.js", "assets/scene3d.js", "assets/scenario-utils.js",
                 "assets/scenario.css", "data/scenario-catalog.json", "py/manifest.json", ".nojekyll",
                 *(f"data/scenario-{preset_id}.json" for preset_id in PRESET_IDS)):
        assert (site / name).is_file(), name
    assert len(PY_MODULES) == 16
    index = (site / "index.html").read_text(encoding="utf-8")
    assert "<!-- build:" not in index
    assert "Built and tested" in index  # the README status section was filled in


def test_cost_data_matches_the_cost_model():
    data = costs_data()
    materials = bom.load_materials()
    catalog = bom.load_catalog(bom.DEFAULT_CATALOG, materials)
    _, raw = bom.load_passes()
    passes = {p.id: p for p in bom.resolve(catalog, raw)}
    assert data["drone_counts"] == list(bom.DRONE_COUNTS)
    assert [p["id"] for p in data["passes"]] == list(passes)
    for row in data["passes"]:
        t = bom.totals(catalog, passes[row["id"]].items, materials)
        assert row["core"] == [t.core_low, t.core_high]
        assert row["cash_min_orders"] == list(bom.cash_outlay(catalog, passes[row["id"]].items, materials))
        assert row["per_drone"][0] == row["cash"][0]  # one drone: the cash is the cost per drone
    flying = {p["id"]: p["flying"] for p in data["passes"]}
    assert flying["pass3_bench_first"] is False and flying["pass5_made_tag"] is False
    assert flying["pass0_retail_autopilot"] is True and flying["pass10_factory_and_lab"] is True


def test_replay_data_is_the_trace_of_the_example_log():
    log = json.loads((REPO / "examples" / "replay.example.json").read_text(encoding="utf-8"))
    assert replay_data() == trace(log)


def test_sim_example_is_the_made_up_ride_followed_by_the_simulated_drone(site):
    assert sim_example_data() == trace_track(example_track(), note=EXAMPLE_NOTE)
    assert "camera" not in sim_example_data()["settings"]
    assert "range_sensor" not in sim_example_data()["settings"]
    assert "camera" not in sim_example_data("before")["settings"]
    assert "range_sensor" not in sim_example_data("before")["settings"]
    assert sim_example_data("camera")["settings"]["camera"] == {"simulated": True}
    assert "range_sensor" not in sim_example_data("camera")["settings"]
    data = json.loads((site / "data" / "sim-example.json").read_text(encoding="utf-8"))
    assert data["kind"] == "simulation" and data["note"] == EXAMPLE_NOTE
    assert "camera" not in data["settings"] and "range_sensor" not in data["settings"]
    assert len(data["ticks"]) == 291
    modes = {t["mode"] for t in data["ticks"]}
    assert modes == {"tracking", "degraded", "dead_reckoning", "hold"}  # the example shows each step
    before = json.loads((site / "data" / "sim-example-before.json").read_text(encoding="utf-8"))
    assert before == trace_track(example_track(), council=Council(feed_forward=False, margin_sigmas=0.0), note=before["note"])
    assert "camera" not in before["settings"] and "range_sensor" not in before["settings"]
    assert data["summary"]["median_distance_m"] < before["summary"]["median_distance_m"]
    assert "motion" in data["ticks"][-1]
    camera = json.loads((site / "data" / "sim-example-camera.json").read_text(encoding="utf-8"))
    assert camera == trace_track(example_track(), note=camera["note"], camera=Camera())
    assert camera["settings"]["camera"] == {"simulated": True}
    assert "range_sensor" not in camera["settings"]
    assert camera["summary"]["camera_share"] > 0.3  # the measured recall at these distances
    assert camera["summary"]["median_distance_m"] < data["summary"]["median_distance_m"]


def test_scenario_presets_are_prebuilt_from_the_core(site):
    assert tuple(PRESET_IDS) == (
        "follow_ride", "soccer_land", "soccer_water", "indoor_soda", "pennyboard_land", "object_sandbox"
    )
    catalog = scenario_catalog()
    assert [row["id"] for row in catalog] == list(PRESET_IDS)
    for row in catalog:
        data = json.loads((site / row["file"]).read_text(encoding="utf-8"))
        assert data == scenario_data(row["id"])
        assert data == json.loads(json.dumps(trace_scenario(row["id"])))
        assert data["config"]["preset_id"] == row["id"]
        assert data["frames"] and data["summary"]["success"] is True
        assert data["frames"][0]["onboard_camera_pose"] != data["frames"][0]["drone_flight"]
    assert (site / "scenario.html").is_file()
    assert "scenario" in PY_MODULES


def test_browser_python_is_the_repo_code_and_imports_only_itself(site):
    manifest = json.loads((site / "py" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["files"] == [f"{name}.py" for name in PY_MODULES]
    for name in PY_MODULES:
        source = (REPO / "src" / "follow_me" / f"{name}.py").read_text(encoding="utf-8")
        assert (site / "py" / "follow_me" / f"{name}.py").read_text(encoding="utf-8") == source
        for module in re.findall(r"^\s*(?:from|import) follow_me\.(\w+)", source, re.M):
            assert module in PY_MODULES, f"{name}.py needs follow_me.{module} in the browser"
        for module in re.findall(r"^from follow_me import ([\w, ]+)$", source, re.M):
            for part in module.split(","):
                assert part.strip() in PY_MODULES, f"{name}.py needs follow_me.{part.strip()} in the browser"


def test_build_says_whether_the_browser_has_python(site):
    build_info = json.loads((site / "data" / "build.json").read_text(encoding="utf-8"))
    assert build_info["python"] is False  # Pyodide comes only with --vendor
    assert build_info["camera"] is False  # and so do the detector and the marker library
    assert build_info["scenario3d"] is False  # the SVG scenario fallback works without three.js


def test_every_local_link_and_import_resolves(site):
    for page in PAGES:
        parser = _Links()
        parser.feed((site / page).read_text(encoding="utf-8"))
        for link in parser.links:
            if re.match(r"[a-z]+:", link) or link.startswith("#") or link.startswith("assets/vendor/"):
                continue  # vendor files exist only in builds made with --vendor
            target = site / link.split("#")[0].split("?")[0]
            assert target.is_file(), f"{page} links to missing {link}"
    for script in (site / "assets").glob("*.js"):
        for name in re.findall(r'from "\./([\w.-]+)"', script.read_text(encoding="utf-8")):
            assert (site / "assets" / name).is_file(), f"{script.name} imports missing {name}"
    # The replay and audit viewers' validation helpers live in their own pure modules; a rename must fail here.
    assert (site / "assets" / "replay-files.js").is_file()
    assert 'from "./replay-files.js"' in (site / "assets" / "replay.js").read_text(encoding="utf-8")
    assert (site / "assets" / "audit-files.js").is_file()
    assert 'from "./audit-files.js"' in (site / "assets" / "audit.js").read_text(encoding="utf-8")


def test_site_has_no_email_or_phone_like_text(site):
    for path in site.rglob("*"):
        if path.suffix in (".html", ".js", ".json", ".css"):
            text = path.read_text(encoding="utf-8")
            assert not EMAIL.search(text), f"email-like text in {path.name}"
            assert not PHONE.search(text), f"phone-like text in {path.name}"


def _keys(value):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from _keys(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _keys(inner)


def test_site_ships_no_place_data(site):
    names = {p.name for p in site.rglob("*")}
    assert not any(n.startswith("places") or n.endswith(".local.json") for n in names)
    forbidden = {"lat", "lon", "latitude", "longitude", "lat_deg", "lon_deg", "uid", "uid2", "time_unix_usec"}
    for path in (site / "data").glob("*.json"):
        keys = {str(k).lower() for k in _keys(json.loads(path.read_text(encoding="utf-8")))}
        assert not keys & forbidden, f"forbidden geo/privacy keys in {path.name}: {sorted(keys & forbidden)}"


def test_pages_carry_the_honest_framing(site):
    for page in PAGES:
        text = (site / page).read_text(encoding="utf-8")
        assert "hobby and learning project" in text.lower(), page
        assert "written by AI coding agents" in text, page
        assert "No review of the code by the owner is recorded" in text, page
        assert 'href="scenario.html"' in text, page
        assert 'href="audit.html"' in text, page
    index_text = (site / "index.html").read_text(encoding="utf-8")
    assert "Nothing has flown" in index_text
    assert "not been run on a drone or in a flight simulator" not in index_text
    assert "Pinned ArduPilot SITL only (Copter-4.6.3 &amp; Copter-4.5.7)" in index_text
    assert "<code>Copter-4.6.3</code>" in index_text
    assert "<code>Copter-4.5.7</code>" in index_text
    assert "flight-ready" in index_text
    assert 'id="sitl-safety-matrix"' in index_text
    for scenario in (
        "default",
        "fence",
        "altitude",
        "polygon",
        "exclusion",
        "rc_loss",
        "gcs_loss",
        "combined",
        "dynamic_rtl",
        "signed_rtl",
        "gnss_land",
        "link_recovery",
        "avoidance",
        "gps_land_escalation",
        "impaired_escalation",
        "health_gates",
        "param_audit_replay",
        "pilot_takeover_actuator",
        "sensor_health_stick_override",
    ):
        assert f"<code>{scenario}</code>" in index_text, scenario
    matrix_match = re.search(
        r'<section id="sitl-safety-matrix">.*?<tbody>(.*?)</tbody>', index_text, re.S
    )
    assert matrix_match is not None
    matrix_rows = re.findall(r"<tr>", matrix_match.group(1))
    assert len(matrix_rows) == 22
    assert "wind_authority_attitude_gate" in matrix_match.group(1)
    assert "redundancy_esc_gate" in matrix_match.group(1)
    assert "Open gaps" in index_text
    assert "human flight review" in index_text


def test_builder_replaces_only_a_directory_it_made(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    (other / "keep.txt").write_text("not a site", encoding="utf-8")
    with pytest.raises(ValueError, match="not replacing"):
        build(other)
    assert (other / "keep.txt").exists()

    out = tmp_path / "site"
    build(out)
    (out / "stale.txt").write_text("from an old build", encoding="utf-8")
    assert (out / MARKER).exists()
    build(out)
    assert not (out / "stale.txt").exists()


def test_markdown_section_converts_links_bold_code_and_lists():
    md = "# T\n\n## Status\n\n- **Built:** see [the plan](docs/plan.md) & `code`\n- [site](https://example.org)\n\nA paragraph\nover two lines.\n\n## Next\n\nignored\n"
    out = markdown_section(md, "Status")
    assert out.startswith("<ul><li><strong>Built:</strong>")
    assert 'href="https://github.com/dylanstechmann/follow-me-drone-agent/blob/main/docs/plan.md"' in out
    assert "&amp; <code>code</code>" in out
    assert 'href="https://example.org"' in out
    assert "<p>A paragraph over two lines.</p>" in out
    assert "ignored" not in out
    with pytest.raises(ValueError):
        markdown_section(md, "Missing")


def test_parts_data_lists_each_part_with_its_source(site):
    data = json.loads((site / "data" / "parts.json").read_text(encoding="utf-8"))
    ids = [p["id"] for p in data["parts"]]
    assert ids == ["flex_test_bars", "fit_gauge", "thrust_stand", "tag_enclosure"]
    for part in data["parts"]:
        assert (site / part["scad"]).is_file()
        assert part["stl"] is None  # rendering needs --render-parts
        assert part["params"] and part["status"] == "unprinted"
    stand = next(p for p in data["parts"] if p["id"] == "thrust_stand")
    assert stand["catalog"] == {"id": "thrust_stand_make", "name": stand["catalog"]["name"], "grams": 80.0, "material": "PLA"}
    assert stand["readiness"]["level"] == "R2"
    assert stand["readiness"]["r2_slicer"]["kind"] == "slicer_estimate"
    assert stand["readiness"]["r5_released"] is False
    assert stand["glb"] is None and stand["preview_png"] is None  # needs --render-previews
    assert data["readiness_meta"]["max_automated_level"] == "R2"
    assert data["readiness_meta"]["r5_manual_only"] is True
    assert data["viewer"] is False and data["openscad"] is False and data["previews"] is False
    assert (site / "assets" / "parts-readiness.js").is_file()
    parts_html = (site / "parts.html").read_text(encoding="utf-8")
    assert 'id="record-print-form"' in parts_html
    assert 'id="toggle-overhangs"' in parts_html
    assert 'id="toggle-bed"' in parts_html
    assert 'id="spc-summary-section"' in parts_html
    assert 'id="spc-regimes-table"' in parts_html
    assert 'id="lip-trade-table"' in parts_html
    assert "Synthetic R3 SPC &amp; Lip Trade (Unprinted Dry-Run)" in parts_html


def test_spc_summary_data_matches_settlement_007_and_preserves_unprinted_flags(site):
    spc_path = site / "data" / "spc_summary.json"
    assert spc_path.is_file()
    data = json.loads(spc_path.read_text(encoding="utf-8"))
    assert data == spc_summary_data()
    assert data["schema"] == "follow-me-drone-r3-spc-site-summary/1"
    assert data["scenario_id"] == "settlement-007"
    assert data["synthetic"] is True
    assert data["all_cad_parts_unprinted"] is True
    assert data["r3_printed"] is False
    assert data["r4_tested"] is False
    assert data["r5_released"] is False
    assert data["r5_manual_only"] is True
    assert data["cad_file_modified"] is False
    assert data["physical_flight_ready"] is False
    assert data["nothing_has_flown"] is True
    assert data["spc"]["summary"]["total_batches"] == 48
    assert data["spc"]["summary"]["total_samples_evaluated"] == 720
    assert data["spc"]["summary"]["adversarial_samples_rejected"] == 180
    assert data["spc"]["summary"]["adversarial_samples_accepted"] == 0
    assert len(data["spc"]["regimes"]) == 4
    assert data["lip_trade"]["row_count"] == 15
    assert data["lip_trade"]["clearing_row_count"] == 10
    assert len(data["lip_trade"]["rows"]) == 15
    assert data["lip_trade"]["auto_applied"] is False
    assert data["lip_trade"]["cad_file_modified"] is False
    assert "range_only" in PY_MODULES


def _fake_package(files):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, text in files.items():
            body = text.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    data = buffer.getvalue()
    return data, "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")


def test_fetch_vendor_checks_the_hash_and_copies_only_listed_files(tmp_path):
    data, integrity = _fake_package({"package/lib.js": "export const x = 1;", "package/../../evil.js": "no"})
    spec = {"lib": {"url": "https://registry.example/lib-1.0.0.tgz", "integrity": integrity,
                    "files": {"package/lib.js": "lib/lib.js"}}}
    calls = []

    def download(url):
        calls.append(url)
        return data

    written = fetch_vendor(tmp_path / "out", tmp_path / "cache", spec, download)
    assert written == ["lib/lib.js"]
    assert (tmp_path / "out" / "lib" / "lib.js").read_text(encoding="utf-8") == "export const x = 1;"
    assert not any(p.name == "evil.js" for p in tmp_path.rglob("*"))
    fetch_vendor(tmp_path / "out2", tmp_path / "cache", spec, download)
    assert len(calls) == 1  # the second build used the cached, re-checked tarball

    bad = {"lib": {**spec["lib"], "integrity": "sha512-" + base64.b64encode(b"x" * 64).decode("ascii")}}
    with pytest.raises(ValueError, match="pinned"):
        fetch_vendor(tmp_path / "out3", tmp_path / "cache", bad, download)


def test_check_integrity_needs_sha512():
    with pytest.raises(ValueError, match="unsupported"):
        check_integrity(b"data", "sha1-abc")


def test_vendor_pins_exact_versions_and_hashes():
    for spec in VENDOR.values():
        npm = re.search(r"^https://registry\.npmjs\.org/.+-\d+\.\d+\.\d+\.tgz$", spec["url"])
        release = re.search(r"^https://github\.com/[\w.-]+/[\w.-]+/releases/download/[\w.-]+/[\w.-]+$", spec["url"])
        assert npm or release, spec["url"]
        assert ("files" in spec) == bool(npm) and ("file" in spec) == bool(release)
        assert spec["integrity"].startswith("sha512-") and len(spec["integrity"]) > 80
        assert spec["license"]


def test_fetch_vendor_copies_a_single_pinned_file(tmp_path):
    data = b"model bytes"
    integrity = "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")
    spec = {"m": {"url": "https://github.com/o/r/releases/download/1.0/m.onnx", "integrity": integrity, "file": "m/m.onnx"}}
    assert fetch_vendor(tmp_path / "out", tmp_path / "cache", spec, lambda url: data) == ["m/m.onnx"]
    assert (tmp_path / "out" / "m" / "m.onnx").read_bytes() == data
    bad = {"m": {**spec["m"], "integrity": "sha512-" + base64.b64encode(b"y" * 64).decode("ascii")}}
    with pytest.raises(ValueError, match="pinned"):
        fetch_vendor(tmp_path / "out2", tmp_path / "cache2", bad, lambda url: data)


def test_main_rejects_unknown_flags(capsys):
    assert main(["website", "--deploy"]) == 2
    assert "usage" in capsys.readouterr().err



def test_replay_page_offers_collapsed_off_by_default_simulation_options(site):
    page = (site / "replay.html").read_text(encoding="utf-8")
    details = re.search(r'<details id="sim-options"[^>]*>', page)
    assert details and " open" not in details.group(0)
    for control in ("opt-follow-filtered", "opt-camera", "opt-camera-detector", "opt-camera-gate", "opt-ble", "opt-tof"):
        assert f'id="{control}"' in page and f'<label for="{control}"' in page
        assert f'id="{control}" checked' not in page
    assert re.search(r'id="opt-camera-detector"[^>]*\bdisabled\b', page)
    assert re.search(r'id="opt-camera-detector"[^>]*\baria-describedby="opt-camera-gate-note"', page)
    for prof_id in ("yolox_nano", "yolox_tiny", "yolox_tiny_int8", "yolox_s", "ssdlite320"):
        assert f'value="{prof_id}"' in page
    assert re.search(r'id="opt-camera-gate"[^>]*\bdisabled\b', page)
    assert re.search(r'id="opt-camera-gate"[^>]*\bmin="0\.01"[^>]*\bstep="0\.01"', page)
    assert re.search(r'id="opt-camera-gate"[^>]*\baria-describedby="opt-camera-gate-note"', page)
    assert re.search(r'id="opt-camera-gate-note"[^>]*\baria-live="polite"[^>]*\baria-atomic="true"', page)
    assert 'id="sim-options-python-note"' in page
    assert "Applies to every GPX recording you open until you change or forget it." in page
    assert "Synthetic only" in page and "No hardware; nothing has flown." in page
    # The picker still lists only the example; the built-in simulations are added by replay.js.
    assert len(re.findall(r'<select id="log-select">\s*<option', page)) == 1
    for text in ("hobby and learning project", "written by AI coding agents",
                 "No review of the code by the owner is recorded", 'href="scenario.html"'):
        assert text in page
    replay_js = (site / "assets" / "replay.js").read_text(encoding="utf-8")
    assert "innerHTML" not in replay_js
    assert "fixed(gate, 2)" in replay_js
    assert 'class: "settings-badges", role: "group"' in replay_js
    open_rec_start = replay_js.index("async function openRecording(")
    idx_read = replay_js.index("readSimOptions()", open_rec_start)
    idx_begin = replay_js.index("importRace.begin()", open_rec_start)
    idx_nopy = replay_js.index("if (!state.python)", open_rec_start)
    idx_opterr = replay_js.index("if (optionError)", open_rec_start)
    assert idx_read < idx_begin < idx_nopy < idx_opterr
    assert "syncSimOptionsAvailability()" in replay_js


def test_replay_worker_keeps_its_default_call_and_running_status(site):
    source = (site / "assets" / "replay-worker.js").read_text(encoding="utf-8")
    assert 'self.postMessage({ id, status: "running" });' in source
    default_python = (
        '"import json\\nfrom follow_me.recording import run_gpx\\ntry:\\n'
        '    out = json.dumps(run_gpx(gpx_text, second=gpx_second or None))\\n'
        'finally:\\n    del gpx_text, gpx_second\\nout"'
    )
    options_python = (
        '"import json\\nfrom follow_me.recording import run_gpx\\ntry:\\n'
        '    out = json.dumps(run_gpx(gpx_text, second=gpx_second or None, **json.loads(gpx_options)))\\n'
        'finally:\\n    del gpx_text, gpx_second, gpx_options\\nout"'
    )
    assert default_python in source
    assert "gpx_options" not in default_python
    assert options_python in source
    default_branch = re.search(r"let code = DEFAULT_PYTHON;\s*if \(optionsJson !== null\) \{", source)
    assert default_branch is not None
    assert "gpx_options" not in default_branch.group(0)
    assert source.index("serializeWorkerOptions(") < source.index('pyodide.globals.set("gpx_text"')
    assert 'clearPyodideGlobals(pyodide.globals, ["gpx_text", "gpx_second", "gpx_options"])' in source


def test_replay_page_adds_trace_export_crop_and_disturbance_controls(site):
    page = (site / "replay.html").read_text(encoding="utf-8")
    dl = re.search(r'<button[^>]*id="download-trace"[^>]*>', page)
    assert dl is not None
    assert 'type="button"' in dl.group(0) and re.search(r"\bdisabled\b", dl.group(0))
    for control in ("opt-camera-crop", "opt-noise-m", "opt-bias-east", "opt-bias-north"):
        assert f'id="{control}"' in page and f'<label for="{control}"' in page
        assert f'id="{control}" checked' not in page
    assert re.search(r'id="opt-camera-crop"[^>]*\bdisabled\b', page)
    assert 'id="opt-disturbance-note"' in page
    for num_control in ("opt-noise-m", "opt-bias-east", "opt-bias-north"):
        assert re.search(rf'id="{num_control}"[^>]*\baria-describedby="opt-disturbance-note"', page)
    assert re.search(r'id="opt-noise-m"[^>]*\bmin="0"[^>]*\bmax="100"', page)
    assert re.search(r'id="opt-noise-m"[^>]*\binputmode="decimal"', page)
    assert re.search(r'id="opt-camera-gate"[^>]*\binputmode="decimal"', page)
    assert re.search(r'id="opt-bias-east"[^>]*\bmin="-500"[^>]*\bmax="500"', page)
    assert re.search(r'id="opt-bias-north"[^>]*\bmin="-500"[^>]*\bmax="500"', page)
    for signed_control in ("opt-bias-east", "opt-bias-north"):
        tag = re.search(rf'<input[^>]*id="{signed_control}"[^>]*>', page)
        assert tag is not None and 'inputmode="decimal"' not in tag.group(0)
    replay_js = (site / "assets" / "replay.js").read_text(encoding="utf-8")
    assert "innerHTML" not in replay_js
    assert "traceDownloadName" in replay_js
    assert "formatRecordingCommand" in replay_js
    assert "URL.createObjectURL" in replay_js and "URL.revokeObjectURL" in replay_js


def test_scenario_page_adds_local_trace_export_and_hardened_worker(site):
    page = (site / "scenario.html").read_text(encoding="utf-8")
    dl = re.search(r'<button[^>]*id="download-trace"[^>]*>', page)
    assert dl is not None
    assert 'type="button"' in dl.group(0) and re.search(r"\bdisabled\b", dl.group(0))
    actions = re.search(r'<div class="scenario-actions">.*?</div>', page, re.S)
    assert actions is not None and 'id="download-trace"' in actions.group(0)

    scenario_js = (site / "assets" / "scenario.js").read_text(encoding="utf-8")
    assert "innerHTML" not in scenario_js
    assert "scenarioDownloadName" in scenario_js
    assert "stringifyStrictJson" in scenario_js
    assert "URL.createObjectURL" in scenario_js and "URL.revokeObjectURL" in scenario_js
    assert "messageerror" in scenario_js

    worker_js = (site / "assets" / "scenario-worker.js").read_text(encoding="utf-8")
    assert "serializeScenarioConfig" in worker_js
    assert "clearPyodideGlobals" in worker_js
    assert "createPyodideLoader" in worker_js
    assert worker_js.index("serializeScenarioConfig(") < worker_js.index('status: "loading"')


def test_camera_page_and_follow_worker_are_hardened(site):
    camera_js = (site / "assets" / "camera.js").read_text(encoding="utf-8")
    assert "innerHTML" not in camera_js
    assert "askWorker" in camera_js
    assert "resetWorkers" in camera_js
    assert "session: 0" in camera_js and "state.session" in camera_js
    assert "await video.play();" in camera_js
    start_body = camera_js[camera_js.index("async function start()"):camera_js.index("function stop()")]
    assert start_body.index("await video.play();") > start_body.rindex("try {")
    assert "session !== state.session" in start_body
    assert "document.hidden" in start_body
    assert "document.hidden && (state.running || state.stream)" in camera_js
    fov_block = camera_js[camera_js.index('els.fov.addEventListener("change"'):camera_js.index('els.print.addEventListener("click"')]
    assert "|| 4 / 3" in fov_block and ".catch(" in fov_block and "session !== state.session" in fov_block

    follow_js = (site / "assets" / "follow-worker.js").read_text(encoding="utf-8")
    assert "serializeSetupPayload" in follow_js
    assert "serializeStepPayload" in follow_js
    assert "clearPyodideGlobals" in follow_js
    assert "createPyodideLoader" in follow_js
    assert "allow_nan=False" in follow_js

    # Wave 12 camera page and camera-worker hardening invariants.
    assert "els.photo.disabled = true" in camera_js
    assert "els.fov.disabled = true" in camera_js
    assert 'aria-disabled' in camera_js
    assert "state.photo" in camera_js and "state.photo" in fov_block
    assert "state.photo = null;" in start_body
    assert "els.start.disabled = false;" not in camera_js

    cam_worker = (site / "assets" / "camera-worker.js").read_text(encoding="utf-8")
    assert "createDetectorLoader" in cam_worker
    assert "validateCameraPayload" in cam_worker
    assert "handleCameraMessage" in cam_worker
    assert "typeof self !== \"undefined\"" in cam_worker
    assert "Number.isFinite(INPUT / scale)" in cam_worker


def test_parts_and_costs_pages_and_parts_worker_are_hardened(site):
    parts_js = (site / "assets" / "parts.js").read_text(encoding="utf-8")
    assert "innerHTML" not in parts_js
    assert 'from "./python.js"' in parts_js and "askWorker" in parts_js
    assert "resetWorker" in parts_js and '"pagehide"' in parts_js
    render_in_browser_body = parts_js[parts_js.index("function renderInBrowser("):parts_js.index("function setStatus(")]
    assert "state.worker === worker" in render_in_browser_body
    rerender_body = parts_js[parts_js.index("async function rerender("):parts_js.index("async function loadPrebuilt(")]
    load_prebuilt_body = parts_js[parts_js.index("async function loadPrebuilt("):parts_js.index("function makeBadgeElement(")]
    assert "const id = ++state.renderId;" in rerender_body and "id !== state.renderId" in rerender_body
    assert "const id = ++state.renderId;" in load_prebuilt_body and "id !== state.renderId" in load_prebuilt_body
    select_body = parts_js[parts_js.index("function selectPart("):parts_js.index("async function main(")]
    assert "clearTimeout(state.timer)" in select_body
    assert "state.renderId += 1" in select_body
    assert "safeHashId" in parts_js

    parts_worker = (site / "assets" / "parts-worker.js").read_text(encoding="utf-8")
    assert "createOpenScadLoader" in parts_worker
    assert "validatePartsPayload" in parts_worker
    assert "handlePartsMessage" in parts_worker
    assert "typeof self !== \"undefined\"" in parts_worker

    costs_js = (site / "assets" / "costs.js").read_text(encoding="utf-8")
    assert "innerHTML" not in costs_js
    assert "safeHashId" in costs_js and "catch" in costs_js[costs_js.index("function safeHashId"):]


def test_audit_examples_and_page_are_deterministic_geo_free_and_dom_safe(site):
    assert len(PY_MODULES) == 16
    first = audit_examples_data()
    second = audit_examples_data()
    assert first == second

    inspect_data = json.loads((site / "data" / "audit-example-inspect.json").read_text(encoding="utf-8"))
    baseline_data = json.loads((site / "data" / "audit-example-baseline.json").read_text(encoding="utf-8"))
    diff_data = json.loads((site / "data" / "audit-example-diff.json").read_text(encoding="utf-8"))
    gate_data = json.loads((site / "data" / "audit-example-gate.json").read_text(encoding="utf-8"))
    assert inspect_data == first["inspect"]
    assert baseline_data == first["baseline"]
    assert diff_data == first["diff"]
    assert gate_data == first["gate"]

    assert inspect_data["schema"] == "follow-me-mavlink-inspect/1"
    assert inspect_data["synthetic"] is True and inspect_data["flight_ready"] is False
    assert inspect_data["privacy"]["audit_output_geo_free"] is True
    assert inspect_data["autopilot_version"] is not None
    assert inspect_data["parameters"] and inspect_data["statustexts"]
    expected_msgids = (
        "HEARTBEAT", "LOCAL_POSITION_NED", "ALTITUDE", "ATTITUDE", "ATTITUDE_QUATERNION",
        "SYS_STATUS", "BATTERY_STATUS", "EKF_STATUS_REPORT", "VIBRATION", "VFR_HUD",
        "POWER_STATUS", "SERVO_OUTPUT_RAW", "NAV_CONTROLLER_OUTPUT", "AUTOPILOT_VERSION",
        "SYSTEM_TIME", "PARAM_VALUE", "STATUSTEXT", "SCALED_IMU", "SCALED_IMU2",
        "SCALED_PRESSURE", "SCALED_PRESSURE2", "MISSION_CURRENT", "RC_CHANNELS",
        "ATTITUDE_TARGET", "POSITION_TARGET_LOCAL_NED", "AHRS", "ESC_TELEMETRY_1_TO_4",
    )
    assert len(expected_msgids) == 27
    for msg_name in expected_msgids:
        assert msg_name in inspect_data["wire_summary"]["known_msgids"], msg_name
    assert len(inspect_data["wire_summary"]["known_msgids"]) == 27
    assert inspect_data["wire_summary"]["frame_count"] == 529

    tb = inspect_data["telemetry_bounds"]
    assert tb["imu_max_accel_g"] is not None and tb["imu_max_accel_g"] > 1.5
    assert tb["baro_pressure_hpa"] is not None and tb["baro_pressure_hpa"]["min"] < tb["baro_pressure_hpa"]["max"]
    assert tb["ahrs_max_error_rp"] is not None and tb["ahrs_max_error_rp"] > 0.0
    assert tb["attitude_target_max_thrust"] is not None and tb["attitude_target_max_thrust"] > 0.7
    assert tb["max_attitude_tracking_error_deg"] is not None and tb["max_attitude_tracking_error_deg"] > 10.0
    assert tb["max_imu_disagreement_g"] == 0.38
    assert tb["max_baro_discrepancy_hpa"] is not None and tb["max_baro_discrepancy_hpa"] >= 4.0
    assert tb["max_esc_rpm"] == 6800
    assert tb["max_esc_rpm_imbalance_pct"] is not None and tb["max_esc_rpm_imbalance_pct"] > 20.0
    assert tb["max_esc_temp_c"] == 56
    assert tb["rc_max_stick_deflection_us"] is not None and tb["rc_max_stick_deflection_us"] >= 200
    assert tb["sys_status_unhealthy_samples"] >= 1

    assert baseline_data["schema"] == "follow-me-safety-audit/1"
    assert baseline_data["synthetic"] is True and baseline_data["flight_ready"] is False
    assert baseline_data["passed_decisions"] >= 1
    assert baseline_data["clamped_decisions"] >= 2
    assert "autopilot_non_guided" in baseline_data["reason_counts"]
    assert "servo_output_saturated" in baseline_data["reason_counts"]
    assert len(baseline_data["decisions"]) == baseline_data["retained_decisions"]

    assert diff_data["schema"] == "follow-me-safety-audit-diff/1"
    assert diff_data["synthetic"] is True and diff_data["flight_ready"] is False
    assert diff_data["identical"] is False
    assert diff_data["decision_comparison"]["divergent_steps"] >= 1

    assert gate_data["schema"] == "follow-me-blackbox-gate/1"
    assert gate_data["synthetic"] is True and gate_data["flight_ready"] is False
    assert gate_data["passed"] is True
    assert gate_data["total_cases"] == 4
    assert gate_data["passed_cases"] == 4
    assert gate_data["failed_cases"] == 0
    assert gate_data["cases"][0]["baseline_identical"] is True
    assert [case["id"] for case in gate_data["cases"]] == [
        "baseline_parity_takeover_servo",
        "sensor_health_stick_override",
        "wind_authority_attitude_imu",
        "redundancy_esc_gate",
    ]
    all_gate_reasons = {
        reason
        for case in gate_data["cases"]
        for reason in case["reason_counts"]
    }
    for req_reason in (
        "pilot_stick_override",
        "sensor_unhealthy",
        "attitude_target_thrust_high",
        "attitude_tracking_error_high",
        "imu_accel_high",
        "imu_disagreement_high",
        "baro_discrepancy_high",
        "esc_rpm_imbalance_high",
    ):
        assert req_reason in all_gate_reasons, req_reason

    # Built site file count stays strictly at 80 files (PY_MODULES == 16; +data/colab-benchmarks.json +assets/detector-profiles.js)
    built_files = [p for p in site.rglob("*") if p.is_file()]
    assert len(built_files) == 80

    # Zero host path leaks or internal Wave jargon in any generated audit example JSON
    for name in (
        "audit-example-inspect.json",
        "audit-example-baseline.json",
        "audit-example-diff.json",
        "audit-example-gate.json",
    ):
        raw = (site / "data" / name).read_text(encoding="utf-8")
        assert "/workspace" not in raw and "/tmp" not in raw and "/home/" not in raw
        assert "Wave " not in raw

    audit_html = (site / "audit.html").read_text(encoding="utf-8")
    assert "Nothing has flown" in audit_html
    assert 'id="forget-audit"' in audit_html
    assert 'id="audit-file-input"' in audit_html
    assert 'id="btn-ex-baseline"' in audit_html
    assert 'id="btn-ex-inspect"' in audit_html
    assert 'id="btn-ex-diff"' in audit_html
    assert 'id="btn-ex-gate"' in audit_html
    assert "data/audit-example-gate.json" in audit_html
    assert "follow_me.blackbox sweep" in audit_html

    for js_name in ("audit.js", "audit-files.js", "audit-schema.js", "audit-plots.js", "audit-views.js"):
        src = (site / "assets" / js_name).read_text(encoding="utf-8")
        for forbidden_dom in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert forbidden_dom not in src, f"{forbidden_dom} found in {js_name}"

    # Unconditional Python <-> JS cross-validation of all 4 built examples and diff export parity
    audit_files_js = site / "assets" / "audit-files.js"
    modified_audit = copy.deepcopy(baseline_data)
    modified_audit["decisions"][0]["clamped"] = True
    modified_audit["decisions"][0]["reasons"] = ["board_voltage_low"]
    modified_audit["decisions"][0]["safe_command"] = {"yaw": 0.0, "forward": 0.0, "climb": 0.0}
    modified_audit["clamped_decisions"] += 1
    modified_audit["passed_decisions"] -= 1
    modified_audit["reason_counts"]["board_voltage_low"] = 1
    expected_diff = blackbox.diff_audits(baseline_data, modified_audit)

    node_script = (
        f"import {{ parseStrictAuditText, classifyAuditPayload, compareAuditSummaries, serializeAuditDiffForExport }} from {json.dumps(audit_files_js.as_uri())};\n"
        "import { readFileSync } from 'node:fs';\n"
        "const [inspectP, baselineP, diffP, gateP, aJson, bJson] = process.argv.slice(1);\n"
        "const expected = [[inspectP, 'inspect'], [baselineP, 'audit'], [diffP, 'diff'], [gateP, 'gate']];\n"
        "for (const [p, wantKind] of expected) {\n"
        "  const res = classifyAuditPayload(parseStrictAuditText(readFileSync(p, 'utf8')));\n"
        "  if (res.kind !== wantKind) throw new Error(`expected ${wantKind} for ${p}, got ${res.kind}`);\n"
        "}\n"
        "const a = parseStrictAuditText(aJson);\n"
        "const b = parseStrictAuditText(bJson);\n"
        "const exported = serializeAuditDiffForExport(compareAuditSummaries(a, b));\n"
        "process.stdout.write(exported);\n"
    )
    proc = subprocess.run(
        [
            "node",
            "--input-type=module",
            "-e",
            node_script,
            str(site / "data" / "audit-example-inspect.json"),
            str(site / "data" / "audit-example-baseline.json"),
            str(site / "data" / "audit-example-diff.json"),
            str(site / "data" / "audit-example-gate.json"),
            json.dumps(baseline_data, allow_nan=False),
            json.dumps(modified_audit, allow_nan=False),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    assert json.loads(proc.stdout) == expected_diff


def test_audit_examples_data_works_under_symlinked_tmpdir(tmp_path, monkeypatch):
    real_tmp = tmp_path / "real_tmp"
    real_tmp.mkdir()
    link_tmp = tmp_path / "link_tmp"
    link_tmp.symlink_to(real_tmp)
    monkeypatch.setenv("TMPDIR", str(link_tmp))
    monkeypatch.setattr("tempfile.tempdir", str(link_tmp))
    examples = audit_examples_data()
    assert examples["baseline"]["schema"] == "follow-me-safety-audit/1"
    assert examples["inspect"]["schema"] == "follow-me-mavlink-inspect/1"
    assert examples["diff"]["schema"] == "follow-me-safety-audit-diff/1"
    assert examples["gate"]["schema"] == "follow-me-blackbox-gate/1"
    assert examples["gate"]["passed"] is True


def test_site_wcag_aa_landmarks_live_regions_table_regions_and_css_tokens(site):
    # 1. Skip-link as first child of <body> and <main id="main-content"> across all 7 pages
    for page in PAGES:
        html = (site / page).read_text(encoding="utf-8")
        assert re.search(
            r'<body\b[^>]*>\s*<a\s+class="skip-link"\s+href="#main-content">Skip to main content</a>',
            html,
        ), f"missing skip-link as first child of <body> in {page}"
        assert '<main id="main-content">' in html, f"missing <main id=\"main-content\"> in {page}"

    # 2. Live-region hygiene: multi-card panels drop aria-live; concise status elements retain it
    for page, elem_id in (
        ("camera.html", "panel"),
        ("replay.html", "tick-panel"),
        ("parts.html", "part-card"),
        ("costs.html", "pass-detail"),
    ):
        html = (site / page).read_text(encoding="utf-8")
        tag = re.search(rf'<[^>]*\bid="{elem_id}"[^>]*>', html)
        assert tag is not None, f"missing #{elem_id} in {page}"
        assert "aria-live" not in tag.group(0), f"#{elem_id} in {page} must not have aria-live"

    for page, elem_id in (
        ("parts.html", "geometry-live-status"),
        ("parts.html", "rec-hole-suggestions-preview"),
        ("camera.html", "status"),
        ("scenario.html", "mission-announcement"),
    ):
        html = (site / page).read_text(encoding="utf-8")
        tag = re.search(rf'<[^>]*\bid="{elem_id}"[^>]*>', html)
        assert tag is not None, f"missing #{elem_id} in {page}"
        assert 'aria-live="polite"' in tag.group(0), f"#{elem_id} in {page} must retain aria-live='polite'"

    costs_html = (site / "costs.html").read_text(encoding="utf-8")
    pass_status = re.search(r'<p\b[^>]*\bid="pass-status"[^>]*>', costs_html)
    assert pass_status is not None
    assert 'class="visually-hidden"' in pass_status.group(0)
    assert 'role="status"' in pass_status.group(0)
    costs_js = (site / "assets" / "costs.js").read_text(encoding="utf-8")
    assert '$("pass-status")' in costs_js
    assert '"Items in this pass"' in costs_js

    replay_html = (site / "replay.html").read_text(encoding="utf-8")
    tick_status = re.search(r'<p\b[^>]*\bid="tick-status"[^>]*>', replay_html)
    assert tick_status is not None
    assert 'class="visually-hidden"' in tick_status.group(0)
    assert 'role="status"' in tick_status.group(0)
    replay_js = (site / "assets" / "replay.js").read_text(encoding="utf-8")
    assert '$("tick-status")' in replay_js
    assert '"Current tick sources table"' in replay_js

    # 3. Check ALL static HTML files built into the site (incl. audit.html & camera.html)
    #    so no static .table-wrap ever ships without tabindex="0" role="region" + accessible name
    expected_table_regions = {
        "index.html": [('aria-label', "SITL safety gate matrix")],
        "costs.html": [
            ('aria-label', "Cost summary for every pass"),
            ('aria-label', "Selected pass cost by drone count"),
            ('aria-label', "Price freshness and status table"),
        ],
        "parts.html": [
            ('aria-labelledby', "spc-regimes-caption"),
            ('aria-labelledby', "lip-trade-caption"),
        ],
        "replay.html": [
            ('aria-label', "Replay ticks table"),
            ('aria-labelledby', "colab-wind-bins-title"),
            ('aria-labelledby', "colab-ablation-title"),
        ],
        "scenario.html": [('aria-label', "Scenario events table")],
        "audit.html": [],
        "camera.html": [('aria-labelledby', "colab-benchmarks-title")],
    }
    built_html_pages = sorted(p.name for p in site.glob("*.html"))
    assert set(built_html_pages) == set(PAGES) == set(expected_table_regions)
    total_static_table_wraps = 0
    for page in built_html_pages:
        expected_specs = expected_table_regions[page]
        html = (site / page).read_text(encoding="utf-8")
        wraps = re.findall(r'<div\b[^>]*class="[^"]*\btable-wrap\b[^"]*"[^>]*>', html)
        assert len(wraps) == len(expected_specs), f"{page}: expected {len(expected_specs)} .table-wrap, got {len(wraps)}"
        total_static_table_wraps += len(wraps)
        for wrap, (attr_name, expected_val) in zip(wraps, expected_specs):
            assert 'tabindex="0"' in wrap, f"{page}: missing tabindex='0' on {wrap}"
            assert 'role="region"' in wrap, f"{page}: missing role='region' on {wrap}"
            assert f'{attr_name}="{expected_val}"' in wrap, f"{page}: missing {attr_name}='{expected_val}' on {wrap}"
    assert total_static_table_wraps == 11

    # 4. CSS tokens & contrast/focus rules in style.css and scenario.css (exact parity across dark blocks)
    style_css = (site / "assets" / "style.css").read_text(encoding="utf-8")

    def _parse_css_vars(block_body: str) -> dict[str, str]:
        return {m.group(1): m.group(2).strip() for m in re.finditer(r"(--[a-z0-9-]+)\s*:\s*([^;]+);", block_body)}

    light_match = re.search(r"(?:^|\n):root\s*\{([^}]+)\}", style_css)
    media_dark_match = re.search(
        r"@media\s*\(prefers-color-scheme:\s*dark\)\s*\{\s*:root:not\(\[data-theme=\"light\"\]\)\s*\{([^}]+)\}",
        style_css,
        re.S,
    )
    attr_dark_match = re.search(r':root\[data-theme="dark"\]\s*\{([^}]+)\}', style_css)
    assert light_match is not None, "missing :root light token block in style.css"
    assert media_dark_match is not None, "missing @media (prefers-color-scheme: dark) token block in style.css"
    assert attr_dark_match is not None, "missing :root[data-theme='dark'] token block in style.css"

    light_vars = _parse_css_vars(light_match.group(1))
    media_dark_vars = _parse_css_vars(media_dark_match.group(1))
    attr_dark_vars = _parse_css_vars(attr_dark_match.group(1))
    assert media_dark_vars == attr_dark_vars, "prefers-color-scheme: dark and [data-theme='dark'] tokens drifted"

    assert light_vars["--link"] == "#1f64ba"
    assert light_vars["--btn-primary-bg"] == "#1f64ba"
    assert light_vars["--btn-primary-bg-hover"] == "#19549e"
    assert light_vars["--btn-primary-ink"] == "#ffffff"
    for dark_vars in (media_dark_vars, attr_dark_vars):
        assert dark_vars["--link"] == "#5ea3f5"
        assert dark_vars["--btn-primary-bg"] == "#5ea3f5"
        assert dark_vars["--btn-primary-bg-hover"] == "#7bb5f7"
        assert dark_vars["--btn-primary-ink"] == "#0d0d0d"

    assert "opacity: 0.92" not in style_css
    assert ".record-form [hidden]" not in style_css
    assert ".skip-link:focus-visible" in style_css
    assert ".file-btn:focus-within" in style_css
    assert ".table-wrap:focus-visible" in style_css
    assert ".audit-action-status:empty { margin: 0; }" in style_css
    assert "@media (prefers-reduced-motion: reduce)" in style_css

    # 5. Heading hierarchy monotonicity across all 7 static HTML pages (incl. costs.html, replay.html, & camera.js)
    for page in built_html_pages:
        html = (site / page).read_text(encoding="utf-8")
        levels = [int(m.group(1)) for m in re.finditer(r"<h([1-6])\b", html)]
        assert levels and levels[0] == 1, f"{page}: expected page to start with <h1>, got {levels}"
        for prev_lvl, next_lvl in zip(levels, levels[1:]):
            assert next_lvl <= prev_lvl + 1, f"{page}: skipped heading level h{prev_lvl} -> h{next_lvl}"
    assert len(re.findall(r'<h2\s+class="chart-title"', costs_html)) == 4
    assert len(re.findall(r'<h2\s+class="chart-title"', replay_html)) == 2
    assert '<h2 class="visually-hidden">Current tick details</h2>' in replay_html
    camera_js = (site / "assets" / "camera.js").read_text(encoding="utf-8")
    camera_heading_levels = [int(lvl) for lvl in re.findall(r'\bh\(\s*["\']h([1-6])["\']', camera_js)]
    assert camera_heading_levels and set(camera_heading_levels) == {2}
    audit_views_js = (site / "assets" / "audit-views.js").read_text(encoding="utf-8")
    assert len(re.findall(r'h\(\s*["\']h2["\']\s*,\s*\{\s*class:\s*["\']chart-title["\']\s*\}', audit_views_js)) == 2

    # 6. Tooltip role uses role="tooltip" instead of noisy role="status"
    common_js = (site / "assets" / "common.js").read_text(encoding="utf-8")
    assert 'role: "tooltip"' in common_js
    assert 'role: "status"' not in common_js

    scenario_css = (site / "assets" / "scenario.css").read_text(encoding="utf-8")
    assert "filter: brightness(1.08)" not in scenario_css
    assert "var(--link)" in scenario_css
    assert "var(--btn-primary-bg)" in scenario_css
    assert "var(--btn-primary-ink)" in scenario_css


def test_colab_benchmarks_data_and_camera_showcase_section(site):
    bench_path = site / "data" / "colab-benchmarks.json"
    assert bench_path.is_file()
    raw = bench_path.read_text(encoding="utf-8")
    assert "/workspace" not in raw and "/tmp" not in raw and "/home/" not in raw
    assert "Wave " not in raw

    data = json.loads(raw)
    assert data == colab_benchmarks_data()
    assert data["schema"] == "follow-me-site-colab-benchmarks/1"
    assert data["synthetic_research_only"] is True
    assert data["flight_ready"] is False
    assert data["owner_review_performed"] is False
    assert data["dataset"]["photo_count"] == 500
    assert data["dataset"]["person_count_all"] == 1950
    assert len(data["dataset"]["manifest_sha256"]) == 64

    models = data["detector_models"]
    assert [m["id"] for m in models] == [
        "yolox_nano_fp32",
        "yolox_nano_int8_dyn",
        "yolox_tiny_fp32",
        "yolox_tiny_int8_dyn",
        "yolox_s_fp32",
        "ssdlite320_mobilenet_v3_large_fp32",
    ]
    assert [m["profile_id"] for m in models] == [
        "yolox_nano", None, "yolox_tiny", "yolox_tiny_int8", "yolox_s", "ssdlite320",
    ]
    for m in models:
        assert m["license"] in ("Apache-2.0", "BSD-3-Clause")
        assert m["size_basis"] in ("onnx_file_bytes", "fp32_param_bytes")
    assert models[-1]["size_basis"] == "fp32_param_bytes"

    mc = data["wind_mc_summary"]
    assert mc["episodes"] == 50_000
    assert mc["total_episodes"] == 150_000
    assert mc["parity_max_abs_diff_clamped_ticks"] == 0
    assert mc["parity_max_abs_diff_max_hd_m"] <= 1e-3
    assert len(mc["wind_bins"]) == 4

    abl = data["altitude_corridor_ablation"]
    assert abl["episodes_per_regime"] == 50_000
    assert abl["total_episodes"] == 300_000
    assert abl["corridor_half_width_m"] == 30.0
    assert abl["parity_sample_count"] == 25
    assert abl["parity_max_abs_diff_max_hd_m"] <= 1e-3
    assert abl["parity_max_abs_diff_clamped_ticks"] == 0
    assert abl["parity_max_abs_diff_breach_ticks"] == 0
    assert len(abl["regimes"]) == 6

    qf = data["quant_followup"]
    assert qf["calibration_photo_count"] == 100
    assert qf["calibration_disjoint_verified"] is True
    assert qf["yolox_tiny_int8_crop_recall_035"] == models[3]["crop_recall_035"]
    assert models[3]["crop_recall_035"] is not None and models[3]["crop_recall_035"] > 0.7

    camera_html = (site / "camera.html").read_text(encoding="utf-8")
    assert 'id="colab-benchmarks-section"' in camera_html
    assert '<h2 id="colab-benchmarks-title">Offline permissive-licence detector comparison</h2>' in camera_html
    assert 'id="colab-detector-table"' in camera_html
    assert "flight_ready: false" in camera_html
    assert "docs/colab-benchmarks.md" in camera_html
    camera_js = (site / "assets" / "camera.js").read_text(encoding="utf-8")
    assert "data/colab-benchmarks.json" in camera_js
    assert "innerHTML" not in camera_js

    replay_html = (site / "replay.html").read_text(encoding="utf-8")
    assert 'id="colab-wind-section"' in replay_html
    assert '<h2 id="colab-wind-title">Offline 3D wind, dropout &amp; corridor Monte Carlo study</h2>' in replay_html
    assert 'id="colab-wind-table"' in replay_html
    assert 'id="colab-ablation-table"' in replay_html
    assert 'aria-labelledby="colab-wind-bins-title"' in replay_html
    assert 'aria-labelledby="colab-ablation-title"' in replay_html
    replay_js = (site / "assets" / "replay.js").read_text(encoding="utf-8")
    assert "data/colab-benchmarks.json" in replay_js
    assert "innerHTML" not in replay_js
    for forbidden_wind_lit in ("79.59%", "40.20%", "35.98%", "54.24%"):
        assert forbidden_wind_lit not in replay_js


def test_colab_benchmarks_data_missing_files_and_fail_closed_flags(tmp_path):
    from follow_me.website import ROOT

    # Missing either or both source benchmark files returns None cleanly.
    assert colab_benchmarks_data(tmp_path) is None
    bench_dir = tmp_path / "docs" / "benchmarks"
    bench_dir.mkdir(parents=True)
    bakeoff_src = json.loads((ROOT / "docs" / "benchmarks" / "colab-detector-bakeoff.json").read_text(encoding="utf-8"))
    mc_src = json.loads((ROOT / "docs" / "benchmarks" / "colab-wind-dropout-mc.json").read_text(encoding="utf-8"))

    (bench_dir / "colab-detector-bakeoff.json").write_text(json.dumps(bakeoff_src), encoding="utf-8")
    assert colab_benchmarks_data(tmp_path) is None

    # Fail-closed aggregation & partial-dataset behavior (bakeoff + mc only, omitting optional ablation/quant)
    bakeoff_mut = dict(bakeoff_src)
    bakeoff_mut["owner_review_performed"] = True
    bakeoff_mut["flight_ready"] = True
    bakeoff_mut["synthetic_research_only"] = False
    (bench_dir / "colab-detector-bakeoff.json").write_text(json.dumps(bakeoff_mut), encoding="utf-8")
    (bench_dir / "colab-wind-dropout-mc.json").write_text(json.dumps(mc_src), encoding="utf-8")

    combined = colab_benchmarks_data(tmp_path)
    assert combined is not None
    assert combined["owner_review_performed"] is False
    assert combined["flight_ready"] is False
    assert combined["synthetic_research_only"] is True
    assert "altitude_corridor_ablation" not in combined
    assert "quant_followup" not in combined
    tiny_i8 = next(m for m in combined["detector_models"] if m["id"] == "yolox_tiny_int8_dyn")
    assert tiny_i8["crop_recall_035"] is None

    # Adding optional Wave 29 ablation & quant files keeps combined flags fail-closed even if bakeoff+mc are mutated
    abl_src = json.loads((ROOT / "docs" / "benchmarks" / "colab-altitude-corridor-mc.json").read_text(encoding="utf-8"))
    quant_src = json.loads((ROOT / "docs" / "benchmarks" / "colab-quant-followup.json").read_text(encoding="utf-8"))
    mc_mut = dict(mc_src, owner_review_performed=True, flight_ready=True, synthetic_research_only=False)
    (bench_dir / "colab-wind-dropout-mc.json").write_text(json.dumps(mc_mut), encoding="utf-8")
    (bench_dir / "colab-altitude-corridor-mc.json").write_text(json.dumps(abl_src), encoding="utf-8")
    (bench_dir / "colab-quant-followup.json").write_text(json.dumps(quant_src), encoding="utf-8")
    combined_all = colab_benchmarks_data(tmp_path)
    assert combined_all is not None
    assert combined_all["owner_review_performed"] is False
    assert combined_all["flight_ready"] is False
    assert combined_all["synthetic_research_only"] is True
    assert "altitude_corridor_ablation" in combined_all
    assert "quant_followup" in combined_all
    tiny_i8_all = next(m for m in combined_all["detector_models"] if m["id"] == "yolox_tiny_int8_dyn")
    assert tiny_i8_all["crop_recall_035"] is not None

    # Strict bool enforcement: string "false" must raise ValueError instead of coercing to True
    bad_flag = dict(quant_src, flight_ready="false")
    (bench_dir / "colab-quant-followup.json").write_text(json.dumps(bad_flag), encoding="utf-8")
    with pytest.raises(ValueError, match="strict bool"):
        colab_benchmarks_data(tmp_path)

    # Manifest mismatch between quant follow-up and bakeoff fails closed
    bad_manifest = dict(quant_src, dataset=dict(quant_src["dataset"], manifest_sha256="0" * 64))
    (bench_dir / "colab-quant-followup.json").write_text(json.dumps(bad_manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="manifest_sha256"):
        colab_benchmarks_data(tmp_path)

    # Disjoint calibration verification must be strict bool True
    for bad_disjoint in (False, "true"):
        bad_q = dict(quant_src, dataset=dict(quant_src["dataset"], calibration_disjoint_verified=bad_disjoint))
        (bench_dir / "colab-quant-followup.json").write_text(json.dumps(bad_q), encoding="utf-8")
        with pytest.raises(ValueError, match="calibration_disjoint_verified"):
            colab_benchmarks_data(tmp_path)
    (bench_dir / "colab-quant-followup.json").write_text(json.dumps(quant_src), encoding="utf-8")

    # Paired seed_range mismatch and unexpected schema on ablation fail closed
    bad_seeds = dict(abl_src, config=dict(abl_src["config"], seed_range=[0, 10]))
    (bench_dir / "colab-altitude-corridor-mc.json").write_text(json.dumps(bad_seeds), encoding="utf-8")
    with pytest.raises(ValueError, match="seed_range"):
        colab_benchmarks_data(tmp_path)

    bad_schema = dict(abl_src, schema="wrong/0")
    (bench_dir / "colab-altitude-corridor-mc.json").write_text(json.dumps(bad_schema), encoding="utf-8")
    with pytest.raises(ValueError, match="schema"):
        colab_benchmarks_data(tmp_path)


def test_detector_profiles_python_to_js_and_html_parity(site):
    from follow_me.sim import DETECTOR_PROFILES

    py_profiles = list(DETECTOR_PROFILES.keys())
    py_whole_only = [k for k, prof in DETECTOR_PROFILES.items() if prof.crop_recall is None]

    # 1. detector-profiles.js is the single zero-import DOM-free JS source of truth matching Python sim.DETECTOR_PROFILES.
    dp_js = (site / "assets" / "detector-profiles.js").read_text(encoding="utf-8")
    assert re.search(r"^\s*import\b|\bimport\s*\(", dp_js, re.M) is None
    assert re.search(r"\b(window|document)\b", dp_js) is None
    m_profs = re.search(r"export const DETECTOR_PROFILES = Object\.freeze\(\[(.*?)\]\);", dp_js, re.S)
    assert m_profs is not None
    js_profiles = re.findall(r'"([^"]+)"', m_profs.group(1))
    assert js_profiles == py_profiles

    m_whole = re.search(r"export const WHOLE_FRAME_ONLY_DETECTORS = Object\.freeze\(\[(.*?)\]\);", dp_js, re.S)
    assert m_whole is not None
    js_whole_only = re.findall(r'"([^"]+)"', m_whole.group(1))
    assert js_whole_only == py_whole_only

    m_labels = re.search(r"export const DETECTOR_LABELS = Object\.freeze\(\{(.*?)\}\);", dp_js, re.S)
    assert m_labels is not None
    js_label_keys = re.findall(r"([A-Za-z0-9_]+)\s*:", m_labels.group(1))
    assert js_label_keys == py_profiles

    # 2. replay-worker.js imports directly from DOM-free detector-profiles.js (never common.js or replay-files.js);
    #    replay-files.js re-exports from detector-profiles.js; replay.js uses detectorLabel without duplicating literals.
    rw_js = (site / "assets" / "replay-worker.js").read_text(encoding="utf-8")
    assert 'from "./detector-profiles.js"' in rw_js
    assert 'from "./replay-files.js"' not in rw_js
    assert 'from "./common.js"' not in rw_js
    assert "DETECTOR_PROFILES" in rw_js and "WHOLE_FRAME_ONLY_DETECTORS" in rw_js
    assert '"yolox_tiny_int8"' not in rw_js

    rf_js = (site / "assets" / "replay-files.js").read_text(encoding="utf-8")
    assert 'from "./detector-profiles.js"' in rf_js
    assert "export const DETECTOR_PROFILES =" not in rf_js

    replay_js = (site / "assets" / "replay.js").read_text(encoding="utf-8")
    assert "detectorLabel" in replay_js
    assert "const DETECTOR_LABELS =" not in replay_js

    # 3. site/replay.html <select id="opt-camera-detector"> options match sim.DETECTOR_PROFILES in order.
    replay_html = (site / "replay.html").read_text(encoding="utf-8")
    m_select = re.search(r'<select id="opt-camera-detector"[^>]*>(.*?)</select>', replay_html, re.S)
    assert m_select is not None
    html_vals = [v for v in re.findall(r'<option value="([^"]*)">', m_select.group(1)) if v]
    assert html_vals == py_profiles

    # 4. camera.js derives benchmark footnote numbers from data/colab-benchmarks.json (no hardcoded metrics).
    camera_js = (site / "assets" / "camera.js").read_text(encoding="utf-8")
    for forbidden_literal in ("3.66 MB", "71.08%", "35.86 MB", "70.41%", "5.16 MB", "60.10%", "76.05%", "16.25 m", "0.15%", "0.05%", "0.41%"):
        assert forbidden_literal not in camera_js
    assert 'h("th", { scope: "row" }' in camera_js
