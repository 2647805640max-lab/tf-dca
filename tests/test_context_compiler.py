# -*- coding: utf-8 -*-
"""上下文编译器单测（2026-12-31，compiler）。

跑法（仓根）：python tests/test_context_compiler.py
  · 只测 tf_dca_core/context_compiler.py（标准库 + 本包；不联网、不写文件）。
  · 退出码 0 = 全部通过；任一 check 失败 → 退出码 1。
覆盖（规格 docs/COMPILER-SPEC-20261231.md 第 4/5 节 + task-4）：
  A. estimate_tokens 启发式、REGIONS/REGION_HEADERS 常量
  B. 空输入（五区 headers + unknown 说明）、预算默认/覆盖/非法值、task_id/task_type
  C. 五区归属：core/support/conflict/unknown/supplement 全类型；标签与固定顺序；
     unknown 提示语；U 不写成 F、未核验不写成 T、core 不含未核验/冲突
  D. 去重：keeper 选择、evidence 并集去重、manifest.deduped；红队回归——
     X1 并集证据重算（支持+反对→conflicted/X 进 conflict，不进 core）；
     X5 权威（verified 支持）副本的正文/主来源配 [T]，另见来源列全部来源；
     X3 es=supported 时只标 [支持-未核验]（不按 vs 误标已核验）；
     X4 调用方伪造 assessment/truth_status 一律重算不生效；as_of 优先级
  E. 冲突组：同组 contradicts 整组进 conflict；整组保留/整组 budget 丢弃（全预算扫描）；
     单条 conflicted/X 也进 conflict；conflict 优先于 supplement
  F. 相关性：无领域词表字符 n-gram（中/英/第三领域）、显式 relevance、0.05 阈值、
     supplement 豁免、冲突组低相关整组处理、无领域词表可用
  G. 评分：分量公式、evidence/temporal 权重档位、independence 重算（同组 0.5 下限）、
     task_type bonus 与端到端预算下的入选差异
  H. 预算：硬顶 estimate(text)<=budget（全预算扫描）、headers 计入、极小预算、
     不截断单条命题、长命题整条保留或整条丢弃
  I. 序列化：状态/证据标签、来源 locator、日期（time_scope/as_of/verified_at）、
     条件/范围/数值精度（eq/approx/gt/ge/lt/le/between/neq/非极性/标量）、缺省值
  J. 返回结构/manifest/included/dropped/deduped/counts/tokens_by_region
  K. 确定性：同输入两次逐字节相同、输入顺序打乱结果相同、不修改入参
  L. assessment 集成（真实 assessment.assess_many）：无 assessment 时各状态正确投影；
     带伪造 assessment 的条目同样按 evidence 重算；混合场景
"""
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tf_dca_core import context_compiler as cc   # noqa: E402
from tf_dca_core import assessment as asm       # noqa: E402

PASS, FAIL = [], []
AS_OF = "2026-12-31"
_UNSET = object()


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print("%s %-72s %s" % ("PASS" if ok else "FAIL", name, str(detail)[:140]))


def approx(a, b, tol=1e-9):
    return abs(a - b) <= tol


# ---------------------------------------------------------------- 测试夹具

_TIME_RANGES = {
    "current": {"from": "2026-01-01", "to": "2026-12-31"},
    "expired": {"from": "2025-01-01", "to": "2025-12-31"},
    "future": {"from": "2027-01-01", "to": "2027-12-31"},
}


def _ev_item(pid, suffix, stance, verification, trusted):
    """合成证据项：自带来源，可被 assessment 计入。"""
    return {"evidence_id": "E-%s-%s" % (pid, suffix), "kind": "report",
            "stance": stance, "verification": verification, "trusted": trusted,
            "source_id": "EV-" + pid, "locator": "ev:" + pid}


def _synth_evidence(pid, es, vs, truth):
    """按期望结论合成真实 evidence（编译器现在只信 evidence，不信 assessment）。"""
    if truth in ("T", "S"):
        return [_ev_item(pid, "S", "supports", "verified", True)]
    if truth == "F":
        return [_ev_item(pid, "O", "opposes", "verified", True)]
    if truth == "U_UNCOVERED":
        if es == "opposed":
            return [_ev_item(pid, "O", "opposes", "unverified", False)]
        return [_ev_item(pid, "S", "supports", "unverified", False)]
    if truth == "X":
        if vs == "verified":
            return [_ev_item(pid, "S", "supports", "verified", True),
                    _ev_item(pid, "O", "opposes", "verified", True)]
        return [_ev_item(pid, "S", "supports", "unverified", False),
                _ev_item(pid, "O", "opposes", "unverified", False)]
    if truth == "U_TIMEOUT":
        return [_ev_item(pid, "T", "supports", "timeout", True)]
    if truth == "U_UNPARSED":
        return [_ev_item(pid, "U", "supports", "unparsed", True)]
    if truth == "U_NOREF" and es == "unverifiable":
        return [_ev_item(pid, "F", "supports", "failed", True)]
    return []


def forged_assessment(truth="T", es="verified", vs="verified",
                      temporal="current", as_of=None):
    """调用方伪造的 assessment（试探编译器的信任边界）。"""
    a = {"logical_relation": "unknown", "evidence_status": es,
         "verification_status": vs, "temporal_status": temporal,
         "truth_status": truth, "why": ["caller-supplied"]}
    if as_of is not None:
        a["as_of"] = as_of
    return a


def mk(pid, text, *, es="unknown", vs="unverified", temporal=None,
       truth="U_NOREF", subject=None, predicate="指标", obj=None, polarity=True,
       scope="合并口径", time_scope=None, conditions=None, kind="fact",
       relevance=None, source_id=_UNSET, locator=_UNSET, evidence=_UNSET,
       as_of=None, raw=None, forged=None):
    """构造命题（不依赖系统时间）。

    evidence 未显式给出时按 truth/es/vs 合成真实证据（合法来源/核验/立场）；
    temporal=current|expired|future 且未给 time_scope 时自动配对应日期区间；
    forged 给出时塞入调用方伪造的 assessment/顶层 truth_status（应被编译器忽略）。
    """
    if raw is None:
        raw = {"text": text,
               "source_id": ("S-" + pid) if source_id is _UNSET else source_id,
               "locator": ("doc:" + pid) if locator is _UNSET else locator,
               "content_hash": None}
    if evidence is _UNSET:
        evidence = _synth_evidence(pid, es, vs, truth)
    if time_scope is None and temporal in _TIME_RANGES:
        time_scope = dict(_TIME_RANGES[temporal])
    p = {
        "id": pid,
        "raw": raw,
        "subject": subject if subject is not None else ("主体" + pid),
        "predicate": predicate,
        "object": {"value": 1, "unit": "u", "relation": "eq"} if obj is None else obj,
        "polarity": polarity,
        "scope": scope,
        "time_scope": time_scope,
        "conditions": [] if conditions is None else conditions,
        "evidence": evidence,
        "kind": kind,
    }
    if forged is not None:
        p["assessment"] = copy.deepcopy(forged)
        if isinstance(forged, dict) and forged.get("truth_status"):
            p["truth_status"] = forged["truth_status"]
        if as_of is not None and isinstance(p["assessment"], dict):
            p["assessment"]["as_of"] = as_of
    elif as_of is not None:
        p["assessment"] = {"as_of": as_of}      # 只声明冻结时点，不带结论
    if relevance is not None:
        p["relevance"] = relevance
    return p


def mk_task(question="", task_type="general", budget=None, focus=None, tid=None,
            as_of=AS_OF, now=None):
    t = {"question": question, "task_type": task_type}
    if budget is not None:
        t["token_budget"] = budget
    if focus is not None:
        t["focus"] = focus
    if tid is not None:
        t["id"] = tid
    if as_of is not None:
        t["as_of"] = as_of
    if now is not None:
        t["now"] = now
    return t


def assessed(prop, as_of=AS_OF):
    """走评估层算一次单条命题（供 _score / _priority_bonus 单测使用）。"""
    p = cc.pr.normalize_proposition(copy.deepcopy(prop))
    return cc._assess_props([p], as_of)[0]


def marker(pid):
    return pid + " 的命题原文"


def body(pid, desc):
    return marker(pid) + "：" + desc


def line_of(text, pid):
    """按命题正文标记找到该条所在的整行；找不到返回 ""。"""
    m = marker(pid)
    for ln in text.split("\n"):
        if m in ln:
            return ln
    return ""


def entries_by_id(props, task=None):
    """走内部去重函数拿 entry（用于 testing independence / 去重并集等内部不变量）。"""
    norm = [cc.pr.normalize_proposition(copy.deepcopy(p)) for p in props]
    entries, _ = cc._dedup_propositions(norm, task or mk_task())
    return {e["id"]: e for e in entries}


# ================================================================ A. 常量 / token
def test_constants_and_tokens():
    check("A1 REGIONS 顺序固定",
          cc.REGIONS == ("core", "support", "conflict", "unknown", "supplement"),
          cc.REGIONS)
    check("A2 REGION_HEADERS 精确",
          cc.REGION_HEADERS == {
              "core": "[CORE FACT]", "support": "[SUPPORTING EVIDENCE]",
              "conflict": "[CONFLICT]", "unknown": "[UNKNOWN / LIMITS]",
              "supplement": "[TASK CONTEXT]"},
          cc.REGION_HEADERS)
    check("A3 estimate_tokens 空串=0", cc.estimate_tokens("") == 0)
    check("A4 estimate_tokens 非CJK 每4字符1向上取整",
          cc.estimate_tokens("abcd") == 1 and cc.estimate_tokens("abcde") == 2
          and cc.estimate_tokens("abcdefgh") == 2 and cc.estimate_tokens("a") == 1)
    check("A5 estimate_tokens CJK 每字1", cc.estimate_tokens("你好") == 2
          and cc.estimate_tokens("你好世界") == 4)
    check("A6 estimate_tokens 混合=2+ceil(2/4)=3", cc.estimate_tokens("hi你好") == 3)
    check("A7 estimate_tokens 全角标点按非CJK计",
          cc.estimate_tokens("（），。") == 1, cc.estimate_tokens("（），。"))
    check("A8 estimate_tokens 确定性/幂等",
          cc.estimate_tokens("火山喷发 abc 2026") == cc.estimate_tokens("火山喷发 abc 2026"))


