# -*- coding: utf-8 -*-
"""TF-DCA 上下文编译器：五区归属 + 冲突组原子性 + 确定性贪心预算 + 可审计序列化。

契约见 docs/COMPILER-SPEC-20261231.md 第 4 节。接口：
    REGIONS / REGION_HEADERS
    estimate_tokens(text) -> int
    compile_context(task, propositions, *, budget_tokens=None) -> dict

设计要点（规格字面处的选择集中列在这里，测试逐条锁定）：
  · 区域归属优先级：conflict（冲突组 / evidence_status=conflicted / truth_status=X）
    > supplement（kind=background|constraint 且非冲突）> core（T 且 verified）
    > support（S / supported / opposed）> unknown（其余）。
    core 额外要求 evidence_status=="verified"（core 不得含未核验/冲突）。
  · 信任边界（红队 X4）：调用方传入的 assessment / truth_status 一律不采信；编译器
    总是调用 assessment.assess_many 从 evidence 重算（去重合并后用并集 evidence
    再算一次）。评估时点 as_of 只认 task.as_of / task.now；两者都缺省时由评估层
    取当前时间；绝不采用输入命题 assessment 里的 as_of（红队 X6：候选自带的未来
    时点不能把过期事实抬成 current）。
    assessment 模块缺失/异常时保守清空评估（全部落 unknown），绝不退回调用方结论。
  · 冲突组 = 同组内 compare_props=="contradicts" 的连通分量（并查集）；整组进
    conflict 区，整组选或整组丢（预算不够一起进 dropped，reason="budget"）。
  · 去重键 = (canonical_group, canonical_value)。evidence 按 evidence_id（缺省
    source_id+locator+stance）并集去重后重算评估（支持+反对 → conflicted/X →
    conflict，红队 X1）。keeper（保留 id）先看有无 trusted+verified 证据，再看
    evidence 条数、正文长度，最后按 id 升序。展示正文与主来源取「权威证据所属
    原文」：持 trusted+verified+有来源 supports 证据的副本优先（多个取 keeper），
    都没有才用 keeper（红队 X5）；元数据「另见来源」列出全部成员的 raw 来源与
    证据来源，[T] 与已核验来源一致。
  · 相关性：有 relevance（数值）就用（截到 0..1）；否则 focus ∪ question 的
    CJK 二元组 + 英文/数字词，对 raw.text+subject+predicate+object 的覆盖率。
    无领域词表、无题目 id。relevance < 0.05 且 kind 不是 background/constraint
    的条目丢弃（reason="low_relevance"）。冲突组按组判定：任一成员不低相关则整组
    保留，否则整组 low_relevance 丢弃，绝不拆散冲突组。
  · 排序分数 = relevance*0.45 + evidence_weight*0.25 + temporal_weight*0.15
    + independence*0.15 + task_type_bonus*relevance。evidence_weight 用
    assessment.evidence_status（insufficient 按 0.2）；temporal_weight 用
    temporal_status。independence = 1 - max(sim)，sim 为正文 token Jaccard，同
    canonical_group 的其它值下限 0.5；每选入一个单元后对剩余候选重算。
  · task_type 只做有界修正：per-region bonus 原始值域 [-0.25, +0.25]，计分时
    再乘 relevance（低相关条目几乎拿不到类型加成）；historical 另给 expired
    （temporal=expired 或 truth S/U_STALE）+0.10、inference 把 constraint 提到
    +0.25，合计仍钳在 ±0.25。同分按 id 升序。
  · 贪心分两段：
    第一段 protected pass：相关的 verified core（truth=T 且 es=verified）与
    kind=constraint 单元（relevance>=0.05）先按总分降序选；冲突组仍是整单元进出。
    已核验且相关的事实/约束不得被未核验噪声挤出预算（dev-multi_condition-01）。
    evidence_gap 任务例外：gap 语义下 verified core 不设保护层（unknown 优先，
    红队 TT 见证），但 constraint 仍保护；rel<0.05 的 core 照旧不选（low_relevance）。
    第二段：其余单元做 relevance 分层——只有 relevance >= 剩余候选最高 relevance
    的 80%（RELEVANCE_TIER_RATIO）的单元才参与本轮；其中取 (总分最高, key_id
    最小) 的单元。两段都是整单元加入后重渲染整段文本；
    estimate_tokens(rendered) <= budget 才接受，否则整单元进 dropped(reason="budget")
    （高相关单元被预算淘汰后低相关单元才后备填充）。不会截断任何命题正文。
  · 预算硬顶：若连「五个 header + unknown 提示」都放不下（预算极小），输出空串
    ""（used=0），所有候选记 budget 丢弃；否则输出必含五区 header 与 unknown
    提示。used_tokens == estimate_tokens(text) <= budget_tokens 恒成立。
  · 序列化：固定 core→support→conflict→unknown→supplement；每条
    `- <标签> <原文>（来源：…；日期：…；条件：…；范围：…；精度：…；证据：…；时效：…）`。
    标签：core `[T]`；support `[支持-未核验]`（es=supported，按 evidence_status
    不按 vs，红队 X3）/`[S-过期]`/`[反对-未核验]`/`[反对-已核验]`（es=opposed）；
    conflict `[冲突]`（同组每条都带，双方正文都出现）；unknown `[未知-<九态>]`；
    supplement `[背景]`/`[约束]`（元数据加状态）。
    unknown 区 header 下固定一行 `（以下为未知/证据不足，不得当作否定证据）`。
  · tokens_by_region 是该区独立文本块（header（unknown 含提示行）+ 各条）的
    estimate_tokens；因逐块向上取整，五区之和可略大于 used_tokens。
  · 不修改入参（deepcopy 后操作）；不写文件、不联网、不依赖随机数；同输入两次
    调用 text 与各字典逐字节一致（dict 顺序也固定）。
"""
import copy
import re

