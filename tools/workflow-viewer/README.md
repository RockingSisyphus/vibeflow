<!-- vibeflow-directory-purpose -->
# Workflow viewer

Standalone offline viewer for VibeFlow snapshots. This directory is the source of browser code, styles, fonts and bundled ELK. Open index.html with preview.config.js pointing at a snapshot catalog. Package builders copy these assets. Generated histories and test artifacts belong outside this source directory. [Current snapshot format](../../distribution/docs/user/rule-system-migration.md)

`model.js` joins call, type and Nodeset facts and resolves edge port references. `inspector.js` presents contracts, parameters, sources and the command for querying rules and available resources. Existing snapshots keep their recorded rule details. Selecting an edge exposes conditions and both sides of its data contract. Parallel styling describes potential concurrency in the scheduling topology.

Resource tabs project selected Plugin packages, independent BaseLibs and explicit library relationships from the architecture in the snapshot. The `node_rules` section supplies offline selection and override badges. The inspector displays `details_command` for querying effective rule plans, NodeType bindings and the available resource catalog. [Preview maintenance guide](../../docs/maintainers/local-preview.md)

命名入口可按全部或指定入口筛选。流程中互不连通的分支各自布局，再按快照节点的首次出现顺序并排放置；展开和收起不会按分支尺寸重新交换入口顺序，嵌套子图沿用相同规则。资源视图继续紧凑排版。操作说明来自快照的调用级 Rule Record；目标图来自同份快照的 workflow_graphs，使用独立命名空间保持资源、样式和调用路径。页面不请求执行服务、不读业务源码、不从历史推测实际目标。

顶部折叠总览及左侧项目目录由 PROJECT_ARCHITECTURE.jsonc 的同一份导出投影提供，只列项目一级目录的用途；另外按 root 列出 workflow 的文件名、路径、宏观用途、入口和 architecture 文件位置，不递归列普通子目录。review 或 preview --workspace 更新完整总览；单 workflow 构建只发布快照，不覆盖完整清单。网页刷新只读取导出数据。

Nodeset 右键展开/收起，Call/Kill 右键跳转到目标 workflow；Send/Receive 根据 expected_workflows 提供多个预期交互跳转。目标身份来自本次声明。跳转优先恢复目标 workflow 上次查看的独立记录，首次选择其最新记录；没有独立记录时显示本次 workflow_graphs 中的关联资料。独立记录按自身时间与状态显示，不能视作来源快照时刻的执行证据。Call 显示目标入口，跳转后选中该入口；列表、关联跳转与浏览器后退保留各记录自己的相机、展开和选中状态。

操作样式由共享 node_presentation 解析后写入事实，页面不维护另一套配色。Call、Kill、Receive、Send 共用缺角卡片形状 notch-rect，分别为金色、红色、深蓝、浅蓝，卡片直接加粗显示操作名；CallAndWait 保持 Call 样式，wait 不把主操作降为组合样式。当前实例身份由任意 Node 的 context.workflow.self() 读取，没有单独的 Self 协调节点。作者显式样式仍可覆盖默认值。planned Node/Nodeset 使用有效原色、虚线外框和 60% 不透明度，嵌套时不重复衰减，选中框独立显示。
