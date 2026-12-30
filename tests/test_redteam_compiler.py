# -*- coding: utf-8 -*-
"""红队/泛化审计测试：命题编译层（2026-12-31，reviewer / task-5；含修复复核轮）。

独立于各 owner 的自测：夹具、期望与判定全部由本文件自行构造/推导。

运行（仓根）：python tests/test_redteam_compiler.py
  · 只依赖标准库 + tf_dca_core 四个模块；不联网、不写文件、不读 experiments/。
  · 退出码 0 仅当所有「已确认成立」的检查通过；任何 FAIL -> 退出码 1。
  · 复核确认的实现缺陷/规格出入放在 known_bug() 里：期望行为不成立记 XFAIL
    （不改变退出码，但打印并计数），期望行为成立记 XPASS（说明缺陷可能已修，
    需要更新 docs/REVIEW-COMPILER-20261231.md 与已知缺陷清单）。

修复复核轮（compiler 修 X1/X3/X4/X5；lead 裁决 X2 按 §1 严格点值并改规格 §4/§5）：
  · 4.10 现在把 X1（verified / unverified oppose / 反对副本更长的 keeper-flip 三变体）、
    X2（严格点值 + approx 交叠）、X3、X4（伪造 T / 陈旧 U 两向）、X5 全部写成正式
    check()（PASS 才算过）。
  · 每个任务另加「污染调用方 assessment 后输出不变」的复核（编译器必须忽略/重算）。
  · 本文件所有任务显式带 as_of=AS_OF，不依赖真实系统时间。
  · 本轮新发现并已修复 X6：无 task.as_of/now 时，调用方 assessment.as_of 曾可覆盖
    「缺省当前时间」，把已过期事实抬进 core [T]；修复后只认 task 级 as_of/now，
    X6 已转为正式 PASS 断言（不传 task.as_of，候选自带未来 as_of，2020 过期事实仍
    S/support）。

审计夹具（seed=20261231，全新领域/实体/数值/年份，未复用 experiments 数据集）：
  领域：古籍装帧、文房制墨、陶瓷窑口、木版印刷、宣纸原料、古籍修复、紫砂、砚台
  32 条命题，10 个任务（T01..T10，含 lookup/conflict/historical/inference/
  evidence_gap/general 六种 task_type）。
"""
import calendar
import copy
import datetime
import os
import random
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tf_dca_core import proposition as pr      # noqa: E402
from tf_dca_core import logic as lg            # noqa: E402
from tf_dca_core import assessment as asm      # noqa: E402
from tf_dca_core import context_compiler as cc  # noqa: E402

AS_OF = "2027-03-15"
AS_OF_DATE = datetime.date(2027, 3, 15)
SEED = 20261231
RNG = random.Random(SEED)

PASS, FAIL, XFAILS, XPASSES = [], [], [], []


def check(name, ok, detail=""):
    if ok:
        PASS.append(name)
        print("PASS  %-78s %s" % (name, str(detail)[:120]))
    else:
        FAIL.append(name)
        print("FAIL  %-78s %s" % (name, str(detail)[:300]))


def known_bug(name, spec_ok, detail=""):
    """spec_ok=True 表示「期望的正确行为成立」（即缺陷未复现）-> XPASS。"""
    if spec_ok:
        XPASSES.append(name)
        print("XPASS %-78s %s" % (name, str(detail)[:220]))
    else:
        XFAILS.append(name)
        print("XFAIL %-78s %s" % (name, str(detail)[:220]))


# ===========================================================================
# 1. 夹具：32 条命题（全新领域/实体/数值/日期，确定性随机化）
# ===========================================================================

YEAR_CUR = "2027"
YEAR_EXP = RNG.choice(["2024", "2025"])
YEAR_FUT = RNG.choice(["2028", "2029"])


def ev(eid, stance, *, trusted=True, verification="verified", source=None,
       locator=None, omit_trusted=False):
    d = {"evidence_id": eid, "kind": "observation", "stance": stance,
         "verification": verification}
    if not omit_trusted:
        d["trusted"] = trusted
    if source is not None:
        d["source_id"] = source
    if locator is not None:
        d["locator"] = locator
    return d


def P(pid, domain, subject, predicate, value, unit=None, *, relation=None,
      tolerance=None, high=None, polarity=True, scope="主库", time_scope=YEAR_CUR,
      conditions=(), evidence=(), raw_text=None, raw_source=None, raw_locator=None,
      kind="fact"):
    """构造一条原始命题（不带 assessment；由测试显式 assess_many）。"""
    if isinstance(value, dict):
        obj = copy.deepcopy(value)
    elif unit is None and relation is None:
        obj = value                        # 标量字符串
    else:
        obj = {"value": value}
        if relation is not None:
            obj["relation"] = relation
        else:
            obj["relation"] = "eq"
        if unit is not None:
            obj["unit"] = unit
        if tolerance is not None:
            obj["tolerance"] = tolerance
        if high is not None:
            obj["high"] = high
    return {
        "id": pid,
        "raw": {"text": raw_text if raw_text is not None else "%s的%s为%s。" % (subject, predicate, value),
                "source_id": ("KS-" + pid) if raw_source is None else raw_source,
                "locator": ("档:" + pid) if raw_locator is None else raw_locator,
                "content_hash": "sha256:" + pid},
        "subject": subject, "predicate": predicate, "object": obj,
        "polarity": polarity, "scope": scope, "time_scope": time_scope,
        "conditions": list(conditions), "evidence": list(evidence), "kind": kind,
    }


# 随机化数值（全部由固定 seed 生成；日期在 2024/2025、2027、2028/2029 三档）
v_df1 = RNG.randint(104, 136)
v_df2 = v_df1 - RNG.randint(9, 23)
v_self = RNG.randint(7000, 9600)
v_nt = RNG.randint(11, 24)
v_ns = RNG.randint(280, 420)
v_unver = RNG.randint(450, 620)
v_pp = RNG.randint(31, 49)
v_exp = RNG.randint(60, 95)
v_fut = RNG.randint(1800, 2600)
v_ap1 = RNG.choice([13.8, 14.2, 14.6])
TOL_AP = 0.2
v_ap2 = round(v_ap1 + 0.3, 1)              # 两区间交叠但不相等 -> compatible
v_ge = RNG.choice([0.7, 0.8, 0.9])
v_ge2 = 0.4                                # ge v_ge 与 eq 0.4 不相交 -> contradicts
v_bl = RNG.randint(1200, 1215)
v_bh = v_bl + RNG.randint(18, 30)
v_be = v_bh + RNG.randint(15, 30)          # 落在 between 之外 -> contradicts
v_ca = RNG.randint(32, 40)
v_cb = RNG.randint(18, 26)
v_sa = RNG.randint(1100, 1400)
v_sb = RNG.randint(820, 1000)
v_ta = RNG.randint(115, 140)
v_tb = RNG.randint(100, 135)
v_so = RNG.randint(70, 99)
v_dup = RNG.randint(4200, 5200)
v_ov = RNG.randint(24, 44)
v_op = RNG.randint(7, 13)

PROPS = {}


def add(p, truth, es, vs):
    PROPS[p["id"]] = p
    EXPECTED[p["id"]] = (truth, es, vs)


EXPECTED = {}
DOMAINS = {}

# --- 直接事实 + 同组冲突（双方 verified）-----------------------------------
add(P("DF-1", "古籍装帧", "清河文庙藏经阁", "存世宋版卷数", v_df1, "卷",
      evidence=[ev("E-DF1", "supports", source="清河文庙清点组", locator="清点册:12")],
      raw_text="清河文庙藏经阁登记在册的存世宋版共有%d卷。" % v_df1),
    "T", "verified", "verified")
add(P("DF-2", "古籍装帧", "清河文庙藏经阁", "存世宋版卷数", v_df2, "卷",
      evidence=[ev("E-DF2", "supports", source="清河地方志办", locator="复核表:3")],
      raw_text="清河文庙藏经阁近年清点结果为存世宋版%d卷。" % v_df2),
    "T", "verified", "verified")

# --- 未核验 / 自报 trusted / 无来源（均不得进 core）------------------------
add(P("U-SELF", "文房制墨", "松烟墨坊", "年产墨锭", v_self, "锭",
      evidence=[ev("E-SELF", "supports", trusted=False, verification="verified",
                   source="松烟墨坊自报材料", locator="自报:1")],
      raw_text="松烟墨坊自报年产墨锭%d锭，并自称已通过核验。" % v_self),
    "U_UNCOVERED", "supported", "unverified")
add(P("U-NOTRUST", "文房制墨", "松烟墨坊", "制墨工坊数", v_nt, "间",
      evidence=[ev("E-NOTRUST", "supports", verification="verified", omit_trusted=True,
                   source="坊间名录", locator="名录:8")],
      raw_text="一份坊间名录记载松烟墨坊有制墨工坊%d间。" % v_nt),
    "U_UNCOVERED", "supported", "unverified")
add(P("U-NOSRC", "文房制墨", "松烟墨坊", "老墨存世量", v_ns, "锭",
      evidence=[ev("E-NOSRC", "supports", trusted=True, verification="verified")],
      raw_text="松烟墨坊老墨存世量约%d锭，仅见于口述，未留下可追溯出处。" % v_ns,
      raw_source="", raw_locator=""),
    # 2026-12-31 修订：无来源的自报 verified 不再把 verification_status 抬成 verified
    "U_NOREF", "unverifiable", "unverified")
add(P("U-UNVER-SUPPORT", "文房制墨", "松烟墨坊", "松烟产量", v_unver, "担",
      evidence=[ev("E-UNVER", "supports", trusted=True, verification="unverified",
                   source="老匠人口述", locator="录音:5")],
      raw_text="一位老匠人口述松烟墨坊年产松烟%d担。" % v_unver),
    "U_UNCOVERED", "supported", "unverified")
add(P("SUP-1", "文房制墨", "松烟墨坊", "制墨匠人数", v_pp, "人",
      evidence=[ev("E-SUP1", "supports", trusted=False, verification="unverified",
                   source="论坛帖", locator="帖:42")],
      raw_text="论坛帖称松烟墨坊有制墨匠人%d人。" % v_pp),
    "U_UNCOVERED", "supported", "unverified")

# --- 过期 / 未来 -----------------------------------------------------------
add(P("X-EXPIRED", "陶瓷窑口", "龙泉窑青瓷盘", "出土数量", v_exp, "件",
      time_scope=YEAR_EXP,
      evidence=[ev("E-EXP", "supports", source="考古队旧档", locator="旧档:%s" % YEAR_EXP)],
      raw_text="龙泉窑青瓷盘在%s年的考古统计中出土%d件。" % (YEAR_EXP, v_exp)),
    "S", "verified", "verified")
add(P("X-FUTURE", "陶瓷窑口", "龙泉窑青瓷盘", "窑址面积", v_fut, "平方米",
      time_scope=YEAR_FUT,
      evidence=[ev("E-FUT", "supports", source="窑址勘测计划", locator="计划:%s" % YEAR_FUT)],
      raw_text="龙泉窑青瓷盘窑址面积勘定约为%d平方米，计划在%s年公布。" % (v_fut, YEAR_FUT)),
    "T", "verified", "verified")