from tf_dca_core import proposition as pr

#: 五区（固定顺序 = 序列化顺序）
REGIONS = ("core", "support", "conflict", "unknown", "supplement")
REGION_HEADERS = {
    "core": "[CORE FACT]",
    "support": "[SUPPORTING EVIDENCE]",
    "conflict": "[CONFLICT]",
    "unknown": "[UNKNOWN / LIMITS]",
    "supplement": "[TASK CONTEXT]",
}
UNKNOWN_NOTE = "（以下为未知/证据不足，不得当作否定证据）"

TASK_TYPES = ("lookup", "conflict", "historical", "inference",
              "evidence_gap", "general")
DEFAULT_BUDGET = 1200
RELEVANCE_THRESHOLD = 0.05
#: task_type 区域 bonus 的幅度上限（原始值域 [-0.25, +0.25]；计分时再乘 relevance）
TASK_BONUS_CAP = 0.25
#: 贪心选入的相关性分层：低于剩余候选最高 relevance 的 80% 的单元只能作后备填充，
#: 高相关条目未选完（或全部因预算被丢弃）之前不得越过它们（relevance 主导原则）。
RELEVANCE_TIER_RATIO = 0.8

#: evidence_status → evidence_weight（规格第 4 节；insufficient 规格未列，按 0.2）
EVIDENCE_WEIGHT = {
    "verified": 1.0,
    "supported": 0.7,
    "opposed": 0.6,
    "conflicted": 0.5,
    "unknown": 0.3,
    "unverifiable": 0.2,
    "insufficient": 0.2,
}
TEMPORAL_WEIGHT = {"current": 1.0, "expired": 0.5, "future": 0.4,
                   "unknown": 0.6}

#: task_type → per-region priority bonus（有界修正，|bonus| <= TASK_BONUS_CAP）。
#: 计分时以 `bonus * relevance` 叠加：低相关条目拿不到多少 task_type 加成，不能靠
#: 类型硬抬越过 relevance 高得多的目标（dev-missing_evidence-01 泛化缺陷修复）；
#: relevance 分层（RELEVANCE_TIER_RATIO）再兜底。general 全 0 = 纯分数均衡。
_TASK_BONUS = {
    "lookup": {"core": 0.25, "support": 0.10, "conflict": 0.0,
               "unknown": -0.20, "supplement": -0.25},
    "conflict": {"conflict": 0.25, "core": 0.10, "support": 0.05,
                 "unknown": -0.15, "supplement": -0.25},
    "historical": {"core": 0.25, "support": 0.05, "unknown": 0.0,
                   "conflict": 0.0, "supplement": -0.20},
    "inference": {"core": 0.25, "support": 0.05, "conflict": 0.0,
                  "unknown": -0.20, "supplement": 0.0},
    "evidence_gap": {"unknown": 0.25, "conflict": 0.0, "support": -0.05,
                     "core": -0.25, "supplement": -0.25},
    "general": {"core": 0.0, "support": 0.0, "conflict": 0.0,
                "unknown": 0.0, "supplement": 0.0},
}
#: historical 的额度外加成（过期条目 +0.10；合计仍钳在 TASK_BONUS_CAP 内）
_HISTORICAL_EXPIRED_BONUS = 0.10
#: inference 的 constraint supplement 加成（background 用表内 supplement 0.0）
_INFERENCE_CONSTRAINT_BONUS = 0.25

_CJK_RUN_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]+")
_WORD_RE = re.compile(r"[A-Za-z0-9]+")


# ================================================================ Token 估算

def _is_cjk(ch):
    """CJK 表意文字/假名/谚文算 1 token；标点、拉丁字母、数字、空白算非 CJK。"""
    o = ord(ch)
    return (0x3400 <= o <= 0x4DBF or 0x4E00 <= o <= 0x9FFF
            or 0xF900 <= o <= 0xFAFF or 0x3040 <= o <= 0x30FF
            or 0xAC00 <= o <= 0xD7AF)


def estimate_tokens(text):
    """确定性启发式：CJK 每字 1；非 CJK 每 4 字符 1（整段合计后向上取整）；空串 0。

    例：""→0；"abcd"→1；"abcde"→2；"你好"→2；"hi你好"→2+ceil(2/4)=3。
    """
    if not text:
        return 0
    s = text if isinstance(text, str) else str(text)
    if not s:
        return 0
    cjk = 0
    other = 0
    for ch in s:
        if _is_cjk(ch):
            cjk += 1
        else:
            other += 1
    return cjk + (other + 3) // 4


# ================================================================ 通用小工具

def _raw_dict(prop):
    raw = prop.get("raw")
    return raw if isinstance(raw, dict) else {}


def _raw_text(prop):
    t = _raw_dict(prop).get("text")
    return t if isinstance(t, str) else ""


