import {createRequire} from "node:module";
import {readFile} from "node:fs/promises";
import path from "node:path";
import process from "node:process";
import readline from "node:readline";

import {AnalysisSession} from "./analysis_program.mjs";
import {auditContracts} from "./toolchain_analysis.mjs";
import {build} from "./toolchain_build.mjs";
import {fail} from "./toolchain_errors.mjs";
import {loadTypeScript} from "./toolchain_typescript.mjs";

async function packageTools(packageRoot, { requireEsbuild = true } = {}) {
  const packageJson = path.join(packageRoot, "package.json");
  const require = createRequire(packageJson);
  let typescript;
  let esbuild = null;
  try {
    typescript = await loadTypeScript(require);
  } catch (cause) {
    if (cause?.code === "VF_TOOLCHAIN_VERSION") throw cause;
    fail("VF_TOOLCHAIN_MISSING", "project-local package 'typescript' cannot be resolved", {
      packageRoot,
      cause: String(cause),
    });
  }
  if (requireEsbuild) {
    try {
      esbuild = require("esbuild");
    } catch (cause) {
      fail("VF_TOOLCHAIN_MISSING", "project-local package 'esbuild' cannot be resolved", {
        packageRoot,
        cause: String(cause),
      });
    }
  }
  return { typescript, esbuild };
}

const packageCache = new Map();

async function dispatch(request, session = null) {
  // A new file may satisfy an import which failed in the previous command.
  // Force a fresh project snapshot even when all previously read files match.
  if (session && request.newCommand) session.reset();
  const packageRoot = path.resolve(request.packageRoot);
  const requireEsbuild = request.command === "build";
  const toolsKey = JSON.stringify([packageRoot, requireEsbuild]);
  if (!packageCache.has(toolsKey)) {
    packageCache.set(toolsKey, await packageTools(packageRoot, {requireEsbuild}));
  }
  const tools = packageCache.get(toolsKey);
  const probe = {
    node: process.versions.node,
    typescript: String(tools.typescript.version || ""),
    ...(tools.esbuild ? {esbuild: String(tools.esbuild.version || "")} : {}),
  };
  const auditOptions = {checkDiagnostics: false, session};
  switch (request.command) {
    case "probe":
      return {ok: true, probe};
    case "build":
      return {ok: true, probe, build: await build(request, tools, session)};
    case "audit":
      await auditContracts(tools.typescript, request, auditOptions);
      return {ok: true, probe, audit: {checked: true}};
    case "rule-check":
      return {ok: true, probe, rules: await auditContracts(tools.typescript, request, auditOptions)};
    case "quality-facts":
      return {ok: true, probe, quality: await auditContracts(tools.typescript, request, {...auditOptions, qualityOnly: true})};
    default:
      fail("VF_PROTOCOL", "unknown driver command '" + String(request.command) + "'");
  }
}

function errorPayload(error) {
  return {
    ok: false,
    error: {
      code: error?.code || "VF_TOOLCHAIN_INTERNAL",
      message: error instanceof Error ? error.message : String(error),
      details: error?.details || {},
    },
  };
}

async function runSession() {
  const session = new AnalysisSession();
  const input = readline.createInterface({input: process.stdin, crlfDelay: Infinity});
  try {
    for await (const line of input) {
      if (!line.trim()) continue;
      let result;
      try {
        result = await dispatch(JSON.parse(line), session);
      } catch (error) {
        result = errorPayload(error);
      }
      process.stdout.write(JSON.stringify(result) + "\n");
    }
  } finally {
    await session.dispose();
  }
}

if (process.argv.length === 3 && process.argv[2] === "--session") {
  await runSession();
} else {
  try {
    if (process.argv.length !== 3) fail("VF_PROTOCOL", "usage: node toolchain_driver.mjs REQUEST.json");
    const request = JSON.parse(await readFile(path.resolve(process.argv[2]), "utf8"));
    process.stdout.write(JSON.stringify(await dispatch(request)));
  } catch (error) {
    process.stdout.write(JSON.stringify(errorPayload(error)));
    process.exitCode = 1;
  }
}
