# -*- coding: utf-8 -*-
"""评估层单测（2026-12-31，assessor）。

跑法（仓根）：python tests/test_assessment.py
  · 只测 tf_dca_core/assessment.py（及其与 proposition/logic 的衔接），标准库，
    不联网、不写文件。退出码 0 = 全部通过；任一 check 失败 → 退出码 1。

覆盖（规格 docs/COMPILER-SPEC-20261231.md 第 0/1/3/5 节与 task-3）：
  A. 固定接口/枚举
  B. evidence_status：空→unknown；仅未核验支持→supported；已核验支持→verified；
     已核验反对→opposed；支持+反对（各种核验组合）→conflicted；无来源→
     unverifiable；trusted=False/缺失的自授信不生效；failed/timeout/unparsed；
     require_trusted=False；invalid stance / 非 dict
  C. 九态投影：U_NOREF / U_UNCOVERED / T / F / X / S / U_TIMEOUT / U_UNPARSED，
     timeout 规则优先、直接调 derive_legacy 的每一条规则与回退
  D. temporal_status：current/expired/future/unknown；time_scope 字符串；
     顶层 valid_from/valid_until；多约束取交；无日期；非法日期
  E. assess：不改入参（deepcopy）、顶层 truth_status、固定字段、as_of 冻结、
     非法 as_of 抛 ValueError、未来已核验不降级、过期降 S
  F. assess_many：单条 unknown、跨组 unrelated、equivalent、contradicts（极性/数值）、
     implies/implied_by、compatible、多对照优先级、as_of 透传、不改入参
  G. 与 logic.atom_value 的衔接（未核验/冲突/过期→U；已核验支持→T；反对→F）
"""
import copy
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tf_dca_core import assessment as asm   # noqa: E402
from tf_dca_core import logic as lg         # noqa: E402
from tf_dca_core import contract as ct      # noqa: E402

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print("%s %-78s %s" % ("PASS" if ok else "FAIL", name, str(detail)[:110]))


