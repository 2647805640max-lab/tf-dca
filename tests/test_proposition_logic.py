# -*- coding: utf-8 -*-
"""命题模型 + 真值函数逻辑层单测（2026-12-31，prop-logic）。

跑法（仓根）：python tests/test_proposition_logic.py
  · 只测 tf_dca_core/proposition.py 与 tf_dca_core/logic.py（标准库，不联网、不写文件）。
  · 退出码 0 = 全部通过；任一 check 失败 → 退出码 1。

覆盖（对应规格 docs/COMPILER-SPEC-20261231.md 第 1/2 节与第 5 节）：
  A. normalize/validate：默认值、不改入参、缺 raw.text 拒绝、坏 relation/kind/时间/tolerance
  B. canonical_group / canonical_value / same_group：组键不含 value/polarity；哪些字段分到不同组
  C. object_interval：eq/approx/gt/ge/lt/le/between/neq/非数值/不完整
  D. compare_values / compare_props：equal/compatible/disjoint/unknown；
     数值容差（20% vs 20.1% 交叠=compatible；20% vs 30%=contradicts；≥20% vs 15%=contradicts）、
     极性相反=contradicts、不同组=unrelated、neq 只 compatible 不可 contradicts、
     字符串/布尔、单位不一致
  E. 三值逻辑：atom_value（含已核验/未核验/冲突/过期）、NOT/AND/OR/IMPLIES/IFF 关键行、
     优先级与结合性、parse AST 形状、AST 直接求值、缺原子=U
  F. truth_table：行序、重言式/矛盾式、IFF 行、AST 输入、3 原子 8 行、10 原子 1024 行、
     >10 原子/缺原子/重复 id/坏 AST 抛 ValueError
  G. 坏公式：空串/缺操作数/括号/非法字符/多余记号/未知操作符 → ValueError

关于「20% vs 20.1% 交叠=compatible」的取舍：规格第 1 节写明 eq=[v,v]、tol 默认 0，
所以两个 eq 点值 0.20 与 0.201 是 disjoint；第 5 节这句话按「带容差（approx/tolerance）
使区间交叠」实现 —— 下面同时锁定了两种情形，避免把容差偷偷塞进 eq。
"""
import copy
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tf_dca_core import proposition as pr   # noqa: E402
from tf_dca_core import logic as lg         # noqa: E402

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print("%s %-70s %s" % ("PASS" if ok else "FAIL", name, str(detail)[:100]))


def raises_value_error(fn, *args):
    """必须抛 ValueError（其他异常/不抛都算失败）。"""
    try:
        fn(*args)
    except ValueError:
        return True
    except Exception:
        return False
    return False


def make(**over):
    """规格第 1 节示例命题的可变副本。"""
    p = {
        "id": "P-001",
        "raw": {"text": "该公司 2026 年营收增长约 20%", "source_id": "S1",
                "locator": "doc:3", "content_hash": "sha256:abc"},
        "subject": "公司A",
        "predicate": "revenue_growth",
        "object": {"value": 0.20, "unit": "ratio", "relation": "approx",
                   "tolerance": 0.005},
        "polarity": True,
        "scope": "合并口径",
        "time_scope": {"from": "2026-01-01", "to": "2026-12-31"},
        "conditions": ["经审计"],
        "evidence": [],
        "assessment": {},
        "kind": "fact",
    }
    p.update(over)
    return p


# ================================================================ A. 归一 / 校验

sample = make()
orig_sample = copy.deepcopy(sample)
norm = pr.normalize_proposition(sample)

check("A1 normalize 不改入参", sample == orig_sample)
check("A2 normalize 非 dict → None",
      pr.normalize_proposition(None) is None
      and pr.normalize_proposition("x") is None
      and pr.normalize_proposition([1]) is None)
check("A3 normalize 输出含全部 PROPOSITION_FIELDS",
      all(k in norm for k in pr.PROPOSITION_FIELDS))
check("A4 normalize JSON 可序列化",
      isinstance(json.dumps(norm, ensure_ascii=False), str))
check("A5 normalize 幂等", pr.normalize_proposition(norm) == norm)

minimal_raw = {"raw": {"text": "某陈述"}, "subject": "S", "predicate": "P"}
minimal_src = copy.deepcopy(minimal_raw)
minimal = pr.normalize_proposition(minimal_raw)
check("A6 最小输入：默认 scope='*'、polarity=True、kind='fact'",
      minimal["scope"] == "*" and minimal["polarity"] is True and minimal["kind"] == "fact",
      (minimal["scope"], minimal["polarity"], minimal["kind"]))
check("A7 最小输入：time_scope 归一成 {'from':None,'to':None}",
      minimal["time_scope"] == {"from": None, "to": None})
check("A8 最小输入：conditions/evidence/assessment 默认空",
      minimal["conditions"] == [] and minimal["evidence"] == []
      and minimal["assessment"] == {})
check("A9 raw 保留四个字段，content_hash 可空",
      minimal["raw"] == {"text": "某陈述", "source_id": "", "locator": "",
                         "content_hash": None}, minimal["raw"])
check("A10 normalize 不往最小输入里加键", minimal_raw == minimal_src
      and "scope" not in minimal_raw and "kind" not in minimal_raw)

check("A11 示例命题 validate 通过", pr.validate_proposition(sample) == [],
      pr.validate_proposition(sample))
check("A12 normalize 后的示例命题 validate 通过", pr.validate_proposition(norm) == [])
check("A13 最小输入（有 raw.text）validate 通过",
      pr.validate_proposition(minimal_raw) == [], pr.validate_proposition(minimal_raw))
