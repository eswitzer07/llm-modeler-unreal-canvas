"""Level Instance export through the Unreal Editor's MCP server. No editor, no network."""
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import llm_modeler_unreal as unreal  # noqa: E402
import llm_modeler_worker as worker  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_worker import FakeJob, minimal_glb  # noqa: E402


class FakeResponse(io.BytesIO):
    def __init__(self, body: str, headers=None):
        super().__init__(body.encode("utf-8"))
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeEditor:
    """Answers initialize, tools/list and tools/call like the editor's MCP server."""

    def __init__(self, tools, value, sse=False):
        self.tools = tools
        self.value = value
        self.sse = sse
        self.calls = []

    def __call__(self, request, timeout=None):
        body = json.loads(request.data.decode("utf-8"))
        self.calls.append(body)
        method = body["method"]
        if "id" not in body:
            return FakeResponse("")
        if method == "initialize":
            result = {"protocolVersion": unreal.PROTOCOL}
        elif method == "tools/list":
            result = {"tools": [{"name": name} for name in self.tools]}
        elif body["params"]["name"] == "list_toolsets":
            result = {"content": [{"type": "text", "text": "- editor_toolset.toolsets.python_scripting.PythonScriptingTools: run Python"}]}
        else:
            result = {"structuredContent": {"returnValue": json.dumps(self.value)}}
        text = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result})
        if self.sse:
            text = "event: message\ndata: " + text + "\n\n"
        return FakeResponse(text, {"Mcp-Session-Id": "abc"})


INFO = {"path": "C:/tmp/x.glb", "labels": ["LI_Shack"], "actors": 3, "size_cm": [400.0, 300.0, 250.0], "errors": []}


class UnrealTests(unittest.TestCase):
    def test_call_tool_route_and_session(self):
        fake = FakeEditor(["list_toolsets", "describe_toolsets", "call_tool"], INFO)
        info = unreal.export_level_instance("LI_Shack", "C:/tmp/x.glb", client=unreal.EditorMCP(opener=fake))
        self.assertEqual(info["size_cm"], [400.0, 300.0, 250.0])
        call = fake.calls[-1]["params"]
        self.assertEqual(call["name"], "call_tool")
        self.assertEqual(call["arguments"]["toolset_name"],
                         "editor_toolset.toolsets.python_scripting.PythonScriptingTools")
        self.assertEqual(call["arguments"]["tool_name"], "execute_python")
        self.assertIn("TARGET = 'LI_Shack'", call["arguments"]["arguments"]["script"]["content"])

    def test_direct_tool_route_over_sse(self):
        name = "editor_toolset.toolsets.python_scripting.PythonScriptingTools.execute_python"
        fake = FakeEditor([name], INFO, sse=True)
        info = unreal.export_level_instance("selected", "C:/tmp/x.glb", client=unreal.EditorMCP(opener=fake))
        self.assertEqual(info["actors"], 3)
        self.assertEqual(fake.calls[-1]["params"]["name"], name)

    def test_script_compiles_and_quotes_paths(self):
        source = unreal.export_script("it's", r"C:\out dir\a.glb")
        self.assertIn("TARGET = \"it's\"", source)
        compile("async def _wrap():\n" + "\n".join("    " + line for line in source.splitlines()), "x", "exec")

    def test_unreachable_editor_says_what_to_do(self):
        def refuse(request, timeout=None):
            raise unreal.urllib.error.URLError("refused")
        with self.assertRaises(unreal.EditorError) as caught:
            unreal.export_level_instance("x", "y.glb", client=unreal.EditorMCP(opener=refuse))
        self.assertIn("Model Context Protocol", str(caught.exception))

    def test_tool_error_is_raised(self):
        with self.assertRaises(unreal.EditorError):
            unreal._tool_value({"isError": True, "content": [{"type": "text", "text": "No Level Instance named 'x'"}]})


class NoteTests(unittest.TestCase):
    def test_note_names_dropped_planes_and_space(self):
        info = {"parts": [{"label": "LI_Rig", "actors": 9, "space": "local space of the Level Instance",
                           "size_cm": [3595.2, 14147.6, 4670.0], "dropped": ["Ocean"], "nested_skipped": []}]}
        note = unreal.blockout_note(info)
        self.assertIn("3595.2 x 14147.6 x 4670 cm", note)
        self.assertIn("Ocean", note)
        self.assertIn("local space", note)


class WorkerLevelInstanceTests(unittest.TestCase):
    def test_level_instance_becomes_a_mesh_reference_and_brief_note(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        seen = {}

        def exporter(target, out_path, url=None):
            seen["target"], seen["url"] = target, url
            Path(out_path).parent.mkdir(parents=True, exist_ok=True)
            Path(out_path).write_bytes(minimal_glb())
            return {**INFO, "path": out_path}

        def completer(turn, images):
            seen["turn"] = turn
            return json.dumps({"done": True, "notes": "shack", "script": "import bpy\n"})

        def runner(phase, step, job_dir):
            if phase == "model":
                return {"ok": True, "polycount": 6, "previews": [], "error": "", "stdout": ""}
            glb = job_dir / "output" / "Shack.glb"
            glb.parent.mkdir(parents=True, exist_ok=True)
            glb.write_bytes(minimal_glb())
            return {"ok": True, "glb": "output/Shack.glb", "fbx": "", "blend": "", "polycount": 6, "previews": []}

        job = FakeJob({"out_dir": str(root / "out"), "prompt": "", "provider": "anthropic", "name": "Shack",
                       "level_instance": "LI_Shack", "editor_mcp_url": "http://127.0.0.1:9999/mcp",
                       "max_iterations": 1})
        result = worker.Jobs(job, completer=completer, runner=runner, secret_values=[],
                             level_exporter=exporter).model()
        self.assertTrue(result["glb_path"].endswith("Shack.glb"))
        self.assertEqual(seen["target"], "LI_Shack")
        self.assertEqual(seen["url"], "http://127.0.0.1:9999/mcp")
        self.assertIn("400 x 300 x 250 cm", seen["turn"])
        self.assertIn("type=mesh", seen["turn"])
        self.assertNotIn("source=level_instance path=LI_Shack", seen["turn"])


if __name__ == "__main__":
    unittest.main()
