# 系统架构

本文面向 VibeFlow 内核设计与维护人员，说明稳定分层和信息来源；用户项目开发使用 `distribution/docs/user/`。

## 分层

```text
Tooling → Python Target / JavaScript Target（按命令分派）
Tooling → Block Compiler / Core / Target 共用支持 / Coordination
Python Target / JavaScript Target → Block Compiler / Core / Target 共用支持
Block Compiler / Target 共用支持 / Coordination → Core
```

- **Core**：语言无关模型、契约、有效图、图算法、finding，以及 Rule/Ruleset 的选择、组合、参数覆盖、类型化资料和执行计划；不定义具体内置规则或质量判断。
- **Target 共用支持**：项目 Target 身份、公共 Rule 声明、检查算法、事实模型、政策、Records 与装配辅助。各语言 Target 按需提供实现。
- **Block Compiler**：把 Core 已编译的有效图转换为公共 `WorkflowPlan` / `BlockPlan`，并提供可移植计划的编解码。应用层和 Target 都可以调用它。
- **Python Target**：Python 插件 SDK、按 workflow 装配的内部 NodeRegistry、直接与延迟绑定、源码服务、Rule handler、执行帧、Runtime 与目录 AOT。
- **JavaScript Target**：JS/TS 插件 SDK、worker 中的声明与函数绑定、源码服务、Rule ABI、BindingPlan、AOT emitter 与工具链协议。
- **Coordination**：本机协议、客户端、邮箱、启动握手和实例状态；不解释业务图，不建立运行组，也不托管子进程清理。Target 宿主适配接入各自执行器，命令与配置编排留在 Tooling。
- **Tooling**：workspace 与 workflow 文件、选中插件装配、CLI、架构展示和 Target-specific Application 编排。独立 `tooling/architecture` 从准备事实统一组装 workflow、Nodeset、资源关系和项目索引，不承担源码发现、规则执行、编译或启动。

Core 接收可移植声明、源码定位与事实，将 Config 和资源契约解析为有效图。Python 的调度器和 JavaScript 的生成模块执行各自的语言绑定与业务实现。Target 可依赖 Coordination，Python 的宿主适配使用它，JavaScript 的 Node 与浏览器运行使用 JS 协调组件。Python 内部 NodeRegistry 服务于本次装配，JavaScript 通过声明加载、导出身份和 BindingPlan 绑定。业务 Node 与独立 BaseLib 从标准目录发现，Plugin 整包贡献类型、规则、数据 schema 及私有支持资源。

内置与外部贡献经过同一校验、冻结、来源记录和冲突处理，一次合并为 Catalog。默认资源不会由 Core evaluator 或 Target adapter 再次注入。绑定保留 canonical Descriptor，只补充实际路径、导出对象、配置和实例，不转换为旧 Registry metadata。实现由贡献来源及实现身份解析，内置 ID 没有执行优先权。

项目 Target 标识由 `targets/shared/project_target.py` 定义，Workspace、CLI 和插件归属共用。Tooling 按选中的标识加载命令与资源适配器，AOT 发布使用各自构建器提供的清单契约。

## 唯一有效图

Core 在拓扑分析前解析调用契约。资源准备从所选 Plugin 的目录绑定 NodeType 引用的 FlowKind。Core 调用与 FlowKind 绑定的声明校验、图分析和执行规划。Python 和 JavaScript 从各自的 `flow_kinds/` 加载插件的注册入口并绑定本语言的执行实现。Loop 和 Concurrent 的共同类型声明和图约束由 `extensions/` 提供。Core 与 Targets 共用编译契约和公共计划。跨 Target 的项目清点保存未绑定的类型声明，所选 Target 在 root 和 Workflow 资源准备时绑定类型。NodeType 继续提供局部规则和外观默认值。业务 Node 声明契约、实现、completion 和操作清单。Loop 的两端实现只使用业务 Node 返回的循环选项。