check("A14 非 dict validate 返回错误",
      pr.validate_proposition(None) == ["not a dict"]
      and pr.validate_proposition([]) == ["not a dict"])

errs = pr.validate_proposition({"subject": "S", "predicate": "P"})
check("A15 缺 raw 被拒", bool(errs) and any("raw" in e for e in errs), errs)
errs = pr.validate_proposition({"raw": {"text": "   "}, "subject": "S", "predicate": "P"})
check("A16 raw.text 空白被拒", bool(errs) and any("raw.text" in e for e in errs), errs)
errs = pr.validate_proposition(make(raw={"text": ""}))
check("A17 raw.text 空串被拒", any("raw.text" in e for e in errs), errs)
errs = pr.validate_proposition(make(raw=123))
check("A18 raw 非 dict/str 被拒", any("raw" in e for e in errs), errs)
check("A19 缺 subject 被拒",
      any("subject" in e for e in pr.validate_proposition(make(subject=""))))
check("A20 缺 predicate 被拒",
      any("predicate" in e for e in pr.validate_proposition(make(predicate=None))))
check("A21 scope 空白归 '*')，不报错",
      pr.normalize_proposition(make(scope="   "))["scope"] == "*"
      and pr.validate_proposition(make(scope="   ")) == [])
check("A22 非字符串 scope 被拒",
      any("scope" in e for e in pr.validate_proposition(make(scope=123))))
check("A23 非 bool polarity 被拒",
      any("polarity" in e for e in pr.validate_proposition(make(polarity="yes"))))
check("A24 非法 kind 被拒",
      any("kind" in e for e in pr.validate_proposition(make(kind="rumor"))))
check("A25 非法 relation 被拒",
      any("relation" in e for e in pr.validate_proposition(
          make(object={"value": 1, "relation": "about"}))))
check("A26 approx tolerance 为负被拒",
      any("tolerance" in e for e in pr.validate_proposition(
          make(object={"value": 1, "relation": "approx", "tolerance": -0.1}))))
check("A27 between 缺 high 被拒",
      any("between" in e for e in pr.validate_proposition(
          make(object={"value": 1, "relation": "between"}))))
check("A28 between low>high 被拒",
      any("between" in e for e in pr.validate_proposition(
          make(object={"value": 3, "high": 1, "relation": "between"}))))
check("A29 非法时间串被拒",
      any("time_scope.from" in e for e in pr.validate_proposition(
          make(time_scope="2026-13"))))
check("A30 time_scope from>to 被拒",
      any("from > to" in e for e in pr.validate_proposition(
          make(time_scope={"from": "2026-02-01", "to": "2026-01-01"}))))
check("A31 conditions 非列表被拒",
      any("conditions" in e for e in pr.validate_proposition(make(conditions="x"))))
check("A32 conditions 含非字符串被拒",
      any("conditions" in e for e in pr.validate_proposition(
          make(conditions=["a", 123]))))
check("A33 evidence 非列表被拒",
      any("evidence" in e for e in pr.validate_proposition(make(evidence={}))))
check("A34 object 为 list 被拒",
      any("object" in e for e in pr.validate_proposition(make(object=[1, 2]))))
check("A35 eq 缺 value 被拒",
      any("eq" in e for e in pr.validate_proposition(
          make(object={"unit": "ratio", "relation": "eq"}))))
check("A36 gt 非数值 value 被拒",
      any("gt" in e for e in pr.validate_proposition(
          make(object={"value": "20%", "relation": "gt"}))))
check("A37 valid_from/valid_until 顶层透传",
      pr.normalize_proposition(make(valid_from="2026-01-01")).get("valid_from") == "2026-01-01"
      and pr.validate_proposition(make(valid_from="2026-01-01")) == [])

# time_scope 展开
check("A38 time_scope '2026' → 全年闭区间",
      pr.normalize_proposition(make(time_scope="2026"))["time_scope"]
      == {"from": "2026-01-01", "to": "2026-12-31"})
check("A39 time_scope '2026-12' → 12 月闭区间",
      pr.normalize_proposition(make(time_scope="2026-12"))["time_scope"]
      == {"from": "2026-12-01", "to": "2026-12-31"})
check("A40 time_scope '2024-02' 闰年月末",
      pr.normalize_proposition(make(time_scope="2024-02"))["time_scope"]
      == {"from": "2024-02-01", "to": "2024-02-29"})
check("A41 time_scope 缺一端保留另一端",
      pr.normalize_proposition(make(time_scope={"from": "2025-06-30"}))["time_scope"]
      == {"from": "2025-06-30", "to": None})
check("A42 time_scope None → 两端 None",
      pr.normalize_proposition(make(time_scope=None))["time_scope"]
      == {"from": None, "to": None})
check("A43 time_scope 字符串与原 dict 同组",
      pr.same_group(make(time_scope="2026"),
                    make(time_scope={"from": "2026-01-01", "to": "2026-12-31"})))

# conditions 归一
conds = pr.normalize_proposition(
    make(conditions=[" 经审计 ", "a", "A", "", "   ", "b"]))["conditions"]
check("A44 conditions strip/去空/去重(不分大小写)/排序",
      conds == ["a", "b", "经审计"], conds)
check("A45 conditions 顺序与大小写不同仍同组",
      pr.same_group(make(conditions=["A", "b"]), make(conditions=["b", "a", "A"])))

