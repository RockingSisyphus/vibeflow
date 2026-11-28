import path from "node:path";
import {readFile} from "node:fs/promises";
import {sdkPlugin} from "./sdk_loader.mjs";
import {auditContracts} from "./toolchain_analysis.mjs";
import {fail} from "./toolchain_errors.mjs";

const VIRTUAL_WORKFLOW_SPECIFIER = "vibeflow:workflow-entry";
const VIRTUAL_WORKFLOW_NAMESPACE = "vibeflow-generated";

function workflowVirtualPlugin(workflowEntry) {
  return {
    name: "vibeflow-workflow-virtual-entry",
    setup(build) {
      build.onResolve(
        { filter: /^(?:@vibeflow\/workflow|vibeflow:workflow-entry)$/ },
        () => ({
          path: "workflow-entry.mjs",
          namespace: VIRTUAL_WORKFLOW_NAMESPACE,
        }),
      );
      build.onLoad({
        filter: /^workflow-entry\.mjs$/,
        namespace: VIRTUAL_WORKFLOW_NAMESPACE,
      }, async () => ({
        contents: await readFile(workflowEntry, "utf8"),
        loader: "js",
        resolveDir: path.dirname(workflowEntry),
      }));
    },
  };
}

function esbuildDiagnostics(cause) {
  const messages = Array.isArray(cause?.errors) ? cause.errors : [];
  return messages.map((item) => {
    const location = item?.location || {};
    return {
      code: "ESBUILD",
      message: String(item?.text || cause?.message || "esbuild failed"),
      ...(location.file ? { file: path.resolve(location.file) } : {}),
      ...(Number.isInteger(location.line) ? { line: location.line } : {}),
      ...(Number.isInteger(location.column)
        ? { column: location.column + 1 }
        : {}),
    };
  });
}

export async function build(request, tools, session) {
  await auditContracts(tools.typescript, request, {session});
  const profile = request.profile;
  const common = {
    absWorkingDir: path.resolve(request.packageRoot),
    bundle: true,
    format: "esm",
    platform: request.target === "browser" ? "browser" : "node",
    target: ["es2022"],
    sourcemap: request.sourcemap === "none" ? false : request.sourcemap,
    sourcesContent: true,
    charset: "utf8",
    legalComments: "none",
    treeShaking: true,
    external: request.external || [],
    metafile: true,
    logLevel: "silent",
    write: true,
    plugins: [workflowVirtualPlugin(request.workflowEntry), sdkPlugin(tools.typescript, {runtimeBindings: request.runtimeBindings})],
  };
  let result;
  try {
    if (profile === "esm-module") {
      const entryKey = request.entryName.replace(/\.js$/i, "");
      result = await tools.esbuild.build({
        ...common,
        entryPoints: { [entryKey]: VIRTUAL_WORKFLOW_SPECIFIER },
        outdir: request.outDir,
        entryNames: "[name]",
        chunkNames: "chunks/[name]-[hash]",
        splitting: true,
      });
    } else if (profile === "single-esm") {
      result = await tools.esbuild.build({
        ...common,
        entryPoints: [VIRTUAL_WORKFLOW_SPECIFIER],
        outfile: path.join(request.outDir, request.entryName),
        splitting: false,
      });
    } else if (profile === "web-app") {
      result = await tools.esbuild.build({
        ...common,
        entryPoints: [request.appEntry],
        outfile: path.join(request.outDir, request.entryName),
        splitting: false,
      });
    } else {
      fail("VF_BUILD_PROFILE", `unsupported build profile '${profile}'`);
    }
  } catch (cause) {
    if (typeof cause?.code === "string" && cause.code.startsWith("VF_")) {
      throw cause;
    }
    fail("VF_ESBUILD", "esbuild could not produce the selected target", {
      diagnostics: esbuildDiagnostics(cause),
    });
  }
  const closureFiles = Object.keys(result.metafile?.inputs || {})
    .map((item) => path.isAbsolute(item) ? item : path.resolve(request.packageRoot, item))
    .filter((item) => !item.startsWith("<")
      && !item.includes(`${path.sep}${VIRTUAL_WORKFLOW_NAMESPACE}:`));
  await auditContracts(tools.typescript, request, {extraFiles: closureFiles, checkDiagnostics: false, session});
  return {
    outputs: Object.keys(result.metafile?.outputs || {}).sort(),
    inputs: Object.keys(result.metafile?.inputs || {}).sort(),
  };
}
