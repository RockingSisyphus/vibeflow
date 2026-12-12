# 本地预览与历史

发行包根目录的 `vibeflow-preview.html` 可直接离线打开。页面资源位于 `vibeflow-preview/assets/`，数据位置由 `vibeflow-preview.config.js` 配置；初始历史为空。

## 生成与交付审核材料

```bash
python run.py review --config <root>/configs/main.jsonc
```

`review` 对真实 Config 生成 HTML 审核快照，并返回 `preview`（HTML 完整路径）和 `preview_id`。交付审核材料时提供这两个字段及 `vibeflow-preview.html#snapshot=<preview_id>&view=flow` 定位链接，说明对应 Config 与变更位置，请用户查看当次 workflow。

`review` 校验选中的 workflow，并刷新项目索引。其他流程的配置错误保留在索引中，选中流程的审核快照仍可发布；索引写入失败时，JSON 中的 `project_architecture_error` 会给出原因。

HTML 根据当次审核的快照离线绘制流程图。要查看刚修改的流程，先运行 `review`，再刷新页面列表。

## 浏览流程与资源

| 操作 | 行为 |
| --- | --- |
| 单击节点 | 查看调用职责、类型、完整契约与语义、参数、约束及来源 |
| 单击连线 | 查看边类型、条件、传递的契约及生效参数 |
| 右键带双层外框的节点 | 在具体调用处展开或收起；默认折叠 |
| 拖动画布、节点或容器标题 | 平移画布 |
| 滚轮或比例输入 | 缩放；输入接受任意有限正数 |
| 定位隐藏节点 | 自动展开其祖先调用 |

有可展开内部结构的节点显示双层外框。展开后，调用名称和说明显示在容器顶部，外部连线接到调用边界；收起后恢复节点卡片。互不连通的入口分支保持快照中的排列顺序，不因展开后的尺寸变化而交换位置。手动展开状态只影响当前视图。

planned Node、Nodeset 和 Loop 使用虚线外框与 60% 不透明度，保留业务／操作颜色；嵌套透明度按一次应用。侧栏分别显示调用与定义的状态及有效计划行为。有内部定义的 planned Nodeset 可展开，缺少定义时显示“暂无内部定义”。规划状态、实现状态和运行结果分别呈现。

同一个 Nodeset 可以在图上被多次调用。展开后，内部节点的执行锁取自当前调用，因此两处调用可以显示不同的锁。

Concurrent 默认使用四角斜切的外形，展开后仍可识别。蓝色虚线标出外层回调有权管理的任务，常规执行顺序沿任务之间的调度边读取。内置 Process 类型的并发分发及多前驱 `all` 汇合默认使用双圆形，显式样式优先。卡片标出局部规则覆盖，详情可查看类型默认、最终规则和来源。

标准边的紫色实线表示条件调度或互斥分流，蓝绿色实线表示并发分发或等待全部汇合，橙色虚线表示可能同时触发，灰色虚线表示只传数据。普通流程使用深色实线。条件文字用紫色底框标注。自定义边显示插件指定的样式。

标准边对同一节点发出的同条件并发分支先画一段共享出线，再从圆点分向各目标。选中共享线段可以查看整组，选中单条分支可以查看该边的目标、条件和数据契约。

分流标记来自导出时的编译结果。选中一条边可在详情里查看它与每条同源调度边的关系，包括互斥、可同时触发或可能同时触发。例如两条互斥边可以各自与第三条无条件边同时触发。用当前版本运行 `review` 可以刷新这些分流关系。

命名入口的运行快照保留整图拓扑。其他入口独有的节点会标出「本次运行未检查」，相应的执行事实显示为未知。

Plugin 视图每个所选包显示一张卡片。BaseLib 视图显示独立库及库间依赖。节点的规则覆盖与显式清空标记可离线查看。需要查规则来源、NodeType 绑定或可用资源时，点开节点并复制详情栏的查询命令，在项目根目录执行。[按需查询规则和资源](architecture.md#按需查询规则和资源)

## 命名入口与跨 workflow 跳转

页面可查看全部入口或指定入口。运行记录首次打开时选择实际运行入口，查看其他入口只改变浏览范围。

InvokeSync、Call、Wait、Send、Receive、Kill 使用缺角卡片（`notch-rect`），InvokeSync 为浅绿色，Call 为金色，Wait 为灰色，Send 为浅蓝色，Receive 为深蓝色，Kill 为红色。附带 wait 保留主操作配色，多个主操作使用组合样式。显式外观与 planned 状态继续优先。

InvokeSync/Call/Kill 从 `config.workflow` 生成目标关联；Send/Receive 从 `config.expected_workflows` 生成预期关联。右键菜单跳转到目标 workflow，Call 的目标入口随之选中。root 的 `preview.workflow_links` 可添加说明性关联。操作配置见[Workflow 协同](workflow-coordination.md)。

跳转后恢复目标上次选择的记录；首次进入选择目标最新快照。目标没有独立记录时使用本次快照携带的目标事实，标注“本次关联快照”；只有历史关联时，选取来源时刻之前最近的目标快照。缺少目标、入口或资源时显示具体原因。workflow 跳转使用独立视图，Nodeset 在原调用处展开。

地址 fragment 保存快照、workflow、视图和调用路径，支持浏览器后退。调用路径以 `/` 分层，单个 ID 中的 `/`、`%` 等字符使用 URL 百分号编码，例如 ID `a/b` 写成 `a%2Fb`。

## 历史与项目目录

`review`、`build`、Python 源码 `run` / `delegate-cli` 登记审查、构建、运行快照。历史显示操作和实际状态；中断后保留“审查中”或“运行中／未记录结束”。预览生成失败时，review 报错，build 与业务运行记录原因后继续。JS 与两端 AOT 的产物执行仅记录各自运行资料。

`validate`、`quality-check` 和显式导出只执行各自操作。运行日志、trace、状态和业务输出保存在 run 目录，`preview.json` 指向集中预览快照。

“项目目录 · 最新快照”按注册 root 列出识别及登记的 workflow，每项显示最新快照、结果和时间；缺少快照时显示源文件时间，损坏登记项显示诊断，空 root 保持可见。最新记录按生成时间选择，旧运行稍后结束仍保留原有顺序。历史模式保留全部记录及筛选。

顶部“项目结构与 workflow 总览”默认收起，展开后可浏览目录、root 与 workflow；架构资料的阅读及更新方法见[架构指南](architecture.md)。页面“刷新列表／历史”重读已导出数据，保留当前选择与画布。项目模式缺少目录时提示更新，已有快照仍可从历史模式查看。

## 移动、配置与索引恢复

预览统一写入所属项目根目录，`--preview-root DIR` 可重定向。整体移动 HTML、配置 JS 和同级数据目录后可继续离线查看，路径支持中文与空格。历史默认保留。恢复索引使用：

```bash
python run.py preview --reindex --preview-root DIR
```

此命令根据已保存的快照重建历史列表。数据格式升级见[迁移说明](rule-system-migration.md)。

配置示例：

```js
window.VibeFlowViewerConfig = {
  dataRoot: new URL("./vibeflow-preview/", document.currentScript.src).href
};
```

相对路径以配置文件所在目录为基准，重新生成预览保留已有配置。查看器可单独部署，配置数据目录即可浏览快照。

`review` 的 JSON 审查结果写到标准输出。如需保存报告，可使用 shell 重定向：

```bash
python run.py review --config <root>/configs/main.jsonc > review-report.json
```

使用 `--preview-root` 指定离线预览目录。
