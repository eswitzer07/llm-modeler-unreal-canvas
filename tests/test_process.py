import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import llm_modeler_worker as worker  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_worker import FakeJob  # noqa: E402


class RunProcessTests(unittest.TestCase):
    def jobs(self):
        return worker.Jobs(FakeJob({}), secret_values=[])

    def test_large_output_does_not_stall(self):
        # More than any pipe buffer: the old poll loop never read stdout and hung here.
        script = "import sys; data = sys.stdin.read(); sys.stdout.write('x' * 2_000_000 + data)"
        code, out, _ = self.jobs().run_process([sys.executable, "-c", script], stdin="tail", timeout=60)
        self.assertEqual(code, 0)
        self.assertEqual(len(out), 2_000_004)
        self.assertTrue(out.endswith("tail"))

    def test_timeout_kills_the_child(self):
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            self.jobs().run_process([sys.executable, "-c", "import time; time.sleep(30)"], timeout=1)

    def test_model_calls_get_minutes_not_seconds(self):
        self.assertGreaterEqual(worker.MODEL_TIMEOUT, 10 * 60)
        self.assertGreaterEqual(worker.API_TIMEOUT, 5 * 60)


if __name__ == "__main__":
    unittest.main()
