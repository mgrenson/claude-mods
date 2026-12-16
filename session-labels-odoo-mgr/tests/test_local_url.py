"""local_url.py: the name passed to statusline_odoo.local_url must be one that session-labels reads."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
SCRIPT = os.path.join(HERE, "..", "local_url.py")
sys.path.insert(0, os.path.join(HERE, "..", "..", "session-labels"))
import layout  # noqa: E402

HELPER = "def local_url(cwd, name):\n    return f'{cwd}|{name}'\n"


class LocalUrlTest(unittest.TestCase):
    def passed(self, *args):
        with tempfile.TemporaryDirectory() as tools:
            with open(os.path.join(tools, "statusline_odoo.py"), "w") as helper:
                helper.write(HELPER)
            env = dict(os.environ, CLAUDE_PLUGIN_OPTION_ODOOTOOLS=tools)
            out = subprocess.run([sys.executable, SCRIPT, *args, "--cwd", "/w"], env=env, capture_output=True, text=True)
        cwd, name = json.loads(out.stdout)["url"].split("|")
        self.assertEqual(cwd, "/w")
        return layout.parse_name(name)

    def test_task(self):
        name = self.passed("acme", "4321")
        self.assertEqual((name["project"], name["item"]), ("acme", "4321"))

    def test_client_without_task(self):
        name = self.passed("acme")
        self.assertEqual((name["project"], name["item"]), ("acme", ""))


if __name__ == "__main__":
    unittest.main()
