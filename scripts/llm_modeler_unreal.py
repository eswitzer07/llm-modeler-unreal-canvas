"""Pull a blockout out of the running Unreal Editor for LLM Modeler.

The worker talks to the editor's own MCP server (the Model Context Protocol plugin,
``http://127.0.0.1:8000/mcp`` by default) and runs one Python script in the editor
through ``PythonScriptingTools.execute_python``. That script finds a Level Instance
(or the editor's current selection), exports the static meshes inside it to one GLB
with Unreal's glTF exporter, and reports its size. Nothing in the level changes.

Stdlib only, like the rest of the worker.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

DEFAULT_URL = "http://127.0.0.1:8000/mcp"
PROTOCOL = "2025-06-18"
PYTHON_TOOL = "execute_python"
PYTHON_TOOLSET_SUFFIX = "PythonScriptingTools"


class EditorError(RuntimeError):
    """The editor could not be reached, or the export failed. The text is for the card."""


# Runs inside the Unreal Editor. {target} and {out} are filled with repr() strings.
EXPORT_SCRIPT = r'''
# LLM Modeler: export a Level Instance blockout to GLB (read-only for the level)
import os
import statistics
TARGET = {target}
OUT = {out}
editor = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
world = editor.get_editor_world()
if world is None:
    raise RuntimeError("No level is open in the Unreal Editor.")
if editor.get_game_world():
    raise RuntimeError("Stop Play In Editor first, then run LLM Modeler again.")
instances = list(unreal.GameplayStatics.get_all_actors_of_class(world, unreal.LevelInstance))
key = TARGET.strip().lower()
if key in ("", "selected", "selection"):
    selected = list(unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_selected_level_actors())
    picks = [a for a in selected if isinstance(a, unreal.LevelInstance)] or selected
    if not picks:
        raise RuntimeError("Nothing is selected in the level. Select a Level Instance, or name one on the card.")
else:
    picks = [a for a in instances if a.get_actor_label().lower() == key or a.get_name().lower() == key]
    if not picks:
        picks = [a for a in instances if key in a.get_world_asset().get_path_name().lower()][:1]
    if not picks:
        names = ", ".join(sorted(a.get_actor_label() for a in instances)[:20]) or "none in this level"
        raise RuntimeError("No Level Instance named '%s'. Level Instances here: %s" % (TARGET, names))

def meshy(actors):
    return [a for a in actors if a is not None and a.get_components_by_class(unreal.StaticMeshComponent)]

def bounds(actor):
    origin, extent = actor.get_actor_bounds(False)
    return origin, extent

def drop_ground_planes(actors):
    # An ocean, terrain or ground plane: flat and far wider than everything else. It would swamp the blockout.
    if len(actors) < 2:
        return actors, []
    foot = [max(bounds(a)[1].x, bounds(a)[1].y) for a in actors]
    med = statistics.median(foot)
    keep, dropped = [], []
    for actor, f in zip(actors, foot):
        if med > 0 and f > 20 * med and bounds(actor)[1].z * 2 < 0.02 * f:
            dropped.append(actor.get_actor_label())
        else:
            keep.append(actor)
    return keep, dropped

opts = unreal.GLTFExportOptions()
for name, value in (
    ("bake_material_inputs", unreal.GLTFMaterialBakeMode.DISABLED),
    ("texture_image_format", unreal.GLTFTextureImageFormat.NONE),
    ("export_lights", False), ("export_cameras", False), ("export_proxy_materials", False),
    ("export_level_sequences", False), ("export_animation_sequences", False),
):
    try:
        opts.set_editor_property(name, value)
    except Exception:
        pass
os.makedirs(os.path.dirname(OUT), exist_ok=True)
stem, ext = os.path.splitext(OUT)

# A Level Instance's actors live in a sub-level that Unreal's glTF exporter skips when it is given the
# open level, so each Level Instance exports from its own World asset, in the instance's local space.
# Plain actors (a selection with no Level Instance) export from the open level, in world space.
jobs = []
plain = [a for a in picks if not isinstance(a, unreal.LevelInstance)]
for actor in picks:
    if isinstance(actor, unreal.LevelInstance):
        source = actor.get_world_asset()
        if source is None:
            raise RuntimeError("Level Instance '%s' has no World asset." % actor.get_actor_label())
        inner = list(unreal.GameplayStatics.get_all_actors_of_class(source, unreal.Actor))
        nested = [a.get_actor_label() for a in inner if isinstance(a, unreal.LevelInstance)]
        jobs.append((actor.get_actor_label(), source, meshy(inner), "local space of the Level Instance", nested))
if plain:
    jobs.append(("selection", world, meshy(plain), "world space", []))

results = []
for index, (label, source, actors, space, nested) in enumerate(jobs):
    actors, dropped = drop_ground_planes(actors)
    if not actors:
        raise RuntimeError("'%s' holds no static meshes to export." % label)
    path = OUT if index == 0 else "%s_%d%s" % (stem, index + 1, ext)
    messages = unreal.GLTFExporter.export_to_gltf(source, path, opts, set(actors))
    errors = [str(e) for e in (messages.errors if messages else [])]
    if not os.path.isfile(path) or os.path.getsize(path) < 1024:
        raise RuntimeError("Unreal's glTF exporter wrote no geometry for '%s'. %s" % (label, "; ".join(errors)))
    low = [float("inf")] * 3
    high = [float("-inf")] * 3
    for actor in actors:
        origin, extent = bounds(actor)
        for i, axis in enumerate("xyz"):
            low[i] = min(low[i], getattr(origin, axis) - getattr(extent, axis))
            high[i] = max(high[i], getattr(origin, axis) + getattr(extent, axis))
    results.append({{
        "path": path, "label": label, "actors": len(actors), "space": space,
        "size_cm": [round(high[i] - low[i], 1) for i in range(3)],
        "dropped": dropped, "nested_skipped": nested, "errors": errors,
    }})
first = results[0]
{{
    "path": first["path"],
    "paths": [r["path"] for r in results],
    "labels": [r["label"] for r in results],
    "actors": sum(r["actors"] for r in results),
    "size_cm": first["size_cm"],
    "parts": results,
    "errors": [e for r in results for e in r["errors"]],
}}
'''


def export_script(target: str, out_path: str) -> str:
    return EXPORT_SCRIPT.format(target=repr(target or ""), out=repr(out_path))


class EditorMCP:
    """A minimal MCP client for the Unreal Editor's HTTP server."""

    def __init__(self, url: str = DEFAULT_URL, timeout: float = 300.0, opener=None):
        self.url = url or DEFAULT_URL
        self.timeout = timeout
        self.opener = opener or urllib.request.urlopen
        self.session = ""
        self._id = 0

    def _post(self, method: str, params: dict | None = None, notify: bool = False):
        body = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notify:
            self._id += 1
            body["id"] = self._id
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        request = urllib.request.Request(self.url, data=json.dumps(body).encode("utf-8"), headers=headers,
                                         method="POST")
        try:
            with self.opener(request, timeout=self.timeout) as response:
                session = response.headers.get("Mcp-Session-Id") if response.headers else None
                if session:
                    self.session = session
                raw = response.read().decode("utf-8", "replace")
        except urllib.error.URLError as error:
            raise EditorError(
                f"The Unreal Editor's MCP server did not answer at {self.url} ({error}). Open the project in the "
                "Unreal Editor with the Model Context Protocol plugin enabled, or set Editor MCP URL on the card."
            ) from None
        if notify:
            return None
        message = _parse_body(raw)
        if "error" in message:
            raise EditorError(f"Unreal Editor MCP error: {message['error'].get('message', message['error'])}")
        return message.get("result") or {}

    def connect(self) -> None:
        self._post("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                  "clientInfo": {"name": "llm-modeler", "version": "0.2.0"}})
        self._post("notifications/initialized", notify=True)

    def run_python(self, source: str):
        """Run editor Python and return the script's last expression (parsed JSON when it is JSON)."""
        tools = [tool.get("name", "") for tool in (self._post("tools/list", {}).get("tools") or [])]
        script = {"script": {"content": source, "language": "Python"}}
        direct = next((name for name in tools if name.endswith(f"{PYTHON_TOOLSET_SUFFIX}.{PYTHON_TOOL}")), "")
        if direct:
            result = self._post("tools/call", {"name": direct, "arguments": script})
        elif "call_tool" in tools:
            toolset = self._python_toolset(tools)
            result = self._post("tools/call", {"name": "call_tool", "arguments": {
                "toolset_name": toolset, "tool_name": PYTHON_TOOL, "arguments": script}})
        else:
            raise EditorError("The Unreal Editor offers no Python tool. Enable the Editor Toolset and "
                              "Python Editor Script Plugin plugins.")
        return _tool_value(result)

    def _python_toolset(self, tools: list[str]) -> str:
        if "list_toolsets" in tools:
            listed = _tool_value(self._post("tools/call", {"name": "list_toolsets", "arguments": {}}))
            text = listed if isinstance(listed, str) else json.dumps(listed)
            for token in text.replace("\n", " ").replace("-", " ").replace(":", " ").split():
                token = token.strip("`'\",")
                if token.endswith(PYTHON_TOOLSET_SUFFIX):
                    return token
        return f"editor_toolset.toolsets.python_scripting.{PYTHON_TOOLSET_SUFFIX}"


def _parse_body(raw: str) -> dict:
    raw = raw.strip()
    if raw.startswith("{"):
        return json.loads(raw)
    last = {}
    for line in raw.splitlines():
        if line.startswith("data:"):
            chunk = line[5:].strip()
            if chunk.startswith("{"):
                last = json.loads(chunk)
    if not last:
        raise EditorError("The Unreal Editor MCP server sent a reply LLM Modeler could not read.")
    return last


def _tool_value(result: dict):
    if result.get("isError"):
        text = " ".join(part.get("text", "") for part in result.get("content") or [] if isinstance(part, dict))
        raise EditorError(f"The editor script failed: {text.strip() or 'no message'}")
    value = None
    structured = result.get("structuredContent")
    if isinstance(structured, dict) and "returnValue" in structured:
        value = structured["returnValue"]
    else:
        texts = [part.get("text", "") for part in result.get("content") or [] if isinstance(part, dict)]
        value = "".join(texts)
        try:
            parsed = json.loads(value)
            value = parsed.get("returnValue", parsed) if isinstance(parsed, dict) else parsed
        except ValueError:
            pass
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def export_level_instance(target: str, out_path: str, url: str = DEFAULT_URL, client: EditorMCP | None = None) -> dict:
    """Export the named Level Instance (or the selection, for "selected") to ``out_path``.

    Returns ``{"path", "labels", "actors", "size_cm", "errors"}``.
    """
    client = client or EditorMCP(url)
    client.connect()
    value = client.run_python(export_script(target, out_path))
    if not isinstance(value, dict) or not value.get("path"):
        raise EditorError(f"The editor export returned no file: {value!r}"[:400])
    return value


def blockout_note(info: dict) -> str:
    lines = []
    for part in info.get("parts") or [info]:
        size = part.get("size_cm") or []
        dims = " x ".join(f"{v:g}" for v in size) if len(size) == 3 else "unknown"
        line = (f"Blockout '{part.get('label') or ', '.join(info.get('labels') or []) or 'selection'}' exported from "
                f"the Unreal level ({part.get('actors', '?')} mesh actors, {part.get('space', 'world space')}). "
                f"Overall size X x Y x Z = {dims} cm in Unreal (Z is up).")
        if part.get("dropped"):
            line += f" Left out as ground or ocean planes: {', '.join(part['dropped'])}."
        if part.get("nested_skipped"):
            line += f" Nested Level Instances not included: {', '.join(part['nested_skipped'])}."
        lines.append(line)
    lines.append("The GLB is in meters with glTF's Y-up axes. Treat it as a rough blockout: "
                 "match footprint, height and proportions loosely.")
    return " ".join(lines)
