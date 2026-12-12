# 配置与接口迁移

从 1.8.1 升到 1.8.2 后，建议先运行 `python run.py quality-check --workspace vibeflow_config.jsonc`。默认规则会提前报告未声明的工作流协作、静态目标冲突，以及 Node 或 BaseLib 直接启动工作流的行为。遇到这些诊断时，请核对[协作操作与目标绑定](workflow-coordination.md#启动前的静态检查)。转交宿主回调结果的提示供人工复核。

宿主源码检查按需启用。在 `vibeflow_config.jsonc` 中配置 [`workflow_hosts`](project-governance.md#宿主源码与外部触发)，登记独立触发位置，再运行项目质量检查更新总览。已有规则选择仍然有效。自定义图规则集如需保留全局状态缺锁提示，请纳入 `vibeflow.workflow.global_state_lock`。

从 1.8.0 升到 1.8.1 可沿用现有工作流配置。要让已部署的工作流使用新版运行时，请重新构建并部署。Python 的批量会话和异步节点调度见 [Python 开发](python-development.md)，大字典的追踪选项见 [运行日志与状态接口](runtime-observation.md)。

1.8.1 的 Python 检查报告在 `vibeflow.workflow_review.v1` 中补齐 `mainline` 字段，与 JavaScript 一致。读取报告时请从 `findings` 判断是否有诊断，避免依赖记录值等于 `{}`。重复逻辑警告仍按节点对输出。

从 1.8.0 之前的版本升级时，先迁移工作流连边与插件，再重新构建部署产物。运行 `review` 更新已登记的架构文档和审核快照。各格式版本可用来识别旧产物。

| 接口／产物 | 当前版本 |
| --- | --- |
| Workflow ABI | `vibeflow.workflow.v22` |
| Plugin ABI | `vibeflow.plugin.v6` |
| Rule ABI | `vibeflow.rule.v6` |
| AOT manifest | JavaScript `vibeflow.aot-build.v6`，Python `vibeflow.aot-build.v16` |
| Workflow 启动清单 | `vibeflow.workflow-launches.v2` |
| 预览快照 | v11 |

旧计划、manifest、启动清单与项目索引通过重新生成升级。在项目根目录运行 `python run.py preview --workspace vibeflow_config.jsonc` 更新查看器和 `PROJECT_ARCHITECTURE.jsonc`，再用 `review` 刷新已登记的 workflow 架构文档并生成新快照。

命名入口省略端口列表时继承根契约，显式空列表表示该入口的端口为空。[命名入口配置](workflow-coordination.md#一个图的多个入口)

JS/TS 项目升级时，按现有包管理流程把项目解析到的 TypeScript 升至 7，并更新对应锁文件。

自定义 FlowKind 的旧 `semantics` 布尔声明迁到 `FlowCompiler` 回调。复合节点的 `bind_composite` 和 `composite_runtime` 一起登记在 `FlowCompiler` 中，把旧 `FlowExecution.composite_runtime` 移到这里。[注册 FlowKind](plugins-and-integrations.md#注册-flowkind)

原 `vibeflow.graph` 下的 `flow`、`join`、`duplicates`、`planned` 和 `nodeset_types` 检查改用 `vibeflow.workflow` Ruleset，局部调整可以按调用路径覆盖参数。Rule finding 使用 `object_type`、`object_id` 和 `suggested_fix_type`，诊断码写入 `code`，定位写入 `source_location`。Python 的 `HealthFinding` 和 `QualityFinding` 构造参数及报告统一用 `code`。通用诊断可以省略 `object_type` 和 `object_id`。报告里的 `definition_id` 标明产生诊断的 Rule；Ruleset 仍用 `rule_id` 选择 Rule。实现度量规则的诊断记录使用 `vibeflow.implementation_diagnostics.v2`，其中的诊断编号也统一为 `code`。

## 参数与编译图

| 旧写法或字段 | 迁移操作 |
| --- | --- |
| 调用对象顶层的业务参数 | 把值移到该调用的 `config`。同时从两处赋值时，核对原先实际生效的值 |
| 扁平作用域、`global_config.values`、`override_child_config` | 作用域值写到 `global_config.config`，覆盖提示使用 `allow_config_override` |
| 边数组 `[from, to]`、旧端点或旧布尔角色 | 用 `from`、`to`，按原有能力选择 `vibeflow.edge.schedule`、`vibeflow.edge.transfer` 或 `vibeflow.edge.schedule_transfer` |
| 边上的顶层 `when` | 移到标准边的 `config.when`。自定义边可以在 EdgeType 中定义自己的配置、条件和有效行为 |
| 已编译边和 Architecture 中的 `when` | 从 `condition` 读取可分析的条件，从 `condition_text` 读取展示文字 |
| 编译图的多组边列表 | 读取 `edges`。每条边有布尔字段 `schedule`、`transfer` 和解析后的条件。Python 编译对象通过 `edge.source`、`edge.target` 访问端点，JSON 使用 `from`、`to` |
| EdgeType 描述符的 `effects` | 改用 `produces` 和 `runtime`，见[定义边类型](plugins-and-integrations.md#定义边类型) |
| 主线诊断的 `details.mainline_variant` | 从 `details.mainline_path` 读取原有的节点路径 |
| Node 实现的固定 `schedule: "inline"` | 删除该字段。在边上选择有调度能力的 `edge_type` |
| 架构正文中的逐调用规则、NodeType 绑定与可用资源目录 | 刷新架构后运行 `details_command`。本次快照的局部规则覆盖可在 HTML 节点详情中查看。Config 中的规则选择仍用 `rulesets` |

JavaScript 的 `afterCompile` 插件和自定义图规则可按上表更新对边记录的读取。Python AOT 旧包可用自带的运行器继续运行。使用新工具加载时请重新构建。重新发布预览会生成新版快照，旧历史由配套查看器读取。

例如旧写法 `{"from":"choose","to":"save","when":"ready == true"}`，如果原来既调度又传递数据，改成以下写法。

```jsonc
{"from":"choose","to":"save","edge_type":"vibeflow.edge.schedule_transfer","config":{"when":"ready == true"}}
```

逐条核对旧边的业务意图。跨条件分支的辅助数据边写 `edge_type: "vibeflow.edge.transfer"`，由分支本身的调度边触发。每个汇合默认由任一已激活的调度边触发，等待所有调度前驱时写 `join_policy: "all"`。迁移后重新构建 Python bundle 和 JavaScript AOT。已生成的 JavaScript 包携带构建时的调度代码，需要用新产物重新部署。对同时提供 Node.js 和浏览器实现的 Node，请使两端的 `completion` 声明和实际返回方式一致。

Python AOT 的 `create_runtime(global_config=...)` 和 JavaScript 构建 SDK 的 `global_config` 选项接受平铺的业务值或 `{"config": {...}}`。旧键 `values` 和 `override_child_config` 会报出迁移提示。业务字段也叫 `values` 时，写成 `{"config": {"values": ...}}`。

## 项目与资源

| 旧机制 | 迁移操作 |
| --- | --- |
| 无项目、单层 root 或 root path 为点目录 | 在项目配置中注册独立子目录 root |
| `policy`、`quality_enabled`、`quality_structure` | 在 `project_rules.jsonc` / `root_rules.jsonc` 中选择规则及参数 |
| `structure_roles` / `enforce_role_imports` | 用资源引用 Rule 配置源码依赖政策 |
| 独立扫描、`--exclude-dir` / `--exclude-path` 与全局质量阈值 | 按对应 layout／源码 Rule 设置目录用途与质量参数 |
| Plugin 导出业务 Node | Node 移入 `nodes/`，以 `id` 声明、`node_type` 引用类型；Plugin 提供 NodeType |
| 业务 Node 的 `flow_kind` 和通用 `vibeflow.node` | 选择对应的 `vibeflow.type.*`。旧 `io` 用 `vibeflow.type.io`，宿主 IO 用 `vibeflow.type.host_io`。对照当前有效规则，局部规则有例外时保留显式 `rulesets`，原来为空时用 `[]` |
| 计划节点的 `flow_kind` | 计划叶节点填写 `node_type`，计划 Nodeset 和 Loop 使用复合块的 `definition_id` |
| 调用点 `type_used` | 使用 `definition_id` 引用业务定义，保留调用自身的 `id` |
| Nodeset 定义与调用混用 | 用 `type_key` 标识 NodesetType，调用通过 `definition_id` 引用 |
| Plugin 实现分散 | 将入口、贡献和支撑源码放入 `plugins/<包名>/`，按整包选择 |
| 跨 root 私有实现复用 | 提取为项目共享资源，或按明确用途配置对应跨 root 规则 |
| 隐式独立库引入 | 在 workflow 的 `base_lib.modules` 中列全直接与间接依赖；Plugin 私有库随整包选择 |

先建立 root 并登记用途、Target 与工具链，再整理资源归属，最后更新类型、调用和规则选择。配置示例见[项目治理](project-governance.md)，规则数据接口见[Rule 与 Node](rules-and-nodes.md)。

## 输入与宿主边界

旧 Host Extension 与通用宿主注入接口已退役。把业务端口收发、DOM、应用队列和关键生命周期移入普通 Node。应用可将活对象作为运行输入传入，同进程或进程间的独立 Workflow 协作使用专用 `context.workflow` 接口。端口与宿主接入代码见[Workflow 协同](workflow-coordination.md)。

## 并发与异步

旧 `task_manager`、`vibeflow.task_manager`、`task_targets`、TaskRef/TaskController/TaskOutcome、`context.tasks` 和 `async_max_workers` 已退役。普通并发把工作节点放入 `pipeline.nodes`，补齐“分发 → 工作 → all 汇合 → 结束”的调度边，以分发调用的 `config.max_concurrency` 配置额度。需要由业务决定等待或取消哪些分支时，使用 Concurrent 的外层 `manage_tasks` 回调。配置见[并发与汇合](graph-concurrency.md)。

原 `vibeflow.type.decision` 节点改用 `vibeflow.type.process`，保留业务定义的 ID 和输入输出，将条件写在边的 `config.when`。自定义条件规则可读取调度边上的有效条件。[条件边](workflow-and-config.md#条件边)

等待消息、等待独立实例的 Python workflow 声明 `entry_mode: "async"`；等待 Node 改为 `async def run_pure` 并 await，SDK 使用 `run_async()`。普通值立即返回的计算流程保持 sync，跨 workflow 同步调用使用 InvokeSync。

进程启动配置使用 `launch.kind: "process"`；同进程使用 `"in_process"` 并显式绑定目标描述与执行方法。底层 Python HTTP Client 使用 `await WorkflowClient.open(...)` 或 `await WorkflowClient.from_environment(...)`；call/wait/receive/kill/flush/finish 均 await，send 立即交接，再由 flush/finish 等待完成。

升级 HTTP 协作时，请一起更新服务与 Python／JavaScript 客户端。直接使用 HTTP 协议的宿主用 `receive_ready` 等待邮箱可读，再用 `receive` 立即取信。带正数 `poll` 的 `receive` 请求会收到 `VF_RECEIVE_WAIT_REQUIRED`。 [HTTP 协议](workflow-coordination.md#外部宿主的-http-接入)

`runtime_dispatch` 推断字段及展示已退役；执行锁、调度、异步所有权与清理继续使用各自接口。

## 重新构建与审阅

迁移后执行适用的 validate、quality 和 build，并运行工作流执行探针。审核材料使用 review 的 HTML 快照，交付方式见[本地预览](local-preview.md#生成与交付审核材料)。
