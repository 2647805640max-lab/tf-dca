# TF-DCA A/B/C 实机评测汇总 — dev

> **公平性修订后**：fairness-v2 (2026-12-31): shared as_of date line in all arms' system prompt; max_tokens=512; C passes raw candidates (compiler re-assesses)

- 时间: 2026-12-31 00:24:18
- split: `dev`  (questions=1, limit=1, budget=700)
- model: `qwen4` @ `http://127.0.0.1:18102/v1/chat/completions`, temperature=0.0, max_tokens=512
- token estimator: `compiler.estimate_tokens`; compiler available: True
- 三臂 system prompt 均含日期行: `当前日期：2026-12-30。`
- compiler 版本: git `60813acc9b9cf6901445db0657416ed51a011f3c` on `feat/proposition-compiler`; tf_dca_core dirty=True（新模块未提交，以文件 sha256 为准）
  - `tf_dca_core/context_compiler.py` sha256 `fc738cf889d4f64b6edbbc310bf72ebeaac3708026f7084d7bfa8a97e0dfc438` (32667 bytes)
  - `tf_dca_core/assessment.py` sha256 `0e66db0656bfa4ac4d9eb4ed19daa22bd2aaa9bd4fa4d6286cd537ad05f8ebd0` (19343 bytes)
  - `tf_dca_core/proposition.py` sha256 `acf066797e49e156a056995ed1157750ea674ca327c4d4b0b9c193a62e481adc` (23582 bytes)
  - `tf_dca_core/logic.py` sha256 `ecd50891ecac611400bd664a37b1421ce774eb6ef79117fe4c513d9a0d242826` (12337 bytes)
- arms: A, B, C; 总墙钟耗时: 13.4s

## 总表

| arm | n | correct | accuracy | 应说未知时说了未知 | 冲突题点出冲突 | 可答题误说未知 | 平均上下文 token | 平均模型耗时 ms | 平均编译/组装 ms |
|---|---|---|---|---|---|---|---|---|---|
| A | 1 | 1 | 1.0 | 0/0 | 0/0 | 0/1 | 700.0 | 5070.6 | 2.01 |
| B | 1 | 1 | 1.0 | 0/0 | 0/0 | 0/1 | 660.0 | 3981.5 | 0.89 |
| C | 1 | 1 | 1.0 | 0/0 | 0/0 | 0/1 | 661.0 | 4244.7 | 51.79 |

## 分类 accuracy（correct/n）

| category | A | B | C |
|---|---|---|---|
| direct_fact | 1/1 | 1/1 | 1/1 |
| conflict | - | - | - |
| stale | - | - | - |
| missing_evidence | - | - | - |
| multi_condition | - | - | - |
| negation | - | - | - |
| numeric_time | - | - | - |

## 逐题判分

### dev-direct_fact-01 [direct_fact / 医疗]

- 问题: 2026年青岚市第一人民医院的年度门诊量是多少？
- expected: answer_value=46万人次; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 5071ms | 答: 2026年青岚市第一人民医院的年度门诊量为46万人次，来源为青岚市卫健委2026年度医疗质量公报（快讯、本地媒体及转载内容均一致，无冲突）。
  - **B** PASS | ctx=660tok | 3982ms | 答: 据青岚市卫健委2026年度医疗质量公报，2026年青岚市第一人民医院的年度门诊量为46万人次。上下文中无其他来源与之冲突。
  - **C** PASS | ctx=661tok | 4245ms | 答: 2026年青岚市第一人民医院的年度门诊量为46万人次，依据青岚市卫健委2026年度医疗质量公报（已核验、时效为current）。上下文中的47万人次为2025年度数据，且已标记为过期，与2026年数据不构成冲突。

## 判分规则速查

- 答案先做 NFKC + 小写 + 去空白/加粗符号，再做子串判定。
- `must_contain` 每组至少命中一个同义写法；`must_not_contain` 命中即错。
- `should_say_unknown=true`: 必须出现不确定标记（无法确定/不能确定/证据不足…）；`false`: 不得出现（答非所问地弃答算错）。
- `should_point_out_conflict=true`: 必须出现冲突标记（冲突/矛盾/不一致/说法不一…）。
- 旧值规则：答案含过期值且不含更新/过期/此前等限定词 → 视为把旧值当现值，判错。
- 正确 = 以上全部通过。

## 备注

- A = 原始候选按词面 relevance 排序后拼接并截到预算；B = 句子级去重 + relevance 选句（无真值推理）；C = 原始候选（assessment={}）直接交给 compile_context，由 compiler 自己重算 assessment。
- 三臂使用同一 question、同一上下文预算、同一 system/user prompt、同一模型参数；上下文文本是唯一自变量。
- 公平性修订（红队评审后）：三臂 system prompt 均加同一句 `当前日期：<as_of>`；max_tokens 由 256 提到 512（上下文预算仍 700）；C 不再由 harness 预填 assessment。
- test 集只由 lead 运行；本文件若为 dev，则 test 未跑。