# ================================================================ B. 空输入 / 预算 / 任务字段
def test_empty_and_task_fields():
    base = cc._base_text()
    base_cost = cc.estimate_tokens(base)
    r = cc.compile_context({"id": "Q0"}, [])
    check("B1 空输入默认预算 1200", r["budget_tokens"] == 1200, r["budget_tokens"])
    check("B2 空输入 used == estimate(text) <= budget",
          r["used_tokens"] == cc.estimate_tokens(r["text"]) == base_cost
          and r["used_tokens"] <= r["budget_tokens"], r["used_tokens"])
    check("B3 空输入含五区 header 且顺序固定",
          all(h in r["text"] for h in cc.REGION_HEADERS.values())
          and [r["text"].index(cc.REGION_HEADERS[x]) for x in cc.REGIONS]
          == sorted(r["text"].index(cc.REGION_HEADERS[x]) for x in cc.REGIONS))
    check("B4 空输入含 unknown 说明", cc.UNKNOWN_NOTE in r["text"]
          and ("不得当作否定证据" in r["text"]))
    check("B5 空输入 regions 全空 / counts 全 0",
          all(r["regions"][x] == [] for x in cc.REGIONS)
          and all(r["counts"][x] == 0 for x in cc.REGIONS))
    check("B6 空输入 manifest 为空",
          r["manifest"]["included"] == {} and r["manifest"]["dropped"] == []
          and r["manifest"]["deduped"] == {}
          and r["manifest"]["counts"] == r["counts"])
    r_blank = cc.compile_context({}, [])
    check("B7 空输入 task_id/task_type 缺省",
          r_blank["task_id"] == "" and r_blank["task_type"] == "general",
          (r_blank["task_id"], r_blank["task_type"]))
    check("B8 tokens_by_region 五键齐且 nonneg int",
          set(r["manifest"]["tokens_by_region"].keys()) == set(cc.REGIONS)
          and all(isinstance(v, int) and v >= 0 for v in r["manifest"]["tokens_by_region"].values()))
    check("B9 task_type 缺省 general / 非法值归一 general",
          cc.compile_context({"question": "q"}, [])["task_type"] == "general"
          and cc.compile_context({"task_type": "nonsense"}, [])["task_type"] == "general")
    check("B10 task.id → task_id；task_type 透传",
          cc.compile_context({"id": "T-9", "task_type": "lookup"}, [])["task_id"] == "T-9"
          and cc.compile_context({"id": "T-9", "task_type": "lookup"}, [])["task_type"] == "lookup")
    check("B11 task.token_budget 生效",
          cc.compile_context({"token_budget": 700}, [])["budget_tokens"] == 700)
    check("B12 显式 budget_tokens 覆盖 task.token_budget",
          cc.compile_context({"token_budget": 700}, [], budget_tokens=500)["budget_tokens"] == 500)
    check("B13 显式 budget_tokens=0 不被默认值顶掉",
          cc.compile_context({"token_budget": 700}, [], budget_tokens=0)["budget_tokens"] == 0)
    check("B14 非法预算回退（task 非法→1200，显式非法→task 值）",
          cc.compile_context({"token_budget": "lots"}, [])["budget_tokens"] == 1200
          and cc.compile_context({"token_budget": 700}, [], budget_tokens="xl")["budget_tokens"] == 700)
    check("B15 负预算钳到 0", cc.compile_context({}, [], budget_tokens=-5)["budget_tokens"] == 0)
    check("B16 空输入预算 < 骨架：输出空串且 used=0",
          cc.compile_context({}, [], budget_tokens=base_cost - 1)["text"] == ""
          and cc.compile_context({}, [], budget_tokens=base_cost - 1)["used_tokens"] == 0)
    check("B17 空输入预算 == 骨架：恰好输出 headers+说明",
          cc.compile_context({}, [], budget_tokens=base_cost)["text"] == base)
    check("B18 非 dict 的 propositions 被忽略不崩",
          cc.compile_context(mk_task(), [None, "x", 5, 3.14])["counts"]
          == {x: 0 for x in cc.REGIONS})
    check("B19 task=None 容错", cc.compile_context(None, None)["budget_tokens"] == 1200)


# ================================================================ C. 五区归属 / 标签
def region_fixture():
    return [
        mk("C1", body("C1", "甲实体的核心指标已核验"), es="verified", vs="verified",
           temporal="current", truth="T", subject="甲", relevance=1.0),
        mk("S1", body("S1", "乙实体只有未核验支持"), es="supported", vs="unverified",
           temporal="current", truth="U_UNCOVERED", subject="乙", relevance=1.0),
        mk("S2", body("S2", "丙实体已核验但已过期"), es="verified", vs="verified",
           temporal="expired", truth="S", subject="丙", relevance=1.0),
        mk("S3", body("S3", "丁实体有未核验反对"), es="opposed", vs="unverified",
           temporal="current", truth="U_UNCOVERED", subject="丁", relevance=1.0),
        mk("S4", body("S4", "戊实体有已核验反对"), es="opposed", vs="verified",
           temporal="current", truth="F", subject="戊", relevance=1.0),
        mk("U1", body("U1", "己实体无任何证据"), es="unknown", vs="unverified",
           temporal="unknown", truth="U_NOREF", subject="己", relevance=1.0),
        mk("U2", body("U2", "庚实体证据超时"), es="unknown", vs="timeout",
           temporal="unknown", truth="U_TIMEOUT", subject="庚", relevance=1.0),
        mk("U3", body("U3", "辛实体证据无法解析"), es="unverified", vs="unparsed",
           truth="U_UNPARSED", subject="辛", relevance=1.0),
        mk("Q1", body("Q1", "壬约束条件（即使已核验也进 supplement）"), es="verified",
           vs="verified", temporal="current", truth="T", subject="壬", kind="constraint",
           relevance=1.0),
        mk("B1", body("B1", "癸背景资料（未知状态也进 supplement）"), es="unknown",
           vs="unverified", temporal="unknown", truth="U_NOREF", subject="癸",
           kind="background", relevance=1.0),
        mk("X1", body("X1", "冲突甲实体指标为 10"), es="verified", vs="verified",
           temporal="current", truth="T", subject="冲突甲",
           obj={"value": 10, "unit": "u", "relation": "eq"}, relevance=1.0),
        mk("X2", body("X2", "冲突甲实体指标为 20"), es="verified", vs="verified",
           temporal="current", truth="T", subject="冲突甲",
           obj={"value": 20, "unit": "u", "relation": "eq"}, relevance=1.0),
        mk("X3", body("X3", "冲突乙实体证据自相矛盾"), es="conflicted", vs="verified",
           temporal="current", truth="X", subject="冲突乙",
           obj={"value": 5, "unit": "u", "relation": "eq"}, relevance=1.0),
    ]


REGION_EXPECT = {
    "core": {"C1"},
    "support": {"S1", "S2", "S3", "S4"},
    "conflict": {"X1", "X2", "X3"},
    "unknown": {"U1", "U2", "U3"},
    "supplement": {"Q1", "B1"},
}


def test_region_assignment():
    props = region_fixture()
    res = cc.compile_context(mk_task(question="无关"), props, budget_tokens=100000)
    text = res["text"]
    check("C1 预算充足时全部条目入选",
          res["manifest"]["included"] == {pid: reg for reg, s in REGION_EXPECT.items() for pid in s},
          res["manifest"]["included"])
    for reg in cc.REGIONS:
        check("C2[%s] 区域归属集合正确" % reg,
              set(res["regions"][reg]) == REGION_EXPECT[reg], res["regions"][reg])
    check("C3 counts 与 regions 一致",
          res["counts"] == {r: len(REGION_EXPECT[r]) for r in cc.REGIONS}
          and res["manifest"]["counts"] == res["counts"], res["counts"])
    check("C4 used == estimate(text) <= budget",
          res["used_tokens"] == cc.estimate_tokens(text) <= 100000, res["used_tokens"])
    pos = [text.index(cc.REGION_HEADERS[r]) for r in cc.REGIONS]
    check("C5 五区按 core→support→conflict→unknown→supplement 固定顺序", pos == sorted(pos), pos)
    idx = {r: text.index(cc.REGION_HEADERS[r]) for r in cc.REGIONS}
    check("C6 每条落在自己区段内（header 之间）",
          idx["core"] < text.index(marker("C1")) < idx["support"]
          and all(idx["support"] < text.index(marker(p)) < idx["conflict"]
                  for p in REGION_EXPECT["support"])
          and all(idx["conflict"] < text.index(marker(p)) < idx["unknown"]
                  for p in REGION_EXPECT["conflict"])
          and all(idx["unknown"] < text.index(marker(p)) < idx["supplement"]
                  for p in REGION_EXPECT["unknown"])
          and all(text.index(marker(p)) > idx["supplement"] for p in REGION_EXPECT["supplement"]))
    check("C7 行数 == 入选条数（每条一行 `- `）",
          sum(1 for ln in text.split("\n") if ln.startswith("- ")) == 13)

    # 标签
    check("C8 core 标 [T]", line_of(text, "C1").startswith("- [T] "), line_of(text, "C1")[:40])
    check("C9 未核验支持标 [支持-未核验] 且不是 [T]",
          "[支持-未核验]" in line_of(text, "S1")
          and line_of(text, "S1").startswith("- [支持-未核验] ")
          and "[T]" not in line_of(text, "S1"))
    check("C10 已核验过期标 [S-过期]", line_of(text, "S2").startswith("- [S-过期] "),
          line_of(text, "S2")[:40])
    check("C11 未核验反对标 [反对-未核验]",
          line_of(text, "S3").startswith("- [反对-未核验] "), line_of(text, "S3")[:40])
    check("C12 已核验反对标 [反对-已核验] 且不进 core",
          line_of(text, "S4").startswith("- [反对-已核验] ") and "S4" not in res["regions"]["core"],
          line_of(text, "S4")[:40])
    check("C13 unknown 各条带 [未知-<九态>]",
          "[未知-U_NOREF]" in line_of(text, "U1")
          and "[未知-U_TIMEOUT]" in line_of(text, "U2")
          and "[未知-U_UNPARSED]" in line_of(text, "U3"),
          (line_of(text, "U1")[:20], line_of(text, "U2")[:20], line_of(text, "U3")[:20]))
    check("C14 全文不出现 [F]（U 不写成 F）", "[F]" not in text)
    check("C15 unknown 区 header 下紧跟提示语且位于未知条目前",
          idx["unknown"] < text.index(cc.UNKNOWN_NOTE) < text.index(marker("U1"))
          and text.split("\n")[text.split("\n").index(cc.REGION_HEADERS["unknown"]) + 1]
          == cc.UNKNOWN_NOTE)
    check("C16 supplement 标 [约束]/[背景] 且带状态元数据",
          line_of(text, "Q1").startswith("- [约束] ") and "状态：T" in line_of(text, "Q1")
          and line_of(text, "B1").startswith("- [背景] ") and "状态：U_NOREF" in line_of(text, "B1"),
          (line_of(text, "Q1")[:50], line_of(text, "B1")[:50]))
    check("C17 冲突组双方都标 [冲突] 且正文都在（显示双方）",
          line_of(text, "X1").startswith("- [冲突] ") and line_of(text, "X2").startswith("- [冲突] ")
          and body("X1", "冲突甲实体指标为 10") in text
          and body("X2", "冲突甲实体指标为 20") in text)
    check("C18 单条 conflicted/X 也进 conflict 并标 [冲突]",
          line_of(text, "X3").startswith("- [冲突] ") and "X3" in res["regions"]["conflict"])
    check("C19 已核验的冲突双方不进 core", "X1" not in res["regions"]["core"]
          and "X2" not in res["regions"]["core"] and res["regions"]["core"] == ["C1"],
          res["regions"]["core"])
    check("C20 未核验支持不进 core（core 仅 C1）",
          all(x not in res["regions"]["core"] for x in ("S1", "S2", "S3", "S4")))
    check("C21 支持/反对区无 [T] 标签",
          all("[T]" not in line_of(text, p) for p in ("S1", "S2", "S3", "S4")))
    check("C22 所有条目均带 来源/日期/条件/范围/精度/证据/时效 元数据",
          all(all(k in line_of(text, p) for k in ("来源：", "日期：", "条件：", "范围：",
                                                   "精度：", "证据：", "时效："))
              for p in ("C1", "S1", "S4", "U1", "Q1", "X1")))


