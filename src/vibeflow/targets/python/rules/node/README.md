<!-- vibeflow-directory-purpose -->
# src/vibeflow/targets/python/rules/node

## 目录用途与边界

保存 Python 节点及其相关源码的 Rule 实现和绑定。共用声明归共享层，Python 源码事实提取归 `quality/source_analysis/`。

- 运行日志、缓存、依赖安装和候选构建放在仓库外临时工作区。
- 新文件按职责归置；过时内容由 Git 历史追溯，不保留旧路径兼容层。

完整归位规则见[仓库目录职责](../../../../../../docs/maintainers/directory-layout.md)。
