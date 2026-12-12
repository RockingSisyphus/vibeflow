import {sourceCalls} from "./typescript_calls.mjs";
import path from "node:path";
import {ownershipImportStatements} from "./source_ownership.mjs";
import {
  diagnosticText,
  implementationDeclaration,
  isSdkDeclaration,
  unwrapExpression,
  visitChildren,
} from "./typescript_ast.mjs";
import {importSpecifiers, resolvedImportFile, symbolDeclarationNodes} from "./typescript_imports.mjs";

function qualityLineCount(text) {
  if (!text) return 0;
  const lines = text.split(/\r\n|\r|\n/).length;
  return /(?:\r\n|\r|\n)$/.test(text) ? lines - 1 : lines;
}

function qualityPosition(sourceFile, node) {
  const position = sourceFile.getLineAndCharacterOfPosition(node.getStart(sourceFile));
  return { line: position.line + 1, column: position.character + 1 };
}

function qualityIsFunction(ts, node) {
  return Boolean(node.body) && (
    ts.isFunctionDeclaration(node) || ts.isFunctionExpression(node)
    || ts.isArrowFunction(node) || ts.isMethodDeclaration(node)
    || ts.isConstructorDeclaration(node) || ts.isGetAccessorDeclaration(node)
    || ts.isSetAccessorDeclaration(node)
  );
}

function qualityBranch(ts, node) {
  const kind = node.kind;
  if (kind === ts.SyntaxKind.IfStatement
      || kind === ts.SyntaxKind.ForStatement
      || kind === ts.SyntaxKind.ForInStatement
      || kind === ts.SyntaxKind.ForOfStatement
      || kind === ts.SyntaxKind.WhileStatement
      || kind === ts.SyntaxKind.DoStatement
      || kind === ts.SyntaxKind.SwitchStatement
      || kind === ts.SyntaxKind.TryStatement
      || kind === ts.SyntaxKind.ConditionalExpression) return true;
  return kind === ts.SyntaxKind.BinaryExpression && [
    ts.SyntaxKind.AmpersandAmpersandToken,
    ts.SyntaxKind.BarBarToken,
    ts.SyntaxKind.QuestionQuestionToken,
  ].includes(node.operatorToken?.kind);
}

function qualityBranchMetrics(ts, root) {
  let branches = 0;
  let maxDepth = 0;
  function visit(node, depth) {
    const next = depth + (qualityBranch(ts, node) ? 1 : 0);
    if (next > depth) branches += 1;
    maxDepth = Math.max(maxDepth, next);
    visitChildren(ts, node, (child) => visit(child, next));
  }
  visit(root, 0);
  return { branches, maxDepth };
}

function qualityFunctionName(ts, node, sourceFile) {
  if (node.name?.text) return String(node.name.text);
  const parent = node.parent;
  if (parent?.name?.text) return String(parent.name.text);
  const location = qualityPosition(sourceFile, node);
  return `anonymous@${location.line}:${location.column}`;
}

function qualityFingerprint(ts, node) {
  const kinds = [];
  function visit(child) {
    kinds.push(String(child.kind));
    visitChildren(ts, child, visit);
  }
  visit(node.body || node);
  return kinds.join(",");
}

function qualityFunctions(ts, sourceFile) {
  const functions = [];
  let classCount = 0;
  function visit(node, scope) {
    const classNode = ts.isClassDeclaration(node) || ts.isClassExpression(node);
    if (classNode) classCount += 1;
    let nextScope = scope;
    if (qualityIsFunction(ts, node)) {
      const name = qualityFunctionName(ts, node, sourceFile);
      const start = qualityPosition(sourceFile, node).line;
      const end = sourceFile.getLineAndCharacterOfPosition(node.getEnd()).line + 1;
      const complexity = qualityBranchMetrics(ts, node.body);
      functions.push({
        qualname: [...scope, name].join("."),
        line_start: start,
        line_end: end,
        lines: Math.max(1, end - start + 1),
        branches: complexity.branches,
        max_nesting_depth: complexity.maxDepth,
        param_count: node.parameters?.length || 0,
        ast_fingerprint: qualityFingerprint(ts, node),
      });
      nextScope = [...scope, name];
    } else if (classNode) {
      nextScope = [...scope, qualityFunctionName(ts, node, sourceFile)];
    } else if (ts.isVariableDeclaration(node) && node.name?.text && isSdkDeclaration(ts, sourceFile, node.initializer)) {
      nextScope = [...scope, node.name.text];
    }
    visitChildren(ts, node, (child) => visit(child, nextScope));
  }
  visit(sourceFile, []);
  return { functions, classCount };
}

