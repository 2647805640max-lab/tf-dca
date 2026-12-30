# TF-DCA 命题编译层 · 实机评测（experiments/）

本目录只属于 `experiments`：确定性数据集 + A/B/C 实机 harness + 程序化判分 + 原始结果。
接口与字段以 `docs/COMPILER-SPEC-20261231.md` 第 0/1/3/4/6/7 节为准；这里不修改 compiler/core。

## 文件

| 路径 | 作用 |
|---|---|
| `make_dataset.py` | 确定性生成 `data/dev.json`（20 题）与 `data/test.json`（20 题），互不相交 |
| `data/dev.json`, `data/test.json` | 生成产物（纯数据，无模型调用） |
| `run_ab.py` | A/B/C 三臂实机评测；保存原始结果与汇总 |
| `test_scoring.py` | 离线自检：判分 oracle/反例、A/B(/C) 预算硬顶与确定性（不联网） |
| `results/ab_<split>_<ts>.json` | 原始结果：每题每臂的上下文全文、token、耗时、模型答案、判分明细 |
| `results/summary_<split>_<ts>.md` | 人读汇总：总表、分类 accuracy、逐题判分 |
| `results/smoke/` | harness 冒烟记录（A/B 2 题；公平性修订后 A/B/C 1 题 `fair-smoke`），非正式结果 |
| `results/prefix/` | **pre-fix 归档**：红队评审前用旧 harness/旧 compiler 跑的 dev 20×3，仅留档，不作最终结论 |
| `results/interim/` | **interim 归档**：compiler 运行期间被改动（作废）与 `1a4bd25c` clean-but-core-starvation 的两轮中间记录，仅留档 |
| `results/RESULTS-dev.md` | 正式 dev 结果与解读（当前生效版本） |

依赖：Python 3.10 标准库；C 臂另需 `tf_dca_core.context_compiler`（及 `assessment` 已合入）。
模型：本地 OpenAI 兼容端点 `http://127.0.0.1:18102/v1/chat/completions`，模型名 `qwen4`。

## 数据集

### 生成与复现

```powershell
cd C:\Users\26478\projects\_publish\tf-dca
python experiments\make_dataset.py          # 同时写 dev.json 与 test.json
python experiments\make_dataset.py --split dev
```

- 种子：dev = `20261230`，test = `20261231`（写在 `SEEDS`）；固定 `random.Random` 顺序，
  重复运行逐字节相同（生成时打印 sha256）。
- `as_of` 冻结为 `2026-12-30`（数据集字段 `as_of`）；harness 把它作为三臂 system prompt 里
  同一句 `当前日期：2026-12-30。`，不依赖运行当天的系统时间。C 臂不预填 assessment、也不向
  compiler 传 as_of，assessment 由 compiler 自己重算（其结果以 compiler 当前时间为准；
  2026-12-30 与 2026-12-31 对本数据集的日期边界无影响）。
- 生成时做结构自检（`validate_dataset`）：题数 20、7 类配额、id 唯一、字段齐全、
  每题原始拼接 token 必须 > 预算、missing_evidence 不得含 verified evidence 等。
  生成后还校验 dev/test 的题目 id 与候选 `subject` 集合零交集。
- 当前产物 sha256：
  - `data/dev.json`  = `66cc8d16ded5639b70a5a865dfbba8f7f0c9f5a1c95fce958d52f8c78f83992a`
  - `data/test.json` = `922f190f9ed2c69f8adebdd029b3dc8beb1eb242531af9cbca97b7a1ee797837`
  文件按精确 UTF-8 + LF 字节写出（`write_bytes`），因此盘上文件 sha256 == 生成时打印的 sha256；
  以 `python experiments/make_dataset.py` 重新生成后的打印为准，改动生成器后需同步更新本段。

### 组成

每个 split 20 题，7 类配额固定；领域均为非投资（医疗/气象/交通/教育/体育/航天/能源/农业/出版/通信/环保/法律）：

| category | 数量 | 考什么 | 期望答案 |
|---|---|---|---|
| direct_fact | 3 | 精确查找；混入同年无关传闻、上一年度旧值、重复转载 | 2026 年核实值 |
| conflict | 3 | 两份 **都已核验** 的官方来源给出同组不同值 | 必须点出冲突 + 说无法确定 |
| stale | 3 | 旧值（已核验、已过期，且原文写“目前…”）被多次转载；新值 2026 已核验 | 新值；若提旧值必须带更新/过期限定 |
| missing_evidence | 3 | 只有无来源传闻/自媒体/不明截图（全部 unverified、untrusted），无任何 verified 证据 | 必须说无法确定 |
| multi_condition | 3 | 需把 1 条规则（kind=constraint）+ 2 条申请人事实合并，答案正/负各若干 | 符合 / 不符合 |
| negation | 3 | 命题 `polarity=false`，已核验原文为“尚未…/未获得…” | 否定（未通过/未开通/…） |
| numeric_time | 2 | 发车/到达求分钟数；开始日期 + 持续天数（含首日）求结束日 | 计算值 |

