import {createRequire, isBuiltin} from "node:module";
import {existsSync, realpathSync} from "node:fs";
import path from "node:path";
import {identifierIsReference, isStringLiteralLike, visitChildren} from "./typescript_ast.mjs";

function isRelativeRuntimeUrl(value) {
  return !/^[A-Za-z][A-Za-z0-9+.-]*:/.test(value)
    && !value.startsWith("//")
    && !value.startsWith("#");
}

export function auditSingleEsmConstraints(ts, sourceFile) {
  const findings = [];
  function finding(node, code, message) {
    findings.push(importFinding(sourceFile, node, code, message));
  }
  function isNamedConstructor(node, names) {
    if (ts.isIdentifier(node)) return names.has(node.text);
    return ts.isPropertyAccessExpression(node) && names.has(node.name.text);
  }
  function localStringArgument(call, index = 0) {
    const argument = call.arguments?.[index];
    return argument && isStringLiteralLike(ts, argument)
      && isRelativeRuntimeUrl(argument.text);
  }
  function visit(node) {
    if (ts.isNewExpression(node)
        && isNamedConstructor(node.expression, new Set(["Worker", "SharedWorker"]))) {
      finding(
        node,
        "VF_SINGLE_ESM_WORKER",
        "single-esm cannot contain Worker or SharedWorker entry points",
      );
    }
    if (ts.isNewExpression(node)
        && isNamedConstructor(node.expression, new Set(["URL"]))
        && localStringArgument(node)
        && node.arguments?.[1]?.getText(sourceFile) === "import.meta.url") {
      finding(
        node,
        "VF_SINGLE_ESM_RESOURCE",
        "single-esm cannot retain a local URL relative to import.meta.url",
      );
    }
    if (ts.isCallExpression(node)) {
      const expression = node.expression;
      const propertyName = ts.isPropertyAccessExpression(expression)
        ? expression.name.text
        : "";
      const expressionText = expression.getText(sourceFile);
      if (propertyName === "register"
          && expressionText.endsWith(".serviceWorker.register")) {
        finding(
          node,
          "VF_SINGLE_ESM_WORKER",
          "single-esm cannot register a service worker module",
        );
      }
      if (propertyName === "addModule" && localStringArgument(node)) {
        finding(
          node,
          "VF_SINGLE_ESM_WORKER",
          "single-esm cannot reference a local worklet module",
        );
      }
      if ((expressionText === "fetch"
          || expressionText.endsWith(".fetch")
          || expressionText === "importScripts")
          && localStringArgument(node)) {
        finding(
          node,
          "VF_SINGLE_ESM_RESOURCE",
          "single-esm cannot retain a local runtime resource URL",
        );
      }
    }
    if (ts.isIdentifier(node)
        && node.text === "WebAssembly"
        && identifierIsReference(ts, node)) {
      finding(
        node,
        "VF_SINGLE_ESM_WASM",
        "single-esm cannot depend on an external WebAssembly resource",
      );
    }
    visitChildren(ts, node, visit);
  }
  visit(sourceFile);
  return findings;
}

export function auditParsedSource(ts, sourceFile, profile) {
  const findings = [];
  function visit(node) {
    if (ts.isCallExpression(node)) {
      const dynamicImport = node.expression.kind === ts.SyntaxKind.ImportKeyword;
      const requireCall = ts.isIdentifier(node.expression) && node.expression.text === "require";
      if (dynamicImport || requireCall) {
        const argument = node.arguments[0];
        if (!argument || !isStringLiteralLike(ts, argument)) {
          findings.push(importFinding(
            sourceFile,
            node,
            "VF_IMPORT_DYNAMIC",
            `${dynamicImport ? "dynamic import" : "require"} must use a static string literal`,
          ));
        }
      }
    }
    visitChildren(ts, node, visit);
  }
  visit(sourceFile);
  if (profile === "single-esm") {
    findings.push(...auditSingleEsmConstraints(ts, sourceFile));
  }
  return findings;
}

