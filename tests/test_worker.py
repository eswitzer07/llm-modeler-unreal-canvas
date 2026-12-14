"""Worker loop, external job wait, and secret handling. No network and no Blender."""
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import llm_modeler_job as joblib  # noqa: E402
import llm_modeler_worker as worker  # noqa: E402

SECRET = "sk-ant-api03-" + ("c" * 24)


def minimal_glb() -> bytes:
    payload = b'{"asset":{"version":"2.0"}}'
    while len(payload) % 4:
        payload += b" "
    total = 12 + 8 + len(payload)
    return struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<I4s", len(payload), b"JSON") + payload


class FakeJob(dict):
    def __init__(self, fields):
        super().__init__(fields)
        self.ticks = []
        self.cancelled = False

    def progress(self, frac=None, stage=None):
        self.ticks.append((frac, stage))

    def raise_if_cancelled(self):
        if self.cancelled:
            raise RuntimeError("cancelled")


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.image = self.root / "shot.png"
        self.image.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        self.previous = os.environ.get("ANTHROPIC_API_KEY")
        os.environ["ANTHROPIC_API_KEY"] = SECRET

    def tearDown(self):
        if self.previous is None:
            os.environ.pop("ANTHROPIC_API_KEY", None)
        else:
            os.environ["ANTHROPIC_API_KEY"] = self.previous

    def test_loop_returns_a_glb_and_hides_the_key(self):
        seen = {}

        def completer(turn, images):
            seen["turn"] = turn
            self.assertNotIn(SECRET, turn)
            self.assertTrue(images)
            return json.dumps({"done": True, "notes": "cube", "script": "import bpy\n"})

        def runner(phase, step, job_dir):
            if phase == "model":
                return {"ok": True, "polycount": 6, "previews": [], "error": "", "stdout": ""}
            glb = job_dir / "output" / "Crate.glb"
            glb.parent.mkdir(parents=True, exist_ok=True)
            glb.write_bytes(minimal_glb())
            return {"ok": True, "glb": "output/Crate.glb", "fbx": "", "blend": "", "polycount": 6, "previews": []}

        job = FakeJob({
            "out_dir": str(self.root / "out"),
            "prompt": f"a crate {SECRET}",
            "provider": "anthropic",
            "model": "claude-sonnet-4-5",
            "name": "Crate",
            "image": str(self.image),
            "max_iterations": 2,
        })
        result = worker.Jobs(job, completer=completer, runner=runner, secret_values=[SECRET]).model()
        self.assertTrue(result["glb_path"].endswith("Crate.glb"))
        self.assertTrue(Path(result["glb_path"]).is_file())
        self.assertNotIn(SECRET, result["log"])
        self.assertNotIn(SECRET, joblib.folder_text(self.root / "out" / "job"))
        self.assertIn("anthropic", job.ticks[0][1])
        self.assertIn("claude-sonnet-4-5", job.ticks[0][1])
        self.assertIn("[redacted]", seen["turn"])

    def test_external_agent_wait_cancel_and_timeout(self):
        inbox = self.root / "inbox"

        def write_result(_seconds):
            folder = next(path for path in inbox.iterdir() if path.is_dir())
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
            rel = manifest["outputs"]["mesh_glb"]
            dest = folder / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(minimal_glb())
            (folder / "result.json").write_text(json.dumps({"ok": True, "mesh": rel, "log": "modeled"}), encoding="utf-8")
            (folder / "DONE").write_text("ok\n", encoding="utf-8")
            self.assertNotIn(SECRET, joblib.folder_text(folder))

        job = FakeJob({
            "out_dir": str(self.root / "out"),
            "prompt": f"crate {SECRET}",
            "provider": "external",
            "inbox": str(inbox),
            "name": "Crate",
            "wait_minutes": 1,
        })
        result = worker.Jobs(job, sleep=write_result, secret_values=[SECRET]).model()
        self.assertTrue(Path(result["glb_path"]).is_file())
        self.assertNotIn(SECRET, result["log"])

        def cancel(_seconds):
            job.cancelled = True

        job.cancelled = False
        job.ticks.clear()
        with self.assertRaises(RuntimeError) as caught:
            worker.Jobs(job, sleep=cancel, secret_values=[SECRET]).model()
        self.assertIn("cancelled", str(caught.exception).lower())
        self.assertTrue(any((path / "CANCEL").is_file() for path in inbox.iterdir() if path.is_dir()))

        now = [0.0]

        def clock():
            return now[0]

        def jump(_seconds):
            now[0] += 120

        job.cancelled = False
        with self.assertRaises(RuntimeError) as timed:
            worker.Jobs(job, sleep=jump, clock=clock, secret_values=[SECRET]).model()
        self.assertIn("Timed out", str(timed.exception))


if __name__ == "__main__":
    unittest.main()
