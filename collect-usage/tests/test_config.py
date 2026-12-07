"""Settings: files (config.py: user file first, else the mod) and options (options.py: env, settings, default).

Run: python3 -m unittest discover -s tests (from the mod folder). Everything happens in a temporary folder.
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

import collect_usage  # noqa: E402
import config  # noqa: E402
import json  # noqa: E402

import options  # noqa: E402


class TestConfig(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.user = tmp.name
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": self.user, "COLLECT_USAGE_CONFIG": self.user})
        env.start()
        self.addCleanup(env.stop)
        for key in [k for k in os.environ if k.startswith("CLAUDE_PLUGIN_OPTION_")]:
            del os.environ[key]

    def write(self, name, text):
        path = os.path.join(self.user, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def test_fallback_to_mod(self):
        self.assertEqual(config.path("prices.yaml"), os.path.join(config.MOD, "prices.yaml"))

    def test_user_first(self):
        path = self.write("prices.yaml", "models:\n  m: [1, 2, 3, 4, 5]\n")
        self.assertEqual(config.path("prices.yaml"), path)
        self.assertEqual(collect_usage.load_prices()[0], {"m": [1e-6, 2e-6, 3e-6, 4e-6, 5e-6]})

    def test_options(self):
        self.assertEqual((options.get("costAs"), options.get("currency")), ("subscription", "$"))  # defaults of plugin.json
        self.assertEqual(collect_usage.load_prices()[1:], (1.0, 20.0, "$"))
        self.write("settings.json", json.dumps({"pluginConfigs": {"collect-usage@m": {"options": {
            "rate": 0.5, "seatPrice": 22}}}}))
        self.assertEqual(collect_usage.load_prices()[1:], (1.0, 22.0, "$"))  # the rate counts only for another currency
        with mock.patch.dict(os.environ, {"CLAUDE_PLUGIN_OPTION_CURRENCY": "€"}):
            self.assertEqual(collect_usage.load_prices()[1:], (0.5, 22.0, "€"))
        with mock.patch.dict(os.environ, {"CLAUDE_PLUGIN_OPTION_RATE": "2", "CLAUDE_PLUGIN_OPTION_CURRENCY": " "}):
            self.assertEqual(collect_usage.load_prices()[1:], (1.0, 22.0, "$"))  # blank currency -> $
        with self.assertRaises(KeyError):
            options.get("nope")


if __name__ == "__main__":
    unittest.main()
