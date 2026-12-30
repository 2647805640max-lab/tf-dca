# 红队 / 泛化审计报告（修复复核版）：TF-DCA 命题编译层（2026-12-31）

- 审计员：`reviewer`（独立于各模块 owner；task-5）
- 仓库：`C:\Users\26478\projects\_publish\tf-dca`，分支 `feat/proposition-compiler`，HEAD `60813ac`（新模块尚未提交，以下用文件哈希锁定被审版本）
- 审计轮次：
  1. **初轮**（被审：`context_compiler.py` `FC738CF889D4F64B`、规格 `3E166107D4A8FFEA`、本测试 `D336A044F963F6B0`）：143 PASS / 0 FAIL / **6 XFAIL**（X1a、X1b、X2、X3、X4、X5）。
  2. **修复复核轮（本报告结论）**：compiler 修 X1/X3/X4/X5；lead 裁决 X2 为 §1 严格点值并修订规格 §4/§5；初轮后又发现 X6（候选自带 `assessment.as_of` 可覆盖「缺省当前时间」），lead 确认为真 bug，compiler 再修，X6 一并转正式断言。**最终 164 PASS / 0 FAIL / 0 XFAIL / 0 XPASS**。
- 最终被审对象（SHA-256 前 16 位）：
  - `tf_dca_core/proposition.py` `ACF066797E49E156`（23,582 B，未变）
  - `tf_dca_core/logic.py` `ECD50891ECAC6114`（12,337 B，未变）
  - `tf_dca_core/assessment.py` `0E66DB0656BFA4AC`（19,343 B，未变）
  - `tf_dca_core/context_compiler.py` `0C50AE54795D96A9`（37,970 B）
  - `docs/COMPILER-SPEC-20261231.md` `DAFCA62C85095EC6`（17,846 B，修订版）
  - `tests/test_redteam_compiler.py` `1A6E096530230481`（80,300 B）
- 审计只写了两个文件：`tests/test_redteam_compiler.py` 与本报告；未改 core / 未改规格 / 未 git commit / 未跑实机模型 / 未读 `experiments/data/test.json`（也未读 `dev.json`）。

## 1. 最终结论摘要

| 项目 | 最终数字 |
|---|---|
| `python tests/test_redteam_compiler.py` | **exit 0** |
| 已确认成立的检查（PASS） | **164** |
| FAIL | **0** |
| 已知缺陷复现（XFAIL） | **0** |
| 已修复缺陷回归（XPASS） | **0** |
| 初轮 XFAIL → 现状 | X1a/X1b/X3/X4/X5 → PASS；X2（口径裁决）→ PASS；X6（复核轮新发现）→ PASS |
| 夹具 | 32 条命题、10 个任务、8 个全新领域、6 种 task_type、`as_of=2027-03-15`、seed=20261231 |
| 预算扫描 | **2,866 次编译**（T01–T09 全扫 `0..full+5`；T10 全量 32 条抽 53 个预算），`used_tokens == estimate_tokens(text) <= budget` 全程 0 违规 |
| 其他套件（仅回归确认，不作为审计判据） | `test_proposition_logic.py` / `test_assessment.py` / `test_context_compiler.py` / `test_standalone.py` 均 exit 0 |

**本轮修复已经复核成立，审计范围内未留下未关闭缺陷。** 仍有 5 条非阻塞的规格/集成建议，见 §6「遗留观察与建议」；它们不构成 XFAIL，但建议 lead 在跑 test 之前知悉（尤其 §6-R3 的 token 占用变化与 §6-R4 的 `task.as_of` 约定）。

## 2. 审计口径与独立性

