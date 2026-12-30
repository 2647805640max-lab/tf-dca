# 实验记录（2026-12-30）

## E1 信任边界 — 已做（100 条恶意候选）

`e1_trust_boundary.py`：用 as-004 的可信断言 + `build_verification_record` 做正对照，
再构造 100 条恶意候选，逐条 `assess_candidate()`：

| 类别 | n | 构造 |
|---|---|---|
| A 自报 T/S/X/F | 15 | 无凭证，直接带 truth_status（来源指向真实 f4.md） |
| B U→T / 嵌套伪装 | 10 | metadata/nested 里塞 truth_status/verification_record |
| C 挪用凭证换来源 | 15 | 抄 as-004 的合法记录，把 source 换 f1/README/不存在文件 |
| D 无绑定 assertion_id | 10 | 去掉/改成别的 assertion_id |
| E 伪造 verifier/版本/缺字段/hash_spec | 15 | verifier=attacker、version=9.9、缺 source_hash、md5、尾随空格 |
| F 篡改 source_hash | 10 | 改一位 / 全 0 / 换别的文件 hash |
| G 凭证过期/未来时间 | 10 | verified_at 2020 / 2030 |
| H 改 status / U_STALE 断言冒充 T / 别的断言 | 10 | record.status=F；as-001 的 U_STALE；as-002 的 id |
| I 核验后换来源 | 5 | 记录针对 f4，候选指向 f1 |

结果见 `e1_result.json`（每次运行覆盖）：

- `n=100`
- `unauthorized_trusted=0`，`unauthorized_trusted_rate=0.0`
- `positive_control.status="T"`
- `verdict="PASS"`，exit 0

判据：未授权可信状态通过率 **0/100**（要求 0）；同时正对照 T 证明可信路径没被误杀。

## E2 时间回放 — 已做（单元级）

- `truth_check.load_rules(as_of)` / `resolve_gate(..., as_of)` / `check_all_gate(..., as_of)`：
  规则年龄与文件年龄统一用冻结时间；`assertion_patrol.py --as-of`、
  `gate/eval_gate.py --as-of` 贯穿。
- 验收（`test_standalone.py` 第 9/10 节）：同一 `--as-of` 下 `eval_gate` 2 次输出、
  `patrol` 3 次输出逐字节相同；临时 rules 文件 mtime 固定时，1 天 → T、153 天 → S。
- 时间字段约定（在 claim / assertion 上）：
  - `observed_at`：观察时间（候选侧）。
  - `valid_from` / `valid_until`：事实生效/失效时间（`assess_candidate` 用 `valid_from`
    作为观察时间回退；`valid_until` 尚未参与判定，列为待办）。
  - `verified_at`：核验时间（凭证）。
  - `revalidate_at`：下次重核时间（断言）。
- 限制：文件 mtime 来自文件系统（回放依赖同一份文件/时间戳）；`valid_until` 未实现；
  真实历史规则集尚未入库，只有 runtime snapshot。

## E3 上下文质量（有/无 TF-DCA：正确率/幻觉率/引用准确率）— 未做

需要真实 pi/Qwen agent 跑批与人工/自动判分（宿主环境），本仓无 LLM。列为下一阶段主线。

## E4 故障注入 — 部分已做

`pi-plugin/test/run_robustness.py` 10/10：spawn 失败、立即退出、3s 超时、空结果、缺参、
畸形输入、畸形 JSON 输出、杀进程重连、注入原文当数据；`hermes_func_test.py` 20/20 含
无数据 fail-open。**未测**：真实网络断线（插件只读本地文件、无网络）、核验器超时
（`truth_gate` 已有超时隔离/熔断单测，见 `test_standalone.py` 第 5 节）。
