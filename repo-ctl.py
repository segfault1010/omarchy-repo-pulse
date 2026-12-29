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
import subprocess
import sys

MAX_REPOS = 32
DEFAULT_DISCOVER_ROOTS = ("~/Work", "~/Projects", "~/Code", "~/dev", "~/src")
CONFIG_PATH = os.path.expanduser("~/.config/omarchy/repo-pulse.json")


def abbreviate_home(path):
    home = os.path.expanduser("~")
    if path == home:
        return "~"
    if path.startswith(home + os.sep):
        return "~/" + path[len(home) + 1 :]
    return path


def load_config(config_path=CONFIG_PATH):
    if not os.path.isfile(config_path):
        return None
    try:
        with open(config_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        repos = data.get("repos", [])
        if not isinstance(repos, list):
            return []
        return [str(p) for p in repos if isinstance(p, str)][:MAX_REPOS]
    except (OSError, json.JSONDecodeError):
        return []


def save_config(repos, config_path=CONFIG_PATH):
    parent = os.path.dirname(config_path)
    os.makedirs(parent, exist_ok=True)
    payload = {"repos": repos[:MAX_REPOS]}
    with open(config_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
        fh.write("\n")


def resolve_git_toplevel(raw_path):
    expanded = os.path.expanduser(str(raw_path or "").strip())
    if not expanded or not os.path.isdir(expanded):
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", expanded, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    top = proc.stdout.strip()
    if not top or not os.path.isdir(top):
        return None
    return os.path.realpath(top)


def discover_repos(roots=DEFAULT_DISCOVER_ROOTS, max_repos=16):
    found = []
    seen = set()

    for root_raw in roots:
        root = os.path.expanduser(root_raw)
        if not os.path.isdir(root):
            continue
        if os.path.isdir(os.path.join(root, ".git")):
            real = os.path.realpath(root)
            if real not in seen:
                seen.add(real)
                found.append(real)
        try:
            entries = sorted(os.scandir(root), key=lambda e: e.name.lower())
        except OSError:
            continue
        for entry in entries:
            if len(found) >= max_repos:
                return found
            if not entry.is_dir(follow_symlinks=False):
                continue
            if entry.name.startswith("."):
                continue
            if os.path.exists(os.path.join(entry.path, ".git")):
                real = os.path.realpath(entry.path)
                if real not in seen:
                    seen.add(real)
                    found.append(real)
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


def inspect_repo(repo_path):
    real = os.path.realpath(repo_path)
    if not os.path.isdir(real):
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", real, "status", "--porcelain=v2", "--branch"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None

    info = parse_porcelain_v2(proc.stdout)

    stashes = 0
    try:
        stash_proc = subprocess.run(
            ["git", "-C", real, "rev-list", "--walk-reflogs", "--count", "refs/stash"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if stash_proc.returncode == 0:
            stashes = max(0, int(stash_proc.stdout.strip() or "0"))
    except (OSError, ValueError, subprocess.SubprocessError):
        stashes = 0

    info["path"] = real
    info["displayPath"] = abbreviate_home(real)
    info["name"] = os.path.basename(real) or real
    info["stashes"] = stashes
    return info


def emit(payload, exit_code=0):
    print(json.dumps(payload))
    return exit_code


def cmd_scan(config_path=CONFIG_PATH):
    configured = load_config(config_path)
    has_config = configured is not None
    raw_paths = configured if has_config else discover_repos()

    repos = []
    seen = set()
    for p in raw_paths:
        real = os.path.realpath(os.path.expanduser(p))
        if real in seen:
            continue
        seen.add(real)
        inspected = inspect_repo(real)
        if inspected:
            repos.append(inspected)
        if len(repos) >= MAX_REPOS:
            break

    return emit({"ok": True, "hasConfig": has_config, "repos": repos}, 0)


def cmd_add(raw_path, config_path=CONFIG_PATH):
    toplevel = resolve_git_toplevel(raw_path)
    if not toplevel:
        return emit({"ok": False, "reason": "not_a_repo"}, 2)

    configured = load_config(config_path)
    current = configured if configured is not None else discover_repos()
    normalized = [os.path.realpath(os.path.expanduser(p)) for p in current]

    if toplevel in normalized:
        if configured is None:
            save_config(normalized, config_path)
        return emit({"ok": False, "reason": "already_watched", "name": os.path.basename(toplevel)}, 3)

    normalized.append(toplevel)
    save_config(normalized, config_path)
    return emit({"ok": True, "reason": "added", "path": toplevel, "name": os.path.basename(toplevel)}, 0)


def cmd_remove(raw_path, config_path=CONFIG_PATH):
    target = os.path.realpath(os.path.expanduser(str(raw_path or "").strip()))
    configured = load_config(config_path)
    current = configured if configured is not None else discover_repos()
    normalized = [os.path.realpath(os.path.expanduser(p)) for p in current]
    updated = [p for p in normalized if p != target]
    save_config(updated, config_path)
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
