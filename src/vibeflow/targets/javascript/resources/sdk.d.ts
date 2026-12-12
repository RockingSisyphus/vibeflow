export type {NodeRunContext, NodeOptions} from "./node_contracts";
export {defineNode} from "./node_contracts";
/** Plugin ABI v3 declarations. Resource objects are fixed, not factories. */
export type Json = null | boolean | number | string | Json[] | {[key: string]: Json};
export interface Source {kind: "file" | "module" | "package"; ref: string; export?: string}
export interface Resource {readonly descriptor: Readonly<Record<string, unknown>>}
import type {RuleContext, RuleResult, RuleRecord, CheckRule} from "./rule_abi";
export type {RuleContext, RuleResult, RuleRecord, Finding, SourceNode, SourceAnalysis} from "./rule_abi";
export interface RuleCall {readonly id: string; readonly rule_id?: string; readonly ruleset_id?: string; readonly params?: Readonly<Record<string, Json>>}
export interface RuleRelation {readonly source: string; readonly target: string; readonly kind: "includes" | "requires" | "overrides"; readonly bindings?: Readonly<Record<string, string>>; readonly params?: Readonly<Record<string, Json>>; readonly replace_rule?: string}
export interface Presentation {readonly fill?: string; readonly stroke?: string; readonly text?: string; readonly shape?: string; readonly icon?: string}
export interface Options {id?: string; source?: Source; implementations?: readonly unknown[]; implementation_files?: readonly (string | Source)[]; presentation?: Presentation; base_libs?: readonly string[]; rulesets?: readonly (string | {rule_id: string; params?: Readonly<Record<string, Json>>})[]; [key: string]: unknown}
export interface RuleOptions extends Options {id: string; level?: "node" | "graph" | "root" | "project"; scope?: "call" | "source"; check?: CheckRule}
export interface BaseLibOptions extends Options {id: string; implementation?: (...args: any[]) => any}
export function defineRule<T extends RuleOptions>(options: T): Resource & Readonly<Pick<T, "check">>;
export function defineRuleset(options: Options & {id: string; workflow_default?: boolean; graph_scope?: "current_graph" | "effective_subtree"; calls?: readonly RuleCall[]; relations?: readonly RuleRelation[]; entrypoints?: Readonly<Record<string, readonly string[]>>}): Resource;
export function defineDataSchema(options: Options): Resource;
export function defineBaseLib<T extends BaseLibOptions>(options: T): Resource & Readonly<Pick<T, "implementation">>;
export const FlowKind: Readonly<{PROCESS: "process"; TERMINAL: "terminal"; WORKFLOW: "workflow"; GLOBAL_STATE: "global_state"}>;
export type FlowKind = string;
export interface FlowKindOptions {
  readonly id: string;
}
export function defineFlowKind(options: FlowKindOptions): Resource;
export interface EdgeFact {
  fact: string;
  optional?: boolean;
  outputs?: readonly string[];
}
export interface EdgeBinding {
  config?: Readonly<Record<string, Json>>;
  produces?: readonly EdgeFact[];
  condition?: {key: string; operator: "==" | "!="; literal: string | boolean} | null;
  condition_text?: string;
}
export interface EdgeTypeOptions {
  id: string;
  display_name?: string;
  description?: string;
  produces?: readonly EdgeFact[];
  config_schema?: Readonly<Record<string, Json>>;
  config_defaults?: Readonly<Record<string, Json>>;
  bind?: (config: Readonly<Record<string, Json>>) => EdgeBinding;
  runtime?: Source;
  presentation?: Readonly<Record<string, Json>>;
}
export interface EdgeRuntimeContext {
  readonly source: string;
  readonly target: string;
  readonly available: readonly string[];
  readonly values: Readonly<Record<string, unknown>>;
  readonly config: Readonly<Record<string, Json>>;
}
export type EdgeRuntime = (context: EdgeRuntimeContext) => {trigger?: boolean; outputs?: readonly string[]; events?: readonly string[]};
export function defineEdgeType(options: EdgeTypeOptions): Resource;
export interface FlowRuntimeContext {
  readonly location: Readonly<{nodeId: string; nodePath: string; blockPath: string; type: string}>;
  readonly lock: Readonly<{key?: string; domain?: string; scope?: string}>;
  readonly failureObservers: Map<string, {report(failure: Error): void}>;
  emit(kind: string, details?: Readonly<Record<string, unknown>>): void;
}
/** Open the scope immediately. Only async workflows may await its cleanup. */
export type FlowRuntime = (context: FlowRuntimeContext) => (failed: boolean) => void | Promise<void>;
interface LinkedChildRequest {
  readonly inputs: Readonly<Record<string, unknown>>;
  readonly segment: string | undefined;
}
export interface LinkedChildSupervisor {
  contains(name: string): boolean;
  skipped(name: string): boolean;
  runChild(invoke: () => Promise<Record<string, unknown>>, parent: AbortSignal,
    recordFailure: (error: unknown, options?: {cleanup?: boolean}) => Error): Promise<Record<string, unknown>>;
  /** A null outcome settles this call without publishing data. */
  runCall(name: string, invoke: () => Promise<Record<string, unknown>>,
    stop: (reason: string) => void): Promise<Record<string, unknown> | null>;
}
/** Runtime for a FlowKind that manages the child bound by a Node call's link. */
export interface CompositeContext {
  readonly binding: Readonly<Record<string, Json>>;
  readonly options: Readonly<Record<string, unknown>>;
  readonly inputs: Readonly<Record<string, unknown>>;
  readonly childInputKeys: readonly string[];
  /** Delegate with yield* to run the linked child and receive its public outputs. */
  runChild(inputs: Readonly<Record<string, unknown>>, segment?: string,
    supervisor?: LinkedChildSupervisor): Generator<LinkedChildRequest, Record<string, unknown>, unknown>;
  validateOptions(schema: Readonly<Record<string, Json>>, label?: string): void;
  trace(kind: string, details?: Readonly<Record<string, unknown>>, boundary?: boolean): void;
  fail(code: string, message: string): never;
}
export type CompositeRuntime = (context: CompositeContext) => Generator<LinkedChildRequest, Record<string, unknown>, unknown>;
export interface NodeTypeOptions extends Options {id: string; display_name?: string; description?: string; flow_kind?: FlowKind; presentation?: Presentation & {readonly parallel_shape?: string}}
export function defineNodeType(options: NodeTypeOptions): Resource;
export function defineResource(options: Options & {kind: string}): Resource;
export interface PluginOptions extends Options {id: string; resources: readonly Resource[]; config_schema?: Readonly<Record<string, Json>>; config_defaults?: Readonly<Record<string, Json>>; compiler?: Source | ((context: any) => any); runtime?: Source | ((context: any) => any); targets?: readonly ("node" | "browser")[]; declaration_rulesets?: readonly (string | {rule_id: string; params?: Readonly<Record<string, Json>>})[]; priority?: number; display_name?: string; description?: string; version?: string}
export function definePlugin<T extends PluginOptions>(options: T): Readonly<T & {abi: "vibeflow.plugin.v6"}>;
