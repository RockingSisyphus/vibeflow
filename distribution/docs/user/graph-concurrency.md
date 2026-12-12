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

普通节点可分发工作，也可使用 `join_policy: all` 等待所有直接前驱本轮完成。多值输入使用 `cardinality: all`，保留完整 envelope；结果按图中节点声明顺序交付，不按实际完成先后排序。收集节点完成后可以直接分发下一轮工作。

同一前驱到汇合点有多条调度边时，任意一条触发就算该前驱到齐。如果两个必等的前驱只会在互斥条件下到达，Workflow 规则报告 `GRAPH.JOIN.ALL_BRANCHES_MUTUALLY_EXCLUSIVE`，并列出冲突的边。例如，轻量订单直接到达汇合点，重型订单经人工审核再到达时，汇合点应使用 `any_active`。如果运行实际耗尽了可执行的调用却没有到达当前图的结束节点，执行器报告 `VF_END_NOT_REACHED`。

标准 Workflow 规则用警告 `GRAPH.JOIN.FORK_CONFLICT` 提示同一节点在多前驱 all 汇合后再次分发多路。分支无法到达结束节点仍是 `GRAPH.FLOW.CANNOT_REACH_END` 错误。

这里的连接均使用带调度能力的 EdgeType。仅传数据的边使用 `vibeflow.edge.transfer`。每个工作节点须有调度路径经过收集节点到达结束节点。

条件分流由调度边的 `config.when` 表达。例如同一字段分别等于 `"accept"` 和 `"reject"` 时，本轮最多触发一条路。若两条边可以同时触发，或因为条件比较不同字段而无法证明互斥，缺少汇合的提示会列出具体边。HTML 用紫色底框标注条件，线条样式同时区分条件触发、并发、可能同时触发和仅传递数据。

同一个条件可以写在多条出边上。例如 `group == 'expanded'` 同时启动平方项和乘积项，`group == 'managed'` 同时启动并发择优和常数项。各组用自己的 `all` 汇合，后续公共节点收到任一组结果即可继续，使用默认 `any_active`。标准边按实际条件标记共享出线，配置中只需为组内各边填写相同的 `config.when`。查看方法见[本地预览](local-preview.md#浏览流程与资源)。

控制和数据来自不同分支时，已触发的调用会等必需输入到齐再运行。等待输入、等待汇合前驱和等待分发名额都不占用执行名额。

如果 A 要先拿到 B 的数据才能运行，而 B 要等 A 完成才会被触发，校验会报告 `GRAPH.READINESS.DEADLOCK`，并列出互相等待的调用和数据类型。报告会考虑可以解开等待的备用触发或输入来源。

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

## 用外层回调管理一组任务

需要按业务结果决定等谁、继续谁或停谁时，定义一个 `vibeflow.type.concurrent` 类型的业务 Node，在异步 workflow 中把它的 `link` 指向一个 Nodeset。Config 仍用 `definition_id` 选择业务定义。

外层调度边可以带条件，按组选择是否启动这个 Concurrent。链接体用无条件调度边启动并汇合受管理的任务。展开后，蓝色虚线从外层调用指向它可以查看、等待和取消的任务。

Nodeset 有一个可执行的开始节点、至少一路独立任务和一个可执行的结束节点。开始和结束由节点类型的 FlowKind 确定，例如可使用 Terminal。用调度边从开始节点接到每路任务，再从每路任务接到结束节点。结束节点有多个调度前驱时使用 `join_policy: "all"`。每路任务可以是一个普通 Node，也可以是含多个步骤的 Nodeset。图可以照常展开。如果某路被取消或者失败，它收尾后仍会结算这次调度。结束节点可用可缺省的输入接收任务结果，也可从开始节点取得必需输入。空的开始节点还可按普通调度规则把子图的初始输入交给它直接调度的节点。

外层 Node 的 `run_pure`（Python）或 `run`（JavaScript）返回包含 `manage_tasks` 的对象。框架运行链接体的同时调用这个函数。回调可以直接返回结果，例如立即取消指定任务，也可以异步等待任务结果。回调只持有这次 Nodeset 调用中各路任务的 ID。

| 操作 | 含义 |
| --- | --- |
| `status(id)` | 查看任务当前状态 |
| `wait(id, timeout)` | 等指定任务完成，包括它的清理 |
| Python `wait_any(ids, timeout)` 或 JavaScript `waitAny(ids, timeout)` | 等指定任务中的任一路 |
| `cancel(id)` | 请求任务停止。需要确认退出时，随后等待该任务 |

超时以毫秒计，返回 Python 的 `None` 或 JavaScript 的 `null`。超时后由回调决定是否取消。终态含有 `id` 和 `state`，成功时还带 `outputs`，失败时带 `error`。回调可处理失败并继续等待其他任务，也可抛出错误，停止尚未执行的组内节点并等待已启动的任务收尾。

如果链接体先失败，框架会等待管理回调收尾。回调在收尾中抛出的异常会随原始失败一起报告，Python 记录在 `cleanup_errors`，JavaScript 记录在 `cleanupErrors`。

```python
async def manage_tasks(tasks):
    first = await tasks.wait_any(["cache", "search"])
    other = "search" if first["id"] == "cache" else "cache"
    if first["state"] == "succeeded" and first["outputs"].get("accepted"):
        tasks.cancel(other)
        await tasks.wait(other)
        return {"selected": first["id"]}
    second = await tasks.wait(other)
    accepted = second["state"] == "succeeded" and second["outputs"].get("accepted")
    return {"selected": second["id"] if accepted else None}
```

`link_inputs` 把外层输入映射给 Nodeset。`link_outputs` 收到 `{"body": ..., "result": ...}`，分别包含 Nodeset 的公共输出和回调返回的对象。它负责将两者映射成外层 Node 声明的输出。管理回调与链接体都结束后，外层节点才向下游交付结果。JavaScript 任务应通过 Node context 的 `signal` 响应协作取消。