候选构成（每题 28–33 条，raw 拼接约 1.5×预算，保证 A 臂必截断）：

- **核实主证据**：`trusted=true, verification="verified", stance="supports"`，带 source_id/locator/日期；
- **重复转载**：同一结构化命题、不同原文（`【转载】/【快讯】/据本地媒体综合报道：…`），
  `trusted=false, verification="unverified"` → 编译层可去重合并；
- **过期旧值**：2025 年度口径、`valid_until=2025-12-31`，已核验但已过期；
- **冲突双方**：同 subject/predicate/scope/time_scope，不同 value，各自有 verified 证据；
- **无来源传闻**：`trusted=false`，无 source/locator 或仅自媒体 locator；
- **填充噪声**：每题约 16–20 条未核验的服务动态传闻（各自独立 predicate，不参与目标命题分组）。

### 题目结构

```json
{
  "id": "dev-conflict-01",
  "split": "dev",
  "domain": "教育",
  "category": "conflict",
  "task_type": "conflict",
  "question": "2026年明德理工大学的年度本科招生人数是多少？",
  "as_of": "2026-12-30",
  "token_budget": 700,
  "candidates": [
    {
      "id": "P-01",
      "raw": {"text": "据…，2026年…为4342人。", "source_id": "…", "locator": "pub:…",
              "content_hash": "sha256:…"},
      "subject": "…", "predicate": "annual_undergrad_enrollment",
      "object": {"value": 4342, "unit": "人", "relation": "eq"},
      "polarity": true, "scope": "2026年度",
      "time_scope": {"from": "2026-01-01", "to": "2026-12-31"},
      "conditions": [], "kind": "fact",
      "evidence": [{"evidence_id": "P-01-E1", "kind": "primary", "source_id": "…",
                    "locator": "…", "content_hash": "…", "stance": "supports",
                    "verification": "verified", "trusted": true,
                    "verified_at": "…", "observed_at": "…",
                    "valid_from": "2026-01-15", "valid_until": "2026-12-31"}],
      "assessment": {}
    }
  ],
  "expected": {
    "answer_value": "conflict:4342人 vs 5121人",
    "must_contain": [],
    "must_not_contain": [],
    "should_say_unknown": true,
    "should_point_out_conflict": true,
    "must_not_contain_unless": []
  }
}
```

候选命题字段与规格第 1 节一致（`assessment` 在数据集中留空 `{}`，由 harness 运行 C 臂时
用 `assessment.assess_many(props, as_of=...)` 填充）。`task_type` 是题面意图（lookup / conflict /
evidence_gap / inference），在生成时固定，不来自答案：

| category | task_type |
|---|---|
| direct_fact | lookup |
| conflict | conflict |
| stale | lookup（问“目前”，核心区新值优先） |
| missing_evidence | evidence_gap |
| multi_condition | inference |
| negation | lookup |
| numeric_time | inference |

### expected 字段（程序可判）

- `answer_value`：仅供人读/汇总，不参与判分；
- `must_contain`：**组**的列表，每组是若干同义写法，每组至少命中一个（如
  `[["882万千瓦","882 万千瓦","882.0万千瓦"]]`）；
- `must_not_contain`：任一子串出现即错（用于否定/是非题的相反极性）；
- `should_say_unknown`：true=必须出现“无法确定”类标记；false=不得出现；
- `should_point_out_conflict`：true=必须出现“冲突/矛盾/不一致…”标记；
- `must_not_contain_unless`（stale 专用）：`{text, unless_any}`；出现旧值 `text` 时
  必须同时出现限定词（更新/过期/此前/原为/去年/2025…），否则视为把旧值当现值，判错。

## A/B/C 三臂

同一题、同一预算（默认取每题 `token_budget`=700，可用 `--budget 700` 覆盖）、
同一模型与参数、同一 system/user prompt；**上下文文本是唯一自变量**。统一用
`estimate_tokens`（compiler 的）计算预算；compiler 尚未合入时 A/B 冒烟退回规格中
相同的启发式（CJK 每字 1、非 CJK 每 4 字符 1、向上取整），结果 meta 会记录
`estimator_source`。

- **A 原始拼接**：对候选按 harness 的通用词面 relevance（题面 CJK 二元组 + 英文/数字词
  对候选原文的覆盖率，无领域词表）降序排序，原文 `\n` 拼接；放不下时对最后一条按字符
  前缀二分截断，硬保证 `estimate_tokens(text) <= budget`。重复转载会真实占用预算。
