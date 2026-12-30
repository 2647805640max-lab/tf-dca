# -*- coding: utf-8 -*-
"""TF-DCA 评估层：证据状态 / 时间状态 / 九态投影（2026-12-31）。

契约见 docs/COMPILER-SPEC-20261231.md 第 3 节（接口名固定）：
    EVIDENCE_STATUSES
    assess(prop, *, as_of=None, require_trusted=True) -> dict
    assess_many(props, *, as_of=None) -> list[dict]
    evidence_status(evidence, *, as_of=None, require_trusted=True) -> str
    temporal_status(prop, *, as_of=None) -> str
    derive_legacy(assessment, prop) -> str

核心纪律（规格第 3 节）：
  · 只有 `trusted is True` 且 `verification == "verified"` 才算已核验证据；
    trusted 缺省 = False（普通候选不可自授信）。`require_trusted=False` 仅测试用。
  · 仅已核验支持 → evidence_status="verified" → truth_status T；仅未核验支持 →
    "supported" → U_UNCOVERED（未核验支持不得冒充 T）；只有反对 → "opposed"；
    有支持也有反对 → "conflicted" → X；空 evidence → "unknown" → U_NOREF；
    有 evidence 但无一条可用（无 source/locator / stance 非法 / 只有 failed /
    timeout / unparsed）→ "unverifiable" → U_NOREF；已核验且过期 → S。
  · 时间只看命题自身的 time_scope / 顶层 valid_from / valid_until，与 as_of 比较：
    as_of < from → future；as_of > until → expired；有合法日期且未过期 → current；
    无合法日期 → unknown。as_of 给了就冻结使用，绝不读真实 now。

规格歧义处按字面实现，选择在此列明（测试逐条锁定）：
  1. 「有 evidence 但全部无 source_id 且无 locator → unverifiable」：无来源（或带
     no_source 标记）的证据一律不参与支持/反对计数；只要还有可用证据，其余无来源
     证据被忽略。source 只认非空字符串 source_id 或 locator。
  2. trusted 缺省 / trusted=False 但自报 verification=="verified" 的证据：不算已核验
     → 若它 stance=supports 且有来源，则是「未核验支持」→ supported/U_UNCOVERED；
     不是 unverifiable。只有 verification 为 failed/timeout/unparsed 或 stance
     非法/非 dict 才不参与计数。
  3. verification_status 只由可用证据产生：必须有来源、合法 stance、且不属于
     failed/timeout/unparsed；无来源或非法 stance 的自报 verified 不得影响它。
  4. 旧九态规则 1「任一 evidence verification in ("timeout",) → U_TIMEOUT」优先于
     其它所有规则，且不要求 source/trusted；timeout 先于 unparsed。verification
     = "failed" 不在规则 1 里，只会让 verification_status=failed。
  5. evidence 自身的 valid_from/valid_until/observed_at 不参与 evidence_status
     （规格未列证据级时效规则）；evidence_status 的 as_of 参数只为接口兼容保留。
  6. 已核验支持且 temporal_status=="future" 时规格未要求降级 → 仍按规则 5 给 T；
     只有 "expired" 才降 S。无日期 → temporal_status="unknown"，verified 仍 → T
     （规格第 3 节时间行明写「无日期 → unknown」）。
  7. 多组时间约束取交：起点取最大 from，终点取最小 until；起点>终点时按规则顺序
     先判 future（as_of < from）再判 expired。
  8. logical_relation 聚合：一对 compare_props(a,b)="implies" 时，a 记 "implies"、
     b 记 "implied_by"（其余逐字照抄）；跨组记 "unrelated"；单个无对照保持
     "unknown"。一条命题对多个对照时按优先级取最强者：
     contradicts > implies > implied_by > equivalent > compatible > unrelated
     （有 contradicts 必为 contradicts，多条冲突都标 contradicts）。
  9. 返回的 assessment 额外带 "as_of"（本次冻结使用的 ISO 日期），便于审计与
     derive_legacy 回退；why 为中文说明列表。
"""
import copy
import datetime
import re

from .proposition import compare_props, normalize_proposition

#: 规格第 3 节枚举（evidence_status 返回其中一枚；insufficient 保留但当前不产出）
EVIDENCE_STATUSES = ("verified", "supported", "opposed", "conflicted",
                     "insufficient", "unknown", "unverifiable")

_SUPPORTS = "supports"
_OPPOSES = "opposes"
_STANCES = (_SUPPORTS, _OPPOSES)
_FAILED_VERIFICATIONS = ("failed", "timeout", "unparsed")
#: evidence_status 的取值（证据状态只用这些；insufficient 目前没有规则会产出）
_REL_PRIORITY = ("contradicts", "implies", "implied_by", "equivalent",
                 "compatible", "unrelated")