Core 将 `link` 绑定到使用同一种公共执行计划的子图。计划依据子图契约提供输入键和多值输入项。链接单个 Node 时，声明为 `all` 的端口接收一组值。链接 Nodeset 时，公开端口的值保持原样。Target 负责将这些事实转为本语言的输入表示，并使用同一个链接执行入口落实映射、子图执行及外层输出校验。

普通 `link` 调用 `link_inputs` 后执行子图一次。复合 FlowKind 可通过 `composite_runtime` 绑定生成器策略。Target 执行业务 Node 取得选项，再调用 `link_inputs`，把选项和映射后的输入交给插件。策略通过 Python 的 `yield from context.run_child(values, segment)` 或 JS 的 `yield* runChild(values, segment)` 请求执行已绑定的子图，取得其公开输出。同步和异步入口共用同一个策略导出。`segment` 可为重复调用补充追踪路径。策略返回供 `link_outputs` 处理的值，Target 按普通节点的输出契约校验映射结果，随后向下游分发。随包提供的 Loop 与项目文件中的插件遵循同一契约。

- implemented Node 从唯一权威的 NodeDescriptor 继承，Registry 只绑定实现，不读取实现类内的元数据；
- Nodeset 调用从 NodesetType 定义继承；
- planned 与系统调用使用 Config 契约。显式环路、边角色和 Target 能力等编译约束，以及运行时输入输出契约，独立于可选择的 Rule。

编译结果携带有效图和编译拓扑。Runtime、AOT、review、Architecture 和静态检查消费同一份有效事实，避免调用点与类型登记形成两套真相。

连边使用插件贡献的 EdgeType。资源准备绑定实例参数和可执行事实，图规则通过调度、传输和可选性分析跨边关系，Target 根据处理函数的返回结果执行具体路线。外观规则由同一类型贡献，经 Architecture 解析后交给 HTML。各阶段的实现位置见[边类型](edge-types.md)。

一次操作中，Core 按定义可见范围和实际端口契约共享 Nodeset 定义表，根图和子图分别编译拓扑。两个 Target 将调用路径上的参数和规则效果绑定到相应的调用。编译命名入口时，Core 保存已校验的节点、路由和有效端口。规则检查、计划生成、架构输出和源码运行直接读取该结果。Python AOT 的原生快照通过引用保存共用的定义，公共计划保留各个调用路径及其参数。

公共 `pipeline.inputs` 的每项必须声明布尔 `required`。Core 是输入合同的权威，portable plan 直接投影 key、type、required 及顺序；低层 supplied 输入也必须与原声明一致。Python 原生 Runtime 与 JavaScript 执行都先拒绝未知键，再检查必填键；空声明只接受空对象。Nodeset 和 Loop body 使用同一输入模型，外层 requires/provides 继续使用 cardinality，不互相替代。

## 公共计划

Workflow ABI 版本见[版本表](../../distribution/docs/user/rule-system-migration.md)。公共计划保存端口、复合调用、插件参数、SourceRef、effect scope 和执行锁。路线保存端点、有效参数、条件、`produces` 和运行引用。Block 保存入口、出口、端口、步数上限、锁和所需 Target 能力。命名入口保存起点、可达节点和显式端口覆盖，投影后的 BlockPlan 根据调度事实和调用的合流策略派生就绪条件。调用计划保存 `flow_kind` ID、所需 Target 能力及可选执行作用域的源码定位。Python 用 `ExecutionPlan / NodeFrame` 把实现、全局配置和 stub 来源绑定到公共计划。JavaScript 的 BindingPlan 保存 AOT 生成需要的语言绑定。

公共 `compile_workflow(compilation)` 直接消费 Core 返回的 `CoreCompilation`。命名入口编译保留整图拓扑用于展示，并记录已检查的入口和调用范围。计划只收录对应入口中已经通过执行检查的调用，其他入口的执行事实在展示中为未知。

Python AOT 用公共计划执行，通过原生配置快照支持调用参数覆盖、全局配置和 stub 定位。原生快照保存根图和共享的 Nodeset 定义表，参数按实际调用路径绑定。源码和 AOT 由同一运行入口绑定停止信号、创建运行插件、绑定 Node 实例和释放插件。由调用方注入的插件注册表仍由调用方管理。

