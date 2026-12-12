# Workflow 与 Config

Config 描述工作流中的调用实例、公共输入输出、资源选择和显式连接。业务 Node 或 NodesetType 定义提供已实现调用的端口契约。

## 最小 pipeline

```jsonc
{
  "pipeline": {
    "inputs": [
      {"key": "request", "type": "payload.request", "display_name": "Public request", "required": true}
    ],
    "nodes": [
      {
        "id": "start",
        "definition_id": "example.start",
        "display_name": "Start request",
        "description": "Starts this request workflow."
      },
      {
        "id": "process",
        "definition_id": "example.process",
        "display_name": "Process request",
        "description": "Applies the business transformation."
      },
      {
        "id": "end",
        "definition_id": "example.end",
        "display_name": "End request",
        "description": "Ends after the response is available."
      }
    ],
    "edges": [
      {"from": "start", "to": "process", "edge_type": "vibeflow.edge.schedule_transfer"},
      {"from": "process", "to": "end", "edge_type": "vibeflow.edge.schedule_transfer"}
    ],
    "outputs": [
      {"type": "payload.response", "cardinality": "exactly_one", "display_name": "Public response"}
    ]
  }
}
```

每个调用实例必须有非空 `display_name` 和 `description`。`id` 在当前作用域唯一，`definition_id` 指向 业务 Node 的 `id`、NodesetType 的 `type_key` 或系统类型。

已实现的 Node 和 Nodeset 从定义读取 `requires` / `provides`。planned Node 以及 pipeline 公共输入输出在 Config 中显式声明其结构。计划叶节点在调用配置中直接填写 `node_type` 和契约。直接 Nodeset 调用用 `definition_id` 指向 NodesetType。Loop 等复合调用用 `definition_id` 选择外层 Node，另用 `link` 绑定内部 Node 或 Nodeset。

Python Runtime 与 JavaScript/TypeScript AOT 使用同一公共输入契约。每个 `pipeline.inputs` 项都必须显式写布尔值 `required`：`true` 要求调用时提供该 key，`false` 允许省略；两者都拒绝未声明的输入 key。省略 `inputs` 或声明空列表时，调用输入只能是 `{}`。`required` 不能省略或写成 `null`。

## 调用参数

调用的业务参数统一写在 `config`，例如 `"config": {"prefix": "Hello"}`。工作流或 NodesetType 的作用域值写在 `global_config.config`，具体内部调用的覆盖写在 `node_configs`。普通节点先取定义默认值，再应用调用 `config`、契约声明的作用域值和路径覆盖。必填参数、未知参数和最终值的类型由准备阶段按契约检查。运行 Python 源码的命名入口时，只检查并绑定该入口可达的调用。完整审查和构建覆盖所有入口。

`allow_config_override` 控制作用域覆盖提示。框架把调度额度 `max_concurrency` 单独交给调度器，并用保留参数 `_global` 为业务节点提供当前作用域。每次节点调用都收到一份独立的 `params`，包括其中的嵌套值和 `_global`。对这份参数的修改只在本次调用内生效。

## 执行模式

同步图在准备阶段拒绝已知挂起实现，运行时也拒绝与声明不符的 Promise、coroutine 或 Future。Node 的 completion 声明应与实际实现一致。

## 控制与数据

`pipeline.edges` 声明节点之间的每条调度和数据连接。填写 `from`、`to` 和已注册的 `edge_type`。下面三条边依次声明调度并传输、仅传输和仅调度。

```jsonc
{"from": "parse", "to": "validate", "edge_type": "vibeflow.edge.schedule_transfer"}
{"from": "metadata", "to": "save", "edge_type": "vibeflow.edge.transfer"}
{"from": "trigger", "to": "save", "edge_type": "vibeflow.edge.schedule"}
```