def test_core_guard_and_trust():
    """X4 信任加固：调用方自带 assessment/truth_status 一律不采信，只按 evidence 重算。"""
    props = [
        mk("G1", body("G1", "只有未核验支持"), es="supported", vs="unverified",
           temporal="current", truth="U_UNCOVERED", relevance=1.0),
        mk("G2", body("G2", "零证据但调用方自带 T"), truth="U_NOREF", relevance=1.0,
           forged=forged_assessment("T"), as_of="2024-01-01"),
        mk("G3", body("G3", "真正已核验 T"), temporal="current", truth="T", relevance=1.0),
        mk("G4", body("G4", "调用方伪造为未知但实际已核验"), temporal="current",
           truth="T", relevance=1.0,
           forged=forged_assessment("U_NOREF", "unknown", "unverified", "unknown")),
        mk("G5", body("G5", "调用方伪造 current/T 但时间已过期"), temporal="expired",
           truth="S", relevance=1.0, forged=forged_assessment("T")),
    ]
    res = cc.compile_context(mk_task(), props, budget_tokens=100000)
    text = res["text"]
    check("C23 core 只收按 evidence 重算后 truth=T 且 es=verified 的条目",
          set(res["regions"]["core"]) == {"G3", "G4"}, res["regions"]["core"])
    check("C24 未核验支持落 support 且标签 [支持-未核验]",
          res["manifest"]["included"].get("G1") == "support"
          and line_of(text, "G1").startswith("- [支持-未核验] ")
          and "[T]" not in line_of(text, "G1"),
          res["manifest"]["included"].get("G1"))
    check("C25 零证据+伪造 T 落 unknown（[未知-U_NOREF]），不进 core",
          res["manifest"]["included"].get("G2") == "unknown"
          and line_of(text, "G2").startswith("- [未知-U_NOREF] ")
          and "G2" not in res["regions"]["core"],
          res["manifest"]["included"].get("G2"))
    check("C26 伪造 assessment 正反都不生效：G4 重算为 core；G5 重算为过期 support",
          "G4" in res["regions"]["core"]
          and res["manifest"]["included"].get("G5") == "support"
          and line_of(text, "G5").startswith("- [S-过期] "),
          res["manifest"]["included"].get("G5"))
    check("C26b 全文只有两条 [T]（G3/G4）；伪造 T 的 G1/G2/G5 都不带 [T]",
          sum(1 for ln in text.split("\n") if "[T]" in ln) == 2
          and all("[T]" not in line_of(text, x) for x in ("G1", "G2", "G5")))


def test_conflict_priority_over_supplement():
    props = [
        mk("CA", body("CA", "背景条目与事实冲突"), es="verified", vs="verified",
           temporal="current", truth="T", subject="实体Z", kind="background",
           obj={"value": 10, "unit": "u", "relation": "eq"}, relevance=1.0),
        mk("CB", body("CB", "事实条目与背景冲突"), es="verified", vs="verified",
           temporal="current", truth="T", subject="实体Z",
           obj={"value": 20, "unit": "u", "relation": "eq"}, relevance=1.0),
    ]
    res = cc.compile_context(mk_task(), props, budget_tokens=100000)
    check("C27 冲突优先于 supplement：background 冲突进 conflict 区",
          set(res["regions"]["conflict"]) == {"CA", "CB"}
          and res["regions"]["supplement"] == []
          and all(line_of(res["text"], p).startswith("- [冲突] ") for p in ("CA", "CB")),
          (res["regions"]["conflict"], res["regions"]["supplement"]))


# ================================================================ D. 去重
def test_dedup():
    e1 = {"evidence_id": "e1", "source_id": "S1", "locator": "d:1", "stance": "supports",
          "verification": "unverified", "trusted": False}
    e2 = {"evidence_id": "e2", "source_id": "S2", "locator": "d:2", "stance": "supports",
          "verification": "verified", "trusted": True}
    long_text = body("D1", "实体D的指标约为 20%，这是重复项里最长但未核验的转载原文描述")
    d1 = mk("D1", long_text, es="supported", vs="unverified", temporal="current",
            truth="U_UNCOVERED", subject="实体D", predicate="指标",
            obj={"value": 0.2, "unit": "ratio", "relation": "eq"},
            scope="合并口径", time_scope={"from": "2026-01-01", "to": "2026-12-31"},
            conditions=["经审计"], evidence=[e1], relevance=1.0,
            source_id="S1", locator="doc:D1")
    d2 = mk("D2", body("D2", "重复短句"), es="verified", vs="verified", temporal="current",
            truth="T", subject="实体D", predicate="指标",
            obj={"value": 0.2, "unit": "ratio", "relation": "eq"},
            scope="合并口径", time_scope={"from": "2026-01-01", "to": "2026-12-31"},
            conditions=["经审计"], evidence=[e2, e1], relevance=1.0,
            source_id="S2", locator="doc:D2")
    res = cc.compile_context(mk_task(), [d1, d2], budget_tokens=100000)
    text = res["text"]
    ln = line_of(text, "D2")
    check("D1 重复条目合并为一条（core 只有 D2）",
          res["regions"]["core"] == ["D2"] and res["counts"]["core"] == 1
          and sum(1 for ln in text.split("\n") if ln.startswith("- ")) == 1,
          res["regions"])
    check("D2 manifest.deduped = {D1: D2}", res["manifest"]["deduped"] == {"D1": "D2"},
          res["manifest"]["deduped"])
    check("D3 合并后按并集 evidence 重算：verified 支持生效 → [T] 且 证据：verified/verified",
          ln.startswith("- [T] ") and "证据：verified/verified" in ln, ln[:110])
    check("D4 X5：展示正文/主来源取权威（verified 支持）副本 D2，不展示未核验转载 D1 正文",
          body("D2", "重复短句") in text and long_text not in text)
    check("D5 元数据列出全部来源：主来源 S2 doc:D2，另见来源含 S1 doc:D1 / S1 d:1 / S2 d:2",
          "来源：S2 doc:D2" in ln and "另见来源：" in ln
          and "S1 doc:D1" in ln and "S1 d:1" in ln and "S2 d:2" in ln, ln[:220])
    check("D6 合并后日期/条件保留",
          "日期：2026-01-01~2026-12-31" in ln and "条件：经审计" in ln)

    # 内部不变量：evidence 并集去重、权威副本正文、assessment 不继承、relevance 取最大
    norm = [cc.pr.normalize_proposition(copy.deepcopy(x)) for x in (d1, d2)]
    entries, deduped = cc._dedup_propositions(norm, mk_task())
    ent = entries[0]
    ev_ids = [x.get("evidence_id") for x in ent["prop"]["evidence"]]
    check("D7 evidence 并集去重（e1 只留一次，e1+e2 共 2 条）",
          len(ent["prop"]["evidence"]) == 2 and ev_ids == ["e1", "e2"], ev_ids)
    check("D8 合并 entry：raw_text=权威副本 D2 正文、id=D2、assessment 已清空不继承、extra_sources 含 D1 来源",
          ent["raw_text"] == body("D2", "重复短句") and ent["relevance"] == 1.0
          and ent["id"] == "D2" and ent["prop"].get("assessment") == {}
          and "S1 doc:D1" in ent.get("extra_sources", []),
          (ent["raw_text"][:20], ent["extra_sources"]))

    # 无 evidence_id 时按 source_id+locator+stance 去重
    x1 = mk("X1", body("X1", "同一证据按来源去重"), subject="实体Q", relevance=1.0,
            evidence=[{"source_id": "SA", "locator": "l:1", "stance": "supports"}])
    x2 = mk("X2", body("X2", "同一证据按来源去重 副本"), subject="实体Q", relevance=1.0,
            evidence=[{"source_id": "SA", "locator": "l:1", "stance": "supports"}])
    norm2 = [cc.pr.normalize_proposition(copy.deepcopy(x)) for x in (x1, x2)]
    ents2, ded2 = cc._dedup_propositions(norm2, mk_task())
    check("D9 无 evidence_id 时按 source_id+locator+stance 去重",
          len(ents2) == 1 and len(ents2[0]["prop"]["evidence"]) == 1
          and set(ded2.values()) == {ents2[0]["id"]}, (len(ents2), ded2))
    # 不同 canonical_value 不去重（同组数值不同）
    y1 = mk("Y1", body("Y1", "同组但值不同 1"), subject="实体Y", relevance=1.0,
            obj={"value": 1, "unit": "u", "relation": "eq"})
    y2 = mk("Y2", body("Y2", "同组但值不同 2"), subject="实体Y", relevance=1.0,
            obj={"value": 2, "unit": "u", "relation": "eq"})
    ents3, ded3 = cc._dedup_propositions(
        [cc.pr.normalize_proposition(copy.deepcopy(p)) for p in (y1, y2)], mk_task())
    check("D10 同组不同值不按重复合并（留给冲突组处理）",
          len(ents3) == 2 and ded3 == {}, (len(ents3), ded3))


def test_dedup_evidence_recompute_x1():
    """X1：同值副本的已核验支持 + 反对证据合并后，必须重算为 conflicted/X 进 conflict。"""

    def run(opp_verified):
        ea = {"evidence_id": "EA", "source_id": "清点组", "locator": "x1a:1",
              "stance": "supports", "verification": "verified", "trusted": True}
        eb = {"evidence_id": "EB", "source_id": "清点复核组", "locator": "x1b:2",
              "stance": "opposes",
              "verification": "verified" if opp_verified else "unverified",
              "trusted": opp_verified}
        pa = mk("X1-A", body("X1-A", "清河文庙藏经阁登记在册的存世宋版共有 104 卷，含登记口径说明。"),
                subject="清河文庙藏经阁", predicate="存世宋版卷数", evidence=[ea],
                relevance=1.0, source_id="L-X1-A", locator="loc:X1-A")
        pb = mk("X1-B", body("X1-B", "复核意见：所称存世宋版卷数不实。"),
                subject="清河文庙藏经阁", predicate="存世宋版卷数", evidence=[eb],
                relevance=1.0, source_id="L-X1-B", locator="loc:X1-B")
        return cc.compile_context(mk_task(question="存世宋版卷数", task_type="lookup"),
                                  [pa, pb], budget_tokens=1200)

    for opp_verified, label in ((True, "已核验反对"), (False, "未核验反对")):
        out = run(opp_verified)
        got = {pid: r for r in cc.REGIONS for pid in out["regions"][r]}
        ln = line_of(out["text"], "X1-A")
        check("D11 X1[%s]：合并 evidence 重算 conflicted/X → 整条进 conflict，不进 core" % label,
              got.get("X1-A") == "conflict" and out["regions"]["core"] == []
              and ln.startswith("- [冲突] "),
              (got, out["manifest"]["deduped"]))
        check("D12 X1[%s]：输出带 证据：conflicted/，并列出双方来源（清点组 / 清点复核组）" % label,
              "证据：conflicted/" in out["text"] and "清点组" in out["text"]
              and "清点复核组" in out["text"] and "另见来源：" in out["text"],
              ln[:200])


