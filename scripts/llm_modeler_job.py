"""Build the LLM Modeler job folder and classify reference files.

The folder is the contract an external agent (or a human) completes. See README. Nothing written here
includes an API key: callers pass the secret strings to strip, and classification never reads the environment
for credentials.

Stdlib only.
"""
from __future__ import annotations

import json
import re
import shutil
import uuid
from pathlib import Path

import llm_modeler_redact as redact

CONTRACT = "llm-modeler-job/1"
MAX_SEQUENCE_FRAMES = 24

IMAGE_EXT = {
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tga", ".tif", ".tiff", ".exr", ".hdr", ".gif",
}
MESH_EXT = {".fbx", ".obj", ".glb", ".gltf", ".stl", ".dae", ".abc"}
USD_EXT = {".usd", ".usda", ".usdc", ".usdz"}
BLEND_EXT = {".blend"}
SPLAT_EXT = {".spz", ".splat", ".ksplat"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".avi", ".mkv", ".m4v", ".wmv"}
TEXT_EXT = {".txt", ".md", ".rst", ".csv", ".json", ".yaml", ".yml", ".markdown"}
POINT_EXT = {".las", ".laz", ".pcd", ".xyz", ".pts", ".e57"}
ALL_EXT = IMAGE_EXT | MESH_EXT | USD_EXT | BLEND_EXT | SPLAT_EXT | VIDEO_EXT | TEXT_EXT | POINT_EXT | {".ply"}

UNITS = ("meters", "centimeters", "millimeters")
PIVOTS = ("base", "center", "origin", "as_modeled")
FORMATS = ("glb", "fbx", "both")
MODES = ("headless", "mcp")

# Job fields that are settings, not reference files.
SETTING_KEYS = {
    "provider", "model", "hermes_provider", "hermes_skills", "custom_command", "inbox", "wait_minutes",
    "poly_budget", "units", "target_size", "size", "pivot", "name", "export_format", "max_iterations",
    "blender_mode", "blender_path", "mcp_host", "mcp_port", "prompt", "style", "style_notes", "out_dir",
    "inputs", "params", "reference_bundle", "canvas_id", "node_id", "execution_id",
    "level_instance", "editor_mcp_url",
}
# Text blobs whose lines are paths, URLs, or notes.
TEXT_LIST_KEYS = {"files", "file", "extra", "extra_files", "urls", "url", "paths", "references"}

_URL = re.compile(r"^[a-z][a-z0-9+.-]*://\S+$", re.IGNORECASE)
_WINDOWS_PATH = re.compile(r"^[A-Za-z]:[\\/]")


def safe_name(value: str, fallback: str = "Model") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (value or "").strip()).strip("._")
    return (cleaned[:80] or fallback)


def default_inbox() -> Path:
    import os
    import sys
    override = os.environ.get("LLM_MODELER_INBOX", "").strip()
    if override:
        path = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        path = base / "LLMModeler" / "inbox"
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "LLMModeler" / "inbox"
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
        path = base / "llm-modeler" / "inbox"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _as_int(value, default: int = 0) -> int:
    if value in (None, "", "none", "None"):
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _as_float(value, default: float = 0.0) -> float:
    if value in (None, "", "none", "None"):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def normalize_settings(raw: dict) -> dict:
    """Card and toolshelf values as the job folder and the worker share them."""
    provider = str(raw.get("provider") or "claude-cli").strip().lower()
    aliases = {
        "claude": "claude-cli", "claude-code": "claude-cli", "anthropic-api": "anthropic",
        "codex": "codex-cli", "openai-api": "openai", "grok": "external", "grok-bot": "external",
        "external-agent": "external", "command": "custom",
    }
    provider = aliases.get(provider, provider)
    units = str(raw.get("units") or "centimeters").strip().lower()
    if units in {"unreal", "unreal_cm", "cm"}:
        units = "centimeters"
    if units not in UNITS:
        units = "centimeters"
    pivot = str(raw.get("pivot") or "base").strip().lower().replace("-", "_").replace(" ", "_")
    if pivot not in PIVOTS:
        pivot = "base"
    export_format = str(raw.get("export_format") or "both").strip().lower()
    if export_format not in FORMATS:
        export_format = "both"
    mode = str(raw.get("blender_mode") or "headless").strip().lower()
    if mode not in MODES:
        mode = "headless"
    poly = _as_int(raw.get("poly_budget"), 0)
    size = _as_float(raw.get("target_size", raw.get("size")), 0.0)
    iterations = _as_int(raw.get("max_iterations"), 4)
    iterations = min(12, max(1, iterations))
    wait = _as_int(raw.get("wait_minutes"), 60)
    wait = min(240, max(1, wait))
    port = _as_int(raw.get("mcp_port"), 9876)
    port = min(65535, max(1, port))
    host = str(raw.get("mcp_host") or "127.0.0.1").strip() or "127.0.0.1"
    return {
        "provider": provider,
        "model": str(raw.get("model") or "").strip(),
        "hermes_provider": str(raw.get("hermes_provider") or "").strip(),
        "hermes_skills": str(raw.get("hermes_skills") or "").strip(),
        "custom_command": str(raw.get("custom_command") or "").strip(),
        "inbox": str(raw.get("inbox") or "").strip(),
        "wait_minutes": wait,
        "poly_budget": poly if poly > 0 else None,
        "units": units,
        "target_size": size if size > 0 else None,
        "pivot": pivot,
        "name": safe_name(str(raw.get("name") or "Model")),
        "export_format": export_format,
        "max_iterations": iterations,
        "blender_mode": mode,
        "blender_path": str(raw.get("blender_path") or "").strip(),
        "mcp_host": host,
        "mcp_port": port,
    }


