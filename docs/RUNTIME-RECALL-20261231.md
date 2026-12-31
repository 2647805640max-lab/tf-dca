# 运行期观察：召回质量 / 上下文 / 速度（2026-12-31 实测，未修）

- 观察对象：本地 agent 一个真实长会话（sid `1954d63fb43e`，任务＝给图像生成写提示词），
  当日三轮 `turn_prepare`：16:47 / 17:12 / 18:41；历史 25 条，上下文 ~100k tokens。
- 数据来源：宿主机 `state/context/{metrics.jsonl, gate_shadow.jsonl, snapshot.json}`（快照 18:48）。
- 结论一句话：**速度慢和召回杂是同一个根因——把整句用户输入当成检索查询。**

## 一 实测数字

### 1 速度（build 三段之内 90% 在 recall）

| 轮 | build_ms | recall_ms | recall 占比 | recall_n |
|---|---:|---:|---:|---:|
| 16:47 | 686 | 626 | 91% | 3 |
| 17:12 | 1287 | 1137 | 88% | 2 |
| 18:41 | 2460 | 2362 | 96% | 3 |

- 其余分段合计 < 120 ms：`resident` 41–130、`annotate` 1.6–16.2、`route` 10–19、
  `assemble` 1.5–5.3、`ledger` ≤1、`gate_log` ≤2、`import` 0–11。
- 该会话 42 轮历史 p50 **11,373 ms** / max 33,603 ms（SQL 侧聚合落地前的旧行）；
  今日三轮已回落到 0.69–2.46 s。
- `config/context.yaml` 的 `recall_timeout_ms: 1500` **不是硬上限**：实测单轮 2362 ms 仍照常返回，
  因为 deadline 只在「源之间」检查，单次 `rag_index.search` 内部不可中断。

### 2 召回质量（当前为纯噪声）

- 三轮共召回 8 条（3+2+3），**全部来自 kb**，人工判定 **0/8 与当轮任务相关**：
  命中的都是叙事类书摘（哲学 / 政治经济学 / 社会学）。
- 8/8 被标 `summary_pointer`「可用」（阈值 score ≥ 0.55），实测 score **0.602–0.725**；
  状态 8/8 `U_UNCOVERED`，无一条 T/S。
- 为什么「可用」：`_norm_relevance = log1p(raw) / log1p(120)`，**raw 只要 33–37 就拿到 0.76**；
  分母 120 太低（正向查询 raw 171 照样打满 1.0），把 0.76–1.0 挤成一片；
  score 其余部分由 `source 0.30×1.0` + time + truth 抬起来，与相关性几乎无关。
- 为什么召回到：查询是**整句用户消息（19 个 jieba 词）**，`need_n ≥ 2` 命中即入候选；
  这 8 条实测 `idf_ratio` **0.25–0.26**、`matched_n` **7–9 / 19**（全是高频词命中）。
- 全库当日 17 轮 37 条召回：**100% kb · 100% summary_pointer · 0 条 T/S**，
  与既有 `u_rate = 1.0`（1129 条全 U）一致。

### 3 上下文（tf-dca 自己很小，大头是对话历史）

- 预算三层全达标：`l1 1028 / l2 1088 / l3 2334`（l3 = resident 1785 + recall 549），budget_ok 全 true。
- 整轮 `context_tokens` **100,247** → tf-dca 自产 ≈ 4.45k，占 **4.4%**；其余是 25 条历史。
  recall 段只占 344–549 tokens。
- headroom 22,660；最紧一轮 `actual_ctx_last_turn` 110,814（headroom 1,838，昨日 17:56 触发 rotation）；
  今日三轮 rotation=false、`constraint_loss_rate = 0`。
- guard：tools 2509、single_exceeded 395、externalized 467、turn_limit_hit 72、
  raw 3.90M → delivered 2.38M、max_turn_tool_tokens 24,304。

## 二 根因复现（宿主机 `python`，`rag_index.search("kb", q, top=3)`）

| 查询 | 耗时 | raw | idf_ratio | matched |
|---|---:|---:|---:|---:|
| 整句（19 词） | 1.4–3.6 s | 37.26 | 0.25 | 7/19 |
| 只留 3 个关键词 | **0.03 s** | 37.82 | 0.51 | 1/2 |
| 正向对照「福柯 规训 全景敞视」 | 0.08 s | 171.32 | 1.00 | 4/4 |

同一份语料、同一条语义意图：**整句 → 3 词，耗时差 100 倍以上，idf_ratio 从 0.25 回到 0.51**。
低 idf 常见词既拖慢查询（要扫它们的 postings），又把相关性分数摊平。

## 三 建议修法（按性价比排序，未实施）

1. **查询归一化**：jieba 分词后取 idf 最高的 k 个词（如 k=8）拼查询。
   实测同一查询 3.6 s → 0.03 s。
2. **相关性门**：候选进池前加 `min_idf_ratio ≥ 0.5`（或 matched_n / 词数比例门）；
   当前只有 `need_n ≥ 2`，长句必然满足，等于没有门。
3. **重定标 `_norm_relevance`**：常数 120 换成按查询 raw 分位或随语料规模缩放的常量，
   否则 0.76–1.0 区间无区分度。
4. **`recall_timeout_ms` 变硬上限**：查询前按预算截断 token 数；或把 search 丢进可弃线程
   （同 `truth_gate` 超时丢池的做法），超时返回已得部分。
5. 可选：非知识型任务跳过 kb 召回（用 route 的域判断），省掉每轮 ~500 词无关书摘。

**验收判据**（改完用同批输入复测）：
- 同三条真实查询召回 **0 条无关**，`recall_ms < 300`；
- 正向查询「福柯 规训 全景敞视」仍 Top1 = `哲学/concepts/全景敞视主义.md`、score ≈ 171；
- `test_standalone` 61/61、`run_robustness` 13/13、`hermes_func` 22/22 不掉。

## 四 复算命令

```bash
# 分段与占比
python - <<'EOF'
import json, statistics as st
rows=[json.loads(l) for l in open('state/context/metrics.jsonl',encoding='utf-8') if l.strip()]
tp=[r for r in rows if r.get('event')=='turn_prepare' and r.get('sid')=='1954d63fb43e']
for r in tp[-3:]:
    s=r.get('build_seg') or {}
    print(r['ts'], r['build_ms'], s.get('recall'), round(100*s.get('recall',0)/r['build_ms']))
EOF

# 召回条目与分数（今天的）
python - <<'EOF'
import json
for l in open('state/context/gate_shadow.jsonl',encoding='utf-8'):
    r=json.loads(l)
    if r['ts'].startswith('2026-12-31') and r.get('items'):
        for i in r['items']: print(r['ts'], i['score'], i['bucket'], i['id'][:80])
EOF

# 根因复现（整句 vs 3 词）
python -c "import time,rag_index;q='<整句>';t=time.time();h=rag_index.search('kb',q,top=3);print(round(time.time()-t,2),[(x['score'],x['idf_ratio'],x['matched_n'],x['of_n']) for x in h])"
```
