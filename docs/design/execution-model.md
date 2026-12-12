# 执行模型

Core 提供语言无关的图结构与依赖。Block Compiler 按[当前 Workflow ABI](../../distribution/docs/user/rule-system-migration.md)生成 workflow 与 nodeset 两种 Block。Loop 和 Concurrent 的执行策略通过调用上的 FlowKind 绑定链接的子图。Target 负责执行，Tooling 负责配置、检查入口和展示。

所有执行节点通过正常边激活下游。就绪队列提交独立分支；节点完成真实清理后交付输出；`join_policy: all` 消费本轮所有前驱的完成信号再执行。分发节点通过 `config.max_concurrency` 设置自身直接调用的容量，默认 8，任一调用实际退出后补位。串行关系由依赖链表达。

Python 的三个 `execution` 取值控制图级 Block 跟踪和插件钩子。`plan` 关闭图级 Block 跟踪，`block` 要求支持跟踪，`compiled` 在支持时启用跟踪。源码和 AOT 均按所选入口的计划判断当前调用是否支持跟踪。三种取值共用同一图调度器。JavaScript AOT 生成路线与就绪表供调度器执行。两个 Target 按所选入口读取 BlockPlan 中的边能力、条件和边处理函数绑定，遵循共同的输入投递和合流契约。实现细节见[普通图并发与汇合](graph-concurrency.md)和[边类型](edge-types.md)。

Python 的同步调用和异步调用共用运行结果、业务退出、异常记录及 trace 收尾逻辑。各入口按自身执行模式获取租约、调度节点及调用插件，统一在最后释放租约并完成 trace 写入。

## 失败、取消与后续错误

Python 运行时的 `errors.py` 统一异常附加和收尾规则，现有 `CancellationSignal` 保存本次运行最先确认的失败或外部停止来源。节点在可能挂起的失败回调和资源收尾之前登记原错误；内部 Nodeset / Loop 共享来源，独立 workflow 仍拥有自己的运行。登记错误不等于执行已结束，调度器仍停止并等待已启动任务及线程真正退出。

JavaScript 的同步和异步运行共用根运行的错误记录。节点或 Block 观察到失败时，先登记失败并发出停止信号，再通知失败钩子和释放相关资源。异步调度停止接纳新调用，并等待已启动的调用和钩子退出。Nodeset 和 Loop 共享根运行的首个失败。其他独立业务失败进入 `executionErrors`，实际清理失败进入 `cleanupErrors`。协作终态将两者分别映射到 `errors` 和 `cleanup_errors`。

停止信号在运行期插件的完成钩子与释放期间继续生效。运行等待插件退出后再确认最终结果。停止后的清理异常附加到取消错误，已经出现的业务失败仍保留为主错误。

业务失败引发的取消不替换原业务异常；外部先取消时，随后清理失败仍附加到取消异常。失败回调、释放、日志摘要和观察流关闭出错时保留已有主异常，其他收尾继续执行；没有已有异常时，收尾失败正常向调用方报告。同步调用保留原异常对象和类型，不为统一而包装成新的万能异常。

其他并发分支独立发生的业务异常保存在 `execution_errors`，真实收尾异常保存在 `cleanup_errors`，同一异常对象不因穿过多个嵌套层重复追加。Coordination 不以“曾请求停止”代替最终执行结果；它只转换最终异常和终态，不决定 Target 内部的错误优先级。Python 隐式上下文仅作为诊断传输，并遵守 `raise ... from None`，不据此猜测主错误。

授权的 CLI 退出仍按控制流返回退出码；若其已拥有的资源在收尾时失败，则报告真实清理异常，并以 `business_exit` 保存原退出码和来源。停止观察者的失败也作为清理错误保留，不中断其他收尾。


`global_state` 表示调用会影响宿主中的共享状态。未声明适用锁时，编译报出协调警告，运行照常执行。需要排他访问的工作应明确声明 `execution_lock`，并使用同一业务域的锁键。父作用域持锁时，子作用域不能换用不兼容的键；发生异常或取消也要先等真实执行和清理结束，再释放租约。

Core 按实际调用路径解析锁的声明、继承和冲突，Block 计划据此记录运行时申请或释放租约的位置和作用域。仅用于审查的定义编译局部拓扑及锁声明，Architecture 记录各调用路径的有效锁，HTML 展开时读取该记录。一个 Nodeset 在两个调用点分别继承各自的锁。

JavaScript 执行锁在同一个 JavaScript 运行环境中按键协调。加载到同一页面或同一 Node.js 线程的不同 AOT bundle 共享锁；每个 Worker 和进程有独立的锁。异步运行可排队等待并取消等待，同步运行在键已占用时报告 `VF_EXECUTION_LOCK_BUSY`。根图、节点及子图各自在其作用域结束后释放声明的锁。Global State 插件记录进入、退出及运行失败时可能受影响的节点路径。

Python 的 Nodeset 和 Loop 共用子图执行状态。输入输出映射、每轮更新、停止条件、子轨迹合并和异常归属由同一处处理。同步入口直接调用子图和钩子，异步入口等待对应的异步调用。

Python 的 `vibeflow.global_state` Ruleset 通过 `vibeflow.no_side_effects` 的 `effect_scope="global_state"` 允许运行时读取、修改和恢复环境变量：`os.environ` / `os.environb` 的键访问及方法，以及 `os.getenv` / `os.getenvb`、`os.putenv`、`os.unsetenv`。不限制环境键名；不会自动保存或恢复原值，生命周期实现仍须负责恢复。普通 Node、BaseLib、继承/helper 与运行插件共用该效果检查；插件须显式将其 effects 调用参数设为 `global_state`，流程类别名称本身不授予权限。显式 import policy 仍然生效，导入时执行检查保持不变。

该授权不包含替换 `os.environ` 对象、修改 `sys.path` 等导入状态，或文件、网络、子进程和线程操作；`process`、`io`、`python_io`、`data_store` 的默认规则不因此放开环境变量操作。

旧 `async`、`detached`、`result_key` 调度字段已撤销，隐藏目标必须改成普通节点与显式连接。工作流执行探针用于核对图、契约、分支和清理行为；它通过不等于证明业务结果正确性，业务断言仍需由项目提供。

## 命名入口与运行范围

workflow 根 `pipeline.entries` 选择起始 terminal 和该入口可达的调度路径，可覆盖公开输入输出。Nodeset 和 Loop body 由父调用进入。审核与构建检查完整图及各入口的契约与汇合。Python 源码运行复用选中入口的拓扑、编译告警、配置绑定和 planned 清单。planned 定义按各自的 type_key 归属，阻塞检查采用当前入口所需的定义。

AOT 在构建时保存每个入口的范围和策略，运行时直接选择已准备计划，不重新编译或审图。Python 源码运行历史记录实际入口；HTML 首次打开该记录时默认显示此入口，用户可切换其他入口查看。

## 跨 workflow 的宿主责任
