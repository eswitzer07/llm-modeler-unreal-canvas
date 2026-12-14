"""Run inside Blender by LLM Modeler. Not imported by the worker tests.

Headless invocation::

    blender --background --factory-startup --python blender_driver.py -- --job JOB --step N --phase model|export

MCP mode execs this file and then calls ``main(argv)`` in the open Blender.

Each model step reloads ``work/scene.blend`` when it exists, runs ``scripts/step_NNN.py``,
renders three previews, and saves the blend again. The export phase opens that blend, applies
pivot and size, and writes the GLB, FBX, and final blend named in manifest.json.
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path


PREVIEW_ENGINES = ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE", "CYCLES", "BLENDER_WORKBENCH")
UNIT_METERS = {"meters": 1.0, "centimeters": 0.01, "millimeters": 0.001}


def main(argv=None) -> int:
    args = _args(list(sys.argv[1:] if argv is None else argv))
    job = Path(args["job"])
    step = int(args["step"])
    phase = args["phase"]
    try:
        import bpy  # noqa: F401
    except Exception as error:
        _write_failure(job, step, phase, f"bpy is not available ({error})")
        return 1
    try:
        if phase == "export":
            _export(job)
        else:
            _model(job, step)
    except SystemExit:
        _write_failure(job, step, phase, "the script called sys.exit()")
        return 1
    except Exception as error:
        _write_failure(job, step, phase, f"{type(error).__name__}: {error}\n{traceback.format_exc()}")
        return 1
    return 0


def _args(argv: list[str]) -> dict:
    out = {"job": "", "step": "0", "phase": "model"}
    tokens = [token for token in argv if token != "--"]
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in ("--job", "--step", "--phase") and index + 1 < len(tokens):
            out[token[2:]] = tokens[index + 1]
            index += 2
            continue
        index += 1
    if not out["job"]:
        raise RuntimeError("blender_driver needs --job")
    return out


def _manifest(job: Path) -> dict:
    return json.loads((job / "manifest.json").read_text(encoding="utf-8"))


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _write_failure(job: Path, step: int, phase: str, message: str) -> None:
    payload = {"ok": False, "error": message, "polycount": 0, "previews": [], "stdout": ""}
    if phase == "export":
        _write_json(job / "output" / "export.json", payload)
    else:
        _write_json(job / "steps" / f"step_{step:03d}.json", payload)


def _mesh_objects(bpy):
    return [obj for obj in bpy.data.objects if obj.type == "MESH" and not obj.name.startswith("LLMPreview")]


def _world_bbox(objects):
    from mathutils import Vector
    low = Vector((1e18, 1e18, 1e18))
    high = Vector((-1e18, -1e18, -1e18))
    any_point = False
    for obj in objects:
        for corner in obj.bound_box:
            point = obj.matrix_world @ Vector(corner)
            low.x, low.y, low.z = min(low.x, point.x), min(low.y, point.y), min(low.z, point.z)
            high.x, high.y, high.z = max(high.x, point.x), max(high.y, point.y), max(high.z, point.z)
            any_point = True
    if not any_point:
        return None
    return low, high


def _polycount(objects) -> int:
    return sum(len(obj.data.polygons) for obj in objects if obj.data is not None)


def _set_units(bpy, units: str) -> None:
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = UNIT_METERS.get(units, 0.01)


def _open_work(bpy, job: Path) -> None:
    blend = job / "work" / "scene.blend"
    if blend.is_file():
        bpy.ops.wm.open_mainfile(filepath=str(blend))


def _save_work(bpy, job: Path) -> None:
    dest = job / "work" / "scene.blend"
    dest.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(dest), copy=False)


def _run_user_script(path: Path) -> str:
    import bpy
    import bmesh
    import mathutils
    import io
    from contextlib import redirect_stdout
    source = path.read_text(encoding="utf-8")
    namespace = {"bpy": bpy, "bmesh": bmesh, "mathutils": mathutils}
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        exec(compile(source, str(path), "exec"), namespace, namespace)
    return buffer.getvalue()


def _look_at(camera, target):
    direction = target - camera.location
    camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def _render_previews(bpy, job: Path, step: int) -> list[str]:
    objects = _mesh_objects(bpy)
    bounds = _world_bbox(objects)
    if bounds is None:
        return []
    low, high = bounds
    center = (low + high) * 0.5
    size = max(high.x - low.x, high.y - low.y, high.z - low.z, 0.01)
    distance = size * 2.4
    scene = bpy.context.scene
    _prepare_engine(scene)
    scene.render.resolution_x = 640
    scene.render.resolution_y = 640
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.film_transparent = False

    cam_data = bpy.data.cameras.new("LLMPreviewCam")
    cam_data.lens = 50
    # Blender's default clip range (0.1 to 100 units) hides anything large. In centimeters
    # a building-sized asset is thousands of units across, so fit the range to the view.
    cam_data.clip_start = max(0.001, size * 0.001)
    cam_data.clip_end = distance + size * 4
    camera = bpy.data.objects.new("LLMPreviewCam", cam_data)
    light_data = bpy.data.lights.new("LLMPreviewLight", "SUN")
    light_data.energy = 3
    light = bpy.data.objects.new("LLMPreviewLight", light_data)
    scene.collection.objects.link(camera)
    scene.collection.objects.link(light)
    light.rotation_euler = (0.8, 0.2, 0.4)

    views = {
        "front": (center.x, center.y - distance, center.z + size * 0.15),
        "side": (center.x + distance, center.y, center.z + size * 0.15),
        "three_quarter": (center.x + distance * 0.7, center.y - distance * 0.7, center.z + distance * 0.35),
    }
    written = []
    try:
        for name, position in views.items():
            camera.location = position
            _look_at(camera, center)
            scene.camera = camera
            dest = job / "previews" / f"step_{step:03d}_{name}.png"
            dest.parent.mkdir(parents=True, exist_ok=True)
            scene.render.filepath = str(dest)
            bpy.ops.render.render(write_still=True)
            if dest.is_file():
                written.append(dest.relative_to(job).as_posix())
    finally:
        bpy.data.objects.remove(camera, do_unlink=True)
        bpy.data.objects.remove(light, do_unlink=True)
        bpy.data.cameras.remove(cam_data)
        bpy.data.lights.remove(light_data)
    return written


def _prepare_engine(scene) -> None:
    for engine in PREVIEW_ENGINES:
        try:
            scene.render.engine = engine
        except Exception:
            continue
        if engine == "CYCLES":
            try:
                scene.cycles.device = "CPU"
                scene.cycles.samples = 16
                scene.cycles.use_denoising = False
            except Exception:
                pass
        return


def _select_export(bpy) -> list:
    bpy.ops.object.select_all(action="DESELECT")
    chosen = []
    for obj in list(bpy.data.objects):
        if obj.name.startswith("LLMPreview"):
            continue
        if obj.type in {"MESH", "ARMATURE", "EMPTY", "CURVE"}:
            obj.select_set(True)
            chosen.append(obj)
    if chosen:
        bpy.context.view_layer.objects.active = chosen[0]
    return chosen


def _apply_pivot(bpy, pivot: str) -> None:
    if pivot == "as_modeled":
        return
    from mathutils import Vector
    objects = _mesh_objects(bpy)
    bounds = _world_bbox(objects)
    if bounds is None:
        return
    low, high = bounds
    if pivot == "center":
        delta = -((low + high) * 0.5)
    elif pivot == "base":
        delta = Vector((-((low.x + high.x) * 0.5), -((low.y + high.y) * 0.5), -low.z))
    else:
        delta = None
    _select_export(bpy)
    if delta is not None and delta.length > 1e-9:
        bpy.ops.transform.translate(value=(delta.x, delta.y, delta.z))
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    scene = bpy.context.scene
    scene.cursor.location = (0.0, 0.0, 0.0)
    if objects:
        bpy.ops.object.origin_set(type="ORIGIN_CURSOR")


def _apply_size(bpy, target_size, units: str) -> None:
    if not target_size:
        return
    objects = _mesh_objects(bpy)
    bounds = _world_bbox(objects)
    if bounds is None:
        return
    low, high = bounds
    height = high.z - low.z
    if height <= 1e-8:
        return
    # target_size is in the scene unit. One Blender unit is one of those units.
    factor = float(target_size) / height
    if abs(factor - 1.0) < 1e-4:
        return
    _select_export(bpy)
    bpy.ops.transform.resize(value=(factor, factor, factor))
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)


def _decimate_to(bpy, budget: int) -> str:
    objects = _mesh_objects(bpy)
    total = _polycount(objects)
    if not budget or total <= budget or total <= 0:
        return ""
    ratio = max(0.01, min(1.0, budget / total))
    for obj in objects:
        modifier = obj.modifiers.new("LLMBudget", "DECIMATE")
        modifier.ratio = ratio
        bpy.context.view_layer.objects.active = obj
        for item in bpy.data.objects:
            item.select_set(item == obj)
        try:
            bpy.ops.object.modifier_apply(modifier=modifier.name)
        except Exception:
            obj.modifiers.remove(modifier)
    return f"Decimated toward {budget} faces (ratio {ratio:.3f})."


def _model(job: Path, step: int) -> None:
    import bpy
    manifest = _manifest(job)
    _open_work(bpy, job)
    _set_units(bpy, manifest.get("units") or "centimeters")
    script = job / "scripts" / f"step_{step:03d}.py"
    stdout = ""
    error = ""
    ok = True
    if script.is_file() and script.read_text(encoding="utf-8").strip():
        try:
            # Reference paths in the brief are relative to the job folder.
            previous = os.getcwd()
            os.chdir(job)
            try:
                stdout = _run_user_script(script)
            finally:
                os.chdir(previous)
        except Exception as exc:
            ok = False
            error = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
    previews = []
    if ok:
        try:
            previews = _render_previews(bpy, job, step)
        except Exception as exc:
            error = f"preview failed: {exc}"
        _remove_preview_objects(bpy)
        try:
            _save_work(bpy, job)
        except Exception as exc:
            ok = False
            error = f"could not save the blend: {exc}"
    objects = _mesh_objects(bpy)
    _write_json(job / "steps" / f"step_{step:03d}.json", {
        "ok": ok,
        "error": error,
        "stdout": stdout[-4000:],
        "polycount": _polycount(objects),
        "previews": previews,
        "objects": [obj.name for obj in objects],
    })


def _remove_preview_objects(bpy) -> None:
    for obj in list(bpy.data.objects):
        if obj.name.startswith("LLMPreview"):
            bpy.data.objects.remove(obj, do_unlink=True)


def _export(job: Path) -> None:
    import bpy
    manifest = _manifest(job)
    blend = job / "work" / "scene.blend"
    if not blend.is_file():
        raise RuntimeError("No Blender scene was saved. The model did not produce a mesh.")
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    _set_units(bpy, manifest.get("units") or "centimeters")
    note = ""
    try:
        _apply_pivot(bpy, manifest.get("pivot") or "base")
    except Exception as exc:
        note += f"Pivot was left as modeled ({exc}). "
    try:
        _apply_size(bpy, manifest.get("target_size"), manifest.get("units") or "centimeters")
    except Exception as exc:
        note += f"Size was left as modeled ({exc}). "
    budget = manifest.get("poly_budget")
    if isinstance(budget, int) and budget > 0:
        try:
            note += _decimate_to(bpy, budget)
        except Exception as exc:
            note += f"Poly budget was not applied ({exc}). "
    objects = _mesh_objects(bpy)
    if not objects:
        raise RuntimeError("The scene has no mesh to export.")
    chosen = _select_export(bpy)
    if not chosen:
        raise RuntimeError("The scene has no mesh to export.")
    outputs = manifest["outputs"]
    glb = job / outputs["mesh_glb"]
    fbx = job / outputs["mesh_fbx"]
    final_blend = job / outputs["blend"]
    for path in (glb, fbx, final_blend):
        path.parent.mkdir(parents=True, exist_ok=True)
    export_format = manifest.get("export_format") or "both"
    glb_error = ""
    fbx_error = ""
    if export_format in ("glb", "both", "fbx"):
        # The canvas imports a GLB the way Meshy does, including when the card asked for FBX.
        try:
            bpy.ops.export_scene.gltf(
                filepath=str(glb),
                export_format="GLB",
                use_selection=True,
                export_apply=True,
            )
        except Exception as exc:
            glb_error = str(exc)
    if export_format in ("fbx", "both"):
        try:
            bpy.ops.export_scene.fbx(
                filepath=str(fbx),
                use_selection=True,
                apply_unit_scale=True,
                apply_scale_options="FBX_SCALE_ALL",
                mesh_smooth_type="FACE",
                path_mode="COPY",
                embed_textures=True,
                use_mesh_modifiers=True,
            )
        except Exception as exc:
            fbx_error = str(exc)
    _remove_preview_objects(bpy)
    bpy.ops.wm.save_as_mainfile(filepath=str(final_blend), copy=True)
    if glb_error and not glb.is_file():
        raise RuntimeError(f"GLB export failed: {glb_error}")
    _write_json(job / "output" / "export.json", {
        "ok": True,
        "glb": outputs["mesh_glb"] if glb.is_file() else "",
        "fbx": outputs["mesh_fbx"] if fbx.is_file() else "",
        "blend": outputs["blend"] if final_blend.is_file() else "",
        "polycount": _polycount(_mesh_objects(bpy)),
        "error": " ".join(part for part in (note, glb_error, fbx_error) if part).strip(),
        "previews": sorted(path.relative_to(job).as_posix()
                           for path in (job / "previews").glob("*.png")),
    })


if __name__ == "__main__":
    sys.exit(main())