Python 运行绑定直接保存在执行帧，`ExecutionPlan.block_id` 对应可移植 Block。旧 `PythonBindingPlan`、`PythonCallBinding`、`PythonBindingError` 以及 `ExecutionPlan.binding_plan / python_bindings` 已退役，维护原生执行时以实际计划和帧为准。

Python 和 JavaScript Target 使用相同 Core 语义，但分别声明可执行 feature。Target 不支持的 implemented 语义以稳定 finding 拒绝；planned 内容仍可进入架构审核。

## 规则与 Node 声明

公开规则模型位于 `vibeflow.core.rules`。`selection/static` 与 `selection/dynamic` 只读选择来源，`selection/resolve.py` 统一默认、继承与完整替代。`planning.py` 一次解析调用路径上的规则选择和接管边界，供报告、查询和执行任务使用。Targets 负责语言事实与绑定。内置及所选 Plugin 的 `workflow_default` Ruleset 贡献根默认，不向 Config 递归注入规则。

共享层维护共同采用的图、Node 源码、项目质量和治理 Rule 声明，也负责装配内置 Plugin。各 Target 的 `rules/` 提供语言专属实现及绑定，`rulesets/` 提供各自的组合与阶段默认。用户可通过插件贡献规则。Core 执行规则计划，Target 的 `quality/` 准备事实、执行上下文与报告，Tooling 负责项目资源和清单。根目录 `repo_check/` 是独立仓库自检工具。

NodeType 提供局部默认，业务 Node 可以显式替换，调用 Config 缺省使用默认、非空完整替代、`[]` 取消当前调用的局部选择。Workflow 缺省使用静态默认；NodesetType 缺省继承，显式选择接管内部。Node 局部与所属图规则共同生效。父图保留子调用外部契约，内部由子选择负责。

图 Rule 的背景资料与负责范围分开：`current_graph` 逐图检查，`effective_subtree` 在范围入口执行一次，显式子选择停止遍历。每个完整图级 Ruleset 依赖计划只有一种图范围，Records 在显式同范围依赖中传递。范围规划先避免重叠，再由统一执行器复用等价 source 计算。

图 Rule 的共用事实和源码质量的数值阈值由 `targets/shared/` 装配，两端各自提取语言指标并提供当前调用或声明的上下文。Root 与子图事实使用相同字段，规则接管边界由 Core 的范围计划决定。

Node 公开上下文只含当前声明、调用、实现/继承实现及实际 helper 闭包，不含其他 Node、全图或 Catalog。源码、AST、引用和归属遵守同一符号边界，保留真实位置。Target 内部继续分析真实模块初始化和资源归属；原生解析、绑定、编译错误独立于规则选择。

Rule 的入口是 `check(context, inputs, params)`。Rule 与 Plugin ABI 版本见[版本表](../../distribution/docs/user/rule-system-migration.md)。内置 Workflow 由明确的分析、叶检查、汇总和 Records 依赖组成，保留统一执行器和诊断。公开上下文只读，可信扩展仍可访问文件系统，不构成安全沙箱。设计理由、范围示例、目录职责与回归依据见 [Rule 机制设计](rule-system.md)；插件定义与使用见 [用户规则手册](../../distribution/docs/user/rules-and-nodes.md)，升级见 [迁移手册](../../distribution/docs/user/rule-system-migration.md)。

## 插件装配与多文件源码

公开 Plugin SDK 分别由 Python 和 JavaScript Target 提供，Core 定义可移植贡献模型、合并和校验。编译与运行扩展通过受支持的生命周期入口接入。Tooling 先读取原始 workflow 的插件选择；Target 加载受信插件入口及其直接导入，取得固定资源和实现绑定。`ContributionBuilder` 校验并冻结为 `PluginContributions`，内置资源与选中贡献合并为本次 Catalog，再解析工作流引用。加载和声明错误是装配根因；后续阶段在资源集合有效后进行。不同 workflow 的 Catalog、配置和生命周期实例相互隔离。

