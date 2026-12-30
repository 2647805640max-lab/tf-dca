# -*- coding: utf-8 -*-
"""中文 FTS5 分词器对照（Hermes 评审第 2 条）：unicode61 vs trigram。
语料：<KB_DIR> 的政治经济学+哲学+社会学（社会学为空目录，如实记录）。
金标准：文档 body 含查询词子串（Python `in`）→ gold 集合；对照 top-5 命中。
"""
import json
import os
import sqlite3
import sys
import time

KB = os.environ.get("TF_DCA_KB") or "<KB_DIR>"
DOMAINS = ["政治经济学", "哲学", "社会学"]

t0 = time.time()
docs = []          # (rel_path, title, body)
domain_stats = {}
for dom in DOMAINS:
    root = os.path.join(KB, dom)
    if not os.path.isdir(root):
        domain_stats[dom] = {"exists": False, "n_docs": 0, "bytes": 0}
        continue
    n, b = 0, 0
    for dirpath, _dirs, files in os.walk(root):
        for fn in files:
            if not fn.endswith(".md"):
                continue
            p = os.path.join(dirpath, fn)
            try:
                body = open(p, encoding="utf-8", errors="replace").read()
            except Exception:
                continue
            if not body.strip():
                continue
            rel = os.path.relpath(p, KB).replace(os.sep, "/")
            docs.append((rel, fn[:-3], body))
            n += 1
            b += len(body.encode("utf-8", "replace"))
    domain_stats[dom] = {"exists": True, "n_docs": n, "bytes": b}
print("语料: %d 文档 / %.1f MB / %.1fs" % (len(docs), sum(d[2] and len(d[2].encode('utf-8','replace')) for d in docs) / 1e6, time.time() - t0))

conn = sqlite3.connect(":memory:")
conn.execute("CREATE VIRTUAL TABLE fts_u USING fts5(path UNINDEXED, title, body, tokenize='unicode61')")
conn.execute("CREATE VIRTUAL TABLE fts_t USING fts5(path UNINDEXED, title, body, tokenize='trigram')")
t1 = time.time()
conn.executemany("INSERT INTO fts_u(path,title,body) VALUES (?,?,?)", docs)
conn.executemany("INSERT INTO fts_t(path,title,body) VALUES (?,?,?)", docs)
print("建索引: %.1fs" % (time.time() - t1))

# ---- 分词器行为探针：同一段中文，不同长度查询的命中行为 ----
probe = {}
c2 = sqlite3.connect(":memory:")
TXT = "美元陷阱第11章漏洞百出的安全网"
for tok in ("unicode61", "trigram"):
    c2.execute("CREATE VIRTUAL TABLE p_%s USING fts5(body, tokenize='%s')" % (tok, tok))
    c2.execute("INSERT INTO p_%s(body) VALUES (?)" % tok, (TXT,))
    probe[tok] = {}
    for q in ("美元", "陷阱", "美元陷阱", "美元陷阱漏洞", "漏洞百出"):
        try:
            n = c2.execute("SELECT count(*) FROM p_%s WHERE p_%s MATCH ?" % (tok, tok),
                           (q,)).fetchone()[0]
            probe[tok][q] = n
        except Exception as e:
            probe[tok][q] = "ERR:%s" % str(e)[:60]
print("探针:", json.dumps(probe, ensure_ascii=False))

# ---- 主组查询（≥3 字，trigram 可匹配）----
MAIN = ["全景敞视", "规训权力", "美元陷阱", "货币互换", "后工业社会", "风险社会",
        "意识形态", "剩余价值", "商品拜物", "哈耶克", "凯恩斯", "理性化",
        "现代性", "全球化", "民族国家", "现象学", "海德格尔", "马克斯"]
SHORT = ["福柯", "韦伯", "话语", "权力"]   # 2 字组：trigram 结构性不可匹配，单独记录

# 自动补足到 20 条：从 concepts 文件名取 3-8 字纯 CJK 词，gold>=2 才入选
import re
cjk = re.compile(r"[\u4e00-\u9fff]{3,8}")
cand_terms = []
for dom in DOMAINS:
    root = os.path.join(KB, dom)
    if not os.path.isdir(root):
        continue
    for dirpath, _d, files in os.walk(root):
        for fn in files:
            if fn.endswith(".md") and "concept" in dirpath.replace(os.sep, "/"):
                for m in cjk.findall(fn[:-3]):
                    cand_terms.append(m)
seen = set(MAIN)
for t in cand_terms:
    if len(MAIN) >= 20:
        break
    if t in seen:
        continue
    if any(t in body for _r, _ti, body in docs):
        n_gold = sum(1 for _r, _ti, body in docs if t in body)
        if n_gold >= 2:
            MAIN.append(t)
            seen.add(t)