def _num_str(v):
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v != v:
            return "nan"
        if v == float("inf"):
            return "inf"
        if v == float("-inf"):
            return "-inf"
        if v.is_integer():
            return str(int(v))
        return format(v, ".10g")
    return str(v)


def _object_text(obj):
    """object 的文本化（仅用于相关性 token 抽取，不用于展示）。"""
    if obj is None:
        return ""
    if isinstance(obj, dict):
        vals = []
        for k in sorted(obj.keys(), key=str):
            v = obj[k]
            if isinstance(v, bool):
                vals.append(str(v))
            elif isinstance(v, (int, float)):
                vals.append(_num_str(v))
            elif isinstance(v, str):
                vals.append(v)
        return " ".join(vals)
    if isinstance(obj, bool):
        return str(obj)
    if isinstance(obj, (int, float)):
        return _num_str(obj)
    return str(obj)


def _tokens(text):
    """通用字符 n-gram token 集：CJK 连续串取二元组（单字成串取单字），
    拉丁/数字连续串取小写词。无停用词表、无领域词表。"""
    if not isinstance(text, str) or not text:
        return set()
    out = set()
    for run in _CJK_RUN_RE.findall(text):
        if len(run) == 1:
            out.add(run)
        else:
            for i in range(len(run) - 1):
                out.add(run[i:i + 2])
    for w in _WORD_RE.findall(text):
        out.add(w.lower())
    return out


def _prop_blob(prop):
    raw = prop.get("raw")
    text = raw.get("text") if isinstance(raw, dict) and isinstance(raw.get("text"), str) else ""
    subj = prop.get("subject")
    pred = prop.get("predicate")
    parts = [text if isinstance(text, str) else "",
             subj if isinstance(subj, str) else "",
             pred if isinstance(pred, str) else "",
             _object_text(prop.get("object"))]
    return " ".join(parts)


def _prop_tokens(prop):
    return _tokens(_prop_blob(prop))


# ================================================================ 评估字段读取

def _assessment_fields(prop):
    """从 prop.assessment（缺省回退顶层字段）读关键状态；缺失按保守默认。"""
    a = prop.get("assessment")
    if not isinstance(a, dict):
        a = {}

    def pick(key, default):
        v = a.get(key)
        if v is None or v == "":
            v = prop.get(key)
        return default if v is None or v == "" else v

    return {
        "es": str(pick("evidence_status", "unknown")),
        "vs": str(pick("verification_status", "unverified")),
        "temporal": str(pick("temporal_status", "unknown")),
        "truth": str(pick("truth_status", "")),
        "as_of": a.get("as_of") if a.get("as_of") not in (None, "") else prop.get("as_of"),
    }


def _resolve_as_of(task, props):
    """冻结评估时点。

    只认任务级显式指定的 task["as_of"] / task["now"]；都没有时返回 None
    （由 assessment 取当前时间）。**绝不采用输入命题 assessment 里的 as_of**：
    候选是待审数据，自带未来/过去时点可把过期事实抬成 current 骗进 core（红队 X6）。
    无论取哪个时点，结论字段也都不采信调用方。
    """
    for key in ("as_of", "now"):
        v = task.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def _strip_assessment(prop):
    """去掉调用方给的全部评估结论（只保留命题/证据本身）。"""
    q = copy.deepcopy(prop)
    q["assessment"] = {}
    q.pop("truth_status", None)
    return q


def _assess_props(props, as_of):
    """总是调用 assessment 层从 evidence 重新计算每条命题的 assessment。

    不采信调用方传入的 assessment / truth_status（防伪造 T 进 core）。
    合并去重后的条目同样在这里用「并集 evidence」重算。
    assessment 模块缺失或返回异常时保守降级：清空全部评估，按未知处理，
    绝不退回调用方自带结论。
    """
    if not props:
        return []
    try:
        from tf_dca_core import assessment as _asm
    except ImportError:
        try:
            import assessment as _asm  # pragma: no cover - 非包方式导入时的兜底
        except ImportError:
            return [_strip_assessment(p) for p in props]
    try:
        out = _asm.assess_many(props, as_of=as_of)
    except Exception:  # 评估层异常时保守清空，不采信调用方结论
        return [_strip_assessment(p) for p in props]
    if not isinstance(out, list) or len(out) != len(props):
        return [_strip_assessment(p) for p in props]
    return out


# ================================================================ 相关性

def _task_query(task):
    parts = []
    q = task.get("question")
    if isinstance(q, str):
        parts.append(q)
    focus = task.get("focus")
    if isinstance(focus, str):
        parts.append(focus)
    elif isinstance(focus, (list, tuple)):
        for f in focus:
            if isinstance(f, str):
                parts.append(f)
    return " ".join(parts)


def _explicit_relevance(prop):
    r = prop.get("relevance")
    if isinstance(r, bool) or not isinstance(r, (int, float)):
        return None
    r = float(r)
    if r != r:                       # NaN
        return None
    return max(0.0, min(1.0, r))


def _computed_relevance(prop, task):
    q = _tokens(_task_query(task))
    if not q:
        return 0.0
    t = _prop_tokens(prop)
    if not t:
        return 0.0
    return len(q & t) / len(q)