_PAIR_FLIP = {"contradicts": "contradicts", "equivalent": "equivalent",
              "implies": "implied_by", "implied_by": "implies",
              "compatible": "compatible", "unrelated": "unrelated"}

_DATE_RE = re.compile(r"^(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?(?:[T ].*)?$")


# ---------------------------------------------------------------- 小工具

def _text(v):
    """非空字符串（strip 后）→ 返回值；否则 ""。"""
    if isinstance(v, str) and v.strip():
        return v.strip()
    return ""


def _date_bound(v, is_end):
    """单个时间端点 → datetime.date；非法/缺失 → None。

    语义与 proposition._norm_bound 一致："YYYY" → 年首/年末；"YYYY-MM" →
    月首/月末；"YYYY-MM-DD"（可带 T 时间）→ 当天；非法日期（如 02-30）→ None。
    """
    if v is None:
        return None
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not s:
        return None
    m = _DATE_RE.match(s)
    if not m:
        return None
    y = int(m.group(1))
    mo, da = m.group(2), m.group(3)
    try:
        if mo is None:
            return datetime.date(y, 12 if is_end else 1, 31 if is_end else 1)
        mi = int(mo)
        if mi < 1 or mi > 12:
            return None
        if da is None:
            if is_end:
                nxt = datetime.date(y + (1 if mi == 12 else 0),
                                    1 if mi == 12 else mi + 1, 1)
                return nxt - datetime.timedelta(days=1)
            return datetime.date(y, mi, 1)
        return datetime.date(y, mi, int(da))
    except ValueError:
        return None


def _parse_as_of(as_of):
    """as_of → datetime.date；None → 今天（调用方每次只算一次并冻结）。"""
    if as_of is None:
        return datetime.date.today()
    if isinstance(as_of, datetime.datetime):
        return as_of.date()
    if isinstance(as_of, datetime.date):
        return as_of
    if isinstance(as_of, str):
        s = as_of.strip()
        if s and _DATE_RE.match(s):
            d = _date_bound(s, False)
            if d is not None:
                return d
    raise ValueError("bad as_of: %r (expect ISO date like '2026-12-30')"
                     % (as_of,))


def _date_bounds(prop):
    """命题的时间区间 (start, until)，各为 date|None。

    综合 time_scope.from、time_scope.to、顶层 valid_from、valid_until：
    起点取最大 from，终点取最小 until；非法/缺失端点忽略。
    """
    starts, ends = [], []
    ts = prop.get("time_scope") if isinstance(prop, dict) else None
    if ts is not None:
        # 复用 proposition 对 time_scope（dict / "2026" / "2026-12"）的规范化
        nts = normalize_proposition({"time_scope": ts}).get("time_scope")
        if isinstance(nts, dict):
            f = _date_bound(nts.get("from"), False)
            t = _date_bound(nts.get("to"), True)
            if f is not None:
                starts.append(f)
            if t is not None:
                ends.append(t)
    if isinstance(prop, dict):
        f = _date_bound(prop.get("valid_from"), False)
        t = _date_bound(prop.get("valid_until"), True)
        if f is not None:
            starts.append(f)
        if t is not None:
            ends.append(t)
    return (max(starts) if starts else None, min(ends) if ends else None)


# ---------------------------------------------------------------- 证据

def _has_source(ev):
    """证据是否有可追溯来源：非空 source_id 或 locator；no_source 标记 → 无。"""
    if ev.get("no_source"):
        return False
    return bool(_text(ev.get("source_id")) or _text(ev.get("locator")))


def _is_verified(ev, ver, require_trusted):
    """该证据是否算已核验：verification=="verified" 且 trusted is True。"""
    if ver != "verified":
        return False
    if require_trusted:
        return ev.get("trusted") is True
    return True


def _scan(evidence, require_trusted=True):
    """逐条分类证据，返回计数（evidence_status / verification_status 共用）。"""
    info = {
        "total": 0,           # 列表项总数（含非法项）
        "usable": 0,          # 可用于支持/反对计数：有来源 + stance 合法 + 非失败
        "no_source": 0,       # 无 source_id 且无 locator
        "invalid": 0,         # 非 dict / stance 非法
        "supports": 0, "opposes": 0,
        "verified_supports": 0, "verified_opposes": 0,
        "failed": 0, "timeout": 0, "unparsed": 0,
        "any_trusted_verified": False,   # 任一 trusted+verified（verification_status 口径）
    }
    if not isinstance(evidence, list):
        return info
    for ev in evidence:
        info["total"] += 1
        if not isinstance(ev, dict):
            info["invalid"] += 1
            continue
        ver = _text(ev.get("verification")).lower()
        if ver == "timeout":
            info["timeout"] += 1
        elif ver == "unparsed":
            info["unparsed"] += 1
        elif ver == "failed":
            info["failed"] += 1
        if not _has_source(ev):
            info["no_source"] += 1
            continue
        stance = _text(ev.get("stance")).lower()
        if stance not in _STANCES:
            info["invalid"] += 1
            continue
        if ver in _FAILED_VERIFICATIONS:
            continue                     # 失败/超时/未解析：不作为支持或反对
        info["usable"] += 1
        verified = _is_verified(ev, ver, require_trusted)
        # 只有来源、stance 均有效且未失败的证据，才有资格影响核验状态。
        # 无来源/非法方向的自报 verified 不能给另一条未核验证据“借用”核验资格。
        if verified:
            info["any_trusted_verified"] = True
        if stance == _SUPPORTS:
            info["supports"] += 1
            if verified:
                info["verified_supports"] += 1
        else:
            info["opposes"] += 1
            if verified:
                info["verified_opposes"] += 1
    return info


