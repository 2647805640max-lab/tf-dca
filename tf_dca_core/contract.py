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
import datetime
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

#: 2026-12-30 审计后收紧的枚举 / 约束
SENSITIVITY_LEVELS = ("public", "internal", "private", "secret")
PERMISSION_SCOPES = ("owner", "system", "public")
SOURCE_KINDS = ("file", "rules", "system", "kb", "memory", "web", "task",
                "handoff", "tool", "claim", "unknown")
TRUSTED_VERIFIERS = ("tf_dca_core.truth_check", "tf_dca_core.truth_gate",
                     "wb-workbench.regions")
VERIFICATION_REQUIRED = ("assertion_id", "status", "verifier", "source_hash",
                         "rules_version", "verified_at", "verification_version")
MAX_ID_LEN = 128


def _valid_iso(s):
    if not isinstance(s, str) or not s.strip():
        return False
    t = s.strip()
    if t.endswith("Z"):
        t = t[:-1] + "+00:00"
    try:
        datetime.datetime.fromisoformat(t)
        return True
    except Exception:
        try:
            datetime.datetime.strptime(t[:10], "%Y-%m-%d")
            return True
        except Exception:
            return False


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
    if isinstance(src, dict):
        s = dict(src)
    elif src:
        s = {"uri": str(src)}
    else:
        s = {"kind": "system"}
    if not s.get("kind"):
        s["kind"] = "file" if (s.get("uri") or s.get("path") or s.get("file")) else "system"
    d["source"] = s
    d["observed_at"] = (str(d.get("observed_at"))
                        if _valid_iso(d.get("observed_at")) else _now_iso())
    st = d.get("truth_status")
    d["truth_status"] = st if st in TRUTH_STATES else "U_UNCOVERED"
    # 2026-12-30：非 U 状态必须有核验记录；普通来路自报的 T/S/X/F 一律降级。
    if d["truth_status"] in ("T", "S", "X", "F") and not isinstance(d.get("verification_record"), dict):
        d["truth_status"] = "U_UNCOVERED"
        d["truth_reason"] = "缺少 verification_record，自报状态不被接受"
    for k, v in ITEM_DEFAULTS.items():
        if d.get(k) is None:
            d[k] = list(v) if isinstance(v, (list, dict)) else v
    if not (isinstance(d.get("permissions"), list) and d["permissions"]
            and all(p in PERMISSION_SCOPES for p in d["permissions"])) \
            or len(set(d["permissions"])) != len(d["permissions"]):
        d["permissions"] = ["owner"]
    if d.get("sensitivity") not in SENSITIVITY_LEVELS:
        d["sensitivity"] = "public"
    try:
        iv = int(d.get("version"))
        d["version"] = iv if iv > 0 and not isinstance(d.get("version"), bool) else 1
    except Exception:
        d["version"] = 1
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
    else:
        ptr = item["pointer"]
        if "file" in ptr and not isinstance(ptr.get("file"), str):
            errs.append("pointer.file must be str")
        if ptr.get("line") is not None and not (isinstance(ptr.get("line"), int)
                                                and not isinstance(ptr.get("line"), bool)
                                                and ptr.get("line") > 0):
            errs.append("pointer.line must be positive int")
        if ptr.get("data") is not None and not isinstance(ptr.get("data"), (str, dict)):
            errs.append("pointer.data must be str/dict")
    if not isinstance(item.get("source"), dict):
        errs.append("source must be dict")
    else:
        src = item["source"]
        if src:
            if src.get("kind") not in SOURCE_KINDS:
                errs.append("bad source.kind=%r" % (src.get("kind"),))
            for kk in ("uri", "path", "file"):
                if src.get(kk) is not None and not isinstance(src.get(kk), str):
                    errs.append("source.%s must be str" % kk)
            if src.get("kind") == "file" and not (src.get("uri") or src.get("path") or src.get("file")):
                errs.append("source.kind=file requires uri/path/file")
    if not isinstance(item.get("observed_at"), str):
        errs.append("observed_at must be str")
    elif not _valid_iso(item.get("observed_at")):
        errs.append("observed_at not ISO-8601")
    try:
        iv = int(item.get("version"))
        if isinstance(item.get("version"), bool) or iv <= 0:
            errs.append("version must be positive int")
    except Exception:
        errs.append("version not int-ish")
    perms = item.get("permissions")
    if not (isinstance(perms, list) and perms
            and all(isinstance(p, str) and p in PERMISSION_SCOPES for p in perms)
            and len(set(perms)) == len(perms)):
        errs.append("bad permissions=%r" % (perms,))
    if item.get("sensitivity") not in SENSITIVITY_LEVELS:
        errs.append("bad sensitivity=%r" % (item.get("sensitivity"),))
    _id = item.get("id")
    if isinstance(_id, str) and (len(_id) > MAX_ID_LEN or any(ch.isspace() for ch in _id)):
        errs.append("bad id (len<=%d, no whitespace)" % MAX_ID_LEN)
    # 非 U 状态必须有核验记录（形状校验；信任校验在 truth_gate.assess_candidate）
    if item.get("truth_status") in ("T", "S", "X", "F"):
        vr = item.get("verification_record")
        if not isinstance(vr, dict):
            errs.append("truth_status=%s without verification_record" % item.get("truth_status"))
        else:
            miss = [k for k in VERIFICATION_REQUIRED if k not in vr]
            if miss:
                errs.append("verification_record missing %s" % ",".join(miss))
            else:
                if vr.get("status") != item.get("truth_status"):
                    errs.append("verification_record.status != truth_status")
                if vr.get("verifier") not in TRUSTED_VERIFIERS:
                    errs.append("untrusted verifier=%r" % (vr.get("verifier"),))
                if str(vr.get("verification_version")) != "1.0":
                    errs.append("bad verification_version=%r" % (vr.get("verification_version"),))
                if not _valid_iso(vr.get("verified_at")):
                    errs.append("verification_record.verified_at not ISO-8601")
    return errs


def validate_items(items):
    """批量校验 → {n, bad, examples}（examples 最多 5 条）。"""
    bad, ex = 0, []
    seen = set()
    for it in items or []:
        e = validate_item(it)
        _id = (it or {}).get("id") if isinstance(it, dict) else None
        if _id in seen:
            e = list(e) + ["duplicate id=%r" % (_id,)]
        elif _id:
            seen.add(_id)
        if e:
            bad += 1
            if len(ex) < 5:
                ex.append({"id": (it or {}).get("id"), "errors": e[:4]})
    return {"n": len(items or []), "bad": bad, "examples": ex}
