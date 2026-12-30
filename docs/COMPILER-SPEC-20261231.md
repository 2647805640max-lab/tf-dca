# TF-DCA 命题编译层 v0.1 规格（2026-12-31）

范围：只做 phase 1（命题 → 逻辑/评估 → 五区编译）+ 单测 + 实机评测。**不做** NL 解析器、**不碰**检索系统、**不假设**接入任何平台。所有新模块进 `tf_dca_core/`，只用标准库。

## 0. 文件所有权（并行写作，别越界）

| 文件 | 所有者 | 说明 |
|---|---|---|
| `tf_dca_core/proposition.py`, `tf_dca_core/logic.py`, `tests/test_proposition_logic.py` | prop-logic | 命题模型 + 逻辑层 |
| `tf_dca_core/assessment.py`, `tests/test_assessment.py` | assessor | 证据/时间/九态投影 |
| `tf_dca_core/context_compiler.py`, `tests/test_context_compiler.py` | compiler | 五区编译 + 预算 |
| `experiments/**` | experiments | 数据集 + A/B/C 实机评测 |
| `tf_dca_core/__init__.py`, `README.md`, 本规格 | lead | 集成、文档 |

不要改 `contract.py` 既有九态枚举、不要改 `truth_check.py` / `truth_gate.py` 的既有行为；新模块只 import 标准库与本包已有模块。现有测试 `test_standalone.py` 必须保持 58/58。

## 1. 命题（proposition.py）

命题是**带原文与证据的结构化对象**（dict，JSON 可序列化），不是段落。

```json
{
  "id": "P-001",
  "raw": {"text": "该公司 2026 年营收增长约 20%", "source_id": "S1", "locator": "doc:3", "content_hash": "sha256:..."},
  "subject": "公司A", "predicate": "revenue_growth",
  "object": {"value": 0.20, "unit": "ratio", "relation": "approx", "tolerance": 0.005},
  "polarity": true,
  "scope": "合并口径",
  "time_scope": {"from": "2026-01-01", "to": "2026-12-31"},
  "conditions": ["经审计"],
  "evidence": [],
  "assessment": {},
  "kind": "fact"
}
```

- `subject/predicate/scope` 必填、字符串，做大小写/空白规范化（lower+strip 仅用于 key；保留原值）。
- `object` 可为标量（str/number/bool）或 dict。dict 时可带 `value/unit/relation/tolerance/high`；`relation ∈ eq|approx|gt|ge|lt|le|between|neq`；数值用区间表示：eq=[v,v]、approx=[v-tol,v+tol]（tol 默认 0，绝对值，与 value 同单位）、gt=(v,∞)、ge=[v,∞)、lt=(-∞,v)、le=(-∞,v]、between=[low,high]、neq 表示"不等于 v"（**判定为无法用区间比较 → compatible/unknown，不可判 contradicts**）。
- `polarity` bool（默认 True）。
- `time_scope`：dict `{from,to}`（ISO 日期，可缺一端）或 `"2026"`/`"2026-12"` 字符串或 None；规范化成 `{from,to}` 闭区间。`valid_from/valid_until` 也可放在命题顶层（评估层用）。
- `conditions`：字符串列表，规范化排序去空；`scope` 空则 `"*"`。
- **无 `raw.text` 不得 `validate` 通过**（必须能追溯到原文）；`raw.content_hash` 可空但保留字段。
- `kind ∈ fact|background|constraint`，默认 fact。

必需函数（名称固定，供其它模块 import）：

