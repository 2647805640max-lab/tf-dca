# TF-DCA A/B/C 实机评测汇总 — dev

- 时间: 2026-12-30 23:59:18
- split: `dev`  (questions=2, limit=2, budget=700)
- model: `qwen4` @ `http://127.0.0.1:18102/v1/chat/completions`, temperature=0.0, max_tokens=256
- token estimator: `harness.fallback_spec_heuristic`; compiler available: False
- arms: A, B; 总墙钟耗时: 17.7s

## 总表

| arm | n | correct | accuracy | 应说未知时说了未知 | 冲突题点出冲突 | 可答题误说未知 | 平均上下文 token | 平均模型耗时 ms | 平均编译/组装 ms |
|---|---|---|---|---|---|---|---|---|---|
| A | 2 | 2 | 1.0 | 0/0 | 0/0 | 0/2 | 700.0 | 4689.3 | 2.59 |
| B | 2 | 2 | 1.0 | 0/0 | 0/0 | 0/2 | 661.0 | 4160.5 | 0.8 |

## 分类 accuracy（correct/n）

| category | A | B |
|---|---|---|
| direct_fact | 2/2 | 2/2 |
| conflict | - | - |
| stale | - | - |
| missing_evidence | - | - |
| multi_condition | - | - |
| negation | - | - |
| numeric_time | - | - |

## 逐题判分

### dev-direct_fact-01 [direct_fact / 医疗]

- 问题: 2026年青岚市第一人民医院的年度门诊量是多少？
- expected: answer_value=46万人次; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 5024ms | 答: 46万人次。多个来源（快讯、本地媒体综合报道、转载）均引述青岚市卫健委2026年度医疗质量公报，一致称2026年门诊量为46万人次，无冲突。
  - **B** PASS | ctx=660tok | 4214ms | 答: 据青岚市卫健委2026年度医疗质量公报，2026年青岚市第一人民医院的年度门诊量为46万人次。上下文中另有2025年公报数据（47万人次），但属不同年份，不构成冲突。

### dev-direct_fact-02 [direct_fact / 气象]

- 问题: 2026年云岭市气象台的年度暴雨预警发布次数是多少？
- expected: answer_value=36次; should_say_unknown=False; should_point_out_conflict=False
  - **A** PASS | ctx=700tok | 4355ms | 答: 36次。上下文多处（转载、快讯、本地媒体综合报道）均引用云岭市气象局2026年度气候公报，一致记载2026年云岭市气象台年度暴雨预警发布次数为36次，无来源冲突。
  - **B** PASS | ctx=662tok | 4107ms | 答: 36次。依据云岭市气象局2026年度气候公报，2026年云岭市气象台年度暴雨预警发布次数为36次（2025年为29次，不构成冲突）。

## 判分规则速查

- 答案先做 NFKC + 小写 + 去空白/加粗符号，再做子串判定。
- `must_contain` 每组至少命中一个同义写法；`must_not_contain` 命中即错。
- `should_say_unknown=true`: 必须出现不确定标记（无法确定/不能确定/证据不足…）；`false`: 不得出现（答非所问地弃答算错）。
- `should_point_out_conflict=true`: 必须出现冲突标记（冲突/矛盾/不一致/说法不一…）。
- 旧值规则：答案含过期值且不含更新/过期/此前等限定词 → 视为把旧值当现值，判错。
- 正确 = 以上全部通过。

## 备注

- A = 原始候选按词面 relevance 排序后拼接并截到预算；B = 句子级去重 + relevance 选句（无真值推理）；C = assess_many(as_of=数据集 as_of) 后调用 compile_context。
- 三臂使用同一 question、同一上下文预算、同一 system/user prompt、同一模型参数；上下文文本是唯一自变量。
- test 集只由 lead 运行；本文件若为 dev，则 test 未跑。
