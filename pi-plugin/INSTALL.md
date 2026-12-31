# pi-plugin 安装说明（tf-dca MCP server，版本 = `tf_dca_core.__version__`，当前 1.1.0）

`tf_dca_mcp.py` 是一个 stdio MCP server，只读本仓的
`gate/rules_snapshot.json` 与 `assertions/assertions.jsonl`，对外提供 2 个工具：

| 工具 | 入参 | 返回 |
|---|---|---|
| `tf_context` | `{"task": "<任务/查询文本>"}` | `facts`(T/S) / `conflicts`(X) / `reference`(U) / `counts` / `zones` |
| `tf_truth_check` | `{"claim": {"source":"rules","key":"...","value":...}}` 或 `{"source":"file","path":"...","contains":"..."}` | 单条断言的九态 `status` + `current` / `why` / `source` / `as_of` / `age_days` |

## 依赖

- Python 3.10+；只用标准库（无 pip 依赖）。
- 必须保留仓库布局：`pi-plugin/` 与 `tf_dca_core/` 是兄弟目录（插件复用
  `tf_dca_core.truth_check`；若单独拷贝插件，请把仓库根目录加进 `PYTHONPATH`）。
- 不需要 `WB_PCAPI_ROOT`；`tf_truth_check` 的 claim 里可用 `<TF_DCA>` 占位符，指向本仓根
  （也可用环境变量 `TF_DCA_ROOT` 覆盖）。

## 注册到 pi（Hermes 侧一步）

在 pi 的 `mcp.json` 里加一条（把路径换成本机绝对路径）：

```json
{
  "mcpServers": {
    "tf-dca": {
      "command": "python",
      "args": ["C:\\path\\to\\tf-dca\\pi-plugin\\tf_dca_mcp.py"],
      "env": {"PYTHONUTF8": "1"}
    }
  }
}
```

说明：

- 若走 wb-workbench 的临时 agent-dir，`tool_router.patch_mcp_config` 会把新 server 的
  toolExposure 设为 `deferred`；需要先 `tool_search` 加载，或用直连的 agent-dir 测试。
- **实机结论（pi 1.10.0 + qwen4-local，2026-12-30）**：`exposure=deferred` +
  `tf_context: direct` 时模型会直接调 `tf_context`；但 `tf_truth_check` 留在 deferred 时，
  含糊的"核验断言"请求会被 `tf_context` 接走并把"值不等"错误地说成"查无/不成立"。
  需要核验能力时，建议把 `tf_truth_check` 也加入 direct（wb-workbench 的
  `basic_tools_server_side`）。
- **不改 wb-workbench 任何代码**；拔插只改这一条配置（删除条目或 `enabled:false`）。
- 独立进程、stdio、只读文件；任何内部错误返回结构化错误文本（`isError:true`），不崩不阻塞。

## 卸载

从 `mcp.json` 删掉 `tf-dca` 条目（或设 `enabled:false`）即可回到原行为。

## 自检

```powershell
python pi-plugin/test/hermes_func_test.py    # 功能/鲁棒性 20/20（含无数据 fail-open）
python pi-plugin/test/run_robustness.py      # 10/10（spawn失败/3s超时/空结果/畸形输入输出/重连/注入）
```

两者的退出码 0 表示全部通过；`run_robustness.py` 最后会打印 5 个样例任务在装上插件后的
`facts/conflicts/reference` 计数，用于对照拔插前后行为。
