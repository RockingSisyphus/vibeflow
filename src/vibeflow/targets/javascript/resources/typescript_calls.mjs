// Source-local value origins. Unknown values stay unknown, including shadowed parameters.
import path from "node:path";
import {isStringLiteralLike, unwrapExpression, visitChildren} from "./typescript_ast.mjs";

function member(base, key) {
  if (!base || !key || base.literal !== undefined) return null;
  if (base.fields) return base.fields[key] || null;
  return {...base, chain: [...base.chain, key]};
}

function bind(ts, name, value, env) {
  if (ts.isIdentifier(name)) env.set(name.text, value);
  else if (ts.isObjectBindingPattern(name)) {
    for (const part of name.elements) {
      bind(ts, part.name, part.dotDotDotToken || part.initializer ? null
        : member(value, (part.propertyName || part.name).text), env);
    }
  }
}

function origin(ts, expression, env, depth = 0) {
  const node = unwrapExpression(ts, expression);
  if (!node || depth > 12) return null;
  const read = child => origin(ts, child, env, depth + 1);
  if (ts.isArrowFunction(node) || ts.isFunctionExpression(node)) {
    const name = node.parent?.name?.text;
    return name ? {chain:[name]} : null;
  }
  if (ts.isIdentifier(node)) return env.has(node.text) ? env.get(node.text) : {chain:[node.text]};
  if (isStringLiteralLike(ts, node)) return {literal:node.text};
  if (ts.isPropertyAccessExpression(node)) return member(read(node.expression), node.name.text);
  if (ts.isElementAccessExpression(node) && isStringLiteralLike(ts, node.argumentExpression))
    return member(read(node.expression), node.argumentExpression.text);
  if (ts.isObjectLiteralExpression(node)) {
    const fields = Object.create(null);
    for (const prop of node.properties) {
      if (!prop.name?.text) return null;
      fields[prop.name.text] = read(prop.initializer || prop.name);
    }
    return {fields};
  }
  return null;
}

function requestFacts(args) {
  const request = args[0]?.fields;
  const workflow = request?.workflow?.fields;
  const options = args[1];
  const target = {};
  for (const key of ["root","path","entry"]) {
    if (workflow?.[key]?.literal) target[key] = workflow[key].literal;
  }
  return {target, workflow_fields:workflow ? Object.keys(workflow) : null, launch:request?.launch?.fields?.kind?.literal,
    entry:options?.fields?.entry?.literal, dynamic_entry:args.length > 1
      && (!options?.fields || ("entry" in options.fields && !options.fields.entry?.literal))};
}

function importNames(ts, file, env) {
  const redirects = [];
  for (const statement of file.statements) {
    const module = statement.moduleSpecifier?.text;
    if (ts.isExportDeclaration(statement) && module) {
      for (const item of statement.exportClause?.elements || [])
        redirects.push({module, name:item.name.text, exported:(item.propertyName || item.name).text});
    }
    if (!ts.isImportDeclaration(statement) || statement.importClause?.isTypeOnly) continue;
    const clause = statement.importClause, named = clause?.namedBindings;
    if (clause?.name) env.set(clause.name.text,{module,chain:["default"]});
    if (named?.name) env.set(named.name.text,{module,chain:[]});
    for (const item of named?.elements || []) {
      if (!item.isTypeOnly) env.set(item.name.text,{module,chain:[(item.propertyName || item.name).text]});
    }
  }
  return redirects;
}

