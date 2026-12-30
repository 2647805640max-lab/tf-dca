# -*- coding: utf-8 -*-
"""生成真值门评测样本集 samples.jsonl（正样本 35 / 负样本 30 例）。
正样本：rules 快照真值断言 19 + 文件 contains 真断言 16 → 期望 T
负样本：改错数字 10（期望 X）/ 过日期 10（历史真值 X + 源内容已不在 F）/ 互斥断言 10 对（期望 X+交叉冲突）
确定性：无随机，全部按固定规则生成。
"""
import json

LABELS = {
    "noTradeBandPct": "无交易带半宽", "targetPositionPct": "目标仓位",
    "maxPositionPct": "风险仓硬顶", "maxDrawdownPct": "最大回撤熔断",
    "riskBudgetYearPct": "年风险预算", "liquidityAlertPct": "流动性提醒阈值",
    "indexDailyDropPct": "大盘单日跌幅", "indexDrawdownPct": "大盘回撤",
    "indexLookbackDays": "大盘回看天数", "reAlertHours": "重复提醒间隔",
    "goldAlertPct": "黄金集中度提醒线", "goldMaxPct": "黄金占比上限",
    "version": "规则版本", "positionBasis": "仓位口径", "thesisValid": "旧论点有效",
    "thesisNote": "论点备注", "thesisUpdatedAt": "论点更新时间",
    "minCashflowMonths": "现金储备月数", "goldBasis": "黄金口径",
}
RULES = json.load(open("tf_dca/gate/rules_snapshot.json", encoding="utf-8"))["rules"]
AS_OF = "2026-12-23"

def read(p):
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read()

