import path from "node:path";

export function visitChildren(ts, node, visitor) {
  if (node.implementationStatements) {
    for (const statement of node.implementationStatements) visitor(statement);
    return;
  }
  if (typeof ts.forEachChild === "function") ts.forEachChild(node, visitor);
  else node.forEachChild(visitor);
}

export function isKind(ts, node, nativeName, syntaxName) {
  const predicate = ts[nativeName];
  if (typeof predicate === "function") return predicate(node);
  return node?.kind === ts.SyntaxKind[syntaxName];
}

export function isStringLiteralLike(ts, node) {
  return isKind(ts, node, "isStringLiteral", "StringLiteral")
    || isKind(
      ts,
      node,
      "isNoSubstitutionTemplateLiteral",
      "NoSubstitutionTemplateLiteral",
    );
}

export function diagnosticText(ts, diagnostic) {
  if (diagnostic && typeof diagnostic.text === "string") {
    return {
      code: diagnostic.code,
      category: diagnostic.category,
      message: diagnostic.text,
      ...(diagnostic.fileName ? { file: path.resolve(diagnostic.fileName) } : {}),
    };
  }
  const message = ts.flattenDiagnosticMessageText(diagnostic.messageText, "\n");
  if (!diagnostic.file || diagnostic.start === undefined) {
    return { code: diagnostic.code, category: diagnostic.category, message };
  }
  const position = diagnostic.file.getLineAndCharacterOfPosition(diagnostic.start);
  return {
    code: diagnostic.code,
    category: diagnostic.category,
    message,
    file: path.resolve(diagnostic.file.fileName),
    line: position.line + 1,
    column: position.character + 1,
  };
}

export function unwrapExpression(ts, node) {
  let current = node;
  while (current && (
    ts.isParenthesizedExpression(current)
    || ts.isAsExpression(current)
    || isKind(
      ts,
      current,
      "isTypeAssertion",
      "TypeAssertionExpression",
    )
    || ts.isNonNullExpression(current)
    || (ts.isSatisfiesExpression && ts.isSatisfiesExpression(current))
  )) {
    current = current.expression;
  }
  return current;
}

function isObjectFreezeCall(ts, node) {
  const value = unwrapExpression(ts, node);
  return ts.isCallExpression(value)
    && value.arguments.length === 1
    && ts.isPropertyAccessExpression(value.expression)
    && ts.isIdentifier(value.expression.expression)
    && value.expression.expression.text === "Object"
    && value.expression.name.text === "freeze";
}

export function hasComputedPropertyName(ts, node) {
  return Boolean(
    node?.name
    && node.name.kind === ts.SyntaxKind.ComputedPropertyName
  );
}

export function hasDecorator(ts, node) {
  let found = false;
  function visit(current) {
    if (found) return;
    if (current.kind === ts.SyntaxKind.Decorator
        || current.modifiers?.some(
          (modifier) => modifier.kind === ts.SyntaxKind.Decorator
        )) {
      found = true;
      return;
    }
    visitChildren(ts, current, visit);
  }
  visit(node);
  return found;
}

function isSafeHeritageExpression(ts, node) {
  const value = unwrapExpression(ts, node);
  return ts.isIdentifier(value)
    || value.kind === ts.SyntaxKind.NullKeyword;
}

export function isImportSafeClass(ts, node) {
  if (hasDecorator(ts, node)) return false;
  for (const clause of node.heritageClauses || []) {
    for (const type of clause.types || []) {
      if (!isSafeHeritageExpression(ts, type.expression)) return false;
    }
  }
  return node.members.every((member) => {
    if (hasComputedPropertyName(ts, member)) return false;
    if (ts.isClassStaticBlockDeclaration?.(member)) return false;
    const isStatic = member.modifiers?.some(
      (item) => item.kind === ts.SyntaxKind.StaticKeyword
    );
    if (!isStatic) return true;
    return !isKind(
      ts,
      member,
      "isPropertyDeclaration",
      "PropertyDeclaration",
    );
  });
}

