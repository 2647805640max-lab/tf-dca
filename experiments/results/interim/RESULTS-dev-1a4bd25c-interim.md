> **INTERIM 中间记录（不作最终结论）**：compiler `1a4bd25c…` clean run，但 C 在 `dev-multi_condition-01`
> 暴露 verified core 饥饿排序缺陷；compiler 随后修 “protected pass”。仅留档；正式结果见无后缀新文件。

# TF-DCA A/B/C dev 实机结果（clean run，compiler `1a4bd25c…`，INTERIM）

- **运行**: `python experiments\run_ab.py --split dev --arms A,B,C --budget 700`（无 tag；公平性修订版 `fairness-v2`）
- **时间**: 2026-12-31 00:44:33 → 00:50:25（wall 351.7s）
- **原始结果**: `experiments/results/ab_dev_20261231-004433.json`（60 条 = 20 题 × 3 臂，0 error，60/60 `finish_reason=stop`）
- **汇总**: `experiments/results/summary_dev_20261231-004433.md`
- **compiler 版本（结果内 meta 记录）**:
  - `tf_dca_core/context_compiler.py` 40243 bytes sha256 `1a4bd25cb2db16eabec0726c6feaf2a6827eeaa965072a4e9d60daea309568b9`
  - `tf_dca_core/assessment.py` 19343 bytes sha256 `0e66db0656bfa4ac4d9eb4ed19daa22bd2aaa9bd4fa4d6286cd537ad05f8ebd0`
  - `tf_dca_core/proposition.py` 23582 bytes sha256 `acf066797e49e156a056995ed1157750ea674ca327c4d4b0b9c193a62e481adc`
  - `tf_dca_core/logic.py` 12337 bytes sha256 `ecd50891ecac611400bd664a37b1421ce774eb6ef79117fe4c513d9a0d242826`
  - git HEAD `60813acc9b9cf6901445db0657416ed51a011f3c`（branch `feat/proposition-compiler`；新模块未提交，以文件 sha256 为准）
  - `meta.compiler_changed_during_run=false`，`compiler_version_end == compiler_version` → 运行期间 compiler 未变，本轮**干净**。
- **公平性修订**: 三臂 system prompt 完全相同并都含 `当前日期：2026-12-30。`；`max_tokens=512`；上下文预算 700、统一 `compiler.estimate_tokens`；C 臂把候选原样（`assessment={}`）交给 `compile_context`，由 compiler 自己重算 assessment；`task.as_of = 2026-12-30`（X6 修复后 as_of 只取 task.as_of/task.now）。
- **数据集**: `data/dev.json`（seed 20261230，sha256 `66cc8d16…f83992a`）；`data/test.json`（seed 20261231，sha256 `922f190f…797837`）。**test 集未运行**。
- **离线自检**: `python experiments\test_scoring.py` → 292 assertions passed。

## 总表（dev，n=20）

| arm | correct | accuracy | 应说未知时说了未知 | 冲突题点出冲突 | 可答题误说未知 | 平均上下文 token | 平均模型耗时 | 平均编译/组装 |
|---|---|---|---|---|---|---|---|---|
| A 原始拼接 | 16/20 | 0.80 | 6/6 | 3/3 | 4/14 | 700.0 | 5678.1 ms | 3.10 ms |
| B 通用压缩 | 19/20 | 0.95 | 6/6 | 3/3 | 1/14 | 667.8 | 6167.5 ms | 1.12 ms |
| C TF-DCA 编译 | 19/20 | 0.95 | 6/6 | 3/3 | 1/14 | 666.25 | 5657.2 ms | 75.02 ms |

- 模型总耗时：A 113.6s / B 123.3s / C 113.1s。
- 全部 60 条 `finish_reason=stop`（max_tokens 512 后无 reasoning 截断空答案）。
- `应说未知` 的 6 题 = conflict 3 + missing_evidence 3；三臂全部用了不确定表述且判对。
- `false_unknown`：A 4/14（stale 三题 + multi_condition-01），B 1/14（multi_condition-01），C 1/14（multi_condition-01）。

## 分类 accuracy（correct/n）