# subject 原值保留，仅 key 规范化
subj_raw = pr.normalize_proposition(make(subject="  CompanyA  "))
check("A46 subject 原值保留（不 lowercase/不 strip）",
      subj_raw["subject"] == "  CompanyA  ", repr(subj_raw["subject"]))
check("A47 subject 大小写/空白只影响 key：同组",
      pr.same_group(make(subject="  CompanyA  "), make(subject="companya")))
check("A48 scope 空与 '*' 同组",
      pr.same_group(make(scope="  "), make(scope="*")))
check("A49 object dict 缺 relation 默认 eq；approx 缺 tolerance 默认 0",
      pr.normalize_proposition(make(object={"value": 0.2, "unit": "ratio"}))["object"]["relation"] == "eq"
      and pr.normalize_proposition(
          make(object={"value": 0.2, "relation": "approx"}))["object"]["tolerance"] == 0)
check("A50 normalize 不改原 object 嵌套字典",
      (lambda raw: (pr.normalize_proposition(raw),
                    raw["object"] == {"value": 0.2}))(make(object={"value": 0.2}))[1])

# ================================================================ B. 组键 / 值键

g = pr.canonical_group(sample)
check("B1 canonical_group 是 sha256 hex", len(g) == 64
      and all(c in "0123456789abcdef" for c in g), g)
check("B2 canonical_group 对 raw 与 normalized 一致", g == pr.canonical_group(norm))
check("B3 组键不含 value", pr.canonical_group(make(
    object={"value": 0.9, "unit": "ratio", "relation": "approx", "tolerance": 0.005})) == g)
check("B4 组键不含 polarity", pr.canonical_group(make(polarity=False)) == g)
check("B5 组键不含 id/raw/evidence/assessment/kind",
      pr.canonical_group(make(id="X-9", raw={"text": "别的话"}, evidence=[{"a": 1}],
                              assessment={"x": 1}, kind="background")) == g)
check("B6 换 subject → 不同组", pr.canonical_group(make(subject="公司B")) != g)
check("B7 换 predicate → 不同组", pr.canonical_group(make(predicate="profit_growth")) != g)
check("B8 换 scope → 不同组", pr.canonical_group(make(scope="母公司口径")) != g)
check("B9 换 time_scope → 不同组", pr.canonical_group(make(time_scope="2025")) != g)
check("B10 换 conditions → 不同组", pr.canonical_group(make(conditions=["未经审计"])) != g)
check("B11 换 unit → 不同组", pr.canonical_group(
    make(object={"value": 0.20, "unit": "percent", "relation": "approx",
                 "tolerance": 0.005})) != g)

cv = pr.canonical_value(sample)
check("B12 canonical_value 是 sha256 hex", len(cv) == 64
      and all(c in "0123456789abcdef" for c in cv), cv)
check("B13 组键不同但值键相同（pair 语义：value 键不含组字段）",
      pr.canonical_value(make(subject="公司B")) == cv
      and pr.canonical_value(make(object={"value": 0.20, "unit": "ratio",
                                          "relation": "approx", "tolerance": 0.005})) == cv)
check("B14 值键：数值 int 20 == float 20.0",
      pr.canonical_value(make(object={"value": 20, "unit": "pct", "relation": "eq"}))
      == pr.canonical_value(make(object={"value": 20.0, "unit": "pct", "relation": "eq"})))
check("B15 值键：极性不同 → 不同", pr.canonical_value(make(polarity=False)) != cv)
check("B16 值键：value 不同 → 不同",
      pr.canonical_value(make(object={"value": 0.21, "unit": "ratio",
                                      "relation": "approx", "tolerance": 0.005})) != cv)
check("B17 值键：tolerance 不同 → 不同",
      pr.canonical_value(make(object={"value": 0.20, "unit": "ratio",
                                      "relation": "approx", "tolerance": 0.01})) != cv)
check("B18 值键：relation 不同 → 不同",
      pr.canonical_value(make(object={"value": 0.20, "unit": "ratio", "relation": "eq"})) != cv)
check("B19 值键：unit 不同 → 不同",
      pr.canonical_value(make(object={"value": 0.20, "unit": "percent",
                                      "relation": "approx", "tolerance": 0.005})) != cv)
check("B20 值键：dict 键序无关",
      pr.canonical_value(make(object={"tolerance": 0.005, "unit": "ratio",
                                      "relation": "approx", "value": 0.20})) == cv)
check("B21 值键：非 approx 的 tolerance 不生效",
      pr.canonical_value(make(object={"value": 20, "unit": "pct", "relation": "eq",
                                      "tolerance": 5}))
      == pr.canonical_value(make(object={"value": 20, "unit": "pct", "relation": "eq"})))
no_pol = make()
no_pol.pop("polarity")
check("B22 值键：polarity 缺省按 True", pr.canonical_value(no_pol) == cv)

check("B23 same_group 自反/对称/非 dict",
      pr.same_group(sample, make()) and pr.same_group(make(), sample)
      and not pr.same_group(sample, make(predicate="x"))
      and not pr.same_group(sample, None) and not pr.same_group(None, None))

# ================================================================ C. object_interval

_iv = pr.object_interval(sample)
check("C1 示例 approx 0.20±0.005 → (0.195, 0.205)（浮点边界按 1e-12 近似）",
      _iv is not None and math.isclose(_iv[0], 0.195, rel_tol=1e-12)
      and math.isclose(_iv[1], 0.205, rel_tol=1e-12), _iv)
check("C2 eq → (v, v)",
      pr.object_interval(make(object={"value": 5, "relation": "eq"})) == (5.0, 5.0))