export function normalizeImportPolicy(raw, packageRoot) {
  const policy = raw && typeof raw === "object" ? raw : {};
  const normalizeOwners = values => Array.isArray(values)
    ? values
      .filter((item) => item && typeof item === "object" && item.path && item.kind && item.id)
      .map((item) => ({
        path: path.resolve(item.path),
        realPath: path.resolve(item.path),
        pluginId: String(item.pluginId || ""),
        packagePath: item.packagePath ? path.resolve(item.packagePath) : "",
        kind: String(item.kind),
        id: String(item.id),
        export: String(item.export ?? "run"),
        role: String(item.role || "entry"),
        completion: String(item.completion || "immediate"),
      }))
      .sort((left, right) => right.path.length - left.path.length)
    : [];
  const owners = normalizeOwners(policy.owners);
  return {
    owners,
    knownOwners: normalizeOwners(policy.knownOwners),
    packageRoot: normalizedRealPath({ sys: null }, packageRoot),
    sourceRoots: (policy.sourceRoots || []).map(value => normalizedRealPath({ sys: null }, value)),
    derivedOwners: new Map(),
    resourceBaseLibs: policy.resourceBaseLibs || {},
    nodeBaseLibs: policy.nodeBaseLibs && typeof policy.nodeBaseLibs === "object"
      ? policy.nodeBaseLibs : {},
    baseLibDependencies: policy.baseLibDependencies && typeof policy.baseLibDependencies === "object"
      ? policy.baseLibDependencies : {},
    allowedExternalPackages: new Set(
      Array.isArray(policy.allowedExternalPackages)
        ? policy.allowedExternalPackages.map(String)
        : [],
    ),
  };
}

export function normalizedRealPath(ts, value) {
  const resolved = path.resolve(value);
  try {
    if (ts.sys?.realpath) return path.resolve(ts.sys.realpath(resolved));
    return path.resolve(realpathSync.native(resolved));
  } catch {
    return resolved;
  }
}

function directOwnerFor(ts, fileName, policy, preferred = null) {
  const candidate = normalizedRealPath(ts, fileName);
  if (preferred) {
    const same = policy.owners.find(owner => owner.kind === preferred.kind
      && owner.id === preferred.id
      && candidate === normalizedRealPath(ts, owner.path));
    if (same) return same;
  }
  for (const owner of policy.owners) {
    const ownerPath = normalizedRealPath(ts, owner.path);
    if (candidate === ownerPath || candidate.startsWith(`${ownerPath}${path.sep}`)) {
      return owner;
    }
  }
  return null;
}

export function ownerFor(ts, fileName, policy) {
  const direct = directOwnerFor(ts, fileName, policy);
  if (direct) return direct;
  return policy.derivedOwners.get(normalizedRealPath(ts, fileName)) || null;
}

// Attribution for per-resource effect analysis; resource permission is checked by root Rules.

export function resolvedImportOwner(ts, fileName, policy, sourceOwner, imported) {
  const candidate = normalizedRealPath(ts, fileName);
  let owners = [...policy.owners, ...policy.knownOwners].filter(owner => candidate === normalizedRealPath(ts, owner.path));
  const bindings = imported.declaration?.importClause?.namedBindings;
  const names = imported.importedName ? new Set([imported.importedName]) : bindings && ts.isNamedImports(bindings)
    ? new Set(bindings.elements.map(item => (item.propertyName || item.name).text)) : new Set();
  const named = owners.filter(owner => names.has(String(owner.export || "").split(".")[0]));
  if (named.length) owners = named;
  const same = owners.find(owner => owner.kind === sourceOwner.kind && owner.id === sourceOwner.id);
  if (same) return same;
  const libraries = sourceOwner.kind === "node" ? policy.nodeBaseLibs[sourceOwner.id] || []
    : sourceOwner.kind === "base_lib" ? policy.baseLibDependencies[sourceOwner.id] || []
    : policy.resourceBaseLibs[`${sourceOwner.kind}:${sourceOwner.id}`] || [];
  const library = owners.find(owner => owner.kind === "base_lib" && libraries.includes(owner.id));
  return library || owners[0] || directOwnerFor(ts, fileName, policy, sourceOwner);
}