def looks_like_path(value: str) -> bool:
    if not value or any(char in value for char in "\r\n"):
        return False
    if _URL.match(value):
        return False
    if value.startswith(("/", "\\", "~")) or _WINDOWS_PATH.match(value):
        return True
    lowered = value.lower()
    if any(lowered.endswith(ext) for ext in ALL_EXT):
        return True
    try:
        return Path(value).expanduser().exists()
    except OSError:
        return False


def iter_values(value) -> list[str]:
    """Canvas passes a path, a list of paths, or a JSON list in a string."""
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith(("[", "{")):
            try:
                value = json.loads(stripped)
            except ValueError:
                return [stripped] if stripped else []
        else:
            return [stripped] if stripped else []
    if isinstance(value, dict):
        for key in ("path", "url", "file", "filepath"):
            if isinstance(value.get(key), str) and value[key].strip():
                return [value[key].strip()]
        return []
    if isinstance(value, (list, tuple)):
        found = []
        for item in value:
            found.extend(iter_values(item))
        return found
    if value is None or isinstance(value, (bool, int, float)):
        return []
    return []


def tokens_from_text(text: str) -> list[str]:
    """One path, URL, or note per line. A line of several paths is split."""
    items = []
    for line in text.splitlines():
        line = line.strip().strip(",")
        if not line or line.startswith("#"):
            continue
        if _URL.match(line) or looks_like_path(line):
            items.append(line)
            continue
        parts = [part.strip(",") for part in line.split() if part.strip(",")]
        if len(parts) > 1 and all(_URL.match(part) or looks_like_path(part) for part in parts):
            items.extend(parts)
        else:
            items.append(line)
    return items


def _read_head(path: Path, count: int = 4096) -> bytes:
    try:
        with path.open("rb") as stream:
            return stream.read(count)
    except OSError:
        return b""


def _ply_type(path: Path) -> tuple[str, str]:
    head = _read_head(path, 16384).decode("utf-8", "replace").lower()
    if any(token in head for token in ("f_dc", "scale_0", "rot_0", "opacity")):
        return "splat", "ply gaussian splat"
    if "element face" in head or "element polygon" in head:
        return "mesh", "ply mesh"
    if "element vertex" in head:
        return "point_cloud", "ply point cloud"
    return "file", "ply"


def sniff(head: bytes) -> tuple[str, str] | None:
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image", "jpeg"
    if len(head) >= 12 and head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image", "webp"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image", "gif"
    if head.startswith(b"glTF"):
        return "mesh", "glb"
    if head.startswith(b"BLENDER"):
        return "blend", "blend"
    if head.startswith(b"Kaydara FBX"):
        return "mesh", "fbx"
    if head.startswith(b"PXR-USDC") or head.startswith(b"#usda"):
        return "mesh", "usd"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "video", "mp4"
    return None