def _relevance_for(prop, task):
    r = _explicit_relevance(prop)
    if r is not None:
        return r
    return _computed_relevance(prop, task)


def compute_relevance(prop, task):
    """单条命题对 task 的相关性（有 relevance 字段用它，否则通用 n-gram 覆盖率）。"""
    return _relevance_for(prop, task)


def _text_similarity(prop_a, prop_b):
    ta = _prop_tokens(prop_a)
    tb = _prop_tokens(prop_b)
    if not ta or not tb:
        return 0.0
    inter = len(ta & tb)
    if not inter:
        return 0.0
    return inter / len(ta | tb)


# ================================================================ 评分

def _evidence_weight(es):
    return EVIDENCE_WEIGHT.get(es, EVIDENCE_WEIGHT["unverifiable"])


def _temporal_weight(tm):
    return TEMPORAL_WEIGHT.get(tm, TEMPORAL_WEIGHT["unknown"])


def _is_expired(prop, fields=None):
    f = fields if fields is not None else _assessment_fields(prop)
    return f["temporal"] == "expired" or f["truth"] in ("S", "U_STALE")


def _priority_bonus(task_type, region, prop, fields=None):
    """task_type 的有界区域修正（原始值，未乘 relevance；始终钳在 ±TASK_BONUS_CAP）。"""
    f = fields if fields is not None else _assessment_fields(prop)
    table = _TASK_BONUS.get(task_type) or _TASK_BONUS["general"]
    b = float(table.get(region, 0.0))
    if task_type == "historical" and _is_expired(prop, f):
        b += _HISTORICAL_EXPIRED_BONUS
    if task_type == "inference" and region == "supplement":
        kind = prop.get("kind") or "fact"
        b = _INFERENCE_CONSTRAINT_BONUS if kind == "constraint" else 0.0
    return max(-TASK_BONUS_CAP, min(TASK_BONUS_CAP, b))


def _score(prop, relevance, independence, *, task_type=None, region=None):
    """排序分数（只用于排序，不是可信概率）。

    score = relevance*0.45 + evidence_weight*0.25 + temporal_weight*0.15
            + independence*0.15 + task_type_bonus * relevance
    其中 |task_type_bonus| <= 0.25 且乘 relevance：relevance 主导排序，task_type
    只在相关性相近时做有界修正；加上贪心的 relevance 分层，低相关噪声不能越过
    高相关目标。
    """
    f = _assessment_fields(prop)
    s = (float(relevance) * 0.45
         + _evidence_weight(f["es"]) * 0.25
         + _temporal_weight(f["temporal"]) * 0.15
         + float(independence) * 0.15)
    if task_type is not None and region is not None:
        s += _priority_bonus(task_type, region, prop, f) * float(relevance)
    return s


def _independence(entry, selected):
    """1 - max(与已选条目的相似度)；同 canonical_group 的其它值相似度下限 0.5。"""
    if not selected:
        return 1.0
    mx = 0.0
    for s in selected:
        sim = _text_similarity(entry["prop"], s["prop"])
        if entry["group"] == s["group"]:
            sim = max(sim, 0.5)
        if sim > mx:
            mx = sim
    return max(0.0, 1.0 - min(1.0, mx))


# ================================================================ 去重

def _entry_id(prop, idx):
    pid = prop.get("id")
    if isinstance(pid, str) and pid:
        return pid
    if pid is not None and not isinstance(pid, (dict, list)):
        return str(pid)
    return "#%d" % (idx + 1)


def _evidence_key(item):
    if isinstance(item, dict):
        eid = item.get("evidence_id")
        if eid not in (None, ""):
            return ("eid", str(eid))
        sid, loc, stance = item.get("source_id"), item.get("locator"), item.get("stance")
        if sid not in (None, "") or loc not in (None, "") or stance not in (None, ""):
            return ("src", str(sid), str(loc), str(stance))
        return ("repr", repr(sorted(item.items(), key=lambda kv: str(kv[0]))))
    return ("obj", repr(item))


def _has_verified(prop):
    """是否包含结构有效的 trusted+verified 证据（只看原始 evidence）。

    该函数只用于去重排序；最终真值仍由 assessment 重算。无来源/非法 stance/
    失败项不得取得“已核验”排序优势。
    """
    ev = prop.get("evidence")
    if isinstance(ev, list):
        for item in ev:
            if not isinstance(item, dict):
                continue
            if item.get("trusted") is not True:
                continue
            if str(item.get("verification", "")).strip().lower() != "verified":
                continue
            if str(item.get("stance", "")).strip().lower() not in ("supports", "opposes"):
                continue
            if item.get("no_source"):
                continue
            if not (isinstance(item.get("source_id"), str) and item["source_id"].strip()
                    or isinstance(item.get("locator"), str) and item["locator"].strip()):
                continue
            return True
    return False


def _source_label(sid, loc):
    parts = []
    if isinstance(sid, str) and sid.strip():
        parts.append(sid.strip())
    if isinstance(loc, str) and loc.strip():
        parts.append(loc.strip())
    return " ".join(parts)


