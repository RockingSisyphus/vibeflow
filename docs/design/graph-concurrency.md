# 图并发实现约束

配置示例与升级步骤统一放在[用户并发手册](../../distribution/docs/user/graph-concurrency.md)。本页描述框架实现，避免维护两份使用文档。

## Core 与公共计划

NodeCallSpec 描述正常调用，Nodeset 和 Loop 复用普通子图。断路检查沿调度边反向分析结束可达性。

Core 对同一调用发往不同目标的调度边成对分析。静态分析比较运行时使用的布尔值或字符串条件。相同字段的两个不同等值条件可证明互斥，相同条件和两个无条件出口可同时触发，使用不同字段的条件只能标为可能同时触发。纯传输边不参加分发。

标准 Workflow 规则按调度边的条件判断分流关系。对可同时触发或可能同时触发的边对，首个必经合流点需要有多条调度前驱并使用 `join_policy: all`。未满足时分别报告 `GRAPH.MAINLINE.UNDECLARED_SYNC_FANOUT` 或 `GRAPH.MAINLINE.POSSIBLY_CONCURRENT_FANOUT`，并列出相关边对。所有分支共用 `vibeflow.workflow.flow` 的可达性检查。多前驱 all 节点继续分发可同时触发或可能同时触发的边时，两 Target 共用的 join 检查产生警告级 `GRAPH.JOIN.FORK_CONFLICT`。

便携计划的 Block 种类为 workflow 和 nodeset。Loop 与 Concurrent 通过绑定在调用上的 FlowKind 策略运行链接的 Nodeset，两者使用同一种子图表示。Block Compiler 的公共计划只保存数据。Core 在编译时调用插件，再把图事实和执行请求交给 Block Compiler。计划 ABI 由 `block_compiler.model.WORKFLOW_ABI_VERSION` 定义。

## Target 调度

Python 的 [scheduler.py](../../src/vibeflow/targets/python/runtime/scheduler.py) 是唯一图协调器：共享一份就绪、输入、汇合和分发状态。sync 在当前调用内执行；async 由事件循环运行协程，并为普通同步节点持有线程。结果仅在实际执行和清理结束后交付。节点执行时继承 contextvars，锁租约覆盖正在运行的工作。plan、block、compiled 入口共用这个协调器；块记录绑定到公共块包装函数。

JavaScript 的 [AOT 生成器](../../src/vibeflow/targets/javascript/frontend/codegen_generator.py) 提前编译路由和汇合条件，[共享调度器](../../src/vibeflow/targets/javascript/resources/static_scheduler.mjs) 执行这些表。已启动的调用各发布一次完成通知，发生的错误在通知时登记。失败后向共享 AbortController 发出停止请求，并等待剩余调用结束。同步入口保持同步 ABI，不创建 Worker。

每条边在 Config 中声明调度和传递角色。入口投影、静态检查、Workflow 计划和架构展示读取同一份声明。两个执行器分别记录等待执行的调用、入边完成信号和输入 envelope。调度边登记等待中的调用，数据边补齐输入。默认 `any_active` 允许任一已激活的调度前驱触发，`all` 等待所有调度前驱。准入同时检查调用的输入、汇合和所属分发的额度。任务完成后重新判断等待中的调用。没有剩余任务能够推进时，本次块结束并按公共输出契约收集结果。all 交付保留每个 envelope，按节点声明顺序排序，且每轮消费已用的入边信号。

Core 对每个有效入口检查调度与必需输入是否互相阻塞。分析使用和两端相同的入口输入投递与汇合条件，把条件边和多个来源都当成可能出现的选择。在这些选择都已纳入后仍无法启动的混合依赖环，以 `GRAPH.READINESS.DEADLOCK` 报告。

