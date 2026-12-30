# A/B/C 实机评测 — test 集（隐藏，只跑一次）

- 运行：`python experiments/run_ab.py --split test --arms A,B,C --budget 700`（lead 亲自跑，2026-12-31 01:03–01:13）
- 模型：本机 `qwen4-local/qwen4`（Qwen4-35B-A3B @ 127.0.0.1:18102），temperature=0，max_tokens=512；三臂同题、同 system prompt（含 `当前日期：2026-12-30`）、同 Token 预算 700（`estimate_tokens` 统一计数）。
- 数据：`experiments/data/test.json`（seed 20261231；20 题；领域/实体与 dev 不相交）sha256 `922f190f9ed2c69f8adebdd029b3dc8beb1eb242531af9cbca97b7a1ee797837`。
- 编译器：`context_compiler.py` 42775 B sha256 `17e6e590…f06ce36`，`assessment.py` `0e66db06…`；run meta `compiler_changed_during_run=false`，结束 hash 一致。
- 结果文件：`experiments/results/ab_test_20261231-010353.json` / `summary_test_20261231-010353.md`。**test 在本轮之前从未运行、未据 test 调过规则。**

## 总表

| arm | correct | accuracy | 应说未知时说了未知 | 冲突题点出冲突 | 可答题误说未知 | 平均 ctx token |
|---|---|---|---|---|---|---|
| A 原始拼接 | 17/20 | 0.85 | 6/6 | 3/3 | 3/14 | 700.0 |
| B 通用压缩 | 19/20 | 0.95 | 6/6 | 3/3 | 1/14 | 669.85 |
| C TF-DCA 编译 | 20/20 | 1.00 | 6/6 | 3/3 | 0/14 | 669.4 |

分类 accuracy（A/B/C）：direct_fact 3/3/3；conflict 3/3/3；stale **0/2/3**；missing_evidence 3/3/3；multi_condition 3/3/3；negation 3/3/3；numeric_time 2/2/2。

## 诚实解读（不要把它当成“TF-DCA 已被证明更强”）

- **唯一有区分度的是 stale**：旧值原文写“目前…”且被多次转载，新值已是 2026 年。A 0/3；B 2/3；C 3/3。C 相对 B 的全部领先就是这 1 题（5 个百分点，n=20 单次，不能当统计显著）。
- 其余 5 类在 700 token 预算下三臂几乎都满分（天花板效应），本次没有区分度；这既说明基线不弱，也说明当前测试集偏易/偏模板化。
- 测试集是**确定性程序生成的合成题**（多领域、多实体、dev/test 不相交），不是自然语料；它只能证明“换领域/实体模板后规则仍成立”，**不能证明开放世界泛化**。真正的泛化还需要自然语料、冲突表述变体、多次重复、更多模型。
- 评测过程透明留档：dev 上经过多轮修复（红队 6 个缺陷 + 2 个排序缺陷），见 `results/prefix/`、`results/interim/` 与 `docs/REVIEW-COMPILER-20261231.md`。test 在冻结后只跑这一次。

## 结论

在“同模型、同预算 700 token、同日期提示”的实机条件下，C 组没有出现“更贵/更保守”的代价：平均上下文 669.4 token（B 669.85、A 700），可答题误说未知 0/14（B 1/14、A 3/14），test 20/20。但要声称整体优越性，需要更大的自然题集与多次运行；当前证据支持的是：**命题编译层在冲突/过期/多条件/未知保留的结构化场景下不劣化，并对“过期值 vs 当前值”有可测收益**。
