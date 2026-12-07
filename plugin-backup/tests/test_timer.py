import os
import plistlib
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_plugin_backup import Base, HERE, plugin_backup  # noqa: E402


class TimerTest(Base):
    def setUp(self):
        super().setUp()
        self.units = os.path.join(self.root, "units")
        self.links = os.path.join(self.root, "links")
        os.environ["PLUGIN_BACKUP_TIMER_DIR"] = self.units
        os.environ["PLUGIN_BACKUP_LINK_DIR"] = self.links
        os.environ["PATH"] = "/custom/bin:/usr/bin"
        os.environ["XDG_STATE_HOME"] = os.path.join(self.root, "xdg")  # legacy dir stays in the temp folder
        self.platform = "linux"
        self.runs = []
        for name, value in (("platform_name", lambda: self.platform), ("run_system", self.fake_run)):
            old = getattr(plugin_backup, name)
            setattr(plugin_backup, name, value)
            self.addCleanup(setattr, plugin_backup, name, old)

    def fake_run(self, argv):
        self.runs.append(argv)
        return 0, ""

    def read(self, name):
        with open(os.path.join(self.units, name)) as f:
            return f.read()

    def test_linux_install(self):
        code, _ = self.pb("timer", "install")
        self.assertEqual(code, 0)
        timer = self.read("plugin-backup.timer")
        self.assertIn("OnCalendar=*-*-* 12:00:00", timer)
        self.assertIn("Persistent=true", timer)
        self.assertIn("WantedBy=timers.target", timer)
        service = self.read("plugin-backup.service")
        self.assertIn("Type=oneshot", service)
        self.assertIn(f'ExecStart="{HERE}/bin/plugin-backup" run --due', service)
        self.assertIn('Environment="PATH=/custom/bin:/usr/bin"', service)
        self.assertEqual(self.runs, [["systemctl", "--user", "daemon-reload"],
                                     ["systemctl", "--user", "enable", "--now", "plugin-backup.timer"]])

    def test_install_twice_is_idempotent(self):
        self.pb("timer", "install")
        before = self.read("plugin-backup.timer")
        self.assertEqual(self.pb("timer", "install")[0], 0)
        self.assertEqual(self.read("plugin-backup.timer"), before)
        self.assertEqual(len(self.runs), 4)

    def test_time_option(self):
        self.pb("timer", "install", "--time", "07:30")
        self.assertIn("OnCalendar=*-*-* 07:30:00", self.read("plugin-backup.timer"))

    def test_bad_time(self):
        for bad in ("7", "24:00", "12:60", "ab:cd", "12:00:00", ""):
            with self.assertRaises(ValueError, msg=bad):
                self.pb("timer", "install", "--time", bad)
        self.assertFalse(os.path.exists(self.units))
        self.assertEqual(self.runs, [])

    def test_bad_action(self):
        with self.assertRaises(ValueError):
            self.pb("timer", "start")

    def test_linux_remove(self):
        self.pb("timer", "install")
        self.runs.clear()
        self.assertEqual(self.pb("timer", "remove")[0], 0)
        self.assertEqual(self.runs, [["systemctl", "--user", "disable", "--now", "plugin-backup.timer"],
                                     ["systemctl", "--user", "daemon-reload"]])
        self.assertEqual(os.listdir(self.units), [])

    def test_command_is_shim_when_present(self):
        os.makedirs(self.links)
        shim = os.path.join(self.links, "plugin-backup")
        open(shim, "w").close()
        self.pb("timer", "install")
        self.assertIn(f'ExecStart="{shim}" run --due', self.read("plugin-backup.service"))
        _, out = self.pb("timer", "status")
        self.assertIn(f"command {shim} (shim)", out)

    def test_status(self):
        _, out = self.pb("timer", "status")
        self.assertIn("absent", out)
        self.assertIn("(plugin bin)", out)
        self.pb("timer", "install")
        _, out = self.pb("timer", "status")
        self.assertIn("present", out)
        self.assertIn(["systemctl", "--user", "list-timers", "plugin-backup.timer", "--no-pager"], self.runs)

    def test_macos_log_in_data_dir(self):
        self.platform = "darwin"
        os.makedirs(os.path.join(self.root, "claude", "plugins"))
        with open(os.path.join(self.root, "claude", "plugins", "installed_plugins.json"), "w") as f:
            f.write('{"plugins": {"plugin-backup@market": [{}]}}')
        self.assertEqual(self.pb("timer", "install")[0], 0)
        with open(os.path.join(self.units, "local.plugin-backup.plist"), "rb") as f:
            plist = plistlib.load(f)
        data = os.path.join(self.root, "claude", "plugins", "data", "plugin-backup-market")
        self.assertEqual(plist["StandardOutPath"], os.path.join(data, "timer.log"))
        self.assertTrue(os.path.isdir(data))

    def test_macos(self):
        self.platform = "darwin"
        self.assertEqual(self.pb("timer", "install", "--time", "9:05")[0], 0)
        path = os.path.join(self.units, "local.plugin-backup.plist")
        with open(path, "rb") as f:
            plist = plistlib.load(f)
        self.assertEqual(plist["Label"], "local.plugin-backup")
        self.assertEqual(plist["ProgramArguments"], [f"{HERE}/bin/plugin-backup", "run", "--due"])
        self.assertEqual(plist["StartCalendarInterval"], {"Hour": 9, "Minute": 5})
        self.assertEqual(plist["EnvironmentVariables"]["PATH"], "/custom/bin:/usr/bin")
        self.assertTrue(plist["StandardOutPath"].endswith("plugin-backup/timer.log"))
        self.assertEqual(plist["StandardOutPath"], plist["StandardErrorPath"])
        uid = os.getuid()
        self.assertEqual(self.runs, [["launchctl", "bootout", f"gui/{uid}/local.plugin-backup"],
                                     ["launchctl", "bootstrap", f"gui/{uid}", path]])
        self.runs.clear()
        self.assertEqual(self.pb("timer", "remove")[0], 0)
        self.assertEqual(self.runs, [["launchctl", "bootout", f"gui/{uid}/local.plugin-backup"]])
        self.assertFalse(os.path.exists(path))

    def test_dry_run(self):
        for platform in ("linux", "darwin"):
            self.platform = platform
            for action in ("install", "remove"):
                code, out = self.pb("timer", action, "--dry-run")
                self.assertEqual(code, 0)
                self.assertIn("would", out)
        self.assertFalse(os.path.exists(self.units))
        self.assertEqual(self.runs, [])

    def test_unsupported_platform(self):
        self.platform = "win32"
        self.assertEqual(self.pb("timer", "install")[0], 2)
        self.assertFalse(os.path.exists(self.units))
        self.assertEqual(self.runs, [])


if __name__ == "__main__":
    unittest.main()
