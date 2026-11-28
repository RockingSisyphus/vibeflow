import path from "node:path";
import {
  hasComputedPropertyName,
  hasDecorator,
  identifierIsReference,
  implementationDeclaration,
  isAssignmentOperator,
  isImmutableModuleInitializer,
  isImportSafeClass,
  isKind,
  isPureInitializer,
  isSdkDeclaration,
  isStringLiteralLike,
  unwrapExpression,
  visitChildren,
} from "./typescript_ast.mjs";
import {
  canonicalImportSpecifier,
  importFinding,
  importSpecifiers,
  normalizedRealPath,
  ownerFor,
  resolvedImportFile,
  resolvedImportOwner,
  symbolDeclarationNodes,
} from "./typescript_imports.mjs";

function hasLocalImplementation(ts, checker, project, sourceFile, node) {
  const symbol = checker.getSymbolAtLocation(node);
  return symbolDeclarationNodes(symbol, project).some(declaration => {
    const declarationFile = declaration.getSourceFile();
    return !declarationFile.isDeclarationFile
      && normalizedRealPath(ts, declarationFile.fileName) === normalizedRealPath(ts, sourceFile.fileName);
  });
}

function isStateInitializer(ts, node) {
  const value = unwrapExpression(ts, node);
  if (!value) return true;
  if (ts.isArrayLiteralExpression(value)) {
    return value.elements.every(item => !ts.isSpreadElement(item) && isStateInitializer(ts, item));
  }
  if (ts.isObjectLiteralExpression(value)) {
    return value.properties.every(item => !hasComputedPropertyName(ts, item)
      && (ts.isPropertyAssignment(item) && isStateInitializer(ts, item.initializer)
          || ts.isMethodDeclaration(item) || ts.isGetAccessorDeclaration(item) || ts.isSetAccessorDeclaration(item)));
  }
  return isPureInitializer(ts, value);
}

function importDeclarationHasRuntimeBindings(ts, statement) {
  const clause = statement.importClause;
  if (!clause || clause.isTypeOnly) return Boolean(clause?.isTypeOnly);
  if (clause.name) return true;
  const bindings = clause.namedBindings;
  if (!bindings) return false;
  if (isKind(ts, bindings, "isNamespaceImport", "NamespaceImport")) {
    return true;
  }
  if (isKind(ts, bindings, "isNamedImports", "NamedImports")) {
    return bindings.elements.length > 0;
  }
  return false;
}

export function auditTopLevelPurity(ts, sourceFile, policy, ruleParams = {}) {
  const owner = ownerFor(ts, sourceFile.fileName, policy);
  if (!owner
      || !["node", "base_lib", "plugin", "plugin_declaration"].includes(owner.kind)) return [];
  const findings = [];
  if (hasDecorator(ts, sourceFile)) {
    findings.push(importFinding(
      sourceFile,
      sourceFile,
      "VF_IMPORT_SIDE_EFFECT",
      `${owner.kind} '${owner.id}' cannot use decorators`,
    ));
  }
  for (const statement of sourceFile.statements) {
    let allowed = (ts.isImportDeclaration(statement)
        && importDeclarationHasRuntimeBindings(ts, statement))
      || ts.isImportEqualsDeclaration(statement)
      || ts.isExportDeclaration(statement)
      || ts.isFunctionDeclaration(statement)
      || ts.isInterfaceDeclaration(statement)
      || ts.isTypeAliasDeclaration(statement)
      || ts.isEmptyStatement(statement);
    if (ts.isClassDeclaration(statement)) {
      allowed = isImportSafeClass(ts, statement);
    } else if (ts.isVariableStatement(statement)) {
      const immutable = Boolean(statement.declarationList.flags & ts.NodeFlags.Const);
      allowed = (immutable || ruleParams.effect_scope === "global_state") && statement.declarationList.declarations.every(
        (declaration) => isSdkDeclaration(ts, sourceFile, declaration.initializer)
          || isImmutableModuleInitializer(ts, declaration.initializer)
          || ruleParams.effect_scope === "global_state" && isStateInitializer(ts, declaration.initializer),
      );
    } else if (ts.isExportAssignment(statement)) {
      allowed = isImmutableModuleInitializer(ts, statement.expression)
        || ruleParams.effect_scope === "global_state" && isStateInitializer(ts, statement.expression);
    } else if (ts.isExpressionStatement(statement)
        && isStringLiteralLike(ts, statement.expression)) {
      allowed = true;
    }
    if (!allowed) {
      findings.push(importFinding(
        sourceFile,
        statement,
        "VF_IMPORT_SIDE_EFFECT",
        `${owner.kind} '${owner.id}' has forbidden top-level executable or mutable state`,
      ));
    }
  }
  return findings;
}

