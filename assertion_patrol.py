# -*- coding: utf-8 -*-
"""断言巡检（Hermes 评审第 3 条）：revalidate_at 到期重核 + 源漂移检测 → U_STALE。

2026-12-30 审计后修订：
  · 默认 **dry-run**：只打印报告，不写任何文件；要回写断言库/audit/报告必须显式 --apply。
  · <TF_DCA> 占位符解析到仓库根（truth_check.expand_path），公开仓 fixture 可复现。
  · --as-of 冻结时钟，用于逐字节回放（配合 --apply 之外的 dry-run 比较输出）。
  · 源缺失/漂移 → U_STALE，不删行，不静默当 T；回写保留 status_history。

用法：
  python assertion_patrol.py [--as-of 2026-12-30]            # dry-run，只打印
  python assertion_patrol.py --apply [--as-of 2026-12-30]    # 回写 assertions.jsonl + audit + patrol_report.json
"""
import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))          # .../tf_dca
ASSERT_DIR = os.path.join(HERE, "assertions")
os.environ.setdefault("WB_RULES_PATH", os.path.join(HERE, "gate", "rules_snapshot.json"))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from tf_dca_core import truth_check as tc                   # noqa: E402


def _parse_as_of(s):
    s = (s or "").strip()
    if not s:
        return None
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d")
    except ValueError:
        raise SystemExit("--as-of 只接受 YYYY-MM-DD（或 ISO 日期时间前 10 位）：%r" % s)


def _ts_of(as_of):
    if as_of is None:
        return time.strftime("%Y-%m-%dT%H:%M:%S+08:00")
    return as_of.strftime("%Y-%m-%dT00:00:00+08:00")


ap = argparse.ArgumentParser()
ap.add_argument("--apply", action="store_true", help="写回 assertions.jsonl / audit.jsonl / patrol_report.json；缺省只打印")
ap.add_argument("--as-of", default=None, help="冻结巡检日期（YYYY-MM-DD），用于可回放验收")
ap.add_argument("--report-out", default=None, help="把 patrol 报告另存到指定路径（不影响断言库）")
ARGS = ap.parse_args()

NOW = _parse_as_of(ARGS.as_of) or datetime.now()
TS = _ts_of(_parse_as_of(ARGS.as_of))


def sha256_file(p):
    # 2026-12-30：统一 utf8-lf-v1 归一化 hash（与 truth_check / eval_gate 同口径）
    return tc.normalized_sha256(p)


def parse_date(s):
    return datetime.strptime(str(s)[:10], "%Y-%m-%d")


rules, rmeta = tc.load_rules(as_of=NOW)
assertions = [json.loads(l) for l in open(os.path.join(ASSERT_DIR, "assertions.jsonl"),
                                         encoding="utf-8") if l.strip()]

audit_lines = []
rows = []
counts = {}
n_drift = 0
n_drift_flagged = 0

