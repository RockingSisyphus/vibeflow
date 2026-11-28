<!-- vibeflow-directory-purpose -->
# src/vibeflow/tooling/application/javascript

## 目录用途与边界

组织 JavaScript 项目命令、构建和检查。`source_checks.py` 负责审核与 AOT 共用的资源准备、导入事实和规则阶段。审核使用平台中立的契约，构建按选定平台验证实现并运行编译钩子。

- 新文件按上述用途归属；新增子目录同时写明职责，不能作为临时收纳箱。
- 一次运行的日志、缓存、依赖安装和候选构建放在仓库外临时工作区，用完清理。
- 已确定过时且不再使用的内容直接删除；需要追溯时使用 Git 历史，不默认另建归档。

完整归位规则见[仓库目录职责](../../../../../docs/maintainers/directory-layout.md)。