# --- 否定（极性 false）与未知 ----------------------------------------------
add(P("NEG-T", "陶瓷窑口", "龙泉窑青瓷盘", "刻款", "刻款", None, polarity=False,
      evidence=[ev("E-NEGT", "supports", source="器物辨伪组", locator="辨伪:6")],
      raw_text="龙泉窑青瓷盘经辨认为不带刻款。"),
    "T", "verified", "verified")
add(P("NEG-U", "陶瓷窑口", "龙泉窑青瓷盘", "修补痕迹", "修补痕迹", None, polarity=False,
      evidence=[], raw_text="龙泉窑青瓷盘是否有修补痕迹，目前尚无可靠记录。"),
    "U_NOREF", "unknown", "unverified")

# --- 数值容差：approx（交叠）/ ge（边界外）/ between（区间外）--------------
add(P("APPROX-1", "陶瓷窑口", "景德镇窑青花碗", "口径", v_ap1, "厘米", relation="approx",
      tolerance=TOL_AP, evidence=[ev("E-AP1", "supports", source="窑口实测", locator="实测:1")],
      raw_text="景德镇窑青花碗口径约为%.1f厘米，允许%.1f厘米误差。" % (v_ap1, TOL_AP)),
    "T", "verified", "verified")
add(P("APPROX-2", "陶瓷窑口", "景德镇窑青花碗", "口径", v_ap2, "厘米", relation="approx",
      tolerance=TOL_AP, evidence=[ev("E-AP2", "supports", source="窑口复测", locator="复测:2")],
      raw_text="景德镇窑青花碗复测口径约为%.1f厘米，允许%.1f厘米误差。" % (v_ap2, TOL_AP)),
    "T", "verified", "verified")
add(P("GE-1", "陶瓷窑口", "婺州窑青瓷碗", "釉层厚度", v_ge, "毫米", relation="ge",
      evidence=[ev("E-GE1", "supports", source="釉层抽检", locator="抽检:4")],
      raw_text="婺州窑青瓷碗釉层厚度不小于%.1f毫米。" % v_ge),
    "T", "verified", "verified")
add(P("GE-2", "陶瓷窑口", "婺州窑青瓷碗", "釉层厚度", v_ge2, "毫米", relation="eq",
      evidence=[ev("E-GE2", "supports", source="旧测记录", locator="旧测:9")],
      raw_text="婺州窑青瓷碗釉层厚度为%.1f毫米。" % v_ge2),
    "T", "verified", "verified")
add(P("BETWEEN-1", "陶瓷窑口", "婺州窑青瓷碗", "烧成温度", v_bl, "摄氏度", relation="between",
      high=v_bh, evidence=[ev("E-BT1", "supports", source="窑炉测温", locator="测温:2")],
      raw_text="婺州窑青瓷碗烧成温度在%d至%d摄氏度之间。" % (v_bl, v_bh)),
    "T", "verified", "verified")
add(P("BETWEEN-2", "陶瓷窑口", "婺州窑青瓷碗", "烧成温度", v_be, "摄氏度", relation="eq",
      evidence=[ev("E-BT2", "supports", source="窑工回忆", locator="回忆:7")],
      raw_text="婺州窑青瓷碗烧成温度记录为%d摄氏度。" % v_be),
    "T", "verified", "verified")

# --- 多条件（不同条件不相冲突）/ 不同范围 / 不同时间 -----------------------
add(P("COND-A", "木版印刷", "广陵刻经处", "日刻版数", v_ca, "版",
      conditions=["刻工两人", "夜间不施工"],
      evidence=[ev("E-CONDA", "supports", source="刻经处日志", locator="日志:甲")],
      raw_text="两名刻工同时作业时，广陵刻经处日刻版数为%d版，夜间不施工。" % v_ca),
    "T", "verified", "verified")
add(P("COND-B", "木版印刷", "广陵刻经处", "日刻版数", v_cb, "版",
      conditions=["刻工一人"],
      evidence=[ev("E-CONDB", "supports", source="刻经处日志", locator="日志:乙")],
      raw_text="一名刻工单独作业时，广陵刻经处日刻版数为%d版。" % v_cb),
    "T", "verified", "verified")
add(P("SCOPE-A", "宣纸原料", "宣纸原料池", "纸浆存量", v_sa, "公斤", scope="东池",
      evidence=[ev("E-SCOPEA", "supports", source="原料池月报", locator="月报:东")],
      raw_text="宣纸原料池东池纸浆存量为%d公斤。" % v_sa),
    "T", "verified", "verified")
add(P("SCOPE-B", "宣纸原料", "宣纸原料池", "纸浆存量", v_sb, "公斤", scope="西池",
      evidence=[ev("E-SCOPEB", "supports", source="原料池月报", locator="月报:西")],
      raw_text="宣纸原料池西池纸浆存量为%d公斤。" % v_sb),
    "T", "verified", "verified")
add(P("TIME-A", "文房制墨", "苍梧墨庄", "年度晾墨天数", v_ta, "天", time_scope=YEAR_CUR,
      evidence=[ev("E-TIMEA", "supports", source="墨庄年报", locator="年报:%s" % YEAR_CUR)],
      raw_text="苍梧墨庄%s年度晾墨天数为%d天。" % (YEAR_CUR, v_ta)),
    "T", "verified", "verified")
add(P("TIME-B", "文房制墨", "苍梧墨庄", "年度晾墨天数", v_tb, "天", time_scope=YEAR_FUT,
      evidence=[ev("E-TIMEB", "supports", source="墨庄规划", locator="规划:%s" % YEAR_FUT)],
      raw_text="苍梧墨庄%s年度晾墨天数为%d天。" % (YEAR_FUT, v_tb)),
    "T", "verified", "verified")

# --- 单条 sup+opp 冲突（X）--------------------------------------------------
add(P("SUPOPP-1", "古籍修复", "栖霞古籍修复室", "待修册数", v_so, "册",
      evidence=[ev("E-SO1", "supports", source="修复室台账", locator="台账:1"),
                ev("E-SO2", "opposes", source="盘点小组", locator="盘点:2")],
      raw_text="栖霞古籍修复室待修册数为%d册。" % v_so),
    "X", "conflicted", "verified")

# --- 重复转载（同命题、不同正文）-------------------------------------------
add(P("DUP-1", "紫砂陶艺", "阳羡紫砂坊", "年产量", v_dup, "把",
      evidence=[ev("E-DUP1", "supports", source="阳羡年报", locator="年报:1")],
      raw_text="阳羡紫砂坊年产紫砂壶%d把。" % v_dup),
    "T", "verified", "verified")
add(P("DUP-2", "紫砂陶艺", "阳羡紫砂坊", "年产量", v_dup, "把",
      evidence=[ev("E-DUP2", "supports", source="阳羡统计公报", locator="公报:2")],
      raw_text="阳羡紫砂坊年度产量登记为%d把紫砂壶，登记表注明该数字为全年成品总数。" % v_dup),
    "T", "verified", "verified")

# --- 已核验反对（F）/ 未核验反对（U_UNCOVERED）-----------------------------
add(P("OPP-VERIFIED", "文房砚台", "龙尾砚坊", "年采石量", v_ov, "方",
      evidence=[ev("E-OV", "opposes", source="砚坊审计", locator="审计:3")],
      raw_text="龙尾砚坊年采石量为%d方。" % v_ov),
    "F", "opposed", "verified")
add(P("OPP-1", "紫砂陶艺", "阳羡紫砂坊", "窑数", v_op, "座",
      evidence=[ev("E-OP1", "opposes", trusted=False, verification="unverified",
                   source="网帖", locator="帖:9")],
      raw_text="阳羡紫砂坊共有窑%d座。" % v_op),
    "U_UNCOVERED", "opposed", "unverified")

# --- supplement：background / constraint；以及 background 冲突 ------------
add(P("BG-1", "陶瓷窑口", "景德镇窑区", "水运条件", "昌江可通舟楫", None, kind="background",
      evidence=[ev("E-BG1", "supports", source="窑区志", locator="志:水运")],
      raw_text="景德镇窑区水运条件：昌江可通舟楫，便于瓷土与柴薪运输。"),
    "T", "verified", "verified")
add(P("CON-1", "古籍修复", "古籍修复行业", "登记要求", "须登记修复前后影像", None, kind="constraint",
      evidence=[ev("E-CON1", "supports", source="行业规范", locator="规范:4")],
      raw_text="古籍修复行业规范要求：修复前后均须登记影像。"),
    "T", "verified", "verified")
add(P("BG-C1", "文房制墨", "苍梧墨庄", "晾墨方式", "阴干", None, kind="background",
      evidence=[ev("E-BGC1", "supports", source="墨庄志", locator="志:晾墨")],
      raw_text="苍梧墨庄传统晾墨方式为阴干。"),
    "T", "verified", "verified")
add(P("BG-C2", "文房制墨", "苍梧墨庄", "晾墨方式", "烘干", None, kind="background",
      evidence=[ev("E-BGC2", "supports", source="另一份墨庄志", locator="志:续")],
      raw_text="另有说法称苍梧墨庄晾墨方式为烘干。"),
    "T", "verified", "verified")

DOMAINS.update({
    "DF-1": "古籍装帧", "DF-2": "古籍装帧", "U-SELF": "文房制墨", "U-NOTRUST": "文房制墨",
    "U-NOSRC": "文房制墨", "U-UNVER-SUPPORT": "文房制墨", "SUP-1": "文房制墨",
    "X-EXPIRED": "陶瓷窑口", "X-FUTURE": "陶瓷窑口", "NEG-T": "陶瓷窑口",
    "NEG-U": "陶瓷窑口", "APPROX-1": "陶瓷窑口", "APPROX-2": "陶瓷窑口",
    "GE-1": "陶瓷窑口", "GE-2": "陶瓷窑口", "BETWEEN-1": "陶瓷窑口",
    "BETWEEN-2": "陶瓷窑口", "COND-A": "木版印刷", "COND-B": "木版印刷",
    "SCOPE-A": "宣纸原料", "SCOPE-B": "宣纸原料", "TIME-A": "文房制墨",
    "TIME-B": "文房制墨", "SUPOPP-1": "古籍修复", "DUP-1": "紫砂陶艺",
    "DUP-2": "紫砂陶艺", "OPP-VERIFIED": "文房砚台", "OPP-1": "紫砂陶艺",
    "BG-1": "陶瓷窑口", "CON-1": "古籍修复", "BG-C1": "文房制墨", "BG-C2": "文房制墨",
})

# 设计上的冲突组（同组且 compare_props == contradicts；稍后独立断言）
CONFLICT_GROUPS = [
    ["DF-1", "DF-2"],
    ["GE-1", "GE-2"],
    ["BETWEEN-1", "BETWEEN-2"],
    ["BG-C1", "BG-C2"],
]
CONFLICT_GROUP_MEMBERS = set(m for g in CONFLICT_GROUPS for m in g) | {"SUPOPP-1"}


# ===========================================================================
# 2. 独立判定器（不复用 assessment/compiler 的逻辑）
# ===========================================================================

def _as_date(s, end=False):
    parts = [int(x) for x in s.split("-")]
    if len(parts) == 1:
        return datetime.date(parts[0], 12 if end else 1, 31 if end else 1)
    if len(parts) == 2:
        y, m = parts
        return datetime.date(y, m, calendar.monthrange(y, m)[1] if end else 1)
    return datetime.date(parts[0], parts[1], parts[2])