function qualityPublicApiCount(ts, sourceFile) {
  let count = 0;
  for (const statement of sourceFile.statements || []) {
    if (statement.modifiers?.some((item) => item.kind === ts.SyntaxKind.ExportKeyword)) {
      count += 1;
    } else if (ts.isExportDeclaration(statement)) {
      count += statement.exportClause?.elements?.length || 1;
    } else if (ts.isExportAssignment(statement)) {
      count += 1;
    }
  }
  return count;
}

export function qualitySyntaxDiagnostics(ts, program, sourceFile) {
  const diagnostics = program.getSyntacticDiagnostics(sourceFile.fileName);
  return diagnostics.map((item) => {
    const data = diagnosticText(ts, item);
    const offset = item.start ?? item.pos ?? item.range?.start ?? 0;
    const position = sourceFile.getLineAndCharacterOfPosition(
      typeof offset === "number" ? offset : 0,
    );
    return {
      code: "QUALITY.SYNTAX.JAVASCRIPT",
      severity: "error",
      object_type: "file",
      path: path.resolve(sourceFile.fileName),
      line: data.line || position.line + 1,
      column: data.column || position.character + 1,
      message: data.message,
    };
  });
}

function qualityCallGraph(ts, sourceFile, exportName) {
  const functions = new Map();
  const aliases = new Map();
  function register(name, node) {
    if (!name || !node?.body) return;
    functions.set(name, node);
    const leaf = name.split(".").at(-1);
    aliases.set(leaf, aliases.has(leaf) ? null : name);
  }
  function collect(node, owner = "") {
    if (qualityIsFunction(ts, node)) {
      let name = node.name?.text || "";
      const parent = node.parent;
      if (!name && parent?.name?.text) name = parent.name.text;
      if (name) register(owner ? `${owner}.${name}` : name, node);
      if (node.body) visitChildren(ts, node.body, (child) => collect(child, owner));
      return;
    }
    if (ts.isClassDeclaration(node) || ts.isClassExpression(node)) {
      const className = node.name?.text || owner;
      visitChildren(ts, node, (child) => collect(child, className));
      return;
    }
    if (ts.isVariableDeclaration(node) && node.name?.text && node.initializer) {
      const value = isSdkDeclaration(ts, sourceFile, node.initializer) ? node.initializer.arguments[0] : node.initializer;
      if (ts.isObjectLiteralExpression(value)) {
        visitChildren(ts, value, (child) => collect(child, node.name.text));
        return;
      }
    }
    visitChildren(ts, node, (child) => collect(child, owner));
  }
  collect(sourceFile);
  const graph = {};
  for (const [name, node] of functions) {
    const calls = new Set();
    const shadowed = new Set();
    function addBinding(binding) {
      if (ts.isIdentifier(binding)) {
        shadowed.add(binding.text);
      } else if (binding?.elements) {
        for (const element of binding.elements) {
          if (element?.name) addBinding(element.name);
        }
      }
    }
    for (const parameter of node.parameters || []) addBinding(parameter.name);
    function collectShadowed(child) {
      if (child !== node.body && qualityIsFunction(ts, child)) return;
      if (ts.isVariableDeclaration(child) && child.name) {
        if (!child.initializer || !qualityIsFunction(ts, child.initializer)) {
          addBinding(child.name);
        }
      }
      visitChildren(ts, child, collectShadowed);
    }
    collectShadowed(node.body);
    function visit(child) {
      if (child !== node.body && qualityIsFunction(ts, child)) return;
      if (ts.isCallExpression(child)) {
        const expression = child.expression;
        let target = "";
        if (ts.isIdentifier(expression)) {
          target = shadowed.has(expression.text)
            ? "" : (aliases.get(expression.text) || "");
        } else if (ts.isPropertyAccessExpression(expression)) {
          const receiver = expression.expression;
          if (ts.isIdentifier(receiver)) {
            const candidate = `${receiver.text}.${expression.name.text}`;
            target = functions.has(candidate) ? candidate : "";
          } else if (receiver.kind === ts.SyntaxKind.ThisKeyword) {
            const candidate = `${name.split(".")[0]}.${expression.name.text}`;
            target = functions.has(candidate) ? candidate : "";
          }
        }
        if (target) calls.add(target);
      }
      visitChildren(ts, child, visit);
    }
    visit(node.body);
    graph[name] = [...calls].sort();
  }
  // SDK bindings such as task.run can refer to a separately declared function
  // through a shorthand/property. Resolve the same implementation used by the
  // other source checks rather than silently analyzing an empty call graph.
  const implementation = implementationDeclaration(ts, sourceFile, exportName);
  const bound = implementation && [...functions].find(([, node]) =>
    node.kind === implementation.kind && node.getStart(sourceFile) === implementation.getStart(sourceFile)
      && node.getEnd() === implementation.getEnd())?.[0];
  const entry = functions.has(exportName) ? exportName : (bound || aliases.get(exportName) || "");
  return { entry, calls: graph };
}

