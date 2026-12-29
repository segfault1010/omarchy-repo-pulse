import importlib.util
import io
import json
import os
import stat
import subprocess
import tempfile
import time
import unittest
from contextlib import redirect_stdout

MODULE_PATH = os.path.join(os.path.dirname(__file__), "..", "repo-ctl.py")
SPEC = importlib.util.spec_from_file_location("repo_ctl", MODULE_PATH)
repo_ctl = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(repo_ctl)


class RepoCtlTests(unittest.TestCase):
    def test_parse_porcelain_v2_extracts_branch_ab_and_changes(self):
        sample = "\n".join([
            "# branch.oid abc1234567890",
            "# branch.head feat/dev-ports",
            "# branch.upstream origin/feat/dev-ports",
            "# branch.ab +3 -1",
            "1 M. N... 100644 100644 100644 aaa bbb src/a.js",
            "1 .M N... 100644 100644 100644 ccc ddd src/b.js",
            "1 MM N... 100644 100644 100644 eee fff src/c.js",
            "? untracked.txt",
        ])
        parsed = repo_ctl.parse_porcelain_v2(sample)
        self.assertEqual(parsed["branch"], "feat/dev-ports")
        self.assertEqual(parsed["ahead"], 3)
        self.assertEqual(parsed["behind"], 1)
        self.assertEqual(parsed["staged"], 2)
        self.assertEqual(parsed["modified"], 2)
        self.assertEqual(parsed["untracked"], 1)

    def test_parse_porcelain_v2_detached_head(self):
        sample = "\n".join([
            "# branch.oid deadbeef12345678",
            "# branch.head (detached)",
        ])
        parsed = repo_ctl.parse_porcelain_v2(sample)
        self.assertEqual(parsed["branch"], "deadbee")

    def test_add_scan_remove_real_git_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = os.path.join(tmp, "sample-repo")
            cfg_path = os.path.join(tmp, "repo-pulse.json")
            repo_ctl.save_config([], cfg_path, allowed_dir=tmp)
            os.makedirs(repo_dir)
            subprocess.run(["git", "-C", repo_dir, "init", "-b", "main"], check=True, stdout=subprocess.DEVNULL)
            with open(os.path.join(repo_dir, "README.md"), "w", encoding="utf-8") as fh:
                fh.write("# hi\n")

            buf = io.StringIO()
            with redirect_stdout(buf):
                code = repo_ctl.cmd_add(repo_dir, config_path=cfg_path, allowed_dir=tmp)
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(buf.getvalue())["ok"])

            buf = io.StringIO()
            with redirect_stdout(buf):
                code = repo_ctl.cmd_add(repo_dir, config_path=cfg_path, allowed_dir=tmp)
            self.assertEqual(code, 3)
            self.assertEqual(json.loads(buf.getvalue())["reason"], "already_watched")

            buf = io.StringIO()
            with redirect_stdout(buf):
                code = repo_ctl.cmd_scan(config_path=cfg_path, allowed_dir=tmp)
            self.assertEqual(code, 0)
            scan_data = json.loads(buf.getvalue())
            self.assertTrue(scan_data["ok"])
            self.assertEqual(len(scan_data["repos"]), 1)
            self.assertEqual(scan_data["repos"][0]["untracked"], 1)
            self.assertEqual(scan_data["repos"][0]["branch"], "main")

            buf = io.StringIO()
            with redirect_stdout(buf):
                code = repo_ctl.cmd_remove(repo_dir, config_path=cfg_path, allowed_dir=tmp)
            self.assertEqual(code, 0)
            self.assertEqual(repo_ctl.load_config(cfg_path, allowed_dir=tmp), [])

    def test_add_rejects_non_git_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "repo-pulse.json")
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = repo_ctl.cmd_add(tmp, config_path=cfg_path, allowed_dir=tmp)
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(buf.getvalue())["reason"], "not_a_repo")
            self.assertFalse(os.path.exists(cfg_path))

    def test_passive_scan_disables_repo_fsmonitor(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = os.path.join(tmp, "fsmon-repo")
            marker = os.path.join(tmp, "fsmonitor-ran")
            os.makedirs(repo_dir)
            subprocess.run(["git", "-C", repo_dir, "init", "-b", "main"], check=True, stdout=subprocess.DEVNULL)
            subprocess.run(
                ["git", "-C", repo_dir, "config", "core.fsmonitor", f"touch {marker}"],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            info = repo_ctl.inspect_repo(repo_dir)
            self.assertIsNotNone(info)
            self.assertFalse(os.path.exists(marker), "core.fsmonitor must never run during passive scan")

    def test_config_rejects_symlinks_oversize_and_unmanaged_destinations(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "outside.json")
            with open(target, "w", encoding="utf-8") as fh:
                fh.write('{"repos": ["/tmp"]}\n')
            link_cfg = os.path.join(tmp, "repo-pulse.json")
            os.symlink(target, link_cfg)

            self.assertEqual(repo_ctl.load_config(link_cfg, allowed_dir=tmp), [])
            with self.assertRaises(ValueError):
                repo_ctl.save_config(["/tmp"], link_cfg, allowed_dir=tmp)

            # Reject unmanaged filename / directory
            with self.assertRaises(ValueError):
                repo_ctl.save_config(["/tmp"], os.path.join(tmp, "other.json"), allowed_dir=tmp)

            # Reject oversized config file
            real_cfg = os.path.join(tmp, "repo-pulse.json")
            os.unlink(link_cfg)
            with open(real_cfg, "w", encoding="utf-8") as fh:
                fh.write(" " * (repo_ctl.MAX_CONFIG_BYTES + 10))
            self.assertEqual(repo_ctl.load_config(real_cfg, allowed_dir=tmp), [])

            # Reject non-regular FIFO without blocking
            fifo_cfg = os.path.join(tmp, "repo-pulse.json")
            os.unlink(real_cfg)
            os.mkfifo(fifo_cfg)
            self.assertEqual(repo_ctl.load_config(fifo_cfg, allowed_dir=tmp), [])
            os.unlink(fifo_cfg)

            # Atomic save sets 0600 permissions
            repo_ctl.save_config(["/tmp/a"], real_cfg, allowed_dir=tmp)
            mode = stat.S_IMODE(os.stat(real_cfg).st_mode)
            self.assertEqual(mode, 0o600)

    def test_discover_repos_bounds_entries_and_deadline(self):
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(10):
                d = os.path.join(tmp, f"r{i:02d}")
                os.makedirs(os.path.join(d, ".git"))
            bounded = repo_ctl.discover_repos(roots=(tmp,), max_repos=10, max_entries_per_root=3)
            self.assertLessEqual(len(bounded), 3)

            expired = repo_ctl.discover_repos(roots=(tmp,), deadline=time.monotonic() - 1.0)
            self.assertEqual(expired, [])

    def test_run_git_bounded_marks_overflow_and_does_not_succeed(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "-C", tmp, "init", "-b", "main"], check=True, stdout=subprocess.DEVNULL)
            for i in range(25):
                with open(os.path.join(tmp, f"file_{i:02d}_with_long_name.txt"), "w", encoding="utf-8") as fh:
                    fh.write("x\n")
            rc, out, truncated = repo_ctl.run_git_bounded(
                tmp, ["status", "--porcelain=v2", "--branch"], max_bytes=120
            )
            self.assertIsNone(rc)
            self.assertTrue(truncated)
            self.assertLessEqual(len(out.encode("utf-8")), 120)
            # Even if a toplevel path exceeds max_bytes, it must fail closed
            long_dir = os.path.join(tmp, "a" * 80, "b" * 80)
            os.makedirs(long_dir)
            subprocess.run(["git", "-C", long_dir, "init", "-b", "main"], check=True, stdout=subprocess.DEVNULL)
            old_max = repo_ctl.MAX_SMALL_GIT_BYTES
            try:
                repo_ctl.MAX_SMALL_GIT_BYTES = 32
                self.assertIsNone(repo_ctl.resolve_git_toplevel(long_dir))
            finally:
                repo_ctl.MAX_SMALL_GIT_BYTES = old_max

    def test_cmd_scan_respects_overall_deadline(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "repo-pulse.json")
            repo_ctl.save_config(["/nonexistent/a", "/nonexistent/b"], cfg_path, allowed_dir=tmp)
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = repo_ctl.cmd_scan(config_path=cfg_path, allowed_dir=tmp, scan_timeout_sec=0.0)
            self.assertEqual(code, 0)
            data = json.loads(buf.getvalue())
            self.assertTrue(data["ok"])
            self.assertTrue(data["partial"])


if __name__ == "__main__":
    unittest.main()