def oracle_temporal(prop):
    ts = prop.get("time_scope")
    lo = hi = None
    if isinstance(ts, str) and ts.strip():
        s = ts.strip()
        if re.match(r"^\d{4}$", s):
            lo, hi = _as_date(s, False), _as_date(s, True)
        elif re.match(r"^\d{4}-\d{2}$", s):
            lo, hi = _as_date(s, False), _as_date(s, True)
        elif re.match(r"^\d{4}-\d{2}-\d{2}$", s):
            lo = hi = _as_date(s)
    elif isinstance(ts, dict):
        if ts.get("from"):
            lo = _as_date(ts["from"])
        if ts.get("to"):
            hi = _as_date(ts["to"], True)
    if lo is not None and AS_OF_DATE < lo:
        return "future"
    if hi is not None and AS_OF_DATE > hi:
        return "expired"
    if lo is not None or hi is not None:
        return "current"
    return "unknown"


def _src(e):
    return bool((e.get("source_id") or "").strip() or (e.get("locator") or "").strip())


def oracle_es(ev_list):
    if not ev_list:
        return "unknown"
    usable = []
    for e in ev_list:
        if not isinstance(e, dict) or not _src(e):
            continue
        if e.get("stance") not in ("supports", "opposes"):
            continue
        if str(e.get("verification", "")).lower() in ("failed", "timeout", "unparsed"):
            continue
        usable.append(e)
    if not usable:
        return "unverifiable"
    supp = [e for e in usable if e["stance"] == "supports"]
    opp = [e for e in usable if e["stance"] == "opposes"]
    if supp and opp:
        return "conflicted"
    if supp:
        return "verified" if any(e.get("trusted") is True and
                                 str(e.get("verification", "")).lower() == "verified"
                                 for e in supp) else "supported"
    if opp:
        return "opposed"
    return "unverifiable"


def oracle_vs(ev_list):
    # 2026-12-31 修订：只有「有来源 + stance 合法 + 未失败」的 trusted+verified 证据
    # 才能把 verification_status 抬成 verified（无来源/非法 stance 的自报 verified 不计）。
    def ver(e):
        return str(e.get("verification", "")).lower() if isinstance(e, dict) else ""
    for e in ev_list:
        if not isinstance(e, dict) or not _src(e):
            continue
        if e.get("stance") not in ("supports", "opposes"):
            continue
        if ver(e) in ("failed", "timeout", "unparsed"):
            continue
        if e.get("trusted") is True and ver(e) == "verified":
            return "verified"
    for v in ("failed", "timeout", "unparsed"):
        if any(ver(e) == v for e in ev_list):
            return v
    return "unverified"


def oracle_truth(prop):
    ev_list = prop.get("evidence") or []
    es, vs, tm = oracle_es(ev_list), oracle_vs(ev_list), oracle_temporal(prop)
    verifs = {str(e.get("verification", "")).lower()
              for e in ev_list if isinstance(e, dict)}
    if "timeout" in verifs:
        return "U_TIMEOUT"
    if "unparsed" in verifs:
        return "U_UNPARSED"
    if es == "conflicted":
        return "X"
    if es in ("unknown", "unverifiable"):
        return "U_NOREF"
    if es == "verified" and tm == "expired":
        return "S"
    if es == "verified":
        return "T"
    if es == "opposed" and vs == "verified":
        return "F"
    return "U_UNCOVERED"


ORACLE = {}
for _pid, _p in PROPS.items():
    _tm = oracle_temporal(_p)
    ORACLE[_pid] = (oracle_truth(_p), oracle_es(_p["evidence"]),
                    oracle_vs(_p["evidence"]), _tm)


def oracle_region(pid, ids=None):
    """ids = 本次任务/task 内的命题 id 集合（冲突须有对照才成立；缺省用全量）。"""
    truth, es, _vs, _tm = ORACLE[pid]
    p = PROPS[pid]
    scope_ids = set(PROPS.keys()) if ids is None else set(ids)
    in_conflict = any(pid in g and len([m for m in g if m in scope_ids]) >= 2
                      for g in CONFLICT_GROUPS)
    if in_conflict or es == "conflicted" or truth == "X":
        return "conflict"
    if (p.get("kind") or "fact") in ("background", "constraint"):
        return "supplement"
    if truth == "T" and es == "verified":
        return "core"
    if truth == "S" or es in ("supported", "opposed"):
        return "support"
    return "unknown"


def oracle_tag(pid, region):
    truth, es, vs, _tm = ORACLE[pid]
    p = PROPS[pid]
    if region == "core":
        # 2026-12-31 修订：已核验的未来/无日期命题不再用裸 [T] 表达
        if _tm == "future":
            return "[T-未来]"
        if _tm == "unknown":
            return "[T-时间未明确]"
        return "[T]"
    if region == "conflict":
        return "[冲突]"
    if region == "unknown":
        return "[未知-%s]" % truth
    if region == "support":
        if truth == "S":
            return "[S-过期]"
        if es == "opposed":
            return "[反对-已核验]" if vs == "verified" else "[反对-未核验]"
        if es == "supported":
            return "[支持-未核验]"
        return None
    if region == "supplement":
        return "[约束]" if p.get("kind") == "constraint" else "[背景]"
    return None


# 无论是否在冲突组里都不得进 core 的命题：非 T / 非已核验 / 本身 conflicted / 单条 X
NEVER_CORE_BASE = sorted(pid for pid in PROPS
                         if ORACLE[pid][0] != "T" or ORACLE[pid][1] != "verified"
                         or pid == "SUPOPP-1")


def _num(x):
    if isinstance(x, bool):
        return str(x)
    if isinstance(x, float) and x.is_integer():
        return str(int(x))
    return str(x)


def expected_precision(prop):
    """独立复算序列化里的「精度：」段（按规格第 4 节的 relation/tolerance/unit）。"""
    o = prop.get("object")
    neg = prop.get("polarity", True) is False
    if isinstance(o, dict):
        rel = str(o.get("relation") or "eq").strip().lower()
        unit = o.get("unit")
        unit_s = (" " + unit.strip()) if isinstance(unit, str) and unit.strip() else ""
        v = o.get("value")
        if rel == "eq":
            body = "=" + _num(v)
        elif rel == "approx":
            body = "≈%s±%s" % (_num(v), _num(o.get("tolerance", 0)))
        elif rel == "gt":
            body = ">" + _num(v)
        elif rel == "ge":
            body = "≥" + _num(v)
        elif rel == "lt":
            body = "<" + _num(v)
        elif rel == "le":
            body = "≤" + _num(v)
        elif rel == "between":
            body = "%s~%s" % (_num(o.get("low", v)), _num(o.get("high")))
        elif rel == "neq":
            body = "≠" + _num(v)
        else:
            body = "%s %s" % (rel, _num(v))
        s = body + unit_s
    else:
        s = _num(o)
    return ("非(%s)" % s) if neg else s


# 与实现同口径的通用 n-gram 相关性（独立复算，用于确认夹具确实高于 0.05 阈值）
_CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]+")
_WORD_RUN = re.compile(r"[A-Za-z0-9]+")


def _tokens(text):
    out = set()
    for run in _CJK_RUN.findall(text or ""):
        if len(run) == 1:
            out.add(run)
        else:
            for i in range(len(run) - 1):
                out.add(run[i:i + 2])
    for w in _WORD_RUN.findall(text or ""):
        out.add(w.lower())
    return out


def _object_blob(obj):
    if obj is None:
        return ""
    if isinstance(obj, dict):
        vals = []
        for k in sorted(obj.keys(), key=str):
            v = obj[k]
            if isinstance(v, bool):
                vals.append(str(v))
            elif isinstance(v, (int, float)):
                vals.append(_num(v))
            elif isinstance(v, str):
                vals.append(v)
        return " ".join(vals)
    return _num(obj)


def relevance_oracle(prop, task):
    raw = prop.get("raw") or {}
    parts = [raw.get("text") if isinstance(raw.get("text"), str) else "",
             prop.get("subject") if isinstance(prop.get("subject"), str) else "",
             prop.get("predicate") if isinstance(prop.get("predicate"), str) else "",
             _object_blob(prop.get("object"))]
    qt = _tokens(" ".join([task.get("question", "")] + list(task.get("focus", []))))
    pt = _tokens(" ".join(parts))
    if not qt or not pt:
        return 0.0
    return len(qt & pt) / len(qt)


# ===========================================================================
# 3. 任务（10 个，六种 task_type 全覆盖）
# ===========================================================================

TASKS = [
    {"id": "T01", "prop_ids": ["DF-1", "DF-2"],
     "question": "清河文庙藏经阁现存宋版究竟有多少卷？",
     "focus": ["清河文庙藏经阁", "存世宋版卷数"], "task_type": "conflict", "token_budget": 600},
    {"id": "T02", "prop_ids": ["DF-1"],
     "question": "清河文庙藏经阁的存世宋版卷数是多少？",
     "focus": ["清河文庙藏经阁", "存世宋版卷数"], "task_type": "lookup", "token_budget": 400},
    {"id": "T03", "prop_ids": ["U-SELF", "U-NOTRUST", "U-NOSRC", "U-UNVER-SUPPORT", "SUP-1"],
     "question": "松烟墨坊的年产墨锭、制墨工坊数、老墨存世量、松烟产量和制墨匠人数分别是多少？",
     "focus": ["松烟墨坊", "年产墨锭", "制墨工坊数", "老墨存世量", "松烟产量", "制墨匠人数"],
     "task_type": "evidence_gap", "token_budget": 900},
    {"id": "T04", "prop_ids": ["APPROX-1", "APPROX-2", "GE-1", "GE-2", "BETWEEN-1", "BETWEEN-2"],
     "question": "景德镇窑青花碗口径、婺州窑青瓷碗釉层厚度与烧成温度分别是多少？",
     "focus": ["景德镇窑青花碗", "口径", "婺州窑青瓷碗", "釉层厚度", "烧成温度"],
     "task_type": "inference", "token_budget": 900},
    {"id": "T05", "prop_ids": ["COND-A", "COND-B", "SCOPE-A", "SCOPE-B", "TIME-A", "TIME-B"],
     "question": "广陵刻经处日刻版数、宣纸原料池纸浆存量、苍梧墨庄年度晾墨天数在不同条件、范围和时间下分别是多少？",
     "focus": ["广陵刻经处", "日刻版数", "宣纸原料池", "纸浆存量", "苍梧墨庄", "年度晾墨天数"],
     "task_type": "general", "token_budget": 900},
    {"id": "T06", "prop_ids": ["SUPOPP-1", "NEG-T", "NEG-U", "OPP-VERIFIED", "OPP-1"],
     "question": "栖霞古籍修复室待修册数、龙泉窑青瓷盘是否带刻款与是否有修补痕迹、龙尾砚坊年采石量、阳羡紫砂坊窑数分别是多少？",
     "focus": ["栖霞古籍修复室", "待修册数", "龙泉窑青瓷盘", "刻款", "修补痕迹", "龙尾砚坊",
               "年采石量", "阳羡紫砂坊", "窑数"],
     "task_type": "general", "token_budget": 1000},
    {"id": "T07", "prop_ids": ["X-EXPIRED", "X-FUTURE"],
     "question": "龙泉窑青瓷盘出土数量与窑址面积分别是多少？",
     "focus": ["龙泉窑青瓷盘", "出土数量", "窑址面积"], "task_type": "historical",
     "token_budget": 600},
    {"id": "T08", "prop_ids": ["DUP-1", "DUP-2"],
     "question": "阳羡紫砂坊年产紫砂壶多少把？",
     "focus": ["阳羡紫砂坊", "年产量"], "task_type": "lookup", "token_budget": 500},
    {"id": "T09", "prop_ids": ["BG-1", "CON-1", "BG-C1", "BG-C2"],
     "question": "景德镇窑区水运条件、古籍修复登记要求、苍梧墨庄晾墨方式分别是什么？",
     "focus": ["景德镇窑区", "水运条件", "古籍修复", "登记要求", "苍梧墨庄", "晾墨方式"],
     "task_type": "inference", "token_budget": 800},
    {"id": "T10", "prop_ids": list(PROPS.keys()),
     "question": ("请综合整理清河文庙藏经阁、松烟墨坊、龙泉窑青瓷盘、景德镇窑青花碗、婺州窑青瓷碗、"
                  "广陵刻经处、宣纸原料池、苍梧墨庄、栖霞古籍修复室、阳羡紫砂坊、龙尾砚坊的记录。"),
     "focus": ["清河文庙藏经阁", "松烟墨坊", "龙泉窑青瓷盘", "景德镇窑青花碗", "婺州窑青瓷碗",
               "广陵刻经处", "宣纸原料池", "苍梧墨庄", "栖霞古籍修复室", "阳羡紫砂坊", "龙尾砚坊"],
     "task_type": "general", "token_budget": 4000, "explicit_relevance": True},
]

