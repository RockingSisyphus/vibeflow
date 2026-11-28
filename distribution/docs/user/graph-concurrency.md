# 普通图并发与汇合

并发执行使用普通 Node、Nodeset 和正常调度边。每条执行分支通过显式下游连接到达结束节点。

```mermaid
flowchart LR
    dispatch[分发] --> a[工作 A]
    dispatch --> b[工作 B]
    a --> collect[统一收集 join_policy: all]
    b --> collect
    collect --> finish[结束]
```

分发与收集是不同的普通节点。分发节点通过输出和正常边激活分支；收集节点使用 `join_policy: all`，等所有直接前驱本轮完成后执行一次。多值输入使用 `cardinality: all`，保留完整 envelope；结果按图中节点声明顺序交付，不按实际完成先后排序。收集后需要再次分发时，增加独立的下游分发节点。

标准 Workflow 规则将同一节点既回收又分发报告为错误 `GRAPH.JOIN.FORK_CONFLICT`，分支无法到达结束节点报告为错误 `GRAPH.FLOW.CANNOT_REACH_END`；验证和构建均拒绝这两类配置。

这里的连接均设置 `schedule: true`。仅传数据的边使用 `schedule: false, transfer: true`。每个工作节点须有调度路径经过收集节点到达结束节点。

控制和数据来自不同分支时，已触发的调用会等必需输入到齐再运行。等待输入、等待汇合前驱和等待分发名额都不占用执行名额。

校验会联合分析调度与必需输入。如果 A 要先拿到 B 的数据才能运行，而 B 要等 A 完成才会被触发，Core 会报告 `GRAPH.READINESS.DEADLOCK`，并列出互相等待的调用和数据类型。可用的备用触发或输入来源会参与判断。

在分发节点的 `config` 中设置 `max_concurrency`，省略时默认 **8**，只接受正整数：

```jsonc
{
  "id": "dispatch",
  "definition_id": "example.dispatch",
  "display_name": "分发",
  "description": "分发本轮工作",
  "config": {"max_concurrency": 4}
}
```

该额度只约束这次分发直接激活的节点调用。若有 8 个工作节点、额度为 4，先启动 4 个，其余排队；任意一个实际退出并完成清理，就立即补入下一个，不等整批结束。就绪调用按入队顺序获得名额，等待期间不消耗工作线程。不同分发节点各自计数，嵌套分发也有自己的额度；不会从 `global_config` 继承一个全局上限。需要限制一整段多节点工作时，将这段工作组成普通 Nodeset，再由分发节点调用；其名额保持到整个 Nodeset 返回。Loop 同样按完整调用计算。

`max_concurrency` 由框架读取，不需要加入业务 Node 的 `params_schema`，也不会传给业务实现的 `params`。它可以通过普通 `node_configs` 对指定调用覆写。收集仍由下游 `join_policy: all` 节点完成，与队列容量无关。失败或取消后不再启动排队调用，已启动调用仍须完成真实清理。

`1` 表示这次分发逐个执行；大于实际调用数量时只运行实际存在的调用。`0`、负数、非整数、布尔值和 `null` 均非法，不用它们表示无限并发。多个来源激活同一调用时，该调用须同时满足各来源的额度，退出后一起释放。

依赖链自然串行，同层独立分支可并发。Python 使用线程执行同时就绪的节点；单个就绪节点可直接在调用线程运行。JavaScript 异步入口使用事件循环；同步入口保持同步调用约定，不提供 CPU Worker 并行。

节点只有在自身执行、`finally` 和 SDK 操作清理真正结束后，才向正常下游交付输出。失败触发同一工作流的协作取消；工作流等待已经启动的节点实际退出，再报告失败和清理错误。取消信号不能代替实际退出，不响应取消的操作仍由本次执行持有。JavaScript 的 `Promise.race` 失败方仍由当前节点持有至清理结束。

## 共享状态与执行锁

操作共享状态的调用可以声明静态命名的 `execution_lock`：

```jsonc
"execution_lock": {"key": "app.shared_state"}
```

同一运行协调域中，相同 key 互斥，不同 key 可并行。锁可声明在调用或所属图范围，保持到该范围的实际执行与清理完成。源码效果政策由所选 Ruleset 单独表达。

旧任务控制器的替换步骤见[迁移说明](rule-system-migration.md)。
