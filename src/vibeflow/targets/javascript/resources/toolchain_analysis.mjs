import {sourceCalls} from "./typescript_calls.mjs";
import path from "node:path";
import {analysisProgram} from "./analysis_program.mjs";
import {sdkTypes} from "./sdk_loader.mjs";
import {diagnosticText, implementationDeclaration, isSdkDeclaration, unwrapExpression} from "./typescript_ast.mjs";
import {
  auditExternalImports,
  auditParsedSource,
  auditRuleImportPolicy,
  auditSingleEsmConstraints,
  deriveTransitiveOwners,
  importSpecifiers,
  normalizedRealPath,
  normalizeImportPolicy,
  ownerFor,
  resolvedImportFile,
} from "./typescript_imports.mjs";
import {collectQualityFacts, qualitySyntaxDiagnostics} from "./typescript_quality.mjs";
import {auditCompletionAndPromiseOwnership, promiseLikeType} from "./typescript_completion.mjs";
import {fail} from "./toolchain_errors.mjs";
import {
  auditHostIo,
  auditModuleRegExpState,
  auditModuleStateWrites,
  auditTopLevelPurity,
  implementationEffectScopes,
  implementationScope,
  publicSourceViews,
} from "./typescript_rules.mjs";

function checkFlowRuntimeExports(ts, checker, program, bindings, asynchronous) {
  const knownTypes = type => (type.isUnionType() ? type.getTypes() : [type])
    .filter(item => !(item.flags & (ts.TypeFlags.Any | ts.TypeFlags.Unknown | ts.TypeFlags.Never)));
  const callSignatures = type => checker.getSignaturesOfType(type, ts.SignatureKind.Call);
  const returnType = signature => checker.getReturnTypeOfSignature(signature);
  for (const {module, export: name, scope} of bindings) {
    const source = program.getSourceFile(path.resolve(module));
    let type = source && checker.getTypeAtLocation(source);
    for (const member of name.split(".")) {
      const symbol = type && checker.getPropertyOfType(type, member);
      type = symbol && checker.getTypeOfSymbolAtLocation(symbol, source);
    }
    const signatures = type ? callSignatures(type) : [];
    if (!signatures.length) {
      fail("VF_AOT_FLOW_RUNTIME", `FlowKind runtime '${module}' must export a callable '${name}'`);
    }
    if (!scope) continue;
    const label = `FlowKind scope '${name}' in '${module}'`;
    for (const signature of signatures) {
      for (const result of knownTypes(returnType(signature))) {
        const cleanup = callSignatures(result);
        if (!cleanup.length) fail("VF_AOT_FLOW_RUNTIME", `${label} must return a cleanup function`);
        if (!asynchronous && cleanup.some(item => promiseLikeType(ts, checker, returnType(item), source))) {
          fail("VF_AOT_FLOW_RUNTIME", `${label} requires synchronous cleanup for a sync workflow`);
        }
      }
    }
  }
}