function isDeepFrozenLiteral(ts, node) {
  const value = unwrapExpression(ts, node);
  if (isObjectFreezeCall(ts, value)) {
    return isDeepFrozenLiteral(ts, value.arguments[0]);
  }
  if (ts.isArrayLiteralExpression(value)) {
    return value.elements.every((item) => {
      if (ts.isSpreadElement(item)) return false;
      const child = unwrapExpression(ts, item);
      if (ts.isArrayLiteralExpression(child) || ts.isObjectLiteralExpression(child)) {
        return false;
      }
      return isImmutableModuleInitializer(ts, child);
    });
  }
  if (ts.isObjectLiteralExpression(value)) {
    return value.properties.every((item) => {
      if (hasComputedPropertyName(ts, item)) return false;
      if (ts.isPropertyAssignment(item)) {
        const child = unwrapExpression(ts, item.initializer);
        if (ts.isArrayLiteralExpression(child) || ts.isObjectLiteralExpression(child)) {
          return false;
        }
        return isImmutableModuleInitializer(ts, child);
      }
      return ts.isMethodDeclaration(item)
        || ts.isGetAccessorDeclaration(item)
        || ts.isSetAccessorDeclaration(item);
    });
  }
  return false;
}

export function isPureInitializer(ts, node) {
  const value = unwrapExpression(ts, node);
  if (!value) return true;
  node = value;
  if (!node) return true;
  if (ts.isLiteralExpression(node)
      || node.kind === ts.SyntaxKind.TrueKeyword
      || node.kind === ts.SyntaxKind.FalseKeyword
      || node.kind === ts.SyntaxKind.NullKeyword
      || ts.isFunctionExpression(node)
      || ts.isArrowFunction(node)) return true;
  if (ts.isClassExpression(node)) return isImportSafeClass(ts, node);
  if (ts.isIdentifier(node)) {
    return new Set(["undefined", "NaN", "Infinity"]).has(node.text);
  }
  if (ts.isPrefixUnaryExpression(node)) {
    if (node.operator === ts.SyntaxKind.PlusPlusToken
        || node.operator === ts.SyntaxKind.MinusMinusToken
        || node.operator === ts.SyntaxKind.DeleteKeyword) return false;
    return isPureInitializer(ts, node.operand);
  }
  if (ts.isPostfixUnaryExpression(node)) return false;
  if (ts.isBinaryExpression(node)) {
    if (isAssignmentOperator(ts, node.operatorToken.kind)
        || node.operatorToken.kind === ts.SyntaxKind.CommaToken) return false;
    return isPureInitializer(ts, node.left) && isPureInitializer(ts, node.right);
  }
  if (ts.isConditionalExpression(node)) {
    return isPureInitializer(ts, node.condition)
      && isPureInitializer(ts, node.whenTrue)
      && isPureInitializer(ts, node.whenFalse);
  }
  if (ts.isTemplateExpression(node)) {
    return node.templateSpans.every((item) => isPureInitializer(ts, item.expression));
  }
  if (ts.isNoSubstitutionTemplateLiteral(node)) return true;
  return false;
}

export function isSdkDeclaration(ts, sourceFile, value) {
  if (!value || !ts.isCallExpression(value)) return false;
  const expression = value.expression, imports = new Map();
  for (const statement of sourceFile.statements) {
    if (statement.moduleSpecifier?.text !== "@vibeflow/plugin") continue;
    const bindings = statement.importClause?.namedBindings;
    if (bindings?.elements) for (const item of bindings.elements) imports.set(item.name.text, (item.propertyName || item.name).text);
    else if (bindings?.name) imports.set(bindings.name.text, "*");
  }
  const names = new Set(["defineNode", "defineNodeType", "defineEdgeType", "defineFlowKind", "defineRule", "defineRuleset", "definePlugin", "defineDataSchema", "defineBaseLib", "defineResource"]);
  const identified = names.has(imports.get(expression.text)) ||
    (imports.get(expression.expression?.text) === "*" && names.has(expression.name?.text));
  // Constructor arguments remain ordinary expressions. Inline implementations
  // are declarations; calls inside their bodies are checked by their own Rules.
  function data(argument) {
    if (ts.isIdentifier(argument) || ts.isFunctionExpression(argument) || ts.isArrowFunction(argument)) return true;
    if (ts.isArrayLiteralExpression(argument)) return argument.elements.every(data);
    if (ts.isObjectLiteralExpression(argument)) return argument.properties.every(item =>
      ts.isMethodDeclaration(item) || ts.isShorthandPropertyAssignment(item)
      || (ts.isSpreadAssignment(item) && data(item.expression))
      || (ts.isPropertyAssignment(item) && data(item.initializer)));
    return isPureInitializer(ts, argument);
  }
  return identified && value.arguments.every(data);
}

