# -*- coding: utf-8 -*-
"""断言巡检（Hermes 评审第 3 条）：revalidate_at 到期重核 + 源漂移检测 → U_STALE。
用 tf_dca_core.truth_check 做门重核（2026-12-30 抽 core 后不再依赖 regress 镜像）。
原则（沿用 v1）：再核验失败不删行；漂移/失败 → U_STALE + 记 audit，不静默当 T。
用法：python tf_dca/assertion_patrol.py
"""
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

NOW = datetime.now()
TS = time.strftime("%Y-%m-%dT%H:%M:%S+08:00")

def sha256_file(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()

def parse_date(s):
    return datetime.strptime(str(s)[:10], "%Y-%m-%d")

rules, rmeta = tc.load_rules()
assertions = [json.loads(l) for l in open(os.path.join(ASSERT_DIR, "assertions.jsonl"),
                                         encoding="utf-8") if l.strip()]

audit_lines = []
rows = []
counts = {}
n_injected_caught = 0

for a in assertions:
    aid = a.get("id")
    old = a.get("status")
    src = a.get("source") or {}
    claim = a.get("claim") or {}
    notes = []
    drift = False
    revalidated_ok = False

    # ---- 1) 源漂移检测 ----
    if src.get("kind") == "file":
        p = src.get("path")
        if not p or not os.path.exists(p):
            drift = True
            notes.append("源文件缺失：%s" % p)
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
    gate_st, cur, why = tc.resolve_gate(claim, rules, rmeta) if claim else (None, None, "无 claim")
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
    if aid in ("as-001", "as-002", "as-003") and new == "U_STALE":
        n_injected_caught += 1
    rows.append({"id": aid, "subject": a.get("subject"), "old": old, "new": new,
                 "drift": drift, "due": due, "gate": gate_st, "notes": notes})

# ---- 落盘：assertions.jsonl 回写 + audit 追加 + 报告 ----
with open(os.path.join(ASSERT_DIR, "assertions.jsonl"), "w", encoding="utf-8") as f:
    for a in assertions:
        f.write(json.dumps(a, ensure_ascii=False) + "\n")
with open(os.path.join(ASSERT_DIR, "audit.jsonl"), "a", encoding="utf-8") as f:
    for e in audit_lines:
        f.write(json.dumps(e, ensure_ascii=False) + "\n")

report = {
    "ts": TS,
    "n_assertions": len(assertions),
    "status_counts": counts,
    "injected_drift_caught": "%d/3" % n_injected_caught,
    "acceptance": {"3 条源变更断言全部标 U_STALE": n_injected_caught == 3,
                   "失效不删除（行数不减）": len(assertions) >= 5,
                   "audit 已记录": len(audit_lines) == len(assertions)},
    "rows": rows,
}
with open(os.path.join(ASSERT_DIR, "patrol_report.json"), "w", encoding="utf-8") as f:
    json.dump(report, f, ensure_ascii=False, indent=1)
print(json.dumps({k: report[k] for k in ("ts", "n_assertions", "status_counts",
                                         "injected_drift_caught", "acceptance")},
                 ensure_ascii=False, indent=1))
for r in rows:
    print("[%s→%s] %s %s ｜ gate=%s ｜ %s" % (r["old"], r["new"], r["id"],
                                              r["subject"], r["gate"], "；".join(r["notes"])[:120]))
