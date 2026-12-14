"""Job folder building."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import llm_modeler_job as joblib  # noqa: E402

SECRET = "sk-ant-api03-" + ("b" * 24)


class JobFolderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.image = self.root / "shot.png"
        self.image.write_bytes(b"\x89PNG\r\n\x1a\nfake-png")
        (self.root / "notes.bin").write_bytes(b"\x00\x01unknown-bytes")

    def test_folder_lists_every_reference_and_strips_secrets(self):
        dest = self.root / "job"
        manifest = joblib.build_job(
            dest,
            brief=f"A crate {SECRET} with a lid",
            style="hard surface",
            references=[
                ("image", str(self.image)),
                ("files", "https://example.com/sheet"),
                ("files", "wooden, with iron corners"),
                ("mesh_1", str(self.root / "missing.fbx")),
                ("files", str(self.root / "notes.bin")),
            ],
            settings={
                "name": "Crate", "provider": "external", "poly_budget": 0, "units": "centimeters",
                "target_size": 180, "pivot": "base", "export_format": "both", "max_iterations": 4,
            },
            blender_path=r"A:\blender-5.2.3-windows-x64\blender-5.2.3-windows-x64\blender.exe",
            secrets=[SECRET],
            job_id="abc123",
        )
        self.assertEqual(manifest["contract"], "llm-modeler-job/1")
        self.assertIsNone(manifest["poly_budget"])
        self.assertEqual(manifest["target_size"], 180)
        self.assertEqual(manifest["outputs"]["mesh_glb"], "output/Crate.glb")
        self.assertTrue((dest / "brief.md").is_file())
        self.assertTrue((dest / "output").is_dir())
        copied = list((dest / "references").iterdir())
        self.assertTrue(any(path.suffix == ".png" for path in copied))
        self.assertTrue(any(path.name.endswith("note.txt") for path in copied))
        types = {item["type"] for item in manifest["references"]}
        self.assertIn("image", types)
        self.assertIn("url", types)
        self.assertIn("text", types)
        self.assertIn("mesh", types)
        self.assertIn("file", types)
        missing = next(item for item in manifest["references"] if item["type"] == "mesh")
        self.assertTrue(missing["missing"])
        blob = joblib.folder_text(dest)
        self.assertNotIn(SECRET, blob)
        self.assertIn("A crate [redacted] with a lid", blob)
        for token in ("result.json", "DONE", "CANCEL", "output/Crate.glb", "output/Crate.blend"):
            self.assertIn(token, (dest / "brief.md").read_text(encoding="utf-8"))
        self.assertNotIn("api_key", (dest / "manifest.json").read_text(encoding="utf-8"))
        loaded = json.loads((dest / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(loaded["job_id"], "abc123")

    def test_image_sequence_is_copied_with_a_cap_note(self):
        frames = self.root / "frames"
        frames.mkdir()
        for index in range(3):
            (frames / f"{index:04d}.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        manifest = joblib.build_job(
            self.root / "seq",
            brief="from frames",
            style="",
            references=[("video", str(frames))],
            settings={"name": "Seq"},
            secrets=[],
            job_id="seq1",
        )
        item = manifest["references"][0]
        self.assertEqual(item["type"], "image_sequence")
        self.assertIn("3 frames", item["notes"])
        self.assertTrue((self.root / "seq" / item["path"]).is_dir())

    def test_normalize_settings(self):
        settings = joblib.normalize_settings({
            "provider": "grok-bot", "poly_budget": "0", "units": "cm", "pivot": "bottom",
            "export_format": "nope", "max_iterations": 99, "name": "My Crate!",
        })
        self.assertEqual(settings["provider"], "external")
        self.assertIsNone(settings["poly_budget"])
        self.assertEqual(settings["units"], "centimeters")
        self.assertEqual(settings["pivot"], "base")
        self.assertEqual(settings["export_format"], "both")
        self.assertEqual(settings["max_iterations"], 12)
        self.assertEqual(settings["name"], "My_Crate")


if __name__ == "__main__":
    unittest.main()