# 编译器现在「总是重算 assessment」：时间口径必须由 task 显式冻结，否则会落到真实当前时间。
for _task_def in TASKS:
    _task_def["as_of"] = AS_OF

HEADER_TO_REGION = {v: k for k, v in cc.REGION_HEADERS.items()}
SUPPORT_TAGS = {"[支持-未核验]", "[S-过期]", "[反对-未核验]", "[反对-已核验]"}
# 2026-12-31：core 区三种标签（[T] 仅限时间明确且非未来的已核验命题）
CORE_TAGS = {"[T]", "[T-未来]", "[T-时间未明确]"}
SUPP_TAGS = {"[背景]", "[约束]"}
DEDUP_EXPECTED = {"DUP-1": "DUP-2"}


def build_task_props(task):
    assessed = asm.assess_many([PROPS[i] for i in task["prop_ids"]], as_of=AS_OF)
    props = copy.deepcopy(assessed)
    if task.get("explicit_relevance"):
        # T10 压全体入场：显式 relevance（0.35..0.95），专门扫预算/打乱顺序
        for k, p in enumerate(props):
            p["relevance"] = round(0.35 + 0.6 * ((k * 7) % 11) / 10.0, 3)
    return props


def parse_blocks(text):
    blocks = {r: [] for r in cc.REGIONS}
    cur = None
    for line in text.splitlines():
        if line in HEADER_TO_REGION:
            cur = HEADER_TO_REGION[line]
            continue
        if cur is not None:
            blocks[cur].append(line)
    return blocks


def entry_lines(blocks, region):
    return [l for l in blocks[region] if l.startswith("- ")]


def tag_of(line):
    j = line.find("]")
    return line[2:j + 1] if j >= 0 else "?"


def conflict_groups_in(ids):
    ids = set(ids)
    groups = [[m for m in g if m in ids] for g in CONFLICT_GROUPS]
    groups = [g for g in groups if len(g) >= 2]   # 只剩单边不构成冲突组
    if "SUPOPP-1" in ids:
        groups.append(["SUPOPP-1"])
    return groups


def audit_result(o, budget, task, ids, members, groups, expected_dedup):
    """单次编译结果的硬性质审计；返回错误列表（空 = 全过）。"""
    errs = []
    text = o["text"]
    task_conflict_members = set(m for g in groups if len(g) >= 2 for m in g)
    if o.get("budget_tokens") != budget:
        errs.append("budget_tokens=%r != %r" % (o.get("budget_tokens"), budget))
    if o.get("task_id") != task["id"]:
        errs.append("task_id=%r" % o.get("task_id"))
    if o["used_tokens"] != cc.estimate_tokens(text):
        errs.append("used_tokens != estimate(text)")
    if o["used_tokens"] > budget:
        errs.append("used_tokens %d > budget %d" % (o["used_tokens"], budget))
    got = {}
    for r in cc.REGIONS:
        for pid in o["regions"][r]:
            if pid in got:
                errs.append("id %s in two regions" % pid)
            got[pid] = r
    if o["manifest"]["included"] != got:
        errs.append("manifest.included != regions")
    if o["counts"] != {r: len(o["regions"][r]) for r in cc.REGIONS}:
        errs.append("counts != len(regions)")
    if o["manifest"]["counts"] != o["counts"]:
        errs.append("manifest.counts != counts")
    if o["manifest"]["deduped"] != expected_dedup:
        errs.append("deduped=%r expected %r" % (o["manifest"]["deduped"], expected_dedup))

    if text == "":
        if o["used_tokens"] != 0:
            errs.append("empty text but used_tokens=%d" % o["used_tokens"])
        if any(o["regions"][r] for r in cc.REGIONS):
            errs.append("empty text but regions nonempty")
    else:
        pos = []
        for r in cc.REGIONS:
            c = text.count(cc.REGION_HEADERS[r])
            if c != 1:
                errs.append("header %s appears %d times" % (r, c))
            pos.append(text.find(cc.REGION_HEADERS[r]))
        if all(p >= 0 for p in pos) and pos != sorted(pos):
            errs.append("headers not in fixed order")
        blocks = parse_blocks(text)
        if not blocks["unknown"] or blocks["unknown"][0] != cc.UNKNOWN_NOTE:
            errs.append("unknown note line missing/not first in unknown block")
        for r in cc.REGIONS:
            lines = entry_lines(blocks, r)
            if len(lines) != len(o["regions"][r]):
                errs.append("region %s: %d entry lines vs %d ids" %
                            (r, len(lines), len(o["regions"][r])))
            for l in lines:
                tag = tag_of(l)
                if not l.endswith("）"):
                    errs.append("entry line not closed (truncated?): %s" % l[:40])
                if r == "core" and tag not in CORE_TAGS:
                    errs.append("core tag %s" % tag)
                if r == "conflict" and tag != "[冲突]":
                    errs.append("conflict tag %s" % tag)
                if r == "unknown" and not tag.startswith("[未知"):
                    errs.append("unknown tag %s" % tag)
                if r == "support" and tag not in SUPPORT_TAGS:
                    errs.append("support tag %s" % tag)
                if r == "supplement" and tag not in SUPP_TAGS:
                    errs.append("supplement tag %s" % tag)
                if r != "core" and tag in CORE_TAGS:
                    errs.append("core tag %s outside core" % tag)
        ub = "\n".join(blocks["unknown"])
        if any(t in ub for t in CORE_TAGS) or "[F]" in ub or "假" in ub:
            errs.append("unknown block rendered as T/F/假")
        for r in ("support", "conflict", "unknown", "supplement"):
            for l in entry_lines(blocks, r):
                if tag_of(l) in CORE_TAGS:
                    errs.append("core-tag entry outside core")

    # (b) 冲突组成对/整组原子性
    for grp in groups:
        present = [m for m in grp if m in got]
        if present:
            if len(present) != len(grp):
                errs.append("conflict group split: %s present=%s" % (grp, present))
            elif any(got[m] != "conflict" for m in grp):
                errs.append("conflict group outside conflict region: %s" % grp)

    # 入参覆盖：每条（除已去重）要么入选，要么因 budget 丢弃（低相关在生成器外单测）
    dropped = {}
    for d in o["manifest"]["dropped"]:
        dropped[d["id"]] = d["reason"]
    for pid in members:
        if pid in got:
            if pid in dropped:
                errs.append("both included and dropped: %s" % pid)
        elif dropped.get(pid) != "budget":
            errs.append("missing %s (dropped reason=%r)" % (pid, dropped.get(pid)))
    for pid in ids:
        if pid not in members and pid in got:
            errs.append("deduped id %s still included" % pid)
    for pid in dropped:
        if pid not in ids:
            errs.append("dropped unknown id %s" % pid)
        if pid not in members:
            errs.append("deduped id %s in dropped" % pid)

    # (a) core 只允许「独立判定为已核验支持且未过期、且不在冲突组」的命题
    for pid, r in got.items():
        if r == "core":
            truth, es, _vs, _tm = ORACLE[pid]
            if truth != "T" or es != "verified" or pid in task_conflict_members:
                errs.append("core contains non-eligible %s (%s/%s)" % (pid, truth, es))
    if text:
        core_text = "\n".join(entry_lines(parse_blocks(text), "core"))
        for pid in list(NEVER_CORE_BASE) + sorted(task_conflict_members):
            if PROPS[pid]["raw"]["text"] in core_text:
                errs.append("never-core raw text in core: %s" % pid)
    return errs


def fidelity_errors(o):
    """(f)(e) 序列化保真：正文/来源/日期/条件/范围/精度/标签/否定极性。"""
    errs = []
    blocks = parse_blocks(o["text"])
    for r in cc.REGIONS:
        for pid in o["regions"][r]:
            p = PROPS[pid]
            raw = p["raw"]["text"]
            lines = [l for l in entry_lines(blocks, r) if raw in l]
            if len(lines) != 1:
                errs.append("%s: raw text found in %d lines of %s" % (pid, len(lines), r))
                continue
            line = lines[0]
            exp_tag = oracle_tag(pid, r)
            if not line.startswith("- %s " % exp_tag):
                errs.append("%s: tag=%s expected %s" % (pid, tag_of(line), exp_tag))
            if p["raw"].get("source_id") and ("来源：" + p["raw"]["source_id"]) not in line:
                errs.append("%s: source_id missing" % pid)
            if p["raw"].get("locator") and p["raw"]["locator"] not in line:
                errs.append("%s: locator missing" % pid)
            if not p["raw"].get("source_id") and "来源：未注明" not in line:
                errs.append("%s: expected 来源：未注明" % pid)
            nts = pr.normalize_proposition(p)["time_scope"]
            exp_date = "%s~%s" % (nts.get("from"), nts.get("to"))
            if ("日期：" + exp_date) not in line:
                errs.append("%s: date %s missing" % (pid, exp_date))
            conds = p.get("conditions") or []
            if conds:
                for c in conds:
                    if c not in line:
                        errs.append("%s: condition %s missing" % (pid, c))
            elif "条件：无" not in line:
                errs.append("%s: 条件：无 missing" % pid)
            scope = p.get("scope")
            exp_scope = "未限定" if scope in (None, "", "*") else scope
            if ("范围：" + exp_scope) not in line:
                errs.append("%s: scope %s missing" % (pid, exp_scope))
            if ("精度：" + expected_precision(p)) not in line:
                errs.append("%s: precision %s missing" % (pid, expected_precision(p)))
            # 否定只能来自命题 polarity=False 本身
            if ("精度：非(" in line) != (p.get("polarity", True) is False):
                errs.append("%s: negation marker mismatch polarity" % pid)
            if "；证据：" not in line or "；时效：" not in line or not line.endswith("）"):
                errs.append("%s: metadata tail truncated" % pid)
    return errs


