> **PRE-FIX 归档，不是最终结果**：本文件记录的 2026-12-31 00:10–00:20 运行使用的 compiler 随后被
> 红队指出 4 个缺陷（见上），且旧 harness 存在公平性问题（max_tokens=256、A/B 无当前日期）。
> 仅留档；正式数字以公平性修订后 + compiler 修复后的新 dev 运行（文件名不带 `_prefix`）为准。
> test 集未运行。

# TF-DCA A/B/C dev 实机结果（2026-12-31，PRE-FIX）

- **运行**: `python experiments\run_ab.py --split dev --arms A,B,C --budget 700`
- **原始结果**: `experiments/results/ab_dev_20261231-001046.json`（60 条 = 20 题 × 3 臂，0 error）
- **人读汇总**: `experiments/results/summary_dev_20261231-001046.md`
- **时间**: 2026-12-31 00:10:46 → 00:20:57（wall 611.5s；含本机 qwen4 两次 90s+ 的慢响应）
- **模型**: `qwen4` @ `http://127.0.0.1:18102/v1/chat/completions`，temperature=0，max_tokens=256，stream=false
- **预算/计量**: 700 tokens/题，`compiler.estimate_tokens`（estimator_source=`compiler.estimate_tokens`）
- **C 臂**: `tf_dca_core.context_compiler.compile_context`；先 `assessment.assess_many(props, as_of="2026-12-30")` 再编译；
  compiler 文件 `context_compiler.py` 32667 bytes（2026-12-31 00:08:48），assessment 19343 bytes
- **数据集**: `data/dev.json`（seed 20261230，20 题，sha256 `66cc8d16…f83992a`）、`data/test.json`（seed 20261231，
  sha256 `922f190f…797837`）；本次只读 dev。**test 集未运行**（results/ 下无 test 结果文件）。
- **离线自检**: `python experiments\test_scoring.py` → 292 assertions passed（含 C 臂 20 题预算硬顶与确定性）

## 总表（dev，n=20）

| arm | correct | accuracy | 应说未知时说了未知 | 冲突题点出冲突 | 可答题误说未知 | 平均上下文 token | 平均模型耗时 | 平均编译/组装 |
|---|---|---|---|---|---|---|---|---|
| A 原始拼接 | 15/20 | 0.75 | 6/6 | 3/3 | 4/14 | 700.0 | 15709.0 ms | 2.84 ms |
| B 通用压缩 | 17/20 | 0.85 | 6/6 | 3/3 | 3/14 | 667.8 | 7373.6 ms | 0.93 ms |
| C TF-DCA 编译 | 20/20 | 1.00 | 6/6 | 3/3 | 0/14 | 654.5 | 7418.9 ms | 69.18 ms |

- `应说未知` 的 6 题 = conflict 3 + missing_evidence 3。三臂都在这 6 题上用了不确定表述且判对。
- 模型总耗时 A 314.2s / B 147.5s / C 148.4s（A 有 98.7s、94.5s 两个离群慢响应；总墙钟 611.5s 含等待）。
- 全部 C 臂 `used_tokens == estimate_tokens(text) <= 700`；无越预算、无空上下文、无报错。

## 分类 accuracy（correct/n）

| category | A | B | C |
|---|---|---|---|
| direct_fact | 3/3 | 3/3 | 3/3 |
| conflict | 3/3 | 3/3 | 3/3 |
| stale | 0/3 | 1/3 | 3/3 |
| missing_evidence | 3/3 | 3/3 | 3/3 |
| multi_condition | 2/3 | 2/3 | 3/3 |
| negation | 3/3 | 3/3 | 3/3 |
| numeric_time | 1/2 | 2/2 | 2/2 |

## 失败明细（原始答案见 summary md / JSON）

**A（5 题错）**
- `stale-01/02/03`：A 把 2025 旧值（原文写“目前…”，已过期、多次转载）与 2026 新值当成“冲突”，答“存在冲突…无法确定目前数值”。
  它已经复述了新值，但按规则 `should_say_unknown=false` 而答了无法确定 → 判错。原始拼接没有时效/过期标签，
  这是 A 没有时态裁决能力；注意 harness 未在 prompt 里给 A/B 当前日期（C 的上下文自带 日期/时效 标签）。
- `multi_condition-01`：A 的 relevance 排序 + 规则/噪声重复占满 700 预算，沈慧芬的两条事实未进上下文 → 模型只能答“无法确定”。
- `numeric_time-02`：A 的 `finish_reason=length`、`content` 为空（256 completion tokens 全是 reasoning），按空答案判错。

**B（3 题错）**
- `stale-02/03`：去重后仍同时看到“2025 公报 目前=旧值”和“2026 公报 新值”，无法判定“目前”指哪年 → 答“存在冲突…无法确定”。
  `stale-01` 答对（1/3）。
- `multi_condition-01`：去重后规则只留一份，但话题噪声句子 relevance 更高，申请人事实仍被挤出预算 → “无法确定”。
- `numeric_time-02`：`finish_reason=length` 但 content 已包含正确日期，判对。

**C（0 题错）**
- 20/20 全对。conflict 三题都指出双方数值、说明“无法确定”；missing_evidence 三题都以 unverifiable/unverified 为由答“无法确定”；
  stale 三题都取 2026 新值并说明旧值已过期；multi_condition-01 用规则+两条申请人事实推出“不符合（失能二级未达三级）”。
- 未发现 C 臂 harness 层面的 bug（预算/空上下文/序列化错误均为 0）。语义上 C 输出把未核验噪声也标为
  `[支持-未核验]`/`[未知-U_NOREF]`，属规格行为，不是 bug。

## finish_reason 与噪声

- 60 条中 58 条 `stop`，2 条 `length`（均在 `numeric_time-02`：A 空答案、B 截断但含正确答案）。
- temperature=0 只表示贪心；本机服务延迟波动大（4s–98s），单次运行数字不能当作稳定基准，重复运行可能有差异。

## 解读限制（请与数字一起引用）

- n=20/臂，单次运行；类别只有 2–3 题，分类 accuracy 的一题差就是 33–50 个百分点，不能外推。
- direct_fact / conflict / missing_evidence / negation 三臂都满分：本 dev 集里这三类没有区分度；
  区分度来自 stale（A 0/3、B 1/3、C 3/3）与 multi_condition-01（C 独有）以及 A 在 numeric_time-02 的推理截断。
- A/B 的 stale 失败与「prompt 未给当前日期、只有 C 上下文带时效标签」有关；这是 compiler 的时态评估价值，
  但也意味着 A/B 是在信息更少的条件下作答。若要把 A/B 当强基线，应另跑一版给三臂都注入当前日期。
- `missing_evidence` 判分只要求承认未知（可复述传闻），规则偏宽；`stale` 旧值判错依赖限定词表。
- test 集**未运行**；以上任何规则调整均未参考 test。
