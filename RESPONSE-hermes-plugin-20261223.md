# 应答表：HANDOFF-hermes-plugin-20261223.md（2026-12-23 交付；2026-12-30 审计后更新数字）

| # | 交付项 | 状态 | 证据 / 说明 |
|---|--------|------|------------|
| 1 | 方案二选一 + 对比表 | 选 **A = MCP server** | 侵入度：0（不 import pi、不改 wb-workbench）；拔插：删 `mcp.json` 一行；故障面：独立进程，挂了 pi 照跑；改动面：0 行宿主代码 |
| 2 | 原型 + INSTALL.md | 已交 | `pi-plugin/tf_dca_mcp.py`（v0.1.0）+ `pi-plugin/INSTALL.md`（注册/卸载/自检） |
| 3 | 工具面 ≤2 | 已交 | `tf_context` / `tf_truth_check`；JSON schema；版本号 0.1.0 |
| 4 | 鲁棒性（给数字） | 10/10 PASS | `run_robustness.py`：服务不可用(spawn失败/立即退出)、3s 超时、空结果、缺参、畸形输入、畸形输出、杀进程重连、注入原文 round-trip 全过；`hermes_func_test.py` 20/20（含无数据 fail-open）；延迟 0.000–0.003s |
| 5 | 候选绑断言 3 个样例 | 部分 | `tf_truth_check` 已直接复用 `tf_dca_core`，规则值不等返回 X；`tf_context` 样例：风险仓硬顶 → facts=1/ref=1；无交易带 → facts=0/ref=1（U_STALE 只进参考）；黄金占比上限 → facts=1。宿主召回候选绑断言仍属 wb-workbench 改动，未做 |
| 6 | 不改 wb-workbench | 已做到 | 无 diff；`PI-PLUGIN-PROPOSAL.md` 不需要（无宿主改动提案） |
| 7 | ≤30 行应答表 | 本文件 | — |

## 2026-12-30 变更

- 插件不再自带值层求值器：`eval_claim` 改为调用 `tf_dca_core.truth_check.resolve_gate`
  （唯一实现；规则值不等 → `X`）。因此插件运行时需要同级 `tf_dca_core/`。
- `run_robustness.py` 修了二进制管道 bytes 未解码（旧版在 S4b 以 TypeError 崩溃、只跑到 S4a）；
  S6 的断言改为接受 `tf_context` 对 task 的 `.strip()` 语义。现 **10/10**。
- `hermes_func_test.py` 的 F10「无数据」场景现在只去掉数据（gate/、assertions/），保留 core 包。

## 仍未做

线上召回接线（召回条目绑定断言 / gate_expr）、真实 pi 临时 agent-dir 的 toolExposure 端到端验证、
`PI-PLUGIN-PROPOSAL.md`（若未来确需改宿主再写）。
