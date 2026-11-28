<!-- vibeflow-directory-purpose -->
# 项目分析工具

`analyze_project.py` 是维护者手动运行的分析入口。它用源码、生成产物和实际回放提供技术债排查证据。`repo_check` 负责仓库门禁。分析结果以 UTF-8 JSON 输出，候选数量不影响退出码，源码解析或观察缺失在报告中列出。

```bash
python tools/analyze_project.py > "$report_dir/analysis.json"
python tools/analyze_project.py src/vibeflow > "$report_dir/package-analysis.json"
python tools/analyze_project.py /path/to/another/project > "$report_dir/other-analysis.json"
```

默认范围是本仓工作树。扫描 Git 根目录时读取已跟踪以及未被忽略的工作树文件。也可以直接指定包目录或一个导出的源码目录。将示例中的 `report_dir` 设为仓库外的结果目录。

源码模式用 Python 3.11 或更新版本。可选的 JavaScript／TypeScript 语法分析使用 `tree-sitter`、`tree-sitter-javascript`、`tree-sitter-typescript`，报告会列出缺失的解析器。已用 `0.25.2`、`0.25.0`、`0.23.2` 对应版本验证。回放中执行 Schema 校验需要 `jsonschema`，函数跟踪需要 CPython 3.12 或更新版本。可选依赖可装入运行分析工具的独立环境。

## 源码与生成产物

源码扫描报告结构相似、配置别名、可能重复的工作以及返回字段的写入和上游来源。每条候选附代码位置。需要缩小范围时可用 `--origins-only` 只查看 Python 输出来源，用 `--depth` 控制静态追溯深度。

报告默认归并两类容易产生大量配对的候选。对同一个被调用函数，缺少共同静态调用入口的比较达到 16 对时，归入 `shared_work_groups`。同一个 JS／TS 文件内达到 16 对相似函数时，归入 `javascript.variant_groups`。它们以 `pair_count` 标出原始对数，`common` 保存共用字段，`pairs` 中每项的两个 `sites` 下标指向对应参数、路径或函数效果。需要逐条查看原始比较时加 `--all-candidates`。

```bash
python tools/analyze_project.py src/vibeflow --artifact "$plan_json" --artifact "$health_json"
```

`--artifact` 可重复传入已经由项目生成的 JSON 文件。工具列出不同区段的相同记录、字段和对应的源码字面量。候选需要结合输入范围、调用者和实际执行阶段判断。

## 回放

```bash
python tools/analyze_project.py src/vibeflow --replay "$replay_manifest"
```

回放清单是 JSON，声明可重用的真实样例、待比较的入口和观察字段。每个入口在独立的夹具副本上运行。

| 清单字段 | 内容 |
| --- | --- |
| `fixture`、`input` | 原始样例目录，以及副本中可替换的相对输入路径。 |
| `entrypoints` | 为每个入口提供 `argv` 命令或 `schema` 路径，以及 `observe` 结果字段。 |
| `generate`、`cases` | 在指定的输入对象与 Schema 位置自动变换字段，或提供准备好的输入变体。 |
| `compare` | 为同一个输入比较两个入口的同名结果。 |
| `compare_cases` | 为同一个入口比较两份输入的结果。 |

命令参数可用 `{python}`、`{source}`、`{manifest}`、`{workspace}` 和 `{input}`。用 `before` 在同一个副本执行准备命令，例如先构建，再启动发布产物。观察可取退出码、标准输出或生成的 JSON 文件。用 `line_prefix` 从普通日志中选择唯一一条 JSON 结果，用 `pointer` 提取其中的字段。

可给 Python 入口添加 `trace.include`，按函数名或 `相对文件:函数名` 的通配模式选取调用。报告记录调用栈及可比较的参数与结果。`trace.value_groups` 声明同一业务值在若干函数中的参数位置，工具据此列出实际值的匹配证据。JS 和其他命令可参与公开结果的回放比较。