export function implementationScope(ts, sourceFile, checker, project, policy, symbolOnly = false, selectedExport = "") {
  const owner = ownerFor(ts, sourceFile.fileName, policy);
  const exportName = selectedExport || owner?.export;
  if (!exportName || (!symbolOnly && !exportName.includes("."))) return sourceFile;
  const implementation = implementationDeclaration(ts, sourceFile, exportName);
  if (!implementation) return sourceFile;
  const moduleVariables = sourceFile.statements.filter(statement => ts.isVariableStatement(statement)
    && statement.declarationList.declarations.every(declaration => {
      const value = unwrapExpression(ts, declaration.initializer);
      return !value || (!isSdkDeclaration(ts, sourceFile, value)
        && !ts.isFunctionExpression(value) && !ts.isArrowFunction(value));
    }));
  const reachable = new Set([implementation]), pending = [implementation, ...moduleVariables], referencedImports = new Set(), importedNames = new Map();
  while (pending.length) {
    const current = pending.pop();
    function visit(node) {
      if (ts.isIdentifier(node) && identifierIsReference(ts, node)) {
        for (const declaration of symbolDeclarationNodes(checker.getSymbolAtLocation(node), project)) {
          if (declaration.getSourceFile() !== sourceFile) continue;
          let statement = declaration;
          while (statement.parent && statement.parent !== sourceFile) statement = statement.parent;
          if (ts.isImportDeclaration(statement) || ts.isImportEqualsDeclaration(statement)) {
            referencedImports.add(statement);
            const names = importedNames.get(statement) || new Set();
            if (ts.isImportSpecifier(declaration)) names.add((declaration.propertyName || declaration.name).text);
            else if (ts.isNamespaceImport(declaration)) {
              const access = node.parent;
              const name = ts.isPropertyAccessExpression(access) && access.expression === node ? access.name.text
                : ts.isElementAccessExpression(access) && access.expression === node && isStringLiteralLike(ts, access.argumentExpression)
                  ? access.argumentExpression.text : "*";
              names.add(name);
            } else if (ts.isImportClause(declaration)) names.add("default");
            else names.add("*");
            importedNames.set(statement, names);
          }
          let callable = declaration;
          if (ts.isVariableDeclaration(callable)) callable = unwrapExpression(ts, callable.initializer);
          if (!callable || ![ts.isFunctionDeclaration, ts.isFunctionExpression, ts.isArrowFunction, ts.isClassDeclaration].some(test => test(callable))) continue;
          if (!reachable.has(callable)) {reachable.add(callable); pending.push(callable);}
        }
      }
      visitChildren(ts, node, visit);
    }
    visit(current);
  }
  const globals = sourceFile.statements.filter(statement => {
    if (ts.isImportDeclaration(statement)) {
      const clause = statement.importClause;
      if (!clause) return true;
      return referencedImports.has(statement);
    }
    if (ts.isImportEqualsDeclaration(statement)) return referencedImports.has(statement);
    return moduleVariables.includes(statement);
  });
  // Preserve the original nodes and positions; only traversal is scoped to the
  // selected implementation and its local callable references.
  const statements = [...globals, ...reachable];
  return Object.create(sourceFile, {
    statements: {value: statements, enumerable: true},
    implementationStatements: {value: statements},
    implementationImportNames: {value: importedNames},
  });
}

export function implementationEffectScopes(ts, sourceFiles, checker, project, policy, rootFiles) {
  const available = new Map(sourceFiles.map(file => [normalizedRealPath(ts, file.fileName), file]));
  const scopes = new Map(), seen = new Set(), pending = [];
  function enqueue(file, owner, exportName = "") {
    if (!file || file.isDeclarationFile || !owner) return;
    const key = JSON.stringify([normalizedRealPath(ts, file.fileName), owner.kind, owner.id, exportName || owner.export]);
    if (seen.has(key)) return;
    seen.add(key);
    pending.push({file, owner, exportName});
  }
  // Roots are this Rule subject's declared entry and explicit support files.
  // Its real helper calls retain these params; unrelated SDK factory imports do
  // not inherit them merely because they share the frozen declaration closure.
  for (const file of sourceFiles) {
    if (rootFiles.has(path.resolve(file.fileName))) enqueue(file, ownerFor(ts, file.fileName, policy));
  }
  while (pending.length) {
    const {file, owner, exportName} = pending.pop();
    const ownedPolicy = {...policy, owners: [owner, ...policy.owners.filter(item => item !== owner)]};
    const scope = implementationScope(ts, file, checker, project, ownedPolicy, true, exportName);
    const key = normalizedRealPath(ts, file.fileName);
    const entries = scopes.get(key) || [];
    entries.push({scope, policy: ownedPolicy});
    scopes.set(key, entries);
    for (const imported of importSpecifiers(ts, scope)) {
      if (imported.declaration?.importClause?.isTypeOnly) continue;
      const resolved = resolvedImportFile(ts, checker, project, imported, file.fileName);
      const destinationFile = available.get(normalizedRealPath(ts, resolved || ""));
      if (!destinationFile) continue;
      const bindings = imported.declaration?.importClause?.namedBindings;
      const selectedNames = scope.implementationImportNames?.get(imported.declaration);
      const imports = bindings && ts.isNamedImports(bindings)
        ? bindings.elements.filter(item => !item.isTypeOnly && (!selectedNames || selectedNames.has("*")
            || selectedNames.has((item.propertyName || item.name).text)))
          .map(item => ({...imported, importedName: (item.propertyName || item.name).text}))
        : [...(selectedNames || new Set(["*"]))].map(name => ({...imported, importedName: name}));
      for (const dependency of imports) {
        const destination = resolvedImportOwner(ts, resolved, ownedPolicy, owner, dependency);
        const name = dependency.importedName;
        const selectedExport = name && destination?.export?.split(".")[0] !== name ? name : "";
        enqueue(destinationFile, destination, selectedExport);
      }
    }
  }
  return scopes;
}

