.pragma library

var MAX_REPOS = 32
var MAX_TEXT_LEN = 128

function clampString(value, maxLen) {
  var limit = maxLen || MAX_TEXT_LEN
  var str = String(value === undefined || value === null ? "" : value)
  str = str.replace(/[\u0000-\u001F\u007F]/g, " ").trim()
  if (str.length > limit) return str.slice(0, limit - 1) + "\u2026"
  return str
}

// Neutralize markup-shaped characters before passing dynamic text to any
// Omarchy-owned tooltip or notification sink whose Text format we don't own.
function stripMarkup(value) {
  return clampString(value, 200)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;")
}

function nonNegInt(value) {
  var n = Number(value)
  if (!isFinite(n) || n < 0) return 0
  return Math.floor(n)
}

function normalizeRepos(rawRepos) {
  var list = Array.isArray(rawRepos) ? rawRepos : []
  var seen = {}
  var results = []

  for (var i = 0; i < list.length; i++) {
    var item = list[i]
    if (!item) continue
    var repoPath = clampString(item.path || "", 512)
    if (!repoPath || seen[repoPath]) continue
    seen[repoPath] = true

    var name = clampString(item.name || repoPath.split("/").pop() || "repo", 64)
    var branch = clampString(item.branch || "HEAD", 64)
    var ahead = nonNegInt(item.ahead)
    var behind = nonNegInt(item.behind)
    var staged = nonNegInt(item.staged)
    var modified = nonNegInt(item.modified)
    var untracked = nonNegInt(item.untracked)
    var stashes = nonNegInt(item.stashes)
    var dirty = (staged + modified + untracked) > 0

    results.push({
      path: repoPath,
      displayPath: clampString(item.displayPath || repoPath, 128),
      name: name,
      branch: branch,
      ahead: ahead,
      behind: behind,
      staged: staged,
      modified: modified,
      untracked: untracked,
      stashes: stashes,
      dirty: dirty,
      hasSyncDiff: (ahead + behind) > 0
    })

    if (results.length >= MAX_REPOS) break
  }

  results.sort(function(a, b) {
    if (a.dirty !== b.dirty) return a.dirty ? -1 : 1
    if (a.hasSyncDiff !== b.hasSyncDiff) return a.hasSyncDiff ? -1 : 1
    return a.name.toLowerCase().localeCompare(b.name.toLowerCase())
  })

  return results
}

function filterRepos(repos, query, dirtyOnly) {
  var list = Array.isArray(repos) ? repos : []
  var q = String(query || "").trim().toLowerCase()
  var out = []

  for (var i = 0; i < list.length; i++) {
    var item = list[i]
    if (!item) continue
    if (dirtyOnly && !item.dirty && !item.hasSyncDiff) continue

    if (q) {
      var nameMatch = String(item.name || "").toLowerCase().indexOf(q) >= 0
      var branchMatch = String(item.branch || "").toLowerCase().indexOf(q) >= 0
      var pathMatch = String(item.displayPath || "").toLowerCase().indexOf(q) >= 0
      if (!nameMatch && !branchMatch && !pathMatch) continue
    }

    out.push(item)
  }

  return out
}

function countDirtyRepos(repos) {
  var list = Array.isArray(repos) ? repos : []
  var count = 0
  for (var i = 0; i < list.length; i++) {
    if (list[i] && list[i].dirty) count++
  }
  return count
}