check("C3 标量数值 → (v, v)", pr.object_interval(make(object=7)) == (7.0, 7.0))
check("C4 approx 缺 tolerance 默认 0 → (v, v)",
      pr.object_interval(make(object={"value": 5, "relation": "approx"})) == (5.0, 5.0))
check("C5 gt → (v, +inf)",
      pr.object_interval(make(object={"value": 5, "relation": "gt"}))
      == (5.0, math.inf))
check("C6 ge → (v, +inf)",
      pr.object_interval(make(object={"value": 5, "relation": "ge"}))
      == (5.0, math.inf))
check("C7 lt → (-inf, v)",
      pr.object_interval(make(object={"value": 5, "relation": "lt"}))
      == (-math.inf, 5.0))
check("C8 le → (-inf, v)",
      pr.object_interval(make(object={"value": 5, "relation": "le"}))
      == (-math.inf, 5.0))
check("C9 between → (low, high)",
      pr.object_interval(make(object={"low": 1, "high": 3, "relation": "between"}))
      == (1.0, 3.0))
check("C10 between 缺 low 时用 value 顶替",
      pr.object_interval(make(object={"value": 1, "high": 3, "relation": "between"}))
      == (1.0, 3.0))
check("C11 between 缺 high → None",
      pr.object_interval(make(object={"low": 1, "relation": "between"})) is None)
check("C12 between low>high → None",
      pr.object_interval(make(object={"low": 3, "high": 1, "relation": "between"})) is None)
check("C13 neq → None",
      pr.object_interval(make(object={"value": 5, "relation": "neq"})) is None)
check("C14 非数值标量 → None", pr.object_interval(make(object="abc")) is None)
check("C15 数值字符串 → None",
      pr.object_interval(make(object={"value": "5", "relation": "ge"})) is None)
check("C16 非 dict / 缺 object → None",
      pr.object_interval(None) is None and pr.object_interval({"subject": "S"}) is None)

# ================================================================ D. 比较

check("D1 点值相等 → equal", pr.compare_values(0.2, 0.2) == "equal")
check("D2 点值不相等 → disjoint", pr.compare_values(0.2, 0.201) == "disjoint")
check("D3 对象标量混用：0.2 vs {'value':0.2} → equal",
      pr.compare_values(0.2, {"value": 0.2}) == "equal")
check("D4 两个命题比 → equal", pr.compare_values(make(), make()) == "equal")
check("D5 approx(0.20,0.005) vs 点 0.201 → compatible",
      pr.compare_values({"value": 0.20, "relation": "approx", "tolerance": 0.005},
                        {"value": 0.201, "relation": "eq"}) == "compatible")
check("D6 approx(0.20,0.005) vs approx(0.30,0.005) → disjoint",
      pr.compare_values({"value": 0.20, "relation": "approx", "tolerance": 0.005},
                        {"value": 0.30, "relation": "approx", "tolerance": 0.005})
      == "disjoint")
check("D7 eq 0.2 vs approx tol 0 → equal",
      pr.compare_values({"value": 0.2, "relation": "eq"},
                        {"value": 0.2, "relation": "approx", "tolerance": 0}) == "equal")
check("D8 gt 0.2 是开区间：与 eq 0.2 → disjoint",
      pr.compare_values({"value": 0.2, "relation": "gt"}, {"value": 0.2}) == "disjoint")
check("D9 ge 0.2 含端点：与 eq 0.2 → compatible",
      pr.compare_values({"value": 0.2, "relation": "ge"}, {"value": 0.2}) == "compatible")
check("D10 le 0.2 与 eq 0.2 → compatible；lt 0.2 与 eq 0.2 → disjoint",
      pr.compare_values({"value": 0.2, "relation": "le"}, {"value": 0.2}) == "compatible"
      and pr.compare_values({"value": 0.2, "relation": "lt"}, {"value": 0.2}) == "disjoint")
check("D11 le 0.2 与 gt 0.2 → disjoint",
      pr.compare_values({"value": 0.2, "relation": "le"},
                        {"value": 0.2, "relation": "gt"}) == "disjoint")
check("D12 between[1,3] 与 eq 2 → compatible；与 eq 4 → disjoint",
      pr.compare_values({"low": 1, "high": 3, "relation": "between"}, {"value": 2})
      == "compatible"
      and pr.compare_values({"low": 1, "high": 3, "relation": "between"}, {"value": 4})
      == "disjoint")
check("D13 字符串：同值 equal、不同值 disjoint、类型不同 unknown",
      pr.compare_values("abc", "abc") == "equal"
      and pr.compare_values("abc", "abd") == "disjoint"
      and pr.compare_values("abc", True) == "unknown")
check("D14 布尔：同值 equal、不同值 disjoint",
      pr.compare_values(True, True) == "equal"
      and pr.compare_values(True, False) == "disjoint")
check("D15 neq → unknown（不可判 disjoint）",
      pr.compare_values({"value": 0.2, "relation": "neq"}, {"value": 0.2}) == "unknown"
      and pr.compare_values({"value": 0.2, "relation": "neq"},
                            {"value": 0.2, "relation": "neq"}) == "unknown")
check("D16 单位不一致 → unknown（含一边缺 unit）",
      pr.compare_values({"value": 0.2, "unit": "ratio"},
                        {"value": 0.2, "unit": "percent"}) == "unknown"
      and pr.compare_values({"value": 0.2, "unit": "ratio"}, 0.2) == "unknown")