def raises(exc, fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except exc:
        return True
    except Exception:
        return False
    return False


def make(**over):
    """规格第 1 节示例命题的可变副本（2026 年窗口，默认无证据）。"""
    p = {
        "id": "P-001",
        "raw": {"text": "公司A 2026 年营收增长约 20%", "source_id": "S1",
                "locator": "doc:3", "content_hash": "sha256:abc"},
        "subject": "公司A", "predicate": "revenue_growth",
        "object": {"value": 0.20, "unit": "ratio", "relation": "approx",
                   "tolerance": 0.005},
        "polarity": True, "scope": "合并口径",
        "time_scope": {"from": "2026-01-01", "to": "2026-12-31"},
        "conditions": [], "evidence": [], "assessment": {}, "kind": "fact",
    }
    p.update(over)
    return p


def ev(stance="supports", verification="unverified", trusted=False,
       source_id="S1", locator="doc:3", **over):
    e = {"evidence_id": "E1", "kind": "report", "source_id": source_id,
         "locator": locator, "content_hash": "sha256:abc", "stance": stance,
         "verification": verification, "trusted": trusted,
         "observed_at": "2026-12-01"}
    e.update(over)
    return e


def no_trusted(**kw):
    e = ev(**kw)
    e.pop("trusted", None)
    return e


VSUP = ev(stance="supports", verification="verified", trusted=True)
VOPP = ev(stance="opposes", verification="verified", trusted=True)
USUP = ev(stance="supports", verification="unverified", trusted=False)
UOPP = ev(stance="opposes", verification="unverified", trusted=False)
ES = asm.EVIDENCE_STATUSES
NINE = ct.TRUTH_STATES


def legacy(evidence, **prop_over):
    """assess 一条命题 → (assessment, 返回的命题)。"""
    out = asm.assess(make(evidence=evidence, **prop_over), as_of="2026-12-30")
    return out["assessment"], out


# ================================================================ A. 接口
print("== A. 接口/枚举 ==")
check("A1 EVIDENCE_STATUSES 枚举与顺序",
      ES == ("verified", "supported", "opposed", "conflicted", "insufficient",
             "unknown", "unverifiable"), ES)
for fn_name in ("assess", "assess_many", "evidence_status", "temporal_status",
                "derive_legacy"):
    check("A2 接口存在: %s" % fn_name, callable(getattr(asm, fn_name, None)))
a0, o0 = legacy([])
check("A3 assessment 含固定字段",
      all(k in a0 for k in ("logical_relation", "evidence_status",
                            "verification_status", "temporal_status",
                            "truth_status", "why")), sorted(a0))
check("A4 why 是非空字符串列表",
      isinstance(a0["why"], list) and a0["why"]
      and all(isinstance(x, str) and x for x in a0["why"]), len(a0["why"]))
check("A5 顶层 truth_status 与 assessment 一致",
      o0["truth_status"] == a0["truth_status"], o0["truth_status"])
check("A6 单条 logical_relation 默认 unknown",
      a0["logical_relation"] == "unknown", a0["logical_relation"])
check("A7 assessment.as_of 记录冻结日期",
      a0.get("as_of") == "2026-12-30", a0.get("as_of"))


# ================================================================ B. evidence_status
print("\n== B. evidence_status ==")
check("B1 空证据 → unknown", asm.evidence_status([]) == "unknown")
check("B2 evidence 非列表 → unknown", asm.evidence_status(None) == "unknown")
a, o = legacy([])
check("B3 空证据 → U_NOREF", (a["evidence_status"], a["truth_status"]) ==
      ("unknown", "U_NOREF"), (a["evidence_status"], a["truth_status"]))
a, _ = legacy([USUP])
check("B4 仅未核验支持 → supported / U_UNCOVERED（不冒充 T）",
      (a["evidence_status"], a["truth_status"]) == ("supported", "U_UNCOVERED"),
      (a["evidence_status"], a["truth_status"]))
check("B5 未核验支持 verification_status=unverified",
      a["verification_status"] == "unverified", a["verification_status"])
a, _ = legacy([no_trusted(stance="supports", verification="unverified")])
check("B6 trusted 缺省按 False（普通候选不可自授信）→ supported/U_UNCOVERED",
      (a["evidence_status"], a["truth_status"]) == ("supported", "U_UNCOVERED"),
      (a["evidence_status"], a["truth_status"]))
a, _ = legacy([VSUP])
check("B7 已核验支持 → verified / T",
      (a["evidence_status"], a["verification_status"], a["truth_status"]) ==
      ("verified", "verified", "T"),
      (a["evidence_status"], a["verification_status"], a["truth_status"]))
a, _ = legacy([ev(verification="verified", trusted=False)])
check("B8 trusted=False 的自授信不生效 → supported/U_UNCOVERED",
      (a["evidence_status"], a["verification_status"], a["truth_status"]) ==
      ("supported", "unverified", "U_UNCOVERED"),
      (a["evidence_status"], a["verification_status"], a["truth_status"]))
a, _ = legacy([no_trusted(verification="verified")])
check("B9 trusted 缺失的自授信不生效 → supported/U_UNCOVERED",
      (a["evidence_status"], a["verification_status"], a["truth_status"]) ==
      ("supported", "unverified", "U_UNCOVERED"),
      (a["evidence_status"], a["verification_status"], a["truth_status"]))
a, _ = legacy([VOPP])
check("B10 已核验反对 → opposed / F",
      (a["evidence_status"], a["verification_status"], a["truth_status"]) ==
      ("opposed", "verified", "F"),
      (a["evidence_status"], a["verification_status"], a["truth_status"]))

# 回归：无来源/非法 stance 的自报核验不能污染另一条未核验反对证据。
a, _ = legacy([
    ev(stance="supports", verification="verified", trusted=True,
       source_id="", locator=""),
    ev(stance="opposes", verification="unverified", trusted=False,
       source_id="S2", locator="doc:9"),
])
check("B10a 无来源 verified 不得让未核验 opposed 升级为 F",
      (a["evidence_status"], a["verification_status"], a["truth_status"]) ==
      ("opposed", "unverified", "U_UNCOVERED"),
      (a["evidence_status"], a["verification_status"], a["truth_status"]))

a, _ = legacy([
    ev(stance="not-a-stance", verification="verified", trusted=True),
    ev(stance="opposes", verification="unverified", trusted=False,
       source_id="S2", locator="doc:9"),
])
check("B10b 非法 stance 的 verified 不得污染反对证据",
      (a["evidence_status"], a["verification_status"], a["truth_status"]) ==
      ("opposed", "unverified", "U_UNCOVERED"),
      (a["evidence_status"], a["verification_status"], a["truth_status"]))
a, _ = legacy([UOPP])
check("B11 未核验反对 → opposed / U_UNCOVERED（不得当 F）",
      (a["evidence_status"], a["verification_status"], a["truth_status"]) ==
      ("opposed", "unverified", "U_UNCOVERED"),
      (a["evidence_status"], a["verification_status"], a["truth_status"]))
for tag, items in (
    ("已核验支持+已核验反对", [VSUP, VOPP]),
    ("已核验支持+未核验反对", [VSUP, ev(stance="opposes")]),
    ("未核验支持+已核验反对", [ev(stance="supports"), VOPP]),
    ("未核验支持+未核验反对", [USUP, UOPP]),
):
    a, _ = legacy(items)
    check("B12 %s → conflicted / X" % tag,
          (a["evidence_status"], a["truth_status"]) == ("conflicted", "X"),
          (a["evidence_status"], a["truth_status"]))
a, _ = legacy([VSUP, USUP])
check("B13 多条支持（含一条已核验）→ verified / T",
      (a["evidence_status"], a["truth_status"]) == ("verified", "T"),
      (a["evidence_status"], a["truth_status"]))
a, _ = legacy([VSUP, ev(stance="opposes", verification="failed")])
check("B14 failed 证据不构成反对，不拉低已核验支持 → verified / T",
      (a["evidence_status"], a["truth_status"]) == ("verified", "T"),
      (a["evidence_status"], a["truth_status"]))
a, _ = legacy([ev(stance="supports", verification="verified", trusted=True,
                  source_id="", locator="")])
check("B15 无 source/locator（即使 trusted+verified）→ unverifiable / U_NOREF",
      (a["evidence_status"], a["truth_status"]) == ("unverifiable", "U_NOREF"),
      (a["evidence_status"], a["truth_status"]))
check("B16 无来源的自报 verified 不得抬高 verification_status",
      a["verification_status"] == "unverified", a["verification_status"])
a, _ = legacy([ev(stance="supports", verification="verified", trusted=True,
                  source_id="", locator=""),
               USUP])
check("B17 无来源支持不计入；仅剩未核验支持 → supported / U_UNCOVERED",
      (a["evidence_status"], a["truth_status"]) == ("supported", "U_UNCOVERED"),
      (a["evidence_status"], a["truth_status"]))
a, _ = legacy([ev(stance="supports", verification="verified", trusted=True,
                  no_source=True)])
check("B18 no_source 标记 → unverifiable / U_NOREF",
      (a["evidence_status"], a["truth_status"]) == ("unverifiable", "U_NOREF"),
      (a["evidence_status"], a["truth_status"]))
a, _ = legacy([ev(stance="supports", verification="verified", trusted=True,
                  no_source=False)])
check("B19 no_source=False 且有来源 → verified / T",
      (a["evidence_status"], a["truth_status"]) == ("verified", "T"),
      (a["evidence_status"], a["truth_status"]))
a, _ = legacy([ev(stance="supports", verification="failed")])
check("B20 只剩 failed → unverifiable / U_NOREF，verification_status=failed",
      (a["evidence_status"], a["verification_status"], a["truth_status"]) ==
      ("unverifiable", "failed", "U_NOREF"),
      (a["evidence_status"], a["verification_status"], a["truth_status"]))
a, _ = legacy([ev(stance="supports", verification="timeout")])
check("B21 只剩 timeout → unverifiable / U_TIMEOUT，verification_status=timeout",
      (a["evidence_status"], a["verification_status"], a["truth_status"]) ==
      ("unverifiable", "timeout", "U_TIMEOUT"),
      (a["evidence_status"], a["verification_status"], a["truth_status"]))
a, _ = legacy([ev(stance="supports", verification="unparsed")])
check("B22 只剩 unparsed → unverifiable / U_UNPARSED，verification_status=unparsed",
      (a["evidence_status"], a["verification_status"], a["truth_status"]) ==
      ("unverifiable", "unparsed", "U_UNPARSED"),
      (a["evidence_status"], a["verification_status"], a["truth_status"]))
a, _ = legacy([ev(verification="timeout", evidence_id="E1"),
               ev(verification="unparsed", evidence_id="E2")])
check("B23 timeout 与 unparsed 并存 → U_TIMEOUT（timeout 优先）、vs=timeout",
      (a["truth_status"], a["verification_status"]) == ("U_TIMEOUT", "timeout"),
      (a["truth_status"], a["verification_status"]))
a, _ = legacy([ev(verification="failed", evidence_id="E1"),
               ev(verification="timeout", evidence_id="E2")])
check("B24 failed 与 timeout 并存 → vs=failed，但九态 U_TIMEOUT（规则 1 优先）",
      (a["verification_status"], a["truth_status"]) == ("failed", "U_TIMEOUT"),
      (a["verification_status"], a["truth_status"]))
a, _ = legacy([VSUP, ev(stance="opposes", verification="timeout", evidence_id="E2")])
check("B25 已核验支持 + 一条 timeout → 九态仍 U_TIMEOUT（规则 1 高于规则 5）",
      (a["evidence_status"], a["truth_status"]) == ("verified", "U_TIMEOUT"),
      (a["evidence_status"], a["truth_status"]))
a, _ = legacy([ev(stance="weird")])
check("B26 stance 非法 → unverifiable / U_NOREF",
      (a["evidence_status"], a["truth_status"]) == ("unverifiable", "U_NOREF"),
      (a["evidence_status"], a["truth_status"]))
a, _ = legacy([None, "not-a-dict"])
check("B27 非 dict 证据项 → 无效 → unverifiable",
      (a["evidence_status"], a["truth_status"]) == ("unverifiable", "U_NOREF"),
      (a["evidence_status"], a["truth_status"]))
a, _ = legacy([ev(stance="Supports", verification="Verified", trusted=True)])
check("B28 stance/verification 大小写/空白宽容 → verified / T",
      (a["evidence_status"], a["truth_status"]) == ("verified", "T"),
      (a["evidence_status"], a["truth_status"]))
a, _ = legacy([ev(stance="supports", verification="verified", trusted=True,
                  source_id="S1", locator="")])
check("B29 只有 source_id（无 locator）也算有来源 → verified / T",
      (a["evidence_status"], a["truth_status"]) == ("verified", "T"),
      (a["evidence_status"], a["truth_status"]))
a, _ = legacy([ev(stance="supports", verification="verified", trusted=True,
                  source_id="", locator="doc:3")])
check("B30 只有 locator（无 source_id）也算有来源 → verified / T",
      (a["evidence_status"], a["truth_status"]) == ("verified", "T"),
      (a["evidence_status"], a["truth_status"]))
check("B31 require_trusted=False：trusted=False+verified → verified",
      asm.evidence_status([ev(verification="verified", trusted=False)],
                          require_trusted=False) == "verified")
check("B32 require_trusted=False：trusted 缺失+verified → verified",
      asm.evidence_status([no_trusted(verification="verified")],
                          require_trusted=False) == "verified")
a2 = asm.assess(make(evidence=[ev(verification="verified", trusted=False)]),
                as_of="2026-12-30", require_trusted=False)
check("B33 assess(require_trusted=False) 仅测试口径 → T（默认口径下为 U_UNCOVERED）",
      (a2["assessment"]["truth_status"], a2["truth_status"]) == ("T", "T"),
      a2["truth_status"])
check("B34 require_trusted=False 仍要求 source：无来源 → unverifiable",
      asm.evidence_status([ev(verification="verified", source_id="",
                              locator="")], require_trusted=False) == "unverifiable")
check("B35 evidence 自身 valid_until 不参与 evidence_status（规格未列证据级时效）",
      asm.evidence_status([ev(verification="verified", trusted=True,
                              valid_until="2020-01-01")],
                          as_of="2026-12-30") == "verified")
a, _ = legacy([ev(verification="verified", trusted=True, valid_until="2020-01-01")])
check("B36 同上经 assess：序命题窗口内 → 仍 verified / T",
      (a["evidence_status"], a["truth_status"]) == ("verified", "T"),
      (a["evidence_status"], a["truth_status"]))
check("B37 evidence_status 返回枚举止于 EVIDENCE_STATUSES",
      all(asm.evidence_status(x) in ES for x in
          ([], [USUP], [VSUP], [VOPP], [VSUP, VOPP], [None], [ev(verification="failed")])))


# ================================================================ C. 九态投影
print("\n== C. 九态投影 derive_legacy ==")
clean = make(evidence=[])
for tag, assessment, expect in (
    ("conflicted → X", {"evidence_status": "conflicted",
                        "verification_status": "verified"}, "X"),
    ("unknown → U_NOREF", {"evidence_status": "unknown"}, "U_NOREF"),
    ("unverifiable → U_NOREF", {"evidence_status": "unverifiable"}, "U_NOREF"),
    ("verified+expired → S", {"evidence_status": "verified",
                              "verification_status": "verified",
                              "temporal_status": "expired"}, "S"),
    ("verified+current → T", {"evidence_status": "verified",
                              "verification_status": "verified",
                              "temporal_status": "current"}, "T"),
    ("verified+future → T", {"evidence_status": "verified",
                             "verification_status": "verified",
                             "temporal_status": "future"}, "T"),
    ("verified+unknown 时间 → T", {"evidence_status": "verified",
                                  "verification_status": "verified",
                                  "temporal_status": "unknown"}, "T"),
    ("opposed+verified 声明但无已核验反对证据 → U_UNCOVERED",
     {"evidence_status": "opposed", "verification_status": "verified",
      "temporal_status": "current"}, "U_UNCOVERED"),
    ("opposed+unverified → U_UNCOVERED", {"evidence_status": "opposed",
                                          "verification_status": "unverified",
                                          "temporal_status": "current"},
     "U_UNCOVERED"),
    ("supported → U_UNCOVERED", {"evidence_status": "supported",
                                 "verification_status": "unverified",
                                 "temporal_status": "current"},
     "U_UNCOVERED"),
    ("supported+verification verified → U_UNCOVERED",
     {"evidence_status": "supported", "verification_status": "verified",
      "temporal_status": "current"}, "U_UNCOVERED"),
    ("supported+expired → U_UNCOVERED（只有 verified 才降 S）",
     {"evidence_status": "supported", "verification_status": "unverified",
      "temporal_status": "expired"}, "U_UNCOVERED"),
    ("insufficient → U_UNCOVERED（落到其它）",
     {"evidence_status": "insufficient", "temporal_status": "current"},
     "U_UNCOVERED"),
):
    r = asm.derive_legacy(assessment, clean)
    check("C1 %s" % tag, r == expect, r)

p_timeout = make(evidence=[ev(verification="timeout")])
check("C2 规则 1 优先于 conflicted：timeout+conflicted → U_TIMEOUT",
      asm.derive_legacy({"evidence_status": "conflicted"}, p_timeout) == "U_TIMEOUT")
p_unparsed = make(evidence=[ev(verification="unparsed")])
check("C3 规则 1 优先于 conflicted：unparsed+conflicted → U_UNPARSED",
      asm.derive_legacy({"evidence_status": "conflicted"}, p_unparsed) == "U_UNPARSED")
p_both = make(evidence=[ev(verification="unparsed", evidence_id="E1"),
                        ev(verification="timeout", evidence_id="E2")])
check("C4 timeout 与 unparsed 并存 → U_TIMEOUT",
      asm.derive_legacy({}, p_both) == "U_TIMEOUT")
p_mixed = make(evidence=[VSUP, ev(verification="unparsed", evidence_id="E2")])
check("C5 已核验支持 + unparsed 项 → U_UNPARSED（规则 1）",
      asm.derive_legacy({"evidence_status": "verified",
                         "verification_status": "verified",
                         "temporal_status": "current"}, p_mixed) == "U_UNPARSED")
check("C6 derive_legacy 回退：空 assessment + 已核验支持 → T",
      asm.derive_legacy({}, make(evidence=[VSUP])) == "T")
check("C7 derive_legacy 回退：空 assessment + 已核验支持 + 过期窗口 → S",
      asm.derive_legacy({}, make(evidence=[VSUP], time_scope={
          "from": "2020-01-01", "to": "2020-12-31"})) == "S")
check("C8 derive_legacy 回退：空 assessment + 未核验支持 → U_UNCOVERED",
      asm.derive_legacy({}, make(evidence=[USUP])) == "U_UNCOVERED")
check("C9 derive_legacy 返回九态之一",
      all(asm.derive_legacy(x, clean) in NINE for x in
          ({"evidence_status": s} for s in ES)),
      NINE)
_before_a, _before_p = copy.deepcopy(a0), copy.deepcopy(clean)
asm.derive_legacy(a0, clean)
check("C10 derive_legacy 不修改入参",
      a0 == _before_a and clean == _before_p)


# ================================================================ D. temporal_status
print("\n== D. temporal_status ==")
ts_default = make()
check("D1 2026 窗口，as_of=2026-06-01 → current",
      asm.temporal_status(ts_default, as_of="2026-06-01") == "current")
check("D2 2026 窗口，as_of=2027-01-01 → expired",
      asm.temporal_status(ts_default, as_of="2027-01-01") == "expired")
check("D3 2026 窗口，as_of=2025-12-31 → future",
      asm.temporal_status(ts_default, as_of="2025-12-31") == "future")
check("D4 边界：as_of=from 当天 → current",
      asm.temporal_status(ts_default, as_of="2026-01-01") == "current")
check("D5 边界：as_of=to 当天 → current",
      asm.temporal_status(ts_default, as_of="2026-12-31") == "current")
check("D6 边界：as_of=to+1 天 → expired",
      asm.temporal_status(ts_default, as_of="2027-01-01") == "expired")
check("D7 time_scope=None → unknown",
      asm.temporal_status(make(time_scope=None), as_of="2026-06-01") == "unknown")
check("D8 无 time_scope 键 → unknown",
      asm.temporal_status({"subject": "x"}, as_of="2026-06-01") == "unknown")
check("D9 time_scope=\"2026\"：年内 current",
      asm.temporal_status(make(time_scope="2026"), as_of="2026-06-01") == "current")
check("D10 time_scope=\"2026\"：2027 → expired",
      asm.temporal_status(make(time_scope="2026"), as_of="2027-01-01") == "expired")
check("D11 time_scope=\"2026\"：2025 → future",
      asm.temporal_status(make(time_scope="2026"), as_of="2025-12-31") == "future")
check("D12 time_scope=\"2026-02\"：2026-02-28 current",
      asm.temporal_status(make(time_scope="2026-02"), as_of="2026-02-28") == "current")
check("D13 time_scope=\"2026-02\"：2026-03-01 expired",
      asm.temporal_status(make(time_scope="2026-02"), as_of="2026-03-01") == "expired")
check("D14 time_scope=\"2026-02\"：2026-01-31 future",
      asm.temporal_status(make(time_scope="2026-02"), as_of="2026-01-31") == "future")
_vfu = make(time_scope=None, valid_from="2026-03-01", valid_until="2026-09-30")
check("D15 仅顶层 valid_from/valid_until：区间内 current",
      asm.temporal_status(_vfu, as_of="2026-06-01") == "current")
check("D16 仅顶层 valid_from/valid_until：早于 from → future",
      asm.temporal_status(_vfu, as_of="2026-02-28") == "future")
check("D17 仅顶层 valid_from/valid_until：晚于 until → expired",
      asm.temporal_status(_vfu, as_of="2026-10-01") == "expired")
check("D18 仅 valid_until 且已过 → expired",
      asm.temporal_status(make(time_scope=None, valid_until="2026-12-31"),
                          as_of="2027-01-01") == "expired")
check("D19 仅 valid_from 且未到 → future",
      asm.temporal_status(make(time_scope=None, valid_from="2027-01-01"),
                          as_of="2026-12-31") == "future")
check("D20 多约束取交：time_scope.to=2030 但 valid_until=2026 → 2027 expired",
      asm.temporal_status(make(time_scope={"from": "2026-01-01",
                                          "to": "2030-12-31"},
                               valid_until="2026-12-31"),
                          as_of="2027-01-01") == "expired")
check("D21 多约束取交：valid_from=2027 晚于 time_scope.from → 2026-06 future",
      asm.temporal_status(make(time_scope={"from": "2026-01-01",
                                          "to": "2030-12-31"},
                               valid_from="2027-01-01"),
                          as_of="2026-06-01") == "future")
check("D22 非法日期全部忽略 → unknown",
      asm.temporal_status(make(time_scope={"from": "2026-02-30",
                                           "to": "not-a-date"}),
                          as_of="2026-06-01") == "unknown")
check("D23 一端非法时用另一端：from 非法、to=2026-12-31 → current",
      asm.temporal_status(make(time_scope={"from": "2026-02-30",
                                           "to": "2026-12-31"}),
                          as_of="2026-06-01") == "current")
check("D24 as_of 接受 datetime.date",
      asm.temporal_status(make(), as_of=datetime.date(2027, 1, 1)) == "expired")
check("D25 as_of 缺省用今天（2000..2099 窗口必然 current）",
      asm.temporal_status(make(time_scope={"from": "2000-01-01",
                                           "to": "2099-12-31"})) == "current")
for bad in ("2026-13-45", "2026-02-30", "yesterday", 20261230):
    check("D26 非法 as_of 抛 ValueError: %r" % (bad,),
          raises(ValueError, asm.temporal_status, make(), as_of=bad))
check("D27 temporal_status 非 dict 抛 TypeError",
      raises(TypeError, asm.temporal_status, None, as_of="2026-06-01"))
check("D28 已核验支持 + future：规格未要求降级 → 仍 T",
      legacy([VSUP], time_scope={"from": "2030-01-01",
                                 "to": "2030-12-31"})[0]["truth_status"] == "T")
a, _ = legacy([VSUP], time_scope={"from": "2030-01-01", "to": "2030-12-31"})
check("D29 已核验支持 + future：temporal_status=future、evidence_status=verified",
      (a["temporal_status"], a["evidence_status"]) == ("future", "verified"),
      (a["temporal_status"], a["evidence_status"]))
a, _ = legacy([VSUP], time_scope=None)
check("D30 已核验支持 + 无日期：temporal_status=unknown、truth_status=T",
      (a["temporal_status"], a["truth_status"]) == ("unknown", "T"),
      (a["temporal_status"], a["truth_status"]))
a, _ = legacy([VSUP], time_scope={"from": "2020-01-01", "to": "2020-12-31"})
check("D31 已核验支持 + 过期：verified+expired → S",
      (a["temporal_status"], a["truth_status"]) == ("expired", "S"),
      (a["temporal_status"], a["truth_status"]))
a, _ = legacy([USUP], time_scope={"from": "2020-01-01", "to": "2020-12-31"})
check("D32 未核验支持 + 过期：仍 U_UNCOVERED（S 只给 verified）",
      (a["temporal_status"], a["truth_status"]) == ("expired", "U_UNCOVERED"),
      (a["temporal_status"], a["truth_status"]))
a, _ = legacy([VOPP], time_scope={"from": "2020-01-01", "to": "2020-12-31"})
check("D33 已核验反对 + 过期：规则 4 不含 opposed → 仍 F",
      (a["temporal_status"], a["truth_status"]) == ("expired", "F"),
      (a["temporal_status"], a["truth_status"]))
a, _ = legacy([VSUP], valid_until="2026-06-30")
check("D34 顶层 valid_until 过期 → S（不依赖 time_scope）",
      (a["temporal_status"], a["truth_status"]) == ("expired", "S"),
      (a["temporal_status"], a["truth_status"]))


# ================================================================ E. assess 提交/冻结
print("\n== E. assess：副本 / 冻结 / as_of ==")
p_in = make(evidence=[VSUP])
p_before = copy.deepcopy(p_in)
out = asm.assess(p_in, as_of="2026-12-30")
check("E1 assess 不修改入参（deepcopy）", p_in == p_before)
check("E2 入参未被写入 assessment / truth_status",
      p_in["assessment"] == {} and "truth_status" not in p_in)
check("E3 返回的是副本", out is not p_in and out["evidence"] is not p_in["evidence"])
out["evidence"][0]["trusted"] = False
out["assessment"]["truth_status"] = "X"
out["raw"]["text"] = "changed"
out["truth_status"] = "X"
check("E4 修改返回值不影响入参", p_in == p_before)
check("E5 顶层 truth_status 为九态之一", out["truth_status"] in NINE)
check("E6 通过 as_of 冻结时间（不读真实 now）：as_of=2027 → expired，注记 S",
      asm.assess(make(evidence=[VSUP]), as_of="2027-01-01")["truth_status"] == "S")
check("E7 同一命题 as_of=2026-06-01 → T（同一窗口，仅 as_of 改变）",
      asm.assess(make(evidence=[VSUP]), as_of="2026-06-01")["truth_status"] == "T")
check("E8 同一命题 as_of=2025-06-01 → future 但九态仍 T",
      asm.assess(make(evidence=[VSUP]), as_of="2025-06-01")["truth_status"] == "T")
check("E9 非法 as_of 使 assess 抛 ValueError",
      raises(ValueError, asm.assess, make(), as_of="not-a-date"))
check("E10 assess 非 dict 抛 TypeError", raises(TypeError, asm.assess, None))
check("E11 assess 接受 as_of=date",
      asm.assess(make(evidence=[VSUP]), as_of=datetime.date(2026, 6, 1))[
          "assessment"]["as_of"] == "2026-06-01")
# 九态投影总表：每个场景 truth_status 都在九态枚举内
_cases = [
    ([], {}), ([USUP], {}), ([VSUP], {}), ([VOPP], {}), ([VSUP, VOPP], {}),
    ([VSUP], {"time_scope": {"from": "2020-01-01", "to": "2020-12-31"}}),
    ([VSUP], {"time_scope": {"from": "2030-01-01", "to": "2030-12-31"}}),
    ([ev(verification="timeout")], {}), ([ev(verification="unparsed")], {}),
    ([UOPP], {}), ([USUP, UOPP], {}),
]
_states = [asm.assess(make(evidence=e, **kw), as_of="2026-12-30")["truth_status"]
           for e, kw in _cases]
check("E12 各场景 truth_status 均落在旧九态枚举内",
      all(s in NINE for s in _states), _states)
check("E13 九态覆盖：T/F/X/S/U_NOREF/U_UNCOVERED/U_TIMEOUT/U_UNPARSED 都实际产出",
      set(_states) >= {"T", "F", "X", "S", "U_NOREF", "U_UNCOVERED",
                       "U_TIMEOUT", "U_UNPARSED"}, sorted(set(_states)))


# ================================================================ F. assess_many
print("\n== F. assess_many ==")
check("F1 空列表 → []", asm.assess_many([], as_of="2026-12-30") == [])


def eqprop(pid, value=0.20, polarity=True, **over):
    return make(id=pid, polarity=polarity,
                object={"value": value, "unit": "ratio", "relation": "eq"},
                **over)


out1 = asm.assess_many([eqprop("P-1", evidence=[USUP])], as_of="2026-12-30")
check("F2 单条无对照 → logical_relation=unknown",
      out1[0]["assessment"]["logical_relation"] == "unknown",
      out1[0]["assessment"]["logical_relation"])
check("F3 单条：未核验支持 → supported / U_UNCOVERED",
      (out1[0]["assessment"]["evidence_status"],
       out1[0]["truth_status"]) == ("supported", "U_UNCOVERED"))

cross = asm.assess_many([make(id="P-1"), make(id="P-2", predicate="profit_growth")],
                        as_of="2026-12-30")
check("F4 跨组 → 双方 unrelated",
      [x["assessment"]["logical_relation"] for x in cross] ==
      ["unrelated", "unrelated"],
      [x["assessment"]["logical_relation"] for x in cross])

same_group = [eqprop("P-1", 0.20, True), eqprop("P-2", 0.20, True)]
out = asm.assess_many(same_group, as_of="2026-12-30")
check("F5 同组同值同极性 → 双方 equivalent",
      [x["assessment"]["logical_relation"] for x in out] ==
      ["equivalent", "equivalent"],
      [x["assessment"]["logical_relation"] for x in out])

out = asm.assess_many([eqprop("P-1", 0.20, True), eqprop("P-2", 0.20, False)],
                      as_of="2026-12-30")
check("F6 同组极性相反 → 双方 contradicts",
      [x["assessment"]["logical_relation"] for x in out] ==
      ["contradicts", "contradicts"],
      [x["assessment"]["logical_relation"] for x in out])

out = asm.assess_many([eqprop("P-1", 0.20, True), eqprop("P-2", 0.30, True)],
                      as_of="2026-12-30")
check("F7 同组同极性数值不相交 → 双方 contradicts",
      [x["assessment"]["logical_relation"] for x in out] ==
      ["contradicts", "contradicts"],
      [x["assessment"]["logical_relation"] for x in out])

_a = make(id="P-A", object={"value": 0.2, "unit": "ratio", "relation": "gt"})
_b = make(id="P-B", object={"value": 0.1, "unit": "ratio", "relation": "gt"})
out = asm.assess_many([_a, _b], as_of="2026-12-30")
check("F8 严格更窄区间 → a=implies, b=implied_by（方向不对称）",
      [x["assessment"]["logical_relation"] for x in out] ==
      ["implies", "implied_by"],
      [x["assessment"]["logical_relation"] for x in out])

_c = make(id="P-C", object={"value": 0.20, "unit": "ratio", "relation": "approx",
                            "tolerance": 0.005})
_d = make(id="P-D", object={"value": 0.201, "unit": "ratio", "relation": "approx",
                            "tolerance": 0.005})
out = asm.assess_many([_c, _d], as_of="2026-12-30")
check("F9 区间交叠但不包含 → 双方 compatible",
      [x["assessment"]["logical_relation"] for x in out] ==
      ["compatible", "compatible"],
      [x["assessment"]["logical_relation"] for x in out])

# 优先级：P1~P2 equivalent，且 P1/P2 implies P3 → implies 压过 equivalent
_e = make(id="P-E", object={"value": 0.20, "unit": "ratio", "relation": "eq"})
_f = make(id="P-F", object={"value": 0.20, "unit": "ratio", "relation": "eq"})
_g = make(id="P-G", object={"value": 0.10, "unit": "ratio", "relation": "ge"})
out = asm.assess_many([_e, _f, _g], as_of="2026-12-30")
check("F10 多对照优先级：implies 压过 equivalent / implied_by",
      [x["assessment"]["logical_relation"] for x in out] ==
      ["implies", "implies", "implied_by"],
      [x["assessment"]["logical_relation"] for x in out])
# 同组冲突时 truth_status 仍按各自证据投影（T/F 各自独立，不强行改 X）：见 F12
_p1 = eqprop("P-1", 0.20, True, evidence=[VSUP])
_p2 = eqprop("P-2", 0.20, False, evidence=[VOPP])
_p3 = make(id="P-3", predicate="profit_growth")
out = asm.assess_many([_p1, _p2, _p3], as_of="2026-12-30")
check("F12 冲突组：P1/P2 均 contradicts（P1 T、P2 F），跨组 P3 unrelated",
      ([x["assessment"]["logical_relation"] for x in out],
       [x["truth_status"] for x in out]) ==
      (["contradicts", "contradicts", "unrelated"], ["T", "F", "U_NOREF"]),
      ([x["assessment"]["logical_relation"] for x in out],
       [x["truth_status"] for x in out]))
check("F13 多条冲突都标 contradicts：与两条相反值都冲突时三条全 contradicts",
      [x["assessment"]["logical_relation"] for x in asm.assess_many(
          [eqprop("P-1", 0.20, True), eqprop("P-2", 0.20, False),
           eqprop("P-3", 0.20, False)], as_of="2026-12-30")] ==
      ["contradicts", "contradicts", "contradicts"])
out = asm.assess_many([_c, _d, make(id="P-3", predicate="profit_growth")],
                      as_of="2026-12-30")
check("F14 同组 compatible + 跨组 unrelated → compatible 优先于 unrelated",
      [x["assessment"]["logical_relation"] for x in out] ==
      ["compatible", "compatible", "unrelated"],
      [x["assessment"]["logical_relation"] for x in out])
check("F15 why 中记录逻辑关系与对照 id",
      any("逻辑关系：contradicts" in w for w in
          asm.assess_many([_p1, _p2], as_of="2026-12-30")[0]["assessment"]["why"]),
      out[0]["assessment"]["why"][-1])

# as_of 透传
out = asm.assess_many([make(id="P-1", evidence=[VSUP])], as_of="2027-01-01")
check("F16 assess_many 透传 as_of：2027 → temporal expired / S",
      (out[0]["assessment"]["temporal_status"], out[0]["truth_status"]) ==
      ("expired", "S"),
      (out[0]["assessment"]["temporal_status"], out[0]["truth_status"]))

# 不修改入参（deepcopy），含 tuple 输入
mm_in = [eqprop("P-1", 0.20, True, evidence=[VSUP]),
         eqprop("P-2", 0.20, False, evidence=[VOPP]),
         make(id="P-3", predicate="profit_growth", evidence=[USUP])]
mm_before = copy.deepcopy(mm_in)
mm_out = asm.assess_many(mm_in, as_of="2026-12-30")
check("F17 assess_many 不修改入参", mm_in == mm_before)
check("F18 assess_many 返回逐条副本",
      all(o is not i for o, i in zip(mm_out, mm_in)))
mm_out[0]["evidence"][0]["trusted"] = False
mm_out[0]["assessment"]["logical_relation"] = "unrelated"
check("F19 修改 assess_many 输出不影响入参", mm_in == mm_before)
check("F20 assess_many 接受 tuple",
      [x["assessment"]["logical_relation"] for x in asm.assess_many(
          tuple(mm_in[:2]), as_of="2026-12-30")] == ["contradicts", "contradicts"])
check("F21 assess_many 各条 assessment 都有 legal logical_relation",
      all(x["assessment"]["logical_relation"] in
          ("contradicts", "equivalent", "implies", "implied_by", "compatible",
           "unrelated", "unknown") for x in mm_out))
check("F22 assess_many 含非 dict / None 抛 TypeError",
      raises(TypeError, asm.assess_many, [make(), None], as_of="2026-12-30"))


# ================================================================ G. logic 衔接
print("\n== G. 与 logic.atom_value 衔接 ==")


def atom(evidence, **prop_over):
    o = asm.assess(make(evidence=evidence, **prop_over), as_of="2026-12-30")
    return lg.atom_value(o["assessment"])


check("G1 已核验支持 → atom T", atom([VSUP]) == "T", atom([VSUP]))
check("G2 已核验反对 → atom F", atom([VOPP]) == "F", atom([VOPP]))
check("G3 未核验支持 → atom U", atom([USUP]) == "U", atom([USUP]))
check("G4 未核验反对 → atom U", atom([UOPP]) == "U", atom([UOPP]))
check("G5 冲突（已核验支持+已核验反对）→ atom U",
      atom([VSUP, VOPP]) == "U", atom([VSUP, VOPP]))
check("G6 冲突（未核验支持+未核验反对）→ atom U",
      atom([USUP, UOPP]) == "U", atom([USUP, UOPP]))
check("G7 无证据 → atom U", atom([]) == "U", atom([]))
check("G8 已核验支持+过期 → atom U",
      atom([VSUP], time_scope={"from": "2020-01-01",
                               "to": "2020-12-31"}) == "U")
check("G9 已核验支持+future → atom T（与 logic 口径一致）",
      atom([VSUP], time_scope={"from": "2030-01-01",
                               "to": "2030-12-31"}) == "T")
check("G10 已核验支持+无日期 → atom T",
      atom([VSUP], time_scope=None) == "T")


# ================================================================ 汇总
print("\n" + "=" * 80)
print("PASS %d  FAIL %d  TOTAL %d" % (len(PASS), len(FAIL), len(PASS) + len(FAIL)))
if FAIL:
    print("FAILED:")
    for n in FAIL:
        print("  - " + n)
sys.exit(0 if not FAIL else 1)