- 读了：`docs/COMPILER-SPEC-20261231.md`（修订版全文）、四个 core 模块全文（修订后 `context_compiler.py` 重新通读）。
- 期望值由测试内独立 oracle 推导：evidence→evidence_status/verification_status、time_scope→temporal_status、九态、区域归属、标签、精度字符串、相关性 n-gram 全部在本测试内独立实现，不复用 owner 测试与实现内部函数做判据。32/32 条命题的 assessment 输出与独立 oracle 逐项一致。
- 未读 `experiments/data/test.json` 答案；为避开 experiments 实体，读了 `experiments/make_dataset.py` 的生成器场景表（含 dev/test 场景的领域/实体名），只用作禁用词黑名单，未据此调整规则或断言；报告如实记录。
- 复核轮对测试的改动（均在 `tests/test_redteam_compiler.py`，属于我拥有的文件）：
  1. 所有任务显式传 `"as_of": AS_OF`（编译器现在只认 `task["as_of"]`/`task["now"]`，缺省当前时间；不靠候选 assessment 冻结时点）。
  2. 初轮 4.10 的 `known_bug()` 全部改写为正式 `check()`，并按修订规格加强断言（X1 增加「反对副本更长」的 keeper-flip 变体；X4 增加「陈旧 U 被重算为 T」反向；X5 校验权威正文/来源与全部来源 id；X2 校验严格点值与 approx 交叠）。
  3. 每个任务新增「污染调用方 assessment 后输出必须逐字段不变」的复核（共 10 项）。
  4. 新增 X6 控制组与正式断言；`known_bug()` 机制保留，当前触发数为 0。
