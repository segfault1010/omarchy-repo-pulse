#!/usr/bin/env python3
"""Scan watched local Git repositories and launch terminal/folder actions.

Subcommands:
  scan
      Reads watched repo paths from ~/.config/omarchy/repo-pulse.json (or
      performs read-only discovery in common dev folders if no config exists
      yet, without writing user config) and outputs bounded JSON status.

  add <path>
      Validates <path> as a Git repository and saves its toplevel path to
      ~/.config/omarchy/repo-pulse.json.

  remove <path>
      Removes <path> from ~/.config/omarchy/repo-pulse.json.

  open-terminal <path>
      Launches xdg-terminal-exec in <path> (validated directory & Git repo).

  open-dir <path>
      Launches xdg-open on <path> (validated directory & Git repo).
"""

import json
import os
import selectors
import stat
import subprocess
import sys
import tempfile
import time

MAX_REPOS = 32
MAX_DISCOVER_REPOS = 16
MAX_DISCOVER_ENTRIES_PER_ROOT = 256
MAX_CONFIG_BYTES = 64 * 1024
MAX_STATUS_BYTES = 128 * 1024
MAX_SMALL_GIT_BYTES = 2048
PER_CMD_TIMEOUT_SEC = 2.5
SCAN_DEADLINE_SEC = 8.0

DEFAULT_DISCOVER_ROOTS = ("~/Work", "~/Projects", "~/Code", "~/dev", "~/src")
CONFIG_FILENAME = "repo-pulse.json"
CONFIG_DIR = os.path.realpath(os.path.expanduser("~/.config/omarchy"))
CONFIG_PATH = os.path.join(CONFIG_DIR, CONFIG_FILENAME)

SAFE_GIT_ARGS = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "diff.external=",
)


def abbreviate_home(path):
    home = os.path.expanduser("~")
    if path == home:
        return "~"
    if path.startswith(home + os.sep):
        return "~/" + path[len(home) + 1 :]
    return path


def _validate_managed_config_path(config_path, allowed_dir=None):
    """Ensure config_path is a regular managed file path without symlink escapes."""
    raw = str(config_path or "")
    if not raw or os.path.islink(raw):
        return None
    parent = os.path.dirname(raw)
    if not parent or os.path.islink(parent):
        return None
    expected_dir = os.path.realpath(allowed_dir if allowed_dir is not None else CONFIG_DIR)
    if os.path.basename(raw) != CONFIG_FILENAME:
        return None
    if os.path.exists(parent) and os.path.realpath(parent) != expected_dir:
        return None
    return os.path.join(expected_dir, CONFIG_FILENAME)


def load_config(config_path=CONFIG_PATH, allowed_dir=None):
    target = _validate_managed_config_path(config_path, allowed_dir=allowed_dir)
    if not target:
        return []
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = None
    try:
        fd = os.open(target, flags)
    except FileNotFoundError:
        return None
    except OSError:
        return []

    chunks = []
    total = 0
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_CONFIG_BYTES:
            return []
        while total <= MAX_CONFIG_BYTES:
            chunk = os.read(fd, (MAX_CONFIG_BYTES + 1) - total)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
    except OSError:
        return []
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    if total > MAX_CONFIG_BYTES:
        return []

    raw = b"".join(chunks).decode("utf-8", errors="replace")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, dict):
        return []
    repos = data.get("repos", [])
    if not isinstance(repos, list):
        return []
    return [str(p) for p in repos if isinstance(p, str)][:MAX_REPOS]