Core 为插件审查与实际解析提供相同的有效配置和声明默认值。`planned` 选择可以单独进入审核和构建清单，只有生效的可执行插件才绑定实现。

可执行资源将 `implementation_files` 归一化为 ImplementationDescriptor 的显式源码引用，SDK 路径相对声明模块。Target 保存声明、入口、支撑文件、独立库、符号及真实导入边，并区分引用关系和所有权。业务 Node 与生命周期 Plugin 用 base_libs 引用库；Plugin 私有库及支持代码必须留在自身包内。

PluginContributions 同时保存插件包声明来源。declaration_rulesets 审查包声明，Plugin rulesets 审查 compiler/runtime 实现。各资源明确选择自己的规则；共享文件分别按所属资源检查，默认 maintainability 使用逐文件指标和 500 行上限。AOT 根据实际运行引用打包代码，登记的未使用文件仍作为审查资料。

## 架构事实

两端在 Tooling 的语言适配器中把当次已准备的图、声明、来源和审查发现交给 `tooling/architecture`。Workflow Architecture 从两端有效图和已解析路由读取边事实，保留条件、调度、传输、分发分类以及匹配的数据端口。入口和出口使用 Core 的 FlowTopology。

根图按调用路径解析锁和 FlowKind 的执行计划。Block Compiler、Target 子图验证和架构导出复用对应路径的已检查结果，保留继承锁。架构中的 Nodeset 定义展示结构和定义内部的锁，`contains_global_state` 为 `null`。根图节点和子图的 `call_execution` 记录每个调用的生效锁与 Global State 使用情况，预览在展开对应调用时读取这些结果。JavaScript 产物根据已验证的计划引用加入实际使用的运行模块。

| 产物 | 维护范围 |
| --- | --- |
| `PROJECT_ARCHITECTURE.jsonc` | 工作区索引，记录顶层目录、已注册的 root、各 workflow 的位置、入口、协作关系、架构文档登记和资源归属与采用关系。预览的项目总览使用同一投影。 |
| 每个 workflow 的 `ARCHITECTURE.jsonc` | 记录入口、有效调用与边、契约、Nodeset、协作操作及源文件定位。`node_definitions` 和 `node_types` 保留图内引用的定义；`implementation_graph` 记录相关实现、归属、库及源码依赖。JS 审查发现可见于 `rule_checks.findings`。 |
| `snapshot.js` | 离线预览记录，包含 workflow 架构正文、视图、关联及独立的 `node_rules`，供卡片显示规则覆盖及来源。 |

调用参数的 Config 来源取自所在图的 `source`，根图在 `workflow.source`，子图在 `nodeset_types` 对应的 `body.source`。边的 `transfers` 引用已匹配端口，`provider` 对应源调用的 `provides[].key`，`requirement` 对应目标调用的 `requires[].type`。`workflow_operations` 和 `call_execution` 以 JSON 编码的调用路径为键，例如 `["child","notify"]`。

NodeType、业务 Node、BaseLib 与 Plugin 共用展示解析，按系统样式、协作操作、类型和资源声明、状态、调用样式合成并记录逐字段来源。资源选择覆盖颜色，声明指定形状与图标；执行身份、效果约束和状态标记独立保存。