- 未改任何 core 代码；未执行 git commit；临时探针脚本在仓外 `E:\adobeTemp\`，不属于交付物。

## 3. 初轮问题 → 修复复核证据（全部 PASS）

> 下面的「实测（修复后）」均来自 `python tests/test_redteam_compiler.py` 的对应 PASS 行；测试名中的 X1/X2/…/X6 可直接检索。

### W1（原 X1）去重合并 evidence 后重算评估：**PASS**

- 测试：`X1 fixed: dedup evidence union reassessed -> conflict/X (verified oppose)`、`… (unverified oppose)`、`X1 fixed: opposing copy longer (keeper=opposing copy, display=verified-support original) -> conflict/X`。
- 输入：同一命题副本 A（已核验支持、较长正文）与 B（反对证据、较短正文）；B 的反对证据分别取「已核验」与「未核验」两种；第三变体把 B 的正文写得更长，使 keeper=B。
- 修复后实测：
  - A 长/B 短：`regions={"conflict":["X1-A"]}`，`deduped={"X1-B":"X1-A"}`，全文无 `[T]`；冲突行以 `- [冲突]` 开头，元数据 `证据：conflicted/verified`，`另见来源` 同时列出 `清点组 x1a:1` 与 `清点复核组 x1b:2`。
  - A 长/B 短且 B 未核验：同样进 conflict（`证据：conflicted/verified`）。
  - A 短/B 长（keeper=B2）：`regions={"conflict":["X1-B2"]}`，`deduped={"X1-A2":"X1-B2"}`，但展示正文/主来源仍取有已核验支持的 A2（`- [冲突] 存世宋版共104卷。（来源：L-X1-A2 …）`），`另见来源` 列出清点组与复核组；`[T]` 不出现。
- 实现对应：`_dedup_propositions` 对合并条目清空 assessment（不继承 keeper 结论），`compile_context` 在去重后统一调用 `_assess_props` 按并集 evidence 重算（函数名定位；行号随版本略移）。合并条目在 `_assign_region` 中因 `conflicted/X` 进 conflict。
- 复核结论：原「core [T] 吞掉反对证据」与「keeper 优先支持副本」两条路径都已封住；verified 与 unverified 反对均触发 X。

### W2（原 X2）eq 严格点值：**PASS**（按 lead 裁决与新 §5）

- 裁决：规格 §5 的「20% vs 20.1% 交叠=compatible」是笔误；正确口径是 §1 严格点值——两个 eq 不比容差，`eq 0.20` vs `eq 0.201` → `contradicts`；只有 `approx`/显式 tolerance 交叠才不判矛盾。规格 §5 已改，`proposition.py` 实现无需改动。
- 测试：
  - `X2a fixed (revised §5): eq strict point values -> contradictions (eq 20% vs 20.1%, eq 20% vs 30%, >=20% vs 15%)`：三项实测均为 `contradicts`。
  - `X2b fixed (revised §5/§1): approx or explicit-tolerance overlap not contradicting; zero-tolerance approx is still a point`：`approx .20±.005` vs `approx .201±.005` → `compatible`；`approx .20±.005` vs `eq .201` → `implied_by`（点值严格包含于区间、更窄，按 §1）；`approx .20±0` vs `eq .201` → `contradicts`。
- 结论：新口径与实现一致；初轮「§1 与 §5 自相矛盾」的规格问题已关闭。

### W3（原 X3）support 标签：**PASS**

- 测试：`X3 fixed: es=supported/vs=verified labeled [支持-未核验] and kept in support (not core)`。
- 输入不变（一条无来源的 trusted+verified 支持 + 一条有来源的未核验支持）。
- 修复后实测：assessment 仍为 `supported/verified/U_UNCOVERED`；`regions={"support":["X3"]}`，无 core；行首 `- [支持-未核验] `，`证据：supported/verified`；全文不含 `[支持-已核验]`。
- 实现对应：`_tag` 对 `es=="supported"` 一律返回 `[支持-未核验]`，不再用 `vs` 判「已核验」。

### W4（原 X4）编译器不采信调用方 assessment：**PASS**

- 测试：`X4a fixed: caller-supplied T over empty evidence discarded -> unknown/U_NOREF`、`X4b fixed: stale caller-supplied U over verified evidence recomputed to core T`，以及 10 个任务各一项 `compile ignores/rewrites poisoned caller-supplied assessment`。
- W4a：零证据命题自带 `assessment.truth_status="T"`/顶层 `truth_status="T"` → 实测 `regions={"unknown":["X4"]}`，行 `- [未知-U_NOREF] …证据：unknown/unverified`，无 `[T]`。
- W4b（反向）：已核验支持命题被调用方改成 `U_NOREF/unknown/unverified` → 实测重算为 `regions={"core":["X4b"]}`，行含 `证据：verified/verified`、`另见来源：厂志 x4b:1`（所有来源列出），无 `[未知`。
- 污染测试：每个任务的输入在保留 evidence 的前提下，把每条 `assessment` 的 truth/evidence/verification/temporal/logical 字段改成错误值（并写顶层 `truth_status`），compile 输出与基线 `text/regions/manifest` 完全相同（10/10 PASS）。
- 实现对应：`_strip_assessment` + `_assess_props` 始终调用 `assessment.assess_many` 重算；评估层异常时保守清空，不退回调用方结论。另见 W6：旧实现还从调用方 `assessment.as_of` 取时点，已一并修掉。

### W5（原 X5）去重后 `[T]` 的正文/来源归属：**PASS**

- 测试：`X5 fixed: dedup [T] uses authoritative verified text/source; all source ids listed`。
- 输入不变：A（短、已核验支持、主来源 `SD-权威清点册 权威:1`）＋ B（长、未核验转载、正文含「尚未核对原册」、来源 `SD-网络整理帖 转述:9`）。
- 修复后实测：`regions={"core":["X5-A"]}`，`deduped={"X5-B":"X5-A"}`；唯一 `[T]` 行为
  `- [T] 清河文庙藏经阁存世宋版共104卷。（来源：SD-权威清点册 权威:1；另见来源：EV-权威清点册 ev:x5a；SD-网络整理帖 转述:9；EV-网络整理帖 ev:x5b；…）`
  ——展示正文与主来源来自权威（已核验支持）副本，未核验转载的正文（「尚未核对原册」）不再挂在 `[T]` 上，且两个副本的 raw 来源与证据来源都列在「另见来源」。
- 实现对应：`_dedup_propositions` 用 `_owns_verified_support` 选出「权威证据所属原文」决定展示正文/主来源；`extra_sources` 汇总全部成员的 raw+evidence 来源；`_format_entry` 以 `另见来源：…` 输出。作者副本更长时仍以已核验支持副本为准（见 W1 第三变体）。

### W6（复核轮新发现，已修复）候选自带 `assessment.as_of` 覆盖「缺省当前时间」：**PASS**

- 发现经过：复核 W4 时读 `_resolve_as_of`，发现 task 未给 `as_of/now` 时实现会采用输入命题 `assessment` 里一致的 `as_of`，与修订 §4「`as_of` 只取 `task.get("as_of")`/`task.get("now")`，缺省当前时间」冲突。实测（修复前）：2025 年（已过期）的已核验支持命题，候选自带 `assessment.as_of="2019-01-01"`、不传 task `as_of` → 判成 `时效：future` → `truth T` → `core [T]`；不带候选 `as_of` 则正常为 `S/support`。已按流程报 lead，lead 确认为真 bug 并让 compiler 修。
- 测试：`X6 control: 2020 verified fact without caller as_of -> expired S/support (not core)`、`X6 fixed: candidate-supplied future assessment.as_of ignored -> 2020 expired fact stays S/support, never core [T]`。
- 修复后实测：
  - 控制组（2020 年、已核验支持、无候选 `as_of`、不传 task `as_of`）：`regions={"support":["X6"]}`，`时效：expired`，无 `[T]`。
  - 攻击组（同一命题，候选 `assessment.as_of="2019-01-01"`、`truth_status="T"`，不传 task `as_of`）：仍为 `regions={"support":["X6"]}`，行 `- [S-过期] 清河文庙藏经阁在2020年的清点结果为存世宋版104卷。…证据：verified/verified；时效：expired`，无 `[T]`。
- 实现对应：`_resolve_as_of` 现在只读 `task["as_of"]`/`task["now"]`，否则返回 None（由 assessment 取当前时间），不再读取输入命题的 `assessment.as_of`。
- 注：该回归断言以「真实当前时间晚于 2020-12-31」为前提（当前 2026-12-31），这是「缺省 now」语义的必然结果；若未来在 2020 年及以前跑本测试，控制组会变成 future，需要把事实年份再前移。

## 4. 最终 164 项 PASS 的分布与已确认性质

| 类别 | 项数 | 内容 |
|---|---|---|
| 夹具元信息 | 4 | 32 命题、10 任务、8 领域、6 种 task_type |
| 命题/`compare_props`/`validate` | 14 | 冲突/兼容/无关设计断言；条件顺序无关、条件子集/范围/时间差异；neq、gt 边界、ge/gt 蕴含、between、等值、极性相反、缺 raw 拒绝、合规命题通过 |
| 逻辑层 | 6 | Kleene 关键行（15 例）；truth_table 行序/结果；坏公式报错；truth_table 拒绝未覆盖/超 10 原子；atom_value 对 32 条真实 assessment；X/未核验支持/过期 → U |
| assessment 独立对照 | 2 | 32/32 条 truth/es/vs/temporal 与 oracle 一致；不改入参 |
| estimate_tokens | 1 | `""/abcd/abcde/你好/hi你好` → 0/1/2/2/3 |
| 任务矩阵 | 119 | 9 个任务 × 12 项 + T10 × 11 项：相关性≥0.05、generous 区域归属、结构审计、保真（正文/来源/日期/条件/范围/精度/标签/否定极性）、core 隔离、预算全扫/抽样、确定性×4、不改入参、**污染 assessment 后输出不变** |
| 跨任务性质 | 7 | task_type 紧预算下改变入选（lookup→core、evidence_gap→unknown）；冲突组低相关不拆散；非冲突低相关可丢；空输入五区 header+unknown 说明；缺省预算 400/1200/333；源码无领域词表/实体（黑名单 0 命中）；源码无夹具 id 常量 |
| 初轮问题修复复核 | 11 | X1×3、X2×2、X3×1、X4×2、X5×1、X6×2（控制组+攻击组） |

对应 task-5 的硬性质（最终复核结果）：

| 性质 | 结果 | 最终证据 |
|---|---|---|
| a) 未核验/自报 trusted/无来源/过期/冲突不得进 core | 通过 | 10 次 generous + 2,866 次预算扫描均复核区域与文本：`core` 中每条独立判定为 truth=T、es=verified 且不在（任务内）冲突组；冲突组成员、U-*、X-EXPIRED、OPP-*、NEG-U、SUPOPP-1 的正文均不出现在 core；自报 trusted=False/缺失的 U-SELF、U-NOTRUST 在 support（`[支持-未核验]`），从不进 core；0 违规 |
| b) 冲突组成对保留/成对丢弃 | 通过 | 4 个冲突对（DF、GE、BETWEEN、BG-C）+ 单条 X（SUPOPP-1）；T01/T04/T06/T09 全预算 + T10 抽样：整组在 conflict 或整组不在任何区，从不拆散、从不进其他区；0 违规 |
| c) `used_tokens <= budget` | 通过 | 2,866 次预算扫描全部 `used_tokens == estimate_tokens(text) <= budget`；覆盖 0、1、5、base±1、full−2/−1/±1/+5 等；预算小于空骨架时输出空串且全部记 `budget` 丢弃 |
| d) 确定性 / 顺序无关 | 通过 | 每任务：同输入两次逐字段一致；generous 与紧预算下打乱、逆序均 text/regions 一致；T10 全量 32 条亦一致；不改入参；另新增「污染 assessment 后输出不变」10/10 |
| e) 未知不渲染成假/否定；未核验不标 `[T]` | 通过 | unknown 区标签均为 `[未知-*]`、含说明行、无 `[T]`/`[F]`/「假」；`[T]` 只在 core；「精度：非(」仅当命题 `polarity=False`；support 标签只出现 `[支持-未核验]`/`[S-过期]`/`[反对-未核验]`/`[反对-已核验]`（X3 误标已修并转 PASS） |
| f) 正文/条件/来源/日期不截断 | 通过 | 每条入选命题的完整 raw.text（去重条目为权威原文）、主来源、日期区间、全部 conditions、scope、精度、`证据：…/…`、`时效：…`、行尾「）」逐字出现；去重条目另列出「另见来源」；T08 后保留 DUP-2 全文且 `deduped={DUP-1:DUP-2}` |
| g) 无领域词表 / 实体硬编码 | 通过 | 四模块源码对 13 个 experiments 领域/实体词 + 13 个红队实体/文件名黑名单 0 命中；5 个夹具 id 0 命中 |
| h) 不同条件/时间/范围 = unrelated | 通过 | 条件不同/子集、范围不同、时间不同均 `unrelated`；条件打乱仍 `same_group`；T05 的 6 条全部进 core、互不冲突 |

最终预算扫描明细（`full` = 全量渲染 token；`nonempty/empty` = 该任务扫描中文本非空/空串的预算个数）：

| 任务 | full | 扫描预算数 | nonempty | empty |
|---|---|---|---|---|
| T01 | 191 | 197（0..196 全扫） | 159 | 38 |
| T02 | 114 | 120（0..119 全扫） | 82 | 38 |
| T03 | 420 | 426（0..425 全扫） | 388 | 38 |
| T04 | 486 | 492（0..491 全扫） | 454 | 38 |
| T05 | 481 | 487（0..486 全扫） | 449 | 38 |
| T06 | 388 | 394（0..393 全扫） | 356 | 38 |
| T07 | 198 | 204（0..203 全扫） | 166 | 38 |
| T08 | 137 | 143（0..142 全扫） | 105 | 38 |
| T09 | 344 | 350（0..349 全扫） | 312 | 38 |
| T10 | 2,379 | 53（抽样，含边界） | 48 | 5 |

合计 2,866 次预算编译（不含 generous、确定性、污染等额外编译）。

## 5. 修复对比（同一测试在初轮/最终的输出）

| 检查 | 初轮（`FC738CF8`） | 最终（`0C50AE54`） |
|---|---|---|
| X1a 去重 + 已核验反对 | XFAIL：`core ["X1-A"]`、`deduped {X1-B: X1-A}`、`证据：verified/verified` | PASS：`conflict ["X1-A"]`、`证据：conflicted/verified`、两来源均列出 |
| X1b 去重 + 未核验反对 | XFAIL：`core ["X1-A"]` | PASS：`conflict ["X1-A"]`；另加 keeper-flip 变体 PASS |
| X2 eq 20% vs 20.1% | XFAIL：`contradicts`（旧 §5 期望 `compatible`） | PASS（新 §5：`contradicts`；approx 交叠才不判矛盾） |
| X3 support 标签 | XFAIL：`es=supported, vs=verified, tag=[支持-已核验]` | PASS：`tag=[支持-未核验]`，support |
| X4 伪造 T / 陈旧 U | XFAIL：零证据自带 T → `core ["X4"]` | PASS：X4a → `unknown ["X4"]`；X4b → `core ["X4b"]`；10 项污染测试 PASS |
| X5 去重 [T] 归属 | XFAIL：`[T]` 挂在未核验长文 + `SD-网络整理帖` | PASS：`[T]` 用权威短文 + `SD-权威清点册`，四来源均列出 |
| X6 候选 as_of 越权 | 初轮未列（复核轮发现，旧中间版 XFAIL） | PASS：候选自带 2019 时点仍判 2020 事实 `S/support`，不进 core |

## 6. 遗留观察与建议（非阻塞，无 XFAIL）

- **R1（规格措辞）**：修订 §5 写「约20%（±0.5%）vs 20.1% → compatible」，按 §1 的完整关系语义实际返回 `implied_by`（20.1 是点值、严格落在区间内且更窄；`compatible` 用于「有交叠但不包含」）。本测试 X2b 按 §1 断言：`approx .20±.005` vs `approx .201±.005` → `compatible`、`approx .20±.005` vs `eq .201` → `implied_by`、`approx .20±.005` vs `eq .201`（tol=0）→ `contradicts`。建议把 §5 该例改成「不判矛盾（`compatible`/`implied_by`/`implies`）」或直接给 `implied_by`，避免后续测试者按字面写 strict `compatible` 断言再次扯皮。**这不是实现缺陷**；初轮报告的 X2（eq 点值）口径已关闭。
- **R2（合并后「证据级冲突」的可读性）**：X1 合并条目现在正确进 conflict 并标 `证据：conflicted/verified`，但展示的只有权威副本（支持方）的正文；反对副本（如「复核意见：……不实」）的正文不出现，读者只能从 `[冲突]` + `conflicted` + 「另见来源」里两个来源知道存在冲突。修订 §4「展示正文取权威原文」与「冲突显示双方」在「同一命题、证据方向相反」的合并场景下存在张力。若期望下游模型看到反对方的具体主张，建议在冲突合并条目里追加反对证据的原文/摘要，或把「证据级冲突」也按双方条目输出。当前按修订规格判为通过，仅记录。
- **R3（全来源列出的 token 成本）**：修订 §4 要求「所有来源 id 都要列出」，实现新增「另见来源」，每个单条也会把 raw 来源之外的证据来源列出。实测全量 T10 从初轮 2,008 token 升到 2,379（+18.5%）；T01 162→191、T02 98→114、T04 419→486。`used<=budget` 仍恒成立，但在 700 这类固定预算下能装下的条目会变少；建议 experiments/lead 在 dev 上确认各题预算占用（我未看 test，也未据此改规则）。若需要压 token，可只在去重/多来源条目列 `另见来源`，或缩短标签（需先改规格）。
- **R4（集成约定：`as_of` 必须由 task 显式给出）**：修复后 compiler 的时点只取 `task["as_of"]`/`task["now"]`，否则用真实当前时间（符合修订 §4）。因此**任何可复现的评测/审计都必须在 task 里传 `as_of`**（本测试已对所有任务传 `as_of=2027-03-15`）；否则同一份命题在 2027 年跑和 2026 年跑会出现 2027 事实从 future 变 current/expired 的差异。建议 lead 在 `experiments/run_ab.py` 的 task 里固定 `as_of`（或 `now`）并把该值写入结果 JSON；规格 §6/README 可补一句。
- **R5（未来事实仍进 core [T]，规格层设计观察）**：按 §3 九态投影，`time_scope` 在未来 + 已核验支持仍得 `T` 并进 core（夹具 X-FUTURE、TIME-B 实测如此），只在元数据里保留 `时效：future`。与「当前」事实一样标 `[T]`，下游只能靠元数据区分「已发生」与「尚未发生/计划中」。这是规格未改的既有设计，不是本轮修复引入的缺陷；如果产品口径认为「未来计划」不应等同当前事实，应改 §3/§4（例如 future→support 或加 `[T-未来]` 标签），并同步本测试期望。
- **局限（不变）**：主夹具未放 `timeout`/`unparsed`/`failed` 证据进 compiler、>2 成员冲突对、顶层 `valid_from/valid_until` 的主矩阵实例（命题/逻辑层只有部分单点）；不覆盖实机模型三臂评测。

## 7. 复现

```powershell
cd C:\Users\26478\projects\_publish\tf-dca
python tests/test_redteam_compiler.py
# 最终：exit 0
# PASSED (confirmed properties): 164
# FAILED: 0
# XFAIL (known bug reproduced): 0
# XPASS (known bug no longer reproduces; update review): 0
# 环境：Windows / Python 3.10.10；耗时约 6–14 秒
```

被审版本不一致时（`context_compiler.py` 哈希 ≠ `0C50AE54795D96A9` 或规格 ≠ `DAFCA62C85095EC6`），本报告的 PASS 数需重跑确认；测试输出会直接列出任何 FAIL/XPASS/XFAIL 及首个失败预算/区域明细。