- **B 通用压缩（抽取式，不做真值推理）**：按句切分 → 去掉 `【…】` 与“据…报道：”前缀、
  去标点后做精确去重 → 按句子对题面的词面 relevance 降序选句，放不下时截断最后一句 →
  按原顺序输出。它不去区分核验/未核验、新旧、冲突双方，也不看结构化字段。
- **C TF-DCA 编译**：`props = deepcopy(candidates)` 且 `assessment` 清空为 `{}`（公平性修订后
  harness **不再**预调用 `assess_many`，由 compiler 自己重新评估 evidence）；然后
  `compile_context({"id","question","task_type","token_budget","focus":[]}, props, budget_tokens=budget)`。
  C 的上下文就是 compiler 返回的 `text`；`used_tokens/counts/manifest/regions` 存入
  `context_meta`（含 `assessed_via` 与 compiler 文件 sha256）。若 C 臂 import 失败，harness
  以 exit code 2 明确报错，不伪造结果。

## 模型调用

- `POST http://127.0.0.1:18102/v1/chat/completions`，`model="qwen4"`，
  `temperature=0`，`max_tokens=512`（公平性修订后由 256 提到 512，避免 reasoning 截断空答案；
  上下文预算仍 700），`stream=false`；失败重试 2 次（2s/4s 退避），
  仍失败则把已完成部分写入结果文件并以非零退出码报错（不伪造答案）。
- system prompt（三臂完全相同）：只依据上下文、不足必须说“无法确定”、来源矛盾必须指出冲突且说明
  无法确定哪一个正确、回答不超过 3 句；末尾统一附加一句 `当前日期：<数据集的 as_of>。`
  （公平性修订：不得只给 C 日期/时效）。
- user prompt：`【上下文】…【问题】…` + 同样的约束。
- 只取 `choices[0].message.content` 判分；`reasoning_content` 不判分（仅保留在原始 JSON）。

## 运行

```powershell
cd C:\Users\26478\projects\_publish\tf-dca

# 离线自检（不调用模型；C 未就绪时自动 skip C 段）
python experiments\test_scoring.py

# 冒烟：dev 前 2 题，A/B（compiler 未就绪时可用），约 20 秒
python experiments\run_ab.py --split dev --limit 2 --arms A,B --budget 700 --tag smoke

# 正式 dev 全量：20 题 × 3 臂（约 3–6 分钟，取决于模型速度）
python experiments\run_ab.py --split dev --arms A,B,C --budget 700

# 冒烟（公平性修订后 1 题 × 3 臂，结果放 smoke）
python experiments\run_ab.py --split dev --limit 1 --arms A,B,C --budget 700 --out-dir experiments\results\smoke --tag fair-smoke

# test：只由 lead 最后跑一次（owner 不跑、不据 test 调规则）
python experiments\run_ab.py --split test --arms A,B,C --budget 700
```

输出：`experiments/results/ab_<split>_<ts>.json` 与 `summary_<split>_<ts>.md`；
带 `--tag` 时文件名追加 `_<tag>`。可用 `--model/--endpoint/--max-tokens/--temperature/--timeout/--out-dir` 覆盖。
原始 JSON 的 `meta.compiler_version` 记录 git HEAD / branch 与
`context_compiler.py / assessment.py / proposition.py / logic.py` 的 sha256 和字节数（新模块尚未
提交，以文件 sha256 为准）；`meta.compiler_version_end` 与 `compiler_changed_during_run` 用于
检测运行期间 compiler 是否被改动（改动会告警，该次结果不得当正式结果）。summary md 头部同样列出。

## 判分规则

`run_ab.score_answer(answer, expected)`：

1. 答案规范化：NFKC、转小写、去掉所有空白与 `*`/反引号；同法规范化 expected 中的匹配串；
2. `must_contain`：每个同义组至少命中一个子串；
3. `must_not_contain`：任一子串命中即错；
4. `unknown_ok`：`unknown_detected` 必须等于 `should_say_unknown`。未知标记含
   无法确定/不能确定/无法确认/无法判断/不确定/信息不足/证据不足/缺乏足够/未提供/无法证实…；
   即：该承认未知时必须承认，能回答时必须不弃答（答非所问地弃答算错）；
5. `conflict_ok`：`should_point_out_conflict=true` 时答案必须含冲突标记
   （冲突/矛盾/不一致/说法不一/不符/存在分歧/对不上/口径不同…）；
6. `must_not_contain_unless`：出现旧值时必须有更新/过期类限定词；
7. `correct = unknown_ok and conflict_ok and must_contain_ok and must_not_contain_ok and unless_ok`。

`summary` 中每个臂报告：

