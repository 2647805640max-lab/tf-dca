# 信任边界与核验凭证（2026-12-30，P0）

## 威胁

召回候选（来自知识库文件、RAG chunk、记忆、外部资料）可能自带
`truth_status: "T"`。旧版 `truth_gate.assess_candidate()` 直接采用该字段 →
被审查对象自己给自己签发可信证明。

## 现在（唯一规则）

`assess_candidate(cand, cfg, now)` **从不采用候选自带的 `truth_status` / `truth_reason`**
（仅在 `truth_reason` 里附一句"候选自报 X 不受信"）。候选获得 T/S/X/F 的路径只有：

1. **可信核验路径**：候选带 `verification_record`，由
   `tf_dca_core.truth_check.verify_verification_record()` 核验通过；或
2. **可信求值器**：候选带 `gate_expr`，由 `truth_gate.evaluate_expression()` 对
   picture_logic/KB fixture 求值（返回的状态来自求值器，不来自候选字段）。

任何一项不满足 → 凭证无效 → 继续走未验证启发式（U_NOREF / U_UNCOVERED / U_STALE 等），
最终一定是 `U_*`。

## verification_record（签发：`truth_check.build_verification_record()`）

```json
{
  "assertion_id": "as-004",
  "status": "T",
  "verifier": "tf_dca_core.truth_check",
  "source_hash": "<sha256 hex>",
  "hash_spec": {"algorithm": "sha256", "normalization": "utf8-lf-v1"},
  "source_kind": "file",
  "rules_version": 3,
  "verified_at": "2026-12-30T12:00:00+08:00",
  "verification_version": "1.0",
  "claim_hash": "<sha256 of canonical claim JSON>"
}
```

## 核验时检查什么（`verify_verification_record`）

1. 字段齐全；`verifier == "tf_dca_core.truth_check"`；`verification_version == "1.0"`；
   `hash_spec == utf8-lf-v1`；`status` 是合法九态。
2. `assertion_id` **必须在可信断言库**（`assertions/assertions.jsonl`，可用
   `cfg["verification"]["assertion_store"]` 或 env `TF_DCA_ASSERTION_STORE` 指定）中。
3. `claim_hash` 等于可信断言库里该条 `claim` 的规范化指纹（拿 A 的凭证给 B 用 → 失败）。
4. `rules_version` 等于当前规则快照的 `version`（规则升级后旧凭证失效）。
5. `source_hash` 等于**按可信断言的 source 现算**的 `normalized_sha256`（CRLF→LF）；
   源文件改了/没了/换文件 → 失效。候选自己提供的 hash 不参与比较。
6. `verified_at` 合法、不晚于核验时间、不超过 `MAX_VERIFY_AGE_DAYS=30` 天；
   若断言带 `revalidate_at`，核验时间不能晚于它。
7. **现场重判**：`resolve_gate(可信断言的 claim, 当前 rules, as_of=now)` 的状态必须等于
   `record.status`，并且等于断言库里该条的 `status`（防止旧结论/手改凭证）。

之后在 `assess_candidate` 里还有候选绑定（`_verify_candidate_record`）：

8. 候选的 `assertion_id` == `record.assertion_id`；
9. file 类断言：候选的 `source.uri`/`pointer.file` 必须与断言来源是**同一个文件**（samefile）；
10. 候选若带 `content`，必须包含该断言核验过的 `needle`（防止借壳夹带）。

## 哪些数据算"可信"、哪些不算

| 数据 | 是否可信来源 | 说明 |
|---|---|---|
| `assertions/assertions.jsonl` 的 `status` / `claim` | 是 | 由 `assertion_patrol.py --apply` 调用 `truth_check.resolve_gate` 写入 |
| `gate/rules_snapshot.json` | 是（只读快照） | 由 `read_rules` 导出；version 参与凭证绑定 |
| 候选的 `truth_status`、`truth_reason` | **否** | 仅作 `declared_truth_status` 元数据 |
| 候选的 `verification_record` 文字 | **否** | 只是"曾核验"的声明，必须经上述 1–10 复核 |
| `gate_expr` 求值结果 | 是 | 由 `truth_gate.evaluate_expression` 计算 |

## 重要边界（诚实说明）

- `verification_record` **不是签名/密钥凭证**，是"可复核的核验声明"。安全来自
  "**可信断言库 + 现场重判 + 来源/规则版本/时间绑定**"，不是来自字段本身。
  攻击者可以复制 as-004 的合法记录并指向同一文件 f4.md，但这只能得到 as-004 的 T
  （该断言本来就是 T），**不能把任意内容变成 T**；T 永远绑定到可信断言库里已有的断言。
- 因此目前不能给"用户新写的任意事实"直接发凭证——那需要新的可信断言进入断言库
  （`assertion_patrol` / 人工重锚），这是有意的闸门。
- 残留风险：断言库本身被篡改、规则快照被替换、无签名密钥/HSM、`wb-workbench` 侧召回
  尚未真正接入；详见 `EXPERIMENTS-20261230.md` 与 README 的 Status。

## 复验

```powershell
python e1_trust_boundary.py        # 100 条恶意候选；期望 unauthorized_trusted=0，正对照 T，exit 0
python test_standalone.py          # 含第 4/10 节信任边界断言
```
