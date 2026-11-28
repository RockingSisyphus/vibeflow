<!-- vibeflow-directory-purpose -->
# src/vibeflow/targets/shared/rule_support

## 目录用途与边界

保存各 Target 共用的 Rule/Ruleset 声明、检查算法、政策、Record 契约及内置 Plugin 装配。源码事实与语言专属绑定由各 Target 提供。

- 运行日志、缓存、依赖安装和候选构建放在仓库外临时工作区。
- 新文件按职责归置；过时内容由 Git 历史追溯，不保留旧路径兼容层。

完整归位规则见[仓库目录职责](../../../../../docs/maintainers/directory-layout.md)。