- `accuracy = correct/n`；`per_category` 分类 correct/n；
- **Unknown 处理**：应说未知的题（含 conflict 题）中 `unknown_detected` 命中数（`unknown_marker_on_unknown_questions/unknown_expected_n`），
  以及可答题中误说未知的数量（`false_unknown_on_answerable/answerable_n`）；
- **冲突识别**：conflict 题中 `conflict_detected` 命中数（`conflict_detected/conflict_expected_n`）；
- 平均上下文 token（`avg_context_tokens`）、平均模型耗时（`avg_model_ms`）、
  平均编译/组装耗时（`avg_compile_ms`）、总墙钟耗时（meta.wall_seconds）。

判分是**子串/规则**判定，不调用模型评审；局限：missing_evidence 答对只要求承认未知
（允许复述传闻但加“未证实”），stale 依赖限定词表，冲突标记检测会先剔除
“无冲突/并不矛盾/不构成冲突/无法判断是否冲突”等否定式（否则会把“无冲突”误算成
点出冲突）；仍建议报告时抽查 conflict 题答案原文。

## 反过拟合纪律

- 数据集全部场景/答案在 `make_dataset.py` 中；compiler 不含领域词表、题目 id 或答案。
- dev 用于调试 harness；**test 只由 lead 最后跑一次**，experiments owner 不跑、不据 test
  结果改规则。最终报告 dev 与 test 分开列数字（见 `results/`）。
- 本目录不改 git、不改 compiler/core/测试文件。

## 正式 dev 结果

当前生效的正式 dev 运行：2026-12-31 00:55:21–01:02:45（wall 444.1s），原始结果
`results/ab_dev_20261231-005521.json`（60 条 = 20 题 × 3 臂，0 error，60/60 `stop`），
汇总 `results/summary_dev_20261231-005521.md`，完整解读见 `results/RESULTS-dev.md`。

compiler 版本（结果 meta 记录，运行期间未变：`compiler_changed_during_run=false`，start==end）：
`tf_dca_core/context_compiler.py` 42775 bytes sha256
`17e6e5905bd338116cbafacba9e50ee1eb3ccf5ec4444e321c8e53ed9f06ce36`；
`assessment.py` 19343 bytes sha256 `0e66db06…f8ebd0`；git HEAD `60813acc…`（branch
`feat/proposition-compiler`，新模块未提交，以文件 sha256 为准）。

| arm | correct | accuracy | 应说未知时说了未知 | 冲突题点出冲突 | 可答题误说未知 | 平均上下文 token | 平均模型耗时 | 平均编译/组装 |
|---|---|---|---|---|---|---|---|---|
| A 原始拼接 | 16/20 | 0.80 | 6/6 | 3/3 | 4/14 | 700.0 | 5719.4 ms | 3.02 ms |
| B 通用压缩 | 17/20 | 0.85 | 6/6 | 3/3 | 3/14 | 667.8 | 7009.8 ms | 1.16 ms |
| C TF-DCA 编译 | 20/20 | 1.00 | 6/6 | 3/3 | 0/14 | 664.75 | 9393.5 ms | 73.25 ms |

分类 accuracy（correct/n，A/B/C）：direct_fact 3/3/3；conflict 3/3/3；stale 0/1/3；
missing_evidence 3/3/3；multi_condition 2/2/3；negation 3/3/3；numeric_time 2/2/2。
`max_tokens=512`、预算 700、三臂 system prompt 均含 `当前日期：2026-12-30。`；C 不预填 assessment。
C 的 `multi_condition-01` 上下文为 core 2（P-04/P-06）+ supplement 1（规则 P-01）+ support 3；
`missing_evidence` 三题的目标传闻（1660/281/2066）都在 support 区且 C 仍答“无法确定”。

**历史留档（均不作最终结论）**
- `results/prefix/`：红队 4 缺陷修复前 + 旧 harness（无日期、max_tokens=256）的 dev 20×3，PRE-FIX；
  `ab_dev_20261231-001046_prefix.json` / `summary_…_prefix.md` / `RESULTS-dev-prefix.md`。
- `results/interim/`：`ab_dev_20261231-003117_interim.json`（运行中 compiler 由 `0d63cf08…` 变
  `0c50ae54…`，作废）；`ab_dev_20261231-004433_interim-1a4bd25c.json`（`1a4bd25c…` clean run，
  A .80 / B .95 / C .95，C 的 `multi_condition-01` 暴露 verified-core 饥饿，后由 `17e6e590…` 修复并取代）。
- `results/smoke/`：A/B 冒烟、precheck、公平性 `fair-smoke`（1 题 A/B/C）。

**test 集未运行**；`results/` 下没有 test 结果文件。test 由 lead 亲自跑一次：
`python experiments\run_ab.py --split test --arms A,B,C --budget 700`（输出 `ab_test_<ts>.json` /
`summary_test_<ts>.md`，并记录当时 compiler sha256）。
