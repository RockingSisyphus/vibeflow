<!-- vibeflow-directory-purpose -->
# javascript / 异步应用

真实异步 Node 与 BaseLib，经正式 CLI 构建后交由正常应用宿主调用，检查独立数值预期。

持续处理使用 `project/configs/stream.jsonc` 的 `stream` 入口。宿主要单独关闭应用会话时，构建并调用 `project/configs/cleanup.jsonc` 的 `cleanup` 入口。

沙箱运行两个入口，向持续运行的计算器发送两组加数，验证返回的和。计算器等待下一条消息时，应用发出停止信号，确认等待退出，再执行清理并检查关闭回执。

本目录保存真实使用工程、配置与独立预期；驱动和断言按功能统一在 tests/e2e，不保留单独总包或探针。测试复制输入至仓库外工作区后进行修改、构建和运行。

功能域回归入口：

```bash
python tools/run_tests.py -- tests/e2e/test_javascript.py::test_host_stops_a_waiting_loop_and_runs_its_cleanup_entry
```

完整验收及其他平台场景见[测试覆盖](../../TEST_COVERAGE.md)和[开发与验证](../../../docs/maintainers/development.md)。新增目录同步说明职责；运行日志、依赖和构建产物不写入本目录。
