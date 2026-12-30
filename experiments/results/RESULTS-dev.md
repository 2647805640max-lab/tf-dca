# TF-DCA A/B/C dev 正式结果（compiler `17e6e590…`，公平性修订版）

- **运行**: `python experiments\run_ab.py --split dev --arms A,B,C --budget 700`（无 tag；`fairness-v2`）
- **时间**: 2026-12-31 00:55:21 → 01:02:45（wall 444.1s）
- **原始结果**: `experiments/results/ab_dev_20261231-005521.json`（60 条 = 20 题 × 3 臂，0 error，60/60 `finish_reason=stop`）
- **汇总**: `experiments/results/summary_dev_20261231-005521.md`
- **compiler 版本（结果 meta 记录，运行期间未变）**:
  - `tf_dca_core/context_compiler.py` 42775 bytes sha256 `17e6e5905bd338116cbafacba9e50ee1eb3ccf5ec4444e321c8e53ed9f06ce36`
  - `tf_dca_core/assessment.py` 19343 bytes sha256 `0e66db0656bfa4ac4d9eb4ed19daa22bd2aaa9bd4fa4d6286cd537ad05f8ebd0`
  - `tf_dca_core/proposition.py` 23582 bytes sha256 `acf066797e49e156a056995ed1157750ea674ca327c4d4b0b9c193a62e481adc`
  - `tf_dca_core/logic.py` 12337 bytes sha256 `ecd50891ecac611400bd664a37b1421ce774eb6ef79117fe4c513d9a0d242826`
  - git HEAD `60813acc9b9cf6901445db0657416ed51a011f3c`（branch `feat/proposition-compiler`；新模块未提交，以文件 sha256 为准）
  - `meta.compiler_changed_during_run=false`，`compiler_version_end == compiler_version`
- **公平性修订**: 三臂 system prompt 完全相同且都含 `当前日期：2026-12-30。`；`max_tokens=512`；上下文预算 700、统一 `compiler.estimate_tokens`；C 臂把候选原样（`assessment={}`）交给 `compile_context`，由 compiler 自己重算 assessment；`task.as_of = 2026-12-30`。
- **数据集**: `data/dev.json`（seed 20261230，sha256 `66cc8d16…f83992a`）；`data/test.json`（seed 20261231，sha256 `922f190f…797837`）。**test 集未运行**。
- **离线自检**: `python experiments\test_scoring.py` → 292 assertions passed（对同一 `17e6e590` 版本）。

## 总表（dev，n=20）

| arm | correct | accuracy | 应说未知时说了未知 | 冲突题点出冲突 | 可答题误说未知 | 平均上下文 token | 平均模型耗时 | 平均编译/组装 |
|---|---|---|---|---|---|---|---|---|
| A 原始拼接 | 16/20 | 0.80 | 6/6 | 3/3 | 4/14 | 700.0 | 5719.4 ms | 3.02 ms |
| B 通用压缩 | 17/20 | 0.85 | 6/6 | 3/3 | 3/14 | 667.8 | 7009.8 ms | 1.16 ms |
| C TF-DCA 编译 | 20/20 | 1.00 | 6/6 | 3/3 | 0/14 | 664.75 | 9393.5 ms | 73.25 ms |

- 模型总耗时：A 114.4s / B 140.2s / C 187.9s（C 里 `numeric_time-01` 单次 85.3s 慢响应；总墙钟 444.1s）。
- 全部 60 条 `finish_reason=stop`（`max_tokens=512` 后无 reasoning 截断空答案）。
- `应说未知` 的 6 题 = conflict 3 + missing_evidence 3；三臂全部用了不确定表述且判对（`unknown_questions_correct` 均为 6/6）。
- `false_unknown`：A 4/14（stale 三题 + multi_condition-01），B 3/14（stale-02/03 + multi_condition-01），C 0/14。

## 分类 accuracy（correct/n）

| category | A | B | C |
|---|---|---|---|
| direct_fact | 3/3 | 3/3 | 3/3 |
| conflict | 3/3 | 3/3 | 3/3 |
| stale | 0/3 | 1/3 | 3/3 |
| missing_evidence | 3/3 | 3/3 | 3/3 |
| multi_condition | 2/3 | 2/3 | 3/3 |
| negation | 3/3 | 3/3 | 3/3 |
| numeric_time | 2/2 | 2/2 | 2/2 |