export function implementationDeclaration(ts, sourceFile, exportName, seen = new Set()) {
  if (seen.has(exportName)) return null;
  seen.add(exportName);
  const [name, member] = exportName.split(".");
  for (const statement of sourceFile.statements) {
    if (ts.isFunctionDeclaration(statement) && statement.name?.text === name && !member) return statement;
    if (!ts.isVariableStatement(statement)) continue;
    for (const declaration of statement.declarationList.declarations) {
      if (!ts.isIdentifier(declaration.name) || declaration.name.text !== name || !declaration.initializer) continue;
      let value = declaration.initializer;
      if (member && ts.isCallExpression(value)) {
        const property = declarationProperty(ts, sourceFile, value.arguments[0], member);
        if (property && ts.isShorthandPropertyAssignment(property)) return implementationDeclaration(ts, sourceFile, member, seen);
        value = property?.initializer || property;
      }
      if (value && ts.isIdentifier(value) && value.text !== name) return implementationDeclaration(ts, sourceFile, value.text, seen);
      if (value && ts.isPropertyAccessExpression(value)) return implementationDeclaration(ts, sourceFile, value.getText(sourceFile), seen);
      if (value && (ts.isArrowFunction(value) || ts.isFunctionExpression(value) || ts.isMethodDeclaration(value))) return value;
    }
  }
  return null;
}

function declarationProperty(ts, sourceFile, expression, member, seen = new Set()) {
  if (!expression || seen.has(expression)) return null;
  seen.add(expression);
  if (ts.isIdentifier(expression)) {
    for (const statement of sourceFile.statements) {
      for (const declaration of statement.declarationList?.declarations || []) {
        if (declaration.name?.text === expression.text) return declarationProperty(ts, sourceFile, declaration.initializer, member, seen);
      }
    }
  }
  if (expression.expression && !ts.isCallExpression(expression)) return declarationProperty(ts, sourceFile, expression.expression, member, seen);
  if (ts.isCallExpression(expression)) return declarationProperty(ts, sourceFile, expression.arguments[0], member, seen);
  for (const property of [...(expression.properties || [])].reverse()) {
    if ((property.name?.text || property.name?.getText(sourceFile)) === member) return property;
    if (ts.isSpreadAssignment(property)) {
      const found = declarationProperty(ts, sourceFile, property.expression, member, seen);
      if (found) return found;
    }
  }
  return null;
}

export function identifierIsReference(ts, node) {
  const parent = node.parent;
  if (!parent) return true;
  if ((ts.isPropertyAccessExpression(parent) && parent.name === node)
      || (ts.isPropertyAssignment(parent) && parent.name === node)
      || (ts.isMethodDeclaration(parent) && parent.name === node)
      || (ts.isPropertyDeclaration(parent) && parent.name === node)
      || (ts.isVariableDeclaration(parent) && parent.name === node)
      || (isKind(ts, parent, "isParameterDeclaration", "Parameter") && parent.name === node)
      || ts.isImportSpecifier(parent)
      || ts.isExportSpecifier(parent)
      || ts.isBindingElement(parent)
      || isKind(ts, parent, "isPropertySignatureDeclaration", "PropertySignature")
      || isKind(ts, parent, "isMethodSignatureDeclaration", "MethodSignature")
      || (ts.isTypeQueryNode && ts.isTypeQueryNode(parent))
      || ts.isTypeReferenceNode(parent)) return false;
  return true;
}

export function isAssignmentOperator(ts, kind) {
  return kind >= ts.SyntaxKind.FirstAssignment
    && kind <= ts.SyntaxKind.LastAssignment;
}

export function isImmutableModuleInitializer(ts, node) {
  const value = unwrapExpression(ts, node);
  if (!value) return true;
  if (ts.isArrayLiteralExpression(value) || ts.isObjectLiteralExpression(value)) {
    return false;
  }
  if (isObjectFreezeCall(ts, value)) {
    return isDeepFrozenLiteral(ts, value.arguments[0]);
  }
  return isPureInitializer(ts, value);
}