def test_dedup_authoritative_source_x5():
    """X5：权威（verified 支持）副本的正文与来源配 [T]；未核验转载只进另见来源。"""
    e5a = {"evidence_id": "E-X5A", "source_id": "EV-权威清点册", "locator": "ev:x5a",
           "stance": "supports", "verification": "verified", "trusted": True}
    e5b = {"evidence_id": "E-X5B", "source_id": "EV-网络整理帖", "locator": "ev:x5b",
           "stance": "supports", "verification": "unverified", "trusted": False}
    pa = mk("X5-A", body("X5-A", "清河文庙藏经阁存世宋版共 104 卷。"),
            subject="清河文庙藏经阁", predicate="存世宋版卷数",
            obj={"value": 104, "unit": "卷", "relation": "eq"}, evidence=[e5a],
            relevance=1.0, source_id="SD-权威清点册", locator="权威:1")
    pb = mk("X5-B", body("X5-B", "清河文庙藏经阁存世宋版共 104 卷，此说转载自网络整理帖，尚未核对原册。"),
            subject="清河文庙藏经阁", predicate="存世宋版卷数",
            obj={"value": 104, "unit": "卷", "relation": "eq"}, evidence=[e5b],
            relevance=1.0, source_id="SD-网络整理帖", locator="转述:9")
    out = cc.compile_context(mk_task(question="清河文庙藏经阁存世宋版卷数", task_type="lookup"),
                             [pa, pb], budget_tokens=900)
    ln = line_of(out["text"], "X5-A")
    # 2026-12-31：已核验但无日期的命题不再渲染成裸 [T]，改标 [T-时间未明确]
    check("D13 X5：重复项中权威（verified 支持）副本的正文与主来源配 [T-时间未明确]",
          out["regions"]["core"] == ["X5-A"] and ln.startswith("- [T-时间未明确] ")
          and body("X5-A", "清河文庙藏经阁存世宋版共 104 卷。") in ln
          and "来源：SD-权威清点册 权威:1" in ln, ln[:170])
    check("D14 X5：未核验转载正文不再出现；其来源仍列入另见来源（含全部证据来源）",
          "尚未核对原册" not in out["text"]
          and "SD-网络整理帖 转述:9" in ln and "EV-网络整理帖 ev:x5b" in ln
          and "EV-权威清点册 ev:x5a" in ln, ln[-220:])
    check("D15 X5：deduped={X5-B: X5-A}，并集证据只有支持 → 证据：verified/verified",
          out["manifest"]["deduped"] == {"X5-B": "X5-A"}
          and "证据：verified/verified" in ln)


def test_x3_tag_by_evidence_status():
    """X3：无来源的自报 verified 不抬高 vs → es=supported + vs=unverified，仍只能标 [支持-未核验]。"""
    p = mk("X3", body("X3", "试墨作坊年产墨锭为 8800 锭。"), subject="试墨作坊",
           predicate="年产墨锭", obj={"value": 8800, "unit": "锭", "relation": "eq"},
           relevance=1.0,
           evidence=[
               {"evidence_id": "E-X3A", "kind": "observation", "stance": "supports",
                "verification": "verified", "trusted": True},
               {"evidence_id": "E-X3B", "kind": "observation", "stance": "supports",
                "verification": "unverified", "trusted": False,
                "source_id": "论坛帖", "locator": "x3:1"},
           ])
    res = cc.compile_context(mk_task(question="试墨作坊年产墨锭", focus=["试墨作坊", "年产墨锭"]),
                             [p], budget_tokens=600)
    ln = line_of(res["text"], "X3")
    check("D16 X3：es=supported + vs=unverified → 标 [支持-未核验]，全文无 [支持-已核验]",
          res["manifest"]["included"].get("X3") == "support"
          and ln.startswith("- [支持-未核验] ")
          and "证据：supported/unverified" in ln
          and "[支持-已核验]" not in res["text"], ln[:130])


def test_as_of_precedence():
    """as_of 只认 task.as_of/task.now；候选 assessment 自带的 as_of 一律不采用（X6）。"""
    p = mk("T1", body("T1", "过期已核验事实"), temporal="expired", truth="S",
           relevance=1.0, forged=forged_assessment("T", as_of="2024-01-01"))
    r1 = cc.compile_context(mk_task(as_of="2026-12-31"), [p], budget_tokens=100000)
    check("D17 task.as_of 优先且结论重算：伪造 T/current 无效，按 evidence+as_of 判过期 S（support）",
          r1["manifest"]["included"].get("T1") == "support"
          and line_of(r1["text"], "T1").startswith("- [S-过期] "),
          r1["manifest"]["included"])
    # X6：候选自带未来的 assessment.as_of，把 2000 年（早已过期）事实抬成 current 的尝试必须失败
    p2 = mk("T2", body("T2", "2000 年早已过期的已核验事实"), truth="T", relevance=1.0,
            time_scope={"from": "2000-01-01", "to": "2000-12-31"},
            forged=forged_assessment("T", as_of="2099-01-01"))
    p2["assessment"]["as_of"] = "2099-01-01"
    r2 = cc.compile_context({"question": "q", "task_type": "general"}, [p2],
                            budget_tokens=100000)
    got2 = {pid: r for r in cc.REGIONS for pid in r2["regions"][r]}
    check("D18 X6：task 未给 as_of 时忽略候选自带未来 assessment.as_of(2099-01-01)，"
          "过期事实仍按当前时间判 S/过期进 support，不进 core",
          got2.get("T2") == "support" and r2["regions"]["core"] == []
          and line_of(r2["text"], "T2").startswith("- [S-过期] ")
          and "时效：expired" in line_of(r2["text"], "T2"),
          (got2, line_of(r2["text"], "T2")[:80]))
    p3 = mk("T3", body("T3", "now 字段冻结时点"), temporal="expired", truth="S",
            relevance=1.0, forged=forged_assessment("T", as_of="2024-01-01"))
    r3 = cc.compile_context({"question": "q", "task_type": "general", "now": "2025-06-30"},
                            [p3], budget_tokens=100000)
    check("D19 task.now 同样作为冻结时点（2025-06-30 时 2025 范围=current→T）",
          r3["manifest"]["included"].get("T3") == "core", r3["manifest"]["included"])


# ================================================================ E/F. 冲突组原子性 & 相关性
def test_conflict_atomicity_all_budgets():
    props = region_fixture()
    all_ids = {p["id"] for p in props}
    full = cc.compile_context(mk_task(), props, budget_tokens=10 ** 9)
    full_used = full["used_tokens"]
    text_full = full["text"]
    check("E1 预算充足时冲突对 X1/X2 同时入选",
          "X1" in full["regions"]["conflict"] and "X2" in full["regions"]["conflict"])
    frozen = copy.deepcopy(props)
    problems = []
    seen_both = False
    seen_none = False
    none_dropped_ok = True
    for b in range(0, full_used + 3):
        r = cc.compile_context(mk_task(), props, budget_tokens=b)
        txt = r["text"]
        used = r["used_tokens"]
        inc = set(r["manifest"]["included"].keys())
        drop_ids = {d["id"] for d in r["manifest"]["dropped"]}
        if used != cc.estimate_tokens(txt) or used > b or r["budget_tokens"] != b:
            problems.append("budget b=%d used=%d" % (b, used))
            continue
        if inc | drop_ids != all_ids or (inc & drop_ids):
            problems.append("partition b=%d" % b)
        if any(d["reason"] != "budget" for d in r["manifest"]["dropped"]):
            problems.append("reason b=%d" % b)
        reg_union = set()
        for reg in cc.REGIONS:
            reg_union |= set(r["regions"][reg])
            for pid in r["regions"][reg]:
                if r["manifest"]["included"].get(pid) != reg:
                    problems.append("region map b=%d %s" % (b, pid))
        if reg_union != inc:
            problems.append("region union b=%d" % b)
        if sum(r["counts"].values()) != len(inc) or r["counts"] != r["manifest"]["counts"]:
            problems.append("counts b=%d" % b)
        if any(x not in inc for x in ("X1", "X2")) and (set(("X1", "X2")) & inc):
            problems.append("SPLIT conflict b=%d inc=%s" % (b, sorted(inc)))
        if "X1" in inc and "X2" in inc:
            seen_both = True
        if "X1" not in inc and "X2" not in inc:
            seen_none = True
            if b >= cc.estimate_tokens(cc._base_text()):
                # 预算足够放骨架时，两条都应以 budget 记入 dropped
                reasons = {d["id"]: d["reason"] for d in r["manifest"]["dropped"]}
                if reasons.get("X1") != "budget" or reasons.get("X2") != "budget":
                    none_dropped_ok = False
        # included 的每条正文完整出现（不截断）
        for pid in inc:
            raw_text = next(p["raw"]["text"] for p in props if p["id"] == pid)
            if raw_text not in txt:
                problems.append("truncated b=%d %s" % (b, pid))
    check("E2 全预算扫描（0..%d）不变量全部成立：硬顶/分区/计数/归属/不截断" % (full_used + 2),
          not problems, problems[:4])
    check("E3 冲突组从不被拆开（全预算扫描无只选 X1 或只选 X2 的预算）",
          not any("SPLIT" in x for x in problems))
    check("E4 存在预算同时选中 X1+X2", seen_both)
    check("E5 预算不足时冲突组整组丢弃、两条原因均为 budget", seen_none and none_dropped_ok)
    check("E6 预算扫描不修改入参", json.dumps(frozen, ensure_ascii=False, sort_keys=True)
          == json.dumps(props, ensure_ascii=False, sort_keys=True))
    check("E7 full 文本 used=estimate(text) 且等于 full_used",
          full["used_tokens"] == cc.estimate_tokens(text_full) == full_used)


def test_low_relevance_conflict_group():
    xa = mk("XA", body("XA", "与问题无关的冲突方甲"), es="verified", vs="verified",
            temporal="current", truth="T", subject="实体X",
            obj={"value": 10, "unit": "u", "relation": "eq"}, relevance=0.0)
    xb = mk("XB", body("XB", "与问题无关的冲突方乙"), es="verified", vs="verified",
            temporal="current", truth="T", subject="实体X",
            obj={"value": 20, "unit": "u", "relation": "eq"}, relevance=0.8)
    r = cc.compile_context(mk_task(question="无关"), [xa, xb], budget_tokens=100000)
    check("E8 冲突组内一条低相关、另一条不低：整组保留进 conflict（不拆组）",
          set(r["regions"]["conflict"]) == {"XA", "XB"} and r["manifest"]["dropped"] == [],
          r["manifest"]["dropped"])
    ya = mk("YA", body("YA", "整组都低相关的冲突方甲"), es="verified", vs="verified",
            temporal="current", truth="T", subject="实体Y",
            obj={"value": 10, "unit": "u", "relation": "eq"}, relevance=0.01)
    yb = mk("YB", body("YB", "整组都低相关的冲突方乙"), es="verified", vs="verified",
            temporal="current", truth="T", subject="实体Y",
            obj={"value": 20, "unit": "u", "relation": "eq"}, relevance=0.0)
    r2 = cc.compile_context(mk_task(question="无关"), [ya, yb], budget_tokens=100000)
    check("E9 冲突组整组都低相关：整组以 low_relevance 丢弃",
          r2["regions"]["conflict"] == []
          and sorted((d["id"], d["reason"]) for d in r2["manifest"]["dropped"])
          == [("YA", "low_relevance"), ("YB", "low_relevance")],
          r2["manifest"]["dropped"])


