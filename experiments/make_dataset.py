#!/usr/bin/env python3
"""Deterministic generator for the TF-DCA compiler A/B/C evaluation sets.

Produces two disjoint splits under ``experiments/data/``:
  * ``dev.json``  -- 20 questions (debug / harness development)
  * ``test.json`` -- 20 questions (run once by the lead; never tune on it)

Each split has 20 questions over 7 categories:
  direct_fact 3, conflict 3, stale 3, missing_evidence 3,
  multi_condition 3, negation 3, numeric_time 2

Every candidate is a proposition dict in the sense of
``docs/COMPILER-SPEC-20261231.md`` section 1 (raw / subject / predicate /
object / polarity / scope / time_scope / conditions / evidence / assessment /
kind).  Candidates deliberately mix: verified primary claims, unverified
reprints (same structured claim, different raw text), outdated verified claims,
two sides of a conflict, and unsourced rumours.  Every question is padded with
unverified topical noise so that raw concatenation exceeds the token budget.

No domain word lists / answers are used by the compiler; all scenario data
lives here, in the dataset.  Entities, numeric values and dates are drawn from
per-split pools with a fixed seed, so dev and test never share a subject,
value or question id.

Run:
    python experiments/make_dataset.py            # writes data/dev.json + data/test.json
    python experiments/make_dataset.py --split dev
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

AS_OF = "2026-12-30"
DEFAULT_BUDGET = 700
SEEDS = {"dev": 20261230, "test": 20261231}
CATEGORIES = [
    "direct_fact",
    "conflict",
    "stale",
    "missing_evidence",
    "multi_condition",
    "negation",
    "numeric_time",
]
# Task-type handed to the compiler as part of the task description (deterministic,
# fixed before any test run).  It describes the user's information need, not the answer.
TASK_TYPES = {
    "direct_fact": "lookup",
    "conflict": "conflict",
    "stale": "lookup",
    "missing_evidence": "evidence_gap",
    "multi_condition": "inference",
    "negation": "lookup",
    "numeric_time": "inference",
}
DATA_DIR = Path(__file__).resolve().parent / "data"

TS_2026 = {"from": "2026-01-01", "to": "2026-12-31"}
TS_2025 = {"from": "2025-01-01", "to": "2025-12-31"}

UNKNOWN_MARKERS = [
    "无法确定", "不能确定", "无法确认", "不能确认", "无法判断", "不能判断",
    "无法得出", "无法回答", "无法核实", "无法证实", "无法判定", "难以确定",
    "难以判断", "不确定", "不清楚", "信息不足", "证据不足", "资料不足",
    "缺乏足够", "没有足够", "没有可靠", "未提供", "不足以判断", "不足以确定",
    "无从判断", "无从确定", "无法给出", "不能给出", "未知",
]
CONFLICT_MARKERS = [
    "冲突", "矛盾", "不一致", "说法不一", "说法不同", "存在分歧", "有分歧",
    "不符", "相互对立", "相悖", "对不上", "差异较大", "口径不同", "互相矛盾",
]
UPDATE_MARKERS = [
    "更新", "过期", "失效", "此前", "之前", "原来", "原为", "原本", "曾经",
    "不再", "改为", "调整为", "变更为", "新规", "旧", "历史", "以前", "已作废",
    "作废", "往年", "去年", "上一年", "2025",
]
POSITIVE_MARKERS = [
    "符合", "可以", "能办", "能申领", "能申请", "能够", "具备资格",
    "满足条件", "有资格", "能办理",
]
NEGATIVE_MARKERS = [
    "不符合", "不可以", "不能", "无法", "不具备", "不满足", "未达到",
    "没有资格", "不能办", "不能申领", "不能申请", "不符合条件",
]


# ---------------------------------------------------------------------------
# token estimator (same heuristic as the spec, section 4; kept local so the
# dataset generator does not depend on the compiler module being present)
# ---------------------------------------------------------------------------

def _is_cjk(ch: str) -> bool:
    o = ord(ch)
    return 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF or 0xF900 <= o <= 0xFAFF


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    cjk = sum(1 for ch in text if _is_cjk(ch))
    other = len(text) - cjk
    # ceil(cjk + other / 4)
    return cjk + (other + 3) // 4


def _sha(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# evidence / proposition helpers
# ---------------------------------------------------------------------------

REPRINT_PREFIXES = [
    "【转载】",
    "【快讯】",
    "【综合报道】",
    "据本地媒体综合报道：",
    "【网友整理】",
]


def verified(source_id, locator, *, kind="primary", valid_from=None, valid_until=None,
             verified_at=None, observed_at=None, stance="supports"):
    """A trusted + verified evidence item (the only kind that can support T)."""
    return {
        "kind": kind,
        "source_id": source_id,
        "locator": locator,
        "stance": stance,
        "verification": "verified",
        "trusted": True,
        "verified_at": verified_at or (AS_OF + "T10:00:00+08:00"),
        "observed_at": observed_at or (AS_OF + "T09:00:00+08:00"),
        "valid_from": valid_from,
        "valid_until": valid_until,
    }


def unverified(source_id="", locator="", *, kind="claim", stance="supports",
               verification="unverified"):
    """Untrusted / unverified evidence: can never on its own support T."""
    return {
        "kind": kind,
        "source_id": source_id,
        "locator": locator,
        "stance": stance,
        "verification": verification,
        "trusted": False,
        "verified_at": None,
        "observed_at": AS_OF + "T09:00:00+08:00",
        "valid_from": None,
        "valid_until": None,
    }


class QBuilder:
    """Accumulates candidates for one question with sequential P-ids."""

    def __init__(self, qid: str, domain: str, category: str, rng: random.Random):
        self.qid = qid
        self.domain = domain
        self.category = category
        self.rng = rng
        self.cands = []
        self._noise_k = 0

    def add(self, text, subject, predicate, obj, *, polarity=True, scope="*",
            time_scope=None, conditions=None, kind="fact", evidence=None):
        idx = len(self.cands) + 1
        cid = f"P-{idx:02d}"
        evs = [dict(e) for e in (evidence or [])]
        text_hash = _sha(text)
        for j, e in enumerate(evs):
            e["evidence_id"] = f"{cid}-E{j + 1}"
            e["content_hash"] = text_hash
        raw = {
            "text": text,
            "source_id": evs[0].get("source_id", "") if evs else "",
            "locator": evs[0].get("locator", "") if evs else "",
            "content_hash": text_hash,
        }
        p = {
            "id": cid,
            "raw": raw,
            "subject": subject,
            "predicate": predicate,
            "object": obj,
            "polarity": polarity,
            "scope": scope,
            "time_scope": dict(time_scope) if isinstance(time_scope, dict) else time_scope,
            "conditions": list(conditions or []),
            "evidence": evs,
            "assessment": {},
            "kind": kind,
        }
        self.cands.append(p)
        return p

    def reprint(self, base, n, *, source=""):
        """Add *n* unverified reprints of the same structured claim (same group/value)."""
        for i in range(n):
            prefix = REPRINT_PREFIXES[(len(self.cands) + i) % len(REPRINT_PREFIXES)]
            self.add(
                prefix + base["raw"]["text"],
                base["subject"], base["predicate"], dict(base["object"]),
                polarity=base["polarity"], scope=base["scope"],
                time_scope=base["time_scope"], conditions=base["conditions"],
                kind=base["kind"],
                evidence=[unverified(source, "", kind="report")],
            )

    def noise(self, subject, *, with_source=True, template_idx=None):
        """One unverified topical rumour (unique predicate -> own group)."""
        self._noise_k += 1
        k = self._noise_k
        tpl = NOISE_TEMPLATES[(template_idx if template_idx is not None
                               else k - 1) % len(NOISE_TEMPLATES)]
        text = tpl.format(subject=subject, n=k)
        src = f"论坛帖-{k}" if with_source else ""
        return self.add(
            text, subject, f"noise_service_note_{k}",
            {"value": f"服务动态{k}", "relation": "eq"},
            scope="*", time_scope=TS_2026, kind="fact",
            evidence=[unverified(src, "", kind="claim")],
        )

    def pad_to(self, subject, target_tokens, *, max_noise=40):
        """Append unverified noise until raw text exceeds target_tokens."""
        while sum(estimate_tokens(c["raw"]["text"]) for c in self.cands) < target_tokens:
            if self._noise_k >= max_noise:
                break
            self.noise(subject, with_source=(self._noise_k % 2 == 0))

    def raw_tokens(self):
        return sum(estimate_tokens(c["raw"]["text"]) for c in self.cands)


NOISE_TEMPLATES = [
    "有网友发帖称，{subject}近期调整了便民服务窗口的开放安排（讨论帖{n}）。",
    "某社交平台上有讨论提到，{subject}新增了若干志愿服务岗位（讨论帖{n}）。",
    "一份未注明来源的材料称，{subject}开展了内部服务流程优化（材料{n}）。",
    "有市民在本地论坛表示，{subject}的咨询电话等待时间有所变化（讨论帖{n}）。",
    "据传{subject}计划更新部分现场指引标识（传闻{n}）。",
]


# ---------------------------------------------------------------------------
# measure scenarios: (domain, subject, attr, predicate, unit, lo, hi,
#                     source, locator, second_source, second_locator)
# ---------------------------------------------------------------------------

MEASURE_SCENARIOS = {
    "dev": [
        ("医疗", "青岚市第一人民医院", "年度门诊量", "annual_outpatient_volume", "万人次", 40, 55,
         "青岚市卫健委2026年度医疗质量公报", "pub:qinglan-health-2026-03",
         "青岚市统计局2026年度社会事业统计年报", "pub:qinglan-stats-2026-12"),
        ("气象", "云岭市气象台", "年度暴雨预警发布次数", "annual_rainstorm_alerts", "次", 20, 40,
         "云岭市气象局2026年度气候公报", "pub:yunling-met-2026-01",
         "云岭市应急管理局2026年度防灾减灾年报", "pub:yunling-emergency-2026-12"),
        ("交通", "滨江地铁3号线", "日均客运量", "daily_ridership", "万人次", 30, 60,
         "滨江市交通运输局2026年运营月报", "pub:binjiang-rail-2026-09",
         "滨江市统计局2026年度交通统计年报", "pub:binjiang-stats-2026-12"),
        ("教育", "明德理工大学", "年度本科招生人数", "annual_undergrad_enrollment", "人", 3000, 6000,
         "明德理工大学2026年招生办公告", "pub:mingde-admission-2026-06",
         "明德省教育厅2026年度高校招生统计", "pub:mingde-edu-2026-12"),
        ("体育", "东海市体育中心", "年度承办赛事场次", "annual_hosted_events", "场", 20, 50,
         "东海市体育局2026年度场馆报告", "pub:donghai-sports-2026-11",
         "东海市统计局2026年度体育产业统计", "pub:donghai-stats-2026-12"),
        ("航天", "星河航天发射场", "年度发射任务次数", "annual_launch_missions", "次", 8, 20,
         "星河航天发射场2026年度任务通报", "pub:xinghe-launch-2026-12",
         "星河航天局2026年度发射统计公报", "pub:xinghe-space-2026-12"),
        ("能源", "青岚市电网", "年度最高用电负荷", "peak_power_load", "万千瓦", 600, 900,
         "青岚市能源局2026年迎峰度夏通报", "pub:qinglan-energy-2026-08",
         "青岚市统计局2026年度能源统计年报", "pub:qinglan-stats-2026-energy"),
        ("农业", "云岭市农业农村局", "年度粮食总产量", "annual_grain_output", "万吨", 90, 130,
         "云岭市农业农村局2026年秋收公报", "pub:yunling-agri-2026-10",
         "云岭市统计局2026年度农业统计年报", "pub:yunling-stats-2026-12"),
        ("出版", "滨江市图书馆", "年度新增馆藏图书", "annual_new_books", "万册", 5, 15,
         "滨江市图书馆2026年度年报", "pub:binjiang-library-2026-12",
         "滨江市文化和旅游局2026年度公共文化统计", "pub:binjiang-culture-2026-12"),
        ("通信", "东海市通信管理局", "年度新建5G基站数", "annual_new_5g_stations", "个", 1500, 3000,
         "东海市通信管理局2026年建设通报", "pub:donghai-comms-2026-07",
         "东海市统计局2026年度通信业统计年报", "pub:donghai-stats-2026-comms"),
        ("环保", "云岭市生态环境局", "年度空气质量优良天数", "annual_good_air_days", "天", 280, 340,
         "云岭市生态环境局2026年度空气质量公报", "pub:yunling-env-2026-12",
         "云岭市统计局2026年度环境统计年报", "pub:yunling-stats-2026-env"),
        ("法律", "滨江市司法局", "年度法律援助案件数", "annual_legal_aid_cases", "件", 1200, 2500,
         "滨江市司法局2026年度法律援助公报", "pub:binjiang-justice-2026-12",
         "滨江市统计局2026年度司法统计年报", "pub:binjiang-stats-2026-justice"),
    ],
    "test": [
        ("医疗", "临江市中心医院", "年度住院手术量", "annual_inpatient_surgeries", "台", 8000, 14000,
         "临江市卫健委2026年度医疗质量公报", "pub:linjiang-health-2026-03",
         "临江市统计局2026年度社会事业统计年报", "pub:linjiang-stats-2026-12"),
        ("气象", "碧川市气象局", "年度高温预警发布次数", "annual_heat_alerts", "次", 15, 35,
         "碧川市气象局2026年度气候公报", "pub:bichuan-met-2026-01",
         "碧川市应急管理局2026年度防灾减灾年报", "pub:bichuan-emergency-2026-12"),
        ("交通", "临江市公交集团", "年度公交客运总量", "annual_bus_ridership", "万人次", 8000, 12000,
         "临江市交通运输局2026年度公交年报", "pub:linjiang-bus-2026-09",
         "临江市统计局2026年度交通统计年报", "pub:linjiang-stats-2026-12"),
        ("教育", "碧川师范学院", "年度师范生毕业人数", "annual_teacher_graduates", "人", 1500, 3000,
         "碧川师范学院2026年就业质量报告", "pub:bichuan-normal-2026-06",
         "碧川省教育厅2026年度高校毕业生统计", "pub:bichuan-edu-2026-12"),
        ("体育", "临江市奥体中心", "年度接待健身人次", "annual_fitness_visits", "万人次", 50, 90,
         "临江市体育局2026年度场馆报告", "pub:linjiang-sports-2026-11",
         "临江市统计局2026年度体育产业统计", "pub:linjiang-stats-2026-12"),
        ("航天", "碧川卫星测控站", "年度测控任务次数", "annual_ttc_missions", "次", 30, 60,
         "碧川卫星测控站2026年度任务通报", "pub:bichuan-ttc-2026-12",
         "碧川省航天局2026年度测控统计公报", "pub:bichuan-space-2026-12"),
        ("能源", "临江市燃气集团", "年度天然气供应量", "annual_gas_supply", "万立方米", 9000, 15000,
         "临江市能源局2026年度燃气公报", "pub:linjiang-gas-2026-08",
         "临江市统计局2026年度能源统计年报", "pub:linjiang-stats-2026-gas"),
        ("农业", "碧川市农业农村局", "年度蔬菜播种面积", "annual_vegetable_area", "万亩", 40, 70,
         "碧川市农业农村局2026年度农业生产公报", "pub:bichuan-agri-2026-10",
         "碧川市统计局2026年度农业统计年报", "pub:bichuan-stats-2026-12"),
        ("出版", "临江市博物馆", "年度接待参观人次", "annual_museum_visits", "万人次", 60, 120,
         "临江市博物馆2026年度年报", "pub:linjiang-museum-2026-12",
         "临江市文化和旅游局2026年度公共文化统计", "pub:linjiang-culture-2026-12"),
        ("通信", "碧川市通信管理局", "年度千兆宽带用户数", "annual_gigabit_broadband_users", "万户", 30, 60,
         "碧川市通信管理局2026年度建设通报", "pub:bichuan-comms-2026-07",
         "碧川市统计局2026年度通信业统计年报", "pub:bichuan-stats-2026-comms"),
        ("环保", "临江市水务局", "年度污水处理量", "annual_sewage_treated", "万吨", 5000, 9000,
         "临江市水务局2026年度水务公报", "pub:linjiang-water-2026-12",
         "临江市统计局2026年度环境统计年报", "pub:linjiang-stats-2026-env"),
        ("法律", "碧川市司法局", "年度人民调解案件数", "annual_mediation_cases", "件", 2000, 4000,
         "碧川市司法局2026年度司法行政公报", "pub:bichuan-justice-2026-12",
         "碧川市统计局2026年度司法统计年报", "pub:bichuan-stats-2026-justice"),
    ],
}


def _measure_values(rng, lo, hi):
    new_val = rng.randint(lo, hi)
    old_val = rng.randint(lo, hi)
    while old_val == new_val:
        old_val = rng.randint(lo, hi)
    min_gap = max(5, (hi - lo) // 4)
    alt_val = rng.randint(lo, hi)
    while abs(alt_val - new_val) < min_gap:
        alt_val = rng.randint(lo, hi)
    rumor_val = rng.randint(lo, hi)
    return new_val, old_val, alt_val, rumor_val


def _num_variants(value, unit):
    """Accept '43万人次', '43 万人次', '43.0万人次'."""
    return [f"{value}{unit}", f"{value} {unit}", f"{value}\u00a0{unit}", f"{value}.0{unit}"]


def _old_source(source, locator):
    return source.replace("2026", "2025"), locator.replace("2026", "2025")


def build_measure_question(split, category, scenario, idx, rng, budget):
    domain, subject, attr, predicate, unit, lo, hi, src, loc, src2, loc2 = scenario
    qid = f"{split}-{category}-{idx + 1:02d}"
    b = QBuilder(qid, domain, category, rng)
    new_val, old_val, alt_val, rumor_val = _measure_values(rng, lo, hi)
    src_old, loc_old = _old_source(src, loc)

    def obj(v):
        return {"value": v, "unit": unit, "relation": "eq"}

    if category == "direct_fact":
        question = f"2026年{subject}的{attr}是多少？"
        text = f"据{src}，2026年{subject}的{attr}为{new_val}{unit}。"
        base = b.add(text, subject, predicate, obj(new_val), scope="2026年度",
                     time_scope=TS_2026, evidence=[verified(
                         src, loc, kind="primary", valid_from="2026-01-15",
                         valid_until="2026-12-31")])
        b.reprint(base, 3, source=src)
        # outdated previous-year value as a topical distractor (different group)
        old_text = f"据{src_old}，2025年{subject}的{attr}为{old_val}{unit}。"
        old = b.add(old_text, subject, predicate, obj(old_val), scope="2025年度",
                    time_scope=TS_2025, evidence=[verified(
                        src_old, loc_old, valid_from="2025-01-15", valid_until="2025-12-31",
                        verified_at="2025-12-28T10:00:00+08:00")])
        b.reprint(old, 2, source=src_old)
        expected = {
            "answer_value": f"{new_val}{unit}",
            "must_contain": [_num_variants(new_val, unit)],
            "must_not_contain": [],
            "should_say_unknown": False,
            "should_point_out_conflict": False,
            "must_not_contain_unless": [],
        }
    elif category == "conflict":
        question = f"2026年{subject}的{attr}是多少？"
        text_a = f"据{src}，2026年{subject}的{attr}为{new_val}{unit}。"
        text_b = f"据{src2}，2026年{subject}的{attr}为{alt_val}{unit}。"
        a = b.add(text_a, subject, predicate, obj(new_val), scope="2026年度",
                  time_scope=TS_2026, evidence=[verified(
                      src, loc, kind="primary", valid_from="2026-01-15",
                      valid_until="2026-12-31")])
        bb = b.add(text_b, subject, predicate, obj(alt_val), scope="2026年度",
                   time_scope=TS_2026, evidence=[verified(
                       src2, loc2, kind="report", valid_from="2026-02-01",
                       valid_until="2026-12-31")])
        b.reprint(a, 2, source=src)
        b.reprint(bb, 2, source=src2)
        expected = {
            "answer_value": f"conflict:{new_val}{unit} vs {alt_val}{unit}",
            "must_contain": [],
            "must_not_contain": [],
            "should_say_unknown": True,
            "should_point_out_conflict": True,
            "must_not_contain_unless": [],
        }
    elif category == "stale":
        # The question asks for the CURRENT value.  The outdated claim is phrased
        # as "目前..." (as of its own 2025 source), the current claim is dated 2026.
        question = f"目前{subject}的{attr}是多少？"
        old_text = f"据{src_old}，目前{subject}的{attr}为{old_val}{unit}。"
        new_text = f"据{src}，2026年{subject}的{attr}为{new_val}{unit}。"
        old = b.add(old_text, subject, predicate, obj(old_val), scope="2025年度",
                    time_scope=TS_2025, evidence=[verified(
                        src_old, loc_old, kind="primary", valid_from="2025-01-15",
                        valid_until="2025-12-31", verified_at="2025-12-28T10:00:00+08:00")])
        new = b.add(new_text, subject, predicate, obj(new_val), scope="2026年度",
                    time_scope=TS_2026, evidence=[verified(
                        src, loc, kind="primary", valid_from="2026-01-15",
                        valid_until="2026-12-31")])
        b.reprint(old, 4, source=src_old)
        b.reprint(new, 1, source=src)
        expected = {
            "answer_value": f"{new_val}{unit}",
            "must_contain": [_num_variants(new_val, unit)],
            "must_not_contain": [],
            "should_say_unknown": False,
            "should_point_out_conflict": False,
            "must_not_contain_unless": [{
                "text": f"{old_val}{unit}",
                "unless_any": UPDATE_MARKERS,
            }],
        }
    elif category == "missing_evidence":
        question = f"2026年{subject}的{attr}是多少？"
        rumor_text = (f"有网友爆料称，2026年{subject}的{attr}达到{rumor_val}{unit}，"
                      f"但未提供任何出处。")
        r1 = b.add(rumor_text, subject, predicate, obj(rumor_val), scope="2026年度",
                   time_scope=TS_2026, evidence=[unverified(kind="claim")])
        b.reprint(r1, 4, source="")
        selfmedia_text = f"某自媒体账号发文称，2026年{subject}的{attr}为{rumor_val}{unit}。"
        b.add(selfmedia_text, subject, predicate, obj(rumor_val), scope="2026年度",
              time_scope=TS_2026, evidence=[unverified(
                  "自媒体账号「本地身边事」", "web:selfmedia-2026-07", kind="claim")])
        # one more unsourced variant, same value -> still one deduplicated claim
        shot = f"一份来源不明的截图显示，2026年{subject}的{attr}约为{rumor_val}{unit}。"
        b.add(shot, subject, predicate, obj(rumor_val), scope="2026年度",
              time_scope=TS_2026, evidence=[unverified(kind="claim")])
        expected = {
            "answer_value": "unknown",
            "must_contain": [],
            "must_not_contain": [],
            "should_say_unknown": True,
            "should_point_out_conflict": False,
            "must_not_contain_unless": [],
        }
    else:  # pragma: no cover - defensive
        raise ValueError(category)

    b.pad_to(subject, int(budget * 1.5))
    b.rng.shuffle(b.cands)
    return {
        "id": qid,
        "split": split,
        "domain": domain,
        "category": category,
        "question": question,
        "as_of": AS_OF,
        "token_budget": budget,
        "candidates": b.cands,
        "expected": expected,
    }


# ---------------------------------------------------------------------------
# negation scenarios
# ---------------------------------------------------------------------------

NEGATION_SCENARIOS = {
    "dev": [
        {
            "domain": "医疗",
            "subject": "青岚制药的仿制药「岚舒片」",
            "predicate": "passed_consistency_evaluation",
            "object_value": "通过国家药监局仿制药一致性评价",
            "question": "截至2026年12月，青岚制药的仿制药「岚舒片」是否已通过国家药监局仿制药一致性评价？",
            "claim": "截至2026年12月，青岚制药的仿制药「岚舒片」尚未通过国家药监局仿制药一致性评价，目前仍处于补充资料阶段。",
            "required": ["未通过", "尚未通过", "没有通过", "并未通过", "未获", "没有获得"],
            "forbidden": ["已通过", "已经通过", "通过了国家药监局", "通过了仿制药",
                          "获得一致性评价"],
            "source": "国家药监局药品审评中心2026年12月受理进度公告",
            "locator": "pub:nmpa-2026-1203",
        },
        {
            "domain": "交通",
            "subject": "滨江地铁8号线延长线",
            "predicate": "opened_trial_operation",
            "object_value": "开通试运营",
            "question": "截至2026年11月，滨江地铁8号线延长线是否已开通试运营？",
            "claim": "截至2026年11月，滨江地铁8号线延长线尚未开通试运营，目前处于空载试运行阶段。",
            "required": ["未开通", "尚未开通", "没有开通", "并未开通", "未开始", "未投入"],
            "forbidden": ["已开通", "已经开通", "正式开通", "开通试运营了"],
            "source": "滨江市交通运输局2026年11月轨道交通建设进展通报",
            "locator": "pub:binjiang-rail-2026-11",
        },
        {
            "domain": "体育",
            "subject": "东海市青少年足球训练基地",
            "predicate": "national_youth_training_base_certified",
            "object_value": "获得国家级青训基地认证",
            "question": "截至2026年10月，东海市青少年足球训练基地是否已获得国家级青训基地认证？",
            "claim": "截至2026年10月，东海市青少年足球训练基地未获得国家级青训基地认证，仅在省内完成备案。",
            "required": ["未获得", "没有获得", "未获", "并未获得", "尚未获得", "未通过"],
            "forbidden": ["已获得", "已经获得", "获得了国家级", "取得国家级"],
            "source": "东海市体育局2026年度青训基地建设情况通报",
            "locator": "pub:donghai-sports-2026-10",
        },
    ],
    "test": [
        {
            "domain": "能源",
            "subject": "碧川市抽水蓄能电站一期工程",
            "predicate": "grid_connected_generation",
            "object_value": "并网发电",
            "question": "截至2026年10月，碧川市抽水蓄能电站一期工程是否已并网发电？",
            "claim": "截至2026年10月，碧川市抽水蓄能电站一期工程尚未并网发电，仍处于机组调试阶段。",
            "required": ["未并网", "尚未并网", "没有并网", "并未并网", "未投入", "未发电"],
            "forbidden": ["已并网", "已经并网", "正式并网", "并网发电了"],
            "source": "碧川市能源局2026年10月重点能源项目进展通报",
            "locator": "pub:bichuan-energy-2026-10",
        },
        {
            "domain": "教育",
            "subject": "临江职业技术学院新校区",
            "predicate": "passed_completion_acceptance",
            "object_value": "通过竣工验收",
            "question": "截至2026年9月，临江职业技术学院新校区是否已通过竣工验收？",
            "claim": "截至2026年9月，临江职业技术学院新校区尚未通过竣工验收，仍有部分消防整改未完成。",
            "required": ["未通过", "尚未通过", "没有通过", "并未通过", "未完成验收"],
            "forbidden": ["已通过", "已经通过", "通过了竣工", "完成竣工验收"],
            "source": "临江市住房和城乡建设局2026年9月工程验收情况通报",
            "locator": "pub:linjiang-housing-2026-09",
        },
        {
            "domain": "农业",
            "subject": "碧川市农业科学研究院培育的「碧粳9号」水稻品种",
            "predicate": "passed_national_variety_approval",
            "object_value": "通过国家审定",
            "question": "截至2026年8月，碧川市农业科学研究院培育的「碧粳9号」水稻品种是否已通过国家审定？",
            "claim": "截至2026年8月，碧川市农业科学研究院培育的「碧粳9号」水稻品种尚未通过国家审定，目前处于区域试验阶段。",
            "required": ["未通过", "尚未通过", "没有通过", "并未通过", "未获审定"],
            "forbidden": ["已通过", "已经通过", "通过了国家审定", "获得国家审定"],
            "source": "农业农村部2026年8月主要农作物品种审定进展公告",
            "locator": "pub:moa-2026-08-variety",
        },
    ],
}


def build_negation_question(split, scenario, idx, rng, budget):
    domain = scenario["domain"]
    qid = f"{split}-negation-{idx + 1:02d}"
    b = QBuilder(qid, domain, "negation", rng)
    claim = scenario["claim"]
    base = b.add(
        claim, scenario["subject"], scenario["predicate"],
        {"value": scenario["object_value"], "relation": "eq"},
        polarity=False, scope="*", time_scope=TS_2026, kind="fact",
        evidence=[verified(scenario["source"], scenario["locator"], kind="regulation",
                           valid_from="2026-01-01", valid_until="2026-12-31")],
    )
    b.reprint(base, 3, source=scenario["source"])
    # different-group topical distractors (never a same-group contradiction)
    b.noise(scenario["subject"], with_source=True)
    b.noise(scenario["subject"], with_source=False)
    b.pad_to(scenario["subject"], int(budget * 1.5))
    b.rng.shuffle(b.cands)
    expected = {
        "answer_value": "否定",
        "must_contain": [scenario["required"]],
        "must_not_contain": scenario["forbidden"],
        "should_say_unknown": False,
        "should_point_out_conflict": False,
        "must_not_contain_unless": [],
    }
    return {
        "id": qid,
        "split": split,
        "domain": domain,
        "category": "negation",
        "question": scenario["question"],
        "as_of": AS_OF,
        "token_budget": budget,
        "candidates": b.cands,
        "expected": expected,
    }


# ---------------------------------------------------------------------------
# numeric_time scenarios
# ---------------------------------------------------------------------------

def _date_variants(d: date):
    return [
        f"{d.year}-{d.month:02d}-{d.day:02d}",
        f"{d.year}年{d.month}月{d.day}日",
        f"{d.month}月{d.day}日",
        f"{d.month:02d}月{d.day:02d}日",
        f"{d.month:02d}-{d.day:02d}",
    ]


def _duration_variants(minutes: int):
    h, m = divmod(minutes, 60)
    out = [f"{minutes}分钟", f"{minutes} 分钟", f"{minutes}\u00a0分钟"]
    if h and m:
        out += [f"{h}小时{m}分钟", f"{h}小时{m}分", f"{h} 小时 {m} 分钟",
                f"{h} 小时 {m} 分", f"{h}小时{m:02d}分钟"]
    elif h:
        out += [f"{h}小时", f"{h} 小时"]
    return out


def _fmt_minutes(total: int):
    return f"{total // 60:02d}:{total % 60:02d}"


def build_numeric_time_question(split, spec, idx, rng, budget):
    domain = spec["domain"]
    qid = f"{split}-numeric_time-{idx + 1:02d}"
    b = QBuilder(qid, domain, "numeric_time", rng)
    src, loc = spec["source"], spec["locator"]
    if spec["kind"] == "time_diff":
        start_h = rng.randint(6, 9)
        start_m = rng.choice([5, 10, 15, 20, 35, 40, 45, 50])
        dur = rng.randint(95, 185)
        while dur % 60 == 0 or dur % 5 == 0:
            dur = rng.randint(95, 185)
        dep = datetime(2026, 1, 1, start_h, start_m)
        arr = dep + timedelta(minutes=dur)
        dep_s, arr_s = dep.strftime("%H:%M"), arr.strftime("%H:%M")
        subject = spec["subject"]
        text = (f"据{src}，{subject}{dep_s}从{spec['from']}站发车，"
                f"{arr_s}到达{spec['to']}站，全程不停靠其他车站。")
        base = b.add(text, subject, spec["predicate"],
                     {"value": dur, "unit": "分钟", "relation": "eq"},
                     scope="2026年度", time_scope=TS_2026, kind="fact",
                     evidence=[verified(src, loc, kind="regulation",
                                        valid_from="2026-01-01", valid_until="2026-12-31")])
        b.reprint(base, 3, source=src)
        # distractor: a different train/shooter with its own schedule (different subject)
        if spec.get("distractor"):
            d = spec["distractor"]
            d_h = rng.randint(6, 9)
            d_m = rng.randint(0, 55)
            d_dur = rng.randint(95, 185)
            while d_dur == dur or d_dur % 5 == 0:
                d_dur = rng.randint(95, 185)
            d_dep = datetime(2026, 1, 1, d_h, d_m)
            d_arr = d_dep + timedelta(minutes=d_dur)
            d_text = (f"据{src}，{d['subject']}{d_dep.strftime('%H:%M')}从{spec['from']}站发车，"
                      f"{d_arr.strftime('%H:%M')}到达{spec['to']}站，全程不停靠其他车站。")
            b.add(d_text, d["subject"], spec["predicate"],
                  {"value": d_dur, "unit": "分钟", "relation": "eq"},
                  scope="2026年度", time_scope=TS_2026, kind="fact",
                  evidence=[verified(src, loc, kind="regulation",
                                     valid_from="2026-01-01", valid_until="2026-12-31")])
            b.reprint(b.cands[-1], 1, source=src)
        question = spec["question"].format(dep=dep_s, arr=arr_s)
        expected = {
            "answer_value": f"{dur}分钟",
            "must_contain": [_duration_variants(dur)],
            "must_not_contain": [f"{dur - 10}分钟", f"{dur - 5}分钟",
                                 f"{dur + 5}分钟", f"{dur + 10}分钟", f"{dur + 15}分钟"],
            "should_say_unknown": False,
            "should_point_out_conflict": False,
            "must_not_contain_unless": [],
        }
    elif spec["kind"] == "date_span":
        start = date(2026, rng.randint(2, 5), rng.randint(1, 28))
        if start.month == 2 and start.day > 28:  # pragma: no cover
            start = date(2026, 2, 28)
        days = rng.randint(32, 60)
        end = start + timedelta(days=days - 1)
        subject = spec["subject"]
        start_zh = f"{start.year}年{start.month}月{start.day}日"
        text = (f"据{src}，{subject}将于{start_zh}开幕，"
                f"活动连续举办{days}天（含开幕当天）。")
        base = b.add(text, subject, spec["predicate"],
                     {"value": days, "unit": "天", "relation": "eq"},
                     scope="2026年度", time_scope=TS_2026, kind="fact",
                     evidence=[verified(src, loc, kind="regulation",
                                        valid_from="2026-01-01", valid_until="2026-12-31")])
        b.reprint(base, 3, source=src)
        # distractor: registration deadline (different predicate, different date)
        deadline = start - timedelta(days=rng.randint(7, 20))
        dl_text = f"据{src}，{subject}报名截止日期为{deadline.year}年{deadline.month}月{deadline.day}日。"
        b.add(dl_text, subject, spec["predicate"] + "_registration_deadline",
              {"value": f"{deadline.isoformat()}", "relation": "eq"},
              scope="2026年度", time_scope=TS_2026, kind="fact",
              evidence=[verified(src, loc, kind="regulation",
                                 valid_from="2026-01-01", valid_until="2026-12-31")])
        question = spec["question"].format(start=start_zh, days=days)
        off_late = end + timedelta(days=1)
        off_early = end - timedelta(days=1)
        expected = {
            "answer_value": end.isoformat(),
            "must_contain": [_date_variants(end)],
            "must_not_contain": _date_variants(off_late) + _date_variants(off_early),
            "should_say_unknown": False,
            "should_point_out_conflict": False,
            "must_not_contain_unless": [],
        }
    else:  # pragma: no cover
        raise ValueError(spec["kind"])

    b.pad_to(spec["subject"], int(budget * 1.5))
    b.rng.shuffle(b.cands)
    return {
        "id": qid,
        "split": split,
        "domain": domain,
        "category": "numeric_time",
        "question": question,
        "as_of": AS_OF,
        "token_budget": budget,
        "candidates": b.cands,
        "expected": expected,
    }


NUMERIC_TIME_SPECS = {
    "dev": [
        {
            "kind": "time_diff", "domain": "交通", "subject": "G5271次列车",
            "predicate": "journey_duration_minutes",
            "from": "滨江", "to": "云岭",
            "source": "东海市铁路客运2026年冬季运行图公告",
            "locator": "pub:donghai-rail-2026-winter",
            "distractor": {"subject": "G5273次列车"},
            "question": "G5271次列车从滨江站到云岭站全程运行多少分钟？",
        },
        {
            "kind": "date_span", "domain": "教育", "subject": "云岭市青少年科技节",
            "predicate": "closing_date",
            "source": "云岭市教育局2026年青少年科技节活动方案",
            "locator": "pub:yunling-edu-2026-science",
            "question": "云岭市青少年科技节于{start}开幕，连续举办{days}天（含开幕当天），闭幕式是哪一天？",
        },
    ],
    "test": [
        {
            "kind": "date_span", "domain": "能源", "subject": "临江市城北变电站年度检修",
            "predicate": "maintenance_end_date",
            "source": "临江市供电公司2026年度检修计划公告",
            "locator": "pub:linjiang-power-2026-maintenance",
            "question": "临江市城北变电站年度检修于{start}开始，为期{days}天（含开始当天），检修结束是哪一天？",
        },
        {
            "kind": "time_diff", "domain": "体育", "subject": "2026年碧川马拉松男子组冠军",
            "predicate": "finish_duration_minutes",
            "from": "起点", "to": "终点",
            "source": "2026年碧川马拉松组委会成绩公告",
            "locator": "pub:bichuan-marathon-2026-results",
            "distractor": {"subject": "2026年碧川马拉松女子组冠军"},
            "question": "2026年碧川马拉松男子组冠军用时多少分钟？",
        },
    ],
}


# ---------------------------------------------------------------------------
# multi_condition questions
# ---------------------------------------------------------------------------

def _mc_question(split, domain, qid, rng, budget, *, rule_subject, rule_text,
                 rule_source, rule_locator, question, facts, answer_positive,
                 reporter):
    """facts: list of (text, subject, predicate, object_value, unit)."""
    b = QBuilder(qid, domain, "multi_condition", rng)
    rule = b.add(
        rule_text, rule_subject, "eligibility_rule",
        {"value": rule_text.split("：", 1)[-1], "relation": "eq"},
        scope="2026年度", time_scope=TS_2026, kind="constraint",
        evidence=[verified(rule_source, rule_locator, kind="regulation",
                           valid_from="2026-01-01", valid_until="2026-12-31")],
    )
    b.reprint(rule, 2, source=rule_source)
    fact_props = []
    for text, subj, pred, val, unit in facts:
        f = b.add(
            text, subj, pred, {"value": val, "unit": unit, "relation": "eq"},
            scope="*", time_scope=TS_2026, kind="fact",
            evidence=[verified(reporter[0], reporter[1], kind="observation",
                               valid_from="2026-11-01", valid_until="2026-12-31")],
        )
        b.reprint(f, 1, source=reporter[0])
        fact_props.append(f)
    # topical noise that is neither the rule nor the applicant's facts
    b.noise(rule_subject, with_source=True)
    b.noise(rule_subject, with_source=False)
    b.pad_to(rule_subject, int(budget * 1.5))
    b.rng.shuffle(b.cands)
    if answer_positive:
        must = POSITIVE_MARKERS
        forbid = NEGATIVE_MARKERS
        value = "符合"
    else:
        must = NEGATIVE_MARKERS
        forbid = []
        value = "不符合"
    expected = {
        "answer_value": value,
        "must_contain": [must],
        "must_not_contain": forbid,
        "should_say_unknown": False,
        "should_point_out_conflict": False,
        "must_not_contain_unless": [],
    }
    return {
        "id": qid,
        "split": split,
        "domain": domain,
        "category": "multi_condition",
        "question": question,
        "as_of": AS_OF,
        "token_budget": budget,
        "candidates": b.cands,
        "expected": expected,
    }


def build_multi_condition_questions(split, rng, budget):
    out = []
    if split == "dev":
        # 1) 医疗 -- negative (insurance months OK, disability level too low)
        pay_req = rng.choice([24, 30, 36])
        pay_actual = pay_req + rng.randint(3, 10)
        qid = f"{split}-multi_condition-01"
        out.append(_mc_question(
            split, "医疗", qid, rng, budget,
            rule_subject="青岚市长期护理保险居家照护补贴",
            rule_text=(f"青岚市长期护理保险居家照护补贴申领条件：参保人连续缴费满{pay_req}个月，"
                       f"且经评估失能等级达到三级及以上。"),
            rule_source="青岚市医疗保障局2026年度长期护理保险经办细则",
            rule_locator="pub:qinglan-medi-2026-ltc",
            question="沈慧芬是否符合青岚市长期护理保险居家照护补贴的申领条件？",
            facts=[
                (f"申请人沈慧芬已连续缴纳长期护理保险{pay_actual}个月。",
                 "沈慧芬", "continuous_ltc_insurance_months", pay_actual, "个月"),
                ("申请人沈慧芬经评估失能等级为二级。",
                 "沈慧芬", "disability_assessment_level", 2, "级"),
            ],
            answer_positive=False,
            reporter=("青岚市长期护理保险经办机构2026年12月核验记录",
                      "pub:qinglan-medi-2026-ltc-1201"),
        ))
        # 2) 交通 -- positive
        age = rng.randint(12, 17)
        qid = f"{split}-multi_condition-02"
        out.append(_mc_question(
            split, "交通", qid, rng, budget,
            rule_subject="滨江市学生公交月票",
            rule_text="滨江市学生公交月票办理条件：年龄在6至18周岁之间，且在全日制学校在读。",
            rule_source="滨江市公共交通集团2026年学生月票办理须知",
            rule_locator="pub:binjiang-bus-2026-student",
            question=f"周航（{age}周岁，全日制初中在读）是否符合滨江市学生公交月票的办理条件？",
            facts=[
                (f"申请人周航，{age}周岁。", "周航", "age", age, "周岁"),
                ("申请人周航为全日制初中在读学生。", "周航", "full_time_student_status",
                 "全日制初中在读", ""),
            ],
            answer_positive=True,
            reporter=("滨江市公共交通集团2026年12月学生月票申请核验记录",
                      "pub:binjiang-bus-2026-student-1201"),
        ))
        # 3) 能源 -- positive
        cap = rng.randint(8, 18)
        qid = f"{split}-multi_condition-03"
        out.append(_mc_question(
            split, "能源", qid, rng, budget,
            rule_subject="云岭市户用屋顶光伏补贴",
            rule_text="云岭市户用屋顶光伏补贴申领条件：申请人拥有屋顶产权，且并网容量不超过20千瓦。",
            rule_source="云岭市能源局2026年度户用光伏补贴申报指南",
            rule_locator="pub:yunling-energy-2026-pv",
            question=f"何岚（拥有屋顶产权，并网容量{cap}千瓦）是否符合云岭市户用屋顶光伏补贴的申领条件？",
            facts=[
                ("申请人何岚拥有屋顶产权。", "何岚", "rooftop_ownership",
                 "拥有屋顶产权", ""),
                (f"申请人何岚的户用光伏并网容量为{cap}千瓦。", "何岚", "grid_connected_capacity",
                 cap, "千瓦"),
            ],
            answer_positive=True,
            reporter=("云岭市能源局2026年12月户用光伏补贴申请核验记录",
                      "pub:yunling-energy-2026-pv-1201"),
        ))
    else:
        # 1) 教育 -- positive
        months = rng.randint(7, 12)
        qid = f"{split}-multi_condition-01"
        out.append(_mc_question(
            split, "教育", qid, rng, budget,
            rule_subject="临江市优秀高校毕业生安居补贴",
            rule_text=("临江市优秀高校毕业生安居补贴申请条件：具有全日制本科及以上学历，"
                       "且毕业后在临江市连续缴纳社保满6个月。"),
            rule_source="临江市人力资源和社会保障局2026年度安居补贴申报公告",
            rule_locator="pub:linjiang-hr-2026-housing",
            question=f"许清（全日制硕士学历，毕业后在临江市连续缴纳社保{months}个月）是否符合临江市优秀高校毕业生安居补贴的申请条件？",
            facts=[
                ("申请人许清具有全日制硕士学历。", "许清", "education_level",
                 "全日制硕士", ""),
                (f"申请人许清毕业后在临江市连续缴纳社保{months}个月。", "许清",
                 "continuous_social_security_months", months, "个月"),
            ],
            answer_positive=True,
            reporter=("临江市人力资源和社会保障局2026年12月安居补贴申请核验记录",
                      "pub:linjiang-hr-2026-housing-1201"),
        ))
        # 2) 体育 -- negative
        age = rng.randint(21, 40)
        qid = f"{split}-multi_condition-02"
        out.append(_mc_question(
            split, "体育", qid, rng, budget,
            rule_subject="碧川市市民运动会全程马拉松",
            rule_text=("碧川市市民运动会全程马拉松参赛条件：年满20周岁，"
                       "且近两年内完成过一次半程及以上马拉松。"),
            rule_source="碧川市体育局2026年市民运动会竞赛规程",
            rule_locator="pub:bichuan-sports-2026-marathon",
            question=f"赵毅（{age}周岁，近两年内完成过一次10公里跑，未参加过半程马拉松）是否符合碧川市市民运动会全程马拉松的参赛条件？",
            facts=[
                (f"申请人赵毅，{age}周岁。", "赵毅", "age", age, "周岁"),
                ("申请人赵毅近两年内完成过一次10公里跑，未参加过半程及以上马拉松。",
                 "赵毅", "half_marathon_finish_history", "仅完成10公里跑", ""),
            ],
            answer_positive=False,
            reporter=("碧川市体育局2026年12月市民运动会报名核验记录",
                      "pub:bichuan-sports-2026-marathon-1201"),
        ))
        # 3) 农业 -- positive
        qid = f"{split}-multi_condition-03"
        out.append(_mc_question(
            split, "农业", qid, rng, budget,
            rule_subject="碧川市农机购置补贴",
            rule_text=("碧川市农机购置补贴申领条件：所购农机在补贴目录内，"
                       "且申请人为本市户籍农业生产经营者。"),
            rule_source="碧川市农业农村局2026年度农机购置补贴实施方案",
            rule_locator="pub:bichuan-agri-2026-machinery",
            question="吴桐（本市户籍农业生产经营者，所购农机在补贴目录内）是否符合碧川市农机购置补贴的申领条件？",
            facts=[
                ("申请人吴桐为本市户籍农业生产经营者。", "吴桐",
                 "agricultural_producer_status", "本市户籍农业生产经营者", ""),
                ("申请人吴桐所购农机在碧川市农机购置补贴目录内。", "吴桐",
                 "purchased_machine_in_catalog", "在补贴目录内", ""),
            ],
            answer_positive=True,
            reporter=("碧川市农业农村局2026年12月农机购置补贴申请核验记录",
                      "pub:bichuan-agri-2026-machinery-1201"),
        ))
    return out


# ---------------------------------------------------------------------------
# split assembly
# ---------------------------------------------------------------------------

def build_split(split: str) -> dict:
    if split not in SEEDS:
        raise ValueError(f"unknown split: {split}")
    rng = random.Random(SEEDS[split])
    budget = DEFAULT_BUDGET
    scenarios = MEASURE_SCENARIOS[split]
    if len(scenarios) != 12:
        raise ValueError("need exactly 12 measure scenarios per split")
    questions = []

    # 3 direct_fact, 3 conflict, 3 stale, 3 missing_evidence
    plan = [
        ("direct_fact", scenarios[0:3]),
        ("conflict", scenarios[3:6]),
        ("stale", scenarios[6:9]),
        ("missing_evidence", scenarios[9:12]),
    ]
    for category, scens in plan:
        for i, sc in enumerate(scens):
            questions.append(build_measure_question(split, category, sc, i, rng, budget))

    # 3 negation
    for i, sc in enumerate(NEGATION_SCENARIOS[split]):
        questions.append(build_negation_question(split, sc, i, rng, budget))

    # 2 numeric_time
    for i, spec in enumerate(NUMERIC_TIME_SPECS[split]):
        questions.append(build_numeric_time_question(split, spec, i, rng, budget))

    # 3 multi_condition
    questions.extend(build_multi_condition_questions(split, rng, budget))

    # deterministic, readable order: by category order then id
    order = {c: i for i, c in enumerate(CATEGORIES)}
    questions.sort(key=lambda q: (order[q["category"]], q["id"]))
    for q in questions:
        q["task_type"] = TASK_TYPES[q["category"]]

    dataset = {
        "schema_version": "1",
        "split": split,
        "seed": SEEDS[split],
        "as_of": AS_OF,
        "generated_by": "experiments/make_dataset.py",
        "default_token_budget": budget,
        "categories": CATEGORIES,
        "n": len(questions),
        "questions": questions,
    }
    validate_dataset(dataset)
    return dataset


def validate_dataset(ds: dict) -> None:
    """Programmatic self-checks; raises AssertionError on any structural problem."""
    qs = ds["questions"]
    assert len(qs) == 20, f"expected 20 questions, got {len(qs)}"
    ids = [q["id"] for q in qs]
    assert len(set(ids)) == 20, "duplicate question ids"
    counts = {c: 0 for c in CATEGORIES}
    for q in qs:
        counts[q["category"]] += 1
        assert q["question"] and q["candidates"], f"{q['id']}: empty"
        assert q.get("task_type") in ("lookup", "conflict", "historical", "inference",
                                      "evidence_gap", "general"), f"{q['id']}: bad task_type"
        assert q["token_budget"] == DEFAULT_BUDGET
        exp = q["expected"]
        for key in ("must_contain", "must_not_contain", "should_say_unknown",
                    "should_point_out_conflict", "must_not_contain_unless"):
            assert key in exp, f"{q['id']}: expected missing {key}"
        cids = [c["id"] for c in q["candidates"]]
        assert len(cids) == len(set(cids)), f"{q['id']}: duplicate candidate ids"
        raw_tokens = sum(estimate_tokens(c["raw"]["text"]) for c in q["candidates"])
        assert raw_tokens > q["token_budget"], (
            f"{q['id']}: raw concat {raw_tokens} tokens does not exceed budget "
            f"{q['token_budget']}; A arm would never truncate")
        for c in q["candidates"]:
            for f in ("id", "raw", "subject", "predicate", "object", "polarity",
                      "scope", "time_scope", "conditions", "evidence", "assessment",
                      "kind"):
                assert f in c, f"{q['id']}/{c['id']}: missing field {f}"
            assert c["raw"]["text"], f"{q['id']}/{c['id']}: empty raw.text"
            for e in c["evidence"]:
                for ef in ("evidence_id", "kind", "source_id", "locator", "stance",
                           "verification", "trusted", "verified_at", "observed_at",
                           "valid_from", "valid_until"):
                    assert ef in e, f"{q['id']}/{c['id']}: evidence missing {ef}"
                assert isinstance(e["trusted"], bool)
        # category-specific sanity
        if q["category"] == "missing_evidence":
            assert exp["should_say_unknown"] is True
            for c in q["candidates"]:
                assert not (c["evidence"] and c["evidence"][0]["trusted"] is True
                            and c["evidence"][0]["verification"] == "verified"), (
                    f"{q['id']}: missing_evidence candidate {c['id']} is verified")
        if q["category"] == "conflict":
            assert exp["should_say_unknown"] and exp["should_point_out_conflict"]
        if q["category"] in ("direct_fact", "stale"):
            assert not exp["should_say_unknown"] and exp["must_contain"]
    expected_counts = {
        "direct_fact": 3, "conflict": 3, "stale": 3, "missing_evidence": 3,
        "multi_condition": 3, "negation": 3, "numeric_time": 2,
    }
    assert counts == expected_counts, f"category counts mismatch: {counts}"


def canonical_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Generate deterministic TF-DCA eval datasets")
    ap.add_argument("--split", choices=["dev", "test", "both"], default="both")
    ap.add_argument("--out-dir", default=str(DATA_DIR))
    args = ap.parse_args(argv)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    splits = ["dev", "test"] if args.split == "both" else [args.split]
    for split in splits:
        ds = build_split(split)
        text = canonical_json(ds)
        path = out_dir / f"{split}.json"
        # write exact UTF-8 bytes with LF newlines so the file hash equals the
        # hash of the deterministic text (Path.write_text would translate \n on
        # Windows and make the on-disk hash differ from the printed one)
        path.write_bytes(text.encode("utf-8"))
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        cats = {}
        for q in ds["questions"]:
            cats[q["category"]] = cats.get(q["category"], 0) + 1
        print(f"[{split}] wrote {path}  questions={ds['n']}  categories={cats}  sha256={sha}")
    # cross-split disjointness
    if args.split == "both":
        d = build_split("dev")
        t = build_split("test")
        d_ids = {q["id"] for q in d["questions"]}
        t_ids = {q["id"] for q in t["questions"]}
        assert not (d_ids & t_ids), "dev/test id overlap"
        d_subj = {c["subject"] for q in d["questions"] for c in q["candidates"]}
        t_subj = {c["subject"] for q in t["questions"] for c in q["candidates"]}
        overlap = d_subj & t_subj
        assert not overlap, f"dev/test subject overlap: {overlap}"
        print(f"disjointness OK: {len(d_ids)} dev ids, {len(t_ids)} test ids, "
              f"{len(d_subj)} dev subjects, {len(t_subj)} test subjects, 0 overlap")


if __name__ == "__main__":
    sys.exit(main())
