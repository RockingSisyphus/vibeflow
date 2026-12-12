# NodesetType、Nodeset 与 Loop

NodesetType 定义可复用子图，Nodeset 是对它的一次调用。普通 Node 调用也可以链接一个 Node 或 Nodeset 作为自己的内部结构。

## 独立 NodesetType

```jsonc
{
  "type_key": "example.prepare_text",
  "display_name": "Prepare text",
  "description": "Normalizes and validates supplied text.",
  "expand": true,
  "requires": [
    {"type": "text.raw", "cardinality": "exactly_one", "display_name": "Raw text"}
  ],
  "provides": [
    {"key": "prepared_text", "type": "text.prepared", "display_name": "Prepared text"}
  ],
  "pipeline": {
    "inputs": [
      {"key": "raw_text", "type": "text.raw", "display_name": "Raw text", "required": true}
    ],
    "nodes": [
      {"id": "start", "definition_id": "example.start", "display_name": "Start preparation", "description": "Starts text preparation."},
      {"id": "normalize", "definition_id": "example.normalize_text", "display_name": "Normalize text", "description": "Normalizes the supplied text."},
      {"id": "end", "definition_id": "example.end", "display_name": "End preparation", "description": "Ends after prepared text is available."}
    ],
    "edges": [
      {"from": "start", "to": "normalize", "edge_type": "vibeflow.edge.schedule_transfer"},
      {"from": "normalize", "to": "end", "edge_type": "vibeflow.edge.schedule_transfer"}
    ],
    "outputs": [
      {"type": "text.prepared", "cardinality": "exactly_one", "display_name": "Prepared text"}
    ]
  }
}
```

