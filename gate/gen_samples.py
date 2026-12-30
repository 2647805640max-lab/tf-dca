# -*- coding: utf-8 -*-
"""生成真值门评测样本集 samples.jsonl（正样本 35 / 负样本 30 例）。

2026-12-31 重写（清理过期数据）：
  · 数据域改为中性的服务运维阈值（gate/rules_snapshot.json）+ 仓内 fixture，
    不再引用任何个人持仓/投资规则，避免评测被单一领域过拟合。
  · 所有文件路径用 <TF_DCA> 占位符（truth_check.expand_path 解析到仓库根），
    在任意 checkout 都可复现，文件缺失的跳过数应为 0。
  · 结构不变：正样本 19 rules + 16 file；负样本 10 wrongnum / 10 stale / 10 冲突对。
  · 确定性：无随机、无时间依赖（AS_OF 写死，配合 eval_gate --as-of 回放）。
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
TF = os.path.dirname(HERE)

LABELS = {
    "sessionTimeoutMin": "会话超时分钟", "maxConcurrentJobs": "并发任务上限",
    "retryLimit": "重试次数上限", "backoffSeconds": "退避秒数",
    "logRetentionDays": "日志保留天数", "healthIntervalSec": "健康检查间隔秒",
    "alertThresholdPct": "告警阈值百分比", "diskWarningPct": "磁盘告警百分比",
    "diskCriticalPct": "磁盘严重百分比", "watchdogFailLimit": "看护失败次数上限",
    "maxDailyRestarts": "每日重启上限", "batchSize": "批处理大小",
    "queueHighWater": "队列高水位", "prefetchCount": "预取条数",
    "keepAliveSec": "保活秒数", "minReplicas": "最小副本数",
    "version": "规则版本", "policy": "策略标识", "supervised": "是否托管运行",
}

RULES = json.load(open(os.path.join(HERE, "rules_snapshot.json"), encoding="utf-8"))["rules"]
AS_OF = "2026-12-31"

# 10 个数值键用于「改错数字」负样本
NUMERIC = ["sessionTimeoutMin", "maxConcurrentJobs", "retryLimit", "backoffSeconds",
           "logRetentionDays", "healthIntervalSec", "alertThresholdPct", "diskWarningPct",
           "diskCriticalPct", "watchdogFailLimit"]

# 10 个键用于「互斥断言」冲突对
CONFLICT_KEYS = ["alertThresholdPct", "diskWarningPct", "diskCriticalPct", "watchdogFailLimit",
                 "maxDailyRestarts", "batchSize", "queueHighWater", "prefetchCount",
                 "keepAliveSec", "minReplicas"]

FIXTURES = ["assertions/fixtures/f1.md", "assertions/fixtures/f2.md",
            "assertions/fixtures/f3.md", "assertions/fixtures/f4.md"]


def body_lines(rel):
    """取 fixture 的正文行（去掉 markdown 标题与空行），确定性顺序。"""
    p = os.path.join(TF, rel)
    out = []
    with open(p, encoding="utf-8") as f:
        for ln in f.read().splitlines():
            s = ln.strip()
            if not s or s.startswith("#"):
                continue
            out.append(s)
    return out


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

# ---- 正样本 2：文件 contains 真断言 16 条（仓内 fixture，4 文件 × 4 行）----
n_file = 0
for rel in FIXTURES:
    for nd in body_lines(rel)[:4]:
        n_file += 1
        samples.append({"id": "pos_file_%02d" % n_file, "gt": "pos", "expect": ["T"],
                        "claim": {"id": "pos_file_%02d" % n_file,
                                  "subject": "文件断言:" + rel,
                                  "source": "file", "path": "<TF_DCA>/" + rel,
                                  "contains": nd, "as_of": AS_OF,
                                  "asserted_by": "gen_samples"}})

# ---- 负样本 1：改错数字 10 条（value+1 → 期望 X）----
for i, k in enumerate(NUMERIC, 1):
    samples.append({"id": "neg_wrongnum_%02d" % i, "gt": "neg_wrongnum", "expect": ["X"],
                    "claim": {"id": "neg_wrongnum_%02d" % i,
                              "subject": "neg-wrongnum-" + k,
                              "source": "rules", "key": k, "value": RULES[k] + 1,
                              "as_of": AS_OF, "asserted_by": "gen_samples"}})

# ---- 负样本 2：过日期 10 条（needle 已不在源里 → F）----
fi = 0
for rel in FIXTURES:
    lines = body_lines(rel)
    txt = open(os.path.join(TF, rel), encoding="utf-8").read()
    for nd in lines[:3]:
        if fi >= 10:
            break
        m = mutate(nd, txt)
        if m is None:
            continue
        fi += 1
        samples.append({"id": "neg_stale_%02d" % fi, "gt": "neg_stale", "expect": ["F"],
                        "claim": {"id": "neg_stale_%02d" % fi,
                                  "subject": "neg-stale-file:" + rel,
                                  "source": "file", "path": "<TF_DCA>/" + rel,
                                  "contains": m, "as_of": "2026-06-15",
                                  "asserted_by": "gen_samples(needle 已变异)"}})

# ---- 负样本 3：互斥断言 10 对（同 subject 两个值 → 一对里必出 X + 交叉冲突）----
for i, k in enumerate(CONFLICT_KEYS, 1):
    subj = "冲突对-%s" % LABELS.get(k, k)
    for member, val in (("a", RULES[k]), ("b", RULES[k] + 1)):
        samples.append({"id": "neg_conflict_%02d%s" % (i, member), "gt": "neg_conflict",
                        "pair": "conflict_%02d" % i,
                        "expect": ["T"] if member == "a" else ["X"],
                        "claim": {"id": "neg_conflict_%02d%s" % (i, member), "subject": subj,
                                  "source": "rules", "key": k, "value": val,
                                  "as_of": AS_OF, "asserted_by": "gen_samples"}})

with open(os.path.join(HERE, "samples.jsonl"), "w", encoding="utf-8") as f:
    for s in samples:
        f.write(json.dumps(s, ensure_ascii=False) + "\n")

from collections import Counter
c = Counter(s["gt"] for s in samples)
print("总断言:", len(samples), dict(c))