配置层从每个调用的 config 提取 `max_concurrency`，编译为 NodeCallPlan 的独立字段，业务 params 不包含它。默认值为 8；父图的全局配置不传播此额度。每次普通分发创建局部准入计数，直接目标就绪后才占名额；完成线程 join 或调用 Promise 结算后释放，随后从队列补位。Node、Nodeset 和 Loop 使用相同的调用完成边界。不存在全局线程池、SDK 管理器或额外任务子图。

多个分发同时激活同一调用时，准入检查取所有所属额度的交集，并在实际退出后一起释放；使用分发对象身份去重，同容量的两个来源仍独立计数。

## 展示

共享 `node_presentation.resolve_presentation` 使用 Core 的分发分类和多前驱 all 汇合事实应用 NodeType 的并发形状。内置 Process 类型配置为双圆，Node 声明和调用级样式可以覆盖默认值。Python 和 JavaScript 的 Architecture 使用同一份边分类，预览读取架构边上的 `dispatch` 字段。起止、Decision 和复合块保留各自的默认形状。

## 完成与观察

Python NodeRunContext 只提供自身取消、能力访问与 trace。JavaScript NodeExecution 持有本次调用发起的 SDK 操作，包含 Promise.race 的未胜出操作。完成通知位于 finally 和能力清理之后；框架失败触发兄弟调用协作停止，仍等待不响应取消的工作实际返回。

Trace 的事件、计数和子图摘要在共用锁内更新；协调器维护调度状态。块失败回调的错误附在原始错误上，不能覆盖业务错误。Python 的执行锁释放和 JavaScript 的插件释放均发生在所属调用退出之后。

## 历史接口的迁移

原独立任务图、任务注册表、控制器、结果引用、线程池补位逻辑与专用图形已退役。配置解析对 `async`、`result_key` 和 `task_targets` 给出迁移诊断。现行工作由同一调度器按图启动，Concurrent 通过外层回调管理属于本次子图调用的任务。

## 维护验证

Config 解析、schema、调用配置覆写、便携计划及两 Target 的源码/AOT 必须保留相同额度。`max_concurrency` 是调度字段，不进入业务参数，不从父级 global_config 继承；同额度的不同分发也不能合并计数。相关回归位于 `tests/e2e/test_concurrency.py` 与 `test_sdk_configuration.py`。

发布前执行两个 [graph_concurrency 沙箱](../../sandbox/README.md)：非法图必须在公开 CLI 返回错误并停止构建，不能仅检查内部 finding 是否存在；正常案例必须检查真实启动、清理、补位与收集次序，不能仅依赖最终输出。两 Target 的集成入口自动包含这些沙箱，JavaScript 同时运行 Node 和 Chromium。发行身份与构建流程见[发行装配](../maintainers/release.md)。

## 可管理的并发组

Concurrent 是链接复合节点的 FlowKind。插件绑定普通 Nodeset，按开始、并行任务和结束的位置确定本次调用可管理的任务，两端共用同一份结构检查。链接绑定读取节点定义和子 Nodeset 的实际端口，校验汇合可接收取消后缺省的任务输出。执行规划和子图编译在同一编译会话内复用 Core 解析的拓扑，执行规划再筛出实际可执行的入口和出口。每路任务可通过 Nodeset 包含多步。外层业务回调选择等待、继续和取消策略，结束节点依旧按图中的调度关系汇合。

两端链接执行器允许复合策略监督指定子调用。执行器为受管理调用提供自己的取消信号和错误边界，并等待它实际退出。插件将已经收尾的状态交给外层回调，调度器沿原来的执行边结算和汇合。回调向外抛出失败时，立即通知执行器停止推进该组，已启动的任务仍完成清理。链接体先失败时，回调的收尾异常进入同一份运行时错误记录。外层回调和链接体均成功结束后，外层才向下游交付。

用户契约见[并发使用手册](../../distribution/docs/user/graph-concurrency.md#用外层回调管理一组任务)。[边类型重构计划](edge-types-plan.md)记录后续的 Architecture 关系与显示设计。
