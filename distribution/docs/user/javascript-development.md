# JavaScript/TypeScript 资源与 AOT

各 AOT 交付 profile 共用同一套生成逻辑。产物复用重复的静态契约和调度代码，构建时确定工作流、路由以及 Node 的 ESM 绑定。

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

发行包和 wheel 包含 SDK 运行文件及类型声明。VibeFlow worker、分析器和构建器统一解析 `@vibeflow/plugin`。发行模板的 `tsconfig.json` 将 TypeScript 的 `paths["@vibeflow/plugin"]` 指向 `../kernel/javascript/sdk.d.ts`。这些文件由内核的同一 SDK 复制生成，受到发行清单保护。wheel 用户可以通过 `importlib.resources.files("vibeflow.targets.javascript.resources")` 定位同一文件。无需另装一个同名 npm SDK。

Node 返回的普通对象以 `provides` 的 key 为键。`completion: "immediate"` 直接返回对象。`"suspend"` 返回 Promise，并要求 workflow 的 `pipeline.entry_mode: "async"`。同一 Node 的 Node.js 和浏览器实现使用相同的 `completion` 声明。运行时依据声明检查返回值，再处理该节点的输出。并发使用普通节点、显式分支边和独立的 all 汇合节点，见[普通图并发](graph-concurrency.md)。

```bash
npm ci --prefix javascript_project
python run.py validate --config javascript_project/configs/main.jsonc
python run.py build --config javascript_project/configs/main.jsonc --target node --profile esm-module --out-dir javascript_project/build/node
```

同步 workflow 导出 `runWorkflow(inputs, options)`；异步导出 `runWorkflowAsync(inputs, options)`。例如：

```js
import {runWorkflow} from "./build/node/workflow.js";
const result = runWorkflow({request: {message: "hello"}});
```

Browser/Node 平台由 `build --target` 选择。Rule 始终在 Node worker 环境检查，业务平台只是规则上下文资料。浏览器产物保留执行所需的 Node、helper 和 runtime hook，不打包 Rule 或 compiler hook 的专用 Node 依赖。需要不同执行环境时可以分模块，每个资源仍可与自己的实现放在一起。

项目的 TypeScript、ESLint 和业务测试分别验证类型、编码约定和业务结果。插件入口的初始化与延迟实现的检查时机见[加载与检查](plugins-and-integrations.md#原生加载与生命周期)。

## 相关文档

- [Rule 与 Node](rules-and-nodes.md)：规则选择与自定义检查。
- [多文件资源](multifile-resources.md)：支撑文件、库依赖和样式。
- [运行观测](runtime-observation.md)：业务进度更新与日志。
- [Workflow 协同](workflow-coordination.md)：实例身份与跨工作流调用。