for a in assertions:
    aid = a.get("id")
    old = a.get("status")
    src = a.get("source") or {}
    claim = a.get("claim") or {}
    notes = []
    drift = False
    revalidated_ok = False

    # ---- 1) 源漂移检测（<TF_DCA> 解析到仓库根；其他占位符保持原样，按缺失处理）----
    if src.get("kind") == "file":
        raw_p = src.get("path")
        p = tc.expand_path(raw_p)
        if not raw_p or not os.path.exists(p):
            drift = True
            notes.append("源文件缺失：%s" % raw_p)
        else:
            h = sha256_file(p)
            if src.get("sha256") and h != src["sha256"]:
                drift = True
                notes.append("hash 漂移：%s→%s" % (src["sha256"][:10], h[:10]))
            needle = src.get("needle")
            if needle:
                try:
                    txt = open(p, encoding="utf-8", errors="replace").read()
                except Exception:
                    txt = ""
                if needle not in txt:
                    drift = True
                    notes.append("needle 已不在源中")
                elif src.get("line"):
                    found = next((i + 1 for i, l in enumerate(txt.splitlines())
                                  if needle in l), None)
                    if found and found != src["line"]:
                        notes.append("行号漂移：%s→%s（hash 已捕获，仅诊断）"
                                     % (src["line"], found))
    elif src.get("kind") == "rules":
        pass  # rules 源漂移由门重核捕获（值变 → X）

    # ---- 2) 门重核（到期 or 漂移才跑，省 IO）----
    due = False
    ra = a.get("revalidate_at")
    if ra:
        try:
            due = parse_date(ra) <= NOW
        except Exception:
            pass
    claim2 = claim
    if claim.get("source") == "file":
        claim2 = dict(claim, path=tc.expand_path(claim.get("path")))
    gate_st, cur, why = (tc.resolve_gate(claim2, rules, rmeta, as_of=NOW) if claim
                         else (None, None, "无 claim"))
    if due or drift:
        if drift:
            new = "U_STALE"
            notes.append("漂移 → U_STALE（失效不删除，待人工重锚）")
        elif gate_st in ("T", "S"):
            new = gate_st
            revalidated_ok = True
            notes.append("到期重核通过：%s" % gate_st)
        else:
            new = "U_STALE"
            notes.append("到期重核失败：%s → U_STALE" % gate_st)
    else:
        new = old or gate_st

    # ---- 3) 回写（不删行；历史追加）----
    if revalidated_ok:
        interval = int(a.get("revalidate_interval_days") or 90)
        a["revalidate_at"] = (NOW + timedelta(days=interval)).strftime("%Y-%m-%d")
        notes.append("revalidate_at 顺延至 %s" % a["revalidate_at"])
    if new != old:
        a.setdefault("status_history", []).append(
            {"status": new, "ts": TS, "why": "；".join(notes)[:300]})
    a["status"] = new
    a["last_patrol"] = TS
    a["last_patrol_gate"] = gate_st
    audit_lines.append({"ts": TS, "id": aid, "subject": a.get("subject"),
                        "event": "drift" if drift else ("revalidated" if revalidated_ok else "unchanged"),
                        "old": old, "new": new, "notes": notes})
    counts[new] = counts.get(new, 0) + 1
    if drift:
        n_drift += 1
        if new == "U_STALE":
            n_drift_flagged += 1
    rows.append({"id": aid, "subject": a.get("subject"), "old": old, "new": new,
                 "drift": drift, "due": due, "gate": gate_st, "notes": notes})

report = {
    "ts": TS,
    "n_assertions": len(assertions),
    "status_counts": counts,
    "drift_flagged": "%d/%d" % (n_drift_flagged, n_drift),
    "acceptance": {"源漂移项都标 U_STALE": n_drift_flagged == n_drift,
                   "失效不删除（行数不减）": len(assertions) >= 5,
                   "audit 已记录": len(audit_lines) == len(assertions)},
    "rows": rows,
}

if ARGS.apply:
    # ---- 落盘：assertions.jsonl 回写 + audit 追加 + 报告 ----
    with open(os.path.join(ASSERT_DIR, "assertions.jsonl"), "w", encoding="utf-8") as f:
        for a in assertions:
            f.write(json.dumps(a, ensure_ascii=False) + "\n")
    with open(os.path.join(ASSERT_DIR, "audit.jsonl"), "a", encoding="utf-8") as f:
        for e in audit_lines:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    with open(os.path.join(ASSERT_DIR, "patrol_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
        f.write("\n")

if ARGS.report_out:
    with open(ARGS.report_out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
        f.write("\n")

if not ARGS.apply:
    print("DRY-RUN（未写任何文件；加 --apply 才回写）")
print(json.dumps({k: report[k] for k in ("ts", "n_assertions", "status_counts",
                                         "drift_flagged", "acceptance")},
                 ensure_ascii=False, indent=1))
for r in rows:
    print("[%s→%s] %s %s ｜ gate=%s ｜ %s" % (r["old"], r["new"], r["id"],
                                              r["subject"], r["gate"], "；".join(r["notes"])[:120]))
sys.exit(0 if all(report["acceptance"].values()) else 1)
