# Python 检查会话与展示资料

本文供维护源码分析、规则适配和图形导出的开发者使用。公开插件 SDK、Workflow 配置和 ABI 沿用现有契约。

## 一次命令的资料流

源码 CLI 从已准备的图读取运行模式。源码协作宿主登记时读取根工作流的入口声明，并把同一份文档交给运行准备。Nodeset 导入由运行准备展开。命名入口随编译结果传给检查、执行和预览。构建后的 Python 工作流在每次调用时选定入口。源码和构建产物都用同样的入口选择诊断，并保存到运行目录的健康报告。

CLI 路由把已加载的工作区交给 Target 命令，直接调用 Target 入口时由命令加载。监控和执行共用生效的运行选项。planned 是否能执行由 Python 准备可执行计划时判定。替代 Nodeset 的 stub 在计划中只有该次调用，原子图仍可出现在审查资料中。构建产物沿用构建时的判定，调用者收紧 stub 权限时按所选入口的计划核对。

正式入口先装配插件和声明并编译，再从有效图建立源码与规则资料。源码运行以编译器选出的入口范围检查图、源码和调用参数，并将同一份已检查范围交给执行准备。审查与构建检查完整工作流。`PythonCheckSession` 属于这一次检查或运行，入口通过 `try/finally` 释放它。独立注册器调用使用临时会话。

会话复用源码解析、导入闭包、符号和归属索引、实现投影、指标、规则图，以及具备相同事实视图的源码规则结果。事实视图包含声明、源码内容、插件配置、策略、加载状态和额外资料；规则的有效参数、输入 records 和实际 handler 也参与结果复用。未知可变额外对象会获得独立视图。

`import/static/run` 保持各自的入口与缓存。调用级规则仍接收每个真实调用的 owner、路径和参数。源码规则复用后保留诊断的真实状态、records 和全部调用关联；绑定判断读取有效结果，缓存命中时也会拒绝错误或资料缺失。BaseLib 按自己的声明和实际导入闭包检查。

源码结果缓存使用 records 的 JSON 数据身份。包含 frozen dataclass、frozenset 等 Python 原生资料的输入仍按原类型传递给规则，每次分别检查；其 JSON 输出投影不能代表 consumer 能观察到的实际类型。

Record 冻结、可缓存性判断和内部内容摘要分别复用已完成的对象转换。共享 DAG 保留共享关系，循环仍被拒绝。缓存键和诊断去重使用内容摘要，包括端口、类型、参数、上下文及 handler；最终 JSON 继续输出普通值树。审查成本与输出 JSON 的展开成本分别计量。

`quality` 可以在一次命令内检查多个 Workflow 并扫描项目源码。它仅在这些步骤间共享以源码路径和内容为键的语法解析结果；每个 Workflow 的声明、权限、插件参数、加载状态和规则执行缓存仍分别建立、释放。下一次命令重新建立解析缓存。语法错误保留原来的消息、行号和列号，源码内容变化后重新解析。

补充源码查询返回自己的分析结果和加载状态。它可以借用解析缓存，但不改写当前 workflow 发布的源码快照、调用关联或加载状态。只有装配当前有效调用及实际绑定后的发布步骤更新活动资料。

compiler 阶段保存一次编译产物：创建、before、after、dispose 各执行一次，沿用既有阶段顺序。后续规则只更新自己拥有的派生事实，保留 after 对编译产物的合法修改。检查、inspect、展示及 checked Runtime 消费这一准备结果；没有检查会话的原生 Runtime 仍按自身协议编译。

## 最终展示快照

`PreparedPythonPresentation` 保存所选规则完成后的有效 Graph、编译结果、源码资料和只读注册器查询。Architecture 和 HTML 预览共用这一快照。同步与异步源码入口共用运行准备和展示快照，各自使用原生生命周期执行。检查会话在有效图、定义事实、Target 能力和所有者相同的情况下复用子图拓扑。源码运行沿用所选入口的参数和操作事实。

源码归属及导入关系记录在 Architecture JSONC，HTML 读取这些事实展示实现关系。

