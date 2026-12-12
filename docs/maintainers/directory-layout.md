# 仓库目录职责

| 位置 | 所有者与内容 |
| --- | --- |
| 根目录 | 项目入口、许可证、构建与 Git/CI 元数据；不保存临时脚本；离线预览入口 vibeflow-preview.html、用户配置 vibeflow-preview.config.js 和历史目录 vibeflow-preview/ 是默认生成例外，已 Git ignore |
| .github | GitHub Actions、Issue 和 Pull Request 模板，以及仓库首页展示图 |
| src/vibeflow | Core、BlockCompiler、Python/JavaScript Target、Target 共用支持、Coordination 与 Tooling 的核心源码及运行资源 |
| distribution | 构建器、profile 配置、提示词、项目模板、最小项目和 distribution/docs 用户文档原稿 |
| dist | 最新正式 collaborative / autonomous 发行目录、对应的版本化 ZIP 和校验清单；候选与验收副本放在仓库外 |
| archive | 被替换的历史发行 ZIP；同版本不同构建可保存在 history 下 |
| sandbox/python、sandbox/javascript | 公开 SDK/CLI 与真实宿主环境中的使用项目，直接加载工作区 src |
| tests/e2e | 按功能组织的用户行为端到端测试、真实输入和薄驱动；统一入口负责调度 |
| repo_check | 独立仓库质检 CLI，不进入产品发行包；其行为测试归 tests/e2e |
| references | 外来参考项目，不作为生成产物仓库 |
| tools | 开发、验证、清理和辅助工具，以及独立只读 workflow-viewer 源码；浏览工具由发行构建显式打包 |
| docs | 当前设计、维护说明及待执行计划 |

## Rule 与 Node 的源码边界

Core 的 `core/rules/` 负责公共 Rule/Ruleset 模型、资源选择、范围规划、依赖组合、执行与结果复用，不提供具体内置规则、阈值或质量检查算法。

Python 和 JavaScript Target 分别维护 `rules/`、`rulesets/`；Python SDK 代码位于 `sdk/`，JavaScript SDK 与运行脚本位于 `resources/`：

- 各 Target 的 `rules/` 提供语言专属检查与绑定，`rulesets/` 声明各自的默认组合和阶段入口。
- 各 Target 的 `flow_kinds/` 保存内置 FlowKind 的注册入口和语言专属实现。Loop 和 Concurrent 的共同节点类型、图约束和编译绑定由 `extensions/` 声明。循环推进、运行时选项检查、任务取消和收尾在各 Target 内维护。
- `sdk/` 与 `resources/` 按语言保存公开 SDK 及运行支持；NodeType 定义外观和默认规则，业务 Node 默认从 project/root 的 nodes/ 发现。业务 Node 与 Plugin 分离由默认 packages Rule 约束。
- Target 的 `quality/` 提供事实、上下文、执行组织和报告，具体规则判断归 `rules/`。
- `targets/shared/quality_support/` 和 `rule_support/` 提供共用算法、事实数据、Record 契约与装配辅助。共同采用的图、源码和 project/root 治理 Rule 声明及 Workflow 默认组合由共享层维护。

普通节点和特殊节点都由所属 Target 通过插件注册。Core 提供 `NodeType` 和 `FlowKind` 的契约，按当前 Target 和项目启用的插件绑定并调用相应实现。用户可以通过插件扩展可用类型和行为。Python 与 JavaScript 可以独立调整同名节点的声明、约束和执行方式。即使 `process`、`terminal`、`workflow` 的实现目前相同，也应保留各自的定义。审查重复代码时，先确认两端是否明确承诺共同维护同一行为。

`tooling/project/` 按清单、resources 准备与 governance 编排组织项目准备；模型不执行文件 IO。完整项目审查生成 PROJECT_ARCHITECTURE.jsonc，workflow 架构登记由 architecture_registration 单独处理。

CLI 的结果范围与内置检查说明由 `tooling/application/result_scope.py` 维护，不进入 Core。

资源声明来源和实现来源分别记录。共享 Rule 指向实际声明模块，原生实现指向对应绑定函数。语言专属组合指向各 Target 的 `rulesets/`。

## 产物与证据

### 路径引用约定

- 仓库内 Markdown 文件链接以所在文档目录为基准使用相对路径，保留需要的锚点或行号；不写维护者电脑的绝对路径。
- 运行时代码和工具参数以各自所属的项目根目录、配置文件目录或资源目录为基准解析路径；只在同一模块或工具边界内复用路径计算，不建立所有组件都依赖的全局路径表。
- 外部工作区、依赖缓存由工具参数提供，不以本机绝对路径作为运行或测试依赖。

测试、依赖安装和临时构建使用自动清理的仓库外工作区。已退役的代码、文档、计划、报告、测试和展开的旧发行副本直接删除；仍有效的知识先并入当前规范。历史溯源使用 Git，版本明确的压缩分发包及其校验清单可以归档；明确要求彻底退役的实现及说明也从旧分发包中清除。不能将旧文档压缩成包规避删除。业务输出、用户日志和 trace 不属于代码文档清债范围。

`tests/e2e/cases` 保存有业务意义的源码、配置及独立预期，属于维护的测试输入；它与一次运行生成的报告用途不同。不能只根据扩展名认定文件可删。

## 发行

默认构建的两个目录及 ZIP 都进入 dist。正式替换时，被替换的 ZIP 进入 archive；已有同名历史包的内容不覆盖。同版本重建也保存先前字节。生成、验证或事务发布失败时，恢复先前正式产物。

版本号以 pyproject.toml 和发行包元数据为准。目录维护不自动更新正式产物；候选包在仓库外构建，正式更新使用 distribution/build.py。

源码全文摘录、pytest 收集输出和一次运行的盘点使用仓库外临时目录，完成用途后删除。当前失败必须如实说明，不能用定向成功或后续通过改写此前批次；有效复现迁入现有测试后，删除退役任务材料。

## 各层目录说明

仓库自行维护的每层目录用 README.md 说明唯一用途、禁止混入的内容和生成物去向。现有案例的 README 保留运行方法与验收说明，并补充目录边界；新增子目录时同步维护说明。目录职责随实际架构调整，不能把目录名当作自动判断文件用途的依据。

`.github/` 的目录说明使用 `DIRECTORY.md`：GitHub 优先展示该目录的 README，保留此例外才能让仓库首页展示根目录的项目说明。其子目录仍可使用 README.md。

dist 中的发行树、archive/history 中的版本资产和 references 中的第三方项目由其上层说明约束，不逐层添加维护者文件。Git 内部目录、工具缓存和临时工作区也不属于源码目录说明的覆盖范围。

新增的维护者目录说明以 `<!-- vibeflow-directory-purpose -->` 开头。发行构建跳过带此前缀的 README，避免将开发路径或维护要求带入内核和用户模板；原有用户指南及 distribution/docs 中被 profile 选中的正文仍正常分发。

目录说明是维护约定，不增加新的运行或发布准入检查。现有仓库 quality 检查接受 dist、archive 和 archive/history 的目录 README，并继续识别明确放错位置的生成物。
