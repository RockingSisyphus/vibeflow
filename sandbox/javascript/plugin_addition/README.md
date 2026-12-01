<!-- vibeflow-directory-purpose -->
# javascript / Plugin 应用

选择插件后，Nodeset 通过插件提供的库计算加法。输入 5 时，默认配置返回 8，覆盖节点参数后返回 9。运行插件分别输出 standard 和 estimate 的完成回执。测试通过 CLI 检查资源归属和配置错误，验证规划中的插件在 Architecture 中可见，再通过搬移后的构建产物验证实际结果。

本目录保存真实使用工程、配置与独立预期；驱动和断言按功能统一在 tests/e2e，不保留单独总包或探针。测试复制输入至仓库外工作区后进行修改、构建和运行。

功能域回归入口：

```bash
python tools/run_tests.py -- tests/e2e/test_plugins.py
```

完整验收及其他平台场景见[测试覆盖](../../TEST_COVERAGE.md)和[开发与验证](../../../docs/maintainers/development.md)。新增目录同步说明职责；运行日志、依赖和构建产物不写入本目录。