check("D17 单位相同（仅大小写/空白不同）→ equal",
      pr.compare_values({"value": 0.2, "unit": " Ratio "},
                        {"value": 0.2, "unit": "ratio"}) == "equal")
check("D18 非法 relation → unknown",
      pr.compare_values({"value": 0.2, "relation": "about"}, {"value": 0.2}) == "unknown")

# compare_props：同组 / 极性 / 数值
check("D19 完全相同的命题 → equivalent", pr.compare_props(make(), make()) == "equivalent")
check("D20 极性相反（值相同）→ contradicts",
      pr.compare_props(sample, make(polarity=False)) == "contradicts")
check("D21 极性相反（值不同也）→ contradicts",
      pr.compare_props(sample, make(polarity=False,
                                    object={"value": 0.9, "unit": "ratio"})) == "contradicts")

eq20 = make(object={"value": 0.20, "unit": "ratio", "relation": "eq"})
eq201 = make(object={"value": 0.201, "unit": "ratio", "relation": "eq"})
eq30 = make(object={"value": 0.30, "unit": "ratio", "relation": "eq"})
ap20 = make(object={"value": 0.20, "unit": "ratio", "relation": "approx",
                    "tolerance": 0.005})
ap201 = make(object={"value": 0.201, "unit": "ratio", "relation": "approx",
                     "tolerance": 0.005})
ap30 = make(object={"value": 0.30, "unit": "ratio", "relation": "approx",
                    "tolerance": 0.005})
ge20 = make(object={"value": 0.20, "unit": "ratio", "relation": "ge"})
gt20 = make(object={"value": 0.20, "unit": "ratio", "relation": "gt"})
eq15 = make(object={"value": 0.15, "unit": "ratio", "relation": "eq"})

check("D22 约20%(±0.5pp) vs 20.1%(±0.5pp) 区间交叠 → compatible",
      pr.compare_props(ap20, ap201) == "compatible",
      pr.compare_props(ap20, ap201))
check("D23 严格 eq 20% vs 20.1%：点值不交叠 → contradicts（规格第 1 节 eq=[v,v]）",
      pr.compare_props(eq20, eq201) == "contradicts",
      pr.compare_props(eq20, eq201))
check("D24 20% vs 30% → contradicts", pr.compare_props(eq20, eq30) == "contradicts")
check("D25 approx 20% vs approx 30% → contradicts",
      pr.compare_props(ap20, ap30) == "contradicts")
check("D26 ≥20% vs 15% → contradicts", pr.compare_props(ge20, eq15) == "contradicts")
check("D27 约20%(±0.5pp) vs eq 20.1%：窄区间被包含 → implied_by",
      pr.compare_props(ap20, eq201) == "implied_by")
check("D28 eq 0.20 vs eq 0.20 → equivalent", pr.compare_props(eq20, make(
    object={"value": 0.2, "unit": "ratio", "relation": "eq"})) == "equivalent")
check("D29 eq 0.20 vs approx 0.20±0.005：a⊂b → implies；反向 → implied_by",
      pr.compare_props(eq20, ap20) == "implies"
      and pr.compare_props(ap20, eq20) == "implied_by")
check("D30 ge 0.20 vs gt 0.20：gt 更窄 → a=ge 时 implied_by、反向 implies",
      pr.compare_props(ge20, gt20) == "implied_by"
      and pr.compare_props(gt20, ge20) == "implies")
check("D31 ge 0.20 vs eq 0.20：eq 被 ge 严格包含 → implied_by；反向 implies",
      pr.compare_props(ge20, eq20) == "implied_by"
      and pr.compare_props(eq20, ge20) == "implies")
check("D32 approx(0.20,0.005)=[0.195,0.205] vs approx(0.204,0.006)=[0.198,0.210]："
      "交叠不包含 → compatible",
      pr.compare_props(ap20, make(object={"value": 0.204, "unit": "ratio",
                                          "relation": "approx",
                                          "tolerance": 0.006})) == "compatible")

# 不同组 → unrelated
for label, other in (
        ("subject", make(subject="公司B", object={"value": 0.9, "unit": "ratio"})),
        ("predicate", make(predicate="profit_growth", object={"value": 0.9, "unit": "ratio"})),
        ("scope", make(scope="母公司口径", object={"value": 0.9, "unit": "ratio"})),
        ("time_scope", make(time_scope="2025", object={"value": 0.9, "unit": "ratio"})),
        ("conditions", make(conditions=["未经审计"], object={"value": 0.9, "unit": "ratio"})),
        ("unit", make(object={"value": 0.9, "unit": "percent"}))):
    check("D33 不同组(%s) → unrelated（即便值冲突）" % label,
          pr.compare_props(make(), other) == "unrelated"
          and pr.compare_props(other, make()) == "unrelated")
check("D34 非 dict → unrelated",
      pr.compare_props(None, make()) == "unrelated"
      and pr.compare_props(make(), None) == "unrelated")

# 非数值 / neq
s_active = make(predicate="status", object="active")
s_inactive = make(predicate="status", object="inactive")
check("D35 同组同极性字符串不同 → contradicts",
      pr.compare_props(s_active, s_inactive) == "contradicts")
check("D36 同组同极性字符串相同 → equivalent",
      pr.compare_props(s_active, make(predicate="status", object="active")) == "equivalent")
check("D37 布尔值相反 → contradicts；相同 → equivalent",
      pr.compare_props(make(predicate="is_public", object=True),
                       make(predicate="is_public", object=False)) == "contradicts"
      and pr.compare_props(make(predicate="is_public", object=True),
                           make(predicate="is_public", object=True)) == "equivalent")