def _member_source_labels(prop):
    """一个副本可署名的全部来源：raw 的 source_id+locator，再加全部证据来源。"""
    labels = []
    raw = _raw_dict(prop)
    lab = _source_label(raw.get("source_id"), raw.get("locator"))
    if lab:
        labels.append(lab)
    ev = prop.get("evidence")
    if isinstance(ev, list):
        for item in ev:
            if not isinstance(item, dict):
                continue
            lab = _source_label(item.get("source_id"), item.get("locator"))
            if lab and lab not in labels:
                labels.append(lab)
    return labels


def _owns_verified_support(prop):
    """该副本是否持有一条「可信、已核验、有来源的支持证据」（权威证据）。"""
    ev = prop.get("evidence")
    if not isinstance(ev, list):
        return False
    for item in ev:
        if not isinstance(item, dict):
            continue
        if item.get("trusted") is not True:
            continue
        if str(item.get("verification", "")).strip().lower() != "verified":
            continue
        if str(item.get("stance", "")).strip().lower() != "supports":
            continue
        if item.get("no_source"):
            continue
        if not _source_label(item.get("source_id"), item.get("locator")):
            continue
        return True
    return False


def _dedup_propositions(props, task):
    """按 (canonical_group, canonical_value) 合并重复命题。

    返回 (entries, deduped)。entries 已按 (group, value) 排序，字段：
    id / ids / prop / group / value / relevance / fields / raw_text / region /
    conflict_group / extra_sources。deduped: {被合并 id: 保留 id}（自映射不记）。

    合并规则（红队 X1/X5 修订）：
      · keeper（保留 id）：有 verified 证据 > evidence 条数 > 正文长度 > id。
      · 展示正文与主来源 = 「权威证据所属原文」：持有 trusted+verified+有来源的
        supports 证据的副本优先（多个取 keeper_rank 最小）；都没有则用 keeper。
      · evidence 取并集去重；assessment 不继承 keeper——清空后由 compile_context
        统一按并集 evidence 重算（支持+反对会重算成 conflicted/X → conflict 区）。
      · extra_sources：所有成员（权威副本在前）的 raw 来源与证据来源，去重后
        扣除主来源；序列化时列进「另见来源」，保证每个来源 id 都可见。
    """
    groups = {}
    for idx, p in enumerate(props):
        key = (pr.canonical_group(p), pr.canonical_value(p))
        groups.setdefault(key, []).append((idx, p))
    entries = []
    deduped = {}
    for (gkey, vkey) in sorted(groups.keys()):
        members = groups[(gkey, vkey)]

        def keeper_rank(ip):
            idx, p = ip
            return (0 if _has_verified(p) else 1,
                    -len(p.get("evidence")) if isinstance(p.get("evidence"), list) else 0,
                    -len(_raw_text(p)),
                    _entry_id(p, idx))

        keeper_idx, keeper_prop = min(members, key=keeper_rank)
        members_by_id = sorted(members, key=lambda ip: (_entry_id(ip[1], ip[0]), ip[0]))
        keeper_id = _entry_id(keeper_prop, keeper_idx)

        # 权威证据所属原文：有 verified 支持证据的副本优先；其次 keeper
        verified_support = [ip for ip in members if _owns_verified_support(ip[1])]
        if verified_support:
            auth_idx, auth_prop = min(verified_support, key=keeper_rank)
        else:
            auth_idx, auth_prop = keeper_idx, keeper_prop

        # 展示正文与主来源随权威副本；其 raw 缺失字段才从 keeper 补缺
        merged = copy.deepcopy(auth_prop)
        merged["id"] = keeper_id
        araw = copy.deepcopy(_raw_dict(auth_prop))
        kraw = copy.deepcopy(_raw_dict(keeper_prop))
        if not _raw_text(auth_prop) and _raw_text(keeper_prop):
            araw["text"] = _raw_text(keeper_prop)
        for k, v in kraw.items():
            if k not in araw or araw.get(k) in (None, ""):
                araw[k] = copy.deepcopy(v)
        merged["raw"] = araw

        # evidence 并集去重（evidence_id / source_id+locator+stance）
        evidence = []
        seen = set()
        for idx, p in members_by_id:
            ev = p.get("evidence")
            if not isinstance(ev, list):
                continue
            for item in ev:
                k = _evidence_key(item)
                if k in seen:
                    continue
                seen.add(k)
                evidence.append(copy.deepcopy(item))
        merged["evidence"] = evidence
        # 评估不继承 keeper：由 compile_context 按并集 evidence 统一重算
        merged["assessment"] = {}
        merged.pop("truth_status", None)

        rel = max(_relevance_for(p, task) for _, p in members_by_id)

        ids = []
        for idx, p in members_by_id:
            mid = _entry_id(p, idx)
            if mid not in ids:
                ids.append(mid)
            if mid != keeper_id:
                deduped[mid] = keeper_id

        # 元数据列出所有来源：主来源是权威副本 raw 的来源（缺失则证据兜底），
        # 其余成员的 raw 来源与全部证据来源进 extra_sources。
        primary = _format_source(merged)
        labels = []
        ordered = [(auth_idx, auth_prop)] + [
            ip for ip in members_by_id if ip[0] != auth_idx]
        for idx, p in ordered:
            for lab in _member_source_labels(p):
                if lab not in labels:
                    labels.append(lab)
        extra_sources = [lab for lab in labels if lab != primary]

        entries.append({
            "id": keeper_id,
            "ids": ids,
            "prop": merged,
            "group": gkey,
            "value": vkey,
            "relevance": rel,
            "fields": _assessment_fields(merged),
            "raw_text": _raw_text(merged),
            "extra_sources": extra_sources,
            "region": None,
            "conflict_group": None,
        })
    return entries, deduped


