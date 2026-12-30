# -*- coding: utf-8 -*-
"""TF-DCA 命题模型（2026-12-31）。

命题是**带原文与证据的结构化对象**（dict，JSON 可序列化），不是段落。
本模块只做结构归一 / 校验 / 同组键 / 数值区间比较；证据与时间判定在
assessment.py，NL 解析不在本层。契约见 docs/COMPILER-SPEC-20261231.md 第 1 节。

要点（含规格字面处的取舍，详见各函数 docstring）：
  · subject/predicate/scope 原值保留；大小写/空白规范化只进 key（lower+strip）。
  · 数值 object 用区间表示：eq=[v,v]；approx=[v-tol, v+tol]（tol 默认 0，绝对值）；
    gt=(v,∞)；ge=[v,∞)；lt=(-∞,v)；le=(-∞,v]；between=[low,high]；
    neq 无法用区间比较 → compare_values 返回 unknown，compare_props 归 compatible。
  · canonical_group = sha256(subject, predicate, scope, time_scope, conditions, unit)，
    不含 value/polarity；canonical_value = sha256(polarity, object, relation,
    tolerance, unit)。
  · 不同组 → unrelated（不是 unknown）。
  · 规格第 5 节「20% vs 20.1% 交叠=compatible」按字面区间实现：只有带容差使区间
    交叠时才是 compatible；两个 eq 点值 0.20 与 0.201 是 disjoint（见测试注释）。

用法：
    from tf_dca_core import proposition as pr
    p = pr.normalize_proposition(raw)      # 补默认、不改入参；非 dict 返回 None
    errs = pr.validate_proposition(p)      # 错误列表，空 = 合规
    pr.compare_props(a, b)                 # equivalent/contradicts/implies/...
"""
import copy
import datetime
import hashlib
import json
import math
import re

#: 规格第 1 节列出的命题字段（另：valid_from/valid_until 允许放顶层，原样透传）
PROPOSITION_FIELDS = ("id", "raw", "subject", "predicate", "object", "polarity",
                      "scope", "time_scope", "conditions", "evidence",
                      "assessment", "kind")

#: 命题顶层允许的时间字段（评估层用；normalize 不主动补，存在则保留）
TIME_FIELDS = ("valid_from", "valid_until")

KINDS = ("fact", "background", "constraint")
RELATIONS = ("eq", "approx", "gt", "ge", "lt", "le", "between", "neq")
RAW_FIELDS = ("text", "source_id", "locator", "content_hash")

