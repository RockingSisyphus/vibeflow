# 运行发行包自带示例

在解压后的发行包根目录执行下列命令。任选一个示例，验证本地环境后生成审核图。

## Python

需要 Python 3.11 或更新版本。检查并执行 `python_project` 自带的工作流，再生成审核图。

```bash
python run.py validate --config python_project/configs/main.jsonc
python run.py run --config python_project/configs/main.jsonc --input python_project/probe_input.json
python run.py review --config python_project/configs/main.jsonc
```

节点声明与部署方式见[Python 开发](python-development.md)。

只运行 Python 示例时，可以直接打开 `review` 返回的单流程快照。如果还要在「项目目录」中浏览两个示例，先安装下文的 JavaScript 依赖，再运行 `review` 更新总览。

## JavaScript / TypeScript

安装随包锁定的依赖，检查、构建并执行 `javascript_project` 自带的工作流，再生成审核图。

```bash
npm ci --prefix javascript_project
python run.py validate --config javascript_project/configs/main.jsonc
python run.py build --config javascript_project/configs/main.jsonc --target node --profile esm-module --out-dir javascript_project/build/node
node javascript_project/scripts/workflow_execution_probe.mjs
python run.py review --config javascript_project/configs/main.jsonc
```

节点声明与生成入口见[JavaScript 开发](javascript-development.md)。

## 查看流程

打开 `review` 返回的 HTML 快照链接。也可以双击发行包根目录的 `vibeflow-preview.html`，从「项目目录」或历史列表选择对应记录。操作说明见[本地预览](local-preview.md)。
