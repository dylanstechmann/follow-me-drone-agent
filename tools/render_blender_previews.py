"""Headless Blender script: convert OpenSCAD STL parts into build-time GLB 3D models
and 2x2 studio turntable PNG previews (640x480) using Cycles CPU.

Invoked by ``follow_me.website --render-previews`` (never committed to git):
  PATH="/usr/bin:/bin:$PATH" blender --background --python tools/render_blender_previews.py -- CAD_DIR STL_DIR OUT_DIR
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

ANGLES_DEG = (35.0, 125.0, 215.0, 305.0)
TILE_W = 320
TILE_H = 240
SHEET_W = TILE_W * 2
SHEET_H = TILE_H * 2


def _parse_args() -> tuple[Path, Path, Path]:
    if "--" not in sys.argv:
        raise SystemExit("usage: blender --background --python render_blender_previews.py -- CAD_DIR STL_DIR OUT_DIR")
    extra = sys.argv[sys.argv.index("--") + 1 :]
    if len(extra) != 3:
        raise SystemExit("expected exactly 3 arguments: CAD_DIR STL_DIR OUT_DIR")
    return Path(extra[0]), Path(extra[1]), Path(extra[2])


def _make_material(name: str, rgba: tuple[float, float, float, float], roughness: float) -> bpy.types.Material:
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = rgba
        bsdf.inputs["Roughness"].default_value = roughness
    return mat


def _world_bounds(obj: bpy.types.Object) -> tuple[Vector, Vector]:
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    xs = [c.x for c in corners]
    ys = [c.y for c in corners]
    zs = [c.z for c in corners]
    return Vector((min(xs), min(ys), min(zs))), Vector((max(xs), max(ys), max(zs)))


def _add_area_light(name: str, loc: tuple[float, float, float], target: Vector, energy: float, size: float) -> None:
    data = bpy.data.lights.new(name=name, type="AREA")
    data.energy = energy
    data.size = size
    obj = bpy.data.objects.new(name=name, object_data=data)
    bpy.context.scene.collection.objects.link(obj)
    obj.location = Vector(loc)
    direction = target - obj.location
    obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def _compose_2x2_sheet(tile_paths: list[Path], out_png: Path) -> None:
    """Stitch four 320x240 RGBA renders into one 640x480 PNG using Blender's image buffer."""
    sheet = bpy.data.images.new(name="turntable_sheet", width=SHEET_W, height=SHEET_H, alpha=True)
    # Blender image buffers are bottom-up RGBA floats (row 0 is bottom of image).
    buf = [0.0] * (SHEET_W * SHEET_H * 4)
    # Layout: top-left=0, top-right=1, bottom-left=2, bottom-right=3.
    offsets = [(0, TILE_H), (TILE_W, TILE_H), (0, 0), (TILE_W, 0)]
    for path, (ox, oy) in zip(tile_paths, offsets):
        img = bpy.data.images.load(str(path))
        pixels = list(img.pixels[:])
        for y in range(TILE_H):
            src_row = y * TILE_W * 4
            dst_row = ((oy + y) * SHEET_W + ox) * 4
            buf[dst_row : dst_row + TILE_W * 4] = pixels[src_row : src_row + TILE_W * 4]
        bpy.data.images.remove(img)

    sheet.pixels.foreach_set(buf)
    # Draw a subtle 2px studio divider cross between the 4 turntable quadrants.
    div = (0.76, 0.76, 0.74, 1.0)
    for y in range(SHEET_H):
        for x in (TILE_W - 1, TILE_W):
            idx = (y * SHEET_W + x) * 4
            buf[idx : idx + 4] = div
    for x in range(SHEET_W):
        for y in (TILE_H - 1, TILE_H):
            idx = (y * SHEET_W + x) * 4
            buf[idx : idx + 4] = div
    sheet.pixels.foreach_set(buf)
    sheet.filepath_raw = str(out_png)
    sheet.file_format = "PNG"
    sheet.save()
    bpy.data.images.remove(sheet)


