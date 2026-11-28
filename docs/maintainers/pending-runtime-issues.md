# 待处理的运行问题

[待处理的项目问题](pending-project-issues.md)记录修复顺序和其他配置、维护事项。

## 已选中的分支缺少必需输入时报告成功

分支节点选中 A。A 要求恰好一个由 B 提供的输入，B 只在互斥的另一条分支运行，B 到 A 的边仅传输数据。默认校验和构建通过，诊断只提示分支条件值未被下游作为数据消费。公开输出为 `optional_one` 时，调用方收到成功及空对象。

在 Python 源码、Python AOT、Node.js AOT 和 Chrome 中已复现。Python 的轨迹记录已激活到 A 的边，终止原因为 `no_ready_nodes`。Chrome 的轨迹同样记录该边已激活，流程从未进入 A。

后续验收应覆盖未选中的分支以及已选中但缺必需输入的调用，确认调用方能识别后者的异常终态。入口输入、汇合和有多个候选供数节点的情况需要一并核对。 [Core 就绪检查](../../src/vibeflow/core/readiness.py) · [Python 调度](../../src/vibeflow/targets/python/runtime/scheduler.py) · [JavaScript 调度](../../src/vibeflow/targets/javascript/resources/static_scheduler.mjs)

## Python 同步流程阻塞协作宿主处理停止请求

通过标准 Python HTTP 宿主执行同步 workflow。节点主动等待协作停止信号，等待上限为 1.3 秒。节点开始后发出 `kill`，0.4 秒等待超时，随后实例以 `succeeded` 返回业务结果。源码和 AOT 均复现。同一个同步节点置于异步 workflow 时收到信号，实例以 `cancelled` 结束。

同进程协作入口运行同步目标时，50 毫秒应用定时器延迟到约 1.38 秒。标准 HTTP 宿主和同进程管理入口都在负责协作的事件循环上执行同步目标。

后续验收应验证协作入口能及时传递停止信号并等真实清理结束，再确认终态。同时保留直接 `invoke_sync` 的调用线程语义。 [标准 HTTP 宿主](../../src/vibeflow/tooling/application/python/coordination.py) · [同进程协调](../../src/vibeflow/coordination/engine.py)

## `pipeline.entry_mode` 为列表或对象时返回内部错误

在正常 workflow 中把 `pipeline.entry_mode` 分别设为 `[]`、`{}`，然后运行 `vibeflow validate --json`。两种 Target 都以退出码 1 结束。Python 返回 `WORKSPACE.LOAD`，JavaScript 返回 `VF_AUDIT_FAILED`，消息为 `unhashable type`。同一配置使用无效字符串时，两个 Target 都返回 `CONFIG.SCHEMA.ENTRY_MODE`。

后续验收应覆盖列表、对象及无效字符串，确认每种输入都收到指向 `pipeline.entry_mode` 的配置诊断。 [配置校验](../../src/vibeflow/tooling/project/config_schema.py)

## Python 命名入口被另一入口的调用级 Node Rule 拒绝

`good` 和 `bad` 两个命名入口各自调用同一个已实现 Node，然后汇到同一个结束节点。仅在 `bad` 的调用 `blocked_call` 上选择一套局部 Ruleset。该 Ruleset 的 `run` 阶段执行一条 `scope="call"` 的插件 Rule，返回 `AUDIT.UNSELECTED` 错误，用于标识执行了这一处检查。

运行 `vibeflow run --entry good` 和 `vibeflow run --entry bad` 均以 1 退出。前者的 `health_report.json` 选中了 `good`，错误仍指向 `blocked_call`。仅清空该调用的 `rulesets` 后，两入口均以 0 退出。当前工作树和 1.5.6 均复现。

验收应确认 `good` 可运行，`bad` 仍收到该调用的诊断，构建对完整执行范围执行这条 Rule。覆盖同一个 Node 在两个入口采用不同局部规则的情况。 [源码事实准备](../../src/vibeflow/tooling/application/python/workspace_service.py#L125) · [规则验证次序](../../src/vibeflow/targets/python/quality/workflow/validation.py#L41)

## Python Nodeset stub 被它替代的 body 中的 planned 节点阻塞

配置 `development` 和 `plain` 两个命名入口。`development` 中的 `temporary_group` 是一个 `planned` Nodeset 调用，指定可运行的 `python_stub`，调用契约与 `audit.reusable` 一致。`audit.reusable` 的原 body 中有一个未实现的 `blocking` 节点 `unfinished`。`plain` 直接到结束节点。

`vibeflow run --entry development --allow-planned-stub` 以 1 退出，报告 `GRAPH.PLANNED.NODE_IN_RUN` 并列出 `nodeset.audit.reusable.unfinished`，stub 无运行轨迹。`plain` 以 0 退出。只将 `unfinished` 换为已实现节点，`development` 即以 0 退出，轨迹包含 `planned_stub`。将 `audit.reusable` 本身声明为无 body 的 `blocking` 草稿时，调用处已有 stub，`development` 仍被拒绝。当前工作树和 1.5.6 均复现。

验收应核对 stub 调用按自身的有效行为决定是否可运行，实际进入原 body 时才检查其中的运行阻塞，完整审查继续展示 planned 定义和草稿内容。 [planned 清单](../../src/vibeflow/targets/python/runtime/helpers.py#L14) · [运行前拒绝逻辑](../../src/vibeflow/tooling/application/python/preflight.py#L24)