```python
PROPOSITION_FIELDS = (...)
def normalize_proposition(raw: dict) -> dict      # 补默认、不改入参；非 dict 返回 None
def validate_proposition(p: dict) -> list[str]    # 错误列表，空=合规
def canonical_group(prop: dict) -> str            # sha1/sha256 of (subject,predicate,scope,time_scope,conditions,unit) 规范化 JSON；**不含 value/polarity**
def canonical_value(prop: dict) -> str            # 规范化 (polarity, object, relation, tolerance, unit)
def same_group(a, b) -> bool
def object_interval(prop: dict) -> tuple|None     # (lo, hi) 或 None（非数值/neq/between 不完整）
def compare_values(a, b) -> str                   # "equal"|"compatible"|"disjoint"|"unknown"
def compare_props(a, b) -> str                    # "equivalent"|"contradicts"|"implies"|"implied_by"|"compatible"|"unrelated"
```

`compare_props` 语义：
- 不同组 → `unrelated`（**不是 unknown**；不同主体/谓词/范围/时间/条件不可比）。
- 同组：
  - 极性相同且值相等 → `equivalent`；
  - 极性相反 → `contradicts`（同组同值或值不同都算；同组内 P 与 ¬P 互斥）；
  - 极性相同、数值区间：disjoint → `contradicts`；a⊂b 且严格更窄 → `implies`；b⊂a 且更窄 → `implied_by`；有交集但不包含/不相等 → `compatible`；
  - 非数值同极性：值串不同 → `contradicts`；无法判断 → `compatible`（`neq` 用）。
- `implies` 只表达"更具体断言更强"，例如本值在更窄范围/更多条件；不要推断因果或跨组蕴含。
- 时间/范围不同的两个命题不是矛盾（可各自成立）。

## 2. 逻辑层（logic.py，维特根斯坦式真值函数）

三值逻辑：`"T" / "F" / "U"`（U=未决）。**X/冲突不进入真值函数**，在 atom_value 映射为 U。

```python
def atom_value(assessment: dict) -> str
    # assessment["verification_status"]=="verified" 且 evidence_status=="supported" -> T
    # verification_status=="verified" 且 evidence_status=="opposed" -> F
    # 其它（含 conflicted/unknown/supported/opposed 未核验/过期）-> U
def evaluate_formula(expr, atoms: dict) -> str     # expr 为 AST 或字符串；atoms: id -> "T"|"F"|"U"
def parse_formula(text: str) -> dict               # "P1 AND NOT P2" → AST；支持 AND OR NOT IMPLIES IFF 括号；标识符 [A-Za-z0-9_.-]+；坏输入抛 ValueError
def truth_table(text_or_ast, atom_ids: list[str]) -> list[dict]   # 每个赋值一行 {values:{id:T/F}, result:T/F}
```

Kleene 三值：NOT U=U；AND：遇 F 即 F，全 T 才 T，否则 U；OR：遇 T 即 T，全 F 才 F，否则 U；IMPLIES = OR(NOT a, b)；IFF：两边同值才 T，一 T 一 F 为 F，否则 U。

`evaluate_formula` 接受字符串或 AST；AST 形如 `{"and":[ast,...]}`、`{"or":[...]}`、`{"not":ast}`、`{"implies":[a,b]}`、`{"iff":[a,b]}`、字符串 id。缺原子值按 U。未知操作符抛 ValueError。`truth_table` 支持任意原子数量（2^n；>10 个原子抛 ValueError 防爆）。

## 3. 评估层（assessment.py）

```python
EVIDENCE_STATUSES = ("verified","supported","opposed","conflicted","insufficient","unknown","unverifiable")
def assess(prop: dict, *, as_of: str|None=None, require_trusted: bool=True) -> dict
    # 返回 copy：prop["assessment"] = {"logical_relation":"unknown","evidence_status":...,"verification_status":...,"temporal_status":...,"truth_status":<旧九态>,"why":[...]}; 顶层也写 truth_status，便于旧代码读
def assess_many(props, *, as_of=None) -> list[dict]   # 逐条 assess + 同组 pair 写 logical_relation（contradicts/implies/equivalent/compatible/unrelated；多条冲突都标 contradicts）
def evidence_status(evidence: list, *, as_of=None, require_trusted=True) -> str
def temporal_status(prop: dict, *, as_of=None) -> str  # current|expired|future|unknown
def derive_legacy(assessment: dict, prop: dict) -> str
```

