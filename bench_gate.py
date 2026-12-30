# -*- coding: utf-8 -*-
"""真值门可重复基准（ChatGPT 审查「阶段一」要求：建立可重复的基准测试）。

只量确定性、可复现的四项，不碰生产、不写库：
  1) 模块 import 冷启动耗时（子进程）
  2) evaluate_expression 热态延迟（临时 KB fixture，中位数）
  3) check_claims 值层断言（gate/samples.jsonl，全量）
  4) annotate_candidates 候选层打标（1000 条）

用法：WB_PCAPI_ROOT=<wb-workbench> python bench_gate.py [--reps 5]
产出：bench_gate_result.json（同目录）+ 一张表。
"""
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
os.environ.setdefault("WB_RULES_PATH", os.path.join(HERE, "gate", "rules_snapshot.json"))

REPS = 5
for i, a in enumerate(sys.argv):
    if a == "--reps" and i + 1 < len(sys.argv):
        REPS = max(1, int(sys.argv[i + 1]))

# ---------------------------------------------------------------- 1) 冷启动 import
code = ("import time,json;t=time.perf_counter();from tf_dca_core import truth_gate as g;"
        "print(json.dumps({'import_ms':round((time.perf_counter()-t)*1000,1),'states':len(g.STATES)}))")
env = dict(os.environ)
cp = subprocess.run([sys.executable, "-c", code], cwd=HERE, capture_output=True, text=True, env=env)
try:
    imp = json.loads(cp.stdout.strip().splitlines()[-1])
except Exception:
    imp = {"import_ms": None, "error": (cp.stderr or cp.stdout or "")[-200:]}

from tf_dca_core import truth_gate as tg   # noqa: E402
from tf_dca_core import picture_logic as pl  # noqa: E402

# ---------------------------------------------------------------- 2) evaluate_expression
fx = tempfile.mkdtemp(prefix="tfdca_bench_")


def _w(rel, text):
    p = os.path.join(fx, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


def _fm(t, title):
    return ("---\ntype: %s\ntitle: %s\nsubject: 哲学\nupdated: 2026-12-01\n---\n\n# %s\n\n"
            % (t, title, title))


EXPRS = [
    "EXISTS(甲 (乙 (丙)))",
    "EXISTS(子虚乌有)",
    "TYPE(乙概念)=source",
    "TYPE(乙概念)=concept",
    "TYPE(甲 (乙 (丙)))=concept",
    "EXISTS(甲 (乙 (丙))) AND TYPE(乙概念)=concept",
    "NOT EXISTS(甲 (乙 (丙)))",
    "EXISTS(甲 (乙 (丙))",
]
expr_ms = []
expr_status = {}
try:
    _w("哲学/concepts/甲 (乙 (丙)).md", _fm("concept", "甲 (乙 (丙))"))
    _w("哲学/concepts/乙概念.md", _fm("concept", "乙概念"))
    _w("哲学/sources/甲 (乙 (丙)).md", _fm("source", "甲 (乙 (丙))"))
    pl.build_index(root=fx, refresh=True)
    for r in range(REPS):
        tg.clear_cache()
        t0 = time.perf_counter()
        for e in EXPRS:
            res = tg.evaluate_expression(e, timeout_ms=5000, use_cache=False)
            expr_status[e] = res.get("status")
        expr_ms.append((time.perf_counter() - t0) * 1000 / len(EXPRS))
finally:
    shutil.rmtree(fx, ignore_errors=True)

# ---------------------------------------------------------------- 3) check_claims
sp = os.path.join(HERE, "gate", "samples.jsonl")
samples = [json.loads(l) for l in open(sp, encoding="utf-8") if l.strip()]


def _resolved_claim(s):
    """<TF_DCA> 解析到仓库根；源文件不在公开仓的 file 锚点跳过（与 eval_gate 同口径）。"""
    c = s["claim"]
    if c.get("source") == "file":
        p = str(c.get("path") or "").replace("<TF_DCA>", HERE)
        if not os.path.exists(p):
            return None
        return dict(c, path=p)
    return c


claims = [x for x in (_resolved_claim(s) for s in samples) if x is not None]
claims_ms = []
counts = {}
for _ in range(REPS):
    t0 = time.perf_counter()
    res = tg.check_claims(claims)
    claims_ms.append((time.perf_counter() - t0) * 1000)
    counts = {k: v for k, v in res["counts"].items() if v}

# ---------------------------------------------------------------- 4) annotate_candidates
cands = []
for i in range(1000):
    cands.append({"id": "c%d" % i, "kind": "narrative", "region": "knowledge",
                  "pointer": {"file": os.path.abspath(__file__)},
                  "source": {"kind": "file", "uri": os.path.abspath(__file__)},
                  "score": 0.5})
ann_ms = []
for _ in range(REPS):
    t0 = time.perf_counter()
    tg.annotate_candidates(cands)
    ann_ms.append((time.perf_counter() - t0) * 1000)

out = {
    "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
    "python": sys.version.split()[0],
    "reps": REPS,
    "import_cold_ms": imp.get("import_ms"),
    "expr_n": len(EXPRS),
    "expr_median_ms": round(statistics.median(expr_ms), 2),
    "expr_status": expr_status,
    "claims_n": len(claims),
    "claims_median_ms": round(statistics.median(claims_ms), 2),
    "claims_counts": counts,
    "annotate_n": len(cands),
    "annotate_median_ms": round(statistics.median(ann_ms), 2),
    "concurrency": tg.concurrency_stats(),
}
with open(os.path.join(HERE, "bench_gate_result.json"), "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)

print("import cold      %s ms" % out["import_cold_ms"])
print("evaluate_expression  %s ms/expr (median of %d)" % (out["expr_median_ms"], REPS))
print("check_claims      %s ms (%d claims, %s)" % (out["claims_median_ms"], out["claims_n"], out["claims_counts"]))
print("annotate_candidates %s ms (1000 cands)" % out["annotate_median_ms"])
print("wrote bench_gate_result.json")
