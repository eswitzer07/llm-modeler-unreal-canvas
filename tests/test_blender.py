"""Blender discovery, the headless command, and the MCP socket client."""
import json
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import llm_modeler_blender as blender  # noqa: E402


class BlenderTests(unittest.TestCase):
    def test_candidates_include_the_known_windows_install(self):
        found = blender.candidates()
        self.assertIn(blender.USER_INSTALL, found)

    def test_detect_uses_an_explicit_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "blender.exe"
            path.write_bytes(b"#!/bin/sh\n")
            self.assertEqual(Path(blender.detect(str(path))), path)
            self.assertEqual(blender.candidates(str(path))[0], str(path))

    def test_headless_argv(self):
        argv = blender.headless_argv(
            r"A:\blender\blender.exe", r"C:\jobs\crate", 2, "model", driver=r"C:\ext\blender_driver.py",
        )
        self.assertEqual(argv, [
            r"A:\blender\blender.exe", "--background", "--factory-startup", "--python",
            r"C:\ext\blender_driver.py", "--", "--job", r"C:\jobs\crate", "--step", "2", "--phase", "model",
        ])

    def test_script_rejection(self):
        blender.validate_script("import bpy\nbpy.ops.mesh.primitive_cube_add()\n")
        with self.assertRaises(blender.ScriptRejected):
            blender.validate_script("import os\nprint(os.environ['ANTHROPIC_API_KEY'])\n")
        with self.assertRaises(blender.ScriptRejected):
            blender.validate_script("import subprocess\nsubprocess.run(['curl'])\n")

    def test_scrubbed_env_drops_api_keys(self):
        env = blender.scrubbed_env({"ANTHROPIC_API_KEY": "secret-value", "PATH": "/usr/bin"})
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertEqual(env["PATH"], "/usr/bin")

    def test_mcp_execute_and_error(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        seen = {}

        def serve():
            conn, _addr = server.accept()
            with conn:
                data = b""
                while True:
                    block = conn.recv(4096)
                    if not block:
                        break
                    data += block
                    try:
                        seen["command"] = json.loads(data.decode())
                        break
                    except json.JSONDecodeError:
                        continue
                reply = {"status": "success", "result": {"executed": True, "result": "cube"}}
                conn.sendall(json.dumps(reply).encode())

        thread = threading.Thread(target=serve)
        thread.start()
        try:
            client = blender.BlenderMCP("127.0.0.1", port, timeout=5)
            self.assertEqual(client.execute("import bpy"), "cube")
        finally:
            thread.join(timeout=5)
            server.close()
        self.assertEqual(seen["command"]["type"], "execute_code")
        self.assertEqual(seen["command"]["params"]["code"], "import bpy")

        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]

        def serve_error():
            conn, _addr = server.accept()
            with conn:
                data = b""
                while True:
                    block = conn.recv(4096)
                    if not block:
                        break
                    data += block
                    try:
                        json.loads(data.decode())
                        break
                    except json.JSONDecodeError:
                        continue
                conn.sendall(json.dumps({"status": "error", "message": "bad script"}).encode())

        thread = threading.Thread(target=serve_error)
        thread.start()
        try:
            client = blender.BlenderMCP("127.0.0.1", port, timeout=5)
            with self.assertRaises(blender.BlenderError):
                client.command("ping")
        finally:
            thread.join(timeout=5)
            server.close()


if __name__ == "__main__":
    unittest.main()