def _from_extension(ext: str) -> tuple[str, str]:
    if ext in IMAGE_EXT:
        return "image", ext
    if ext in MESH_EXT or ext in USD_EXT:
        return "mesh", ext
    if ext in BLEND_EXT:
        return "blend", ext
    if ext in SPLAT_EXT:
        return "splat", ext
    if ext in VIDEO_EXT:
        return "video", ext
    if ext in POINT_EXT:
        return "point_cloud", ext
    if ext in TEXT_EXT:
        return "text", ext
    return "file", ext or "no extension"


def classify(raw: str) -> dict:
    """Type of one reference. Missing and unknown files are described, not rejected.

    ``type`` is one of image, image_sequence, mesh, blend, splat, point_cloud, video, text, url, file.
    """
    text = raw.strip()
    if _URL.match(text):
        return {"type": "url", "notes": "url", "extension": "", "missing": False}
    path = Path(text).expanduser()
    ext = path.suffix.lower()
    if not path.exists():
        kind, notes = _ply_type(path) if ext == ".ply" else _from_extension(ext)
        if ext == ".ply" and not path.exists():
            kind, notes = "file", "ply"
        suffix = "path does not exist"
        return {"type": kind if ext else "file", "notes": f"{notes}; {suffix}" if notes else suffix,
                "extension": ext, "missing": True}
    if path.is_dir():
        frames = sorted(item for item in path.iterdir() if item.is_file() and item.suffix.lower() in IMAGE_EXT)
        if frames:
            return {"type": "image_sequence", "notes": f"{len(frames)} frames", "extension": "", "missing": False}
        return {"type": "file", "notes": "directory", "extension": "", "missing": False}
    if ext == ".ply":
        kind, notes = _ply_type(path)
        return {"type": kind, "notes": notes, "extension": ext, "missing": False}
    sniffed = sniff(_read_head(path))
    if ext in ALL_EXT or ext in {".ply"}:
        kind, notes = _from_extension(ext)
        if sniffed and sniffed[0] != kind and ext not in TEXT_EXT:
            notes = f"{notes}; sniffed {sniffed[1]}"
        return {"type": kind, "notes": notes, "extension": ext, "missing": False}
    if sniffed:
        return {"type": sniffed[0], "notes": f"sniffed {sniffed[1]}", "extension": ext, "missing": False}
    return {"type": "file", "notes": ext or "no extension", "extension": ext, "missing": False}


def gather_references(mapping: dict) -> list[tuple[str, str]]:
    """``(source, raw)`` pairs from a flat job or an inputs object. Settings are skipped."""
    found: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(source: str, raw: str) -> None:
        raw = raw.strip()
        if not raw:
            return
        key = (source, raw)
        if key in seen:
            return
        seen.add(key)
        found.append(key)

    bundle = mapping.get("reference_bundle")
    if isinstance(bundle, str) and bundle.strip().startswith("{"):
        try:
            parsed = json.loads(bundle)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            mapping = {**parsed, **{key: value for key, value in mapping.items() if key != "reference_bundle"}}

    for key, value in mapping.items():
        if key in SETTING_KEYS or key == "reference_bundle":
            continue
        for item in iter_values(value):
            multiline = any(char in item for char in "\r\n")
            if key in TEXT_LIST_KEYS and (multiline or (not looks_like_path(item) and not _URL.match(item))):
                for token in tokens_from_text(item):
                    add(key, token)
            else:
                add(str(key), item)
    return found


def _rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _stage_file(src: Path, dest_dir: Path, index: int) -> tuple[Path, str]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        frames = sorted(item for item in src.iterdir() if item.is_file() and item.suffix.lower() in IMAGE_EXT)
        folder = dest_dir / f"{index:03d}-{safe_name(src.name, 'sequence')}"
        folder.mkdir(parents=True, exist_ok=True)
        copied = 0
        for frame in frames[:MAX_SEQUENCE_FRAMES]:
            shutil.copy2(frame, folder / safe_name(frame.name, f"frame{copied}"))
            copied += 1
        note = f"{len(frames)} frames"
        if len(frames) > copied:
            note += f"; copied the first {copied}"
        return folder, note
    dest = dest_dir / f"{index:03d}-{safe_name(src.name, 'file')}"
    shutil.copy2(src, dest)
    return dest, ""