证据项（evidence list item）字段：
`{"evidence_id","kind":"primary|regulation|observation|report|claim","source_id","locator","content_hash","stance":"supports|opposes","verification":"verified|unverified|failed|timeout","trusted":true|false,"verified_at","observed_at","valid_from","valid_until"}`。
- 只有 `trusted is True` 且 `verification=="verified"` 才算**已核验证据**；`trusted` 缺省按 False（普通候选不可自授信）。`require_trusted=False` 只测试用。
- 证据状态：
  - 无 evidence 或所有 evidence 都无 source/locator → `unverifiable`（有 `no_source` 标记时）或 `unknown`（empty）；实现可：空列表→unknown；有 evidence 但全部无 source_id 且无 locator→unverifiable（若 `trusted` 缺失也归 unverifiable，不作为支持）。
  - 有已核验 supp & 已核验 opp → `conflicted`；有任意 supp 和任意 opp（含未核验）→ `conflicted`。
  - 仅已核验 supp → `verified`；仅未核验 supp → `supported`；仅 opp（无论核验）→ `opposed`；只剩无效/失败证据 → `unverifiable`。
- 时间：综合命题 `time_scope.to`、`valid_until`、`valid_from` 与 as_of（默认当前时间）：as_of < from → future；as_of > until → expired；有合法日期且未过期 → current；无日期 → unknown。
- 旧九态投影（`truth_status`，不要新增枚举）：
  1. 任一 evidence `verification` in ("timeout",) → `U_TIMEOUT`；`("unparsed",)` → `U_UNPARSED`
  2. evidence_status == "conflicted" → `X`
  3. evidence_status == "unknown" 或 "unverifiable" → `U_NOREF`
  4. evidence_status == "verified" 且 temporal=="expired" → `S`
  5. evidence_status == "verified" → `T`
  6. evidence_status == "opposed" 且 verification_status=="verified" → `F`
  7. 其它（supported/opposed 未核验）→ `U_UNCOVERED`（**未核验支持不冒充 T**）
- `verification_status`：所有证据里只要是 trusted+verified → `verified`；否则若有 failed → `failed`；有 timeout → `timeout`；有 unparsed → `unparsed`；否则 `unverified`。
- `logical_relation` 默认 `"unknown"`（单条无对照）；`assess_many` 在同组内两两 compare_props 回填：有 contradicts → 双方 `"contradicts"`；等价/蕴含/兼容/无关按 compare_props 映射 `equivalent/implies/implied_by/compatible/unrelated`。跨组写 unrelated。
- 不修改入参（deepcopy）。

## 4. 上下文编译（context_compiler.py）

```python
REGIONS = ("core","support","conflict","unknown","supplement")
REGION_HEADERS = {"core":"[CORE FACT]","support":"[SUPPORTING EVIDENCE]","conflict":"[CONFLICT]","unknown":"[UNKNOWN / LIMITS]","supplement":"[TASK CONTEXT]"}
def estimate_tokens(text: str) -> int          # 确定性启发式：CJK 每字 1；非 CJK 每 4 字符 1；向上取整；空串 0
def compile_context(task: dict, propositions: list[dict], *, budget_tokens: int|None=None) -> dict
```

