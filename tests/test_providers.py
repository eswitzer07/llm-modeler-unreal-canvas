"""Provider command construction. Commands are argv lists, never a shell."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import llm_modeler_providers as providers  # noqa: E402

SECRET = "sk-ant-api03-" + ("c" * 24)


class ProviderCommandTests(unittest.TestCase):
    def test_claude_keeps_the_prompt_off_argv(self):
        command = providers.command_for(
            "claude-cli", model="claude-sonnet-4-5", turn=f"model a crate {SECRET}", secrets=[SECRET],
        )
        argv = command["argv"]
        self.assertEqual(argv[:4], ["claude", "-p", "--output-format", "text"])
        self.assertEqual(argv[-2:], ["--model", "claude-sonnet-4-5"])
        # A plain completion: no tools, no MCP servers, no user settings, no saved session.
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "")
        self.assertIn("--strict-mcp-config", argv)
        self.assertIn("--no-session-persistence", argv)
        self.assertEqual(argv[argv.index("--system-prompt") + 1], providers.CLAUDE_SYSTEM_PROMPT)
        self.assertNotIn(SECRET, command["stdin"])
        self.assertNotIn(SECRET, " ".join(command["argv"]))
        self.assertIn("[redacted]", command["stdin"])

    def test_codex_and_hermes_flags(self):
        long_turn = "x" * 5000
        codex = providers.command_for(
            "codex-cli", model="gpt-5.1-codex", prompt_file="/jobs/turn.md", turn=long_turn,
        )
        self.assertEqual(codex["argv"][:4], ["codex", "exec", "--skip-git-repo-check", "--color"])
        self.assertIn("--model", codex["argv"])
        self.assertTrue(codex["argv"][-1].startswith("Read /jobs/turn.md"))
        self.assertEqual(codex["stdin"], "")
        hermes = providers.command_for(
            "hermes", model="nous", prompt_file="/jobs/turn.md", turn="short prompt",
            hermes_provider="openai", hermes_skills="blender",
        )
        self.assertEqual(hermes["argv"][:3], ["hermes", "-z", "short prompt"])
        self.assertEqual(hermes["argv"][3:5], ["-m", "nous"])
        self.assertEqual(hermes["argv"][5:7], ["--provider", "openai"])
        self.assertEqual(hermes["argv"][7:9], ["--skills", "blender"])

    def test_hermes_long_prompt_points_at_the_file(self):
        command = providers.command_for(
            "hermes", model="nous", prompt_file="/jobs/turn.md", turn="y" * 5000,
        )
        self.assertIn("Read /jobs/turn.md", command["argv"][2])
        self.assertNotIn("y" * 100, command["argv"][2])

    def test_api_and_external_have_no_command(self):
        self.assertIsNone(providers.command_for("anthropic", model="claude-sonnet-4-5", turn="hi"))
        self.assertIsNone(providers.command_for("openai", model="gpt-4.1", turn="hi"))
        self.assertIsNone(providers.command_for("external", turn="hi"))

    def test_custom_command_placeholders_and_windows_paths(self):
        argv = providers.custom_argv(
            'modeler --job "{job_dir}" --mesh "{output_mesh}" --blender "{blender}"',
            {
                "job_dir": r"C:\jobs\crate",
                "output_mesh": r"C:\jobs\crate\output\Crate.glb",
                "blender": r"A:\blender-5.2.3-windows-x64\blender-5.2.3-windows-x64\blender.exe",
            },
        )
        self.assertEqual(argv[0], "modeler")
        self.assertEqual(argv[2], r"C:\jobs\crate")
        self.assertTrue(argv[6].endswith("blender.exe"))
        self.assertNotIn("{job_dir}", " ".join(argv))

    def test_custom_command_is_not_a_shell(self):
        with self.assertRaises(providers.ProviderError):
            providers.custom_argv('agent --job "{job_dir}" && rm -rf /', {"job_dir": "/tmp/job"})
        with self.assertRaises(providers.ProviderError):
            providers.custom_argv("", {})

    def test_custom_command_redacts_secret_values(self):
        command = providers.command_for(
            "custom",
            custom_template='agent --job "{job_dir}"',
            placeholders={"job_dir": f"/tmp/{SECRET}"},
            secrets=[SECRET],
        )
        self.assertNotIn(SECRET, " ".join(command["argv"]))

    def test_api_request_keeps_the_key_out_of_the_body(self):
        png = b"\x89PNG\r\n\x1a\nfake"
        images = [{"media_type": "image/png", "b64": "aW1hZ2U="}]
        request = providers.http_request(
            "anthropic", model="claude-sonnet-4-5", prompt="a crate", images=images, api_key=SECRET,
        )
        body = json.dumps(request["body"])
        self.assertNotIn(SECRET, body)
        self.assertNotIn(SECRET, request["url"])
        self.assertEqual(request["headers"]["x-api-key"], SECRET)
        self.assertNotIn(SECRET, providers.public_request(request, [SECRET]))
        openai = providers.http_request(
            "openai", model="gpt-4.1", prompt="a crate", images=images, api_key=SECRET,
        )
        self.assertNotIn(SECRET, json.dumps(openai["body"]))
        self.assertTrue(openai["headers"]["Authorization"].startswith("Bearer "))
        self.assertNotIn(SECRET, providers.public_request(openai, [SECRET]))
        self.assertTrue(png.startswith(b"\x89PNG"))

    def test_parse_model_json(self):
        parsed = providers.parse_model_json('```json\n{"done": true, "notes": "ok", "script": ""}\n```')
        self.assertTrue(parsed["done"])
        script = providers.parse_model_json("import bpy\nbpy.ops.mesh.primitive_cube_add()")
        self.assertIn("import bpy", script["script"])
        self.assertFalse(script["done"])


if __name__ == "__main__":
    unittest.main()