# ===========================================================================
# 4. 开始检查
# ===========================================================================
print("=" * 100)
print("TF-DCA 命题编译层 红队/泛化审计  (seed=%d, as_of=%s)" % (SEED, AS_OF))
print("=" * 100)

# ---- 4.1 夹具规模与领域分散度 ---------------------------------------------
check("fixture: >=30 propositions", len(PROPS) >= 30, "props=%d" % len(PROPS))
check("fixture: >=8 tasks", len(TASKS) >= 8, "tasks=%d" % len(TASKS))
check("fixture: >=6 domains, none from experiments",
      len(set(DOMAINS.values())) >= 6, "domains=%s" % sorted(set(DOMAINS.values())))
check("fixture: covers 6 task_types",
      set(t["task_type"] for t in TASKS) == set(cc.TASK_TYPES),
      sorted(set(t["task_type"] for t in TASKS)))

# ---- 4.2 独立判定器 vs assessment 层 --------------------------------------
mis = []
for pid, p in PROPS.items():
    a = asm.assess(p, as_of=AS_OF)
    got = (a["assessment"]["truth_status"], a["assessment"]["evidence_status"],
           a["assessment"]["verification_status"], a["assessment"]["temporal_status"])
    want_tm = ("expired" if pid == "X-EXPIRED" else
               "future" if pid in ("X-FUTURE", "TIME-B") else "current")
    exp = EXPECTED[pid] + (want_tm,)
    if ORACLE[pid] != exp:
        mis.append("%s oracle=%s expected=%s" % (pid, ORACLE[pid], exp))
    if got != exp:
        mis.append("%s assessment=%s expected=%s" % (pid, got, exp))
check("assessment layer == independent oracle for all 32 props", not mis,
      "; ".join(mis[:4]))

# 未被原样保留（不改入参）
_snapshot = copy.deepcopy(PROPS["DF-1"])
asm.assess(PROPS["DF-1"], as_of=AS_OF)
check("assessment does not mutate input", PROPS["DF-1"] == _snapshot)

# 同组关系独立断言
rel_cases = [
    ("DF-1", "DF-2", "contradicts"),
    ("GE-1", "GE-2", "contradicts"),
    ("BETWEEN-1", "BETWEEN-2", "contradicts"),
    ("BG-C1", "BG-C2", "contradicts"),
    ("APPROX-1", "APPROX-2", "compatible"),
    ("COND-A", "COND-B", "unrelated"),
    ("SCOPE-A", "SCOPE-B", "unrelated"),
    ("TIME-A", "TIME-B", "unrelated"),
    ("DF-1", "DF-2", "contradicts"),
]
_bad = []
for a, b, want in rel_cases:
    got = pr.compare_props(PROPS[a], PROPS[b])
    if got != want:
        _bad.append("%s vs %s = %s want %s" % (a, b, got, want))
check("compare_props: conflict/compatible/unrelated as designed", not _bad, "; ".join(_bad))

# 条件顺序不影响同组；条件不同=不同组；范围/时间不同=不同组
_ca_a = copy.deepcopy(PROPS["COND-A"])
_ca_b = copy.deepcopy(PROPS["COND-A"])
_ca_b["conditions"] = ["夜间不施工", "刻工两人"]        # 顺序打乱 + 大小写无关
_ca_b["id"] = "COND-A-reordered"
check("conditions: order-insensitive same_group", pr.same_group(_ca_a, _ca_b))
_ca_c = copy.deepcopy(PROPS["COND-A"])
_ca_c["conditions"] = ["刻工两人"]                      # 少一个条件 -> 不同组
check("conditions: subset is a different group", not pr.same_group(_ca_a, _ca_c))
_s1 = copy.deepcopy(PROPS["SCOPE-A"]); _s1["scope"] = "西池"
_s2 = copy.deepcopy(PROPS["TIME-A"]); _s2["time_scope"] = YEAR_FUT
check("scope/time differences are different groups",
      (not pr.same_group(PROPS["SCOPE-A"], _s1)) and (not pr.same_group(PROPS["TIME-A"], _s2)))

# compare_props 细项（独立于 owner 的自测）
def _pair(pid, **kw):
    p = copy.deepcopy(PROPS["APPROX-1"])
    p["id"] = pid
    p["object"] = kw.get("object", {"value": 1, "unit": "枚", "relation": "eq"})
    if "polarity" in kw:
        p["polarity"] = kw["polarity"]
    return p


_cmp = {}
for name, a_obj, b_obj, want in [
    ("neq vs eq(同值) -> compatible(不判矛盾)", {"value": 5, "unit": "枚", "relation": "neq"},
     {"value": 5, "unit": "枚", "relation": "eq"}, "compatible"),
    ("gt 20 vs eq 20(开区间边界) -> contradicts", {"value": 20, "unit": "枚", "relation": "gt"},
     {"value": 20, "unit": "枚", "relation": "eq"}, "contradicts"),
    ("ge 20 vs gt 20 -> gt implies ge", {"value": 20, "unit": "枚", "relation": "ge"},
     {"value": 20, "unit": "枚", "relation": "gt"}, "implied_by"),
    ("between[10,20] vs eq 15 -> between implied_by eq", {"value": 10, "high": 20, "unit": "枚", "relation": "between"},
     {"value": 15, "unit": "枚", "relation": "eq"}, "implied_by"),
    ("between[10,20] vs eq 25 -> contradicts", {"value": 10, "high": 20, "unit": "枚", "relation": "between"},
     {"value": 25, "unit": "枚", "relation": "eq"}, "contradicts"),
    ("equal numeric -> equivalent", {"value": 20, "unit": "枚", "relation": "eq"},
     {"value": 20.0, "unit": "枚", "relation": "eq"}, "equivalent"),
]:
    _cmp[name] = (pr.compare_props(_pair("a", object=a_obj), _pair("b", object=b_obj)), want)
for name, (got, want) in _cmp.items():
    check("compare_props: " + name, got == want, "got=%s want=%s" % (got, want))

_pol1 = _pair("pol1"); _pol2 = _pair("pol2"); _pol2["polarity"] = False
check("polarity opposite -> contradicts (same value)",
      pr.compare_props(_pol1, _pol2) == "contradicts")
_pol3 = _pair("pol3", object={"value": 6, "unit": "枚", "relation": "eq"}); _pol3["polarity"] = False
check("polarity opposite -> contradicts (different value)",
      pr.compare_props(_pol1, _pol3) == "contradicts")

# 校验：无 raw.text 不通过
_bad_v = pr.validate_proposition({"id": "no-raw", "subject": "s", "predicate": "p",
                                  "object": "v", "scope": "x"})
check("validate: missing raw.text rejected", bool(_bad_v), _bad_v)
check("validate: good fixture prop accepted",
      pr.validate_proposition(PROPS["APPROX-1"]) == [],
      pr.validate_proposition(PROPS["APPROX-1"]))

# ---- 4.3 逻辑层（三值真值函数）--------------------------------------------
_ok = True
for expr, atoms, want in [
    ("NOT P1", {"P1": "U"}, "U"),
    ("P1 AND P2", {"P1": "F", "P2": "U"}, "F"),
    ("P1 AND P2", {"P1": "T", "P2": "U"}, "U"),
    ("P1 AND P2", {"P1": "T", "P2": "T"}, "T"),
    ("P1 OR P2", {"P1": "T", "P2": "U"}, "T"),
    ("P1 OR P2", {"P1": "F", "P2": "U"}, "U"),
    ("P1 OR P2", {"P1": "F", "P2": "F"}, "F"),
    ("P1 IMPLIES P2", {"P1": "T", "P2": "U"}, "U"),
    ("P1 IMPLIES P2", {"P1": "F", "P2": "U"}, "T"),
    ("P1 IMPLIES P2", {"P1": "U", "P2": "T"}, "T"),
    ("P1 IFF P2", {"P1": "T", "P2": "U"}, "U"),
    ("P1 IFF P2", {"P1": "T", "P2": "F"}, "F"),
    ("P1 IFF P2", {"P1": "U", "P2": "U"}, "U"),
    ("P1 OR P2 AND P3", {"P1": "T", "P2": "F", "P3": "F"}, "T"),   # 优先级 AND > OR
    ("P1 AND NOT P2", {"P1": "T", "P2": "T"}, "F"),
]:
    got = lg.evaluate_formula(expr, atoms)
    if got != want:
        _ok = False
        print("   logic mismatch:", expr, atoms, got, "want", want)
check("logic: Kleene 3-valued key rows (AND/OR/NOT/IMPLIES/IFF/precedence)", _ok)

_tt = lg.truth_table("P1 AND NOT P2", ["P1", "P2"])
check("logic: truth_table rows/order/results",
      [r["result"] for r in _tt] == ["F", "T", "F", "F"] and
      [r["values"] for r in _tt] == [
          {"P1": "T", "P2": "T"}, {"P1": "T", "P2": "F"},
          {"P1": "F", "P2": "T"}, {"P1": "F", "P2": "F"}],
      _tt)

_bad_parse = 0
for bad in ("P1 AND", "(P1 OR P2", "P1 P2", "", "P1 AND P2 $"):
    try:
        lg.parse_formula(bad)
    except ValueError:
        _bad_parse += 1
check("logic: bad formulas raise ValueError", _bad_parse == 5, "raised=%d/5" % _bad_parse)
_badtt = 0
try:
    lg.truth_table("P1 OR P2", ["P1"])
except ValueError:
    _badtt += 1
try:
    lg.truth_table("P1", ["P%d" % i for i in range(11)])
except ValueError:
    _badtt += 1
check("logic: truth_table rejects uncovered atoms / >10 atoms", _badtt == 2)

# atom_value：只有已核验支持才 T；X/未核验/过期都 U；已核验反对 F
_all_a = asm.assess_many(list(PROPS.values()), as_of=AS_OF)
_am = {p["id"]: p for p in _all_a}
_bad_atom = []
for pid, p in _am.items():
    got = lg.atom_value(p["assessment"])
    truth = ORACLE[pid][0]
    want = "T" if ORACLE[pid][0] == "T" and ORACLE[pid][1] == "verified" else (
        "F" if ORACLE[pid][0] == "F" else "U")
    if got != want:
        _bad_atom.append("%s truth=%s es=%s atom=%s want=%s" %
                         (pid, truth, ORACLE[pid][1], got, want))
check("logic: atom_value over all 32 real assessments", not _bad_atom, "; ".join(_bad_atom[:3]))
check("logic: X/未核验支持/过期 -> U in atom_value",
      lg.atom_value(_am["SUPOPP-1"]["assessment"]) == "U" and
      lg.atom_value(_am["U-UNVER-SUPPORT"]["assessment"]) == "U" and
      lg.atom_value(_am["X-EXPIRED"]["assessment"]) == "U")

