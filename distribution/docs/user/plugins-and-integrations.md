# Plugin 与宿主 API

Plugin 是一个原子资源包，可以贡献 FlowKind、NodeType、Rule、Ruleset、DataSchema、私有 BaseLib 及可选 compiler/runtime 扩展。默认项目治理要求业务 Node 在所属 `nodes/` 中独立声明，Plugin 贡献 FlowKind 和 NodeType。自定义治理的例外见[项目治理](project-governance.md#plugin-的默认整包规则)。内置和插件资源共用目录。NodeType 引用一个 FlowKind ID，并声明默认局部规则和外观。业务 Node 声明契约、实现及涉及的 Workflow 操作。

## 声明与选择

```python
# plugins/layout/plugin.py
from vibeflow.targets.python.sdk import FlowKind, Plugin, node_type

process = node_type(
    id="layout.process",
    display_name="Process",
    flow_kind=FlowKind.PROCESS,
    rulesets=["vibeflow.process"],
    presentation={"shape": "hex", "fill": "#f2e6c5", "stroke": "#191919"},
)
plugin = Plugin(id="layout", resources=[process])
```

```python
# nodes/calculate.py
from vibeflow.targets.python.sdk import node

@node(id="app.calculate", node_type="layout.process", contract={})
class Calculate:
    def run_pure(self, inputs, params):
        return {}
```

```jsonc
{
  "plugins": [{"source": {"kind": "file", "ref": "plugins/layout/plugin.py"}}],
  "pipeline": {
    "nodes": [{"id": "calculate", "definition_id": "app.calculate",
      "display_name": "Calculate", "description": "执行计算"}]
  }
}
```

JavaScript/TypeScript 使用相同的分层：包内通过 `defineNodeType`、`defineRule` 等固定声明贡献资源。类型的角色可以写成 `flow_kind: FlowKind.PROCESS`；`nodes/` 通过 `defineNode({id, node_type, contract, run, ...})` 声明业务实现。

文件入口路径相对所选资源作用域：`scope: "project"` 选择项目共享包，缺省为当前 root。`source.kind` 支持 `file`、`module` 或 `package`；默认导出名为 `plugin`，可用 `export` 指定。

`id` 可选，用来核对导出的 Plugin 身份。`enabled: false` 跳过该选择；`status: "planned"` 保存尚未实现的规划，不加载占位源码。`config` 与 Plugin 的 defaults/schema 合并后交给该次操作的只读上下文，不决定固定资源列表。

Plugin 的安装只使规则可被选择。Ruleset 的 `workflow_default` 可加入图级默认；Plugin 自身 `rulesets` 检查生命周期实现，`declaration_rulesets` 检查包声明，不能把它们当成所有 Node 的局部规则。项目/root 治理中加载的包不自动加入 workflow。

## 注册 FlowKind

在 Plugin 中注册 FlowKind，再从 NodeType 的 `flow_kind` 引用它。选中的插件可以互相引用，ID 必须唯一。同一 ID 在每个 Target 各自解析为本 Target 注册的实现。已有的 `FlowKind.PROCESS` 等名字仍可用。

```python
from vibeflow.targets.python.sdk import FlowCompiler, FlowTopology, Plugin, flow_kind, node_type


def boundaries(context):
    calls = {node.id for node in context.nodes}
    incoming = {edge.target for edge in context.schedule_edges}
    outgoing = {edge.source for edge in context.schedule_edges}
    return FlowTopology(entries=frozenset(calls - incoming), exits=frozenset(calls - outgoing))


boundary = flow_kind(id="layout.boundary", compiler=FlowCompiler(analyze_graph=boundaries))
boundary_type = node_type(id="layout.boundary_type", flow_kind="layout.boundary")
plugin = Plugin(id="layout", resources=[boundary, boundary_type])
```

`FlowCompiler` 支持以下可选回调。

| 回调 | 输入和结果 |
| --- | --- |
| `validate_node(declaration)` | 检查已绑定 NodeType 的业务 Node 声明或 planned 调用。声明不合要求时抛出 `ValueError`，planned 调用可用 `FlowNodeValidationError` 指定诊断码和字段 |
| `analyze_graph(context)` | 每个有效图中对该类型调用一次。收到本类型的调用、图的所有边及调度边，返回 `FlowTopology` 标记自己的入口和出口。插件可直接检查调度边的 `when` |
| `plan_execution(context)` | 收到实际调用路径、生效的锁和入口模式。带 `link` 的调用还可读取 `linked_topology`，其中包含子图实际可执行的入口和出口。返回 `FlowExecution`，可声明 Target 能力要求、检查结果和节点执行作用域的 `SourceLocator` |
| `bind_composite(call, child, descriptor)` | 收到使用 `link` 的调用、已绑定子图和外层节点声明，返回 `CompositeBinding`。使用时须同时声明 `composite_runtime` |

自定义图分析回调用 Python 插件定义。Python 和 JavaScript 项目可选择同一个外部插件，JS/TS NodeType 也可引用它的 FlowKind ID。只需要登记 ID 时，两端可分别用 `flow_kind(id=...)` 和 `defineFlowKind({id: ...})`。可用 `inspect-resources --kind flow_kind` 查看当前 Workflow 选择的声明及来源。

Python 节点执行作用域的导出函数接收 `FlowRuntimeContext` 并返回同步 context manager，包住同步或异步的普通节点调用。在生效的执行锁内进入和退出作用域，可用 `context.emit(..., boundary=True)` 把事件写入边界级追踪，也可按键登记一次性的失败观察。项目文件可用绝对 `SourceLocator("file", ..., "scope")` 定位，构建会把该文件随 Python bundle 一起迁移。使用模块名时，先在源码根目录按模块名查找，再从当前 Python 环境解析模块。安装在工作区内虚拟环境里的模块仍按环境依赖加载，并随 bundle 打包。

JavaScript Target 通过同一套 `SourceLocator` 模块绑定加载普通节点执行作用域和复合运行策略。普通作用域可使用 `@vibeflow/plugin` 的 `FlowRuntime` 类型。导出函数接收 `FlowRuntimeContext`，并立即返回一个接收 `failed` 的清理函数。同步工作流要求同步清理，异步工作流会等待清理返回的 Promise。执行锁保持到清理结束。要求 Python 执行作用域的 FlowKind 会在 JavaScript 的能力检查阶段被拒绝。两种 Target 的内置 Global State 插件分别提供自己的运行实现，并通过 `execution_lock` 协调同一运行环境中的共享状态。

执行规划接收实际调用路径和生效的 `lock_key`，包括从上层调用继承的锁。两种 Target 从编译结果接收执行规划诊断，`rulesets: []` 只关闭所选规则。Python 的 `validate` 定位所用运行作用域的源码，定位失败报告 `FLOW.RUNTIME.BINDING`。项目内的模块名和文件引用会解析为可随 bundle 搬移的文件。模块导入和导出函数绑定在执行准备时发生。

复合 FlowKind 通过 `composite_runtime=SourceLocator("file", 路径, 导出名)` 绑定 Target 的运行模块。同步和异步入口共用同一个生成器导出。Python 可从 SDK 导入 `CompositeContext`，用 `yield from context.run_child(values)` 请求运行已绑定的子图。JS 可参考 `@vibeflow/plugin` 的 `CompositeRuntime` 类型，用 `yield* runChild(values)` 发出同样的请求。构建会将所选执行模块纳入交付产物。

策略接收业务 Node 返回的选项和 `link_inputs` 处理后的初始值。每次子图执行返回其公开输出。策略最终返回交给 `link_outputs` 的值，映射结果经外层节点的输出契约校验后分发。由 Target 调用两个映射，业务 Node 的 `definition_id` 与 Config 中写明的 `link` 继续用于绑定。

Python 的失败观察由根运行在插件清理与执行锁释放后统一调用。清理阶段首次失败也会触发观察。回调收到登记处的节点上下文，追踪使用登记时的完整调用路径。Python bundle 内已打包的外部作用域模块按包内位置加载。

## 原生加载与生命周期

准备层加载 SDK 声明、校验归属与配置，再执行所选检查和实现绑定。声明模块会按语言机制初始化，应在此阶段仅定义资源；运行实例交给生命周期工厂创建。延迟实现经所选 import 检查后绑定。

`inspect-resources` 与 `review-rules` 读取声明和选择，不调用业务 `run_pure/run`、检查函数或生命周期工厂。

Plugin 可提供 compiler/runtime 工厂，每个适用操作创建独立实例，并在结束或失败时释放。它们用于受支持的编译与运行生命周期扩展。扩展仍受对应 ABI、校验和编译契约约束。Python 工厂接收只读上下文，包括 `context["config"]`；JS 工厂使用 `context.config`。不要在模块初始化时创建运行实例。

JS 生命周期插件在 Node.js 和浏览器上的实现使用同一个 `completion` 声明。运行插件的工厂直接返回实例。需要在钩子中等待时，插件声明 `completion: "suspend"`，调用它的 workflow 使用异步入口。校验和构建都会检查该契约。

JavaScript 编译期和运行期的钩子作为插件实例的方法调用，可以用 `this` 保存本次实例的状态。编译钩子收到的 `compiled.flow_kinds` 以调用 ID 为键、以 FlowKind ID 为值，`compiled.flow_topology` 提供入口和出口，`compiled.flow_requirements` 提供调用路径上的 Target 能力要求。条件分流可读取 `compiled.edges` 中的 `schedule` 和 `when`。Python 编译对象的对应信息位于 `flow_kinds`、`flow_topology`、`edges` 和 `execution_domains`。运行期的停止信号在完成钩子和 `dispose` 期间保持有效，停止结果在清理实际结束后返回。

声明 `immediate` 的钩子返回 Promise 会报告插件契约错误。异步运行在报告结果前等这次钩子实际退出，并保留它的拒绝原因。

```python
# 仍位于 Plugin 包内
class Audit:
    def before_run(self, payload):
        pass
    def dispose(self):
        pass

def create_runtime(context):
    return Audit()

# plugin = Plugin(id="audit", resources=[...], runtime=create_runtime, ...)
```

嵌套 JSON 配置可用公开的 `freeze_json` / `thaw_json` 转换。它们复制容器，保留值与结构；修改导出副本不会修改原配置。

## 宿主集成

Node 可以在实际运行时直接使用所属环境的 API，例如浏览器的 DOM、应用模块提供的队列或桌面程序接口。按操作选择适当的副作用规则；纯处理节点仍只做计算。JS 的 DOM 节点可选择现有的 `vibeflow.document`，进程环境等宿主 IO 可选择 `vibeflow.python_io`（这是共享 Rule 的既有名称，同样用于 JS）；`vibeflow.io` 的范围仅覆盖终端 IO。

同进程需要传入队列等活对象时，将其作为普通运行输入，并在输入契约中声明对应业务类型。实例不能写入 JSON 配置或 AOT；应用负责创建、并发隔离、监听和清理。浏览器监听应在节点执行时建立，并在完成或取消后移除。


例如，在浏览器 Node 的实际 `run` 中使用 `document.querySelector("#result").textContent = String(value)`，并为该 Node 选择 `vibeflow.document`。事件监听在 `run` 内建立，用 `try/finally` 在正常完成、失败或取消后移除；异步 Node 声明 `completion: "suspend"`，显式把 `context.signal` 接入等待。不要在导入模块时监听页面。

独立 workflow 使用专用 `context.workflow` 接口通信。浏览器、桌面程序和后台服务管理各自生命周期；标准协作宿主只负责接入、消息和真实终态，不接管整个应用。

## 相关文档

- [项目治理](project-governance.md)：包目录、作用域和资源可见性。
- [Rule 与 Node](rules-and-nodes.md)：规则选择与自定义 Rule。
- [多文件资源](multifile-resources.md)：实现登记和样式。
- [Workflow 协同](workflow-coordination.md)：独立 workflow 的宿主接入。