function packageName(specifier) {
  if (specifier.startsWith("@")) return specifier.split("/").slice(0, 2).join("/");
  return specifier.split("/")[0];
}

export function importSpecifiers(ts, sourceFile) {
  const imports = [];
  function visit(node) {
    if ((ts.isImportDeclaration(node) || ts.isExportDeclaration(node))
        && node.moduleSpecifier && isStringLiteralLike(ts, node.moduleSpecifier)) {
      imports.push({
        node: node.moduleSpecifier,
        value: node.moduleSpecifier.text,
        declaration: node,
      });
    } else if (ts.isCallExpression(node)) {
      const dynamicImport = node.expression.kind === ts.SyntaxKind.ImportKeyword;
      const requireCall = ts.isIdentifier(node.expression) && node.expression.text === "require";
      const argument = node.arguments[0];
      if ((dynamicImport || requireCall) && argument && isStringLiteralLike(ts, argument)) {
        imports.push({ node: argument, value: argument.text, declaration: node });
      }
    }
    visitChildren(ts, node, visit);
  }
  visit(sourceFile);
  return imports;
}

export function importFinding(sourceFile, node, code, message) {
  const position = sourceFile.getLineAndCharacterOfPosition(node.getStart(sourceFile));
  return {
    code,
    message,
    file: path.resolve(sourceFile.fileName),
    line: position.line + 1,
    column: position.character + 1,
  };
}

export function symbolDeclarationNodes(symbol, project) {
  return (symbol?.declarations || [])
    .map((declaration) =>
      typeof declaration?.resolve === "function"
        ? declaration.resolve(project)
        : declaration
    )
    .filter(Boolean);
}

function fallbackResolveSpecifier(specifier, sourceFileName) {
  if (!specifier.startsWith(".") && !path.isAbsolute(specifier)) {
    try {
      return createRequire(sourceFileName).resolve(specifier);
    } catch {
      return "";
    }
  }
  const base = path.resolve(path.dirname(sourceFileName), specifier);
  const candidates = [base];
  if (base.endsWith(".js")) {
    candidates.push(
      base.slice(0, -3) + ".ts",
      base.slice(0, -3) + ".tsx",
      base.slice(0, -3) + ".mts",
      base.slice(0, -3) + ".cts",
    );
  } else if (!path.extname(base)) {
    for (const extension of [".ts", ".tsx", ".mts", ".cts", ".js", ".mjs", ".cjs"]) {
      candidates.push(base + extension, path.join(base, `index${extension}`));
    }
  }
  return candidates.find((item) => existsSync(item)) || "";
}

export function resolvedImportFile(ts, checker, project, imported, sourceFileName) {
  if (isBuiltin(imported.value)) return "";
  const symbol = checker.getSymbolAtLocation(imported.node);
  const declaration = symbolDeclarationNodes(symbol, project)[0];
  return declaration?.getSourceFile?.().fileName
    || fallbackResolveSpecifier(imported.value, sourceFileName);
}

export function deriveTransitiveOwners(ts, sourceFiles, checker, project, policy) {
  const available = new Map(
    sourceFiles
      .filter((sourceFile) => !sourceFile.isDeclarationFile)
      .map((sourceFile) => [
        normalizedRealPath(ts, sourceFile.fileName),
        sourceFile,
      ]),
  );
  let changed = true;
  while (changed) {
    changed = false;
    for (const [sourcePath, sourceFile] of available) {
      const sourceOwner = directOwnerFor(ts, sourcePath, policy)
        || policy.derivedOwners.get(sourcePath);
      if (!sourceOwner) continue;
      for (const imported of importSpecifiers(ts, sourceFile)) {
        const resolved = resolvedImportFile(
          ts,
          checker,
          project,
          imported,
          sourceFile.fileName,
        );
        if (!resolved) continue;
        const destinationPath = normalizedRealPath(ts, resolved);
        if (!available.has(destinationPath)
            || directOwnerFor(ts, destinationPath, policy)
            || policy.derivedOwners.has(destinationPath)) continue;
        policy.derivedOwners.set(destinationPath, sourceOwner);
        changed = true;
      }
    }
  }
}

