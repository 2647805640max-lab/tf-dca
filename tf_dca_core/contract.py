# -*- coding: utf-8 -*-
"""TF-DCA 对外契约（单一事实源，2026-12-30）。

两件事，别再各自复制一份：

① **Truth State 契约** —— 9 个内态、到 4 个对外态（T/S/U/X）的映射、门控动作、真值因子。
② **Context Item 数据结构** —— 常驻条目（regions 产出）与召回候选（recall 产出）**同形**：
   必填/可选字段、`type`→`kind` 归一、`normalize_item()` / `validate_item()`。

用法：
    import contract as ct
    item = ct.normalize_item(raw)          # 补默认值 / 归一 kind
    errs = ct.validate_item(item)          # [] 表示合规
    ct.OUTWARD_STATE["U_STALE"]            # "U"
"""
import time

# ---------------------------------------------------------------- ① 真值态

TRUTH_STATES = ("T", "F", "X", "S", "U_NOREF", "U_UNPARSED",
                "U_UNCOVERED", "U_STALE", "U_TIMEOUT")

#: 9 内态 → 对外态（5 档：T / F / X / S / U），与宿主 truth_check.legacy_status 一致
OUTWARD_STATE = {
    "T": "T",
    "S": "S",
    "F": "F",
    "X": "X",
    "U_NOREF": "U",
    "U_UNPARSED": "U",
    "U_UNCOVERED": "U",
    "U_STALE": "U",
    "U_TIMEOUT": "U",
}
OUTWARD_STATES = ("T", "F", "X", "S", "U")

#: 每个内态的默认门控动作（active 模式才执行）
GATE_ACTIONS = {
    "T": "full_ok",
    "F": "demote_negated",
    "X": "conflict_current_plus_flag",
    "S": "mark_date_demote",
    "U_NOREF": "pointer_only",
    "U_UNPARSED": "original_with_flag",
    "U_UNCOVERED": "summary_with_flag",
    "U_STALE": "mark_date_demote",
    "U_TIMEOUT": "original_with_flag",
}

#: 打分用真值因子（可在 context.yaml scoring.truth_factors 覆盖）
DEFAULT_TRUTH_FACTORS = {
    "T": 1.0, "U_UNCOVERED": 0.8, "U_NOREF": 0.6, "S": 0.5, "U_STALE": 0.4,
    "U_UNPARSED": 0.9, "U_TIMEOUT": 0.7, "F": 0.15, "X": 0.5,
}


def outward(status):
    """内态 → 对外四档（未知值按 U 处理，不抛异常）。"""
    return OUTWARD_STATE.get(str(status or ""), "U")


# ---------------------------------------------------------------- ② Context Item

REGIONS = ("self_awareness", "user_profile", "workspace", "knowledge", "chat")

#: kind 的两种语义族：结构化（可绑命题，能判 T/F/X）与叙事（只做溯源，不判二值）
STRUCTURED_KINDS = ("claim", "rule", "structured", "holding", "tool_catalog")
NARRATIVE_KINDS = ("narrative", "handoff", "memory", "chunk")

#: regions 产出的 type → kind（老条目没有 kind，靠这张表补）
TYPE_TO_KIND = {
    "book": "narrative",
    "chunk": "narrative",
    "memory": "memory",
    "handoff": "handoff",
    "profile": "narrative",
    "fact": "structured",
    "holding": "holding",
    "constraint": "rule",
    "rule": "rule",
    "claim": "claim",
    "tool_catalog": "tool_catalog",
    "task": "narrative",
    "lesson": "narrative",
}

#: 常驻条目 / 候选共有的必填字段
REQUIRED_FIELDS = ("id", "region", "type", "title", "pointer", "source",
                   "observed_at", "truth_status", "version")
#: 必须有非空字符串值的（其余必填字段只要求「存在且非 None」，pointer/source 允许空 dict）
NONEMPTY_FIELDS = ("id", "region", "type", "title")
#: 可选字段（有默认值）
OPTIONAL_FIELDS = ("kind", "summary", "content", "score", "relevance_raw", "tags",
                   "sensitivity", "permissions", "pinned", "truth_reason",
                   "truth_factor", "gate_action", "bucket", "observed_by")

ITEM_DEFAULTS = {
    "summary": "",
    "content": "",
    "tags": [],
    "score": 1.0,
    "sensitivity": "public",
    "permissions": ["owner"],
    "pinned": False,
    "version": 1,
}


def _now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def kind_of(item):
    """取 kind：显式 kind 优先，否则由 type 推；推不出按 narrative。"""
    k = str(item.get("kind") or "").strip().lower()
    if k:
        return k
    t = str(item.get("type") or "").strip().lower()
    return TYPE_TO_KIND.get(t, "narrative")


def normalize_item(raw):
    """把任意来路的条目归一成契约形：补默认、派生 kind、保证 dict 字段存在。

    不抛异常；非 dict 输入返回 None。
    """
    if not isinstance(raw, dict):
        return None
    d = dict(raw)
    d["id"] = str(d.get("id") or "")
    d["region"] = str(d.get("region") or "workspace")
    d["type"] = str(d.get("type") or "note")
    d["title"] = str(d.get("title") or "")[:200]
    ptr = d.get("pointer")
    src = d.get("source")
    d["pointer"] = dict(ptr) if isinstance(ptr, dict) else ({"file": str(ptr)} if ptr else {})
    d["source"] = dict(src) if isinstance(src, dict) else ({"uri": str(src)} if src else {"kind": "system"})
    d["observed_at"] = str(d.get("observed_at") or _now_iso())
    st = d.get("truth_status")
    d["truth_status"] = st if st in TRUTH_STATES else "U_UNCOVERED"
    for k, v in ITEM_DEFAULTS.items():
        if d.get(k) is None:
            d[k] = list(v) if isinstance(v, (list, dict)) else v
    d["kind"] = kind_of(d)
    if not d.get("truth_reason"):
        d["truth_reason"] = ""
    return d


def validate_item(item):
    """返回错误列表（空 = 合规）。检查必填、枚举、字段类型。"""
    errs = []
    if not isinstance(item, dict):
        return ["not a dict"]
    for f in NONEMPTY_FIELDS:
        if not str(item.get(f) or "").strip():
            errs.append("missing %s" % f)
    for f in REQUIRED_FIELDS:
        if f in NONEMPTY_FIELDS:
            continue
        if f not in item or item.get(f) is None:
            errs.append("missing %s" % f)
    if item.get("truth_status") not in TRUTH_STATES:
        errs.append("bad truth_status=%r" % (item.get("truth_status"),))
    if item.get("region") and item["region"] not in REGIONS:
        errs.append("bad region=%r" % (item["region"],))
    k = item.get("kind")
    if k and k not in (STRUCTURED_KINDS + NARRATIVE_KINDS):
        errs.append("bad kind=%r" % (k,))
    if not isinstance(item.get("pointer"), dict):
        errs.append("pointer must be dict")
    if not isinstance(item.get("source"), dict):
        errs.append("source must be dict")
    if not isinstance(item.get("observed_at"), str):
        errs.append("observed_at must be str")
    try:
        int(item.get("version"))
    except Exception:
        errs.append("version not int-ish")
    return errs


def validate_items(items):
    """批量校验 → {n, bad, examples}（examples 最多 5 条）。"""
    bad, ex = 0, []
    for it in items or []:
        e = validate_item(it)
        if e:
            bad += 1
            if len(ex) < 5:
                ex.append({"id": (it or {}).get("id"), "errors": e[:4]})
    return {"n": len(items or []), "bad": bad, "examples": ex}
