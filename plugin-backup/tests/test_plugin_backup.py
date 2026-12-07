import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, HERE)
import plugin_backup  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.backup = os.path.join(self.root, "backups")
        saved = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(saved)))
        os.environ["PLUGIN_BACKUP_DB"] = os.path.join(self.root, "state", "pb.db")
        os.environ["CLAUDE_PLUGIN_OPTION_BACKUPDIR"] = self.backup
        os.environ["CLAUDE_PLUGIN_OPTION_AFTERCOMMAND"] = ""
        os.environ["CLAUDE_CONFIG_DIR"] = os.path.join(self.root, "claude")
        self.log = os.path.join(self.root, "calls.log")

    def cli(self, name, body=None, fail=False):
        """A fake plugin CLI: logs its arguments, `export DIR` writes DIR/<name>.tsv."""
        path = os.path.join(self.root, f"{name}-cli")
        with open(path, "w") as f:
            f.write(f'#!/bin/sh\necho "{name} $*" >> "{self.log}"\n')
            if fail:
                f.write("echo broken >&2\nexit 3\n")
            else:
                f.write(body or f'[ "$1" = export ] && echo x > "$2/{name}.tsv"\nexit 0\n')
        os.chmod(path, 0o755)
        return path

    def pb(self, *args):
        out = io.StringIO()
        code = plugin_backup.main(list(args), out)
        return code, out.getvalue()

    def calls(self):
        try:
            with open(self.log) as f:
                return f.read().splitlines()
        except OSError:
            return []

    def register(self, name, cli, after=None):
        args = ["register", "--name", name, "--cli", cli] + (["--after", after] if after else [])
        self.assertEqual(self.pb(*args)[0], 0)


class TestRegister(Base):
    def test_register_replace_remove(self):
        self.register("a", "/x/a", "b,c")
        self.register("a", "/x/a2")
        code, out = self.pb("list", "--json")
        data = json.loads(out)
        self.assertEqual([(p["name"], p["cli"], p["after"], p["present"]) for p in data["plugins"]], [("a", "/x/a2", [], False)])
        self.assertEqual(data["backupDir"], self.backup)
        self.pb("register", "--name", "a", "--cli", "")
        self.assertEqual(json.loads(self.pb("list", "--json")[1])["plugins"], [])

    def test_after_json_and_version(self):
        self.register("a", "/x", '["b", "c"]')
        self.assertEqual(json.loads(self.pb("list", "--json")[1])["plugins"][0]["after"], ["b", "c"])
        conn = plugin_backup.connect()
        self.assertEqual(plugin_backup.meta_get(conn, "version"), "1")

    def test_usage_error(self):
        with self.assertRaises(ValueError):
            self.pb("register", "--name", "a")

    def test_list_text(self):
        self.register("a", self.cli("a"))
        self.assertIn("a  ", self.pb("list")[1])
        self.assertIn("present", self.pb("list")[1])