export function publicSourceViews(ts, sourceFiles, checker, project, policy, rootFiles, subjectId) {
  const selected = new Set(), pending = [], imports = new Set(), inherited = new Map();
  const available = new Set(sourceFiles.filter(file => !file.isDeclarationFile
    && !file.fileName.includes(`${path.sep}node_modules${path.sep}`)));
  function top(declaration) {
    let node = declaration;
    while (node.parent && node.parent.kind !== ts.SyntaxKind.SourceFile) node = node.parent;
    if (ts.isVariableStatement(node)) {
      let current = declaration;
      while (current.parent && current.parent !== node.declarationList) current = current.parent;
      if (ts.isVariableDeclaration(current)) return current;
    }
    return node;
  }
  function enqueue(declaration, implementation = false) {
    if (!declaration || declaration.kind === ts.SyntaxKind.SourceFile || !available.has(declaration.getSourceFile())) return;
    const statement = top(declaration), file = statement.getSourceFile();
    const names = [statement.name?.text];
    const owned = policy.owners.some(owner => owner.kind === "node" && owner.id === subjectId
      && path.resolve(owner.path) === path.resolve(file.fileName) && names.includes(owner.export?.split(".")[0]));
    const foreign = !owned && (policy.owners.some(owner => owner.kind === "node" && owner.id !== subjectId
        && path.resolve(owner.path) === path.resolve(file.fileName) && names.includes(owner.export?.split(".")[0]))
      || ts.isVariableDeclaration(statement) && isSdkDeclaration(ts, file, statement.initializer));
    if (foreign) {
      if (!implementation || !ts.isVariableDeclaration(statement) || !ts.isCallExpression(statement.initializer)) return;
      const object = statement.initializer.arguments[0];
      const property = object?.properties?.find(property => property === declaration || property.initializer === declaration);
      if (!property) return;
      const members = inherited.get(statement) || new Set();
      if (members.has(property)) return;
      members.add(property); inherited.set(statement, members);
      selected.add(statement); pending.push(property);
      return;
    }
    if (selected.has(statement)) return;
    selected.add(statement); pending.push(statement);
  }
  for (const file of sourceFiles) {
    if (!rootFiles.has(path.resolve(file.fileName))) continue;
    const owners = policy.owners.filter(owner => owner.kind === "node" && owner.id === subjectId
      && path.resolve(owner.path) === path.resolve(file.fileName));
    for (const owner of owners) {
      const implementation = implementationDeclaration(ts, file, owner.export || "run")
        || file.statements.find(item => item.name?.text === owner.export);
      enqueue(implementation, true);
    }
  }
  while (pending.length) {
    const statement = pending.pop();
    function visit(node) {
      if (ts.isIdentifier(node)) {
        const symbol = checker.getSymbolAtLocation(node);
        for (const declaration of symbolDeclarationNodes(symbol, project)) {
          if (declaration.getSourceFile() === statement.getSourceFile()) {
            const candidate = top(declaration);
            if (ts.isImportDeclaration(candidate) || ts.isImportEqualsDeclaration(candidate)) imports.add(candidate);
            else enqueue(declaration);
          }
        }
        if (symbol && checker.getAliasedSymbol) {
          try { for (const declaration of symbolDeclarationNodes(checker.getAliasedSymbol(symbol), project)) enqueue(declaration); }
          catch {}
        }
        // Properties of namespace imports and inherited implementations have
        // their own resolved declarations, even when the local alias does not.
        if (ts.isPropertyAccessExpression(node.parent) && node.parent.name === node) {
          for (const declaration of symbolDeclarationNodes(symbol, project)) enqueue(declaration);
        }
      }
      visitChildren(ts, node, visit);
    }
    visit(statement);
  }
  for (const statement of imports) selected.add(statement);
  return sourceFiles.filter(file => [...selected].some(node => node.getSourceFile() === file)).map(file => {
    const nodes = [...selected].filter(node => node.getSourceFile() === file);
    const projected = [];
    const spans = [];
    for (const node of nodes) {
      if (ts.isVariableDeclaration(node) && ts.isVariableStatement(node.parent?.parent)) continue;
      projected.push(node); spans.push([node.getStart(file, true), node.getEnd()]);
    }
    for (const statement of file.statements.filter(node => ts.isVariableStatement(node))) {
      const originals = statement.declarationList.declarations.filter(node => selected.has(node));
      const declarations = originals.map(node => {
        const members = inherited.get(node);
        if (!members) return node;
        const initializer = node.initializer, object = initializer.arguments[0];
        return Object.create(node, {initializer:{value:Object.create(initializer, {
          arguments:{value:[Object.create(object, {properties:{value:[...members]}})]}})}});
      });
      if (!declarations.length) continue;
      projected.push(Object.create(statement,{declarationList:{value:Object.create(statement.declarationList,{declarations:{value:declarations}})}}));
      spans.push([statement.getStart(file,true),statement.declarationList.declarations[0].getStart(file)]);
      for (const declaration of originals) {
        const members = inherited.get(declaration);
        if (!members) { spans.push([declaration.getStart(file), declaration.getEnd()]); continue; }
        const object = declaration.initializer.arguments[0];
        spans.push([declaration.getStart(file), object.getStart(file) + 1], [object.getEnd() - 1, declaration.getEnd()]);
        for (const property of members) spans.push([property.getStart(file), property.getEnd()]);
      }
      for (let index = 1; index < declarations.length; index++) {
        const comma = file.text.indexOf(",", declarations[index - 1].getEnd());
        spans.push([comma, comma + 1]);
      }
      if (file.text[statement.getEnd()-1] === ";") spans.push([statement.getEnd()-1,statement.getEnd()]);
    }
    const visible = new Uint8Array(file.text.length);
    for (const [start, end] of spans) visible.fill(1, start, end);
    const text = file.text.slice(0, Math.max(...spans.map(span => span[1]))).split("").map((char, index) => visible[index] || char === "\n" || char === "\r" ? char : " ").join("");
    const value = {path: path.resolve(file.fileName), text: text + "\n", owner: subjectId};
    Object.defineProperty(value,"parsed",{value:Object.create(file,{text:{value:value.text},statements:{value:projected},parseDiagnostics:{value:[]}})});
    return value;
  });
}