check("D38 同组 bool vs 字符串 → unknown → compatible",
      pr.compare_props(make(predicate="is_public", object=True),
                       make(predicate="is_public", object="true")) == "compatible")
neq20 = make(object={"value": 0.20, "unit": "ratio", "relation": "neq"})
check("D39 neq vs eq 同值 → compatible（不可判 contradicts）",
      pr.compare_props(neq20, eq20) == "compatible"
      and pr.compare_props(neq20, make(object={"value": 0.9, "unit": "ratio",
                                               "relation": "eq"})) == "compatible")
check("D40 neq vs eq 但极性相反 → contradicts",
      pr.compare_props(neq20, make(polarity=False,
                                   object={"value": 0.20, "unit": "ratio",
                                           "relation": "eq"})) == "contradicts")
check("D41 不同组且极性相反 → unrelated（不是 contradicts）",
      pr.compare_props(sample, make(polarity=False, subject="公司B")) == "unrelated")

# ================================================================ E. atom_value / 三值

check("E1 已核验支持 → T",
      lg.atom_value({"verification_status": "verified", "evidence_status": "supported"}) == "T")
check("E2 已核验支持（第 3 节口径 evidence_status='verified'）→ T",
      lg.atom_value({"verification_status": "verified", "evidence_status": "verified"}) == "T")
check("E3 已核验反对 → F",
      lg.atom_value({"verification_status": "verified", "evidence_status": "opposed"}) == "F")
check("E4 已核验冲突 → U（X 不进真值函数）",
      lg.atom_value({"verification_status": "verified", "evidence_status": "conflicted",
                     "truth_status": "X"}) == "U")
check("E5 冲突/unknown/unverifiable/insufficient → U",
      all(lg.atom_value({"verification_status": "verified", "evidence_status": s}) == "U"
          for s in ("conflicted", "unknown", "unverifiable", "insufficient")))
check("E6 未核验支持/反对 → U（未核验不冒充 T/F）",
      lg.atom_value({"verification_status": "unverified", "evidence_status": "supported"}) == "U"
      and lg.atom_value({"verification_status": "unverified",
                         "evidence_status": "opposed"}) == "U")
check("E7 已核验支持但 temporal expired → U",
      lg.atom_value({"verification_status": "verified", "evidence_status": "supported",
                     "temporal_status": "expired", "truth_status": "S"}) == "U")
check("E8 truth_status=S（过期）即使已核验支持 → U",
      lg.atom_value({"verification_status": "verified", "evidence_status": "verified",
                     "truth_status": "S"}) == "U")
check("E9 已核验支持 + current → T",
      lg.atom_value({"verification_status": "verified", "evidence_status": "supported",
                     "temporal_status": "current", "truth_status": "T"}) == "T")
check("E10 只有 truth_status='T' 无核验字段 → U；空 dict/None → U",
      lg.atom_value({"truth_status": "T"}) == "U" and lg.atom_value({}) == "U"
      and lg.atom_value(None) == "U")

# NOT
for atoms, exp in (({"P": "T"}, "F"), ({"P": "F"}, "T"), ({"P": "U"}, "U")):
    check("E11 NOT P  %s → %s" % (atoms["P"], exp),
          lg.evaluate_formula("NOT P", atoms) == exp)

# AND 关键行
for a, b, exp in (("T", "T", "T"), ("T", "F", "F"), ("F", "T", "F"), ("T", "U", "U"),
                  ("U", "T", "U"), ("F", "U", "F"), ("U", "F", "F"), ("U", "U", "U")):
    check("E12 P AND Q  %s,%s → %s" % (a, b, exp),
          lg.evaluate_formula("P AND Q", {"P": a, "Q": b}) == exp)

# OR 关键行
for a, b, exp in (("F", "F", "F"), ("T", "F", "T"), ("F", "T", "T"), ("T", "U", "T"),
                  ("U", "T", "T"), ("F", "U", "U"), ("U", "F", "U"), ("U", "U", "U")):
    check("E13 P OR Q  %s,%s → %s" % (a, b, exp),
          lg.evaluate_formula("P OR Q", {"P": a, "Q": b}) == exp)

# IMPLIES 关键行
for a, b, exp in (("T", "T", "T"), ("T", "F", "F"), ("F", "T", "T"), ("F", "F", "T"),
                  ("T", "U", "U"), ("U", "T", "T"), ("F", "U", "T"), ("U", "F", "U"),
                  ("U", "U", "U")):
    check("E14 P IMPLIES Q  %s,%s → %s" % (a, b, exp),
          lg.evaluate_formula("P IMPLIES Q", {"P": a, "Q": b}) == exp)

# IFF 关键行
for a, b, exp in (("T", "T", "T"), ("F", "F", "T"), ("T", "F", "F"), ("F", "T", "F"),
                  ("T", "U", "U"), ("U", "T", "U"), ("U", "U", "U"), ("F", "U", "U")):
    check("E15 P IFF Q  %s,%s → %s" % (a, b, exp),
          lg.evaluate_formula("P IFF Q", {"P": a, "Q": b}) == exp)

# 缺原子 / 非法原子值 / AST 直接求值
check("E16 缺原子按 U", lg.evaluate_formula("P AND Q", {"P": "T"}) == "U")
check("E17 缺原子但 OR 有 T 仍 T", lg.evaluate_formula("P OR Q", {"P": "T"}) == "T")
check("E18 原子值非法（X / 空）按 U",
      lg.evaluate_formula("P", {"P": "X"}) == "U"
      and lg.evaluate_formula("P", {"P": ""}) == "U")