def test_relevance():
    # 中文领域一：火山（无领域词表，仅字符二元组）
    t_vol = mk_task(question="火山喷发对气候有什么影响？")
    v_rel = mk("V1", "火山喷发会向大气释放大量颗粒物", subject="火山", predicate="喷发",
               es="verified", vs="verified", temporal="current", truth="T")
    v_irr = mk("V2", "该公司的季度营收同比增长", subject="公司", predicate="营收",
               es="verified", vs="verified", temporal="current", truth="T")
    r = cc.compile_context(t_vol, [v_rel, v_irr], budget_tokens=100000)
    rel_v = cc.compute_relevance(v_rel, t_vol)
    rel_u = cc.compute_relevance(v_irr, t_vol)
    check("F1 中文 n-gram 相关性：相关条目 > 0.05 且进入 core",
          rel_v > 0.05 and r["regions"]["core"] == ["V1"], rel_v)
    check("F2 中文无关条目 relevance=0 → dropped low_relevance",
          rel_u == 0.0 and r["manifest"]["dropped"] == [{"id": "V2", "reason": "low_relevance"}],
          (rel_u, r["manifest"]["dropped"]))
    check("F3 compute_relevance 确定性", rel_v == cc.compute_relevance(v_rel, t_vol))

    # 英文（无领域词表；英文词小写重合）
    t_en = mk_task(question="What is the melting point of zinc?")
    e_rel = mk("E1", "The melting point of zinc is 419.5 degrees Celsius.", subject="Zinc",
               predicate="melting_point", es="verified", vs="verified", temporal="current",
               truth="T")
    e_irr = mk("E2", "Copper conducts electricity well.", subject="Copper",
               predicate="conducts", es="verified", vs="verified", temporal="current", truth="T")
    rel_e = cc.compute_relevance(e_rel, t_en)
    r_en = cc.compile_context(t_en, [e_rel, e_irr], budget_tokens=100000)
    check("F4 英文相关性：zinc 条目 > 0.5 且进 core；copper 被丢弃",
          rel_e > 0.5 and r_en["regions"]["core"] == ["E1"]
          and r_en["manifest"]["dropped"] == [{"id": "E2", "reason": "low_relevance"}], rel_e)

    # 第三领域（冰川/数字），证明不依赖任何领域词表
    t_gl = mk_task(question="第 42 号冰川 2021 年退缩了 18 米")
    g_rel = mk("G1", "第 42 号冰川在 2021 年的退缩量为 18 米", subject="冰川", predicate="退缩量",
               es="verified", vs="verified", temporal="current", truth="T")
    g_irr = mk("G2", "公司章程规定董事会每年召开两次会议", subject="公司", predicate="会议",
               es="verified", vs="verified", temporal="current", truth="T")
    r_gl = cc.compile_context(t_gl, [g_rel, g_irr], budget_tokens=100000)
    check("F5 第三领域（冰川/数字）同样生效：无领域词表",
          r_gl["regions"]["core"] == ["G1"]
          and r_gl["manifest"]["dropped"] == [{"id": "G2", "reason": "low_relevance"}],
          cc.compute_relevance(g_rel, t_gl))

    # 显式 relevance 优先、截断到 [0,1]
    t_none = mk_task(question="zzz qqq")
    p_ex = mk("R1", "完全无关的命题文本", relevance=0.9, subject="实体R",
              es="verified", vs="verified", temporal="current", truth="T")
    check("F6 显式 relevance 0.9 生效（即使文本与问题无关）",
          cc.compute_relevance(p_ex, t_none) == 0.9
          and cc.compile_context(t_none, [p_ex], budget_tokens=100000)["regions"]["core"] == ["R1"])
    check("F7 显式 relevance 超界被钳到 [0,1]",
          cc.compute_relevance(mk("R2", "x", relevance=1.5), t_none) == 1.0
          and cc.compute_relevance(mk("R3", "x", relevance=-3), t_none) == 0.0)

    # 阈值 0.05 边界
    p_keep = mk("TH1", "阈值边界甲", relevance=0.05, subject="阈值甲",
                es="verified", vs="verified", temporal="current", truth="T")
    p_drop = mk("TH2", "阈值边界乙", relevance=0.049, subject="阈值乙",
                es="verified", vs="verified", temporal="current", truth="T")
    r_th = cc.compile_context(t_none, [p_keep, p_drop], budget_tokens=100000)
    check("F8 阈值边界：0.05 保留、0.049 丢弃",
          r_th["regions"]["core"] == ["TH1"]
          and r_th["manifest"]["dropped"] == [{"id": "TH2", "reason": "low_relevance"}],
          r_th["manifest"]["dropped"])

    # supplement 豁免低相关（即使 relevance=0）
    p_cons0 = mk("TH3", "与问题无关的约束", kind="constraint", relevance=0.0,
                 es="unknown", vs="unverified", temporal="unknown", truth="U_NOREF")
    p_bg0 = mk("TH4", "与问题无关的背景", kind="background", relevance=0.0,
               es="unknown", vs="unverified", temporal="unknown", truth="U_NOREF")
    r_sup = cc.compile_context(t_none, [p_cons0, p_bg0], budget_tokens=100000)
    check("F9 低相关的不丢弃 supplement（background/constraint 豁免）",
          set(r_sup["regions"]["supplement"]) == {"TH3", "TH4"}
          and r_sup["manifest"]["dropped"] == [], r_sup["manifest"]["dropped"])

    # focus 词也参与查询
    t_focus = mk_task(question="请给出报告", focus=["锌", "熔点"])
    p_focus = mk("FZ1", "锌的熔点是 419.5 摄氏度", subject="锌", predicate="熔点",
                 es="verified", vs="verified", temporal="current", truth="T")
    check("F10 focus 词进入相关性查询（question 未提及时仍相关）",
          cc.compute_relevance(p_focus, t_focus) > 0.05
          and cc.compile_context(t_focus, [p_focus], budget_tokens=100000)["regions"]["core"]
          == ["FZ1"], cc.compute_relevance(p_focus, t_focus))


# ================================================================ G. 评分 / independence / task_type
def test_scoring_helpers():
    p_ok = assessed(mk("SC1", "已核验当前", temporal="current", truth="T"))
    p_unk = assessed(mk("SC2", "未知", truth="U_NOREF"))
    check("G1 分数公式：rel=1, indep=1, verified/current → 1.0",
          approx(cc._score(p_ok, 1.0, 1.0), 1.0), cc._score(p_ok, 1.0, 1.0))
    check("G2 分数公式：rel=0, indep=0, verified/current → .4",
          approx(cc._score(p_ok, 0.0, 0.0), 0.4), cc._score(p_ok, 0.0, 0.0))
    check("G3 分数公式：unknown/unknown, rel=0, indep=0 → .165",
          approx(cc._score(p_unk, 0.0, 0.0), 0.165), cc._score(p_unk, 0.0, 0.0))
    check("G4 evidence 权重档位",
          cc.EVIDENCE_WEIGHT["verified"] == 1.0 and cc.EVIDENCE_WEIGHT["supported"] == 0.7
          and cc.EVIDENCE_WEIGHT["opposed"] == 0.6 and cc.EVIDENCE_WEIGHT["conflicted"] == 0.5
          and cc.EVIDENCE_WEIGHT["unknown"] == 0.3 and cc.EVIDENCE_WEIGHT["unverifiable"] == 0.2
          and cc.EVIDENCE_WEIGHT["insufficient"] == 0.2)
    check("G5 temporal 权重档位",
          cc.TEMPORAL_WEIGHT == {"current": 1.0, "expired": 0.5, "future": 0.4, "unknown": 0.6})
    check("G6 _score 带 task_type/region 时叠加有界 bonus（bonus 乘 relevance）",
          approx(cc._score(p_ok, 1.0, 1.0, task_type="lookup", region="core"), 1.25)
          and approx(cc._score(p_unk, 1.0, 1.0, task_type="evidence_gap", region="unknown"),
                     0.45 + 0.075 + 0.09 + 0.15 + 0.25)
          and approx(cc._score(p_ok, 0.5, 1.0, task_type="lookup", region="core"),
                     0.5 * 0.45 + 0.25 + 0.15 + 0.15 + 0.25 * 0.5),
          cc._score(p_ok, 1.0, 1.0, task_type="lookup", region="core"))

    # priority bonus 相对关系
    p_cons = assessed(mk("SC3", "约束", kind="constraint", temporal="current", truth="T"))
    p_bg = assessed(mk("SC4", "背景", kind="background", temporal="current", truth="T"))
    p_exp = assessed(mk("SC5", "过期", temporal="expired", truth="S"))
    p_cur_sup = assessed(mk("SC6", "当前未核验支持", es="supported", vs="unverified",
                            temporal="current", truth="U_UNCOVERED"))
    b = lambda tt, region, p: cc._priority_bonus(tt, region, p)
    check("G7 lookup：core > support > conflict > unknown > supplement",
          b("lookup", "core", p_ok) > b("lookup", "support", p_ok) > b("lookup", "conflict", p_ok)
          > b("lookup", "unknown", p_ok) > b("lookup", "supplement", p_ok))
    check("G8 conflict：conflict > core > support > unknown > supplement",
          b("conflict", "conflict", p_ok) > b("conflict", "core", p_ok)
          > b("conflict", "support", p_ok) > b("conflict", "unknown", p_ok)
          > b("conflict", "supplement", p_ok))
    check("G9 evidence_gap：unknown > conflict > support > core == supplement",
          b("evidence_gap", "unknown", p_ok) > b("evidence_gap", "conflict", p_ok)
          > b("evidence_gap", "support", p_ok) > b("evidence_gap", "core", p_ok)
          and b("evidence_gap", "core", p_ok) == b("evidence_gap", "supplement", p_ok))
    check("G10 inference：constraint 与 core 并列最高，均高于 unknown",
          b("inference", "supplement", p_cons) == 0.25
          and b("inference", "supplement", p_cons) == b("inference", "core", p_ok)
          and b("inference", "supplement", p_bg) < b("inference", "core", p_ok)
          and b("inference", "supplement", p_cons) > b("inference", "unknown", p_ok))
    check("G11 historical：core 最高；expired support 加 0.10 且高于非过期 support",
          b("historical", "core", p_ok) > b("historical", "support", p_exp)
          and approx(b("historical", "support", p_exp), 0.15)
          and b("historical", "support", p_exp) > b("historical", "support", p_cur_sup))
    check("G12 general：五区 bonus 全 0（均衡靠分数与 id）",
          all(b("general", reg, p_ok) == 0.0 for reg in cc.REGIONS))
    _bonus_vals = []
    for _tt in cc.TASK_TYPES:
        for _reg in cc.REGIONS:
            for _p in (p_ok, p_unk, p_cons, p_bg, p_exp, p_cur_sup):
                _bonus_vals.append(b(_tt, _reg, _p))
    check("G12b 所有 task_type/region/kind/expired 组合的原始 bonus 都钳在 ±0.25 内",
          all(-cc.TASK_BONUS_CAP <= x <= cc.TASK_BONUS_CAP for x in _bonus_vals)
          and max(_bonus_vals) <= 0.25 and min(_bonus_vals) >= -0.25,
          (max(_bonus_vals), min(_bonus_vals)))

    # independence
    e1 = mk("I1", "甲甲甲苹果香蕉轮船", subject="实体E", predicate="指标", relevance=1.0,
            es="verified", vs="verified", temporal="current", truth="T",
            obj={"value": 10, "unit": "u", "relation": "eq"})
    e2 = mk("I2", "乙乙乙飞机火车电脑", subject="实体E", predicate="指标", relevance=1.0,
            es="verified", vs="verified", temporal="current", truth="T",
            obj={"value": 20, "unit": "u", "relation": "eq"})
    ents = entries_by_id([e1, e2])
    check("G13 independence：无已选 → 1.0", cc._independence(ents["I1"], []) == 1.0)
    check("G14 independence：同 canonical_group 另一值 → 下限 0.5（正文完全不重合也降权）",
          approx(cc._independence(ents["I2"], [ents["I1"]]), 0.5),
          cc._independence(ents["I2"], [ents["I1"]]))
    f1 = mk("F1", "完全相同的原文内容", subject="主体F", relevance=1.0,
            es="verified", vs="verified", temporal="current", truth="T",
            time_scope={"from": "2025-01-01", "to": "2025-12-31"})
    f2 = mk("F2", "完全相同的原文内容", subject="主体F", relevance=1.0,
            es="verified", vs="verified", temporal="current", truth="T",
            time_scope={"from": "2024-01-01", "to": "2024-12-31"})
    fents = entries_by_id([f1, f2])
    check("G15 independence：不同组但正文 token 全同 → 0.0（与已选重复被压到最低）",
          approx(cc._independence(fents["F2"], [fents["F1"]]), 0.0),
          cc._independence(fents["F2"], [fents["F1"]]))
    g1 = mk("GG1", "苹果香蕉", subject="甲方", predicate="指标", relevance=1.0,
            es="verified", vs="verified", temporal="current", truth="T",
            obj={"value": 11, "unit": "kg", "relation": "eq"})
    g2 = mk("GG2", "轮船飞机", subject="乙方", predicate="类型", relevance=1.0,
            es="verified", vs="verified", temporal="current", truth="T",
            obj={"value": 22, "unit": "mol", "relation": "approx", "tolerance": 1})
    gents = entries_by_id([g1, g2])
    check("G16 independence：无关且不同组 → 1.0",
          approx(cc._independence(gents["GG2"], [gents["GG1"]]), 1.0))
    check("G17 _text_similarity 自比=1、无关=0",
          approx(cc._text_similarity(e1, e1), 1.0)
          and cc._text_similarity(g1, g2) == 0.0)


