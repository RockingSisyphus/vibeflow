# JavaScript/TypeScript 资源与 AOT

用 JS/TS 编写工作流节点，再为 Node.js 或浏览器构建可部署的 JavaScript 产物。

## 业务 Node 与类型

`nodes/text.ts`：

```ts
import {defineNode} from "@vibeflow/plugin";

export const normalize = defineNode({
  id: "example.normalize_text", node_type: "vibeflow.type.process",
  display_name: "Normalize text", description: "Normalizes supplied text.",
  contract: {
    requires: [{type: "text.raw", cardinality: "exactly_one", display_name: "Raw text"}],
    provides: [{key: "normalized_text", type: "text.normalized", display_name: "Normalized text"}],
    input_semantics: {"text.raw": ["Text before normalization."]},
    output_semantics: {normalized_text: ["Normalized whitespace."]},
  },
  run(inputs, params, context) {
    const normalizedText = inputs["text.raw"].value.trim().replace(/\s+/g, " ");
    return {normalized_text: normalizedText};
  },
});
```

直接提供 `run`、`check`、`implementation` 时，实际导出的资源对象确定实现身份。若同时显式填写同语言 `source/implementations`，它必须指向同一实现；同文件导出别名可以使用。指向另一文件或另一资源的声明会返回 `RESOURCE.IMPLEMENTATION.CONFLICT`，诊断包含声明和实际实现位置。没有直接函数的延迟定义仍由 `source` 绑定，核对来源不会额外加载延迟模块。

`vibeflow_project.jsonc` 只保存项目及工具链信息：

```jsonc
{"project_target": "javascript", "javascript": {"package_root": ".", "external_packages": []}}
```

workflow 显式启用：

```jsonc
{"plugins": [{"source": {"kind": "file", "ref": "plugins/schemas/plugin.ts"}}], "pipeline": { /* definition_id 引用 nodes/ 中的业务定义 */ }}
```

## SDK 解析与运行协议

JS/TS 分析要求项目能解析 TypeScript 7（`>=7 <8`）。构建还需要项目可解析的 esbuild。发行样例的 `npm ci` 会按随包锁文件安装这些依赖。

在项目源码中从 `@vibeflow/plugin` 导入 SDK，由 VibeFlow 解析该模块。发行模板的 `tsconfig.json` 已将编辑器的 `paths["@vibeflow/plugin"]` 指向随包提供的 `../kernel/javascript/sdk.d.ts`，无需另外安装同名 npm 包。

Node 返回的普通对象以 `provides` 的 key 为键。`completion: "immediate"` 直接返回对象。`"suspend"` 返回 Promise，并要求 workflow 的 `pipeline.entry_mode: "async"`。同一 Node 的 Node.js 和浏览器实现使用相同的 `completion` 声明。运行时依据声明检查返回值，再处理该节点的输出。并发使用普通节点、显式分支边和独立的 all 汇合节点，见[普通图并发](graph-concurrency.md)。

```bash
npm ci --prefix javascript_project
python run.py validate --config javascript_project/configs/main.jsonc
python run.py build --config javascript_project/configs/main.jsonc --target node --profile esm-module --out-dir javascript_project/build/node
```

## 批量构建

同一工作区内有多个 JavaScript 工作流时，可以重复使用 `--also CONFIG OUT_DIR`。

```bash
python run.py build --target node --profile esm-module \
  --config javascript_project/configs/main.jsonc --out-dir javascript_project/build/main \
  --also javascript_project/configs/second.jsonc javascript_project/build/second
```

每份配置独立检查并写入自己的输出目录。平台、profile 和其他构建选项共用。`--workflow-id` 用于 `--config` 对应的首个工作流，后续工作流使用各自生成的 ID。

结果 JSON 的 `builds` 按构建顺序列出每份配置的状态和产物。遇到首个失败时，命令返回退出码 1，保留此前已发布的产物。单个工作流继续返回原有的结果结构。

## 使用构建产物

同步 workflow 导出 `runWorkflow(inputs, options)`；异步导出 `runWorkflowAsync(inputs, options)`。例如：

```js
import {runWorkflow} from "./build/node/workflow.js";
const result = runWorkflow({request: {message: "hello"}});
```

用 `build --target node` 或 `build --target browser` 选择运行平台。面向浏览器发布时，业务节点和运行钩子应使用浏览器可用的 API。Rule 与编译钩子在构建时执行，可使用 Node.js 依赖。需要不同环境时，将构建期和运行期实现放在各自的模块中。

项目的 TypeScript、ESLint 和业务测试分别验证类型、编码约定和业务结果。插件入口的初始化与延迟实现的检查时机见[加载与检查](plugins-and-integrations.md#原生加载与生命周期)。

## 相关文档

- [Rule 与 Node](rules-and-nodes.md)：规则选择与自定义检查。
- [多文件资源](multifile-resources.md)：支撑文件、库依赖和样式。
- [运行观测](runtime-observation.md)：业务进度更新与日志。
- [Workflow 协同](workflow-coordination.md)：实例身份与跨工作流调用。