展示从已检查的编译结果、声明、静态符号位置和已有绑定创建快照。延迟实现可保留 `not_loaded`，其声明定位仍可进入 Architecture。审阅、单独导出和关联工作流预览从同一个准备入口取得快照与健康报告。

Architecture 中的 `load_state` 记录生成快照时的观察，取值为 `loaded`、`not_loaded` 或 `unknown`。同一架构可能在审查进程尚未绑定实现，而在运行进程已经加载实现。文件与资源源码记录中这些合法状态的变化不触发文档过期。缺少字段、非法状态、记录的源码、归属、样式及来源都参与结构比较，生成头、JSONC 与规范排版也单独校验。

`review` 保留本次图检查的健康报告，更新 Architecture 和项目索引，再发布结构化快照。JSON 审查结果写到标准输出。需要单独核对磁盘上的架构正文时，运行 `export-architecture --check`。

## AST 的内部与公开使用

内置分析借用 Target 持有的 AST。`tree/node/implementation_tree` 等公开资料继续返回隔离副本；实现视图只复制选定符号、需要的 imports 和 helper。指标与投影先查缓存，再构造 AST。

会修改语法树的算法复制实际修改的部分：调整 class body 时复制类外壳，归一化指纹时复制目标函数。新增分析器应保持这一边界，并通过代码审查确认所有权及复制范围；端到端回归观察相邻规则和后续命令的自然结果，不把 AST 身份作为验收判据。

## 回归入口

`tests/e2e/test_source_policies.py`、`test_rules.py` 和 `test_resources.py` 经正常声明与命令验证诊断、误报对照和编辑刷新。`test_performance.py` 记录完整构建/运行时间、CPU 与子进程 RSS，同时检查重复、编辑、恢复及跨工程结果。真实 HTML 交互归 test_preview.py 与 test_layout.py；安装与搬移归 test_delivery.py。统一入口与批次边界见[开发与验证](development.md)。内部缓存、对象身份及解析次数不再由测试探针证明。

## Prepared fact views

`targets/shared/facts.py` owns `FactStore.capture`, `FactView.identity`, `facts`,
`derive` and `context`. Identities belong to one store/session. Portable mappings,
sequences and dataclasses use Core's existing readonly snapshots; context creation
reuses owned snapshots. Unknown mutable objects cause fresh capture identities.
Target services remain opaque and are never proof that source/configuration is
unchanged. A supplied capture/derive key must cover all supplied facts.

`targets/python/project/fact_views.py` adapts Registry declarations, source text,
imports, call/configuration metadata and loading states. Source snapshots are
computed once for each immutable source-context instance. `check_session.py`
owns analysis/result caches, compiler reuse and the nested check scope; views do
not own execution caches. Generic encoders are imported from their shared owner.

Prepare implementations and required project facts before deriving the final
native view. Native source rules use the full background view plus the Node
responsibility and actual implementation identity. Ordinary Node rules retain
only local source facts. Per-call data is added to execution contexts, outside
source identities; call rules remain live. Graph and resource rules also obtain
view identities. Core still distinguishes phases, parameters and input records.

The former module-initialization AST fingerprint has been removed. Full-view
identity deliberately invalidates more broadly when background source changes;
it must not recreate AST copying or source scans in the invocation loop. This is an implementation boundary reviewed in source; end-to-end tests observe public results and process cost.

## 在开发工具中连续检查

编辑器或批处理工具可在同一 Python 进程中顺序调用检查命令。语法树按文件路径和完整源码文本匹配，最多缓存 256 项。符号、导入与引用关系按整组源码、语法树和搜索根目录顺序匹配，最多保留 4 组快照。退出时释放会话缓存。继承了已结束会话的延后任务按普通命令处理，不能重新填充原会话的缓存。节点归属、规则、诊断和项目配置仍按本次命令计算。独立启动的 CLI 进程不共享缓存。该会话无需构建 bundle。

```python
from vibeflow.tooling.application.python import development_session
from vibeflow.tooling.application.cli import main

with development_session():
    for path in config_paths:
        code = main(["validate", "--workspace", "vibeflow_config.jsonc", "--config", str(path), "--json"])
        if code:
            break
```