export function collectQualityFacts(ts, program, checker, project, sourceFiles, request, session) {
  const root = path.resolve(request.qualityRoot || request.packageRoot);
  const selected = new Set(
    (request.qualityFiles || []).map((file) => path.resolve(file)),
  );
  const modules = new Map(
    [...selected].map((file) => [file, path.relative(root, file).split(path.sep).join("/")]),
  );
  const files = [];
  const findings = [];
  const implementations = [];
  for (const sourceFile of sourceFiles) {
    const filePath = path.resolve(sourceFile.fileName);
    if (!selected.has(filePath)) continue;
    const module = modules.get(filePath);
    const text = sourceFile.getFullText();
    const syntax = qualitySyntaxDiagnostics(ts, program, sourceFile);
    findings.push(...syntax.map((item) => ({ ...item, object_id: module })));
    const parsed = syntax.length ? { functions: [], classCount: 0 } : (session?session.metric(session.functions,sourceFile,"",()=>qualityFunctions(ts,sourceFile)):qualityFunctions(ts,sourceFile));
    const complexity = syntax.length ? { branches: 0, maxDepth: 0 } : qualityBranchMetrics(ts, sourceFile);
    const importSites = [];
    if (!syntax.length) {
      for (const imported of importSpecifiers(ts, sourceFile)) {
        const resolved = resolvedImportFile(ts, checker, project, imported, filePath);
        // A bare unresolved package name can look exactly like a root-relative
        // module ID.  Keep its spelling in raw_import, but mark the normalized
        // target as external so Core cannot infer an internal edge from text.
        const target = modules.get(path.resolve(resolved || ""))
          || `external:${imported.value}`;
        const location = qualityPosition(sourceFile, imported.node);
        importSites.push({
          source_module: module,
          imported: target,
          raw_import: imported.value,
          resolved_path: resolved ? path.resolve(resolved) : "",
          symbols: [...(imported.declaration?.importClause?.namedBindings?.elements || imported.declaration?.exportClause?.elements || [])]
            .map(item => (item.propertyName || item.name).text),
          path: module,
          line: location.line,
          column: location.column,
        });
      }
    }
    files.push({
      ...(request.includeCalls && !syntax.length ? sourceCalls(ts,sourceFile,[],name=>{
        const resolved = importSites.find(item=>item.raw_import === name)?.resolved_path;
        return resolved && program.getSourceFile(resolved);
      }) : {}),
      path: module,
      module,
      lines: request.publicNodeView ? text.split(/\r?\n/).filter(line => line.trim()).length : qualityLineCount(text),
      bytes: Buffer.byteLength(request.publicNodeView ? text.split(/\r?\n/).filter(line => line.trim()).join("\n") + "\n" : text, "utf8"),
      function_count: parsed.functions.length,
      class_count: parsed.classCount,
      public_api_count: syntax.length ? 0 : qualityPublicApiCount(ts, sourceFile),
      branch_count: complexity.branches,
      max_nesting_depth: complexity.maxDepth,
      imports: [...new Set(importSites.map((item) => item.imported))].sort(),
      functions: parsed.functions,
      import_sites: importSites,
    });
    for (const item of request.qualityImplementations || []) {
      if (path.resolve(item.path) !== filePath || syntax.length) continue;
      const ownershipImports = ownershipImportStatements(ts,sourceFile,checker,project,{
        implementation:implementationDeclaration(ts,sourceFile,String(item.export ?? "run")),
        declarations:symbolDeclarationNodes,unwrap:unwrapExpression,sdkDeclaration:isSdkDeclaration,
      });
      const lines = statements => [...new Set([...statements].map(node=>qualityPosition(sourceFile,node).line))].sort((a,b)=>a-b);
      implementations.push({
        path: module,
        id: String(item.id || ""),
        kind: String(item.kind || "node"),
        export: String(item.export ?? "run"),
        entry_import_lines:lines(ownershipImports.entry),
        module_initialization_import_lines:lines(ownershipImports.initialization),
        import_lines:lines(new Set([...ownershipImports.entry,...ownershipImports.initialization])),
        ...(session?session.metric(session.callGraphs,sourceFile,String(item.export ?? "run"),()=>qualityCallGraph(ts,sourceFile,String(item.export ?? "run"))):qualityCallGraph(ts,sourceFile,String(item.export ?? "run"))),
      });
    }
  }
  return { files: files.sort((a, b) => a.path.localeCompare(b.path)), findings, implementations };
}