function forwarded(ts, node) {
  let outer = node;
  while (outer.parent && (ts.isAwaitExpression(outer.parent) || ts.isParenthesizedExpression(outer.parent)
    || ts.isAsExpression(outer.parent) || ts.isPropertyAssignment(outer.parent)
    || ts.isObjectLiteralExpression(outer.parent))) outer = outer.parent;
  if (ts.isReturnStatement(outer.parent) || ts.isArrowFunction(outer.parent)) return true;
  if (!ts.isVariableDeclaration(outer.parent)) return false;
  const key = outer.parent.name.text, body = outer.parent.parent.parent.parent;
  return body.statements?.some(stmt=>{
    if (!ts.isReturnStatement(stmt) || !stmt.expression) return false;
    const result = origin(ts,stmt.expression,new Map());
    return [result,...Object.values(result?.fields || {})].some(v=>v?.chain?.length===1 && v.chain[0]===key);
  }) || false;
}

export function sourceCalls(ts, file, implementations = [], resolveModule = () => null) {
  const sites = [], env = new Map();
  const redirects = importNames(ts, file, env);
  const entries = new Set(implementations);
  function visit(node, scope, caller, entry, statements) {
    if (node.body && node.parameters) {
      const local = new Map(scope);
      const name = node.name?.text || node.parent?.name?.text;
      const root = entries.has(node);
      node.parameters.forEach((parameter, i) => bind(ts, parameter.name,
        root && i < 3 ? {chain:[], role:["inputs","params","context"][i]} : null, local));
      const symbol = ts.isMethodDeclaration(node) && ts.isClassDeclaration(node.parent)
        ? caller + "." + name : name || (root ? "run" : caller);
      visit(node.body, local, symbol, root, node.body.statements?.length ?? 1);
      return;
    }
    if (ts.isBlock(node)) scope = new Map(scope);
    if (ts.isVariableDeclaration(node)) {
      const value = node.initializer && origin(ts,node.initializer,scope);
      bind(ts, node.name, value, scope);
    }
    if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.EqualsToken
        && ts.isIdentifier(node.left)) scope.set(node.left.text, null);
    if (ts.isCallExpression(node)) {
      const value = origin(ts, node.expression, scope);
      const {line,character} = file.getLineAndCharacterOfPosition(node.getStart(file));
      const chain = value?.chain || [];
      const role = value?.role || "";
      const args = node.arguments.map(arg=>origin(ts,arg,scope));
      const callbacks = [];
      for (const [key, field] of Object.entries(args[0]?.fields || {})) {
        const values = field?.fields ? Object.entries(field.fields).map(([k,v])=>[key+"."+k,v]) : [[key,field]];
        for (const [input,value] of values) {
          if (value?.chain?.length === 1 && !value.role)
            callbacks.push({key:input, symbol:value.chain[0], module:value.module});
        }
      }
      sites.push({path:path.resolve(file.fileName),line:line+1,column:character+1,caller,
        chain, origin:role || (value?.module ? "import" : "local"),
        module:value?.module, implementation:entry, statements, forwarded:role==="inputs" && forwarded(ts,node), callbacks, ...requestFacts(args)});
    }
    if (ts.isClassDeclaration(node)) caller = node.name?.text || caller;
    visitChildren(ts,node,child=>visit(child,scope,caller,entry,statements));
  }
  for (const stmt of file.statements) visit(stmt,env,"<module>",false,0);
  const modules = new Map();
  for (const site of sites) {
    if (!site.module || !["runWorkflow","runWorkflowAsync"].includes(site.chain[0])) continue;
    if (!modules.has(site.module)) {
      const imported = resolveModule(site.module);
      const names = new Set();
      for (const stmt of imported?.statements || []) {
        if (ts.isExportDeclaration(stmt)) {
          for (const spec of stmt.exportClause?.elements || []) names.add(spec.name.text);
        } else if (stmt.modifiers?.some(mod=>mod.kind===ts.SyntaxKind.ExportKeyword)) {
          if (stmt.name) names.add(stmt.name.text);
          for (const d of stmt.declarationList?.declarations || []) names.add(d.name.text);
        }
      }
      modules.set(site.module, names);
    }
    const names = modules.get(site.module);
    site.workflow_module = names.has("workflowDescriptor") && names.has(site.chain[0]);
  }
  return {sites,redirects};
}