_INF = float("inf")
_DATE_RE = re.compile(r"^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?(?:[T ].*)?$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ---------------------------------------------------------------- 小工具

def _is_num(v):
    """有限数值（bool 不算数值）。"""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(v)
    except (OverflowError, ValueError):
        return False


def _key_str(v):
    """进 key 用的规范化：lower+strip；None → 空串。"""
    if v is None:
        return ""
    return str(v).strip().lower()


def _norm_unit(u):
    """unit 规范化（仅用于比较/键）：strip+lower；缺省 → 空串。"""
    if u is None:
        return ""
    return str(u).strip().lower()


def _unit_of_obj(obj):
    if isinstance(obj, dict):
        return _norm_unit(obj.get("unit"))
    return ""


def _relation_of(obj):
    """取 relation：缺省 eq，规范化 strip+lower。标量按 eq。"""
    if not isinstance(obj, dict):
        return "eq"
    rel = obj.get("relation")
    if rel is None or (isinstance(rel, str) and not rel.strip()):
        return "eq"
    return str(rel).strip().lower()


def _polarity(prop):
    p = prop.get("polarity", True)
    return True if p is None else bool(p)


def _canon_num(v):
    """数值规范化：int/float 统一成 float，-0.0 → 0.0，bool 保持 bool。"""
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        try:
            f = float(v)
        except (OverflowError, ValueError):
            return str(v)
        if f == 0:
            f = 0.0
        return f
    return str(v)


def _canon_any(v):
    """JSON 规范化用：dict 键转 str、递归；数值统一；其余原样。"""
    if isinstance(v, dict):
        return {str(k): _canon_any(val) for k, val in sorted(v.items(),
                                                             key=lambda kv: str(kv[0]))}
    if isinstance(v, (list, tuple)):
        return [_canon_any(x) for x in v]
    if isinstance(v, (int, float)):
        return _canon_num(v)
    return v


def _hash_payload(payload):
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 时间

def _norm_bound(v, is_end):
    """单个时间端点规范化成 ISO 日期串。

    None/空串 → None；"YYYY" → 年首/年末；"YYYY-MM" → 月首/月末；
    "YYYY-MM-DD"（可带 T 时间）→ 当天；非法值原样返回，交给 validate 报错。
    """
    if v is None:
        return None
    if not isinstance(v, str):
        return v
    s = v.strip()
    if not s:
        return None
    m = _DATE_RE.match(s)
    if not m:
        return s
    y = int(m.group(1))
    mo = m.group(2)
    da = m.group(3)
    try:
        if mo is None:
            if is_end:
                return "%04d-12-31" % y
            return "%04d-01-01" % y
        mi = int(mo)
        if mi < 1 or mi > 12:
            return s
        if da is None:
            if is_end:
                nxt = datetime.date(y + (1 if mi == 12 else 0),
                                    1 if mi == 12 else mi + 1, 1)
                last = nxt - datetime.timedelta(days=1)
                return last.isoformat()
            return "%04d-%02d-01" % (y, mi)
        return datetime.date(y, mi, int(da)).isoformat()
    except ValueError:
        return s


def _norm_time_scope(ts):
    """time_scope → {"from": iso|None, "to": iso|None} 闭区间；非法原样保留。"""
    if ts is None:
        return {"from": None, "to": None}
    if isinstance(ts, str):
        s = ts.strip()
        if not s:
            return {"from": None, "to": None}
        return {"from": _norm_bound(s, False), "to": _norm_bound(s, True)}
    if isinstance(ts, dict):
        return {"from": _norm_bound(ts.get("from"), False),
                "to": _norm_bound(ts.get("to"), True)}
    return ts


def _is_iso_date(s):
    if not isinstance(s, str) or not _ISO_DATE_RE.match(s):
        return False
    try:
        datetime.date.fromisoformat(s)
        return True
    except ValueError:
        return False


# ---------------------------------------------------------------- 归一

def _norm_conditions(conds):
    """conditions：strip、去空、去重、排序（大小写不敏感）；非 list 原样保留。"""
    if not isinstance(conds, list):
        return conds
    out, seen = [], set()
    for c in conds:
        if isinstance(c, str):
            c = c.strip()
            if not c:
                continue
            k = ("s", c.lower())
        else:
            k = ("o", repr(c))          # 非法项保留，交给 validate 报错
        if k in seen:
            continue
        seen.add(k)
        out.append(c)
    out.sort(key=lambda c: (0, c.lower()) if isinstance(c, str) else (1, repr(c)))
    return out


def _norm_object(obj):
    """object 的 dict 形态补默认：relation 缺省 eq；approx 的 tolerance 缺省 0；
    between 缺 low 时用 value 顶替。标量原样返回；不修改入参。"""
    if not isinstance(obj, dict):
        return obj
    o = copy.deepcopy(obj)
    rel = o.get("relation")
    if rel is None or (isinstance(rel, str) and not rel.strip()):
        o["relation"] = "eq"
        rel = "eq"
    r = str(rel).strip().lower()
    if r == "approx":
        if o.get("tolerance") is None:
            o["tolerance"] = 0
    elif r == "between":
        if "low" not in o and "value" in o:
            o["low"] = o.get("value")
    return o


def _norm_raw(raw):
    empty = {"text": "", "source_id": "", "locator": "", "content_hash": None}
    if isinstance(raw, dict):
        rd = copy.deepcopy(raw)
        for k, v in empty.items():
            if k not in rd:
                rd[k] = v
        return rd
    if isinstance(raw, str):
        rd = dict(empty)
        rd["text"] = raw
        return rd
    if raw is None:
        return dict(empty)
    return raw                      # 非法类型原样保留，validate 报 missing raw


def normalize_proposition(raw):
    """补默认、不改入参；非 dict 返回 None。

    归一后保证这些键存在：PROPOSITION_FIELDS 全部（id/raw/subject/predicate/
    object/polarity/scope/time_scope/conditions/evidence/assessment/kind）。
    subject/predicate/scope 的值不 lowercase（原值保留；lower+strip 只用于 key）。
    time_scope 缺省 → {"from": None, "to": None}；scope 空 → "*"。
    valid_from/valid_until 等额外顶层字段原样保留（不主动补）。
    """
    if not isinstance(raw, dict):
        return None
    src = copy.deepcopy(raw)

    d = {}
    d["id"] = src.get("id") if isinstance(src.get("id"), str) else (
        "" if src.get("id") is None else str(src.get("id")))
    d["raw"] = _norm_raw(src.get("raw"))

    subj = src.get("subject")
    d["subject"] = "" if subj is None else subj
    pred = src.get("predicate")
    d["predicate"] = "" if pred is None else pred
    scope = src.get("scope")
    if scope is None or (isinstance(scope, str) and not scope.strip()):
        scope = "*"
    d["scope"] = scope

    d["object"] = _norm_object(src.get("object"))

    pol = src.get("polarity")
    d["polarity"] = True if pol is None else pol

    d["time_scope"] = _norm_time_scope(src.get("time_scope"))

    conds = src.get("conditions")
    d["conditions"] = [] if conds is None else _norm_conditions(conds)

    ev = src.get("evidence")
    d["evidence"] = [] if ev is None else (ev if isinstance(ev, list) else ev)

    asmt = src.get("assessment")
    d["assessment"] = {} if asmt is None else (asmt if isinstance(asmt, dict) else asmt)

    kind = src.get("kind")
    d["kind"] = "fact" if (kind is None or (isinstance(kind, str) and not kind.strip())) else kind

    for k, v in src.items():            # 未知字段 / valid_from / valid_until 等透传
        if k not in d:
            d[k] = v
    return d


# ---------------------------------------------------------------- 校验

def _validate_object(o):
    errs = []
    rel = _relation_of(o)
    if rel not in RELATIONS:
        return ["bad relation=%r" % (o.get("relation"),)]
    if "unit" in o and o.get("unit") is not None and not isinstance(o.get("unit"), str):
        errs.append("object.unit must be str")
    if rel == "between":
        low = o.get("low", o.get("value"))
        high = o.get("high")
        if not _is_num(low):
            errs.append("between requires numeric low")
        if not _is_num(high):
            errs.append("between requires numeric high")
        if _is_num(low) and _is_num(high) and low > high:
            errs.append("between low > high")
    elif rel == "approx":
        if not _is_num(o.get("value")):
            errs.append("approx requires numeric value")
        t = o.get("tolerance", 0)
        t = 0 if t is None else t
        if not _is_num(t) or t < 0:
            errs.append("approx tolerance must be non-negative number")
    elif rel in ("gt", "ge", "lt", "le"):
        if not _is_num(o.get("value")):
            errs.append("%s requires numeric value" % rel)
    else:                                # eq / neq
        v = o.get("value")
        if v is None or isinstance(v, (dict, list)):
            errs.append("%s requires scalar value" % rel)
        elif not (isinstance(v, (str, bool)) or _is_num(v)):
            errs.append("%s value must be scalar" % rel)
    return errs


def validate_proposition(p):
    """返回错误列表（空 = 合规）。校验前先取 normalize 视图（不改入参）。

    关键规则：无 raw.text（非空字符串）一律不通过；subject/predicate/scope 必须
    是非空字符串（scope 空在归一后是 "*"）；kind/relation 在枚举内；approx 的
    tolerance 非负；between 需要数值 low/high 且 low<=high；时间端点须为 ISO 日期。
    """
    if not isinstance(p, dict):
        return ["not a dict"]
    d = normalize_proposition(p)
    errs = []

    raw = d.get("raw")
    if not isinstance(raw, dict):
        errs.append("missing raw")
    else:
        text = raw.get("text")
        if not isinstance(text, str) or not text.strip():
            errs.append("missing raw.text")

    for f in ("subject", "predicate"):
        v = d.get(f)
        if not isinstance(v, str) or not v.strip():
            errs.append("missing or non-string %s" % f)
    sc = d.get("scope")
    if not isinstance(sc, str) or not sc.strip():
        errs.append("missing or non-string scope")

    if not isinstance(d.get("polarity"), bool):
        errs.append("polarity must be bool")

    obj = d.get("object")
    if obj is None:
        pass                             # object 不是规格列出的必填项
    elif isinstance(obj, (str, bool)) or _is_num(obj):
        pass
    elif isinstance(obj, dict):
        errs.extend(_validate_object(obj))
    else:
        errs.append("object must be scalar or dict")

    ts = d.get("time_scope")
    if ts is not None:
        if not isinstance(ts, dict):
            errs.append("time_scope must be dict/str/None")
        else:
            for k in ("from", "to"):
                v = ts.get(k)
                if v is not None and not _is_iso_date(v):
                    errs.append("bad time_scope.%s=%r" % (k, v))
            f, t = ts.get("from"), ts.get("to")
            if _is_iso_date(f) and _is_iso_date(t) and f > t:
                errs.append("time_scope from > to")

    conds = d.get("conditions")
    if not isinstance(conds, list) or any(not isinstance(c, str) for c in conds):
        errs.append("conditions must be list[str]")
    if not isinstance(d.get("evidence"), list):
        errs.append("evidence must be list")
    if not isinstance(d.get("assessment"), dict):
        errs.append("assessment must be dict")
    if d.get("kind") not in KINDS:
        errs.append("bad kind=%r" % (d.get("kind"),))
    return errs


# ---------------------------------------------------------------- 同组 / 值键

def _group_payload(prop):
    ts = _norm_time_scope(prop.get("time_scope"))
    if isinstance(ts, dict):
        ts_payload = {"from": ts.get("from"), "to": ts.get("to")}
    else:
        ts_payload = {"from": None, "to": None}
    conds_in = prop.get("conditions")
    conds = []
    if isinstance(conds_in, list):
        conds = sorted(set(_key_str(c) for c in conds_in
                           if isinstance(c, str) and c.strip()))
    scope = _key_str(prop.get("scope")) or "*"
    obj = prop.get("object")
    unit = _unit_of_obj(obj)
    return {
        "subject": _key_str(prop.get("subject")),
        "predicate": _key_str(prop.get("predicate")),
        "scope": scope,
        "time_scope": ts_payload,
        "conditions": conds,
        "unit": unit,
    }


def canonical_group(prop):
    """同组键：sha256(规范化 JSON of subject, predicate, scope, time_scope,
    conditions, unit)。**不含 value/polarity**。非 dict 返回空串。"""
    if not isinstance(prop, dict):
        return ""
    return _hash_payload(_group_payload(prop))


def canonical_value(prop):
    """值键：sha256(规范化 JSON of polarity, object, relation, tolerance, unit)。

    object 部分 = object 去掉 relation/tolerance/unit 后的其余键（标量即本身）；
    tolerance 只对 approx 生效（其它 relation 记 0）；数值统一成 float。
    非 dict 返回空串。
    """
    if not isinstance(prop, dict):
        return ""
    obj = _norm_object(prop.get("object"))
    rel = _relation_of(obj)
    unit = _unit_of_obj(obj)
    if isinstance(obj, dict):
        obj_part = {k: _canon_any(v) for k, v in obj.items()
                    if k not in ("relation", "tolerance", "unit")}
    else:
        obj_part = _canon_any(obj)
    if rel == "approx":
        tol = obj.get("tolerance", 0) if isinstance(obj, dict) else 0
        tol = 0 if tol is None else tol
    else:
        tol = 0
    payload = {
        "polarity": _polarity(prop),
        "object": obj_part,
        "relation": rel,
        "tolerance": _canon_any(tol),
        "unit": unit,
    }
    return _hash_payload(payload)


def same_group(a, b):
    """两个命题是否同组（同 subject/predicate/scope/time_scope/conditions/unit）。"""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    return canonical_group(a) == canonical_group(b)


# ---------------------------------------------------------------- 数值区间

def _bounds_of_object(obj):
    """返回带开闭的区间 (lo, lo_open, hi, hi_open)；无法用区间表示 → None。

    neq / 非数值 / between 不完整 / 非法 relation 都返回 None。
    """
    obj = _norm_object(obj)
    if isinstance(obj, dict):
        rel = _relation_of(obj)
        if rel not in RELATIONS or rel == "neq":
            return None
        if rel == "between":
            low = obj.get("low", obj.get("value"))
            high = obj.get("high")
            if not (_is_num(low) and _is_num(high)):
                return None
            lo, hi = float(low), float(high)
            if lo > hi:
                return None
            return (lo, False, hi, False)
        v = obj.get("value")
        if not _is_num(v):
            return None
        v = float(v)
        if rel == "eq":
            return (v, False, v, False)
        if rel == "approx":
            t = obj.get("tolerance", 0)
            t = 0 if t is None else t
            if not _is_num(t) or t < 0:
                return None
            t = float(t)
            return (v - t, False, v + t, False)
        if rel == "gt":
            return (v, True, _INF, True)
        if rel == "ge":
            return (v, False, _INF, True)
        if rel == "lt":
            return (-_INF, True, v, True)
        if rel == "le":
            return (-_INF, True, v, False)
        return None
    if _is_num(obj):
        v = float(obj)
        return (v, False, v, False)
    return None


def _obj_of(x):
    """compare_values 的入参可以是命题（dict 且带 "object"）或 object 本身。"""
    if isinstance(x, dict) and "object" in x:
        return x.get("object")
    return x


def object_interval(prop):
    """数值区间 (lo, hi)；非数值 / neq / between 不完整 / 非 dict → None。

    注意：返回的二元组不带开闭信息（gt 与 ge 都返回 (v, inf)）；开闭只在
    compare_values 内部分辨（gt 20 vs eq 20 判 disjoint）。
    """
    if not isinstance(prop, dict):
        return None
    b = _bounds_of_object(prop.get("object"))
    if b is None:
        return None
    return (b[0], b[2])


def _intersects(x, y):
    """两个带开闭区间是否交叠（x=(lo,lo_open,hi,hi_open)）。"""
    if x[0] > y[0]:
        lo, lo_open = x[0], x[1]
    elif y[0] > x[0]:
        lo, lo_open = y[0], y[1]
    else:
        lo, lo_open = x[0], (x[1] or y[1])
    if x[2] < y[2]:
        hi, hi_open = x[2], x[3]
    elif y[2] < x[2]:
        hi, hi_open = y[2], y[3]
    else:
        hi, hi_open = x[2], (x[3] or y[3])
    if lo < hi:
        return True
    if lo > hi:
        return False
    return (not lo_open) and (not hi_open)


def _subset(a, b):
    """带开闭区间 a ⊆ b。"""
    if a[0] < b[0]:
        return False
    if a[0] == b[0] and (not a[1]) and b[1]:
        return False
    if a[2] > b[2]:
        return False
    if a[2] == b[2] and (not a[3]) and b[3]:
        return False
    return True


def _plain_scalar(obj):
    """非数值标量的可比表示：("bool", v) / ("str", v)；其它 → None。"""
    if isinstance(obj, bool):
        return ("bool", obj)
    if isinstance(obj, str):
        return ("str", obj)
    if isinstance(obj, dict) and _relation_of(obj) == "eq":
        v = obj.get("value")
        if isinstance(v, bool):
            return ("bool", v)
        if isinstance(v, str):
            return ("str", v)
    return None


def compare_values(a, b):
    """比较两个值：equal / compatible / disjoint / unknown。

    a、b 可以是命题（带 "object" 的 dict）或 object 本身（标量 / dict）。
      · 数值区间：完全相同 → equal；交叠 → compatible；不交叠 → disjoint。
      · 非数值标量（str/bool，或 relation=eq 的字符串值）：同型同值 → equal，
        同型不同值 → disjoint，类型不同 → unknown。
      · neq、无法表示的 object、单位不一致（含一边有 unit 一边没有）→ unknown。
    取舍：eq 是严格点值（tol 默认 0），不带隐含精度容差；点 0.20 与 0.201
    是 disjoint，只有 approx/显式 tolerance 使区间交叠时才 compatible。
    """
    oa, ob = _obj_of(a), _obj_of(b)
    # 单位一致性：一边有 unit 一边没有、或两个 unit 不同 → 不可比
    if _unit_of_obj(oa) != _unit_of_obj(ob):
        return "unknown"
    ia, ib = _bounds_of_object(oa), _bounds_of_object(ob)
    if ia is not None and ib is not None:
        if ia == ib:
            return "equal"
        if _intersects(ia, ib):
            return "compatible"
        return "disjoint"
    sa, sb = _plain_scalar(oa), _plain_scalar(ob)
    if sa is not None and sb is not None:
        if sa[0] != sb[0]:
            return "unknown"
        return "equal" if sa[1] == sb[1] else "disjoint"
    return "unknown"


def compare_props(a, b):
    """命题关系：equivalent / contradicts / implies / implied_by / compatible / unrelated。

    语义（规格第 1 节）：
      · 不同组 → unrelated（不是 unknown）；任一方非 dict 也按 unrelated。
      · 同组、极性相反 → contradicts（同值不同值都算）。
      · 同组、极性相同：
          equal → equivalent；disjoint → contradicts；
          compatible 且数值区间严格包含（a⊂b → implies；b⊂a → implied_by）；
          其余 → compatible（含 neq/unknown）。
      · 条件/时间/范围不同 = 不同组 = unrelated（实现里未做跨组条件蕴含）。
    """
    if not isinstance(a, dict) or not isinstance(b, dict):
        return "unrelated"
    if canonical_group(a) != canonical_group(b):
        return "unrelated"
    if _polarity(a) != _polarity(b):
        return "contradicts"
    cv = compare_values(a, b)
    if cv == "equal":
        return "equivalent"
    if cv == "disjoint":
        return "contradicts"
    if cv == "compatible":
        ia, ib = _bounds_of_object(a.get("object")), _bounds_of_object(b.get("object"))
        if ia is not None and ib is not None and ia != ib:
            if _subset(ia, ib):
                return "implies"
            if _subset(ib, ia):
                return "implied_by"
        return "compatible"
    return "compatible"                  # unknown（neq / 不可比）→ compatible


__all__ = ["PROPOSITION_FIELDS", "TIME_FIELDS", "KINDS", "RELATIONS",
           "normalize_proposition", "validate_proposition", "canonical_group",
           "canonical_value", "same_group", "object_interval", "compare_values",
           "compare_props"]