# ================================================================ 冲突组 / 区域

def _mark_conflict_groups(entries):
    """同组内 contradicts 的连通分量（并查集）；返回 {cg_id: [members...]}。"""
    n = len(entries)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    for i in range(n):
        for j in range(i + 1, n):
            if entries[i]["group"] != entries[j]["group"]:
                continue
            if pr.compare_props(entries[i]["prop"], entries[j]["prop"]) == "contradicts":
                union(i, j)

    comps = {}
    for i in range(n):
        comps.setdefault(find(i), []).append(i)
    multi = []
    for idxs in comps.values():
        if len(idxs) >= 2:
            idxs = sorted(idxs, key=lambda i: (entries[i]["id"], i))
            multi.append(idxs)
    multi.sort(key=lambda idxs: [entries[i]["id"] for i in idxs])
    groups = {}
    for k, idxs in enumerate(multi, 1):
        cg = "cg%03d" % k
        members = []
        for i in idxs:
            entries[i]["conflict_group"] = cg
            members.append(entries[i])
        groups[cg] = members
    return groups


def _assign_region(entry):
    f = entry["fields"]
    p = entry["prop"]
    if entry["conflict_group"] is not None or f["es"] == "conflicted" or f["truth"] == "X":
        return "conflict"
    if (p.get("kind") or "fact") in ("background", "constraint"):
        return "supplement"
    if f["truth"] == "T" and f["es"] == "verified":
        return "core"
    if f["truth"] == "S" or f["es"] in ("supported", "opposed"):
        return "support"
    return "unknown"


def _is_low_relevance(entry):
    """低相关丢弃条件；supplement 类（background/constraint）豁免。"""
    kind = entry["prop"].get("kind") or "fact"
    return entry["relevance"] < RELEVANCE_THRESHOLD and kind not in ("background", "constraint")


def _is_protected_unit(unit, task_type):
    """第一段（protected pass）单元：已核验且相关的事实，或相关约束。

    条件（成员级，任一成员满足即整单元受保护；冲突组因此整组进入第一段）：
      · relevance >= RELEVANCE_THRESHOLD（0.05）；
      · 且 (truth_status=="T" 且 evidence_status=="verified") 或 kind=="constraint"。
    例外：evidence_gap 任务是「找缺口」语义，verified core 不设保护层（否则
    unknown 无法优先；红队 TT 见证要求紧预算下 unknown 可先于 core 入选），
    但 kind=="constraint" 仍受保护。
    """
    for m in unit["members"]:
        if m["relevance"] < RELEVANCE_THRESHOLD:
            continue
        f = m["fields"]
        if (f["truth"] == "T" and f["es"] == "verified"):
            if task_type == "evidence_gap":
                continue
            return True
        if (m["prop"].get("kind") or "fact") == "constraint":
            return True
    return False


# ================================================================ 序列化

def _format_source(prop):
    raw = _raw_dict(prop)
    parts = []
    sid, loc = raw.get("source_id"), raw.get("locator")
    if isinstance(sid, str) and sid.strip():
        parts.append(sid.strip())
    if isinstance(loc, str) and loc.strip():
        parts.append(loc.strip())
    if not parts:
        ev = prop.get("evidence")
        if isinstance(ev, list):
            for item in ev:
                if not isinstance(item, dict):
                    continue
                s, l = item.get("source_id"), item.get("locator")
                if isinstance(s, str) and s.strip():
                    parts.append(s.strip())
                if isinstance(l, str) and l.strip():
                    parts.append(l.strip())
                if parts:
                    break
    if not parts:
        return "未注明"
    return " ".join(parts)


def _format_date(prop, fields):
    frm = to = None
    ts = prop.get("time_scope")
    if isinstance(ts, dict):
        a, b = ts.get("from"), ts.get("to")
        if isinstance(a, str) and a.strip():
            frm = a.strip()
        if isinstance(b, str) and b.strip():
            to = b.strip()
    if not frm and not to:
        a, b = prop.get("valid_from"), prop.get("valid_until")
        if isinstance(a, str) and a.strip():
            frm = a.strip()
        if isinstance(b, str) and b.strip():
            to = b.strip()
    if frm and to:
        return "%s~%s" % (frm, to)
    if frm:
        return "自%s" % frm
    if to:
        return "至%s" % to
    as_of = fields.get("as_of")
    if isinstance(as_of, str) and as_of.strip():
        return as_of.strip()
    ev = prop.get("evidence")
    if isinstance(ev, list):
        for item in ev:
            if not isinstance(item, dict):
                continue
            for k in ("verified_at", "observed_at"):
                v = item.get(k)
                if isinstance(v, str) and v.strip():
                    return v.strip()
    return "未注明"


def _format_conditions(prop):
    conds = prop.get("conditions")
    if isinstance(conds, list):
        items = [c.strip() for c in conds if isinstance(c, str) and c.strip()]
        if items:
            return "、".join(items)
    return "无"


def _format_scope(prop):
    s = prop.get("scope")
    if isinstance(s, str) and s.strip():
        s = s.strip()
        return "未限定" if s == "*" else s
    return "未限定"


