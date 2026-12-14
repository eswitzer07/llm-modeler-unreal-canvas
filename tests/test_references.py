"""Reference type detection."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import llm_modeler_job as joblib  # noqa: E402


class ReferenceTypeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def write(self, name: str, data: bytes) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_images_meshes_usd_blend_and_video(self):
        png = self.write("shot.png", b"\x89PNG\r\n\x1a\nfake")
        self.assertEqual(joblib.classify(str(png))["type"], "image")
        fbx = self.write("prop.fbx", b"Kaydara FBX Binary  \x00")
        self.assertEqual(joblib.classify(str(fbx))["type"], "mesh")
        glb = self.write("prop.glb", b"glTF" + b"\x00" * 8)
        self.assertEqual(joblib.classify(str(glb))["type"], "mesh")
        usd = self.write("prop.usd", b"#usda 1.0\n")
        self.assertEqual(joblib.classify(str(usd))["type"], "mesh")
        blend = self.write("prop.blend", b"BLENDER-v")
        self.assertEqual(joblib.classify(str(blend))["type"], "blend")
        video = self.write("turn.mp4", b"\x00\x00\x00\x18ftypmp42")
        self.assertEqual(joblib.classify(str(video))["type"], "video")

    def test_ply_splat_mesh_and_point_cloud(self):
        splat = self.write("cloud.ply", b"ply\nformat ascii 1.0\nelement vertex 1\nproperty float f_dc_0\nend_header\n")
        mesh = self.write("solid.ply", b"ply\nformat ascii 1.0\nelement vertex 1\nelement face 1\nend_header\n")
        points = self.write("scan.ply", b"ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\nend_header\n")
        self.assertEqual(joblib.classify(str(splat))["type"], "splat")
        self.assertEqual(joblib.classify(str(mesh))["type"], "mesh")
        self.assertEqual(joblib.classify(str(points))["type"], "point_cloud")
        spz = self.write("cloud.spz", b"spz-bytes")
        splat_file = self.write("cloud.splat", b"splat-bytes")
        self.assertEqual(joblib.classify(str(spz))["type"], "splat")
        self.assertEqual(joblib.classify(str(splat_file))["type"], "splat")

    def test_url_unknown_and_missing_are_not_rejected(self):
        url = joblib.classify("https://example.com/concept.png")
        self.assertEqual(url["type"], "url")
        self.assertFalse(url["missing"])
        unknown = self.write("widget.bin", b"\x00\x01not-a-known-type")
        info = joblib.classify(str(unknown))
        self.assertEqual(info["type"], "file")
        self.assertIn("bin", info["notes"])
        missing = joblib.classify(str(self.root / "gone.fbx"))
        self.assertEqual(missing["type"], "mesh")
        self.assertTrue(missing["missing"])

    def test_sniffed_glb_without_extension_and_image_sequence(self):
        bare = self.write("export", b"glTF\x02\x00\x00\x00")
        self.assertEqual(joblib.classify(str(bare))["type"], "mesh")
        frames = self.root / "frames"
        frames.mkdir()
        (frames / "0001.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (frames / "0002.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        info = joblib.classify(str(frames))
        self.assertEqual(info["type"], "image_sequence")
        self.assertIn("2 frames", info["notes"])

    def test_gather_accepts_lists_json_and_multiline_paths(self):
        image = self.write("a.png", b"\x89PNG\r\n\x1a\n")
        found = joblib.gather_references({
            "prompt": "ignore me",
            "image": str(image),
            "mesh_1": [str(self.root / "missing.obj"), str(image)],
            "files": f"{image}\nhttps://example.com/x\nkeep this note",
            "extra_files": json_list(str(image)),
        })
        raws = [raw for _, raw in found]
        self.assertIn(str(image), raws)
        self.assertIn("https://example.com/x", raws)
        self.assertIn("keep this note", raws)
        self.assertNotIn("ignore me", raws)


def json_list(path: str) -> str:
    import json
    return json.dumps([path])


if __name__ == "__main__":
    unittest.main()