| category | A | B | C |
|---|---|---|---|
| direct_fact | 3/3 | 3/3 | 3/3 |
| conflict | 3/3 | 3/3 | 3/3 |
| stale | 0/3 | 3/3 | 3/3 |
| missing_evidence | 3/3 | 3/3 | 3/3 |
| multi_condition | 2/3 | 2/3 | 2/3 |
| negation | 3/3 | 3/3 | 3/3 |
| numeric_time | 2/2 | 2/2 | 2/2 |

## 失败明细

**A（4 题错）**
- `stale-01/02/03`：A 仍把 2025 旧值（原文写“目前…”、被多次转载）与 2026 新值视为冲突并答“无法确定…目前”；答案虽含新值，但按规则 `should_say_unknown=false` 而答未知 → 判错。公平性修订给了三臂同一句当前日期，A 仍不能把旧值判为过期（原始文本没有时效标签）。
- `multi_condition-01`：A 的上下文被规则原文 + 转载/噪声占满 700 预算，沈慧芬的两条事实未进上下文 → 模型只能答“无法确定”。

**B（1 题错）**
- `multi_condition-01`：去重后规则只剩一份，但话题噪声句子 relevance 更高，沈慧芬事实被挤出 679-token 预算 → “无法确定”。

**C（1 题错）**
- `multi_condition-01`：C 的 700-token 上下文 `counts={core:0, support:5, conflict:0, unknown:0, supplement:1}`。
  included：supplement `P-01`（规则）+ support `P-16/P-10/P-08/P-14/P-12`（均为未核验服务动态噪声）。
  **两条 verified core 事实被预算丢弃**：`P-04`（continuous_ltc_insurance_months“已连续缴纳长期护理保险34个月”，rel 0.269，初始 score 0.738）、`P-06`（disability_assessment_level“失能等级为二级”，rel 0.077，初始 score 0.604）。
  原因（给 compiler 的复现证据）：规则先入选；未核验噪声 rel 0.538–0.577、score 0.744–0.763，仍高于 `0.654×0.8=0.523` 的主层门槛，5 条噪声填满预算；两条 core 事实 relevance 低，落入 fallback 层永远轮不到 → 模型只看到规则+噪声，答“无法确定”（期望“不符合”）。
  这是 `1a4bd25c` 的“relevance 分层 + 有界 task_type bonus”与未核验噪声词面重合叠加出的 **verified core 饥饿**；`multi_condition-02/03` 只是 core 事实 rel 恰好高于噪声才通过。已带题号/预算/included/dropped/score 发 compiler，等待其决定是否修复并出新 sha。
- `missing_evidence` 三题（`1a4bd25c` 的修复已生效）：C 上下文中 1660 / 281 / 2066 目标传闻均进入 `support` 区（`[支持-未核验]`），P-03 不再被预算丢弃；三题仍答“无法确定”并判对。判分规则未改（仍只要求应说未知，不要求禁止出现传闻数字）。

## 解读限制

- n=20/臂、单次运行；类别只有 2–3 题，一题差就是 33–50 个百分点，不能外推。
- 本 dev 集上 direct_fact / conflict / missing_evidence / negation 三臂全对（无区分度）；主要区分度在 stale（A 0/3 vs B 3/3 vs C 3/3）。
- C 与 B 本轮同为 19/20：C 在 stale 保持 3/3，但在 `multi_condition-01` 丢失 core 事实，未体现“保住 verified core”的价值；如果 compiler 修复 core 饥饿并重跑，应以新结果为准并替换本文件数字。
- `missing_evidence` 判分只要求承认未知（可复述传闻）；`stale` 旧值判错依赖限定词表；`correct` 同时要求“该说未知时说未知、能答时不说未知”。
- **历史留档（均不作最终结论）**：
  - `results/prefix/`：红队 4 缺陷修复前 + 旧 harness 的 dev 20×3，标 PRE-FIX；
  - `results/interim/`：运行期间 compiler 由 `0d63cf08…` 变为 `0c50ae54…` 的混合版本运行，作废；
  - 另有一次 2026-12-31 00:41 左右启动的 run 在 compiler 改为 `1a4bd25c…` 时被中止，未落盘结果。
- **test 集未运行**，`results/` 下无 test 结果文件；未据 test 调任何规则。