class TestRun(Base):
    def test_run_exports_each_into_its_folder(self):
        self.register("a", self.cli("a"))
        self.register("b", self.cli("b"))
        code, out = self.pb("run")
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.exists(os.path.join(self.backup, "a", "a.tsv")))
        self.assertTrue(os.path.exists(os.path.join(self.backup, "b", "b.tsv")))

    def test_dir_option(self):
        self.register("a", self.cli("a"))
        other = os.path.join(self.root, "other")
        self.assertEqual(self.pb("run", "--dir", other)[0], 0)
        self.assertTrue(os.path.exists(os.path.join(other, "a", "a.tsv")))

    def test_missing_cli_skipped_others_run(self):
        self.register("a", os.path.join(self.root, "gone"))
        self.register("b", self.cli("b"))
        code, out = self.pb("run", "--due")
        self.assertEqual(code, 0)
        self.assertIn("cli not found", out)
        self.assertTrue(os.path.exists(os.path.join(self.backup, "b", "b.tsv")))
        self.assertEqual(self.pb("run", "--due")[1].strip(), "already done today")

    def test_second_run_while_locked(self):
        import fcntl
        self.register("a", self.cli("a"))
        with open(self.pb("db")[1].strip() + ".lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            code, out = self.pb("run")
        self.assertEqual((code, out.strip()), (0, "another run in progress"))
        self.assertFalse(os.path.exists(os.path.join(self.backup, "a")))

    def test_failure_exit_code(self):
        self.register("a", self.cli("a", fail=True))
        self.register("b", self.cli("b"))
        code, out = self.pb("run")
        self.assertEqual(code, 1)
        self.assertIn("broken", out)
        self.assertTrue(os.path.exists(os.path.join(self.backup, "b", "b.tsv")))

    def test_due_once_per_day_and_retried_after_failure(self):
        bad = self.cli("a", fail=True)
        self.register("a", bad)
        self.assertEqual(self.pb("run", "--due")[0], 1)
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.pb("run", "--due")[0], 1)  # failed: retried
        self.assertEqual(len(self.calls()), 2)
        self.register("a", self.cli("a"))
        self.assertEqual(self.pb("run", "--due")[0], 0)
        self.assertEqual(len(self.calls()), 3)
        self.assertIn("already done", self.pb("run", "--due")[1])
        self.assertEqual(len(self.calls()), 3)  # the day is claimed
        self.assertEqual(self.pb("run")[0], 0)  # without --due always runs
        self.assertEqual(len(self.calls()), 4)

    def test_after_command_env_and_cwd(self):
        self.register("a", self.cli("a"))
        marker = os.path.join(self.root, "after.txt")
        os.environ["CLAUDE_PLUGIN_OPTION_AFTERCOMMAND"] = f'echo "$PLUGIN_BACKUP_DIR $(pwd)" > "{marker}"'
        code, _out = self.pb("run")
        self.assertEqual(code, 0)
        real = os.path.realpath(self.backup)
        with open(marker) as f:
            self.assertEqual(f.read().split(), [self.backup, real])

    def test_after_command_not_run_when_a_plugin_failed_and_its_failure_reported(self):
        marker = os.path.join(self.root, "after.txt")
        os.environ["CLAUDE_PLUGIN_OPTION_AFTERCOMMAND"] = f'touch "{marker}"'
        self.register("a", self.cli("a", fail=True))
        self.pb("run")
        self.assertFalse(os.path.exists(marker))
        self.register("a", self.cli("a"))
        os.environ["CLAUDE_PLUGIN_OPTION_AFTERCOMMAND"] = "exit 4"
        code, out = self.pb("run")
        self.assertEqual(code, 1)
        self.assertIn("afterCommand failed (exit 4)", out)

    def test_no_after_command_by_default(self):
        self.register("a", self.cli("a"))
        self.assertNotIn("afterCommand", self.pb("run")[1])

    def test_default_dir_is_under_the_data_dir(self):
        data = os.path.join(self.root, "data")
        os.environ["CLAUDE_PLUGIN_DATA"] = data
        os.environ["XDG_STATE_HOME"] = os.path.join(self.root, "xdg")
        os.environ["CLAUDE_PLUGIN_OPTION_BACKUPDIR"] = ""
        self.register("a", self.cli("a"))
        self.assertEqual(self.pb("run")[0], 0)
        self.assertTrue(os.path.exists(os.path.join(data, "backups", "a", "a.tsv")))
        self.assertEqual(json.loads(self.pb("list", "--json")[1])["backupDir"], os.path.join(data, "backups"))
        os.environ["CLAUDE_PLUGIN_OPTION_BACKUPDIR"] = "<plugin data>/backups"  # default shown at install
        self.assertEqual(json.loads(self.pb("list", "--json")[1])["backupDir"], os.path.join(data, "backups"))
        os.environ["CLAUDE_PLUGIN_OPTION_BACKUPDIR"] = "<plugin data>/saved"
        self.assertEqual(json.loads(self.pb("list", "--json")[1])["backupDir"], os.path.join(data, "saved"))
        other = os.path.join(self.root, "other")  # --dir and the option come first
        self.assertEqual(self.pb("run", "--dir", other)[0], 0)
        self.assertTrue(os.path.exists(os.path.join(other, "a", "a.tsv")))

    def test_after_command_retried_until_it_succeeds_same_day(self):
        self.register("a", self.cli("a"))
        gate = os.path.join(self.root, "gate")
        runs = os.path.join(self.root, "after-runs")
        os.environ["CLAUDE_PLUGIN_OPTION_AFTERCOMMAND"] = f'echo x >> "{runs}"; [ -e "{gate}" ]'

        def pending():
            return json.loads(self.pb("list", "--json")[1])["afterPending"]

        self.assertFalse(pending())
        code, out = self.pb("run", "--due")
        self.assertEqual(code, 1)
        self.assertIn("afterCommand failed", out)
        self.assertTrue(pending())
        self.assertIn("pending", self.pb("list")[1])
        code, out = self.pb("run", "--due")  # same day: only afterCommand again
        self.assertEqual(code, 1)
        self.assertNotIn("== a\n", out)
        self.assertEqual(len(self.calls()), 1)  # exports done once
        open(gate, "w").close()
        code, out = self.pb("run", "--due")
        self.assertEqual(code, 0, out)
        self.assertFalse(pending())
        self.assertNotIn("pending", self.pb("list")[1])
        self.assertEqual(self.pb("run", "--due")[1].strip(), "already done today")
        with open(runs) as f:
            self.assertEqual(len(f.read().splitlines()), 3)
        self.assertEqual(len(self.calls()), 1)

    def test_non_due_run_clears_pending(self):
        self.register("a", self.cli("a"))
        gate = os.path.join(self.root, "gate")
        os.environ["CLAUDE_PLUGIN_OPTION_AFTERCOMMAND"] = f'[ -e "{gate}" ]'
        self.assertEqual(self.pb("run")[0], 1)
        open(gate, "w").close()
        self.assertEqual(self.pb("run")[0], 0)
        self.assertFalse(json.loads(self.pb("list", "--json")[1])["afterPending"])

    def test_unwritable_backup_dir_skips_the_run_without_run_day(self):
        self.register("a", self.cli("a"))
        blocker = os.path.join(self.root, "blocker")
        open(blocker, "w").close()
        os.environ["CLAUDE_PLUGIN_OPTION_BACKUPDIR"] = os.path.join(blocker, "sub")  # parent is a file
        code, out = self.pb("run", "--due")
        self.assertEqual(code, 1)
        self.assertEqual(len(out.strip().splitlines()), 1)
        self.assertIn("run skipped", out)
        self.assertEqual(self.calls(), [])
        self.assertEqual(json.loads(self.pb("list", "--json")[1])["lastRun"], "")
        os.environ["CLAUDE_PLUGIN_OPTION_BACKUPDIR"] = self.backup  # retried once usable
        self.assertEqual(self.pb("run", "--due")[0], 0)
        self.assertEqual(len(self.calls()), 1)