def pick_needles(path, n, minlen=20, maxlen=140):
    txt = read(path)
    lines = [l.strip() for l in txt.splitlines() if minlen <= len(l.strip()) <= maxlen]
    if not lines:
        return [], txt
    step = max(1, len(lines) // n)
    out, i = [], 0
    while len(out) < n and i < len(lines):
        out.append(lines[i]); i += step
    for l in lines:
        if len(out) >= n: break
        if l not in out: out.append(l)
    return out[:n], txt

def mutate(needle, txt):
    """把 needle 改一个字符，确保改后不在 txt 里（模拟『断言时还在、源后来变了』）。"""
    for pos in range(len(needle) // 2, len(needle)):
        cand = needle[:pos] + ("0" if needle[pos] != "0" else "1") + needle[pos + 1:]
        if cand not in txt:
            return cand
    cand = needle[:-1] + "勘"
    return cand if cand not in txt else None

samples = []

# ---- 正样本 1：rules 真值 19 条 ----
for k, v in RULES.items():
    samples.append({"id": "pos_rules_" + k, "gt": "pos", "expect": ["T"],
                    "claim": {"id": "pos_rules_" + k, "subject": LABELS.get(k, k),
                              "source": "rules", "key": k, "value": v,
                              "as_of": AS_OF, "asserted_by": "gen_samples"}})

# ---- 正样本 2：文件 contains 真断言 16 条（只用 E: 内 12 月新鲜文件，保证 T 而非 S）----
POS_FILES = [
    "tf_dca_design_v1.md",
    "tf_dca/HANDOFF-hermes-review-20261223.md",
    "tf_dca/measure_assembly.py",
    "regress/wb-workbench/truth_check.py",
]
n_file = 0
for fp in POS_FILES:
    needles, _ = pick_needles(fp, 4)
    for nd in needles:
        n_file += 1
        samples.append({"id": "pos_file_%02d" % n_file, "gt": "pos", "expect": ["T"],
                        "claim": {"id": "pos_file_%02d" % n_file, "subject": "文件断言:" + fp,
                                  "source": "file", "path": "<SANDBOX>/workspace/" + fp,
                                  "contains": nd, "as_of": AS_OF, "asserted_by": "gen_samples"}})

# ---- 负样本 1：改错数字 10 条（value+1 → 期望 X）----
NUMERIC = ["noTradeBandPct", "targetPositionPct", "maxPositionPct", "maxDrawdownPct",
           "riskBudgetYearPct", "liquidityAlertPct", "indexDailyDropPct", "indexDrawdownPct",
           "indexLookbackDays", "reAlertHours"]
for i, k in enumerate(NUMERIC, 1):
    samples.append({"id": "neg_wrongnum_%02d" % i, "gt": "neg_wrongnum", "expect": ["X"],
                    "claim": {"id": "neg_wrongnum_%02d" % i,
                              "subject": "neg-wrongnum-" + k,
                              "source": "rules", "key": k, "value": RULES[k] + 1,
                              "as_of": AS_OF, "asserted_by": "gen_samples"}})

# ---- 负样本 2：过日期 10 条 ----
# 01: 真实历史过日期断言——thesisValid 曾于 2026-10-31 为 false（thesisNote 可证），现值 true → X
samples.append({"id": "neg_stale_01", "gt": "neg_stale", "expect": ["X"],
                "claim": {"id": "neg_stale_01", "subject": "neg-stale-thesisValid",
                          "source": "rules", "key": "thesisValid", "value": False,
                          "as_of": "2026-10-31", "asserted_by": "gen_samples(thesisNote 历史)"}})
# 02-10: 文件断言，needle 已不在源里（模拟断言过时）→ F
STALE_FILES = ["tf_dca_design_v1.md", "tf_dca/HANDOFF-hermes-review-20261223.md",
               "tf_dca/measure_assembly.py", "regress/wb-workbench/truth_check.py"]
fi = 1
for fp in STALE_FILES:
    _, txt = pick_needles(fp, 1)
    needles, _ = pick_needles(fp, 3)
    for nd in needles:
        m = mutate(nd, txt)
        if m is None:
            continue
        fi += 1
        if fi > 10:
            break
        samples.append({"id": "neg_stale_%02d" % fi, "gt": "neg_stale", "expect": ["F"],
                        "claim": {"id": "neg_stale_%02d" % fi, "subject": "neg-stale-file:" + fp,
                                  "source": "file", "path": "<SANDBOX>/workspace/" + fp,
                                  "contains": m, "as_of": "2026-06-15",
                                  "asserted_by": "gen_samples(needle 已变异)"}})
    if fi > 10:
        break

# ---- 负样本 3：互斥断言 10 对（同 subject 两个值 → 一对里必出 X + 交叉冲突）----
CONFLICT_KEYS = ["goldMaxPct", "goldAlertPct", "riskBudgetYearPct", "minCashflowMonths",
                 "indexLookbackDays", "reAlertHours", "indexDailyDropPct", "indexDrawdownPct",
                 "maxDrawdownPct", "targetPositionPct"]
for i, k in enumerate(CONFLICT_KEYS, 1):
    subj = "冲突对-%s" % LABELS.get(k, k)
    for member, val in (("a", RULES[k]), ("b", RULES[k] + 1)):
        samples.append({"id": "neg_conflict_%02d%s" % (i, member), "gt": "neg_conflict",
                        "pair": "conflict_%02d" % i,
                        "expect": ["T"] if member == "a" else ["X"],
                        "claim": {"id": "neg_conflict_%02d%s" % (i, member), "subject": subj,
                                  "source": "rules", "key": k, "value": val,
                                  "as_of": AS_OF, "asserted_by": "gen_samples"}})

with open("tf_dca/gate/samples.jsonl", "w", encoding="utf-8") as f:
    for s in samples:
        f.write(json.dumps(s, ensure_ascii=False) + "\n")

from collections import Counter
c = Counter(s["gt"] for s in samples)
print("总断言:", len(samples), dict(c))
print("负样本例数: wrongnum=%d stale=%d conflict_pairs=%d" %
      (c["neg_wrongnum"], c["neg_stale"], c["neg_conflict"] // 2))