def _format_precision(prop):
    """object + polarity + 数值精度（relation/tolerance/unit）的可读表示。"""
    obj = prop.get("object")
    neg = prop.get("polarity", True) is False
    if obj is None:
        s = "未注明"
    elif isinstance(obj, dict):
        rel = str(obj.get("relation") or "eq").strip().lower()
        unit = obj.get("unit")
        unit_s = (" " + unit.strip()) if isinstance(unit, str) and unit.strip() else ""
        v = obj.get("value")
        if rel == "eq":
            body = "=%s" % _num_str(v)
        elif rel == "approx":
            tol = obj.get("tolerance", 0)
            tol = 0 if tol is None else tol
            body = "≈%s±%s" % (_num_str(v), _num_str(tol))
        elif rel == "gt":
            body = ">%s" % _num_str(v)
        elif rel == "ge":
            body = "≥%s" % _num_str(v)
        elif rel == "lt":
            body = "<%s" % _num_str(v)
        elif rel == "le":
            body = "≤%s" % _num_str(v)
        elif rel == "between":
            body = "%s~%s" % (_num_str(obj.get("low", v)), _num_str(obj.get("high")))
        elif rel == "neq":
            body = "≠%s" % _num_str(v)
        else:
            body = "%s %s" % (rel, _num_str(v))
        s = body + unit_s
    elif isinstance(obj, bool):
        s = str(obj)
    elif isinstance(obj, (int, float)):
        s = _num_str(obj)
    else:
        s = str(obj)
    if neg:
        s = "非(" + s + ")"
    return s


def _tag(entry):
    region = entry["region"]
    f = entry["fields"]
    if region == "core":
        if f["temporal"] == "future":
            return "[T-未来]"
        if f["temporal"] == "unknown":
            return "[T-时间未明确]"
        return "[T]"
    if region == "conflict":
        return "[冲突]"
    if region == "support":
        if f["truth"] == "S":
            return "[S-过期]"
        if f["es"] == "opposed":
            return "[反对-已核验]" if f["vs"] == "verified" else "[反对-未核验]"
        if f["es"] == "supported":
            # 是否「已核验」只看 evidence_status：es=supported 说明结论仍只有
            # 未核验支持（2026-12-31 起：无来源/非法 stance 的自报 verified 不再
            # 抬高 vs，es=supported 时 vs 必为 unverified）。
            return "[支持-未核验]"
        return "[支持]"
    if region == "unknown":
        if f["truth"]:
            return "[未知-%s]" % f["truth"]
        return "[未知]"
    if region == "supplement":
        kind = entry["prop"].get("kind")
        if kind == "constraint":
            return "[约束]"
        if kind == "background":
            return "[背景]"
        return "[补充]"
    return "[?]"


def _format_entry(entry):
    p = entry["prop"]
    f = entry["fields"]
    text = entry["raw_text"] or "[无原文]"
    src = _format_source(p)
    extra = entry.get("extra_sources") or []
    if extra:
        src = src + "；另见来源：" + "；".join(extra)
    meta = [
        "来源：" + src,
        "日期：" + _format_date(p, f),
        "条件：" + _format_conditions(p),
        "范围：" + _format_scope(p),
        "精度：" + _format_precision(p),
        "证据：%s/%s" % (f["es"], f["vs"]),
        "时效：" + f["temporal"],
    ]
    if entry["region"] == "supplement":
        meta.insert(0, "状态：" + (f["truth"] or "未知"))
    return "- %s %s（%s）" % (_tag(entry), text, "；".join(meta))


def _region_block(region, entries):
    lines = [REGION_HEADERS[region]]
    if region == "unknown":
        lines.append(UNKNOWN_NOTE)
    for e in entries:
        lines.append(_format_entry(e))
    return "\n".join(lines)


def _render(selected):
    by = {r: [] for r in REGIONS}
    for e in selected:
        by[e["region"]].append(e)
    return "\n".join(_region_block(r, by[r]) for r in REGIONS)


def _base_text():
    """空输入文本：五区 header + unknown 提示（无任何条目）。"""
    return _render([])


# ================================================================ 预算