export function auditModuleRegExpState(ts, sourceFile, policy, ruleParams = {}) {
  const owner = ownerFor(ts, sourceFile.fileName, policy);
  if (ruleParams.effect_scope === "global_state" || !owner
      || !["node", "base_lib", "plugin"].includes(owner.kind)) return [];
  const findings = [];

  function isFunctionBoundary(node) {
    return ts.isFunctionDeclaration(node)
      || ts.isFunctionExpression(node)
      || ts.isArrowFunction(node)
      || ts.isMethodDeclaration(node)
      || ts.isGetAccessorDeclaration(node)
      || ts.isSetAccessorDeclaration(node)
      || isKind(
        ts,
        node,
        "isConstructorDeclaration",
        "Constructor",
      );
  }

  function inspect(node) {
    if (!node || isFunctionBoundary(node)) return;
    if (node.kind === ts.SyntaxKind.RegularExpressionLiteral) {
      const source = node.getText(sourceFile);
      const match = /\/([dgimsuvy]*)$/.exec(source);
      const flags = match?.[1] || "";
      if (flags.includes("g") || flags.includes("y")) {
        findings.push(importFinding(
          sourceFile,
          node,
          "VF_MODULE_STATE",
          `${owner.kind} '${owner.id}' cannot retain a global or sticky RegExp at module scope because test/exec mutates lastIndex across workflow calls`,
        ));
      }
      return;
    }
    visitChildren(ts, node, inspect);
  }

  for (const statement of sourceFile.statements) {
    if (ts.isVariableStatement(statement)) {
      for (const declaration of statement.declarationList.declarations) {
        inspect(declaration.initializer);
      }
    } else if (ts.isExportAssignment(statement)) {
      inspect(statement.expression);
    }
  }
  return findings;
}

