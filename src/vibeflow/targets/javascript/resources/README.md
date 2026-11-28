<!-- vibeflow-directory-purpose -->
# src/vibeflow/targets/javascript/resources

## 目录用途与边界

仅用于：随内核分发的 JavaScript SDK、ABI、类型声明、运行辅助及分析驱动源文件；独立通信适配放在 coordination 子目录；identity.py 提供本次核心文件身份及业务事实投影，复用现有资源清单，不引入使用政策；不放 npm 安装结果。

`toolchain_driver.mjs` 负责 Node 进程的请求协议和 TypeScript 会话寿命。 `toolchain_analysis.mjs` 在同一会话中编排 ABI 检查、源码规则和质量分析。 `toolchain_build.mjs` 负责 esbuild 配置及产物，复用同一分析入口检查打包前的输入与打包后的依赖。 `typescript_*.mjs` 提供对应的 AST、导入、规则、completion 和质量分析。运行中的 TypeScript 项目与可复用事实由 `analysis_program.mjs` 管理。

- 新文件按上述用途归属；新增子目录同时写明职责，不能作为临时收纳箱。
- 一次运行的日志、缓存、依赖安装和候选构建放在仓库外临时工作区，用完清理。
- 已确定过时且不再使用的内容直接删除；需要追溯时使用 Git 历史，不默认另建归档。

完整归位规则见[仓库目录职责](../../../../../docs/maintainers/directory-layout.md)。