- `task`：`{"question": str, "task_type": "lookup|conflict|historical|inference|evidence_gap|general", "token_budget": int, "focus": [str]} `；task_type 缺省 general；budget 缺省 `token_budget` 或 1200。
- **compiler 不信任调用方传入的 `assessment` / `truth_status`**：必须按每条命题的 evidence 重新计算评估（调用 `assessment.assess`/`assess_many`）。**`as_of` 只取 `task.get("as_of")` 或 `task.get("now")`，缺省当前时间；绝不采用输入命题 `assessment.as_of` 或任何候选自带时间**（否则候选可伪造 as_of 把过期事实抬成 current）。伪造的 `truth_status="T"`、空 evidence 的 T 一律不得进 core。**去重合并 evidence 之后也必须对并集 evidence 重新评估**（支持+反对并存 → conflicted → conflict，不得按合并前某一条的 T 进 core）。
- **去重**：`canonical_group + canonical_value` 相同的命题视为重复，合并为一条：保留 evidence 更全/有 verified 的一条，evidence 并集去重（evidence_id/source_id+locator+stance），summary 文本取最长/最完整；所有重复 id 记入 manifest.deduped。
- **冲突组**：同组内 `compare_props == "contradicts"` 的命题为一个 conflict group；**要么全选、要么全不选**（预算不够整组丢弃）。冲突组一律进 `conflict` 区（即使其中有一条 verified）——核心区只放无冲突的 T。
- 区域归属（对合并后的条目，按 assessment）：
  - `conflict`：assessment.evidence_status == "conflicted" 或（在冲突组内）或 truth_status == "X"；
  - `core`：truth_status == "T"（且不在冲突组）；
  - `support`：truth_status in ("S",) 或 evidence_status in ("supported","opposed") 或（verified 但 expired → S 已在 support）；
    - 其中 evidence_status=="opposed" 未核验仍进 support 但 serializer 标"反对证据（未充分核验）"；不得进 core。
  - `unknown`：truth_status in ("U_NOREF","U_UNCOVERED","U_STALE","U_TIMEOUT","U_UNPARSED") 且不在冲突组；**不得删除未知**（除非预算不够，写入 dropped）；
  - `supplement`：`kind` in ("background","constraint") 的命题（无论 assessment；若也冲突则按 conflict 优先）；以及与问题相关但不属于以上的事实？——默认 kind=="fact" 不进 supplement。
  - 优先级：conflict 判断最先，其次 supplement（仅 background/constraint 且非冲突），其次 core/support/unknown。
- **相关性**：若命题有 `relevance` 0..1 用它；否则编译器计算：`focus` 词 + question 的 CJK 二元组/英文词，与命题 `raw.text/subject/predicate/object` 的重合度（0..1，确定性，不做领域词表）。`relevance < 0.05` 且非 supplement → 丢弃（reason=low_relevance）。
- **排序分数**（只做排序，不把状态换算成"可信概率"）：
  `score = relevance*0.45 + evidence_weight*0.25 + temporal_weight*0.15 + independence*0.15`
  - evidence_weight 为离散档位：verified 1.0 / supported 0.7 / opposed 0.6 / conflicted 0.5 / unknown 0.3 / unverifiable 0.2；
  - temporal_weight：current 1.0 / expired 0.5 / future 0.4 / unknown 0.6；
  - independence：1 - max(relevance_sim with already selected)（近似：同 canonical_group 的另一值降 0.5）；贪心选择时重算。
- **任务类型**：按 task_type 调整各区域的排序/入选项权重（不是固定百分比）：
  - lookup：core 优先，unknown/supplement 后置；
  - conflict：conflict 组优先保留，其次 core；
  - historical：core 与 expired(S/U_STALE) 条目优先；
  - inference：core + supplement(constraint) 优先；
  - evidence_gap：unknown 优先，冲突组其次；
  - general：均衡。
  实现方式自定（如 per-region priority bonus），但必须确定性、可测试；同分按 `id` 升序。