def save_config(repos, config_path=CONFIG_PATH, allowed_dir=None):
    target = _validate_managed_config_path(config_path, allowed_dir=allowed_dir)
    if not target:
        raise ValueError("Refusing to write to unmanaged config path")

    parent = os.path.dirname(target)
    if os.path.islink(parent):
        raise ValueError("Refusing to write through symlinked config directory")
    os.makedirs(parent, mode=0o700, exist_ok=True)
    if os.path.islink(parent) or os.path.islink(target):
        raise ValueError("Refusing to write through symlink")

    payload = {"repos": [str(p) for p in repos[:MAX_REPOS]]}
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=parent,
            prefix=".repo-pulse.",
            suffix=".tmp",
            delete=False,
            encoding="utf-8",
        ) as tmp:
            tmp_path = tmp.name
            os.chmod(tmp_path, 0o600)
            json.dump(payload, tmp, indent=2)
            tmp.write("\n")
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _terminate_and_reap(proc, wait_sec=0.3):
    """Terminate/kill a child process and reap it with bounded waits."""
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=wait_sec)
                return
            except subprocess.TimeoutExpired:
                proc.kill()
        proc.wait(timeout=wait_sec)
    except (OSError, subprocess.SubprocessError):
        pass


def run_git_bounded(repo_dir, git_args, *, timeout_sec=PER_CMD_TIMEOUT_SEC, max_bytes=MAX_STATUS_BYTES):
    """Run git with passive-safe flags, bounded stdout buffering, and bounded cleanup.

    Returns (returncode, text, truncated). On timeout, error, or output overflow,
    returncode is None and truncated indicates whether output hit max_bytes.
    """
    cmd = ["git", "-C", repo_dir, *SAFE_GIT_ARGS, *git_args]
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
        )
    except OSError:
        return None, "", False

    chunks = []
    total = 0
    truncated = False
    deadline = time.monotonic() + max(0.05, float(timeout_sec))
    sel = selectors.DefaultSelector()

    try:
        sel.register(proc.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _terminate_and_reap(proc)
                return None, "", False
            events = sel.select(timeout=remaining)
            if not events:
                _terminate_and_reap(proc)
                return None, "", False
            chunk = os.read(proc.stdout.fileno(), 4096)
            if not chunk:
                break
            space = max_bytes - total
            if space > 0:
                chunks.append(chunk[:space])
                total += min(len(chunk), space)
            if len(chunk) > space or total >= max_bytes:
                truncated = True
                _terminate_and_reap(proc)
                break
        if truncated:
            return None, b"".join(chunks).decode("utf-8", errors="replace"), True
        remaining = max(0.05, deadline - time.monotonic())
        returncode = proc.wait(timeout=remaining)
    except (OSError, subprocess.SubprocessError):
        _terminate_and_reap(proc)
        return None, "", False
    finally:
        sel.close()
        if proc.stdout:
            try:
                proc.stdout.close()
            except OSError:
                pass

    text = b"".join(chunks).decode("utf-8", errors="replace")
    return returncode, text, False


def resolve_git_toplevel(raw_path, deadline=None):
    expanded = os.path.expanduser(str(raw_path or "").strip())
    if not expanded or not os.path.isdir(expanded):
        return None
    budget = PER_CMD_TIMEOUT_SEC
    if deadline is not None:
        budget = min(budget, max(0.05, deadline - time.monotonic()))
    rc, out, truncated = run_git_bounded(
        expanded,
        ["rev-parse", "--show-toplevel"],
        timeout_sec=budget,
        max_bytes=MAX_SMALL_GIT_BYTES,
    )
    if truncated or rc != 0:
        return None
    top = out.strip()
    if not top or not os.path.isdir(top):
        return None
    return os.path.realpath(top)


def discover_repos(
    roots=DEFAULT_DISCOVER_ROOTS,
    max_repos=MAX_DISCOVER_REPOS,
    max_entries_per_root=MAX_DISCOVER_ENTRIES_PER_ROOT,
    deadline=None,
):
    found = []
    seen = set()

    for root_raw in roots:
        if deadline is not None and time.monotonic() >= deadline:
            break
        root = os.path.expanduser(root_raw)
        if not os.path.isdir(root):
            continue
        if os.path.exists(os.path.join(root, ".git")):
            real = os.path.realpath(root)
            if real not in seen:
                seen.add(real)
                found.append(real)
                if len(found) >= max_repos:
                    break
        try:
            with os.scandir(root) as it:
                scanned = 0
                for entry in it:
                    if deadline is not None and time.monotonic() >= deadline:
                        return found
                    if scanned >= max_entries_per_root or len(found) >= max_repos:
                        break
                    scanned += 1
                    if entry.name.startswith("."):
                        continue
                    try:
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    if os.path.exists(os.path.join(entry.path, ".git")):
                        real = os.path.realpath(entry.path)
                        if real not in seen:
                            seen.add(real)
                            found.append(real)
        except OSError:
            continue
    return found


def parse_porcelain_v2(output):
    branch = "HEAD"
    oid = ""
    ahead = 0
    behind = 0
    staged = 0
    modified = 0
    untracked = 0

    for line in str(output or "").splitlines():
        if line.startswith("# branch.head "):
            head = line[len("# branch.head ") :].strip()
            if head and head != "(detached)":
                branch = head
            elif oid:
                branch = oid[:7]
        elif line.startswith("# branch.oid "):
            oid = line[len("# branch.oid ") :].strip()
            if branch == "HEAD" and oid and oid != "(initial)":
                branch = oid[:7]
        elif line.startswith("# branch.ab "):
            parts = line[len("# branch.ab ") :].strip().split()
            for part in parts:
                if part.startswith("+"):
                    try:
                        ahead = max(0, int(part[1:]))
                    except ValueError:
                        pass
                elif part.startswith("-"):
                    try:
                        behind = max(0, int(part[1:]))
                    except ValueError:
                        pass
        elif line.startswith("? "):
            untracked += 1
        elif line.startswith(("1 ", "2 ", "u ")):
            fields = line.split(" ", 3)
            if len(fields) >= 2 and len(fields[1]) >= 2:
                xy = fields[1]
                if xy[0] != ".":
                    staged += 1
                if xy[1] != ".":
                    modified += 1

    return {
        "branch": branch[:64],
        "ahead": ahead,
        "behind": behind,
        "staged": staged,
        "modified": modified,
        "untracked": untracked,
    }


def inspect_repo(repo_path, deadline=None):
    if deadline is not None and time.monotonic() >= deadline:
        return None
    real = os.path.realpath(repo_path)
    if not os.path.isdir(real):
        return None

    budget = PER_CMD_TIMEOUT_SEC
    if deadline is not None:
        budget = min(budget, max(0.05, deadline - time.monotonic()))
    rc, status_out, truncated = run_git_bounded(
        real,
        ["status", "--porcelain=v2", "--branch"],
        timeout_sec=budget,
        max_bytes=MAX_STATUS_BYTES,
    )
    if truncated or rc != 0:
        return None

    info = parse_porcelain_v2(status_out)

    stashes = 0
    if deadline is None or time.monotonic() < deadline:
        stash_budget = PER_CMD_TIMEOUT_SEC
        if deadline is not None:
            stash_budget = min(stash_budget, max(0.05, deadline - time.monotonic()))
        s_rc, s_out, s_trunc = run_git_bounded(
            real,
            ["rev-list", "--walk-reflogs", "--count", "refs/stash"],
            timeout_sec=stash_budget,
            max_bytes=MAX_SMALL_GIT_BYTES,
        )
        if not s_trunc and s_rc == 0:
            try:
                stashes = max(0, int(s_out.strip() or "0"))
            except ValueError:
                stashes = 0

    info["path"] = real
    info["displayPath"] = abbreviate_home(real)
    info["name"] = os.path.basename(real) or real
    info["stashes"] = stashes
    return info


def emit(payload, exit_code=0):
    print(json.dumps(payload))
    return exit_code


def cmd_scan(config_path=CONFIG_PATH, allowed_dir=None, scan_timeout_sec=SCAN_DEADLINE_SEC):
    deadline = time.monotonic() + float(scan_timeout_sec)
    configured = load_config(config_path, allowed_dir=allowed_dir)
    has_config = configured is not None
    raw_paths = configured if has_config else discover_repos(deadline=deadline)

    repos = []
    seen = set()
    timed_out = False
    for p in raw_paths:
        if time.monotonic() >= deadline:
            timed_out = True
            break
        real = os.path.realpath(os.path.expanduser(p))
        if real in seen:
            continue
        seen.add(real)
        inspected = inspect_repo(real, deadline=deadline)
        if inspected:
            repos.append(inspected)
        if len(repos) >= MAX_REPOS:
            break

    return emit({"ok": True, "hasConfig": has_config, "partial": timed_out, "repos": repos}, 0)


def cmd_add(raw_path, config_path=CONFIG_PATH, allowed_dir=None):
    toplevel = resolve_git_toplevel(raw_path)
    if not toplevel:
        return emit({"ok": False, "reason": "not_a_repo"}, 2)

    configured = load_config(config_path, allowed_dir=allowed_dir)
    current = configured if configured is not None else discover_repos()
    normalized = [os.path.realpath(os.path.expanduser(p)) for p in current]

    if toplevel in normalized:
        if configured is None:
            save_config(normalized, config_path, allowed_dir=allowed_dir)
        return emit({"ok": False, "reason": "already_watched", "name": os.path.basename(toplevel)}, 3)

    normalized.append(toplevel)
    save_config(normalized, config_path, allowed_dir=allowed_dir)
    return emit({"ok": True, "reason": "added", "path": toplevel, "name": os.path.basename(toplevel)}, 0)


def cmd_remove(raw_path, config_path=CONFIG_PATH, allowed_dir=None):
    target = os.path.realpath(os.path.expanduser(str(raw_path or "").strip()))
    configured = load_config(config_path, allowed_dir=allowed_dir)
    current = configured if configured is not None else discover_repos()
    normalized = [os.path.realpath(os.path.expanduser(p)) for p in current]
    updated = [p for p in normalized if p != target]
    save_config(updated, config_path, allowed_dir=allowed_dir)
    return emit({"ok": True, "reason": "removed", "path": target, "name": os.path.basename(target)}, 0)


def cmd_open_terminal(raw_path):
    toplevel = resolve_git_toplevel(raw_path)
    if not toplevel:
        return emit({"ok": False, "reason": "not_a_repo"}, 2)
    try:
        subprocess.Popen(
            ["xdg-terminal-exec", f"--dir={toplevel}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return emit({"ok": False, "reason": "launch_failed"}, 4)
    return emit({"ok": True, "reason": "opened_terminal", "name": os.path.basename(toplevel)}, 0)


def cmd_open_dir(raw_path):
    toplevel = resolve_git_toplevel(raw_path)
    if not toplevel:
        return emit({"ok": False, "reason": "not_a_repo"}, 2)
    try:
        subprocess.Popen(
            ["xdg-open", toplevel],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return emit({"ok": False, "reason": "launch_failed"}, 4)
    return emit({"ok": True, "reason": "opened_dir", "name": os.path.basename(toplevel)}, 0)


def main(argv):
    if len(argv) < 2:
        return emit({"ok": False, "reason": "invalid_args"}, 1)
    action = argv[1]
    if action == "scan" and len(argv) == 2:
        return cmd_scan()
    if action == "add" and len(argv) == 3:
        return cmd_add(argv[2])
    if action == "remove" and len(argv) == 3:
        return cmd_remove(argv[2])
    if action == "open-terminal" and len(argv) == 3:
        return cmd_open_terminal(argv[2])
    if action == "open-dir" and len(argv) == 3:
        return cmd_open_dir(argv[2])
    return emit({"ok": False, "reason": "invalid_args"}, 1)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