def priority_fixture():
    props = [
        mk("z-core", body("z-core", "核心确定事实记录"), es="verified", vs="verified",
           temporal="current", truth="T", relevance=1.0),
        mk("u-unk", body("u-unk", "未知待考事项记录"), es="unknown", vs="unverified",
           temporal="unknown", truth="U_NOREF", relevance=1.0),
        mk("k-cons", body("k-cons", "约束条件说明记录"), es="verified", vs="verified",
           temporal="current", truth="T", kind="constraint", relevance=1.0),
        mk("h-old", body("h-old", "过期历史数据记录"), es="verified", vs="verified",
           temporal="expired", truth="S", relevance=1.0),
        mk("x-1", body("x-1", "冲突主体指标为 10"), es="verified", vs="verified",
           temporal="current", truth="T", subject="冲突主体",
           obj={"value": 10, "unit": "u", "relation": "eq"}, relevance=1.0),
        mk("x-2", body("x-2", "冲突主体指标为 20"), es="verified", vs="verified",
           temporal="current", truth="T", subject="冲突主体",
           obj={"value": 20, "unit": "u", "relation": "eq"}, relevance=1.0),
    ]
    return props


def cost_of(subset, task_type):
    """该单元单独入选时的整段渲染 token 数（用超大预算跑一次）。"""
    r = cc.compile_context(mk_task(question="q", task_type=task_type), subset,
                           budget_tokens=10 ** 9)
    return r["used_tokens"]


def test_task_type_selection():
    props = priority_fixture()
    by = {p["id"]: p for p in props}

    def run(tt, ids):
        subset = [by[i] for i in ids]
        b = cost_of(subset, tt)
        r = cc.compile_context(mk_task(question="q", task_type=tt), props, budget_tokens=b)
        return r, b

    r, b = run("lookup", ["z-core"])
    check("G18 lookup 在仅够放核心条目的预算下选 core（即使 core id 偏大）",
          r["manifest"]["included"] == {"z-core": "core"}, (b, r["manifest"]["included"]))
    r, b = run("conflict", ["x-1", "x-2"])
    check("G19 conflict 优先保留冲突组（预算仅够整组时只选 X 组）",
          r["manifest"]["included"] == {"x-1": "conflict", "x-2": "conflict"},
          (b, r["manifest"]["included"]))
    r, b = run("historical", ["z-core"])
    check("G20 historical 预算仅够一条时选 core（core 与 expired 优先）",
          r["manifest"]["included"] == {"z-core": "core"}, (b, r["manifest"]["included"]))
    r, b = run("evidence_gap", ["u-unk"])
    check("G21 evidence_gap 预算仅够一条时选 unknown（未知优先）",
          r["manifest"]["included"] == {"u-unk": "unknown"}, (b, r["manifest"]["included"]))
    r, b = run("inference", ["k-cons"])
    check("G22 inference 预算仅够一条时选 constraint（与 core 并列最高，按 id 取 k-cons）",
          r["manifest"]["included"] == {"k-cons": "supplement"}, (b, r["manifest"]["included"]))
    r, b = run("general", ["k-cons"])
    check("G23 general 无区域偏好：同分按 id 升序（k-cons < x-1 < z-core）",
          r["manifest"]["included"] == {"k-cons": "supplement"}, (b, r["manifest"]["included"]))
    b_shared = max(cost_of([by["u-unk"]], "evidence_gap"),
                   cost_of([by["z-core"]], "lookup"))
    rl = cc.compile_context(mk_task(question="q", task_type="lookup"), props,
                            budget_tokens=b_shared)
    rg = cc.compile_context(mk_task(question="q", task_type="evidence_gap"), props,
                            budget_tokens=b_shared)
    check("G24 同一预算下 lookup 选 core、evidence_gap 选 unknown（task_type 真实改变输出）",
          rl["manifest"]["included"] == {"z-core": "core"}
          and rg["manifest"]["included"] == {"u-unk": "unknown"},
          (rl["manifest"]["included"], rg["manifest"]["included"]))

    # expired 条目在 historical 下压过 id 更小、分数相同的当前 support（端到端）
    h = mk("h-old", body("h-old", "过期支持类条目记录"), es="verified", vs="verified",
           temporal="expired", truth="S", relevance=1.0)
    s = mk("a-new", body("a-new", "当前未核验支持条目记录"), es="supported", vs="unverified",
           temporal="current", truth="U_UNCOVERED", relevance=1.0)
    ch = cost_of([h], "general")
    cs = cost_of([s], "general")
    bb = max(ch, cs)
    r_gen = cc.compile_context(mk_task(question="q", task_type="general"), [h, s], budget_tokens=bb)
    r_his = cc.compile_context(mk_task(question="q", task_type="historical"), [h, s], budget_tokens=bb)
    check("G25 同分条目：general 按 id 选 a-new；historical 因 expired 加成改选 h-old",
          r_gen["manifest"]["included"] == {"a-new": "support"}
          and r_his["manifest"]["included"] == {"h-old": "support"},
          (r_gen["manifest"]["included"], r_his["manifest"]["included"]))


def test_relevance_dominates_task_bonus():
    """dev-missing_evidence-01 回归：relevance 必须主导，task_type 只能有界修正。

    目标 relevance=0.85 的 support/unknown 条目 vs 8 条 relevance=0.35 的无关
    unknown 服务动态噪声；在 evidence_gap / historical / lookup 下：
      · 预算仅够一条时，目标必须排在噪声之前先入选；
      · 预算 700 时（噪声总成本超预算），目标必须入选，不得被记 budget 丢弃。
    """
    noise = [mk("N%02d" % i, body("N%02d" % i,
                                  "服务动态：第 %d 条无关通知，涉及值班安排与后勤服务等日常事务" % i),
                truth="U_NOREF", relevance=0.35, subject="噪声主体%02d" % i)
             for i in range(1, 9)]
    for tt in ("evidence_gap", "historical", "lookup"):
        for kind in ("support", "unknown"):
            if kind == "support":
                target = mk("TGT", body("TGT", "目标事实：核实后的缺口结论"),
                            es="supported", vs="unverified", temporal="current",
                            truth="U_UNCOVERED", relevance=0.85)
                region = "support"
            else:
                target = mk("TGT", body("TGT", "目标事实：待核实的缺口结论"),
                            truth="U_NOREF", relevance=0.85)
                region = "unknown"
            tt_task = mk_task(question="目标问题（relevance 显式给定）", task_type=tt)
            b_one = cost_of([target], tt)
            r_one = cc.compile_context(tt_task, [target] + noise, budget_tokens=b_one)
            check("G26[%s/%s] 预算仅够一条：relevance 0.85 的目标先于 8 条 0.35 噪声入选"
                  % (tt, kind),
                  r_one["manifest"]["included"] == {"TGT": region},
                  (b_one, r_one["manifest"]["included"]))
        # 预算 700：目标必入选（旧实现在 evidence_gap 下会把目标记 budget 丢弃）
        target = mk("TGT", body("TGT", "目标事实：核实后的缺口结论"), es="supported",
                    vs="unverified", temporal="current", truth="U_UNCOVERED", relevance=0.85)
        tt_task = mk_task(question="缺口", task_type=tt)
        r700 = cc.compile_context(tt_task, [target] + noise, budget_tokens=700)
        full_cost = cc.compile_context(tt_task, [target] + noise, budget_tokens=10 ** 9)["used_tokens"]
        inc = r700["manifest"]["included"]
        dropped_ids = [d["id"] for d in r700["manifest"]["dropped"]]
        check("G27[%s] 预算 700：目标 support 入选、不被 budget 丢弃；噪声未全部塞下（预算确有竞争）"
              % tt,
              inc.get("TGT") == "support" and "TGT" not in dropped_ids
              and len([k for k in inc if k.startswith("N")]) < 8
              and full_cost > 700 and r700["used_tokens"] <= 700
              and "TGT " in r700["text"] and body("TGT", "目标事实：核实后的缺口结论") in r700["text"],
              (full_cost, inc, dropped_ids[:4]))


def test_protected_pass_inference():
    """dev-multi_condition-01 回归：inference 下 verified core 事实与 constraint 规则
    走第一段 protected pass，不得被高词面重合的未核验噪声挤出预算。"""
    rule = mk("RULE", body("RULE", "申领条件：失能等级需达到三级及以上方可享受补贴。"),
              kind="constraint", temporal="current", truth="T", relevance=0.65)
    c1 = mk("CORE1", body("CORE1", "申请人已连续缴纳长期护理保险 34 个月。"),
            temporal="current", truth="T", relevance=0.27)
    c2 = mk("CORE2", body("CORE2", "申请人经评估失能等级为二级。"),
            temporal="current", truth="T", relevance=0.08)
    noise = [mk("NOISE%02d" % i,
                body("NOISE%02d" % i,
                     "服务动态：第 %d 条未核验的社区服务通知，涉及值班与后勤安排" % i),
                es="supported", vs="unverified", temporal="current",
                truth="U_UNCOVERED", relevance=0.55, subject="噪声主体%02d" % i)
             for i in range(1, 9)]
    irrel = mk("IRRELCORE", body("IRRELCORE", "完全无关的已核验事实"), temporal="current",
               truth="T", relevance=0.03)
    task = mk_task(question="申请人是否符合补贴申领条件？", task_type="inference")
    props = [rule, c1, c2] + noise
    full = cc.compile_context(task, props, budget_tokens=10 ** 9)
    r = cc.compile_context(task, props + [irrel], budget_tokens=700)
    inc = r["manifest"]["included"]
    dropped = {d["id"]: d["reason"] for d in r["manifest"]["dropped"]}
    noise_inc = [k for k in inc if k.startswith("NOISE")]
    check("G28 inference protected pass：700 预算下 rule + 两条低相关 verified core 全部入选，"
          "不被 8 条 rel 0.55 的未核验噪声挤出",
          inc.get("RULE") == "supplement" and inc.get("CORE1") == "core"
          and inc.get("CORE2") == "core" and full["used_tokens"] > 700
          and r["used_tokens"] <= 700,
          (full["used_tokens"], inc, dropped))
    check("G29 inference：噪声未全塞下（预算确有竞争），rule/CORE1/CORE2 均不在 dropped",
          len(noise_inc) < 8
          and all(k not in dropped for k in ("RULE", "CORE1", "CORE2")),
          (len(noise_inc), dropped))
    check("G30 无关（rel 0.03<0.05）的 verified core 仍被 low_relevance 丢弃、不进上下文",
          dropped.get("IRRELCORE") == "low_relevance" and "IRRELCORE" not in inc
          and body("IRRELCORE", "完全无关的已核验事实") not in r["text"],
          (dropped, inc))
    check("G30b 三条受保护条目的正文都完整出现在上下文",
          all(body(x, d) in r["text"] for x, d in (
              ("RULE", "申领条件：失能等级需达到三级及以上方可享受补贴。"),
              ("CORE1", "申请人已连续缴纳长期护理保险 34 个月。"),
              ("CORE2", "申请人经评估失能等级为二级。"))),
          r["text"][:120])