有文件来源的工作区导出在 workflow 正文中生成 `details_command`，按需查询有效 Rule/Ruleset、NodeType 的默认规则绑定及当前 Config 的可用声明目录。这些查询数据由 `workflow-details` 从同一套资源准备、规则规划和声明遍历接口取得。实际检查结果由 `review` 报告，JS 的逐项记录位于 `validation.rule_checks`。命令及输出见[维护架构产物与查询详情](../maintainers/development.md#维护架构产物与查询详情)。

结构变更写入 Config 与资源源码，再重新生成。`export-architecture --check` 核对结构、生成头和规范排版，比较结构时忽略合法 `load_state` 值之间的观察差异。

公开状态范围模型位于 Core/Tooling 共享边界，使 Python 与 JavaScript presenter 使用相同 coverage ID，同时只报告本次命令实际完成的检查。

并发工作使用普通节点和显式边：分发、工作、统一 all 汇合、结束。所有分支接受相同的断路检查；取消和真实清理由 Target 调度器持有，不再存在独立任务管理层。

当前并发编译、Runtime/AOT 实现位置和退出顺序见[普通图并发设计](graph-concurrency.md)，维护时应同时核对公共计划、分发局部额度、SDK 操作归属及最终收尾边界。


## 双语言计划与 AOT

`core.graph_calls` 统一实际调用身份、子图、Loop、配置继承。Rule 在相同身份之上补充未调用定义的审查范围；它们不会成为执行调用。Block Compiler 生成可序列化及读取的 WorkflowPlan/BlockPlan，实际并发执行由 Target 的通用图调度器持有。

Python 将准备与装配分开。构建保存共同计划、有限的原生图和编译记录以及已选定的块记录。源码与目录 bundle 共用装配函数及块包装函数。调用时绑定节点实例、独立参数容器和活对象，按现有执行选项进入同一个图调度器。

Python 普通节点与计划 stub 共用一套钩子、运行轨迹和失败记录。同步和异步用各自的锁等待方式进入同一节点帧收尾流程。在节点退出时先记录全局状态退出，再释放所持的锁并保留主错误。

Python 的文件收集、快照编解码、加载 API 与 CLI 属于 Tooling。源码、wheel 和 ZIP 发行通过同一构建入口读取框架资源。两种 Target 共用 `targets/shared/aot.py` 与 `aot_publish.py` 的清单结构、暂存和原子发布。写入与校验使用同一份 Target 清单契约。Python 格式定义位于 `tooling/application/python/bundle_manifest.py`，JavaScript 格式定义位于 JS Target 的 `build/manifest.py`。JavaScript 发射和打包由 JS Target 的 `frontend/`、`build/` 承担，项目层的准备与调用由 JS Tooling 编排。Python 用显式 JSON 字段保存一份根图和一张 Nodeset 定义表，调用块按类型引用定义。产物另存一份基础检查报告和各入口的 delegated CLI 额外问题，加载后按选定入口合成运行报告。

JavaScript 构建期绑定 Node import，并生成块定义、命名入口、路由与调用表。同步和异步入口共享根运行、节点与子图的钩子顺序、主错误处理和资源收尾。同步入口直接执行，异步入口处理等待、并发和取消。端口自身的 schema 优先。等价块定义可由多处调用复用，参数按调用点装配，路径和调度状态随每次调用创建。

命名入口和目标的纯解析位于 `core/workflows`，入口范围与调用授权写入公共计划。授权由显式 Rule Record 折叠，不由 `flow_kind` 或外观产生；Python 上下文与 JS 生成模块执行同一有效权限。端口收发改为普通 SDK Node，执行器和计划不再保留原生 IO 分支。

## 展示产物边界

`tooling/application/presentation_targets.py` 协调项目索引的跨 Target 资料准备。`tooling/presentation/preview/` 负责从有效图提取节点规则详情、序列化快照及维护索引。数据发布与网页安装分开。`review`、`build` 和 Python 源码运行生成离线 HTML 审查材料。AOT 产物运行沿用构建时的计划。

HTML 源码在 `tools/workflow-viewer/`，项目根入口由安装生成。快照导出、查看器和索引重建使用同一版本。浏览器从本地快照绘制流程、所用资源及 workflow 关联，并按 Architecture 中已解析的样式展示边。 [本地预览维护说明](../maintainers/local-preview.md) · [当前快照版本](../../distribution/docs/user/rule-system-migration.md)

JavaScript 的通信客户端与宿主源码集中在 `targets/javascript/resources/coordination/`，发行时仍交付原公开模块路径。

协作合同、原生异步执行和宿主边界见 [Workflow 协作设计](workflow-coordination.md)。