check("E19 原子值 bool/小写兼容", lg.evaluate_formula("P", {"P": True}) == "T"
      and lg.evaluate_formula("P", {"P": "f"}) == "F")
check("E20 atoms 为空/None → U", lg.evaluate_formula("P", {}) == "U"
      and lg.evaluate_formula("P", None) == "U")
check("E21 AST 直接求值（and/not）",
      lg.evaluate_formula({"and": [{"not": "P1"}, "P2"]}, {"P1": "F", "P2": "T"}) == "T")
check("E22 AST 直接求值（implies/iff）",
      lg.evaluate_formula({"implies": ["P1", "P2"]}, {"P1": "T", "P2": "F"}) == "F"
      and lg.evaluate_formula({"iff": ["P1", "P2"]}, {"P1": "T", "P2": "T"}) == "T")
check("E23 AST 叶子字符串按原子查表",
      lg.evaluate_formula("P1", {"P1": "T"}) == "T")
check("E24 IMPLIES 等价 OR(NOT a, b)：全组合",
      all(lg.evaluate_formula("P IMPLIES Q", {"P": a, "Q": b})
          == (lambda v: "T" if ("T" in v) else ("F" if all(x == "F" for x in v) else "U"))(
              [("F" if a == "T" else ("T" if a == "F" else "U")), b])
          for a in "TFU" for b in "TFU"))

# ================================================================ F. 解析 / 优先级 / 真值表

check("F1 parse 'P1 AND NOT P2'",
      lg.parse_formula("P1 AND NOT P2") == {"and": ["P1", {"not": "P2"}]},
      lg.parse_formula("P1 AND NOT P2"))
check("F2 NOT 优先级高于 AND：'NOT P1 AND P2'",
      lg.parse_formula("NOT P1 AND P2") == {"and": [{"not": "P1"}, "P2"]})
check("F3 AND/OR 链扁平 n 元",
      lg.parse_formula("P1 OR P2 OR P3") == {"or": ["P1", "P2", "P3"]}
      and lg.parse_formula("P1 AND P2 AND P3") == {"and": ["P1", "P2", "P3"]})
check("F4 IMPLIES AST 形状与右结合",
      lg.parse_formula("P1 IMPLIES P2") == {"implies": ["P1", "P2"]}
      and lg.parse_formula("P1 IMPLIES P2 IMPLIES P3")
      == {"implies": ["P1", {"implies": ["P2", "P3"]}]})
check("F5 IFF AST 形状与左结合",
      lg.parse_formula("P1 IFF P2 IFF P3")
      == {"iff": [{"iff": ["P1", "P2"]}, "P3"]})
check("F6 括号覆盖优先级",
      lg.parse_formula("NOT (P1 AND P2)") == {"not": {"and": ["P1", "P2"]}})
check("F7 NOT NOT 与标识符字符集 [A-Za-z0-9_.-]+",
      lg.parse_formula("NOT NOT P1") == {"not": {"not": "P1"}}
      and lg.parse_formula(" ( P-1.2_x AND a9 ) ") == {"and": ["P-1.2_x", "a9"]})
check("F8 单个标识符/小写标识符可解析（关键字区分大小写）",
      lg.parse_formula("P1") == "P1"
      and lg.parse_formula("p AND q") == {"and": ["p", "q"]})

check("F9 优先级：OR 低于 AND",
      all(lg.evaluate_formula("P1 OR P2 AND P3", {"P1": a, "P2": b, "P3": c})
          == lg.evaluate_formula("P1 OR (P2 AND P3)", {"P1": a, "P2": b, "P3": c})
          for a in "TFU" for b in "TFU" for c in "TFU"))
check("F10 优先级：NOT 高于 AND",
      all(lg.evaluate_formula("NOT P1 AND P2", {"P1": a, "P2": b})
          == lg.evaluate_formula("(NOT P1) AND P2", {"P1": a, "P2": b})
          for a in "TFU" for b in "TFU"))
check("F11 优先级：IMPLIES 低于 OR/AND",
      all(lg.evaluate_formula("P1 OR P2 IMPLIES P3", {"P1": a, "P2": b, "P3": c})
          == lg.evaluate_formula("(P1 OR P2) IMPLIES P3", {"P1": a, "P2": b, "P3": c})
          and lg.evaluate_formula("P1 AND P2 IMPLIES P3", {"P1": a, "P2": b, "P3": c})
          == lg.evaluate_formula("(P1 AND P2) IMPLIES P3", {"P1": a, "P2": b, "P3": c})
          for a in "TFU" for b in "TFU" for c in "TFU"))
check("F12 优先级：IFF 最低",
      all(lg.evaluate_formula("P1 IMPLIES P2 IFF P3", {"P1": a, "P2": b, "P3": c})
          == lg.evaluate_formula("(P1 IMPLIES P2) IFF P3", {"P1": a, "P2": b, "P3": c})
          for a in "TFU" for b in "TFU" for c in "TFU"))
check("F13 IMPLIES 右结合（三值全组合）",
      all(lg.evaluate_formula("P1 IMPLIES P2 IMPLIES P3", {"P1": a, "P2": b, "P3": c})
          == lg.evaluate_formula("P1 IMPLIES (P2 IMPLIES P3)", {"P1": a, "P2": b, "P3": c})
          for a in "TFU" for b in "TFU" for c in "TFU"))
