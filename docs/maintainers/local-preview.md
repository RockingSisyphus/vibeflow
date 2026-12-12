# 架构事实、快照与独立浏览工具

用户入口见[本地预览与历史](../../distribution/docs/user/local-preview.md)。快照保存供页面绘制的结构化事实。浏览器结合已解析的样式、形状和边角色计算布局。

## 数据与职责

- Python `PreparedPythonPresentation.architecture()` 缓存同次准备的事实；其 Python 适配入口是 `tooling/application/python/presentation/architecture_document.py` 中的 `build_architecture_facts`。JavaScript 的同名公共入口位于 application/javascript/presentation/architecture，由审查和构建共用；规则报告、实现关系和来源归一化在此组装，不通过私有审查函数或拼接审查结果对象导出。
- Python 资源选择在检查边界保存为不可变事实；后续配置被修改或移除，不改变本次导出。原有 compiled_graph.json 序列化收拢到compiled_document，消费者直接从 compiled_document 导入。
- 准备阶段同时记录是否具有配置来源；纯内存构图保持原有正文边界，已经准备好的真实项目则不因配置后来被移除而丢失资源实现事实。
- 独立 `tooling/architecture` 统一公共 workflow/Nodeset 组装、项目索引、实现关系、JSONC 文档及检查。Target 适配器只提供声明、来源和已准备图访问；`node_presentation` 保留有效样式规则。有效连边来自编译结果，网页不推导执行顺序。
- `preview/exporter` 写入 `snapshot.js`，包含 workflow 身份、`architecture` 正文、关联和视图。`preview/node_rules.py` 按根图或 Nodeset body 与节点 ID 提供 `node_rules`，记录本地规则选择及来源，供浏览器离线显示「规则覆盖」和「显式清空」。调用 Config 来源按所属图读取。连边引用已匹配的端口，快照记录 EdgeType 解析后的线型、标签和分叉组。跨 Target 关联使用 `export-architecture --preview-data` 从同次准备取得 `architecture` 和 `node_rules`。浏览器和索引重建使用当前快照版本。
- `preview/catalog` 负责 `record.json` 与列表索引。同一记录按较大 revision 合并，重建在扫描前切换索引，避免旧状态覆盖新终态。浏览器先用 `VibeFlowPreview.record(metadata)` 加载列表，再用 `VibeFlowPreview.snapshot(data)` 加载当前记录的 `snapshots/<ID>/snapshot.js`。
- `presentation/viewer` 只安装独立工具。命令适配器分别发布数据和安装页面；数据写入器独立于网页安装器。
- 运行观察器公开只读 result，Tooling 在观察器退出后登记终态。保留嵌套 CLI/checked 调用的去重上下文，不再另行根据返回码维护预览终态。非零 CLI 返回码由原观察器记录失败。

## 独立网页与发行

唯一源码位于 tools/workflow-viewer：model 处理加载、调用与类型事实关联及连边角色投影，inspector 展示完整职责、契约、参数和来源，shapes 管理内容测量及原生形状，layout 管理 ELK 层级布局，views 绘制流程/资源/关联，viewer 管理浏览状态和交互。节点形状与连接点复用自身轮廓几何，长契约显示在信息栏。展开调用隐藏原节点卡片，在分组外框顶部显示调用名称和完整说明；标题区域随文字换行预留高度，外部连边连接调用边界。标题及内部均可拖动画布，右键标题或边界可原地收起。

资源视图由 model 从 Architecture 中记录的实现关系按类别投影。Plugin 卡片对应所选包，BaseLib 卡片展示所用独立库及库间依赖。需要检查完整规则计划、NodeType 绑定或可用资源时，可在项目根目录执行节点详情栏显示的 `details_command`。查询入口及字段见[开发与验证](development.md#维护架构产物与查询详情)。

工具通过配置脚本的 dataRoot 读取经典注册脚本，URL 相对配置位置解析。默认根入口、配置及资源随项目生成；已有配置不覆盖。独立复制工具后修改配置即可浏览数据，不依赖 Python、源码仓库或服务器。


wheel/sdist 的构建钩子从工具唯一源复制资源；两个发行 profile 的内核 ZIP 直接读取同一源。维护源中不保存第二份浏览器代码。隔离 wheel 构建输入必须包含工具和构建钩子，不能仅复制 Python 包后依赖仓库路径。

## 详情与验收职责

卡片显示简短职责。详情关联本次架构中的调用、NodeType、业务 Node、NodesetType 与资源定义，展示说明、有效契约、参数默认值、约束、覆盖和来源。资源卡片复用详情入口，Plugin 按包展示。

连边绘制消费 Architecture 中已经解析的 `edges[].presentation`、`edge_groups` 和关系样式。layout 负责几何布线，views 绘制线段、箭头和分叉点，inspector 根据边记录及 `dispatch_pairs` 显示条件、参数和同源关系。相同端点间的不同路线各自保留记录。边的业务外观和共享出线规则由 [EdgeType 贡献和 Architecture 投影](../design/edge-types.md#外观与共享出线)维护。

HTML 按 Architecture 事实、样式和交互验收。AOT 运行不进行事实导出、页面安装及源码编译；构建快照只属于开发阶段。完整验证入口见[开发与验证](development.md)。

## 项目索引与 workflow 导航

`PROJECT_ARCHITECTURE.jsonc` 使用项目索引 v4，连接目录、root、workflow、入口和 `architecture.documents` 注册路径。页面总览和项目列表读取同一文档。完整 `review` 与 `preview --workspace` 更新总览。发布 workflow 文档后通过同次准备刷新文件存在状态。

Workflow 关系插件由调用配置中的有效操作生成 `workflow_relations`，由 root 的 `preview.workflow_links` 生成 `workspace_relations`。单流程 Architecture 和项目索引共用同一个操作关系投影函数。预览发布器将本次和关联 workflow 的关系记录汇集到快照中。`workflow_graphs` 按目标身份去重，缺失目标保留局部错误。页面按本次事实跳转并记录 workflow 和入口。planned 节点及展开容器以虚线和 60% 不透明度表示。

跨 workflow 右键及关联详情跳转复用独立记录导航：优先恢复目标上次查看的记录，否则选择其最新记录；左侧记录点击显式指定所属 workflow，避免沿用另一个图的身份。相机、展开及选中状态继续按快照、workflow、入口和视图保存。只有目标无独立记录时使用关联快照资料；历史链接原有的同期选择保持不变。

Workflow 的 InvokeSync、Call、Wait、Send、Receive、Kill 默认统一使用缺角矩形，颜色和名称区分操作；CallAndWait 保留 Call 配色。样式由共享 node_presentation 交付。