print("主组查询 %d 条: %s" % (len(MAIN), MAIN))

def gold_set(q):
    return {rel for rel, _ti, body in docs if q in body}

def top5(table, q):
    try:
        rows = conn.execute(
            'SELECT path FROM %s WHERE %s MATCH ? ORDER BY rank LIMIT 5' % (table, table),
            ('"%s"' % q,)).fetchall()
        return [r[0] for r in rows]
    except Exception as e:
        return ["ERR:" + str(e)[:60]]

def n_match(table, q):
    try:
        return conn.execute(
            'SELECT count(*) FROM %s WHERE %s MATCH ?' % (table, table),
            ('"%s"' % q,)).fetchone()[0]
    except Exception as e:
        return -1

results = []
for group, queries in (("main", MAIN), ("short2char", SHORT)):
    for q in queries:
        gold = gold_set(q)
        row = {"group": group, "query": q, "n_gold": len(gold)}
        for tok, table in (("unicode61", "fts_u"), ("trigram", "fts_t")):
            t5 = top5(table, q)
            nm = n_match(table, q)
            inter = len(set(t5) & gold)
            row[tok] = {"n_match": nm, "hit5": 1 if inter else 0,
                        "recall5": round(inter / len(gold), 4) if gold else None,
                        "mrr5": next((1.0 / (i + 1) for i, p in enumerate(t5) if p in gold), 0.0),
                        "top5": t5[:5]}
        results.append(row)

def avg(group, tok, key):
    vals = [r[tok][key] for r in results if r["group"] == group and r[tok][key] is not None]
    return round(sum(vals) / len(vals), 4) if vals else None

summary = {
    "main_hit5": {"unicode61": avg("main", "unicode61", "hit5"), "trigram": avg("main", "trigram", "hit5")},
    "main_recall5": {"unicode61": avg("main", "unicode61", "recall5"), "trigram": avg("main", "trigram", "recall5")},
    "main_mrr5": {"unicode61": avg("main", "unicode61", "mrr5"), "trigram": avg("main", "trigram", "mrr5")},
    "short2char_hit5": {"unicode61": avg("short2char", "unicode61", "hit5"), "trigram": avg("short2char", "trigram", "hit5")},
}
if not docs:
    print("语料为空：%s 未挂载（可用 TF_DCA_KB 指定）。fts_compare 需要宿主的 KB 语料，"
          "不在公开仓内，本脚本不写报告（exit 2）。" % KB)
    sys.exit(2)
report = {
    "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
    "task": "Hermes 评审第 2 条：中文 FTS5 分词器对照",
    "corpus": {"root": KB, "domains": domain_stats, "n_docs": len(docs),
               "build_seconds": round(time.time() - t0, 1), "sqlite": sqlite3.sqlite_version},
    "tokenizer_probe": probe,
    "probe_finding": "unicode61 对 CJK 连续段产出整段单 token：任何子串查询（含精确 4 字子串）命中 0——不是『按字切』，是『整段不切』，BM25 对中文完全失效。trigram 命中 >=3 字精确子串；<3 字查询结构性不可匹配（无 3-gram 可生成）。",
    "summary": summary,
    "queries": results,
    "verdict": None,
    "caveats": [
        "金标准=子串包含（理想相关代理）；trigram 对 >=3 字子串查询理论上全命中，排序由 BM25 决定",
        "unicode61 若查『整段 run 的精确全串』可命中，但真实查询不会这样构造",
        "trigram 索引体积约为原文 3 倍 token 化，建库耗时见 corpus.build_seconds",
        "社会学域 0 文档但 gate_shadow 引用过 rag:kb:社会学/... ——索引源快照与现盘不一致，另案查",
    ],
}
main_hit_u = summary["main_hit5"]["unicode61"] or 0
main_hit_t = summary["main_hit5"]["trigram"] or 0
report["verdict"] = ("trigram 明显高于 unicode61（hit5 %.2f vs %.2f）" % (main_hit_t, main_hit_u)
                     if main_hit_t > main_hit_u else "未观察到明显差异，需复核查询集")
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fts_report.json"), "w", encoding="utf-8") as f:
    json.dump(report, f, ensure_ascii=False, indent=1)

print("\n== 汇总 ==", json.dumps(summary, ensure_ascii=False))
print("判定:", report["verdict"])
print("\nq | gold | u61(hit/recall/match) | tri(hit/recall/match)")
for r in results:
    print("%-8s %4d | %d/%s/%d | %d/%s/%d" % (
        r["query"], r["n_gold"],
        r["unicode61"]["hit5"], r["unicode61"]["recall5"], r["unicode61"]["n_match"],
        r["trigram"]["hit5"], r["trigram"]["recall5"], r["trigram"]["n_match"]))