def render_part(part_id: str, stl_path: Path, out_dir: Path) -> dict[str, object]:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene

    # Import STL (OpenSCAD exports mm; convert to meters for glTF 2.0 and physical Cycles lighting).
    bpy.ops.import_mesh.stl(filepath=str(stl_path))
    imported = list(bpy.context.selected_objects)
    if not imported:
        raise RuntimeError(f"no mesh object imported from {stl_path}")
    obj = imported[0]
    obj.name = part_id
    obj.scale = (0.001, 0.001, 0.001)
    bpy.context.view_layer.update()
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    bmin, bmax = _world_bounds(obj)
    center_xy = Vector(((bmin.x + bmax.x) / 2.0, (bmin.y + bmax.y) / 2.0, bmin.z))
    obj.location = -center_xy
    bpy.context.view_layer.update()
    bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)

    # Linear RGB for #2a78d6 workshop filament blue (sRGB -> linear).
    part_mat = _make_material(f"{part_id}_filament", (0.024, 0.185, 0.672, 1.0), roughness=0.45)
    obj.data.materials.clear()
    obj.data.materials.append(part_mat)

    # Export clean GLB containing only the printable part mesh (before adding studio props).
    glb_path = out_dir / f"{part_id}.glb"
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.ops.export_scene.gltf(
        filepath=str(glb_path),
        export_format="GLB",
        use_selection=True,
        export_apply=True,
    )

    bmin, bmax = _world_bounds(obj)
    size = bmax - bmin
    span = max(size.x, size.y, size.z, 0.02)
    target = Vector((0.0, 0.0, size.z * 0.45))

    # Subtle matte studio ground plane (linear neutral light grey so contact shadows read cleanly).
    bpy.ops.mesh.primitive_plane_add(size=span * 12.0, location=(0.0, 0.0, -0.0002))
    floor = bpy.context.active_object
    floor.name = "studio_floor"
    floor.data.materials.append(_make_material("studio_floor_mat", (0.58, 0.58, 0.55, 1.0), roughness=0.9))

    # World background
    world = bpy.data.worlds.new("studio_world")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg is not None:
        bg.inputs["Color"].default_value = (0.42, 0.43, 0.45, 1.0)
        bg.inputs["Strength"].default_value = 0.45

    # 3-point studio lighting scaled to the part span
    d = span * 2.4
    _add_area_light("key_light", (d, -d * 0.9, d * 1.4), target, energy=d * d * 18.0, size=span * 1.4)
    _add_area_light("fill_light", (-d * 1.1, -d * 0.6, d * 0.9), target, energy=d * d * 6.0, size=span * 2.0)
    _add_area_light("rim_light", (-d * 0.4, d * 1.3, d * 1.1), target, energy=d * d * 9.0, size=span * 1.2)

    # Camera + Cycles CPU settings
    cam_data = bpy.data.cameras.new("turntable_cam")
    cam_data.lens = 50.0
    cam_data.clip_start = max(0.001, span * 0.01)
    cam_data.clip_end = max(10.0, span * 50.0)
    cam = bpy.data.objects.new("turntable_cam", cam_data)
    scene.collection.objects.link(cam)
    scene.camera = cam

    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 24
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 4
    scene.render.resolution_x = TILE_W
    scene.render.resolution_y = TILE_H
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.view_settings.view_transform = "Filmic"

    radius = span * 1.85
    elev_rad = math.radians(30.0)
    tile_paths: list[Path] = []
    for idx, az_deg in enumerate(ANGLES_DEG):
        az = math.radians(az_deg)
        cam.location = Vector((
            target.x + radius * math.cos(elev_rad) * math.cos(az),
            target.y + radius * math.cos(elev_rad) * math.sin(az),
            target.z + radius * math.sin(elev_rad),
        ))
        cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
        tile_path = out_dir / f".tmp-{part_id}-{idx}.png"
        scene.render.filepath = str(tile_path)
        bpy.ops.render.render(write_still=True)
        tile_paths.append(tile_path)

    sheet_path = out_dir / f"{part_id}-turntable.png"
    _compose_2x2_sheet(tile_paths, sheet_path)
    for tile in tile_paths:
        tile.unlink(missing_ok=True)

    return {
        "id": part_id,
        "glb": glb_path.name,
        "glb_bytes": glb_path.stat().st_size,
        "preview_png": sheet_path.name,
        "png_bytes": sheet_path.stat().st_size,
    }


def main() -> None:
    cad_dir, stl_dir, out_dir = _parse_args()
    manifest = json.loads((cad_dir / "parts.json").read_text(encoding="utf-8"))
    out_dir.mkdir(parents=True, exist_ok=True)
    for entry in manifest["parts"]:
        part_id = entry["id"]
        stl_path = stl_dir / f"{part_id}.stl"
        if not stl_path.is_file():
            raise SystemExit(f"missing STL for {part_id}: {stl_path}")
        result = render_part(part_id, stl_path, out_dir)
        print(json.dumps(result, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