def _coerce_budget(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        return max(0, int(value))
    if isinstance(value, str):
        try:
            return max(0, int(value.strip()))
        except ValueError:
            return None
    return None


# ================================================================ 主入口

def compile_context(task, propositions, *, budget_tokens=None):
    """把带 assessment 的命题编译成预算内的五区上下文。返回结构见模块 docstring
    与规格第 4 节；不修改入参。task/budget 非法时按默认容错（general / 1200）。
    """
    task = task if isinstance(task, dict) else {}
    raw_tt = task.get("task_type")
    task_type = raw_tt if isinstance(raw_tt, str) and raw_tt in TASK_TYPES else "general"
    budget = _coerce_budget(budget_tokens)
    if budget is None:
        budget = _coerce_budget(task.get("token_budget"))
    if budget is None:
        budget = DEFAULT_BUDGET
    task_id = task.get("id") or ""

    # 1) 归一（不改入参）；冻结评估时点（task.as_of/now 优先，其次输入一致声明的 as_of）
    props = []
    if isinstance(propositions, (list, tuple)):
        for raw in propositions:
            if not isinstance(raw, dict):
                continue
            p = pr.normalize_proposition(raw)
            if isinstance(p, dict):
                props.append(p)
    as_of = _resolve_as_of(task, props)

    # 2) 去重（合并 evidence 并集；保留 id 选 keeper，展示正文/主来源选权威副本）
    entries, deduped = _dedup_propositions(props, task)

    # 3) 不采信调用方 assessment：对去重后的每个条目从 evidence（并集）重算评估
    assessed = _assess_props([e["prop"] for e in entries], as_of)
    for e, p in zip(entries, assessed):
        e["prop"] = p
        e["fields"] = _assessment_fields(p)
        e["raw_text"] = _raw_text(p)

    # 4) 冲突组（并查集）→ 区域归属
    conflict_groups = _mark_conflict_groups(entries)
    for e in entries:
        e["region"] = _assign_region(e)

    # 5) 构造候选单元（冲突组 = 原子单元；其余单条）并做低相关过滤
    dropped = []
    units = []
    for e in entries:
        if e["conflict_group"] is None:
            if _is_low_relevance(e):
                dropped.append({"id": e["id"], "reason": "low_relevance"})
            else:
                units.append({"members": [e], "key_id": e["id"]})
    for cg in sorted(conflict_groups.keys()):
        members = conflict_groups[cg]
        if all(_is_low_relevance(m) for m in members):
            for m in members:
                dropped.append({"id": m["id"], "reason": "low_relevance"})
        else:
            units.append({"members": sorted(members, key=lambda m: m["id"]),
                          "key_id": min(m["id"] for m in members)})

    # 6) 贪心选入（每轮重算 independence / score / bonus；整单元加入后重渲染）
    selected = []
    base_text = _base_text()
    if estimate_tokens(base_text) <= budget:
        candidates = list(units)

        def _pick(pool, use_tier):
            """在当前选中集下重算 independence/score/bonus，返回最佳单元下标。"""
            floor_rel = None
            if use_tier:
                # relevance 分层：只在「不低于剩余最高 relevance*0.8」的单元里选
                top_rel = max(max(m["relevance"] for m in u["members"]) for u in pool)
                floor_rel = top_rel * RELEVANCE_TIER_RATIO
            best_i = None
            best_key = None
            for i, u in enumerate(pool):
                if use_tier:
                    u_rel = max(m["relevance"] for m in u["members"])
                    if u_rel < floor_rel - 1e-12:
                        continue
                total = None
                for m in u["members"]:
                    ind = _independence(m, selected)
                    s = _score(m["prop"], m["relevance"], ind,
                               task_type=task_type, region=m["region"])
                    if total is None or s > total:
                        total = s
                key = (-round(total, 9), u["key_id"])
                if best_key is None or key < best_key:
                    best_key = key
                    best_i = i
            return best_i

        def _run_pool(pool, use_tier):
            """贪心跑完一个池：整单元加入后重渲染；超预算则整单元记 budget 丢弃。"""
            nonlocal selected
            while pool:
                best_i = _pick(pool, use_tier)
                if best_i is None:
                    break
                u = pool.pop(best_i)
                trial = selected + u["members"]
                if estimate_tokens(_render(trial)) <= budget:
                    selected = trial
                else:
                    for m in u["members"]:
                        dropped.append({"id": m["id"], "reason": "budget"})

        # 两段选择：
        #   第一段 protected pass：相关的 verified core（truth=T 且 es=verified）与
        #   kind=constraint 单元先选（冲突组按单元整体进出），按 score 降序；
        #   第二段：其余单元按 score + relevance 分层贪心填充。
        protected = [u for u in candidates if _is_protected_unit(u, task_type)]
        protected_ids = {id(u) for u in protected}
        rest = [u for u in candidates if id(u) not in protected_ids]
        _run_pool(protected, use_tier=False)
        _run_pool(rest, use_tier=True)
        text = _render(selected)
    else:
        # 预算连空骨架都放不下：硬顶优先，输出空串；所有候选记 budget 丢弃
        text = ""
        for u in units:
            for m in u["members"]:
                dropped.append({"id": m["id"], "reason": "budget"})

    # 7) 汇总
    by = {r: [] for r in REGIONS}
    for e in selected:
        by[e["region"]].append(e)

    regions = {r: [e["id"] for e in by[r]] for r in REGIONS}
    included = {}
    for r in REGIONS:
        for e in by[r]:
            included[e["id"]] = r
    counts = {r: len(regions[r]) for r in REGIONS}
    tokens_by_region = {r: estimate_tokens(_region_block(r, by[r])) for r in REGIONS}
    dropped_sorted = sorted(dropped, key=lambda d: (d["id"], d["reason"]))
    deduped_sorted = {k: deduped[k] for k in sorted(deduped.keys())}

    return {
        "task_id": task_id,
        "task_type": task_type,
        "budget_tokens": budget,
        "used_tokens": estimate_tokens(text),
        "text": text,
        "regions": regions,
        "manifest": {
            "included": included,
            "dropped": dropped_sorted,
            "deduped": deduped_sorted,
            "counts": dict(counts),
            "tokens_by_region": tokens_by_region,
        },
        "counts": counts,
    }


__all__ = ["REGIONS", "REGION_HEADERS", "UNKNOWN_NOTE", "TASK_TYPES",
           "estimate_tokens", "compile_context", "compute_relevance"]