def _write_note(dest_dir: Path, index: int, text: str) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{index:03d}-note.txt"
    dest.write_text(text, encoding="utf-8")
    return dest


def build_job(root: Path, *, brief: str, style: str, references: list[tuple[str, str]], settings: dict,
              blender_path: str = "", secrets: list[str] | None = None, job_id: str | None = None) -> dict:
    """Create ``root`` as a job folder. Returns the manifest. Secrets are stripped from every text file."""
    secrets = list(secrets or [])
    settings = normalize_settings(settings)
    job_id = job_id or uuid.uuid4().hex[:8]
    name = settings["name"]
    root = Path(root)
    if root.exists():
        shutil.rmtree(root)
    (root / "references").mkdir(parents=True)
    (root / "output").mkdir()
    (root / "previews").mkdir()
    (root / "scripts").mkdir()
    (root / "work").mkdir()
    (root / "steps").mkdir()

    staged = []
    for index, (source, raw) in enumerate(references, start=1):
        cleaned_raw = redact.redact(raw, secrets)
        info = classify(raw)
        entry = {
            "id": f"ref-{index:03d}",
            "source": source,
            "type": info["type"],
            "extension": info.get("extension") or "",
            "notes": info.get("notes") or "",
            "missing": bool(info.get("missing")),
            "original": cleaned_raw,
        }
        path = Path(raw).expanduser()
        if info["type"] == "url":
            entry["path"] = cleaned_raw
        elif path.exists():
            dest, extra = _stage_file(path, root / "references", index)
            entry["path"] = _rel(dest, root)
            if extra:
                entry["notes"] = (entry["notes"] + "; " + extra).strip("; ")
        elif looks_like_path(raw):
            entry["path"] = ""
            entry["missing"] = True
        else:
            dest = _write_note(root / "references", index, cleaned_raw + "\n")
            entry["path"] = _rel(dest, root)
            entry["type"] = "text"
            entry["missing"] = False
            entry["notes"] = "inline text saved as a file"
        staged.append(entry)

    outputs = {
        "mesh_glb": f"output/{name}.glb",
        "mesh_fbx": f"output/{name}.fbx",
        "blend": f"output/{name}.blend",
        "previews": "previews",
        "result": "result.json",
        "done": "DONE",
        "cancel": "CANCEL",
    }
    manifest = {
        "contract": CONTRACT,
        "job_id": job_id,
        "brief": redact.redact(brief or "", secrets),
        "style_notes": redact.redact(style or "", secrets),
        "poly_budget": settings["poly_budget"],
        "units": settings["units"],
        "target_size": settings["target_size"],
        "pivot": settings["pivot"],
        "name": name,
        "export_format": settings["export_format"],
        "max_iterations": settings["max_iterations"],
        "blender": {
            "path": blender_path,
            "mode": settings["blender_mode"],
            "mcp_host": settings["mcp_host"],
            "mcp_port": settings["mcp_port"],
        },
        "outputs": outputs,
        "references": staged,
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (root / "brief.md").write_text(_brief_markdown(manifest), encoding="utf-8")
    (root / "log.txt").write_text("", encoding="utf-8")
    return manifest


def _brief_markdown(manifest: dict) -> str:
    lines = [
        f"# LLM Modeler job {manifest['job_id']}",
        "",
        "Model a clean, editable, game-ready mesh in Blender and export it for Unreal.",
        "This folder is the whole job. Do not read environment variables. Do not write API keys,",
        "tokens, or passwords into this folder, into result.json, or into the blend file.",
        "",
        "## Brief",
        "",
        manifest["brief"] or "(no text brief; model from the references)",
        "",
        "## Style",
        "",
        manifest["style_notes"] or "(none)",
        "",
        "## Targets",
        "",
        f"- Name: {manifest['name']}",
        f"- Poly budget: {manifest['poly_budget'] if manifest['poly_budget'] else 'none'}",
        f"- Units: {manifest['units']}",
        f"- Target height: {manifest['target_size'] if manifest['target_size'] else 'as modeled'}",
        f"- Pivot: {manifest['pivot']}",
        f"- Export format: {manifest['export_format']}",
        f"- Suggested iterations: {manifest['max_iterations']}",
        f"- Blender: {manifest['blender']['path'] or '(detect)'} ({manifest['blender']['mode']})",
        f"- Blender MCP: {manifest['blender']['mcp_host']}:{manifest['blender']['mcp_port']}",
        "",
        "## References",
        "",
    ]
    if not manifest["references"]:
        lines.append("(none)")
    for item in manifest["references"]:
        where = item.get("path") or item.get("original") or ""
        missing = " missing" if item.get("missing") else ""
        lines.append(
            f"- {item['id']} type={item['type']}{missing} source={item['source']} "
            f"path={where} notes={item.get('notes') or ''}"
        )
    glb = manifest["outputs"]["mesh_glb"]
    fbx = manifest["outputs"]["mesh_fbx"]
    blend = manifest["outputs"]["blend"]
    lines += [
        "",
        "## What to produce",
        "",
        "1. Read every reference. An unknown type is still an attachment: use the file and the type note.",
        "   Do not stop because a type is unfamiliar.",
        "2. Model in Blender. Headless is the usual path. MCP mode talks to the Blender MCP addon",
        f"   on {manifest['blender']['mcp_host']}:{manifest['blender']['mcp_port']} (ahujasid blender-mcp:",
        "   JSON commands `ping`, `execute_code`, `get_viewport_screenshot` on that socket).",
        "3. Write these files, relative to this folder:",
        f"   - GLB: {glb}",
        f"   - FBX: {fbx} when the export format is fbx or both",
        f"   - Blend: {blend}",
        "   - Previews: previews/*.png (front, side, and three-quarter are enough)",
        "4. Write result.json in this folder:",
        '   {"ok": true, "mesh": "%s", "fbx": "%s", "blend": "%s", "previews": [], "log": "what you did"}' % (glb, fbx, blend),
        '   On failure: {"ok": false, "error": "why"} with no secrets in the text.',
        "5. After result.json is in place, write an empty file named DONE.",
        "6. If a file named CANCEL appears, stop. Do not start another model call.",
        "",
        "The canvas imports the GLB. Keep the FBX and the blend beside it.",
        "",
    ]
    return "\n".join(lines)


def folder_text(root: Path) -> str:
    """Every text file in a job folder, for secret scans. Binary files are decoded lossily so a key hidden in one still matches."""
    chunks = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        data = path.read_bytes()
        chunks.append(data.decode("utf-8", "replace"))
    return "\n".join(chunks)


def resolve_output(job_dir: Path, manifest: dict) -> dict:
    """Locate the mesh an external agent produced. Prefers result.json, then the manifest paths."""
    job_dir = Path(job_dir)
    result_path = job_dir / "result.json"
    data = {}
    if result_path.is_file():
        try:
            loaded = json.loads(result_path.read_text(encoding="utf-8"))
        except ValueError as error:
            raise RuntimeError("result.json is not valid JSON") from error
        if not isinstance(loaded, dict):
            raise RuntimeError("result.json must be an object")
        data = loaded
        if data.get("ok") is False:
            message = data.get("error") or "the external agent reported a failure"
            raise RuntimeError(str(message))

    def pick(*keys: str, fallback: str) -> Path | None:
        for key in keys:
            raw = data.get(key)
            if isinstance(raw, str) and raw.strip():
                path = Path(raw)
                if not path.is_absolute():
                    path = job_dir / path
                return path
        fallback_path = job_dir / fallback
        return fallback_path if fallback_path.is_file() else None

    outputs = manifest["outputs"]
    glb = pick("mesh", "glb", "glb_path", fallback=outputs["mesh_glb"])
    fbx = pick("fbx", "fbx_path", fallback=outputs["mesh_fbx"])
    blend = pick("blend", "blend_path", fallback=outputs["blend"])
    previews = []
    listed = data.get("previews")
    if isinstance(listed, list):
        for item in listed:
            if isinstance(item, str):
                path = Path(item)
                if not path.is_absolute():
                    path = job_dir / path
                if path.is_file():
                    previews.append(path)
    if not previews:
        preview_dir = job_dir / outputs["previews"]
        if preview_dir.is_dir():
            previews = sorted(path for path in preview_dir.iterdir() if path.suffix.lower() == ".png")
    log = data.get("log") if isinstance(data.get("log"), str) else ""
    return {"glb": glb, "fbx": fbx, "blend": blend, "previews": previews, "log": log}