export async function auditContracts(ts, request, {
  extraFiles = [], checkDiagnostics = true, qualityOnly = false, session,
} = {}) {
  const files = [...new Set([...(request.typecheckFiles || []), ...(request.qualityFiles || []), ...extraFiles])]
    .map((item) => path.resolve(item));
  const contractFiles = new Set(
    (request.contractCheckFiles || []).map((item) => path.resolve(item)),
  );
  const findings = [];
  const jsonCompilerOptions = {
    paths: {"@vibeflow/plugin": [sdkTypes]},
    allowJs: true,
    checkJs: true,
    noEmit: true,
    strict: true,
    noImplicitAny: true,
    noUncheckedIndexedAccess: true,
    exactOptionalPropertyTypes: true,
    skipLibCheck: true,
    target: "ES2022",
    module: "ESNext",
    moduleResolution: "Bundler",
    resolveJsonModule: true,
    allowImportingTsExtensions: true,
    // A target-neutral quality pass needs type facts from both common host
    // families so ownership checks can prove that browser-only calls such as
    // fetch() return Promise values.  These libraries are facts for the
    // VibeFlow ownership analysis only: ordinary TypeScript diagnostics are
    // still restricted to generated ABI contract files below.
    lib: request.target === "node"
      ? ["ES2022"]
      : ["ES2022", "DOM", "DOM.Iterable"],
  };
  const state=await analysisProgram(ts,request,files,jsonCompilerOptions,session);
  const {program,checker,project,sourceFiles}=state;
  try {
    const diagnostics=checkDiagnostics?sourceFiles.filter(item=>contractFiles.has(path.resolve(item.fileName)))
      .flatMap(item => [
        ...program.getSyntacticDiagnostics(item.fileName),
        ...program.getBindDiagnostics(item.fileName),
        ...program.getSemanticDiagnostics(item.fileName),
      ]).map(item => diagnosticText(ts, item)) : [];
    if (qualityOnly) {
      return collectQualityFacts(ts, program, checker, project, sourceFiles, request, session);
    }
    checkFlowRuntimeExports(ts, checker, program, request.flowRuntimeExports || [], request.flowRuntimeAsyncCleanup);
    const policy = normalizeImportPolicy(
      request.importPolicy,
      request.packageRoot,
    );
    const selectedOwners = policy.owners.filter(owner => owner.id === request.ruleSubjectId && owner.kind === request.ruleSubjectKind);
    policy.owners = [...selectedOwners, ...policy.owners.filter(owner => !selectedOwners.includes(owner))];
    deriveTransitiveOwners(
      ts,
      sourceFiles,
      checker,
      project,
      policy,
    );
    const rootFiles = new Set(files.map((item) => path.resolve(item)));
    const topics = new Set(request.ruleTopics || []);
    const ruleParams = request.ruleParams || {};
    const effectScopes = [...topics].some(topic => ["module_state", "host_io", "effect_imports"].includes(topic))
      ? implementationEffectScopes(ts, sourceFiles, checker, project, policy, rootFiles) : new Map();
    for (const sourceFile of sourceFiles) {
      if (sourceFile.isDeclarationFile && sourceFile.fileName.includes(`${path.sep}node_modules${path.sep}`)) continue;
      const owned = ownerFor(ts, sourceFile.fileName, policy);
      if (!owned && !rootFiles.has(path.resolve(sourceFile.fileName))) continue;
      if (!sourceFile.isDeclarationFile) findings.push(...qualitySyntaxDiagnostics(ts, program, sourceFile)
        .map(item => ({...item, file:item.path})));
      const implementationFile = implementationScope(ts, sourceFile, checker, project, policy);
      if (request.profile === "single-esm") findings.push(...auditSingleEsmConstraints(ts, sourceFile));
      if (topics.has("imports")) {
        findings.push(...auditParsedSource(ts, sourceFile, ""));

        findings.push(...auditRuleImportPolicy(ts, sourceFile, ruleParams));
      }
      if (topics.has("architecture")) findings.push(...auditExternalImports(ts, implementationFile, checker, project, policy));
      if (sourceFile.isDeclarationFile) continue;
      if (topics.has("purity")) findings.push(...auditTopLevelPurity(ts, sourceFile, policy, ruleParams));
      if (topics.has("completion")) findings.push(...auditCompletionAndPromiseOwnership(ts, sourceFile, checker, policy, project));
      for (const effect of effectScopes.get(normalizedRealPath(ts, sourceFile.fileName)) || []) {
        const scoped = [];
        if (topics.has("module_state")) {
          scoped.push(...auditModuleRegExpState(ts, sourceFile, effect.policy, ruleParams));
          scoped.push(...auditModuleStateWrites(ts, effect.scope, checker, project, effect.policy, ruleParams));
        }
        if (topics.has("host_io")) scoped.push(...auditHostIo(ts, effect.scope, checker, project, effect.policy, ruleParams));
        if (topics.has("effect_imports")) {
          scoped.push(...auditParsedSource(ts, effect.scope, ""));
          scoped.push(...auditRuleImportPolicy(ts, effect.scope, ruleParams));
        }
        findings.push(...scoped.map(finding => ({...finding, owner: ownerFor(ts, sourceFile.fileName, effect.policy)})));
      }
      const sharedOwners = policy.owners.filter(
        (item) => path.resolve(item.path) === path.resolve(sourceFile.fileName),
      );
      for (const alternate of topics.has("completion") ? sharedOwners.slice(1) : []) {
        const alternatePolicy = {
          ...policy,
          owners: [alternate, ...policy.owners.filter((item) => item !== alternate)],
        };
        findings.push(...auditCompletionAndPromiseOwnership(
          ts, sourceFile, checker, alternatePolicy, project,
        ).map((finding) => ({
          ...finding,
          owner: { id: alternate.id, kind: alternate.kind, path: alternate.path },
        })));
      }
    }
    if (request.command === "rule-check") {
      const localSources = request.publicNodeView ? publicSourceViews(ts, sourceFiles, checker, project, policy, rootFiles, request.ruleSubjectId) : [];
      const localQuality = request.publicNodeView ? collectQualityFacts(ts, program, checker, project, localSources.map(source=>source.parsed), {...request,qualityRoot:request.qualityRoot || request.packageRoot,qualityFiles:localSources.map(source=>source.path)}, session) : null;
      const callSites = [];
      if (!topics.size) {
        const views = request.publicNodeView ? localSources.map(item=>item.parsed)
          : sourceFiles.filter(item=>rootFiles.has(path.resolve(item.fileName)));
        for (const file of views) {
          // The public projection retains a standalone run function but can omit
          // the defineNode binding. Resolve identity before scanning the projection.
          const original = program.getSourceFile(file.fileName) || file;
          const implementations = selectedOwners.filter(owner=>path.resolve(owner.path) === path.resolve(file.fileName))
            .map(owner=>implementationDeclaration(ts,original,owner.export || "run")).filter(Boolean);
          const {sites} = sourceCalls(ts,file,implementations,module=>{
            const spec = importSpecifiers(ts,file).find(item=>item.value === module);
            const resolved = spec && resolvedImportFile(ts,checker,project,spec,file.fileName);
            return resolved && program.getSourceFile(resolved);
          });
          callSites.push(...sites);
        }
      }
      return {
        call_sites:callSites,
        local_quality: localQuality,
        findings: findings.map(finding => ({ ...finding, owner: finding.owner || ownerFor(ts, finding.file, policy) })),
        local_sources: localSources,
        sources: sourceFiles.filter(file => !file.fileName.includes(`${path.sep}node_modules${path.sep}`)).map(file => ({ path: path.resolve(file.fileName), text: file.text,
          initialization: file.statements.filter(statement => !ts.isFunctionDeclaration(statement) && !(ts.isVariableStatement(statement) && statement.declarationList.declarations.every(declaration => {const value=unwrapExpression(ts,declaration.initializer); return value && (ts.isArrowFunction(value) || ts.isFunctionExpression(value) || isSdkDeclaration(ts,file,value));}))).map(statement => [file.getLineAndCharacterOfPosition(statement.getStart(file)).line, statement.getText(file)]),
          imports: importSpecifiers(ts,file).map(imported => ({specifier:imported.value,
            path:resolvedImportFile(ts,checker,project,imported,file.fileName) || "",
            line:file.getLineAndCharacterOfPosition(imported.node.getStart(file)).line + 1,
            type_only:Boolean(imported.declaration.importClause?.isTypeOnly || imported.declaration.isTypeOnly)})) })),
      };
    }
    if (findings.length) {
      const diagnosticsWithOwners = findings.map((finding) => {
        if (finding.owner) return finding;
        const owner = finding.file
          ? ownerFor(ts, finding.file, policy)
          : null;
        return owner
          ? {
              ...finding,
              owner: {
                id: owner.id,
                kind: owner.kind,
                path: path.resolve(owner.path),
              },
            }
          : finding;
      });
      fail("VF_IMPORT_POLICY", "JavaScript/TypeScript import policy failed", {
        diagnostics: diagnosticsWithOwners,
      });
    }
    const contractDiagnostics = diagnostics.filter(
      (item) => item.file && contractFiles.has(path.resolve(item.file)),
    );
    if (contractDiagnostics.length) {
      fail("VF_TYPESCRIPT", "VibeFlow TypeScript ABI validation failed", {
        diagnostics: contractDiagnostics,
      });
    }
  } finally { await state.dispose(); }
}
