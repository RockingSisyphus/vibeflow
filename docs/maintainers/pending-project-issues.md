# 待处理的项目问题

修复顺序优先考虑错误结果被报告为成功、停止失效，以及合法配置被阻断。现有运行问题的最小场景和验收依据见[待处理的运行问题](pending-runtime-issues.md)。

## 尽快修

| 顺序 | 问题 | 影响 |
| --- | --- | --- |
| 1 | [已选中的分支缺少必需输入时仍报告成功](pending-runtime-issues.md#已选中的分支缺少必需输入时报告成功) | 合法调度路径选中了节点，节点却被跳过。Python 源码、Python AOT、Node 和 Chrome 均有成功终态及空输出的复现。 |
| 2 | [Python 同步运行阻塞协作宿主](pending-runtime-issues.md#python-同步流程阻塞协作宿主处理停止请求) | 同步执行占用负责停止、消息和其他协作操作的事件循环。源码与 AOT 都可能先使停止请求超时，再报告运行成功。 |
| 3 | [Python 命名入口被另一入口的局部 Rule 拦截](pending-runtime-issues.md#python-命名入口被另一入口的调用级-node-rule-拒绝) | 运行规则以整张图准备事实，另一入口的调用级错误会拒绝选中入口。 |
| 4 | [Nodeset stub 被原 body 拦截](pending-runtime-issues.md#python-nodeset-stub-被它替代的-body-中的-planned-节点阻塞) | 已选中的有效调用指向 stub，预检仍把原 body 的 planned 节点计入运行阻塞。 |

## 下一轮修

| 问题 | 影响与证据 |
| --- | --- |
| 节点集局部 `plugins` 的配置契约分裂 | Python 和 JS 综合算术样例中，节点集 Schema 拒绝该字段，构建接受且即使路径不存在也不读取它。同一坏路径放到根 Workflow 会报错。需对齐声明范围、构建诊断和示例。 [节点集 Schema](../../src/vibeflow/tooling/project/schema/nodeset_type.schema.json) · [Python 样例](../../sandbox/python/comprehensive_math/project/configs/nodeset_types/prepare.jsonc) · [JS 样例](../../sandbox/javascript/comprehensive_math/project/configs/nodeset_types/prepare.jsonc) |
| 节点集的 `pipeline.entry_mode` 可写，实际调用沿用根模式 | 两端样例将其设为 `sync`、`async` 或省略时均能构建、运行。Python 公共计划和 JS 入口代码分别相同，Python 原生快照仍存着子声明。配置范围需体现实际执行语义。 [共享 Schema](../../src/vibeflow/tooling/project/schema/nodeset_type.schema.json#L98) · [Python 装配](../../src/vibeflow/targets/python/runtime/preparation.py#L117) |
| [非字符串 `entry_mode` 产生内部错误](pending-runtime-issues.md#pipelineentry_mode-为列表或对象时返回内部错误) | 两端都会拒绝无效配置，列表和对象得到的却是内部异常，缺少字段级诊断。 |
