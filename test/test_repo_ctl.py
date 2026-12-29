import importlib.util
import io
import json
import os
import subprocess
import tempfile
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
            repo_ctl.save_config([], cfg_path)
            os.makedirs(repo_dir)
            subprocess.run(["git", "-C", repo_dir, "init", "-b", "main"], check=True, stdout=subprocess.DEVNULL)
            with open(os.path.join(repo_dir, "README.md"), "w", encoding="utf-8") as fh:
                fh.write("# hi\n")

            buf = io.StringIO()
            with redirect_stdout(buf):
                code = repo_ctl.cmd_add(repo_dir, config_path=cfg_path)
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(buf.getvalue())["ok"])

            # Duplicate add returns already_watched
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = repo_ctl.cmd_add(repo_dir, config_path=cfg_path)
            self.assertEqual(code, 3)
            self.assertEqual(json.loads(buf.getvalue())["reason"], "already_watched")

            # Scan reads dirty untracked file
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = repo_ctl.cmd_scan(config_path=cfg_path)
            self.assertEqual(code, 0)
            scan_data = json.loads(buf.getvalue())
            self.assertTrue(scan_data["ok"])
            self.assertEqual(len(scan_data["repos"]), 1)
            self.assertEqual(scan_data["repos"][0]["untracked"], 1)
            self.assertEqual(scan_data["repos"][0]["branch"], "main")

            # Remove clears config entry
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = repo_ctl.cmd_remove(repo_dir, config_path=cfg_path)
            self.assertEqual(code, 0)
            self.assertEqual(repo_ctl.load_config(cfg_path), [])

    def test_add_rejects_non_git_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = os.path.join(tmp, "repo-pulse.json")
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = repo_ctl.cmd_add(tmp, config_path=cfg_path)
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(buf.getvalue())["reason"], "not_a_repo")
            self.assertFalse(os.path.exists(cfg_path))


if __name__ == "__main__":
    unittest.main()
