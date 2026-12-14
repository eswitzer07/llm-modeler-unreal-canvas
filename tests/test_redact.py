"""Secret redaction."""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import llm_modeler_redact as redact  # noqa: E402


class RedactTests(unittest.TestCase):
    def test_known_value_and_shapes(self):
        secret = "sk-ant-api03-" + ("d" * 24)
        openai = "sk-" + ("e" * 28)
        text = f"failed {secret} then Bearer abcdefghijklmnop and api_key={openai}"
        cleaned = redact.redact(text, [secret])
        self.assertNotIn(secret, cleaned)
        self.assertNotIn("Bearer abcdefghijklmnop", cleaned)
        self.assertNotIn(openai, cleaned)
        self.assertIn("[redacted]", cleaned)

    def test_mapping_drops_secret_keys_and_values(self):
        secret = "sk-proj-" + ("f" * 20)
        cleaned = redact.redact_mapping(
            {"prompt": f"use {secret}", "api_key": secret, "nested": [{"token": "abcdefghij123456"}]},
            [secret],
        )
        self.assertNotIn("api_key", cleaned)
        self.assertNotIn("token", cleaned["nested"][0])
        self.assertNotIn(secret, cleaned["prompt"])

    def test_environment_values_are_scrubbed_when_no_list_is_passed(self):
        secret = "sk-ant-api03-" + ("a" * 20)
        previous = os.environ.get("ANTHROPIC_API_KEY")
        os.environ["ANTHROPIC_API_KEY"] = secret
        try:
            self.assertNotIn(secret, redact.redact(f"error {secret}"))
        finally:
            if previous is None:
                os.environ.pop("ANTHROPIC_API_KEY", None)
            else:
                os.environ["ANTHROPIC_API_KEY"] = previous


if __name__ == "__main__":
    unittest.main()
