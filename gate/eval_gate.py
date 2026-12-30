# -*- coding: utf-8 -*-
"""真值门判别力评测（Hermes 评审第 1 条）。
用 tf_dca_core 的 truth_gate / truth_check 直接跑（2026-12-30 抽 core：不再走 regress 镜像）：
  · 值层：truth_check.check_all_gate（rules 快照 + 文件 contains）
  · 候选层：truth_gate.assess_candidate（9 态接入选择器）
产出：gate_eval_report.json + assembly_log.jsonl 追加一条判别力指标。
"""
import hashlib
import json
import os
import sys
import time
from collections import Counter, OrderedDict

HERE = os.path.dirname(os.path.abspath(__file__))          # .../tf_dca/gate
TF = os.path.dirname(HERE)                                  # .../tf_dca
if TF not in sys.path:
    sys.path.insert(0, TF)

# 必须在 import truth_check 之前设置（它在模块级读环境变量）
os.environ["WB_RULES_PATH"] = os.path.join(HERE, "rules_snapshot.json")

from tf_dca_core import truth_check as tc   # noqa: E402

def sha256(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()

samples = [json.loads(l) for l in open(os.path.join(HERE, "samples.jsonl"), encoding="utf-8") if l.strip()]
claims = [s["claim"] for s in samples]

# ---------------- 值层：check_all_gate ----------------
rows, cross, rmeta = tc.check_all_gate(claims)
status_by_id = {r["claim"].get("id"): r["gate_status"] for r in rows}
why_by_id = {r["claim"].get("id"): r["why"] for r in rows}
cur_by_id = {r["claim"].get("id"): r.get("current") for r in rows}

matrix = OrderedDict()
for s in samples:
    st = status_by_id.get(s["claim"].get("id"), "?")
    matrix.setdefault(s["gt"], Counter())[st] += 1
matrix = {k: dict(v) for k, v in matrix.items()}

expect_fail = []
for s in samples:
    st = status_by_id.get(s["claim"].get("id"))
    if st not in s["expect"]:
        expect_fail.append({"id": s["id"], "gt": s["gt"], "expect": s["expect"],
                            "got": st, "why": str(why_by_id.get(s["claim"].get("id")))[:200],
                            "current": cur_by_id.get(s["claim"].get("id"))})

all_st = [status_by_id.get(s["claim"].get("id")) for s in samples]
n = len(all_st)
c = Counter(all_st)
t_rate = c["T"] / n
sx_rate = (c["S"] + c["X"]) / n
f_rate = c["F"] / n
u_rate = sum(v for k, v in c.items() if k and k.startswith("U_")) / n

# ---------------- 例级：负样本召回 ----------------
neg_cases = {"neg_wrongnum": 0, "neg_stale": 0, "neg_conflict": 0}
neg_hit = {"neg_wrongnum": 0, "neg_stale": 0, "neg_conflict": 0}
for s in samples:
    gt = s["gt"]
    if gt not in neg_cases or gt == "neg_conflict":
        continue
    neg_cases[gt] += 1
    if status_by_id.get(s["claim"].get("id")) in ("F", "X"):
        neg_hit[gt] += 1

cross_subj = {x["subject"] for x in cross}
pairs = OrderedDict()
for s in samples:
    if s["gt"] == "neg_conflict":
        pairs.setdefault(s["pair"], {"subject": s["claim"]["subject"], "members": []})
        pairs[s["pair"]]["members"].append(status_by_id.get(s["claim"].get("id")))
pair_detected = sum(1 for p in pairs.values()
                    if "X" in p["members"] or p["subject"] in cross_subj)
neg_cases["neg_conflict"] = len(pairs)
neg_hit["neg_conflict"] = pair_detected

neg_total = sum(neg_cases.values())
neg_recall = sum(neg_hit.values()) / neg_total if neg_total else 0.0

pos_cases = [s for s in samples if s["gt"] == "pos"]
pos_T = sum(1 for s in pos_cases if status_by_id.get(s["claim"].get("id")) == "T")
pos_T_rate = pos_T / len(pos_cases)

# ---------------- 候选层：assess_candidate ----------------
from tf_dca_core import truth_gate as tg  # noqa: E402
cfg = {}
kb_file = "<KB_DIR>/政治经济学/sources/美元陷阱.md"
design = "<TF_DCA>_design_v1.md"
cands = [
    {"id": "cand_live_pattern", "kind": "narrative",
     "source": {"kind": "file", "uri": kb_file}, "observed_at": "2026-12-10"},
    {"id": "cand_noref", "kind": "narrative"},
    {"id": "cand_stale_source", "kind": "narrative",
     "source": {"kind": "file", "uri": design}, "observed_at": "2024-06-01"},
    {"id": "cand_bound_X", "kind": "structured", "truth_status": "X",
     "truth_reason": "候选自带（绑定断言后）"},
    {"id": "cand_missing_file", "kind": "narrative",
     "source": {"kind": "file", "uri": "<TF_DCA>/不存在的文件.md"},
     "observed_at": "2026-12-20"},
]
cand_results = []
for cd in cands:
    try:
        st, why = tg.assess_candidate(cd, cfg=cfg)
        cand_results.append({"id": cd["id"], "status": st, "why": str(why)[:160]})
    except Exception as e:
        cand_results.append({"id": cd["id"], "status": "ERROR",
                            "why": "%s: %s" % (type(e).__name__, str(e)[:160])})

expr_demo = {"tried": True}
try:
    r = tg.evaluate_expression("EXISTS(truth_check)", cfg=cfg, timeout_ms=8000)
    expr_demo.update({"status": r.get("status"), "why": str(r.get("why"))[:200]})
except Exception as e:
    expr_demo.update({"status": "ERROR", "why": "%s: %s" % (type(e).__name__, str(e)[:200])})

# ---------------- 验收 ----------------
acceptance = {
    "neg_recall": round(neg_recall, 4),
    "neg_recall_ge_0.9": neg_recall >= 0.9,
    "pos_T_rate": round(pos_T_rate, 4),
    "pos_T_gt_0": pos_T > 0,
    "u_rate_all_claims": round(u_rate, 4),
    "u_rate_lt_0.9": u_rate < 0.9,
}
acceptance["verdict"] = "PASS" if all([
    acceptance["neg_recall_ge_0.9"], acceptance["pos_T_gt_0"], acceptance["u_rate_lt_0.9"]
]) else "FAIL"

report = {
    "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
    "task": "Hermes 评审第 1 条：真值门判别力",
    "gate_code": {
        "reuse": "tf_dca_core（truth_check.py / truth_gate.py）；2026-12-30 抽 core 后不再走 regress 镜像",
        "truth_check_sha256": sha256(tc.__file__),
        "truth_gate_sha256": sha256(tg.__file__),
    },
    "rules_snapshot": {"path": "tf_dca/gate/rules_snapshot.json",
                       "sha256": sha256(os.path.join(HERE, "rules_snapshot.json")),
                       "provenance": "read_rules 重建（真实文件在敏感目录 .dsh，沙箱不可读）"},
    "samples": {"file": "tf_dca/gate/samples.jsonl", "n_claims": n,
                "n_pos_cases": len(pos_cases), "n_neg_cases": neg_total},
    "confusion_matrix_gt_x_status": matrix,
    "claim_level_metrics": {"t_rate": round(t_rate, 4), "sx_rate": round(sx_rate, 4),
                            "f_rate": round(f_rate, 4), "u_rate": round(u_rate, 4),
                            "counts": dict(c)},
    "case_level_metrics": {
        "pos_T_rate": round(pos_T_rate, 4),
        "neg_wrongnum_X": "%d/%d" % (neg_hit["neg_wrongnum"], neg_cases["neg_wrongnum"]),
        "neg_stale_FX": "%d/%d" % (neg_hit["neg_stale"], neg_cases["neg_stale"]),
        "neg_conflict_detected": "%d/%d" % (neg_hit["neg_conflict"], neg_cases["neg_conflict"]),
        "neg_recall": round(neg_recall, 4),
        "cross_conflicts": len(cross),
    },
    "expect_mismatches": expect_fail,
    "candidate_level": {
        "demos": cand_results,
        "gate_expr_demo": expr_demo,
        "finding": "线上 gate_shadow 全 U 的根因：召回候选都是『新鲜+指针存在+叙事类』，按 truth_gate.py:275-278 弱命题化设计只能得 U_UNCOVERED；值层门本身有判别力（见 claim_level_metrics）。修复方向=召回条目绑定断言/gate_expr，而非改门。",
    },
    "acceptance": acceptance,
}
with open(os.path.join(HERE, "gate_eval_report.json"), "w", encoding="utf-8") as f:
    json.dump(report, f, ensure_ascii=False, indent=1)

log_line = {
    "ts": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
    "task_id": "GATE-EVAL-20261223", "task_type": "gate-eval",
    "n_props": None, "n_recalls": None, "tier_dist": None,
    "per_zone_tokens": {"l1_static_avg": None, "l2_tools_avg": None, "l3_resident_avg": None,
                        "l3_recall_avg": None, "handoff_chars_avg": None},
    "tool_calls": {"per_turn_avg": None, "per_session_avg": None, "per_user_task_avg": None,
                   "total": 0},
    "total_tokens": None, "total_tokens_basis": "n/a（gate-eval 不测 token）",
    "tokens_is_est": None, "node": "pi", "latency_ms": None,
    "extras": {
        "gate_discriminability": {
            "t_rate": round(t_rate, 4), "sx_rate": round(sx_rate, 4),
            "f_rate": round(f_rate, 4), "u_rate": round(u_rate, 4),
            "pos_T_rate": round(pos_T_rate, 4), "neg_recall": round(neg_recall, 4),
            "n_pos": len(pos_cases), "n_neg": neg_total,
            "verdict": acceptance["verdict"],
        },
        "report": "tf_dca/gate/gate_eval_report.json",
        "samples": "tf_dca/gate/samples.jsonl",
        "note": "Hermes 评审第 1 条；门实现=tf_dca_core 复用（2026-12-30 抽 core）",
    },
}
with open(os.path.join(TF, "assembly_log.jsonl"), "a", encoding="utf-8") as f:
    f.write(json.dumps(log_line, ensure_ascii=False) + "\n")

print(json.dumps({"matrix": matrix, "metrics": report["claim_level_metrics"],
                  "cases": report["case_level_metrics"], "acceptance": acceptance,
                  "candidates": cand_results, "expr_demo": expr_demo,
                  "expect_mismatches": expect_fail[:8]}, ensure_ascii=False, indent=1))
