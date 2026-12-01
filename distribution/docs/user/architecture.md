# 架构阅读与维护

## 从哪里开始读

在已有项目中，先阅读 `AGENTS.md`，再从项目根目录的 `PROJECT_ARCHITECTURE.jsonc` 找到负责该业务的 root 与 workflow。项目总览列出各 root 的职责、工作流路径、入口及协作关系。进入目标 root 后，阅读适用的 README 和 `AGENTS.md`。

打开目标 workflow 登记的架构文件，发行示例中是 `<root>/ARCHITECTURE.jsonc`。沿节点、连线和子图查看业务步骤、执行顺序、数据去向及输入输出契约，再按来源定位 Config 或实现文件。需要用图审阅时，打开 `vibeflow-preview.html` 并在「项目目录」中选择该 workflow。[本地预览](local-preview.md)

## 按需查询规则和资源

想知道某个节点为什么用了这套规则、某个 NodeType 默认绑定了什么，或当前配置有哪些可用的资源声明时，复制架构文件里的 `details_command`，在项目根目录执行。也可以在 HTML 中点开节点，从详情栏复制同一条命令。

```bash
python run.py workflow-details --config python_project/configs/main.jsonc
```

命令读取磁盘上的当前 Config，并把 JSON 输出到控制台。聚焦一个调用可加 `--node outer/inner`，其中 `outer/inner` 表示子图里的调用路径。

## 什么时候更新

修改流程、契约或资源实现后，在项目根目录运行 `review`。工作流通过校验后，命令更新登记的架构文档和项目总览，并生成可交付的 HTML 审核快照。

```bash
python run.py review --config python_project/configs/main.jsonc
```

新增 workflow 时，在所属 root 的 `vibeflow_project.jsonc` 的 `architecture.documents` 中登记 `workflow` 和 `document`，例如 `{"workflow":"configs/main.jsonc","document":"ARCHITECTURE.jsonc"}`。两条路径均相对该 root，每份 workflow 使用独立的输出文件。

- 只更新项目总览与预览目录时，运行 `python run.py preview --workspace vibeflow_config.jsonc`。
- 只生成单份架构文档时，运行 `python run.py architecture --config python_project/configs/main.jsonc --output python_project/ARCHITECTURE.jsonc`。加 `--check` 可核对已有文档是否最新。

`validate` 和源码运行直接使用当前 Config 和实现。登记的架构文档缺失或过期时，仍可检查和运行工作流。需要在交付前核对文档时，使用 `architecture --check`。

Architecture 从外层节点记录 `link` 和解析后的 `invokes`。`nodeset_types` 保存 Nodeset 定义，`linked_nodes` 保存链接到单个 Node 时要展示的调用。HTML 据此显示各自的契约、规则与调用信息。

有同源分流的图在 `dispatch_pairs` 记录 `[左边索引, 右边索引, 关系]`。索引从零开始，指向同一张图的 `edges`。关系可为 `exclusive`（互斥）、`parallel`（可同时触发）或 `possible`（可能同时触发）。边上的 `dispatch` 提供线条样式所需的概览，点开边可以查看各对关系。