def test_protected_pass_conflict_atomic():
    """protected pass 不拆冲突组：含 verified core 成员的冲突组整组进第一段，
    放不下时整组 dropped(budget)。"""
    cx1 = mk("CX1", body("CX1", "冲突主体指标为 10"), subject="冲突主体", predicate="指标",
             obj={"value": 10, "unit": "u", "relation": "eq"}, temporal="current",
             truth="T", relevance=0.2)
    cx2 = mk("CX2", body("CX2", "冲突主体指标为 20"), subject="冲突主体", predicate="指标",
             obj={"value": 20, "unit": "u", "relation": "eq"}, temporal="current",
             es="supported", vs="unverified", truth="U_UNCOVERED", relevance=0.2)
    noise = [mk("CN%02d" % i,
                body("CN%02d" % i, "服务动态：未核验噪声第 %d 条，涉及值班与后勤安排" % i),
                es="supported", vs="unverified", temporal="current",
                truth="U_UNCOVERED", relevance=0.55, subject="冲突噪声%02d" % i)
             for i in range(1, 7)]
    task = mk_task(question="冲突主体指标", task_type="conflict")
    b_group = cost_of([cx1, cx2], "conflict")
    r_fit = cc.compile_context(task, [cx1, cx2] + noise, budget_tokens=b_group)
    inc_fit = r_fit["manifest"]["included"]
    check("G31 conflict protected pass：预算恰够整组时，冲突组整组入选（不拆组）",
          inc_fit == {"CX1": "conflict", "CX2": "conflict"}, (b_group, inc_fit))
    r_small = cc.compile_context(task, [cx1, cx2] + noise, budget_tokens=b_group - 1)
    inc_s = r_small["manifest"]["included"]
    drop_s = {d["id"]: d["reason"] for d in r_small["manifest"]["dropped"]}
    check("G32 预算差 1 token：冲突组整组 dropped(budget)，不出现单边入选",
          "CX1" not in inc_s and "CX2" not in inc_s
          and drop_s.get("CX1") == "budget" and drop_s.get("CX2") == "budget",
          (inc_s, drop_s))
    split = []
    for b in range(max(0, b_group - 60), b_group + 80):
        rr = cc.compile_context(task, [cx1, cx2] + noise, budget_tokens=b)
        got = set(rr["manifest"]["included"])
        if len(got & {"CX1", "CX2"}) == 1:
            split.append(b)
    check("G33 conflict protected pass：预算扫描内 CX1/CX2 从不同时单边入选（不拆组）",
          not split, split[:4])


# ================================================================ H. 预算硬顶 / 不截断
def test_long_prop_not_truncated():
    long_text = body("L1", "极长命题" + "长" * 400 + "结束标记")
    p_long = mk("L1", long_text, es="verified", vs="verified", temporal="current",
                truth="T", relevance=1.0)
    p_short = mk("L2", body("L2", "短命题"), es="verified", vs="verified",
                 temporal="current", truth="T", relevance=1.0)
    c1 = cost_of([p_long], "general")
    r_under = cc.compile_context(mk_task(), [p_long, p_short], budget_tokens=c1 - 1)
    r_exact = cc.compile_context(mk_task(), [p_long, p_short], budget_tokens=c1)
    check("H1 预算少 1 token：长命题整条丢弃（dropped budget），不出现半截正文",
          "L1" not in r_under["manifest"]["included"]
          and "结束标记" not in r_under["text"] and "极长命题" not in r_under["text"]
          and {"id": "L1", "reason": "budget"} in r_under["manifest"]["dropped"]
          and r_under["used_tokens"] <= c1 - 1,
          r_under["manifest"]["dropped"])
    check("H2 预算刚好够：长命题整条完整出现（不截断）",
          r_exact["manifest"]["included"].get("L1") == "core"
          and long_text in r_exact["text"]
          and r_exact["used_tokens"] <= c1,
          r_exact["used_tokens"])
    check("H3 超小预算（< skeleton）时所有候选记 budget 且输出空串",
          (lambda rr: rr["text"] == "" and rr["used_tokens"] == 0
           and sorted(d["id"] for d in rr["manifest"]["dropped"]) == ["L1", "L2"]
           and all(d["reason"] == "budget" for d in rr["manifest"]["dropped"]))(
              cc.compile_context(mk_task(), [p_long, p_short], budget_tokens=10)))


# ================================================================ I. 序列化元数据
def test_serialization_metadata():
    p = mk("SER1", body("SER1", "营收增长约 20%"), es="verified", vs="verified",
           temporal="current", truth="T", subject="公司A", predicate="revenue_growth",
           obj={"value": 0.2, "unit": "ratio", "relation": "approx", "tolerance": 0.005},
           scope="母公司口径", time_scope={"from": "2026-01-01", "to": "2026-12-31"},
           conditions=["经审计", "未重述"], relevance=1.0, source_id="SRC-9", locator="doc:7")
    r = cc.compile_context(mk_task(), [p], budget_tokens=100000)
    ln = line_of(r["text"], "SER1")
    check("I1 core 行以 `- [T] <原文>（` 开头", ln.startswith("- [T] " + body("SER1", "营收增长约 20%") + "（"), ln[:60])
    check("I2 来源 locator 保留（source_id + locator）", "来源：SRC-9 doc:7" in ln, ln[:160])
    check("I3 日期 time_scope 保留", "日期：2026-01-01~2026-12-31" in ln)
    check("I4 限定条件保留（多项都出现）", "条件：" in ln and "经审计" in ln and "未重述" in ln)
    check("I5 范围 scope 保留", "范围：母公司口径" in ln)
    check("I6 数值精度保留（≈ 值 ± 容差 单位）", "精度：≈0.2±0.005 ratio" in ln)
    check("I7 证据/时效标签", "证据：verified/verified" in ln and "时效：current" in ln)

    # 日期回退：time_scope 缺省 → 评估冻结时点（task.as_of → assessment.as_of）
    p_asof = mk("SER2", body("SER2", "用评估日期兜底"), truth="T", relevance=1.0)
    ln2 = line_of(cc.compile_context(mk_task(as_of="2026-06-30"), [p_asof],
                                     budget_tokens=100000)["text"], "SER2")
    check("I8 无 time_scope 时日期回退 assessment.as_of（来自 task.as_of）",
          "日期：2026-06-30" in ln2, ln2[:120])

    # 日期回退：raw 无来源时用证据来源；无 as_of 时 _format_date 回退 evidence.verified_at
    p_va = mk("SER3", body("SER3", "用证据核验日期兜底"), truth="T", relevance=1.0,
              evidence=[{"source_id": "SX", "locator": "lx", "verified_at": "2026-05-05",
                         "stance": "supports", "verification": "verified", "trusted": True}],
              source_id="", locator="")
    ln3 = line_of(cc.compile_context(mk_task(), [p_va], budget_tokens=100000)["text"], "SER3")
    date_no_asof = cc._format_date(cc.pr.normalize_proposition(copy.deepcopy(p_va)), {})
    check("I9 raw 无来源时回退证据来源；无 as_of 时 _format_date 回退 evidence.verified_at",
          "来源：SX lx" in ln3 and date_no_asof == "2026-05-05",
          (ln3[:110], date_no_asof))

    # 全缺省
    p_min = mk("SER4", body("SER4", "缺省字段"), truth="U_NOREF", relevance=1.0,
               source_id="", locator="",
               scope="*", conditions=[])
    ln4 = line_of(cc.compile_context(mk_task(), [p_min], budget_tokens=100000)["text"], "SER4")
    check("I10 缺省：来源未注明/日期回退 as_of/条件无/范围未限定；无 as_of 时日期未注明",
          "来源：未注明" in ln4 and ("日期：" + AS_OF) in ln4
          and "条件：无" in ln4 and "范围：未限定" in ln4
          and cc._format_date(cc.pr.normalize_proposition(copy.deepcopy(p_min)), {})
          == "未注明", ln4[:160])

    # 时间字符串 "2026" 归一展示
    p_year = mk("SER5", body("SER5", "年度范围"), truth="T", relevance=1.0, time_scope="2026")
    ln5 = line_of(cc.compile_context(mk_task(), [p_year], budget_tokens=100000)["text"], "SER5")
    check("I11 time_scope=\"2026\" 归一显示为全年闭区间",
          "日期：2026-01-01~2026-12-31" in ln5, ln5[:120])


def test_precision_variants():
    variants = [
        ("PR1", {"value": 3, "unit": "", "relation": "eq"}, True, "精度：=3"),
        ("PR2", {"value": 0.2, "unit": "ratio", "relation": "approx", "tolerance": 0.005},
         True, "精度：≈0.2±0.005 ratio"),
        ("PR3", {"value": 20, "unit": "%", "relation": "gt"}, True, "精度：>20 %"),
        ("PR4", {"value": 20, "unit": "", "relation": "ge"}, True, "精度：≥20"),
        ("PR5", {"value": 10, "unit": "", "relation": "lt"}, True, "精度：<10"),
        ("PR6", {"value": 10, "unit": "", "relation": "le"}, True, "精度：≤10"),
        ("PR7", {"low": 1, "high": 3, "unit": "米", "relation": "between"}, True, "精度：1~3 米"),
        ("PR8", {"value": 5, "unit": "吨", "relation": "neq"}, True, "精度：≠5 吨"),
        ("PR9", 7, True, "精度：7"),
        ("PR10", "正常", True, "精度：正常"),
        ("PR11", {"value": 5, "unit": "吨", "relation": "gt"}, False, "精度：非(>5 吨)"),
    ]
    props = []
    for pid, obj, pol, _ in variants:
        props.append(mk(pid, body(pid, "精度变体 " + pid), es="verified", vs="verified",
                        temporal="current", truth="T", subject="主体" + pid, obj=obj,
                        polarity=pol, relevance=1.0))
    r = cc.compile_context(mk_task(), props, budget_tokens=100000)
    text = r["text"]
    for pid, _, _, expected in variants:
        ln = line_of(text, pid)
        check("I12[%s] %s" % (pid, expected), expected in ln, ln[ln.find("精度："):ln.find("精度：") + 40])
    check("I13 负极性条目同样完整输出且不被丢弃",
          "PR11" in r["manifest"]["included"] and "非(" in line_of(text, "PR11"))


