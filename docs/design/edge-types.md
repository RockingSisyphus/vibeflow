# 边类型的绑定、执行与展示

本文记录 1.8.0 的实现。配置写法和插件示例见[连边配置](../../distribution/docs/user/workflow-and-config.md#控制与数据)与[定义边类型](../../distribution/docs/user/plugins-and-integrations.md#定义边类型)。

## 注册与绑定

1. 插件用 `ContributionBuilder` 贡献 `EdgeTypeDescriptor`，可同时登记 `bind` 和展示投影函数。类型 ID、默认参数、Schema、运行处理函数的 `SourceLocator` 和外观均由插件提供。标准边的声明在 [extensions/edge_types](../../src/vibeflow/extensions/edge_types)，两个 Target 从各自的装配入口选择对应的 Python 或 JavaScript 处理函数。
2. [Config 解析](../../src/vibeflow/core/config/edge.py)读取 `from`、`to`、`edge_type` 和原始 `config`。[资源准备](../../src/vibeflow/tooling/project/resources/prepare.py)装配当前 Workflow 的 Catalog，再用 [bind_edge_types](../../src/vibeflow/core/descriptors/edge_types.py)绑定根图和已导入的 Nodeset。缺少类型的错误指向原配置字段。
3. 绑定先合并类型默认值与实例参数并检查 Schema，再调用可选的 `bind(config)`。绑定得到的 `EdgeBinding` 保存运行用的有效配置、`produces`、可分析的 `Condition` 和条件说明。标准边的 [when 解析器](../../src/vibeflow/extensions/edge_types/_standard.py)将字符串转成同一份便携条件。Core 处理归一后的条件，其他插件可用自己的参数得到同一结构。

## 图事实与执行计划

[EdgeFact 与能力投影](../../src/vibeflow/core/edge_facts.py)定义通用语义。`target.trigger` 参与调度连通、分流和汇合，`target.input` 参与数据匹配和联合就绪，`event.*` 供运行时记录事件。图规则读取绑定后的事实、允许的输出键和可选性。需要分析多种边之间关系的规则留在通用 Workflow Ruleset。某一种类型独有的可选检查由该插件贡献。

[Block Compiler](../../src/vibeflow/block_compiler/compiler.py)将端点、有效配置、条件、能力和运行函数引用写入 `RoutePlan`。命名入口按调度事实选范围，两端按计划计算就绪。计划的通用结构检查由 `WorkflowPlan.validate_structure()` 负责，Python AOT 反序列化和 JavaScript AOT 发射分别在原有接收边界调用它。

源节点完成且条件命中后，Python 调度器和 JavaScript 的 AOT 调度路径都会调用该路线的处理函数。处理函数接收实例端点、可用输出键、条件值和有效参数，立即返回触发、输出和事件。Target 核对返回值与已声明的事实。合法的触发和投递按目标汇总，重复触发与同一份输出在该次完成时各交付一次。部署按构建时已保存的绑定工作。

条件键取输入项的实际 key 或源节点返回的输出 key。当前同名时，Python 的输入覆盖输出，JavaScript 的输出覆盖输入。编写跨 Target 示例时使用不同的 key；修改此处时同时核对两端的条件求值和既有用户行为。

## 内置定义和关系归属

| 类型 | 贡献者 | 职责 |
| --- | --- | --- |
| `vibeflow.edge.schedule` | schedule 插件 | 只触发下游 |
| `vibeflow.edge.transfer` | transfer 插件 | 只传递匹配输入 |
| `vibeflow.edge.schedule_transfer` | schedule_transfer 插件 | 触发并传递匹配输入 |
| `vibeflow.edge.concurrent_manages` | Concurrent 插件 | 记录外层回调可管理的任务 |
| 资源与 Workflow 关系类型 | 各自的关系插件 | 文件与资源依赖、插件贡献及 Workflow 交互 |

Concurrent 管理线、资源关系和 Workflow 关系使用各自的关系集合。Concurrent 在绑定链接体时提供 `LinkedRelation`，Architecture 按实际调用路径记录端点。资源与 Workflow 关系插件注册投影函数，将各视图的事实转为带类型 ID 的关系记录。这些展示关系没有运行处理函数。

## 外观与共享出线

[graph_facts.py](../../src/vibeflow/tooling/architecture/graph_facts.py)为每条执行边准备 `conditional`、`dispatch`、`join` 和归一后的 `condition`。它按类型声明的顺序应用外观覆盖，再把线型、箭头、标签及分组写进 Architecture。命名入口按该入口可见的边计算分流事实。

`shared_outlet.match` 决定哪些边可参与共享出线。`group_by` 取上述事实作为分组键。组内要求同一源节点、同一完整共享出线声明、所选事实相同，并至少连接两个不同目标。标准调度边和调度传输边共用同一声明，按规范化的 `condition` 分组。自定义组有不同条件时，条件文字留在各分支上。

Architecture 的 `edges[].presentation` 提供单边外观，`edge_groups` 提供共享线段、分叉点及成员，`dispatch_pairs` 提供同源边之间的关系。查看器按这些记录布线并处理点击。Concurrent 管理线与资源关系也通过已解析的样式绘制。维护入口见[本地预览实现](../maintainers/local-preview.md)。

## 维护验证

- [路线与自定义 EdgeType](../../tests/e2e/test_route_roles.py)覆盖两端的配置、绑定与执行，包括纯传输、可选触发、自定义样式、事件与缺少插件的诊断。
- [条件分组与管理关系](../../tests/e2e/test_managed_concurrency.py)通过真实导出和浏览器检验共享出线、分支、选中详情及展开后的管理范围。
- [综合数学沙箱](../maintainers/comprehensive-math-sandbox.md#自定义边怎样定义)提供完整的 Python 和 JavaScript 插件、配置与运行示例。