export function auditModuleStateWrites(ts, sourceFile, checker, project, policy, ruleParams = {}) {
  const owner = ownerFor(ts, sourceFile.fileName, policy);
  if (!owner
      || !["node", "base_lib", "plugin"].includes(owner.kind)) return [];
  const moduleBindings = new Set();
  const aliases = new Set();
  const builtinPrototypeAliases = new Set();
  const builtinObjectAliases = new Set();
  const namespaceAliases = new Map();
  const namespaceGlobals = new Set(["globalThis", "global", "window", "self"]);
  const builtinConstructors = new Set([
    "Object", "Function", "Array", "Number", "String", "Boolean", "BigInt",
    "Symbol", "Date", "RegExp", "Error", "EvalError", "RangeError",
    "ReferenceError", "SyntaxError", "TypeError", "URIError", "Map", "Set",
    "WeakMap", "WeakSet", "Promise", "ArrayBuffer", "SharedArrayBuffer",
    "DataView", "Int8Array", "Uint8Array", "Uint8ClampedArray", "Int16Array",
    "Uint16Array", "Int32Array", "Uint32Array", "Float32Array",
    "Float64Array", "BigInt64Array", "BigUint64Array", "WeakRef",
    "FinalizationRegistry", "URL", "URLSearchParams",
  ]);
  const builtinObjects = new Set([
    ...builtinConstructors,
    "Math", "JSON", "Reflect", "Atomics", "Intl", "WebAssembly",
    "globalThis", "global", "window", "self", "process",
  ]);
  const hostMembers = new Set(["process", "console", "fetch", "XMLHttpRequest", "WebSocket", "EventSource",
    "document", "localStorage", "sessionStorage", "indexedDB", "caches", "navigator", "location",
    "Worker", "SharedWorker", "performance", "crypto", "webcrypto"]);
  const findings = [];

  function addBindingName(name) {
    if (!name) return;
    if (ts.isIdentifier(name)) {
      const symbol = checker.getSymbolAtLocation(name);
      if (symbol) moduleBindings.add(symbol);
      return;
    }
    if (ts.isObjectBindingPattern(name) || ts.isArrayBindingPattern(name)) {
      for (const element of name.elements || []) {
        if (element?.name) addBindingName(element.name);
      }
    }
  }

  for (const statement of sourceFile.statements) {
    if (ts.isFunctionDeclaration(statement)
        || ts.isClassDeclaration(statement)
        || ts.isEnumDeclaration?.(statement)) {
      addBindingName(statement.name);
    } else if (ts.isVariableStatement(statement)) {
      for (const declaration of statement.declarationList.declarations) {
        addBindingName(declaration.name);
      }
    } else if (ts.isImportDeclaration(statement)) {
      const clause = statement.importClause;
      addBindingName(clause?.name);
      const bindings = clause?.namedBindings;
      if (bindings && ts.isNamespaceImport(bindings)) {
        addBindingName(bindings.name);
      } else if (bindings && ts.isNamedImports(bindings)) {
        for (const element of bindings.elements) addBindingName(element.name);
      }
    } else if (ts.isImportEqualsDeclaration(statement)) {
      addBindingName(statement.name);
    }
  }
  for (const symbol of moduleBindings) aliases.add(symbol);

  function rootSymbol(node) {
    let value = unwrapExpression(ts, node);
    while (value && (
      ts.isPropertyAccessExpression(value)
      || ts.isElementAccessExpression(value)
    )) {
      value = unwrapExpression(ts, value.expression);
    }
    if (!value || !ts.isIdentifier(value)) return null;
    return checker.getSymbolAtLocation(value) || null;
  }

  function staticMemberName(node) {
    if (ts.isPropertyAccessExpression(node)) return node.name.text;
    if (!ts.isElementAccessExpression(node)) return null;
    const argument = unwrapExpression(ts, node.argumentExpression);
    return argument && isStringLiteralLike(ts, argument) ? argument.text : null;
  }

  function isUnshadowedNamedGlobal(node, names) {
    const value = unwrapExpression(ts, node);
    return Boolean(
      value
      && ts.isIdentifier(value)
      && names.has(value.text)
      && !hasLocalImplementation(ts, checker, project, sourceFile, value)
    );
  }

  function namespaceReference(node) {
    const value = unwrapExpression(ts, node);
    if (!value) return null;
    if (ts.isPropertyAccessExpression(value) || ts.isElementAccessExpression(value)) {
      const parent = namespaceReference(value.expression);
      return parent ? [...parent, staticMemberName(value)] : null;
    }
    if (!ts.isIdentifier(value)) return null;
    return namespaceAliases.get(checker.getSymbolAtLocation(value))
      || (isUnshadowedNamedGlobal(value, namespaceGlobals) ? [] : null);
  }

  function permittedNamespaceState(node) {
    const members = namespaceReference(node);
    return ["global_state", "python_io"].includes(ruleParams.effect_scope)
      && members?.length && members[0] !== null
      && !builtinObjects.has(members[0]) && !hostMembers.has(members[0])
      && !members.some(name => name === "prototype" || name === "__proto__");
  }

  function isBuiltinPrototypeSource(node) {
    const value = unwrapExpression(ts, node);
    if (!value) return false;
    if (ts.isIdentifier(value)) {
      return builtinPrototypeAliases.has(checker.getSymbolAtLocation(value));
    }
    return (
      (ts.isPropertyAccessExpression(value) || ts.isElementAccessExpression(value))
      && staticMemberName(value) === "prototype"
      && isUnshadowedNamedGlobal(value.expression, builtinConstructors)
    );
  }

  function isBuiltinObjectSource(node) {
    const value = unwrapExpression(ts, node);
    if (!value) return false;
    if (namespaceReference(value)) return !permittedNamespaceState(value);
    if (!ts.isIdentifier(value)) return false;
    const symbol = checker.getSymbolAtLocation(value);
    return builtinObjectAliases.has(symbol)
      || isUnshadowedNamedGlobal(value, builtinObjects);
  }

  function writesBuiltinPrototype(node) {
    let value = unwrapExpression(ts, node);
    while (value) {
      if (isBuiltinPrototypeSource(value)) return true;
      if (!ts.isPropertyAccessExpression(value)
          && !ts.isElementAccessExpression(value)) return false;
      value = unwrapExpression(ts, value.expression);
    }
    return false;
  }

  function writesBuiltinObject(node) {
    let value = unwrapExpression(ts, node);
    if (!value) return false;
    if (permittedNamespaceState(value)) return false;
    if (ts.isIdentifier(value)) {
      return isUnshadowedNamedGlobal(value, builtinObjects);
    }
    if (!ts.isPropertyAccessExpression(value)
        && !ts.isElementAccessExpression(value)) return false;
    while (ts.isPropertyAccessExpression(value)
        || ts.isElementAccessExpression(value)) {
      value = unwrapExpression(ts, value.expression);
    }
    return isBuiltinObjectSource(value);
  }

  let changed = true;
  while (changed) {
    changed = false;
    function collect(node) {
      if (ts.isVariableDeclaration(node)
          && ts.isIdentifier(node.name)
          && node.initializer) {
        const source = rootSymbol(node.initializer);
        const destination = checker.getSymbolAtLocation(node.name);
        const namespace = namespaceReference(node.initializer);
        if (namespace && destination && !namespaceAliases.has(destination)) {
          namespaceAliases.set(destination, namespace);
          changed = true;
        }
        if (source && aliases.has(source)) {
          if (destination && !aliases.has(destination)) {
            aliases.add(destination);
            changed = true;
          }
        }
        if (isBuiltinPrototypeSource(node.initializer)
            && destination
            && !builtinPrototypeAliases.has(destination)) {
          builtinPrototypeAliases.add(destination);
          changed = true;
        }
        if (isBuiltinObjectSource(node.initializer)
            && destination
            && !builtinObjectAliases.has(destination)) {
          builtinObjectAliases.add(destination);
          changed = true;
        }
      } else if (ts.isBinaryExpression(node)
          && node.operatorToken.kind === ts.SyntaxKind.EqualsToken
          && ts.isIdentifier(unwrapExpression(ts, node.left))
          && isBuiltinPrototypeSource(node.right)) {
        const destination = checker.getSymbolAtLocation(
          unwrapExpression(ts, node.left),
        );
        if (destination && !builtinPrototypeAliases.has(destination)) {
          builtinPrototypeAliases.add(destination);
          changed = true;
        }
      } else if (ts.isBinaryExpression(node)
          && node.operatorToken.kind === ts.SyntaxKind.EqualsToken
          && ts.isIdentifier(unwrapExpression(ts, node.left))
          && isBuiltinObjectSource(node.right)) {
        const destination = checker.getSymbolAtLocation(
          unwrapExpression(ts, node.left),
        );
        if (destination && !builtinObjectAliases.has(destination)) {
          builtinObjectAliases.add(destination);
          changed = true;
        }
      }
      visitChildren(ts, node, collect);
    }
    collect(sourceFile);
  }

  function report(node) {
    if (ruleParams.effect_scope === "global_state") return;
    findings.push(importFinding(
      sourceFile,
      node,
      "VF_MODULE_STATE",
      `${owner.kind} '${owner.id}' cannot mutate module-scoped state across workflow calls`,
    ));
  }

  function reportBuiltinPrototype(node) {
    findings.push(importFinding(
      sourceFile,
      node,
      "VF_MODULE_STATE",
      `${owner.kind} '${owner.id}' cannot mutate a shared JavaScript builtin prototype across workflow calls`,
    ));
  }

  function reportBuiltinObject(node) {
    findings.push(importFinding(
      sourceFile,
      node,
      "VF_MODULE_STATE",
      `${owner.kind} '${owner.id}' cannot mutate a shared JavaScript builtin object across workflow calls`,
    ));
  }

  function writesAlias(node) {
    const symbol = rootSymbol(node);
    return Boolean(symbol && aliases.has(symbol));
  }

  function visit(node) {
    if (ts.isBinaryExpression(node)
        && isAssignmentOperator(ts, node.operatorToken.kind)) {
      if (writesBuiltinPrototype(node.left)) {
        reportBuiltinPrototype(node.left);
      } else if (writesBuiltinObject(node.left)) {
        reportBuiltinObject(node.left);
      } else if (writesAlias(node.left)) report(node.left);
    } else if (isKind(
      ts,
      node,
      "isDeleteExpression",
      "DeleteExpression",
    )) {
      if (writesBuiltinPrototype(node.expression)) {
        reportBuiltinPrototype(node.expression);
      } else if (writesBuiltinObject(node.expression)) {
        reportBuiltinObject(node.expression);
      } else if (writesAlias(node.expression)) report(node.expression);
    } else if ((ts.isPrefixUnaryExpression(node)
        || ts.isPostfixUnaryExpression(node))
        && new Set([
          ts.SyntaxKind.PlusPlusToken,
          ts.SyntaxKind.MinusMinusToken,
          ts.SyntaxKind.DeleteKeyword,
        ]).has(node.operator)) {
      if (writesBuiltinPrototype(node.operand)) {
        reportBuiltinPrototype(node.operand);
      } else if (writesBuiltinObject(node.operand)) {
        reportBuiltinObject(node.operand);
      } else if (writesAlias(node.operand)) report(node.operand);
    } else if (ts.isCallExpression(node)
        && (ts.isPropertyAccessExpression(node.expression)
          || ts.isElementAccessExpression(node.expression))) {
      const receiver = node.expression.expression;
      const operation = staticMemberName(node.expression);
      const firstArgument = node.arguments[0];
      const mutatesFirstArgument = (
        (isUnshadowedNamedGlobal(receiver, new Set(["Object"]))
          && new Set([
            "assign",
            "defineProperty",
            "defineProperties",
            "setPrototypeOf",
            "freeze",
            "seal",
            "preventExtensions",
          ]).has(operation))
        || (isUnshadowedNamedGlobal(receiver, new Set(["Reflect"]))
          && new Set([
            "set",
            "deleteProperty",
            "defineProperty",
            "setPrototypeOf",
          ]).has(operation))
      );
      if (mutatesFirstArgument && firstArgument) {
        if (writesBuiltinPrototype(firstArgument)) {
          reportBuiltinPrototype(firstArgument);
        } else if (writesBuiltinObject(firstArgument)
            || isBuiltinObjectSource(firstArgument)) {
          reportBuiltinObject(firstArgument);
        } else if (writesAlias(firstArgument)) report(firstArgument);
      }
    }
    visitChildren(ts, node, visit);
  }
  visit(sourceFile);
  return findings;
}