- **预算**：先算必选冲突组/条目，按区域优先级与分数贪心加入；每加入一条（或一组）重算渲染 Token；超过 budget 的条目/组整条丢弃（不可截断命题正文），记 `dropped[{id, reason:"budget"}]`。硬件保证：输出 `estimate_tokens(text) <= budget_tokens`（headers 也算）。预算不足时至少保留最高优先一条（若仍空则输出 headers + 未知说明）。
- **序列化**：固定顺序 core → support → conflict → unknown → supplement；每区先 header 再逐条 `- <命题文本>`；每条必须带：状态/证据标签、来源 locator（`source_id` 或 raw.source_id/locator）、日期（time_scope 或 as_of/verified_at）、限定条件（conditions/scope/数值精度）；**合并条目的展示正文与主来源必须取自"权威证据所属原文"（有 verified 支持的优先），不得把 [T] 挂到未核验转载的正文/来源上；所有来源 id 都要列出**；
  - core 标 `[T]`；support 标 `[支持-未核验]` 或 `[S-过期]` / `[反对-未核验]`；conflict 每条标 `[冲突]` 并显示双方；unknown 区 header 下加一句 `（以下为未知/证据不足，不得当作否定证据）`。
  - 不得把 U 写成 F；不得把未核验 support 写成 T；不得截断单条命题正文。
- 返回：
```python
{"task_id": task.get("id") or "", "task_type": ..., "budget_tokens": int, "used_tokens": estimate_tokens(text),
 "text": text, "regions": {"core":[id...],"support":[...],"conflict":[...],"unknown":[...],"supplement":[...]},
 "manifest": {"included": {id: region}, "dropped": [{"id":..., "reason":...}], "deduped": {orig_id: kept_id},
              "counts": {...}, "tokens_by_region": {...}},
 "counts": {"core":n,...}}
```
- 空输入：输出五区 headers + unknown 说明，used<=budget，manifest 空。

## 5. 测试要求（各 owner 自测，lead 总验）

- 用 `unittest` 或纯断言脚本，从仓根 `python tests/test_xxx.py` 可跑、exit 0，不联网、不写仓外文件。
- 必须覆盖：命题规范化/校验（缺 raw 拒绝）、同组判定、数值容差（**eq 为严格点值：20% vs 20.1% 若都是 eq → contradicts**；20% vs 30% → contradicts；约20%（±0.5%）vs 20.1% → 不判矛盾（implied_by/implies）；≥20% vs 15% → contradicts；approx 区间交叠 → compatible）、极性相反=contradicts、不同组=unrelated、AND/OR/NOT/IMPLIES/IFF 三值表关键行、坏公式报错、证据核验/未核验/冲突/过期/未来/无源、九态投影、五区归属、冲突成对保留、预算不超、重复合并、未知不被写成假、条件/时间/来源不丢、确定性（同输入两次结果相同）。
- `test_standalone.py` 58/58 保持。

## 6. 评测（experiments/）

见 `experiments/README.md`（experiments owner 写）；要求：
- `make_dataset.py` 用确定性种子生成 **dev（20 题）与 test（20 题）两个不相交题集**；多领域（非投资）、7 类：direct_fact / conflict / stale / missing_evidence / multi_condition / negation / numeric_time；每题自带 candidates（原文+结构化命题+evidence）与程序可判的 expected 字段。
- `run_ab.py`：A 原始拼接、B 通用压缩（抽取式/去冗余，无真值推理）、C TF-DCA 编译；三臂同题同模型同 Token 预算（用 `estimate_tokens` 统一，预算如 700）；调用真实本地模型 `qwen4`（OpenAI 兼容 `http://127.0.0.1:18102/v1/chat/completions`，temperature 0，max_tokens 128–256），system prompt 要求只依据上下文、不足说"无法确定"；答案程序化判分（关键词/数值/是否承认未知/是否点出冲突），输出每臂 accuracy、Unknown 处理、冲突识别、平均上下文 token、耗时；保存 JSON + 汇总 md。
- dev 集用于调试；**test 集由 lead 最后跑一次**，experiments owner 不得根据 test 结果改规则。

## 7. 反过拟合纪律

- compiler 不得含领域词表/特定题目 id/答案硬编码；relevance 只用通用字符 n-gram 重合。
- 测试数据随机化实体/数值/日期/领域；同一规则在多个领域成立。
- 最终报告必须给出 dev 与 test 分开的数字；test 只跑一次；若某类题（如 conflict）失败，如实报告并说明。