check("F14 OR 结合律（三值全组合）",
      all(lg.evaluate_formula("P1 OR P2 OR P3", {"P1": a, "P2": b, "P3": c})
          == lg.evaluate_formula("P1 OR (P2 OR P3)", {"P1": a, "P2": b, "P3": c})
          for a in "TFU" for b in "TFU" for c in "TFU"))

# 坏公式 → ValueError
for bad in ("", "   ", "P1 AND", "AND P1", "P1 OR", "NOT", "P1 P2", "(P1", "P1)",
            "()", "(P1 AND P2", "P1 & P2", "P1 XOR P2", "P1 AND OR P2", "P1 IFF"):
    check("F15 坏公式 %r → ValueError" % bad, raises_value_error(lg.parse_formula, bad))
check("F16 非字符串公式 → ValueError",
      raises_value_error(lg.parse_formula, None)
      and raises_value_error(lg.parse_formula, 123)
      and raises_value_error(lg.evaluate_formula, None, {}))
check("F17 未知操作符 AST → ValueError",
      raises_value_error(lg.evaluate_formula, {"xor": ["P1", "P2"]}, {"P1": "T"})
      and raises_value_error(lg.evaluate_formula, {"AND": ["P1", "P2"]}, {"P1": "T"}))
check("F18 坏 AST（空 and / 非 list / implies 长度错 / 多键）→ ValueError",
      raises_value_error(lg.evaluate_formula, {"and": []}, {})
      and raises_value_error(lg.evaluate_formula, {"and": "P1"}, {})
      and raises_value_error(lg.evaluate_formula, {"implies": ["P1"]}, {"P1": "T"})
      and raises_value_error(lg.evaluate_formula, {"and": ["P1"], "or": ["P2"]}, {}))
check("F19 坏 AST（not 下为 None / 顶层 list / 顶层 None）→ ValueError",
      raises_value_error(lg.evaluate_formula, {"not": None}, {})
      and raises_value_error(lg.evaluate_formula, ["P1"], {})
      and raises_value_error(lg.evaluate_formula, None, {}))

rows = lg.truth_table("P1 AND NOT P2", ["P1", "P2"])
check("F20 真值表行数 4、值只含 T/F、行序 (TT,TF,FT,FF)",
      len(rows) == 4
      and [r["values"] for r in rows] == [{"P1": "T", "P2": "T"}, {"P1": "T", "P2": "F"},
                                          {"P1": "F", "P2": "T"}, {"P1": "F", "P2": "F"}]
      and all(set(r["values"].values()) <= {"T", "F"} for r in rows), rows)
check("F21 'P1 AND NOT P2' 结果 [F,T,F,F]",
      [r["result"] for r in rows] == ["F", "T", "F", "F"])
check("F22 行仅含 values/result 两个键，values 键序按 atom_ids",
      all(set(r.keys()) == {"values", "result"} for r in rows)
      and list(rows[0]["values"].keys()) == ["P1", "P2"])
check("F23 重言式 P1 OR NOT P1 → 全 T",
      [r["result"] for r in lg.truth_table("P1 OR NOT P1", ["P1"])] == ["T", "T"])
check("F24 矛盾式 P1 AND NOT P1 → 全 F",
      [r["result"] for r in lg.truth_table("P1 AND NOT P1", ["P1"])] == ["F", "F"])
check("F25 P1 IFF P2 → [T,F,F,T]",
      [r["result"] for r in lg.truth_table("P1 IFF P2", ["P1", "P2"])]
      == ["T", "F", "F", "T"])
check("F26 三原子 AND → 仅 TTT 为 T，共 8 行",
      len(lg.truth_table("P1 AND P2 AND P3", ["P1", "P2", "P3"])) == 8
      and [r["result"] for r in lg.truth_table("P1 AND P2 AND P3", ["P1", "P2", "P3"])]
      == ["T"] + ["F"] * 7)
check("F27 truth_table 接受 AST",
      [r["result"] for r in lg.truth_table({"or": ["P1", "P2"]}, ["P1", "P2"])]
      == ["T", "T", "T", "F"])
check("F28 10 个原子 → 1024 行且无 U",
      (lambda t: len(t) == 1024
       and all(r["result"] in ("T", "F") for r in t)
       and sum(1 for r in t if r["result"] == "T") == 512)(
          lg.truth_table("P1", ["P%d" % i for i in range(1, 11)])))
check("F29 11 个原子 → ValueError",
      raises_value_error(lg.truth_table, "P1", ["P%d" % i for i in range(1, 12)]))
check("F30 公式原子未被 atom_ids 覆盖 → ValueError",
      raises_value_error(lg.truth_table, "P1 AND P2", ["P1"]))
check("F31 atom_ids 重复 / 非法 / 非列表 → ValueError",
      raises_value_error(lg.truth_table, "P1", ["P1", "P1"])
      and raises_value_error(lg.truth_table, "P1", [""])
      and raises_value_error(lg.truth_table, "P1", "P1"))
check("F32 truth_table 的坏 AST / 未知操作符 / 坏公式 → ValueError",
      raises_value_error(lg.truth_table, {"xor": ["P1", "P2"]}, ["P1", "P2"])
      and raises_value_error(lg.truth_table, {"and": []}, ["P1"])
      and raises_value_error(lg.truth_table, "P1 AND", ["P1"]))

# ================================================================ 汇总

print("-" * 88)
print("%d passed, %d failed" % (len(PASS), len(FAIL)))
if FAIL:
    print("FAILED:", FAIL)
    sys.exit(1)
sys.exit(0)