def _verification_status(info):
    """verified > failed > timeout > unparsed > unverified（规格第 3 节）。"""
    if info["any_trusted_verified"]:
        return "verified"
    if info["failed"]:
        return "failed"
    if info["timeout"]:
        return "timeout"
    if info["unparsed"]:
        return "unparsed"
    return "unverified"


def evidence_status(evidence, *, as_of=None, require_trusted=True):
    """证据列表 → EVIDENCE_STATUSES 之一（规则见规格第 3 节与模块 docstring）。

    空列表/非列表 → "unknown"；有项但无一条可用 → "unverifiable"；
    支持与反对并存（含未核验）→ "conflicted"；仅支持：有已核验支持 → "verified"，
    否则 "supported"；仅反对 → "opposed"。
    注意：as_of 不参与本判定（证据自身日期不参与，见 docstring 第 5 条）。
    """
    info = _scan(evidence, require_trusted=require_trusted)
    if info["total"] == 0:
        return "unknown"
    if info["usable"] == 0:
        return "unverifiable"
    if info["supports"] and info["opposes"]:
        return "conflicted"
    if info["verified_supports"] and info["verified_opposes"]:
        return "conflicted"              # 已被上一行覆盖，显式保留便于读
    if info["supports"]:
        return "verified" if info["verified_supports"] else "supported"
    if info["opposes"]:
        return "opposed"
    return "unverifiable"


# ---------------------------------------------------------------- 时间

def temporal_status(prop, *, as_of=None):
    """命题时间状态：current | expired | future | unknown（规格第 3 节）。

    as_of 缺省 = 今天；给了就冻结使用。时间区间综合 time_scope 与顶层
    valid_from/valid_until；无任何合法日期 → unknown。
    """
    if not isinstance(prop, dict):
        raise TypeError("prop must be a dict")
    as_of_date = _parse_as_of(as_of)
    start, until = _date_bounds(prop)
    if start is not None and as_of_date < start:
        return "future"
    if until is not None and as_of_date > until:
        return "expired"
    if start is not None or until is not None:
        return "current"
    return "unknown"


# ---------------------------------------------------------------- 九态投影

def derive_legacy(assessment, prop):
    """assessment + 命题 → 旧九态 truth_status（不新增枚举，规格第 3 节规则 1–7）。

    规则顺序：任一 timeout → U_TIMEOUT；任一 unparsed → U_UNPARSED；
    conflicted → X；unknown/unverifiable → U_NOREF；verified 且 expired → S；
    verified → T；opposed 且 verification_status=="verified" → F；
    其余（supported / 未核验 opposed 等）→ U_UNCOVERED。
    assessment 缺少 evidence_status / verification_status / temporal_status 时，
    用同模块函数按默认口径回退（derive_legacy 不修改入参）。
    """
    a = assessment if isinstance(assessment, dict) else {}
    p = prop if isinstance(prop, dict) else {}
    ev = p.get("evidence") if isinstance(p.get("evidence"), list) else []

    verifs = set()
    for item in ev:
        if isinstance(item, dict):
            v = _text(item.get("verification")).lower()
            if v:
                verifs.add(v)
    if "timeout" in verifs:              # 规则 1（timeout 先于 unparsed）
        return "U_TIMEOUT"
    if "unparsed" in verifs:
        return "U_UNPARSED"

    es = a.get("evidence_status")
    if es is None:
        es = evidence_status(ev)
    # 对 F 必须使用本次从原始 evidence 得到的“已核验反对”计数。
    # 不允许调用方提供的全局 verification_status 被未核验 opposed 借用。
    scan_info = _scan(ev)
    vs = a.get("verification_status")
    if vs is None:
        vs = _verification_status(scan_info)
    ts = a.get("temporal_status")
    if ts is None:
        ts = temporal_status(p, as_of=a.get("as_of"))

    if es == "conflicted":               # 规则 2
        return "X"
    if es in ("unknown", "unverifiable"):  # 规则 3
        return "U_NOREF"
    if es == "verified" and ts == "expired":  # 规则 4
        return "S"
    if es == "verified":                 # 规则 5
        return "T"
    if es == "opposed" and scan_info["verified_opposes"] > 0:  # 规则 6
        return "F"
    return "U_UNCOVERED"                 # 规则 7（supported / 未核验 opposed / 其它）


