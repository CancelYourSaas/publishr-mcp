#!/usr/bin/env node
"use strict";

const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const pkgRoot = path.resolve(__dirname, "..");
const { version } = require(path.join(pkgRoot, "package.json"));

const probe = spawnSync("uvx", ["--version"], { stdio: "ignore" });
if (probe.error || probe.status !== 0) {
  console.error(
    [
      "Publishr needs uv (https://docs.astral.sh/uv/) to run its Python server, and `uvx` was not found.",
      "Install uv, then restart your MCP client:",
      "  macOS / Linux: curl -LsSf https://astral.sh/uv/install.sh | sh",
      '  Windows:       powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"',
    ].join("\n")
  );
  process.exit(1);
}

// uv builds the project in place, which would write build/ and egg-info into node_modules.
// Build from a per-user cache copy instead. Copy to a temp sibling, then rename, so concurrent
// first starts never see a half-copied directory.
const cacheBase = path.join(process.env.LOCALAPPDATA || process.env.XDG_CACHE_HOME || path.join(os.homedir(), ".cache"), "cancelyoursaas");
const root = path.join(cacheBase, `publishr-mcp-${version}`);
if (!fs.existsSync(root)) {
  const tmp = `${root}.tmp-${process.pid}`;
  try {
    fs.mkdirSync(tmp, { recursive: true });
    for (const name of ["pyproject.toml", "README.md", "LICENSE", "passiveranker_core", "passiveranker_mcp"]) {
      fs.cpSync(path.join(pkgRoot, name), path.join(tmp, name), {
        recursive: true,
        filter: (src) => path.basename(src) !== "__pycache__",
      });
    }
    fs.renameSync(tmp, root);
  } catch (err) {
    fs.rmSync(tmp, { recursive: true, force: true });
    if (!fs.existsSync(root)) {
      console.error(`Failed to prepare ${root}: ${err.message}`);
      process.exit(1);
    }
  }
}

// PUBLISHR_DETECT=1 adds the optional local AI-detector models (large download).
const detect = process.env.PUBLISHR_DETECT === "1" ? ["--with", "torch", "--with", "transformers", "--with", "sentencepiece"] : [];
const args = ["--quiet", ...detect, "--from", root, "publishr-mcp", ...process.argv.slice(2)];
const child = spawn("uvx", args, { stdio: "inherit" });

for (const sig of ["SIGINT", "SIGTERM"]) {
  process.on(sig, () => child.kill(sig));
}
child.on("error", (err) => {
  console.error(`Failed to start uvx: ${err.message}`);
  process.exit(1);
});
child.on("exit", (code, signal) => {
  process.exit(code === null ? (signal ? 1 : 0) : code);
});
