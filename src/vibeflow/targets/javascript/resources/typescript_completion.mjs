import {implementationDeclaration, unwrapExpression, visitChildren} from "./typescript_ast.mjs";
import {importFinding, ownerFor, symbolDeclarationNodes} from "./typescript_imports.mjs";

function containsFinallyCall(ts, root, matches) {
  let found = false;
  function visit(node, inFinally) {
    if (found) return;
    if (ts.isTryStatement(node)) {
      if (node.finallyBlock) visit(node.finallyBlock, true);
      visit(node.tryBlock, inFinally);
      if (node.catchClause) visit(node.catchClause, inFinally);
      return;
    }
    if (inFinally && ts.isCallExpression(node) && matches(node)) {
      found = true;
      return;
    }
    visitChildren(ts, node, child => visit(child, inFinally));
  }
  visit(root, false);
  return found;
}

function hasModifier(ts, node, kind) {
  return Boolean(node?.modifiers?.some((modifier) => modifier.kind === kind));
}

function callableReturnType(ts, checker, declaration) {
  const type = checker.getTypeAtLocation(declaration.name || declaration);
  const [signature] = type ? checker.getSignaturesOfType(type, ts.SignatureKind.Call) : [];
  return signature ? checker.getReturnTypeOfSignature(signature) : null;
}

export function promiseLikeType(ts, checker, type, location) {
  const then = type && checker.getPropertyOfType(type, "then");
  if (!then) return false;
  const thenType = checker.getTypeOfSymbolAtLocation(then, location);
  return checker.getSignaturesOfType(thenType, ts.SignatureKind.Call).length > 0;
}

function mayBePromiseLikeType(ts, checker, type, location) {
  const variants = type?.isUnionType() ? type.getTypes() : [type];
  return variants.some(variant => promiseLikeType(ts, checker, variant, location));
}

function isPromiseChain(ts, checker, expression) {
  if (!ts.isPropertyAccessExpression(expression) || !["then", "catch", "finally"].includes(expression.name.text)) {
    return false;
  }
  const receiver = expression.expression;
  return promiseLikeType(ts, checker, checker.getTypeAtLocation(receiver), receiver);
}

