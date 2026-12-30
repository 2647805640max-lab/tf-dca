# -*- coding: utf-8 -*-
"""真值门判别力评测（Hermes 评审第 1 条）。

公开仓可复现版（2026-12-30）：
  · 值层：truth_check.check_all_gate（rules 快照 + 文件 contains）
  · 候选层：truth_gate.assess_candidate（9 态接入选择器）
  · 样本 gate/samples.jsonl 共 75 条，其中 25 条是 file 锚点；<TF_DCA> 解析到仓库根后
    有 11 条的源文件不在公开仓（design_v1.md ×7、regress/wb-workbench/truth_check.py ×4），
    这些**显式跳过**并写进报告 skipped_file_anchors（不会静默算成 U_NOREF）。
  · verdict != PASS 时退出码 1（旧版 FAIL 也 exit 0）。
  · hash 对 LF 归一化后的内容计算（跨平台/autocrlf 一致，等于 git blob 的 sha256）。

用法：
  python gate/eval_gate.py [--as-of 2026-12-30T22:00:00+08:00] [--report-out PATH] [--no-log]
产出：gate_eval_report.json + assembly_log.jsonl 追加一条判别力指标。
"""
import argparse
import hashlib
import json
import os
import subprocess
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
    """LF 归一化后取 sha256：跨 checkout 行尾差异不影响，等于 git blob 内容哈希。"""
    with open(p, "rb") as f:
        return hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()


def _repo_head():
    try:
        out = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=TF,
                                      stderr=subprocess.DEVNULL)
        return out.decode().strip()
    except Exception:
        return ""


def _stamp(as_of):
    if not as_of:
        return time.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    s = as_of.strip()
    if len(s) == 10:
        return s + "T00:00:00+08:00"
    if "T" in s and not (s.endswith("Z") or "+" in s[10:] or "-" in s[10:]):
        return s + "+08:00"
    return s


ap = argparse.ArgumentParser()
ap.add_argument("--as-of", default=None, help="冻结时间（YYYY-MM-DD 或 ISO datetime），用于逐字节回放")
ap.add_argument("--report-out", default=os.path.join(HERE, "gate_eval_report.json"))
ap.add_argument("--no-log", action="store_true", help="不追加 assembly_log.jsonl")
args = ap.parse_args()
GEN_AT = _stamp(args.as_of)

all_samples = [json.loads(l) for l in open(os.path.join(HERE, "samples.jsonl"), encoding="utf-8") if l.strip()]

# ---- 显式跳过：file 锚点的源文件不在本仓 ----
resolved = []
skipped = []
for s in all_samples:
    c = s["claim"]
    if c.get("source") == "file":
        p = tc.expand_path(c.get("path") or "")
        if not p or not os.path.exists(p):
            skipped.append({"id": s["id"], "gt": s["gt"], "path": c.get("path")})
            continue
        c = dict(c, path=p)           # 展开后再交给门
    resolved.append({"sample": s, "claim": c})

samples = [r["sample"] for r in resolved]
claims = [r["claim"] for r in resolved]

# ---------------- 值层：check_all_gate ----------------
rows, cross, rmeta = tc.check_all_gate(claims, as_of=args.as_of)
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

# ---------------- 例级：负样本召回（只统计已评测的） ----------------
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
    {"id": "cand_self_declared_T", "kind": "structured", "truth_status": "T",
     "truth_reason": "候选自报（不受信，不应被采用）",
     "source": {"kind": "file", "uri": tc.expand_path("<TF_DCA>/assertions/fixtures/f4.md")}},
    {"id": "cand_missing_file", "kind": "narrative",
     "source": {"kind": "file", "uri": "<TF_DCA>/不存在的文件.md"},
     "observed_at": "2026-12-20"},
]
try:
    # 合法路径示例：可信断言 as-004 签发凭证，候选绑定 assertion_id + 同一来源
    _store = tc.load_assertion_store()
    _as4 = next((a for a in _store if a.get("id") == "as-004"), None)
    _rules, _rmeta = tc.load_rules(args.as_of)
    _rec = tc.build_verification_record(_as4["claim"], "as-004", as_of=args.as_of,
                                        rules=_rules, rmeta=_rmeta)
    cands.append({"id": "cand_verified_as004", "kind": "structured",
                  "assertion_id": "as-004", "verification_record": _rec,
                  "source": {"kind": "file", "uri": tc.expand_path(_as4["source"]["path"])}})