# ---------------------------------------------------------------- 评估

def assess(prop, *, as_of=None, require_trusted=True):
    """评估单条命题，返回深拷贝：填 prop["assessment"] 与顶层 truth_status。

    assessment 字段：logical_relation（默认 "unknown"）、evidence_status、
    verification_status、temporal_status、truth_status、why、as_of（审计用）。
    不修改入参。
    """
    if not isinstance(prop, dict):
        raise TypeError("prop must be a dict")
    p = copy.deepcopy(prop)
    as_of_date = _parse_as_of(as_of)     # 只读一次：本次评估内冻结
    as_of_iso = as_of_date.isoformat()

    ev = p.get("evidence") if isinstance(p.get("evidence"), list) else []
    info = _scan(ev, require_trusted=require_trusted)
    es = evidence_status(ev, as_of=as_of_date, require_trusted=require_trusted)
    vs = _verification_status(info)
    ts = temporal_status(p, as_of=as_of_date)
    start, until = _date_bounds(p)

    why = []
    why.append(
        "证据：共 %d 条，可用 %d 条（已核验支持 %d、未核验支持 %d、已核验反对 %d、"
        "未核验反对 %d），无来源 %d、无效 %d、failed %d、timeout %d、unparsed %d"
        " → evidence_status=%s"
        % (info["total"], info["usable"],
           info["verified_supports"], info["supports"] - info["verified_supports"],
           info["verified_opposes"], info["opposes"] - info["verified_opposes"],
           info["no_source"], info["invalid"], info["failed"], info["timeout"],
           info["unparsed"], es))
    why.append(
        "已核验口径：trusted is True 且 verification=='verified'（require_trusted=%s）"
        " → verification_status=%s" % (bool(require_trusted), vs))
    why.append(
        "时间：as_of=%s，起点=%s，终点=%s → temporal_status=%s"
        % (as_of_iso, start.isoformat() if start else "无",
           until.isoformat() if until else "无", ts))

    a = {
        "logical_relation": "unknown",
        "evidence_status": es,
        "verification_status": vs,
        "temporal_status": ts,
        "truth_status": None,
        "why": why,
    }
    legacy = derive_legacy(a, p)
    a["truth_status"] = legacy
    a["as_of"] = as_of_iso
    why.append("旧九态投影：evidence_status=%s、verification_status=%s、"
               "temporal_status=%s → truth_status=%s" % (es, vs, ts, legacy))
    why.append("逻辑关系：unknown（单条无对照；assess_many 会回填同组两两关系）")

    p["assessment"] = a
    p["truth_status"] = legacy         # 顶层也写，便于旧代码读
    return p


def assess_many(props, *, as_of=None):
    """逐条 assess，再在同组内两两 compare_props 回填 logical_relation。

    映射：一对 (i, j) 的 compare_props(i, j) 结果 rel；i 记 rel、j 记反向
    （implies ↔ implied_by，其余不变）。跨组 → 双方 "unrelated"。
    一条命题对多个对照时按 _REL_PRIORITY 取最强者（contradicts 最高）。
    单个命题无对照 → 保持 "unknown"。不修改入参（每条都 deepcopy）。
    """
    if props is None:
        raise TypeError("props must be an iterable of dicts")
    items = list(props)
    out = [assess(p, as_of=as_of) for p in items]
    n = len(out)

    pairs = [dict() for _ in range(n)]   # per[i][relation] = [对照下标...]
    for i in range(n):
        for j in range(i + 1, n):
            rel = compare_props(items[i], items[j])
            if rel not in _PAIR_FLIP:
                rel = "compatible"       # compare_props 不会返回别的；防御
            pairs[i].setdefault(rel, []).append(j)
            pairs[j].setdefault(_PAIR_FLIP[rel], []).append(i)

    for i, a in enumerate(out):
        rels = pairs[i]
        chosen = None
        for r in _REL_PRIORITY:
            if r in rels:
                chosen = r
                break
        if chosen is None:               # 单个命题：无对照
            continue
        a["assessment"]["logical_relation"] = chosen
        peers = sorted(rels[chosen])
        ids = []
        for k in peers:
            pid = out[k].get("id")
            ids.append(str(pid) if isinstance(pid, str) and pid else ("#%d" % k))
        a["assessment"]["why"].append(
            "逻辑关系：%s（对照：%s）" % (chosen, ", ".join(ids)))
    return out


__all__ = ["EVIDENCE_STATUSES", "assess", "assess_many", "evidence_status",
           "temporal_status", "derive_legacy"]