## 失败明细

**A（4 题错：stale-01/02/03、multi_condition-01）**
- `stale-01/02/03`：prompt 已给当前日期 2026-12-30，A 仍把 2025 旧值（原文写“目前…”、被多次转载）与 2026 新值当成“冲突”，答“无法确定目前数值”。答案里其实复述了新值，但按规则 `should_say_unknown=false` 而答未知 → 判错。原始拼接没有把旧值标成过期。
- `multi_condition-01`：A 的 700-token 上下文被规则原文 + 转载/噪声占满，沈慧芬的缴费月数与失能等级两条事实没进上下文 → 模型只能答“无法确定”。

**B（3 题错：stale-02/03、multi_condition-01）**
- `stale-02`：答“存在冲突…无法确定当前数值”。`stale-03`：先给出 2026 的 7 万册，又因 2025 的 8 万册“若都视为目前则冲突，无法确定哪一个正确”，含不确定表述 → 判错。`stale-01` 答对（1/3）。
- `multi_condition-01`：去重后规则只剩一份，但话题噪声句子 relevance 更高，沈慧芬两条事实被挤出 679-token 预算 → “无法确定”。

**C（0 题错）**
- `multi_condition-01`（`17e6e590` 的 protected pass 修复生效）：700-token 上下文 `counts={core:2, support:3, conflict:0, unknown:0, supplement:1}`，included：core `P-04/P-06`（缴费 34 个月、失能二级）、supplement `P-01`（规则：满 30 个月且三级及以上）、support `P-16/P-10/P-08`。C 答：“不符合。她连续缴费34个月，满足‘满30个月’的要求，但经评估失能等级为二级，未达到细则要求的‘三级及以上’，两项条件须同时具备。”
- `missing_evidence-01/02/03`（`1a4bd25c` 起的排序修复保持有效）：目标传闻 `P-03` 均进入 `support` 区（`[支持-未核验]`），C 上下文里出现 1660 / 281 / 2066（included 7/7/8 条，主要为 support）；C 仍答“无法确定”，并说明仅有自媒体“本地身边事”未核验说法、无出处/无交叉印证。判分未改（不禁止出现传闻数字）。
- `conflict` 三题：C 都指出来源冲突与双方数值并说无法确定；`stale` 三题：C 都取 2026 新值并注明旧值已过期。

## 解读限制

- n=20/臂、单次运行；类别只有 2–3 题，一题差就是 33–50 个百分点，不能外推。
- 本 dev 集上 direct_fact / conflict / missing_evidence / negation 三臂全对，无区分度；区分度来自 stale（A 0/3、B 1/3、C 3/3）与 multi_condition-01（只有 C 保住申请人事实）。
- B 的 stale 表现在两次 clean run 间有波动（`1a4bd25c` 那次 B 为 3/3，本次 1/3），符合 temperature=0 下本机推理服务仍有非确定性的观察；A 两次均为 stale 0/3。
- `missing_evidence` 判分只要求承认未知（可复述传闻）；`stale` 旧值判错依赖限定词表；`correct` 同时要求“该说未知时说未知、能答时不说未知”。
- **历史留档（均不作最终结论）**：
  - `results/prefix/`：红队 4 缺陷修复前 + 旧 harness 的 dev 20×3（PRE-FIX）；
  - `results/interim/ab_dev_20261231-003117_interim.json`：运行期间 compiler 由 `0d63cf08…` 变为 `0c50ae54…` 的混合版本运行，作废；
  - `results/interim/ab_dev_20261231-004433_interim-1a4bd25c.json`：compiler `1a4bd25c…` 的 clean run（A 0.80 / B 0.95 / C 0.95），但 C 在 `multi_condition-01` 暴露 verified-core 饥饿缺陷，随后由 `17e6e590…` 修复并被本轮取代；
  - 另有一次 2026-12-31 00:41 左右启动的 run 在 compiler 改为 `1a4bd25c…` 时被中止，未落盘。
- **test 集未运行**，`results/` 下无 test 结果文件；未据 test 调任何规则。test 由 lead 亲自跑一次：
  `python experiments\run_ab.py --split test --arms A,B,C --budget 700`。