class TestDescriptor(Base):
    def test_run_writes_json_once(self):
        self.register("a", self.cli("a"), "b,c")
        self.assertEqual(self.pb("run")[0], 0)
        path = os.path.join(self.backup, "a", "plugin-backup.json")
        with open(path) as f:
            text = f.read()
        self.assertEqual(json.loads(text), {"name": "a", "cli": "bin/a-cli", "after": ["b", "c"]})
        self.assertTrue(text.endswith("}\n"))
        os.utime(path, (1, 1))
        self.assertEqual(self.pb("run")[0], 0)
        self.assertEqual(os.stat(path).st_mtime, 1)

    def fresh(self, plugins, installed):
        """Backup folder with descriptors; installed: {name: root}."""
        src = os.path.join(self.root, "src")
        for name, after in plugins.items():
            os.makedirs(os.path.join(src, name))
            with open(os.path.join(src, name, "plugin-backup.json"), "w") as f:
                json.dump({"name": name, "cli": "bin/cli", "after": after}, f)
        for name, root in installed.items():
            os.makedirs(os.path.join(root, "bin"), exist_ok=True)
            with open(os.path.join(root, "bin", "cli"), "w") as f:
                f.write(f'#!/bin/sh\necho "{name} $*" >> "{self.log}"\n')
            os.chmod(os.path.join(root, "bin", "cli"), 0o755)
        plugin_backup.installed_plugins = lambda: [
            {"id": f"{n}@m", "enabled": True, "installPath": r} for n, r in installed.items()]
        self.addCleanup(setattr, plugin_backup, "installed_plugins", plugin_backup.installed_plugins)
        return src

    def test_restore_empty_registry(self):
        orig = plugin_backup.installed_plugins
        self.addCleanup(setattr, plugin_backup, "installed_plugins", orig)
        src = self.fresh({"a": ["b"], "b": []}, {"a": os.path.join(self.root, "ra"), "b": os.path.join(self.root, "rb")})
        code, out = self.pb("restore", src, "--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.calls(), [f"b import {src}/b --apply", f"a import {src}/a --apply"])

    def test_not_installed(self):
        orig = plugin_backup.installed_plugins
        self.addCleanup(setattr, plugin_backup, "installed_plugins", orig)
        src = self.fresh({"a": []}, {})
        code, out = self.pb("restore", src)
        self.assertEqual(code, 1)
        self.assertIn("skipped: plugin a not installed", out)

    def test_registry_wins(self):
        orig = plugin_backup.installed_plugins
        self.addCleanup(setattr, plugin_backup, "installed_plugins", orig)
        src = self.fresh({"a": []}, {"a": os.path.join(self.root, "ra")})
        self.register("a", self.cli("reg"))
        self.assertEqual(self.pb("restore", src)[0], 0)
        self.assertEqual(self.calls(), [f"reg import {src}/a"])


class TestRestore(Base):
    def test_order_follows_after_and_apply_is_passed(self):
        self.register("a", self.cli("a"), "b")
        self.register("b", self.cli("b"), "c,unknown")
        self.register("c", self.cli("c"))
        src = os.path.join(self.root, "src")
        for name in ("a", "b", "c", "stray"):
            os.makedirs(os.path.join(src, name))
        code, out = self.pb("restore", src)
        self.assertEqual(code, 0, out)
        self.assertEqual([c.split()[0] for c in self.calls()], ["c", "b", "a"])
        self.assertTrue(all("--apply" not in c for c in self.calls()))
        self.assertIn("report only", out)
        self.assertIn("== stray\n  skipped: no registered plugin", out)
        os.remove(self.log)
        code, out = self.pb("restore", src, "--apply")
        self.assertEqual(self.calls()[0], f"c import {os.path.join(src, 'c')} --apply")
        self.assertNotIn("report only", out)

    def test_only_present_folders_and_failure(self):
        self.register("a", self.cli("a", fail=True), "b")
        self.register("b", self.cli("b"))
        src = os.path.join(self.root, "src")
        os.makedirs(os.path.join(src, "a"))
        code, out = self.pb("restore", src)
        self.assertEqual(code, 1)
        self.assertEqual([c.split()[0] for c in self.calls()], ["a"])
        self.assertIn("== a", out)

    def test_not_a_folder(self):
        with self.assertRaises(ValueError):
            self.pb("restore", os.path.join(self.root, "nope"))

    def test_cycle_does_not_loop(self):
        self.register("a", self.cli("a"), "b")
        self.register("b", self.cli("b"), "a")
        src = os.path.join(self.root, "src")
        os.makedirs(os.path.join(src, "a"))
        os.makedirs(os.path.join(src, "b"))
        self.assertEqual(self.pb("restore", src)[0], 0)
        self.assertEqual(len(self.calls()), 2)


class TestLink(Base):
    def run_link(self, *args):
        return subprocess.run([sys.executable, os.path.join(HERE, "plugin_backup.py"), "link", *args],
                              capture_output=True, text=True)

    def test_shim_written_and_replaced(self):
        d = os.path.join(self.root, "bin")
        out = self.run_link("--dir", d)
        target = os.path.join(d, "plugin-backup")
        self.assertEqual((out.returncode, out.stdout.strip()), (0, target))
        self.assertTrue(os.access(target, os.X_OK))
        self.assertEqual(self.run_link("--dir", d).returncode, 0)

    def test_foreign_file_refused_unless_forced(self):
        target = os.path.join(self.root, "plugin-backup")
        with open(target, "w") as f:
            f.write("#!/bin/sh\necho mine\n")
        self.assertEqual(self.run_link("--dir", self.root).returncode, 1)
        self.assertEqual(self.run_link("--dir", self.root, "--force").returncode, 0)

    def test_wrapper_runs(self):
        out = subprocess.run([os.path.join(HERE, "bin", "plugin-backup"), "db"], capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), os.environ["PLUGIN_BACKUP_DB"])


if __name__ == "__main__":
    unittest.main()