def test_source_and_date_variants():
    # valid_from/valid_until 顶层回退
    p = mk("D1", body("D1", "顶层有效期"), truth="T", relevance=1.0, time_scope=None)
    p["valid_from"] = "2025-01-01"
    p["valid_until"] = "2025-12-31"
    ln = line_of(cc.compile_context(mk_task(), [p], budget_tokens=100000)["text"], "D1")
    check("I14 time_scope 缺省时回退顶层 valid_from/valid_until",
          "日期：2025-01-01~2025-12-31" in ln, ln[:120])

    # 只有 from 的 time_scope
    p2 = mk("D2", body("D2", "仅起点"), truth="T", relevance=1.0,
            time_scope={"from": "2026-02-01", "to": None})
    ln2 = line_of(cc.compile_context(mk_task(), [p2], budget_tokens=100000)["text"], "D2")
    check("I15 仅 from 的时间范围显示「自…」", "日期：自2026-02-01" in ln2, ln2[:120])

    # raw 有 source 但无 locator：来源仍展示 source
    p3 = mk("D3", body("D3", "仅有来源号"), es="verified", vs="verified", temporal="current",
            truth="T", relevance=1.0, source_id="ONLY-SRC", locator="")
    ln3 = line_of(cc.compile_context(mk_task(), [p3], budget_tokens=100000)["text"], "D3")
    check("I16 仅有 source_id 时来源展示 source_id", "来源：ONLY-SRC；" in ln3, ln3[:80])


# ================================================================ J. 返回结构 / 确定性
def test_structure_and_determinism():
    props = region_fixture()
    task = mk_task(question="冲突甲实体指标是多少？", task_type="general", budget=100000, tid="T-77")
    frozen_props = copy.deepcopy(props)
    frozen_task = copy.deepcopy(task)
    r1 = cc.compile_context(task, props)
    r2 = cc.compile_context(task, props)
    check("J1 返回顶层键精确",
          set(r1.keys()) == {"task_id", "task_type", "budget_tokens", "used_tokens",
                             "text", "regions", "manifest", "counts"}, sorted(r1.keys()))
    check("J2 manifest 键精确",
          set(r1["manifest"].keys()) == {"included", "dropped", "deduped", "counts",
                                         "tokens_by_region"}, sorted(r1["manifest"].keys()))
    check("J3 类型：budget/used int，counts 五键", isinstance(r1["budget_tokens"], int)
          and isinstance(r1["used_tokens"], int)
          and set(r1["counts"].keys()) == set(cc.REGIONS)
          and all(isinstance(r1["counts"][x], int) for x in cc.REGIONS))
    check("J4 task_id 透传", r1["task_id"] == "T-77")
    inc = r1["manifest"]["included"]
    check("J5 included 映射与 regions 列表一致",
          inc == {pid: reg for reg in cc.REGIONS for pid in r1["regions"][reg]})
    check("J6 同输入两次 text 逐字节相同",
          r1["text"].encode("utf-8") == r2["text"].encode("utf-8"))
    check("J7 同输入两次整个结果字典相等（键序/列表序一致）", r1 == r2)
    check("J8 同输入两次 JSON 序列化逐字节相同",
          json.dumps(r1, ensure_ascii=False, sort_keys=True).encode("utf-8")
          == json.dumps(r2, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    r3 = cc.compile_context(task, list(reversed(copy.deepcopy(props))))
    check("J9 输入顺序打乱后 text 与分区/计数/入选完全一致",
          r3["text"] == r1["text"] and r3["regions"] == r1["regions"]
          and r3["counts"] == r1["counts"] and r3["manifest"]["included"] == inc
          and r3["manifest"]["dropped"] == r1["manifest"]["dropped"], None)
    check("J10 不修改入参（props 与 task 均原样）",
          json.dumps(frozen_props, ensure_ascii=False, sort_keys=True)
          == json.dumps(props, ensure_ascii=False, sort_keys=True)
          and json.dumps(frozen_task, ensure_ascii=False, sort_keys=True)
          == json.dumps(task, ensure_ascii=False, sort_keys=True))
    check("J11 tokens_by_region 五键且全为非负 int",
          set(r1["manifest"]["tokens_by_region"].keys()) == set(cc.REGIONS)
          and all(isinstance(v, int) and v >= 0
                  for v in r1["manifest"]["tokens_by_region"].values()))
    check("J12 manifest.counts == counts", r1["manifest"]["counts"] == r1["counts"])


# ================================================================ L. assessment 兜底（真实模块）
def ev_prop(pid, text, value, evidence, *, subject=None, time_scope=None, relevance=1.0):
    """无 assessment 字段的命题（交给 compiler 调 assessment.assess_many 兜底）。"""
    return {
        "id": pid,
        "raw": {"text": text, "source_id": "S-" + pid, "locator": "doc:" + pid,
                "content_hash": None},
        "subject": subject if subject is not None else ("主体" + pid),
        "predicate": "指标",
        "object": {"value": value, "unit": "u", "relation": "eq"},
        "polarity": True,
        "scope": "合并口径",
        "time_scope": time_scope,
        "conditions": [],
        "evidence": evidence,
        "kind": "fact",
        "relevance": relevance,
    }


def ev(eid="e1", *, stance="supports", verification="verified", trusted=True,
       source_id="S1", locator="d:1"):
    return {"evidence_id": eid, "kind": "report", "source_id": source_id, "locator": locator,
            "stance": stance, "verification": verification, "trusted": trusted}


def test_assessment_fallback():
    try:
        from tf_dca_core import assessment as _asm  # noqa: F401
        available = True
    except Exception as exc:  # pragma: no cover
        available = False
        print("SKIP assessment 兜底集成测试（assessment 模块不可用：%r）" % (exc,))
    if not available:
        return
    cur = {"from": "2020-01-01", "to": "2099-12-31"}
    old = {"from": "2019-01-01", "to": "2020-01-01"}
    props = [
        ev_prop("P0", body("P0", "无证据"), 5, []),
        ev_prop("P1", body("P1", "自授信未 trusted 的验证项"), 5, [ev(trusted=False)]),
        ev_prop("P2", body("P2", "可信已核验支持 当前"), 5, [ev()], time_scope=cur),
        ev_prop("P3", body("P3", "未核验支持"), 5,
                [ev(trusted=False, verification="unverified")]),
        ev_prop("P4", body("P4", "可信已核验但过期"), 5, [ev()], time_scope=old),
        ev_prop("P6", body("P6", "可信已核验的未来计划"), 5, [ev()],
                time_scope={"from": "2030-01-01", "to": "2030-12-31"}),
        ev_prop("P5", body("P5", "支持与反对同时存在"), 5,
                [ev("e1"), ev("e2", stance="opposes")]),
        ev_prop("PA", body("PA", "实体X指标 10 已核验"), 10, [ev()], subject="实体X",
                time_scope=cur),
        ev_prop("PB", body("PB", "实体X指标 20 已核验"), 20, [ev()], subject="实体X",
                time_scope=cur),
        ev_prop("PC", body("PC", "实体Y指标 10 未核验"), 10,
                [ev(trusted=False, verification="unverified")], subject="实体Y"),
        ev_prop("PD", body("PD", "实体Y指标 20 未核验"), 20,
                [ev(trusted=False, verification="unverified")], subject="实体Y"),
    ]
    frozen = copy.deepcopy(props)
    r = cc.compile_context(mk_task(question="实体指标"), props, budget_tokens=100000)
    text = r["text"]
    exp = {
        "core": {"P2", "P6"},
        "support": {"P1", "P3", "P4"},
        "conflict": {"P5", "PA", "PB", "PC", "PD"},
        "unknown": {"P0"},
        "supplement": set(),
    }
    for reg in cc.REGIONS:
        check("L1[%s] 无 assessment 的命题经 assess_many 兜底后归属正确" % reg,
              set(r["regions"][reg]) == exp[reg], sorted(r["regions"][reg]))
    check("L2 兜底后标签正确：P2 [T]、P1/P3 [支持-未核验]、P4 [S-过期]、P5/PA/PC [冲突]、P0 [未知-U_NOREF]",
          line_of(text, "P2").startswith("- [T] ")
          and line_of(text, "P1").startswith("- [支持-未核验] ")
          and line_of(text, "P3").startswith("- [支持-未核验] ")
          and line_of(text, "P4").startswith("- [S-过期] ")
          and line_of(text, "P5").startswith("- [冲突] ")
          and line_of(text, "PA").startswith("- [冲突] ")
          and line_of(text, "PC").startswith("- [冲突] ")
          and line_of(text, "P0").startswith("- [未知-U_NOREF] "),
          [line_of(text, x)[:16] for x in ("P2", "P1", "P4", "P5", "P0")])
    check("L3 自授信/未核验支持不得进 core；已核验冲突双方也不得进 core",
          set(r["regions"]["core"]) == {"P2", "P6"}, r["regions"]["core"])
    check("L3a 未来计划虽经核验，但不得用普通 [T] 标签表达",
          line_of(text, "P6").startswith("- [T-未来] "), line_of(text, "P6")[:30])
    check("L4 兜底路径也不修改入参", json.dumps(frozen, ensure_ascii=False, sort_keys=True)
          == json.dumps(props, ensure_ascii=False, sort_keys=True))

    # 混合：带调用方 assessment 与无 assessment 的命题都按 evidence 重算
    pre = mk("PRE", body("PRE", "已有伪造评估但实际已核验的条目"), truth="T", relevance=1.0,
             forged=forged_assessment("U_NOREF", "unknown", "unverified", "unknown"))
    raw = ev_prop("RAW", body("RAW", "无评估且无证据的条目"), 5, [])
    forged_only = mk("FORGED", body("FORGED", "伪造评估 T 但无证据"), truth="U_NOREF",
                     relevance=1.0, forged=forged_assessment("T"))
    r2 = cc.compile_context(mk_task(question="条目"), [pre, raw, forged_only],
                            budget_tokens=100000)
    check("L5 混合场景：带 assessment 的条目也按 evidence 重算（PRE 实为 core，FORGED 伪 T 落 unknown）",
          r2["regions"]["core"] == ["PRE"]
          and set(r2["regions"]["unknown"]) == {"RAW", "FORGED"},
          (r2["regions"]["core"], r2["regions"]["unknown"]))


# ================================================================ main
def main():
    test_constants_and_tokens()
    test_empty_and_task_fields()
    test_region_assignment()
    test_core_guard_and_trust()
    test_conflict_priority_over_supplement()
    test_dedup()
    test_dedup_evidence_recompute_x1()
    test_dedup_authoritative_source_x5()
    test_x3_tag_by_evidence_status()
    test_as_of_precedence()
    test_conflict_atomicity_all_budgets()
    test_low_relevance_conflict_group()
    test_relevance()
    test_scoring_helpers()
    test_task_type_selection()
    test_relevance_dominates_task_bonus()
    test_protected_pass_inference()
    test_protected_pass_conflict_atomic()
    test_long_prop_not_truncated()
    test_serialization_metadata()
    test_precision_variants()
    test_source_and_date_variants()
    test_structure_and_determinism()
    test_assessment_fallback()
    print("\n==== %d passed, %d failed ====" % (len(PASS), len(FAIL)))
    if FAIL:
        print("FAILED:")
        for n in FAIL:
            print("  - " + n)
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
