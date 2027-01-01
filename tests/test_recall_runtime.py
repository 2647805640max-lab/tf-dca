# -*- coding: utf-8 -*-
"""Offline tests for runtime recall helpers (no host/network needed)."""
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import regions  # noqa: E402

PASS = 0
FAIL = []


def check(name, cond, info=""):
    global PASS
    if cond:
        PASS += 1
        print("PASS", name, info)
    else:
        FAIL.append(name)
        print("FAIL", name, info)


tmp = tempfile.mkdtemp(prefix="tfdca_recall_")
orig_modules = {k: sys.modules.get(k) for k in ("rag_index", "tool_router", "memory_store", "handoff_store")}
try:
    # ---- dynamic_tail / timeout ----
    tail = regions.dynamic_tail()
    check("dynamic_tail format", "本轮时点" in tail and "Asia/Shanghai" in tail and "当前时间" in tail, tail[:60])
    t0 = time.time()
    v = regions._call_with_timeout(lambda: (time.sleep(0.4), "late")[1], 0.05)
    dt = time.time() - t0
    check("timeout returns None quickly", v is None and dt < 0.35, round(dt, 3))
    check("fast call returns value", regions._call_with_timeout(lambda: 42, 0.5) == 42, "")

    # ---- fake rag_index with a tiny sqlite db ----
    dbp = os.path.join(tmp, "kb.db")
    con = sqlite3.connect(dbp)
    con.execute("CREATE TABLE meta(key TEXT, value TEXT)")
    con.execute("INSERT INTO meta VALUES('chunks','100')")
    con.execute("CREATE TABLE postings(token TEXT, chunk_id INT)")
    rows = []
    for tok, df in (("a", 80), ("b", 40), ("c", 10), ("d", 1)):
        rows += [(tok, i) for i in range(df)]
    con.executemany("INSERT INTO postings VALUES(?,?)", rows)
    con.commit()
    con.close()
    fake_rag = types.ModuleType("rag_index")
    fake_rag.tokenize = lambda text: [t for t in str(text).replace(",", " ").split() if t]
    fake_rag.db_path = lambda lib: dbp

    calls = []

    def fake_search(lib, q, top=5, max_chars=700):
        calls.append((lib, q))
        return [
            {"path": "x/keep.md", "line": 1, "text": "keep", "score": 9.0, "idf_ratio": 0.62},
            {"path": "x/drop.md", "line": 1, "text": "drop", "score": 50.0, "idf_ratio": 0.30},
        ]

    fake_rag.search = fake_search
    fake_rag.info = lambda lib: {"root": tmp}
    sys.modules["rag_index"] = fake_rag
    # no memory/handoff sources in this test
    for m in ("memory_store", "handoff_store"):
        sys.modules.pop(m, None)

    q = "a b c d"
    sq = regions._sharp_query(q, "kb", 2)
    check("sharp_query keeps top-IDF tokens", sq.split() == ["d", "c"], sq)
    check("sharp_query fallback when module missing", (lambda: (
        sys.modules.__setitem__("rag_index", None), regions._sharp_query(q, "kb", 2))[1])(), "a b c d")

    # routing: selected other-intent only -> skip kb
    fake_tr = types.ModuleType("tool_router")
    fake_tr.route = lambda q, readonly=False, log=False: {"selected": [{"name": "search_prompts"}]}
    sys.modules["tool_router"] = fake_tr
    sys.modules["rag_index"] = fake_rag
    calls.clear()
    regions._RECALL_CACHE.clear()
    cfg = {"regions": {"recall_sharp_query": False, "recall_skip_other_intent": True,
                       "recall_min_idf_ratio": 0.5, "recall_top_k": 4}}
    out = regions.recall_candidates(q, cfg=cfg, public=False)
    check("non-knowledge route skips kb", not calls and out == [], len(calls))

    # knowledge selected + gate keeps only idf>=0.5
    fake_tr.route = lambda q, readonly=False, log=False: {"selected": [{"name": "search_notes"}]}
    calls.clear()
    regions._RECALL_CACHE.clear()
    out = regions.recall_candidates(q, cfg=cfg, public=False)
    check("kb searched when search_notes selected", len(calls) == 1, calls)
    check("idf gate drops low-idf hit", [c.get("title") for c in out] == ["keep.md"], [c.get("title") for c in out])

    # empty route -> conservative kb
    fake_tr.route = lambda q, readonly=False, log=False: {"selected": []}
    check("empty route still wants kb", regions._kb_wanted(q) is True, "")
    # routing exception -> conservative True
    def boom(*a, **k):
        raise RuntimeError("no router")
    fake_tr.route = boom
    check("router error -> conservative kb", regions._kb_wanted(q) is True, "")
finally:
    for k, v in orig_modules.items():
        if v is None:
            sys.modules.pop(k, None)
        else:
            sys.modules[k] = v
    shutil.rmtree(tmp, ignore_errors=True)

print("\n%d passed, %d failed" % (PASS, len(FAIL)))
if FAIL:
    print("FAILED:", FAIL)
sys.exit(1 if FAIL else 0)
