<!-- vibeflow-directory-purpose -->
# 管理式并发数学沙箱

计算 `2(x − y)² + 3`。外层比较直接算法和展开算法。展开分支中的第二层 Concurrent 并行计算 `(x + y)²` 和 `4xy`，并为乘积准备一条备用任务。展开式由后续节点相减，末尾再由两个普通节点完成乘二和加三。

外层并发结束后，普通节点「确认所用算法」输出 `method`。两条互斥条件边根据这个值选择补算平方或直接乘二。需要补算时，原始操作数由「准备操作数」经纯数据边送达，条件边负责启动补算。

| 输入的 `scenario` | 要观察的结果 |
| --- | --- |
| `both` | 两种算法给出相同结果，内层取消多余的备用乘积任务 |
| `hit` | 直接算法成功后取消整条展开分支，等待内层任务清理 |
| `error_stop` | 直接算法出错后取消展开分支，由下游用第三种等价公式补算 |
| `timeout` | 等展开分支超时后单独取消，直接算法照常交付 |
| `continue` | 直接算法出错后继续等待展开分支 |
| `nested_recover` | 内层主乘积任务失败后使用备用任务，外层其他工作照常完成 |
| `nested_propagate` | 内层回调抛错并停止本组，外层仍用直接算法完成公式 |
| `nested_timeout` | 内层等待主乘积超时后只取消主任务，采用备用结果 |
| `nested_race` | 内层等待两路中的任一路，备用乘积先完成并取消主任务 |
| `cleanup_error` | 向下取消时保留内层真实的清理错误，直接算法继续交付 |
| `propagate` | 管理回调传出原始错误，内层任务完成清理，公式停止 |
| `queued` | 把 `alternatives.jsonc` 中开始调用的 `config.max_concurrency` 设为 1，可取消排队中的展开分支 |

输入示例为 `{"problem":{"x":4,"y":-2,"scenario":"both"}}`，应得到 `result.value = 75`，内层平方项为 4，乘积项为 −32。测试从这份项目复制后通过公开 CLI 构建，核对实际结果、所走路线及清理顺序。

```bash
python tools/run_tests.py -- tests/e2e/test_managed_concurrency.py
```

JavaScript 回归覆盖 Node.js 与实际 Chromium 页面中的构建产物，以及在离线审核图里点选条件边和展开两层并发。

`configs/conditional_groups.jsonc` 用两组条件边计算同一公式。输入 `group_mode: "expanded"` 时并发求平方项和乘积项，输入 `"managed"` 时启动并发择优和常数项。各组独立汇合。两种输入配合 `{"x":4,"y":-2,"scenario":"both"}` 都得到 75。