export function auditHostIo(ts, sourceFile, checker, project, policy, ruleParams = {}) {
  const owner = ownerFor(ts, sourceFile.fileName, policy);
  if (!owner || !["node", "base_lib", "plugin"].includes(owner.kind)) return [];
  const scope = ruleParams.effect_scope || "none";
  const code = owner.kind === "plugin" ? "VF_PLUGIN_HOST_IO" : "VF_BASE_LIB_HOST_IO";
  const namespaceGlobals = new Set(["window", "self", "global", "globalThis"]);
  const terminalMembers = new Set(["stdin", "stdout", "stderr", "argv"]);
  const terminalConsole = new Set(["log", "info", "warn", "error", "debug", "dir", "dirxml", "table", "trace", "assert", "clear", "group", "groupCollapsed", "groupEnd"]);
  const hardProcessMembers = new Set(["abort", "exit", "kill", "chdir", "setuid", "setgid", "seteuid", "setegid", "setgroups", "umask"]);
  const targetGlobals = new Set([
    "fetch", "XMLHttpRequest", "WebSocket", "EventSource", "document",
    "window", "self", "global", "globalThis", "localStorage",
    "sessionStorage", "indexedDB", "caches", "navigator", "location",
    "process", "console",
    "Worker", "SharedWorker", "crypto", "webcrypto",
  ]);
  const localComputationGlobals = new Set(["Date", "performance", "Math"]);
  const hostIoModules = new Set([
    "child_process", "cluster", "dgram", "dns", "fs", "http", "https",
    "net", "tls", "worker_threads",
  ]);
  const findings = [];
  const importedPrimitives = new Map();

  function isUnshadowedGlobal(node, names) {
    return ts.isIdentifier(node)
      && names.has(node.text)
      && !hasLocalImplementation(ts, checker, project, sourceFile, node);
  }

  function memberName(node) {
    if (ts.isPropertyAccessExpression(node)) return node.name.text;
    if (!ts.isElementAccessExpression(node)) return null;
    const argument = unwrapExpression(ts, node.argumentExpression);
    return argument && isStringLiteralLike(ts, argument) ? argument.text : null;
  }

  function directMemberAccess(root) {
    let current = root;
    while (current.parent
        && unwrapExpression(ts, current.parent) === unwrapExpression(ts, current)) {
      current = current.parent;
    }
    const parent = current.parent;
    if (!parent
        || (!ts.isPropertyAccessExpression(parent)
          && !ts.isElementAccessExpression(parent))) return null;
    return unwrapExpression(ts, parent.expression) === unwrapExpression(ts, current)
      ? parent
      : null;
  }

  function reportHostGlobal(node, name) {
    findings.push(importFinding(
      sourceFile,
      node,
      code,
      `${owner.kind} '${owner.id}' cannot access host global '${name}' under effect_scope '${scope}'; use an explicitly permitted effect`,
    ));
  }

  for (const imported of importSpecifiers(ts, sourceFile)) {
    const moduleName = canonicalImportSpecifier(imported.value);
    const rootName = moduleName.split("/", 1)[0];
    const bindings = imported.declaration?.importClause?.namedBindings;
    if (rootName === "process" || rootName === "console") {
      const remember = (node, members = []) => {
        const symbol = node && checker.getSymbolAtLocation(node);
        if (symbol) importedPrimitives.set(symbol, {primitive: rootName, members});
      };
      remember(imported.declaration?.importClause?.name);
      if (bindings && ts.isNamespaceImport(bindings)) remember(bindings.name);
      if (bindings && ts.isNamedImports(bindings)) {
        for (const item of bindings.elements) remember(item.name, [(item.propertyName || item.name).text]);
      }
    }
    const terminalProcessImport = rootName === "process" && scope === "terminal"
      && bindings && ts.isNamedImports(bindings)
      && bindings.elements.every(item => terminalMembers.has((item.propertyName || item.name).text));
    if ((hostIoModules.has(rootName) || rootName === "process" || rootName === "console")
        && scope !== "python_io" && !terminalProcessImport && !(rootName === "console" && scope === "terminal")) {
      findings.push(importFinding(
        sourceFile,
        imported.node,
        code,
        `${owner.kind} '${owner.id}' cannot import host IO module '${imported.value}' under effect_scope '${scope}'`,
      ));
    }
  }

  function primitiveReference(expression) {
    const value = unwrapExpression(ts, expression);
    if (!value) return null;
    if (ts.isPropertyAccessExpression(value) || ts.isElementAccessExpression(value)) {
      const parent = primitiveReference(value.expression);
      return parent ? {...parent, members: [...parent.members, memberName(value)]} : null;
    }
    if (!ts.isIdentifier(value)) return null;
    const alias = importedPrimitives.get(checker.getSymbolAtLocation(value));
    if (alias) return alias;
    return isUnshadowedGlobal(value, targetGlobals) ? {primitive:value.text, members:[]} : null;
  }

  // Follow static primitive aliases by symbol, so permissions and hard process
  // restrictions survive ordinary local bindings without relying on their names.
  let aliasesChanged = true;
  while (aliasesChanged) {
    aliasesChanged = false;
    function collect(node) {
      if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer) {
        const symbol = checker.getSymbolAtLocation(node.name);
        const primitive = primitiveReference(node.initializer);
        if (symbol && primitive && !importedPrimitives.has(symbol)) {
          importedPrimitives.set(symbol, primitive);
          aliasesChanged = true;
        }
      }
      visitChildren(ts, node, collect);
    }
    collect(sourceFile);
  }

  function visit(node) {
    if (ts.isIdentifier(node) && identifierIsReference(ts, node)) {
      const imported = importedPrimitives.get(checker.getSymbolAtLocation(node));
      let primitive = imported?.primitive || node.text;
      const members = [...(imported?.members || [])];
      let current = node;
      for (let member = directMemberAccess(current); member; member = directMemberAccess(current)) {
        members.push(memberName(member));
        current = member;
      }
      const recognized = imported || isUnshadowedGlobal(node, targetGlobals);
      if (recognized) {
        const namespace = namespaceGlobals.has(primitive);
        if (namespace) primitive = members.shift();
        const name = members[0];
        if (localComputationGlobals.has(primitive)
            || (["crypto", "webcrypto"].includes(primitive) && ["getRandomValues", "randomUUID"].includes(name))) {
          // Reading time and using native math/random primitives does not grant Host I/O.
        } else if (!primitive || !targetGlobals.has(primitive)) {
          // A static custom slot is native host/resource state. The namespace
          // value itself is a harmless read for general I/O; dynamic selection
          // stays bounded, and builtin/prototype writes are checked separately.
          const customState = namespace && primitive && !members.includes("prototype") && !members.includes("__proto__");
          if (!(namespace && scope === "python_io" && primitive == null && members.length === 0)
              && !(customState && ["python_io", "global_state"].includes(scope))) reportHostGlobal(node, node.text);
        } else if (primitive === "process" && hardProcessMembers.has(name)) {
          reportHostGlobal(node, `process.${name}`);
        } else if (scope !== "python_io"
            && !(scope === "terminal" && primitive === "console" && terminalConsole.has(name))
            && !(scope === "terminal" && primitive === "process" && terminalMembers.has(name))) {
          reportHostGlobal(node, [primitive, ...members].filter(Boolean).join("."));
        }
      }
    }
    visitChildren(ts, node, visit);
  }
  visit(sourceFile);
  return findings;
}
