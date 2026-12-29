const fs = require("fs");
const vm = require("vm");
const assert = require("assert");
const path = require("path");

const src = fs
  .readFileSync(path.join(__dirname, "..", "RepoModel.js"), "utf8")
  .replace(/^\.pragma library\s*/m, "");

const ctx = {};
vm.createContext(ctx);
vm.runInContext(src, ctx);

// 1. Markup neutralization for Omarchy-owned tooltip sinks
const evil = '<img src="https://example.invalid/x"> & \'quoted\'';
const safe = ctx.stripMarkup(evil);
assert.ok(!safe.includes("<") && !safe.includes(">"), "markup brackets must be escaped");
assert.ok(safe.includes("&lt;img"), "should escape <img");
assert.ok(safe.includes("&amp;"), "should escape &");

// 2. Normalization & sorting (dirty first, then ahead/behind, then clean alphabetically)
const normalized = ctx.normalizeRepos([
  { path: "/home/u/Work/zeta", name: "zeta", branch: "main", ahead: 0, behind: 0, staged: 0, modified: 0, untracked: 0, stashes: 0 },
  { path: "/home/u/Work/alpha", name: "alpha", branch: "main", ahead: 2, behind: 0, staged: 0, modified: 0, untracked: 0, stashes: 1 },
  { path: "/home/u/Work/beta", name: "beta", branch: "feat/ui", ahead: 0, behind: 1, staged: 1, modified: 2, untracked: 1, stashes: 0 },
  { path: "/home/u/Work/zeta", name: "zeta", branch: "main" } // duplicate path
]);

assert.strictEqual(normalized.length, 3, "should dedupe duplicate repo paths");
assert.strictEqual(normalized[0].name, "beta", "dirty repo sorts first");
assert.strictEqual(normalized[0].dirty, true);
assert.strictEqual(normalized[1].name, "alpha", "ahead/behind repo sorts before clean");
assert.strictEqual(normalized[1].hasSyncDiff, true);
assert.strictEqual(normalized[2].name, "zeta", "clean repo sorts last");

// 3. Filtering & counting
assert.strictEqual(ctx.countDirtyRepos(normalized), 1);
assert.strictEqual(ctx.filterRepos(normalized, "", false).length, 3);
assert.strictEqual(ctx.filterRepos(normalized, "", true).length, 2, "dirtyOnly keeps dirty or ahead/behind");
assert.strictEqual(ctx.filterRepos(normalized, "feat/ui", false).length, 1, "matches branch");
assert.strictEqual(ctx.filterRepos(normalized, "alpha", false).length, 1, "matches repo name");

console.log("All RepoModel tests passed!");