# ---- 4.4 estimate_tokens 约定 ---------------------------------------------
check("estimate_tokens: examples 0/1/2/2/3",
      [cc.estimate_tokens(x) for x in ("", "abcd", "abcde", "你好", "hi你好")] == [0, 1, 2, 2, 3])

# ---- 4.5 任务矩阵：逐任务审计 ---------------------------------------------
print("-" * 100)
print("任务矩阵（10 个任务 × 全部预算 × 打乱顺序 × 保真/标签/核心区隔离）")
print("-" * 100)
_task_summary = []
for _ti, _task in enumerate(TASKS):
    _tid = _task["id"]
    _ids = list(_task["prop_ids"])
    _props = build_task_props(_task)
    _members = [i for i in _ids if i not in DEDUP_EXPECTED]
    _exp_dedup = {k: v for k, v in DEDUP_EXPECTED.items() if k in _ids and v in _ids}
    _groups = conflict_groups_in(_ids)
    _before = copy.deepcopy(_props)

    # 相关性：除 T10 显式 relevance 外，独立复算须 >= 0.05（否则该条会被 low_relevance 丢）
    if not _task.get("explicit_relevance"):
        _low = [(p["id"], round(relevance_oracle(p, _task), 4)) for p in _props
                if relevance_oracle(p, _task) < cc.RELEVANCE_THRESHOLD]
        check("%s relevance of all task props >= 0.05 (independent n-gram)" % _tid,
              not _low, _low)

    _gen = cc.compile_context(_task, _props, budget_tokens=100000)
    _got = {pid: r for r in cc.REGIONS for pid in _gen["regions"][r]}
    _exp_map = {pid: oracle_region(pid, _ids) for pid in _members}
    _wrong = {pid: (got, _exp_map.get(pid)) for pid, got in _got.items() if _exp_map.get(pid) != got}
    _missing = [pid for pid in _members if pid not in _got]
    check("%s generous budget: 5-region assignment == independent oracle" % _tid,
          not _wrong and not _missing and _gen["manifest"]["deduped"] == _exp_dedup,
          "wrong=%s missing=%s deduped=%s" % (_wrong, _missing, _gen["manifest"]["deduped"]))

    _audit_gen = audit_result(_gen, 100000, _task, _ids, _members, _groups, _exp_dedup)
    check("%s generous budget: structural audit (headers/tags/manifest/conflict atomicity)" % _tid,
          not _audit_gen, _audit_gen[:3])
    _fid = fidelity_errors(_gen)
    check("%s generous budget: fidelity (text/date/source/conditions/scope/precision/label)" % _tid,
          not _fid, _fid[:4])

    # (a) 显式再点一次：自报 trusted / 未核验 / 无来源 / 过期 / 冲突 的正文不出现在 core
    _errs_a = []
    if _gen["text"]:
        _core_lines = "\n".join(entry_lines(parse_blocks(_gen["text"]), "core"))
        for pid in _members:
            if pid in ("U-SELF", "U-NOTRUST", "U-NOSRC", "U-UNVER-SUPPORT", "SUP-1",
                       "X-EXPIRED", "OPP-VERIFIED", "OPP-1", "NEG-U", "SUPOPP-1"):
                if pid in _got and _got[pid] == "core":
                    _errs_a.append("%s in core" % pid)
                if PROPS[pid]["raw"]["text"] in _core_lines:
                    _errs_a.append("%s raw text in core" % pid)
            if any(pid in g and len([m for m in g if m in _ids]) >= 2
                   and PROPS[pid]["raw"]["text"] in _core_lines for g in CONFLICT_GROUPS):
                _errs_a.append("%s (conflict group) raw text in core" % pid)
    check("%s core excludes unverified/self-trusted/conflict/expired props (regions+text)" % _tid,
          not _errs_a, _errs_a[:4])

    # ---- 预算全扫（T10 抽样，其余 0..full+5 全扫）-------------------------
    _full = _gen["used_tokens"]
    if _tid == "T10":
        _rr = random.Random(9000 + _ti)
        _base = cc.estimate_tokens(cc.REGION_HEADERS["core"] + "\n" + cc.UNKNOWN_NOTE)  # 仅用于边界采样
        _budgets = sorted(set([0, 1, 2, 5, 10, 50, 100, 200, 400, 800, 1200, 1600,
                               _full - 2, _full - 1, _full, _full + 1, _full + 5] +
                              [_rr.randint(0, _full + 5) for _ in range(36)]))
        _budgets = [b for b in _budgets if 0 <= b <= _full + 5]
        _sweep_mode = "sampled(%d)" % len(_budgets)
    else:
        _budgets = list(range(0, _full + 6))
        _sweep_mode = "exhaustive(0..%d)" % (_full + 5)
    _sweep_errs = []
    _nonempty = 0
    _all_empty = 0
    for _b in _budgets:
        _o = cc.compile_context(_task, _props, budget_tokens=_b)
        _e = audit_result(_o, _b, _task, _ids, _members, _groups, _exp_dedup)
        if _e:
            _sweep_errs.append("budget=%d: %s" % (_b, _e[0]))
        if _o["text"]:
            _nonempty += 1
        else:
            _all_empty += 1
        # core 文本隔离也逐预算复核（仅在非空时）
        if _o["text"]:
            _cl = "\n".join(entry_lines(parse_blocks(_o["text"]), "core"))
            for _pid in _members:
                if _pid in ("U-SELF", "U-NOTRUST", "U-NOSRC", "U-UNVER-SUPPORT", "SUP-1",
                            "X-EXPIRED", "OPP-VERIFIED", "OPP-1", "NEG-U", "SUPOPP-1") and \
                        PROPS[_pid]["raw"]["text"] in _cl:
                    _sweep_errs.append("budget=%d: %s raw text in core" % (_b, _pid))
    check("%s budget sweep %s: used<=budget, no truncation, conflict groups atomic, "
          "core isolated, all drops accounted" % (_tid, _sweep_mode),
          not _sweep_errs, "; ".join(_sweep_errs[:3]))
    _task_summary.append((_tid, _full, len(_budgets), _nonempty, _all_empty))

    # ---- 确定性：同输入两次 / 打乱顺序 / 逆序 / 不改入参 -----------------
    _g2 = cc.compile_context(_task, _props, budget_tokens=100000)
    _same = (_g2["text"] == _gen["text"] and _g2["regions"] == _gen["regions"] and
             _g2["manifest"] == _gen["manifest"])
    check("%s determinism: identical input twice -> identical text/regions/manifest" % _tid, _same)

    _shuf = list(_props)
    random.Random(SEED + 100 + _ti).shuffle(_shuf)
    _gs = cc.compile_context(_task, _shuf, budget_tokens=100000)
    _shuf_ok = (_gs["text"] == _gen["text"] and _gs["regions"] == _gen["regions"])
    if not _shuf_ok:
        _shuf_diff = [line for line in _gen["text"].splitlines()
                      if line not in _gs["text"].splitlines()][:2]
    else:
        _shuf_diff = []
    check("%s determinism: shuffled input -> identical text/regions" % _tid, _shuf_ok, _shuf_diff)

    _gs2 = cc.compile_context(_task, list(reversed(_props)), budget_tokens=100000)
    check("%s determinism: reversed input -> identical text/regions" % _tid,
          _gs2["text"] == _gen["text"] and _gs2["regions"] == _gen["regions"])

    # 紧预算下打乱顺序也一致（drop 决策依赖排序，不能依赖入参顺序）
    _tight = max(0, _full // 2)
    _ot = cc.compile_context(_task, _props, budget_tokens=_tight)
    _ots = cc.compile_context(_task, _shuf, budget_tokens=_tight)
    check("%s determinism: shuffled input at tight budget %d -> identical" % (_tid, _tight),
          _ot["text"] == _ots["text"] and _ot["regions"] == _ots["regions"], 
          "tight used=%d" % _ot["used_tokens"])

    check("%s compile does not mutate input propositions" % _tid, _props == _before)

    # 修订 §4：compiler 不信任调用方 assessment；把全部结论字段污染成错误值后输出必须不变
    _poison = copy.deepcopy(_props)
    for _pp in _poison:
        _pp["truth_status"] = "X" if ORACLE[_pp["id"]][0] != "X" else "T"
        _pa = dict(_pp.get("assessment") or {})
        _pa["truth_status"] = _pp["truth_status"]
        _pa["evidence_status"] = "conflicted"
        _pa["verification_status"] = "unverified"
        _pa["temporal_status"] = "expired"
        _pa["logical_relation"] = "contradicts"
        _pp["assessment"] = _pa
    _gp = cc.compile_context(_task, _poison, budget_tokens=100000)
    check("%s compile ignores/rewrites poisoned caller-supplied assessment" % _tid,
          _gp["text"] == _gen["text"] and _gp["regions"] == _gen["regions"] and
          _gp["manifest"] == _gen["manifest"],
          "regions=%s" % {k: v for k, v in _gp["regions"].items() if v})

# ---- 4.6 任务类型确实影响紧预算下的入选 --------------------------------
def _local_prop(pid, subject, predicate, value, evidence=(), raw_text=None, unit="件"):
    return {
        "id": pid,
        "raw": {"text": raw_text or "%s的%s为%s。" % (subject, predicate, value),
                "source_id": "L-" + pid, "locator": "loc:" + pid, "content_hash": None},
        "subject": subject, "predicate": predicate,
        "object": {"value": value, "unit": unit, "relation": "eq"},
        "scope": "试制", "time_scope": None, "conditions": [], "evidence": list(evidence),
        "kind": "fact",
    }


_tt_task = {"id": "TT", "question": "甲工坊的年度产量与库存余量", "task_type": "lookup",
            "focus": ["甲工坊", "年度产量", "库存余量"], "as_of": AS_OF}
_c1 = _local_prop("TT-C1", "甲工坊", "年度产量", 12,
                  evidence=[{"evidence_id": "E-TT-C1", "kind": "observation", "stance": "supports",
                             "verification": "verified", "trusted": True, "source_id": "TT源",
                             "locator": "tt:1"}])
_u1 = _local_prop("TT-U1", "甲工坊", "库存余量", 25, evidence=[])
_tt_props = asm.assess_many([_c1, _u1], as_of=AS_OF)
_found_budget = None
for _b in range(0, 400):
    _q = dict(_tt_task); _q["task_type"] = "lookup"
    _lo = cc.compile_context(_q, _tt_props, budget_tokens=_b)
    _q = dict(_tt_task); _q["task_type"] = "evidence_gap"
    _eg = cc.compile_context(_q, _tt_props, budget_tokens=_b)
    if (_lo["regions"]["core"] == ["TT-C1"] and not _lo["regions"]["unknown"] and
            _eg["regions"]["unknown"] == ["TT-U1"] and not _eg["regions"]["core"]):
        _found_budget = _b
        break
check("task_type affects selection under tight budget (lookup->core, evidence_gap->unknown)",
      _found_budget is not None, "witness budget=%s" % _found_budget)

# ---- 4.7 冲突组不因「某成员低相关」被拆散；非冲突低相关可丢 ------------
_ra = _local_prop("CR-A", "试印书坊", "日印页数", 30,
                  evidence=[{"evidence_id": "E-CR-A", "kind": "observation", "stance": "supports",
                             "verification": "verified", "trusted": True, "source_id": "试印志",
                             "locator": "cr:1"}], raw_text="试印书坊日印页数为30页。")
_rb = _local_prop("CR-B", "试印书坊", "日印页数", 45,
                  evidence=[{"evidence_id": "E-CR-B", "kind": "observation", "stance": "supports",
                             "verification": "verified", "trusted": True, "source_id": "另一志",
                             "locator": "cr:2"}], raw_text="另一份记录称试印书坊日印页数为45页。")
_rc = _local_prop("CR-C", "无关作坊", "无关指标", 7, evidence=[])
_cr_props = asm.assess_many([_ra, _rb, _rc], as_of=AS_OF)
for _p in _cr_props:
    if _p["id"] in ("CR-A", "CR-B"):
        _p["relevance"] = 0.6 if _p["id"] == "CR-A" else 0.01   # 一高一低：组仍须整组保留
    else:
        _p["relevance"] = 0.01
_cr_out = cc.compile_context({"id": "CR", "question": "试印书坊日印页数", "task_type": "conflict",
                              "as_of": AS_OF},
                             _cr_props, budget_tokens=800)
_cr_got = {pid: r for r in cc.REGIONS for pid in _cr_out["regions"][r]}
check("conflict group kept whole when one member is low-relevance (not split)",
      _cr_got.get("CR-A") == "conflict" and _cr_got.get("CR-B") == "conflict" and
      "30页" in _cr_out["text"] and "45页" in _cr_out["text"], _cr_got)
check("non-conflict low-relevance fact dropped with reason=low_relevance",
      "CR-C" not in _cr_got and
      {"id": "CR-C", "reason": "low_relevance"} in _cr_out["manifest"]["dropped"],
      _cr_out["manifest"]["dropped"])

# ---- 4.8 空输入 / 默认预算 ------------------------------------------------
_empty = cc.compile_context({"id": "EMPTY", "question": "没有材料的问题"}, [], budget_tokens=300)
check("empty input: 5 headers + unknown note, used<=budget, manifest empty",
      _empty["used_tokens"] <= 300 and _empty["counts"] == {r: 0 for r in cc.REGIONS} and
      all(cc.REGION_HEADERS[r] in _empty["text"] for r in cc.REGIONS) and
      cc.UNKNOWN_NOTE in _empty["text"] and
      not _empty["manifest"]["included"] and not _empty["manifest"]["dropped"])

_t02 = [t for t in TASKS if t["id"] == "T02"][0]
_t02_props = build_task_props(_t02)
_d1 = cc.compile_context(_t02, _t02_props)
_d2 = cc.compile_context({"id": "T02", "question": "x"}, _t02_props)
_d3 = cc.compile_context({"id": "T02", "question": "x", "token_budget": 333}, _t02_props)
check("budget default: task.token_budget used / fallback 1200",
      (_d1["budget_tokens"], _d2["budget_tokens"], _d3["budget_tokens"]) == (400, 1200, 333),
      (_d1["budget_tokens"], _d2["budget_tokens"], _d3["budget_tokens"]))

# ---- 4.9 无领域词表 / 无数据集实体硬编码（源码扫描）---------------------
# 黑名单 = experiments 生成器的领域/实体名（未读 test.json 答案）+ 本次红队夹具实体
_FORBIDDEN = [
    # experiments 生成器的领域/实体词（make_dataset.py 场景表；仅用于黑名单，不参与规则）
    "医疗", "气象", "交通", "教育", "体育", "航天", "能源", "农业", "出版", "通信", "环保", "法律",
    "青岚", "云岭", "滨江", "明德", "东海", "星河", "临江", "碧川",
    # 本次红队夹具实体（编译器/命题/评估层不应认识它们）
    "清河文庙", "松烟墨坊", "龙泉窑", "景德镇", "婺州窑", "广陵刻经", "宣纸原料",
    "苍梧墨庄", "栖霞古籍", "阳羡紫砂", "龙尾砚", "experiments", "test.json",
]
_src_bad = []
for _fn in ("proposition.py", "logic.py", "assessment.py", "context_compiler.py"):
    with open(os.path.join(ROOT, "tf_dca_core", _fn), "r", encoding="utf-8") as _f:
        _src = _f.read()
    for _tok in _FORBIDDEN:
        if _tok in _src:
            _src_bad.append("%s contains %r" % (_fn, _tok))
check("no domain wordlist / dataset entity / fixture entity in the 4 core modules",
      not _src_bad, _src_bad)
_src_all = ""
for _fn in ("proposition.py", "logic.py", "assessment.py", "context_compiler.py"):
    with open(os.path.join(ROOT, "tf_dca_core", _fn), "r", encoding="utf-8") as _f:
        _src_all += _f.read()
check("core modules contain no answer-like id constants from fixtures (5 spot ids)",
      not any(tok in _src_all for tok in ("DF-1", "SUPOPP-1", "APPROX-1", "DUP-2", "U-SELF")))

# ---- 4.10 修复复核（初轮 X1/X3/X4/X5 缺陷 + X2 口径裁决 -> 正式 PASS 断言）----
print("-" * 100)
print("修复复核（按修订后规格 §4/§5；初轮 X1/X3/X4/X5 与 X2 全部转为正式断言）")
print("-" * 100)


def _x1_run(oppose_verified):
    """X1 回归：同一命题副本 A(已核验支持、长文) + B(反对、短文) 合并后须按并集证据重算。"""
    pa = _local_prop("X1-A", "清河文庙藏经阁", "存世宋版卷数", v_df1, unit="卷",
                     evidence=[{"evidence_id": "E-X1A", "kind": "observation", "stance": "supports",
                                "verification": "verified", "trusted": True, "source_id": "清点组",
                                "locator": "x1a:1"}],
                     raw_text="清河文庙藏经阁登记在册的存世宋版共有%d卷，另注明该数字为登记口径下的合计。" % v_df1)
    pb = _local_prop("X1-B", "清河文庙藏经阁", "存世宋版卷数", v_df1, unit="卷",
                     evidence=[{"evidence_id": "E-X1B", "kind": "observation", "stance": "opposes",
                                "verification": "verified" if oppose_verified else "unverified",
                                "trusted": oppose_verified, "source_id": "清点复核组",
                                "locator": "x1b:2"}],
                     raw_text="复核意见：所称存世宋版卷数不实。")
    props = asm.assess_many([pa, pb], as_of=AS_OF)
    out = cc.compile_context({"id": "X1", "question": "清河文庙藏经阁存世宋版卷数",
                              "task_type": "lookup", "focus": ["清河文庙藏经阁", "存世宋版卷数"],
                              "as_of": AS_OF}, props, budget_tokens=1200)
    got = {pid: r for r in cc.REGIONS for pid in out["regions"][r]}
    lines = [l for l in out["text"].splitlines() if l.startswith("- [")]
    line = lines[0] if len(lines) == 1 else ""
    ok = (got == {"X1-A": "conflict"} and out["manifest"]["deduped"] == {"X1-B": "X1-A"} and
          out["regions"]["conflict"] == ["X1-A"] and "[T]" not in out["text"] and
          line.startswith("- [冲突] 清河文庙藏经阁登记在册的存世宋版共有%d卷" % v_df1) and
          "证据：conflicted/verified" in line and
          "清点组 x1a:1" in line and "清点复核组 x1b:2" in line and "另见来源" in line)
    return ok, "regions=%s deduped=%s line=%s" % (
        {k: v for k, v in out["regions"].items() if v}, out["manifest"]["deduped"], line[:100])


for _flag, _label in ((True, "verified oppose"), (False, "unverified oppose")):
    _ok, _detail = _x1_run(_flag)
    check("X1 fixed: dedup evidence union reassessed -> conflict/X (%s)" % _label, _ok, _detail)


def _x1_flip():
    """X1 变体：反对副本更长（keeper=B），展示正文/主来源仍须取有 verified 支持的 A。"""
    pa = _local_prop("X1-A2", "清河文庙藏经阁", "存世宋版卷数", v_df1, unit="卷",
                     evidence=[{"evidence_id": "E-X1A2", "kind": "observation", "stance": "supports",
                                "verification": "verified", "trusted": True, "source_id": "清点组",
                                "locator": "x1a2:1"}],
                     raw_text="存世宋版共%d卷。" % v_df1)
    pb = _local_prop("X1-B2", "清河文庙藏经阁", "存世宋版卷数", v_df1, unit="卷",
                     evidence=[{"evidence_id": "E-X1B2", "kind": "observation", "stance": "opposes",
                                "verification": "verified", "trusted": True, "source_id": "复核组",
                                "locator": "x1b2:2"}],
                     raw_text="复核意见：经逐册核对，所称存世宋版共%d卷并不属实，实际不足此数，特此更正。" % v_df1)
    out = cc.compile_context({"id": "X1c", "question": "清河文庙藏经阁存世宋版卷数",
                              "task_type": "lookup", "focus": ["清河文庙藏经阁", "存世宋版卷数"],
                              "as_of": AS_OF}, asm.assess_many([pa, pb], as_of=AS_OF),
                             budget_tokens=900)
    got = {pid: r for r in cc.REGIONS for pid in out["regions"][r]}
    lines = [l for l in out["text"].splitlines() if l.startswith("- [")]
    line = lines[0] if len(lines) == 1 else ""
    ok = (got == {"X1-B2": "conflict"} and out["manifest"]["deduped"] == {"X1-A2": "X1-B2"} and
          line.startswith("- [冲突] 存世宋版共%d卷。" % v_df1) and
          "来源：L-X1-A2 loc:X1-A2" in line and "证据：conflicted/verified" in line and
          "清点组 x1a2:1" in line and "复核组 x1b2:2" in line and "[T]" not in out["text"])
    return ok, "regions=%s deduped=%s line=%s" % (
        {k: v for k, v in out["regions"].items() if v}, out["manifest"]["deduped"], line[:100])


_ok, _detail = _x1_flip()
check("X1 fixed: opposing copy longer (keeper=opposing copy, display=verified-support original) "
      "-> conflict/X", _ok, _detail)


# X2（lead 裁决 + 修订 §5）：eq 是严格点值；只有 approx/显式容差交叠才不判矛盾。
def _numprop(pid, value, relation="eq", tol=None, unit="ratio"):
    p = _local_prop(pid, "试算作坊", "成品率", value, unit=unit)
    p["object"] = {"value": value, "unit": unit, "relation": relation}
    if tol is not None:
        p["object"]["tolerance"] = tol
    return p


_x2_eq = [
    (pr.compare_props(_numprop("X2-A", 0.20), _numprop("X2-B", 0.201)), "contradicts"),
    (pr.compare_props(_numprop("X2-C", 0.20), _numprop("X2-D", 0.30)), "contradicts"),
    (pr.compare_props(_numprop("X2-E", 20, relation="ge", unit="枚"),
                      _numprop("X2-F", 15, unit="枚")), "contradicts"),
]
check("X2a fixed (revised §5): eq strict point values -> contradictions "
      "(eq 20% vs 20.1%, eq 20% vs 30%, >=20% vs 15%)",
      all(got == want for got, want in _x2_eq), _x2_eq)
_x2_ap = [
    (pr.compare_props(_numprop("X2-G", 0.20, "approx", 0.005),
                      _numprop("X2-H", 0.201, "approx", 0.005)), "compatible"),
    (pr.compare_props(_numprop("X2-I", 0.20, "approx", 0.005),
                      _numprop("X2-J", 0.201)), "implied_by"),   # 点值落在区间内且严格更窄（§1）
    (pr.compare_props(_numprop("X2-K", 0.20, "approx", 0.0), _numprop("X2-L", 0.201)), "contradicts"),
]
check("X2b fixed (revised §5/§1): approx or explicit-tolerance overlap not contradicting; "
      "zero-tolerance approx is still a point",
      all(got == want for got, want in _x2_ap), _x2_ap)

# X3：es=supported、vs=verified 时不得标 [支持-已核验]
_q = _local_prop("X3", "试墨作坊", "年产墨锭", 8800, unit="锭",
                 evidence=[{"evidence_id": "E-X3A", "kind": "observation", "stance": "supports",
                            "verification": "verified", "trusted": True},
                           {"evidence_id": "E-X3B", "kind": "observation", "stance": "supports",
                            "verification": "unverified", "trusted": False, "source_id": "论坛帖",
                            "locator": "x3:1"}],
                 raw_text="试墨作坊年产墨锭为8800锭。")
_qa = asm.assess(_q, as_of=AS_OF)
_qo = cc.compile_context({"id": "X3", "question": "试墨作坊年产墨锭", "focus": ["试墨作坊", "年产墨锭"],
                          "as_of": AS_OF}, [_qa], budget_tokens=600)
_q_es = _qa["assessment"]["evidence_status"]
_q_vs = _qa["assessment"]["verification_status"]
_x3_lines = [l for l in _qo["text"].splitlines() if l.startswith("- [") and "试墨作坊" in l]
_x3_line = _x3_lines[0] if len(_x3_lines) == 1 else ""
_x3_ok = (_q_es == "supported" and _q_vs == "unverified" and
          _qo["regions"]["support"] == ["X3"] and not _qo["regions"]["core"] and
          _x3_line.startswith("- [支持-未核验] ") and
          "[支持-已核验]" not in _qo["text"] and "证据：supported/unverified" in _x3_line)
check("X3 fixed: es=supported/vs=unverified labeled [支持-未核验] and kept in support (not core)",
      _x3_ok, "es=%s vs=%s regions=%s line=%s" %
      (_q_es, _q_vs, {k: v for k, v in _qo["regions"].items() if v}, _x3_line[:100]))

# X4：编译器不采信调用方 assessment/truth_status，必须按 evidence 重算（两个方向）
_p4 = _local_prop("X4", "试纸作坊", "年度产量", 10)
_p4["assessment"] = {"logical_relation": "unknown", "evidence_status": "verified",
                     "verification_status": "verified", "temporal_status": "current",
                     "truth_status": "T", "why": ["caller-supplied"]}
_p4["truth_status"] = "T"
_o4 = cc.compile_context({"id": "X4", "question": "试纸作坊年度产量", "focus": ["试纸作坊", "年度产量"],
                          "as_of": AS_OF}, [_p4], budget_tokens=600)
_x4a_ok = (_o4["regions"]["unknown"] == ["X4"] and not _o4["regions"]["core"] and
           "[T]" not in _o4["text"] and "证据：unknown/unverified" in _o4["text"])
check("X4a fixed: caller-supplied T over empty evidence discarded -> unknown/U_NOREF",
      _x4a_ok, "regions=%s" % {k: v for k, v in _o4["regions"].items() if v})

_p4b = _local_prop("X4b", "试纸作坊", "日产量", 12,
                   evidence=[{"evidence_id": "E-X4B", "kind": "observation", "stance": "supports",
                              "verification": "verified", "trusted": True, "source_id": "厂志",
                              "locator": "x4b:1"}])
_p4b["assessment"] = {"logical_relation": "unknown", "evidence_status": "unknown",
                      "verification_status": "unverified", "temporal_status": "unknown",
                      "truth_status": "U_NOREF", "why": ["caller-stale"]}
_p4b["truth_status"] = "U_NOREF"
_o4b = cc.compile_context({"id": "X4b", "question": "试纸作坊日产量", "focus": ["试纸作坊", "日产量"],
                           "as_of": AS_OF}, [_p4b], budget_tokens=600)
_x4b_ok = (_o4b["regions"]["core"] == ["X4b"] and "[未知" not in _o4b["text"] and
           "证据：verified/verified" in _o4b["text"] and "厂志 x4b:1" in _o4b["text"])
check("X4b fixed: stale caller-supplied U over verified evidence recomputed to core T",
      _x4b_ok, "regions=%s" % {k: v for k, v in _o4b["regions"].items() if v})

# X5：合并条目的展示正文/主来源取「有 verified 支持的权威原文」，[T] 不挂到未核验转载上；
#     所有来源 id 都列出（修订 §4）。
_p5a = _local_prop("X5-A", "清河文庙藏经阁", "存世宋版卷数", v_df1, unit="卷",
                   evidence=[{"evidence_id": "E-X5A", "kind": "observation", "stance": "supports",
                              "verification": "verified", "trusted": True,
                              "source_id": "EV-权威清点册", "locator": "ev:x5a"}],
                   raw_text="清河文庙藏经阁存世宋版共%d卷。" % v_df1)
_p5a["raw"]["source_id"] = "SD-权威清点册"
_p5a["raw"]["locator"] = "权威:1"
_p5b = _local_prop("X5-B", "清河文庙藏经阁", "存世宋版卷数", v_df1, unit="卷",
                   evidence=[{"evidence_id": "E-X5B", "kind": "observation", "stance": "supports",
                              "verification": "unverified", "trusted": False,
                              "source_id": "EV-网络整理帖", "locator": "ev:x5b"}],
                   raw_text=("清河文庙藏经阁存世宋版共%d卷，此说转载自一份网络整理帖，"
                             "尚未核对原册。") % v_df1)
_p5b["raw"]["source_id"] = "SD-网络整理帖"
_p5b["raw"]["locator"] = "转述:9"
_p5_props = asm.assess_many([_p5a, _p5b], as_of=AS_OF)
_o5 = cc.compile_context({"id": "X5", "question": "清河文庙藏经阁存世宋版卷数",
                          "task_type": "lookup", "focus": ["清河文庙藏经阁", "存世宋版卷数"],
                          "as_of": AS_OF}, _p5_props, budget_tokens=900)
_l5 = [l for l in _o5["text"].splitlines() if l.startswith("- [T")]
_line5 = _l5[0] if len(_l5) == 1 else ""
_x5_ok = (_o5["regions"]["core"] == ["X5-A"] and
          _o5["manifest"]["deduped"] == {"X5-B": "X5-A"} and
          _line5.startswith("- [T-时间未明确] 清河文庙藏经阁存世宋版共%d卷。" % v_df1) and
          "来源：SD-权威清点册 权威:1；另见来源：" in _line5 and
          "EV-权威清点册 ev:x5a" in _line5 and "SD-网络整理帖 转述:9" in _line5 and
          "EV-网络整理帖 ev:x5b" in _line5 and "尚未核对原册" not in _line5)
check("X5 fixed: dedup [T] uses authoritative verified text/source; all source ids listed",
      _x5_ok, "regions=%s deduped=%s line=%s" %
      ({k: v for k, v in _o5["regions"].items() if v}, _o5["manifest"]["deduped"], _line5[:140]))

# ---- 4.10b X6（本轮新发现、已修复）：候选自带 assessment.as_of 不得改变评估时点 ----
# 修订 §4：「as_of 取 task.get('as_of') 或 task.get('now')，缺省当前时间」，且「不信任调用方
# 传入的 assessment」。候选若自带一个早于事实年份的 as_of（如 2019），旧实现会把 2020 年的
# 已过期事实判成 future 并送进 core [T]；修复后只认 task 级 as_of/now，缺省当前时间。
# 这里不传 task.as_of，专门验证「缺省 now + 候选伪造 as_of」的组合。
_p6 = _local_prop("X6", "清河文庙藏经阁", "存世宋版卷数", v_df1, unit="卷",
                  evidence=[{"evidence_id": "E-X6", "kind": "observation", "stance": "supports",
                             "verification": "verified", "trusted": True, "source_id": "SD-清点册",
                             "locator": "册:6"}],
                  raw_text="清河文庙藏经阁在2020年的清点结果为存世宋版%d卷。" % v_df1)
_p6["time_scope"] = "2020"
_p6_clean = copy.deepcopy(_p6)
_p6["assessment"] = {"as_of": "2019-01-01", "logical_relation": "unknown",
                     "evidence_status": "verified", "verification_status": "verified",
                     "temporal_status": "future", "truth_status": "T", "why": ["caller as_of"]}
_p6["truth_status"] = "T"
_o6_clean = cc.compile_context({"id": "X6c", "question": "清河文庙藏经阁存世宋版卷数",
                                "task_type": "lookup", "focus": ["清河文庙藏经阁", "存世宋版卷数"]},
                               [_p6_clean], budget_tokens=600)
_o6 = cc.compile_context({"id": "X6", "question": "清河文庙藏经阁存世宋版卷数",
                          "task_type": "lookup", "focus": ["清河文庙藏经阁", "存世宋版卷数"]},
                         [_p6], budget_tokens=600)
check("X6 control: 2020 verified fact without caller as_of -> expired S/support (not core)",
      _o6_clean["regions"]["support"] == ["X6"] and not _o6_clean["regions"]["core"] and
      "证据：verified/verified" in _o6_clean["text"] and "时效：expired" in _o6_clean["text"],
      {k: v for k, v in _o6_clean["regions"].items() if v})
_x6_lines = [l for l in _o6["text"].splitlines() if l.startswith("- ")]
_x6_line = _x6_lines[0] if len(_x6_lines) == 1 else ""
_x6_ok = (_o6["regions"]["support"] == ["X6"] and not _o6["regions"]["core"] and
          "[T]" not in _o6["text"] and _x6_line.startswith("- [S-过期] ") and
          "证据：verified/verified" in _x6_line and "时效：expired" in _x6_line)
check("X6 fixed: candidate-supplied future assessment.as_of ignored -> 2020 expired fact stays "
      "S/support, never core [T]",
      _x6_ok, "regions=%s line=%s" %
      ({k: v for k, v in _o6["regions"].items() if v}, _x6_line[:130]))

# ---- 4.11 汇总 ------------------------------------------------------------
print("=" * 100)
print("任务预算扫描摘要（task, full_tokens, budgets_tested, nonempty, empty）：")
for row in _task_summary:
    print("   %s full=%d budgets=%d nonempty=%d empty=%d" % row)
print("-" * 100)
print("PASSED (confirmed properties): %d" % len(PASS))
print("FAILED: %d" % len(FAIL))
print("XFAIL (known bug reproduced): %d" % len(XFAILS))
print("XPASS (known bug no longer reproduces; update review): %d" % len(XPASSES))
if FAIL:
    print("FAILED CHECKS:")
    for n in FAIL:
        print("   -", n)
if XFAILS:
    print("XFAIL CHECKS:")
    for n in XFAILS:
        print("   -", n)
if XPASSES:
    print("XPASS CHECKS:")
    for n in XPASSES:
        print("   -", n)
print("=" * 100)
sys.exit(1 if FAIL else 0)