Nodeset 内部的 `pipeline.inputs` 同样显式声明 `required`。这里原始文本是必填输入，所以使用 `true`；可选输入使用 `false`，公共输入的完整规则见 [Workflow 与 Config](workflow-and-config.md#最小-pipeline)。

示例中的 `example.*` 业务 Node 在 root 的 `nodes/` 中声明。若业务 Node 引用了自定义 NodeType，再按需在 workflow 中选择提供该类型的 Plugin。把定义保存为 `configs/nodeset_types/prepare_text.jsonc`，在同一 root 的 `configs/main.jsonc` 中导入。未指定 `root` 的导入路径相对当前配置文件。

```jsonc
{
  "nodeset_imports": [{"path": "nodeset_types/prepare_text.jsonc"}],
  "pipeline": {
    "inputs": [
      {"key": "raw_text", "type": "text.raw", "display_name": "Raw text", "required": true}
    ],
    "nodes": [
      {"id": "start", "definition_id": "example.start", "display_name": "Start request", "description": "Starts this request."},
      {
        "id": "prepare",
        "definition_id": "example.prepare_text",
        "display_name": "Prepare request text",
        "description": "Runs reusable text preparation for this request."
      },
      {"id": "end", "definition_id": "example.end", "display_name": "End request", "description": "Ends after the prepared text is available."}
    ],
    "edges": [
      {"from": "start", "to": "prepare", "edge_type": "vibeflow.edge.schedule_transfer"},
      {"from": "prepare", "to": "end", "edge_type": "vibeflow.edge.schedule_transfer"}
    ],
    "outputs": [
      {"type": "text.prepared", "cardinality": "exactly_one", "display_name": "Prepared text"}
    ]
  }
}
```

调用从 NodesetType 定义继承契约。`config` 覆盖 NodesetType 的 `global_config`；`node_configs` 使用调用点 ID 组成的 dotted path 覆盖内部 Node：

```jsonc
"node_configs": {"normalize": {"collapse_newlines": false}}
```

`node_configs` 可写在直接调用 Nodeset 或声明 `link` 的节点上。每条路径必须定位到一个实际调用。例如 `stage.normalize` 同时匹配一个同名 ID 和 `stage` 中的 `normalize` 时，检查会报告歧义。可改名消除冲突，或直接在 `stage` 调用的 `node_configs` 里写 `normalize`。

插件在 workflow 顶层的 `plugins` 中选择。根图的 `pipeline.entry_mode` 决定所有调用的同步或异步执行方式。需要从外部按名称选择入口时，也在根图声明[命名入口](workflow-coordination.md)。子图内部通过条件边选择业务路径。

## Planned Nodeset

planned Nodeset 保留 `type_key`、名称、说明和契约，可以暂时省略 `pipeline`，也可以带 planned body 进入静态审查。implemented Nodeset 必须有完整 pipeline。

## 链接 Node 或 Nodeset

在节点调用中填写 `link`。链接到节点定义时，使用 `{"kind": "node", "ref": "example.step"}`。链接到 NodesetType 时，使用 `{"kind": "nodeset", "ref": "example.prepare_text"}`。外层 `definition_id` 和链接目标各有自己的契约和规则。外层节点必须在源码中提供两个同步方法。

- `link_inputs(inputs, params)` 读取外层收到的输入信封和节点参数，返回传给链接目标的值。链接 Node 时，以目标输入类型为键，`all` 输入使用值数组。链接 Nodeset 时，以目标公开输入键为键。
- `link_outputs(outputs, params)` 读取链接目标的返回值，产生外层契约所声明的输出键。链接 Node 时按原输出键读取，链接 Nodeset 时按其 pipeline 输出别名读取。端口的数据类型可以相同，仍可按键分别处理。

普通链接和 Loop 都由 Target 执行这两个映射。映射后的结果要通过外层 Node 的输出校验，才会送到下游。
- Python 在 `@node` 中声明 `link_adapter=True`。JavaScript 在 `defineNode` 中提供同名方法。
- `node_configs` 单独配置内部节点。链接单个 Node 时，内部调用 ID 为 `body`。

例如，外层可把 `params.seed + 2` 传给输入 `count`，然后从目标的两个布尔输出 `found` 和 `cached` 计算自己的 `fresh` 输出。

HTML 中右键选择「原地展开」。链接 Node 直接显示节点卡片。链接 Nodeset 先显示 Nodeset 卡片，再打开卡片查看内部子图。Nodeset 定义的 `expand: false` 会让该 Nodeset 的内容保持折叠。

## While Loop

Loop 插件提供 `vibeflow.type.loop`。在项目源码里用普通 SDK 定义自己的 Node，声明端口、参数和默认值。它的 `run_pure(inputs, params)` 或 `run(inputs, params)` 返回循环选项。插件按选项运行链接目标，并按外层 Node 的契约交付最终结果。

下面的项目 Node 用 `attempts` 控制循环次数，循环计数使用项目已登记的整数类型 `count`。

```python
from vibeflow.targets.python.sdk import node

@node(
    id="example.retry",
    node_type="vibeflow.type.loop",
    link_adapter=True,
    contract={
        "params_schema": {"attempts": {"type": "integer"}},
        "params_defaults": {"attempts": 1},
        "provides": [
            {"key": "loop.iterations", "type": "count", "display_name": "执行次数"}
        ],
        "output_semantics": {"loop.iterations": ["循环体实际执行的次数"]},
    },
)
class Retry:
    def run_pure(self, inputs, params):
        count = params["attempts"]
        return {"max_iterations": count, "stop_after": count}

    def link_inputs(self, inputs, params):
        return {}

    def link_outputs(self, values, params):
        return {"loop.iterations": values["loop.iterations"]}
```

```jsonc
{
  "id": "retry",
  "definition_id": "example.retry",
  "display_name": "重复操作",
  "description": "运行子图并返回实际执行次数",
  "link": {"kind": "nodeset", "ref": "example.retry_step"},
  "config": {"attempts": 3}
}
```

JavaScript 使用同样的 Config，在自己的 `defineNode` 中声明同一契约并通过 `run` 返回选项。常用选项包括 `max_iterations`、`stop_after`、`stop_when`、`carry`和 `collect`。`link_inputs` 提供循环初始值，`carry` 可在每轮更新传递的值。循环结束时，`link_outputs` 可读取累计状态、循环体公开输出和 `loop.iterations`。普通图和子图保持无环，`link` 参与循环引用和嵌套深度检查。

### 持续运行

迭代上限默认 **1000**。循环节点的实现可以返回 `{"max_iterations": null}`，并省略 `stop_after` 和 `stop_when`，让循环持续运行，直到取消或失败。若这个调用是流程的长期运行端点，在项目 Node 定义的 `metadata` 中写 `{"long_lived_endpoint": true}`，图检查和默认 Loop 规则会读取这项声明。

消息服务的 body 可以是“等待消息 → 处理 → 回复”。等待节点采用原生异步等待，workflow 使用 `entry_mode: "async"`；整个循环属于同一次 workflow 实例。需要业务正常结束时增加 `stop_when`，也可以由应用取消运行或由另一 workflow 显式 Kill。停止操作须等待当前执行和清理完成。持续运行时按业务需要保存结果；`collect` 会逐次累积数据，适用于确实需要保留全部迭代结果的场景。

## 验证

```bash
python run.py validate --config <root>/configs/main.jsonc
python run.py review --config <root>/configs/main.jsonc
```

## 子图规则

NodesetType 的图级 `rulesets` 与 `pipeline` 并列；调用点上的 `rulesets` 控制调用局部规则。内置 `vibeflow.workflow` 按整体范围检查子图：默认深度上限 4，宽度警告阈值 10；顶层为 0 层，循环迭代不增加层数。深度超限报错，宽度超限产生 `NODESET.SMELL.TOO_WIDE` 与 `CONCERNS`。

通过 Ruleset 的 `overrides` 覆盖 `base/nodeset_types` 的 `nodeset_max_depth` 正整数参数。诊断提供实际深度与 `call_path`。完整选择和覆盖格式见[Rule 与 Node](rules-and-nodes.md)。

展示选项与调用展开方式见[本地预览](local-preview.md)。