except Exception as _e:
    cands.append({"id": "cand_verified_as004", "kind": "structured",
                  "verification_record": {"error": repr(_e)}})
cand_results = []
for cd in cands:
    try:
        st, why = tg.assess_candidate(cd, cfg=cfg,
                                      now=tc._as_of_ts(args.as_of) if args.as_of else None)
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
    "neg_recall_ge_0.9": neg_recall >= 0.9 and neg_total > 0,
    "pos_T_rate": round(pos_T_rate, 4),
    "pos_T_gt_0": pos_T > 0,
    "u_rate_all_claims": round(u_rate, 4),
    "u_rate_lt_0.9": u_rate < 0.9,
    "expect_mismatches_zero": len(expect_fail) == 0,
}
acceptance["verdict"] = "PASS" if all([
    acceptance["neg_recall_ge_0.9"], acceptance["pos_T_gt_0"], acceptance["u_rate_lt_0.9"],
    acceptance["expect_mismatches_zero"],
]) else "FAIL"

report = {
    "generated_at": GEN_AT,
    "task": "Hermes 评审第 1 条：真值门判别力",
    "repo_head": _repo_head(),
    "gate_code": {
        "reuse": "tf_dca_core（truth_check.py / truth_gate.py）；2026-12-30 抽 core 后不再走 regress 镜像",
        "truth_check_sha256": sha256(tc.__file__),
        "truth_gate_sha256": sha256(tg.__file__),
        "hash_note": "sha256 对 LF 归一化内容计算（等于 git blob 的 sha256）",
    },
    "rules_snapshot": {"path": "gate/rules_snapshot.json",
                       "sha256": sha256(os.path.join(HERE, "rules_snapshot.json")),
                       "provenance": "read_rules 重建（真实文件在敏感目录 .dsh，沙箱不可读）；<TF_DCA> 等占位符已脱敏"},
    "samples": {"file": "gate/samples.jsonl", "n_claims": len(all_samples),
                "n_evaluated": n, "n_pos_cases": len(pos_cases), "n_neg_cases": neg_total,
                "n_skipped_file_anchors": len(skipped),
                "skipped_file_anchors": skipped,
                "skip_note": "file 锚点的源文件不在公开仓（design_v1.md / regress 镜像），显式跳过，不计入指标与验收"},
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
        "finding": "线上 gate_shadow 全 U 的根因：召回候选都是『新鲜+指针存在+叙事类』，按 truth_gate 弱命题化设计只能得 U_UNCOVERED；值层门本身有判别力（见 claim_level_metrics）。修复方向=召回条目绑定断言/gate_expr，而非改门。",
    },
    "acceptance": acceptance,
}
with open(args.report_out, "w", encoding="utf-8") as f:
    json.dump(report, f, ensure_ascii=False, indent=1)
    f.write("\n")

if not args.no_log:
    log_line = {
        "ts": GEN_AT,
        "task_id": "GATE-EVAL-20261230-PUBLIC", "task_type": "gate-eval",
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
                "n_evaluated": n, "n_skipped_file_anchors": len(skipped),
                "verdict": acceptance["verdict"],
            },
            "report": "gate/gate_eval_report.json",
            "samples": "gate/samples.jsonl",
            "note": "Hermes 评审第 1 条；公开仓复跑（11 条 file 锚点源文件不在本仓，显式跳过）；门实现=tf_dca_core",
        },
    }
    with open(os.path.join(TF, "assembly_log.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(log_line, ensure_ascii=False) + "\n")

print(json.dumps({"evaluated": n, "skipped": len(skipped), "verdict": acceptance["verdict"],
                  "matrix": matrix, "metrics": report["claim_level_metrics"],
                  "cases": report["case_level_metrics"],
                  "expect_mismatches": len(expect_fail)}, ensure_ascii=False, indent=1))
sys.exit(0 if acceptance["verdict"] == "PASS" else 1)
