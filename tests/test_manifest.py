"""The files Unreal Canvas reads line up with each other."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class ManifestTests(unittest.TestCase):
    def test_contributions_exist_and_agree(self):
        manifest = load(ROOT / "manifest.json")
        self.assertEqual(manifest["apiVersion"], 1)
        self.assertEqual(manifest["version"], "0.2.3")
        self.assertEqual(manifest["name"], "LLM Modeler")
        worker = load(ROOT / "worker-specs" / "llm-modeler-worker.json")
        self.assertEqual(worker["id"], manifest["contributes"]["workers"][0])
        self.assertEqual(worker["tag"], "LLMMODELER")
        self.assertTrue((ROOT / worker["scriptSubdir"] / worker["script"]).is_file())
        services = {}
        for path in (ROOT / "schemas" / "services").glob("*.json"):
            document = load(path)
            services[document["id"]] = document
            self.assertEqual(path.stem, document["id"])
        self.assertEqual(set(services), set(manifest["contributes"]["schemas"]))
        for service_id, job in worker["jobs"].items():
            self.assertIn(service_id, services)
            self.assertEqual(services[service_id]["transport"]["worker"], service_id)
            self.assertTrue(job.isidentifier())
        mesh = services["llm-modeler-mesh"]
        self.assertEqual(mesh["transport"]["outputs"]["mesh"], "glb_path")
        self.assertEqual(mesh["category"], "mesh-generator")
        self.assertIn("img2mesh", mesh["capabilities"])
        providers = [item["value"] for item in next(item for item in mesh["params"] if item["key"] == "provider")["options"]]
        self.assertEqual(providers, [
            "claude-cli", "anthropic", "codex-cli", "openai", "hermes", "external", "custom",
        ])
        card = (ROOT / "dist" / "index.js").read_text(encoding="utf-8")
        for kind in manifest["contributes"]["nodeKinds"]:
            self.assertIn(kind, card)
        self.assertIn('outputFilePaths', card)
        self.assertIn('"output.glb"', card)
        for provider in providers:
            self.assertIn(provider, card)
        provider = load(ROOT / "schemas" / "providers" / "llm-modeler.json")
        model = load(ROOT / "schemas" / "models" / "llm-modeler-mesh-model.json")
        self.assertEqual(mesh["provider"], provider["id"])
        self.assertEqual(mesh["modelId"], model["id"])
        self.assertFalse((ROOT / ".github").exists())

    def test_version_matches_the_changelog(self):
        import sys
        sys.path.insert(0, str(ROOT))
        from publishing.check_version import main
        self.assertEqual(main(), 0)

    def test_card_module_parses(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        subprocess.run([node, "--check", str(ROOT / "dist" / "index.js")], check=True)

    def test_python_sources_compile(self):
        import py_compile
        for path in (ROOT / "scripts").glob("*.py"):
            py_compile.compile(str(path), doraise=True)


if __name__ == "__main__":
    unittest.main()