调度能力激活下游调用，传输能力把源节点的匹配类型数据投递给该目标。跨分支给下游送辅助数据时，使用 `vibeflow.edge.transfer`。选中分支的调度边负责触发目标。项目可以通过插件注册自己的 EdgeType。[插件与集成](plugins-and-integrations.md#定义边类型)

已触发的调用等必需数据到齐才执行。默认合流规则与 `join_policy: "any_active"` 相同，由任一已激活的入调度边触发。并行分支需要等全部调度前驱时，在汇合调用写 `join_policy: "all"`。当调度条件已满足、再无工作能投递数据时，缺少必需输入会使工作流失败。工作流公共输入另由 `pipeline.inputs` 声明。

分支并发额度与汇合方式见[普通图并发](graph-concurrency.md)。

边可用 `config` 给它的处理函数传入该次连线的参数。只有起点、终点、`edge_type` 和 `config` 都相同的重复声明会合并。同一对节点可以声明多条路线，每条路线分别按自己的条件和能力生效。同一次输出即使匹配多条路线，也只会向同一目标触发一次、投递同一份 envelope 一次。

## 条件边

三种标准边都支持 `config.when`。每条边在自己的 Config 中填写条件，普通节点也可以发出条件边。条件读取源节点本次收到的输入项 key 或本次返回的输出 key。使用独立的键名表达分支值，例如 `flow.route`。源节点完成后，命中条件的边执行调度、数据传递或两者；省略条件时直接执行该边。

```jsonc
{"from": "route", "to": "accept", "edge_type": "vibeflow.edge.schedule_transfer", "config": {"when": "flow.route == 'accept'"}}
```

`when` 使用一次 `==` 或 `!=` 比较，右侧用 `true`、`false` 或引号包围的字符串。字符串内的比较符按原文匹配，例如 `status == 'pending != ready'`。需要按数字大小选分支时，可以在节点里计算一个布尔输出，再让边使用 `ready == true`；插件也可以定义自己的边参数和行为。每条出边独立判断，同一个条件可以让多条边同时生效。[条件分组与汇合](graph-concurrency.md)

## 连边示例

下面的 Config 片段演示如何连边。将 `guide.*` 替换为项目中已定义的节点 ID，按业务填写端口契约。要直接运行完整示例，可使用[发行包自带的项目](quickstart.md)。

顺序主线可以用额外的传输边把早期数据送到后续调用。

```jsonc
{
  "pipeline": {
    "nodes": [
      {"id":"start","definition_id":"guide.start","display_name":"Start","description":"Starts the flow."},
      {"id":"source","definition_id":"guide.source","display_name":"Source","description":"Produces original and current values."},
      {"id":"normalize","definition_id":"guide.normalize","display_name":"Normalize","description":"Normalizes the current value."},
      {"id":"combine","definition_id":"guide.combine","display_name":"Combine","description":"Combines both values."},
      {"id":"output","definition_id":"guide.output_value","display_name":"Output I/O","description":"Adapts the semantic result."},
      {"id":"end","definition_id":"guide.end","display_name":"End","description":"Ends after the response.","similar_to":{"node":"start","relationship":"copy","reason":"Both terminal calls intentionally use the same empty lifecycle implementation."}}
    ],
    "edges": [
      {"from": "start", "to": "source", "edge_type": "vibeflow.edge.schedule_transfer"},
      {"from": "source", "to": "normalize", "edge_type": "vibeflow.edge.schedule_transfer"},
      {"from": "normalize", "to": "combine", "edge_type": "vibeflow.edge.schedule_transfer"},
      {"from": "source", "to": "combine", "edge_type": "vibeflow.edge.transfer"},
      {"from": "combine", "to": "output", "edge_type": "vibeflow.edge.schedule_transfer"},
      {"from": "output", "to": "end", "edge_type": "vibeflow.edge.schedule_transfer"}
    ],
    "outputs":[{"type":"response.value","cardinality":"exactly_one","display_name":"Response"}]
  }
}
```

真正的并行 fan-out 在汇合点使用 `join_policy: "all"`：

```jsonc
{
  "pipeline": {
    "nodes": [
      {"id":"start","definition_id":"guide.start","display_name":"Start","description":"Starts both branches."},
      {"id":"left","definition_id":"guide.left","display_name":"Left","description":"Produces the left value."},
      {"id":"right","definition_id":"guide.right","display_name":"Right","description":"Produces the right value.","similar_to":{"node":"left","relationship":"variant","reason":"The parallel branches intentionally share the same pure constant-source shape."}},
      {"id":"merge","definition_id":"guide.merge","display_name":"Merge","description":"Waits for both branches.","join_policy":"all"},
      {"id":"output","definition_id":"guide.output_merged","display_name":"Output I/O","description":"Adapts the merged value."},
      {"id":"end","definition_id":"guide.end","display_name":"End","description":"Ends after the response.","similar_to":{"node":"start","relationship":"copy","reason":"Both terminal calls intentionally use the same empty lifecycle implementation."}}
    ],
    "edges": [
      {"from": "start", "to": "left", "edge_type": "vibeflow.edge.schedule_transfer"},
      {"from": "start", "to": "right", "edge_type": "vibeflow.edge.schedule_transfer"},
      {"from": "left", "to": "merge", "edge_type": "vibeflow.edge.schedule_transfer"},
      {"from": "right", "to": "merge", "edge_type": "vibeflow.edge.schedule_transfer"},
      {"from": "merge", "to": "output", "edge_type": "vibeflow.edge.schedule_transfer"},
      {"from": "output", "to": "end", "edge_type": "vibeflow.edge.schedule_transfer"}
    ],
    "outputs":[{"type":"response.value","cardinality":"exactly_one","display_name":"Response"}]
  }
}
```

输入 I/O、语义处理和 typed output I/O 使用不同 contract：

```jsonc
{
  "pipeline": {
    "inputs":[{"key":"request.raw","type":"request.raw","display_name":"Raw Request","required":true}],
    "nodes": [
      {"id":"start","definition_id":"guide.start","display_name":"Start","description":"Starts the boundary flow."},
      {"id":"input","definition_id":"guide.input","display_name":"Input I/O","description":"Decodes the external representation."},
      {"id":"semantic","definition_id":"guide.semantic","display_name":"Semantic Process","description":"Produces a typed internal value."},
      {"id":"output","definition_id":"guide.output_number","display_name":"Output I/O","description":"Adapts the internal value."},
      {"id":"end","definition_id":"guide.end","display_name":"End","description":"Ends after the response.","similar_to":{"node":"start","relationship":"copy","reason":"Both terminal calls intentionally use the same empty lifecycle implementation."}}
    ],
    "edges": [
      {"from": "start", "to": "input", "edge_type": "vibeflow.edge.schedule_transfer"},
      {"from": "input", "to": "semantic", "edge_type": "vibeflow.edge.schedule_transfer"},
      {"from": "semantic", "to": "output", "edge_type": "vibeflow.edge.schedule_transfer"},
      {"from": "output", "to": "end", "edge_type": "vibeflow.edge.schedule_transfer"}
    ],
    "outputs":[{"type":"response.number","cardinality":"exactly_one","display_name":"Response Number"}]
  }
}
```

## 更新配置后验证

```bash
python run.py validate --config <root>/configs/main.jsonc
```

## 相关文档

- [架构阅读与维护](architecture.md)：架构资料的阅读与更新。
- [项目治理](project-governance.md)：root 配置和资源选择。
- [Rule 与 Node](rules-and-nodes.md)：局部与图级规则、效果范围。
- [Nodeset 与 Loop](nodeset-types-and-loops.md)：子图导入和循环调用。
- [Workflow 协同](workflow-coordination.md)：命名入口与多入口设计。
- [本地预览](local-preview.md)：生成和查看审核快照。