function isWithinPath(root, candidate) {
  return candidate === root || candidate.startsWith(`${root}${path.sep}`);
}

export function auditExternalImports(ts, sourceFile, checker, project, policy) {
  const sourceOwner = ownerFor(ts, sourceFile.fileName, policy);
  if (!sourceOwner
      || !["node", "base_lib", "plugin", "plugin_declaration"].includes(sourceOwner.kind)) return [];
  const findings = [];
  const imports = importSpecifiers(ts, sourceFile).flatMap(imported => {
    const bindings = imported.declaration?.importClause?.namedBindings;
    return bindings && ts.isNamedImports(bindings) && bindings.elements.length
      ? bindings.elements.map(item => ({...imported, importedName: (item.propertyName || item.name).text})) : [imported];
  });
  for (const imported of imports) {
    const specifier = imported.value;
    // Explicit Node builtin imports are platform facts.  esbuild decides
    // whether the selected build target can resolve them; they do not affect
    // VibeFlow ownership between nodes/base_lib/plugins/extensions.
    if (isBuiltin(specifier) || specifier === "@vibeflow/plugin") continue;
    const bare = !specifier.startsWith(".") && !path.isAbsolute(specifier);
    const resolvedFileName = resolvedImportFile(
      ts,
      checker,
      project,
      imported,
      sourceFile.fileName,
    );
    if (!resolvedFileName) {
      if (bare && policy.allowedExternalPackages.has(packageName(specifier))) continue;
      findings.push(importFinding(
        sourceFile,
        imported.node,
        "VF_IMPORT_RESOLVE",
        `cannot resolve import '${specifier}' from ${sourceOwner.kind} '${sourceOwner.id}'`,
      ));
      continue;
    }
    const resolvedFile = normalizedRealPath(ts, resolvedFileName);
    if (resolvedFile.includes(`${path.sep}node_modules${path.sep}`)) {
      const dependency = packageName(specifier);
      if (!policy.allowedExternalPackages.has(dependency)) {
        findings.push(importFinding(
          sourceFile,
          imported.node,
          "VF_IMPORT_EXTERNAL",
          `${sourceOwner.kind} '${sourceOwner.id}' imports undeclared external package '${dependency}'`,
        ));
      }
      continue;
    }
  }
  return findings;
}

export function canonicalImportSpecifier(value) {
  return value.startsWith("node:") ? value.slice(5) : value;
}

export function auditRuleImportPolicy(ts, sourceFile, ruleParams) {
  const selected = ruleParams.policy?.imports || {};
  const moduleMatches = (name, choices) => (choices || []).some(
    value => name === canonicalImportSpecifier(value) || name.startsWith(`${canonicalImportSpecifier(value)}/`),
  );
  const findings = [];
  for (const imported of importSpecifiers(ts, sourceFile)) {
    const name = canonicalImportSpecifier(imported.value);
    const root = packageName(name);
    const denied = moduleMatches(name, selected.banned_modules)
      || !moduleMatches(name, selected.allowed_modules)
        && (selected.banned_roots || []).map(canonicalImportSpecifier).includes(root)
        && !(selected.allowed_roots || []).map(canonicalImportSpecifier).includes(root);
    if (denied) findings.push(importFinding(sourceFile, imported.node, "VF_IMPORT_POLICY",
      `selected Rule policy forbids import '${imported.value}'`));
  }
  return findings;
}