export function auditCompletionAndPromiseOwnership(ts, sourceFile, checker, policy, project) {
  const owner = ownerFor(ts, sourceFile.fileName, policy);
  if (!owner || owner.role === "support" || !["node", "plugin"].includes(owner.kind)) return [];
  const declaration = implementationDeclaration(ts, sourceFile, owner.export);
  if (!declaration) return [];
  const findings = [];
  const completion = owner.completion || "immediate";
  const subject = owner.kind === "plugin" ? `plugin '${owner.id}' factory` : `node '${owner.id}'`;
  const declaredAsync = hasModifier(ts, declaration, ts.SyntaxKind.AsyncKeyword);
  const returnType = callableReturnType(ts, checker, declaration);
  const returnsPromise = mayBePromiseLikeType(ts, checker, returnType, declaration);
  if (completion === "immediate" && (declaredAsync || returnsPromise)) {
    const returned = returnType ? checker.typeToString(returnType) : "a Promise";
    findings.push(importFinding(
      sourceFile,
      declaration,
      "VF_COMPLETION_IMMEDIATE_PROMISE",
      `${subject} declares immediate completion but '${owner.export}' is async or returns ${returned}`,
    ));
  }
  if (owner.kind !== "plugin"
      && completion === "suspend" && !declaredAsync && !returnsPromise) {
    findings.push(importFinding(
      sourceFile,
      declaration,
      "VF_COMPLETION_SUSPEND_NON_PROMISE",
      `${subject} declares suspend completion but '${owner.export}' does not return a Promise`,
    ));
  }
  if (owner.kind === "plugin") {
    if (declaredAsync || returnsPromise) {
      findings.push(importFinding(
        sourceFile,
        declaration,
        "VF_PLUGIN_FACTORY",
        `plugin '${owner.id}' createPlugin factory must be synchronous`,
      ));
    }
    function pluginVisit(node) {
      if (node !== declaration
          && (ts.isFunctionDeclaration(node)
            || ts.isFunctionExpression(node)
            || ts.isArrowFunction(node)
            || ts.isMethodDeclaration(node))) {
        const asyncHook = hasModifier(ts, node, ts.SyntaxKind.AsyncKeyword);
        const hookReturnsPromise = mayBePromiseLikeType(ts, checker, callableReturnType(ts, checker, node), node);
        if (completion === "immediate" && (asyncHook || hookReturnsPromise)) {
          findings.push(importFinding(
            sourceFile,
            node,
            "VF_COMPLETION_IMMEDIATE_PROMISE",
            `immediate plugin '${owner.id}' cannot declare Promise-returning hooks`,
          ));
        }
      }
      if (ts.isCallExpression(node)) {
        const expression = node.expression;
        const name = ts.isIdentifier(expression)
          ? expression.text
          : ts.isPropertyAccessExpression(expression)
            ? expression.name.text
            : "";
        if (new Set([
          "addEventListener", "eventOn", "on", "once", "setInterval", "setTimeout",
        ]).has(name)) {
          findings.push(importFinding(
            sourceFile,
            node,
            "VF_PLUGIN_LONG_LIVED_LISTENER",
            `runtime plugin '${owner.id}' cannot register long-lived listeners or timers; express the resource lifecycle in explicit workflow nodes`,
          ));
        }
        const promiseChain = isPromiseChain(ts, checker, expression);
        if (promiseChain && ts.isExpressionStatement(node.parent)) {
          findings.push(importFinding(
            sourceFile,
            node,
            "VF_PLUGIN_PROMISE_UNOWNED",
            `plugin '${owner.id}' cannot discard Promise work`,
          ));
        }
      }
      if (ts.isVoidExpression(node)) {
        const discardedPromise = mayBePromiseLikeType(ts, checker, checker.getTypeAtLocation(node.expression), node.expression);
        if (discardedPromise) {
          findings.push(importFinding(
            sourceFile,
            node,
            "VF_PLUGIN_PROMISE_UNOWNED",
            `plugin '${owner.id}' cannot discard Promise work with void`,
          ));
        }
      }
      visitChildren(ts, node, pluginVisit);
    }
    pluginVisit(declaration);
    return findings;
  }

  function callName(node) {
    if (!ts.isCallExpression(node)) return "";
    const expression = node.expression;
    if (ts.isIdentifier(expression)) return expression.text;
    if (ts.isPropertyAccessExpression(expression)) return expression.name.text;
    return "";
  }

  function nativeTimerName(expression, seen = new Set()) {
    if (!expression || seen.has(expression)) return "";
    seen.add(expression);
    let symbol=checker.getSymbolAtLocation(ts.isPropertyAccessExpression(expression) ? expression.name : expression);
    if(symbol && (symbol.flags & ts.SymbolFlags.Alias))symbol=checker.getAliasedSymbol(symbol);
    for (const item of symbolDeclarationNodes(symbol,project)) {
      const file=item.getSourceFile().fileName.replaceAll("\\", "/");
      if (/\/lib\.[^/]+\.d\.ts$/.test(file) || file.includes("/node_modules/@types/node/")) {
        return item.name?.text || "";
      }
      if ((ts.isVariableDeclaration(item) || ts.isPropertyAssignment(item)) && item.initializer) {
        const original=nativeTimerName(unwrapExpression(ts,item.initializer),seen);
        if(original)return original;
      }
    }
    return "";
  }
  function timerClearedInFinally(call, clearName) {
    const assignment=call.parent;
    const variable=ts.isVariableDeclaration(assignment) ? assignment.name :
      ts.isBinaryExpression(assignment) && assignment.operatorToken.kind===ts.SyntaxKind.EqualsToken ? assignment.left : null;
    if(!variable)return false;
    function sameHandle(left,right) {
      left=unwrapExpression(ts,left);right=unwrapExpression(ts,right);
      if(!left || !right)return false;
      if(ts.isIdentifier(left) && ts.isIdentifier(right))return checker.getSymbolAtLocation(left)===checker.getSymbolAtLocation(right);
      if(ts.isPropertyAccessExpression(left) && ts.isPropertyAccessExpression(right))
        return left.name.text===right.name.text && sameHandle(left.expression,right.expression);
      return left.kind===ts.SyntaxKind.ThisKeyword && right.kind===ts.SyntaxKind.ThisKeyword;
    }
    return containsFinallyCall(ts, declaration, node => nativeTimerName(node.expression) === clearName
      && node.arguments.length > 0 && sameHandle(node.arguments[0], variable));
  }
  const contextParameter = declaration.parameters?.[2]?.name;
  const contextSymbol = contextParameter && checker.getSymbolAtLocation(contextParameter);
  function listenerReleased(call) {
    const receiver = ts.isPropertyAccessExpression(call.expression) ? call.expression.expression : null;
    // The invocation signal is aborted when this Node actually exits. A once
    // abort listener therefore belongs to the invocation, including success.
    if (receiver && ts.isPropertyAccessExpression(unwrapExpression(ts,receiver)) && unwrapExpression(ts,receiver).name.text === "signal"
        && checker.getSymbolAtLocation(unwrapExpression(ts,receiver).expression) === contextSymbol
        && call.arguments[0]?.text === "abort"
        && call.arguments[2]?.getText(sourceFile).match(/once\s*:\s*true/)) return true;
    const same = (left, right) => left && right && left.getText(sourceFile) === right.getText(sourceFile);
    return containsFinallyCall(ts, declaration, item =>
      ["removeEventListener", "off", "removeListener"].includes(nativeTimerName(item.expression))
      && (receiver
        ? ts.isPropertyAccessExpression(item.expression) && same(item.expression.expression, receiver)
        : ts.isIdentifier(item.expression))
      && same(item.arguments[0], call.arguments[0])
      && same(item.arguments[1], call.arguments[1]));
  }
  function auditPromiseResources(creation) {
    if(nativeTimerName(creation.expression)!=='Promise')return;
    const executor=creation.arguments?.[0];
    if(!executor || !(ts.isArrowFunction(executor)||ts.isFunctionExpression(executor)))return;
    const owned=ts.isAwaitExpression(creation.parent)||ts.isReturnStatement(creation.parent);
    function scan(item) {
      if(item!==executor && (ts.isArrowFunction(item)||ts.isFunctionExpression(item)||ts.isFunctionDeclaration(item)))return;
      if(ts.isCallExpression(item)) {
        const resource=nativeTimerName(item.expression);
        if(resource==='setInterval' || resource==='setTimeout' && !owned) {
          if(!timerClearedInFinally(item,resource==='setTimeout'?'clearTimeout':'clearInterval'))
            findings.push(importFinding(sourceFile,item,'VF_NODE_RESOURCE_UNOWNED',`node '${owner.id}' must own and release its timer`));
        }
        if(['addEventListener','on','once','addListener'].includes(resource) && !listenerReleased(item))
          findings.push(importFinding(sourceFile,item,'VF_NODE_RESOURCE_UNOWNED',`node '${owner.id}' must release its event listener in finally`));
      }
      visitChildren(ts,item,scan);
    }
    scan(executor);
  }
  function visit(node) {
    if (ts.isPropertyAccessExpression(node) && node.name.text === "tasks"
        && contextSymbol
        && checker.getSymbolAtLocation(node.expression) === contextSymbol) {
      findings.push(importFinding(sourceFile, node, "VF_TASK_CONTROL_FORBIDDEN",
        `node '${owner.id}' must use explicit graph edges; task controllers were removed`));
    }
    if (node !== declaration
        && (ts.isFunctionDeclaration(node)
          || ts.isFunctionExpression(node)
          || ts.isArrowFunction(node)
          || ts.isMethodDeclaration(node))) {
      return;
    }
    if (ts.isVoidExpression(node)) {
      const discardedPromise = mayBePromiseLikeType(ts, checker, checker.getTypeAtLocation(node.expression), node.expression);
      if (discardedPromise) {
        findings.push(importFinding(
          sourceFile,
          node,
          "VF_PROMISE_UNOWNED",
          `node '${owner.id}' cannot discard Promise work with void`,
        ));
      }
    }
    if (ts.isCallExpression(node)) {
      const name = callName(node);
      const timer = nativeTimerName(node.expression);
      if (["addEventListener", "on", "once", "addListener"].includes(timer) && !listenerReleased(node)) {
        findings.push(importFinding(sourceFile, node, "VF_NODE_RESOURCE_UNOWNED",
          `node '${owner.id}' must release its event listener in finally`));
      }
      if (["setTimeout", "setInterval"].includes(timer)
          && !timerClearedInFinally(node, timer === "setTimeout" ? "clearTimeout" : "clearInterval")) {
        findings.push(importFinding(sourceFile, node, "VF_NODE_RESOURCE_UNOWNED",
          `node '${owner.id}' must await its timer or release its handle in finally`));
      }
      const callReturnsPromise = mayBePromiseLikeType(ts, checker, checker.getTypeAtLocation(node), node);
      const promiseChain = isPromiseChain(ts, checker, node.expression);
      if (promiseChain && !callReturnsPromise && ts.isExpressionStatement(node.parent)) {
        findings.push(importFinding(
          sourceFile,
          node,
          "VF_PROMISE_UNOWNED",
          `node '${owner.id}' cannot start an unowned Promise chain`,
        ));
      }
      if ((completion === "immediate" && (callReturnsPromise || promiseChain))
          || (callReturnsPromise && ts.isExpressionStatement(node.parent))) {
        findings.push(importFinding(
          sourceFile,
          node,
          completion === "immediate"
            ? "VF_COMPLETION_IMMEDIATE_PROMISE"
            : "VF_PROMISE_UNOWNED",
          completion === "immediate"
            ? `immediate node '${owner.id}' cannot call Promise-returning code`
            : `node '${owner.id}' cannot discard Promise-returning work`,
        ));
      }
    }
    if (ts.isNewExpression(node)) auditPromiseResources(node);
    if (completion !== "immediate" && ts.isNewExpression(node)
        && ts.isExpressionStatement(node.parent)) {
      const type = checker.getTypeAtLocation(node);
      if (mayBePromiseLikeType(ts, checker, type, node))
        findings.push(importFinding(sourceFile,node,"VF_PROMISE_UNOWNED",
          `node '${owner.id}' cannot discard constructed Promise work`));
    }
    if (completion === "immediate"
        && (ts.isAwaitExpression(node)
          || (ts.isNewExpression(node)
            && node.expression.getText(sourceFile) === "Promise"))) {
      findings.push(importFinding(
        sourceFile,
        node,
        "VF_COMPLETION_IMMEDIATE_PROMISE",
        `immediate node '${owner.id}' cannot await or construct Promise work`,
      ));
    }
    visitChildren(ts, node, visit);
  }
  visit(declaration);
  return findings;
}
