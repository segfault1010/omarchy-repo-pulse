# Repo Pulse

An Omarchy shell bar widget for monitoring local Git repositories: branch, uncommitted changes, ahead/behind counts, stashes, and quick terminal or folder launch.

![Repo Pulse preview](preview.png)

## Features

- **Live bar indicator**: Shows the count of local repositories with uncommitted changes.
- **Auto-discovery without config writes**: If `~/.config/omarchy/repo-pulse.json` does not exist yet, discovers repositories read-only under `~/Work`, `~/Projects`, `~/Code`, `~/dev`, and `~/src` without writing any config file until you explicitly add or remove a repo.
- **Per-repo status**: Branch badge, staged (`S`), modified (`M`), untracked (`?`), ahead/behind (`↑`/`↓`), and stash count.
- **Quick actions**: Open in default terminal (`xdg-terminal-exec`), open folder (`xdg-open`), or remove from watch list.
- **Zero idle overhead**: Refreshes every 5 seconds *only while the popup is open*; right-click the bar button to refresh manually.
- **Security-first**: No network calls, no shell interpolation (`shell=False` / `Process` argv arrays), `Text.PlainText` for all plugin text, and markup-escaped tooltips.

## Dependencies

- `git` — reads repository status (`status --porcelain=v2 --branch`)
- `python3` — runs `repo-ctl.py` (standard library only)
- `xdg-terminal-exec` — opens a repository in your default terminal
- `xdg-open` (`xdg-utils`) — opens a repository folder

## Installation

```bash
omarchy plugin add https://github.com/segfault1010/omarchy-repo-pulse --enable
omarchy bar put dharmendra.repo-pulse --section right
```

## Removal

```bash
omarchy bar remove dharmendra.repo-pulse
omarchy plugin disable dharmendra.repo-pulse
omarchy plugin remove dharmendra.repo-pulse
```

## Tests

```bash
node test/test_model.js
python3 -m unittest discover -s test -p "test_*.py" -v
omarchy plugin validate .
```

## License

MIT — see [LICENSE](LICENSE).
