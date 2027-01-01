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

## 五 前缀缓存（2026-12-31 23:37 用户指示记录 · 待修，与本文档同批修复）

- 问题：每轮请求的固定前缀（自我认知区 + 工具目录 + TF-DCA resident 段，数 K token 量级）没有跨轮复用，每轮全量 prefill；槽位被插队时前缀缓存清零。
- 证据：
  - `E:\pi-sandbox\workspace\regress\wb_pcapi\HANDOFF-20261213-思考下发与上下文接力.md:11`：「单槽被其他请求插队后**前缀缓存清零**，每轮全量重算」——缓存存在但保不住。
  - memcore 2026-12-04：RAM 里有 engram 缓存页（缓存机制存在，保留/命中策略不明）。
  - 本文档 §一.3：tf-dca 自产 ≈4.45k token/轮（占 4.4%），其中 resident 1785 token——resident 段是天然稳定前缀候选。
- 与 TF-DCA 的关系：上下文编译器决定每轮 context 的排布；resident 段顺序固定住，引擎侧前缀缓存才能跨轮命中。用户判断：此事归 TF-DCA 侧一起修（2026-12-31）。
- 做法（方向，未实施）：
  1. 查 strata 的 slot/prefix 缓存保留行为：插队后是否清零、能否配置保留；
  2. TF-DCA 侧把 resident 段顺序冻结（静态前缀在前、动态内容在后），给引擎一个可命中的稳定前缀；
  3. `strata bench` 测固定前缀 prefill（基线→改后），**交替 3 reps**（2026-12-04 教训：单次 bench 有 73% 噪声）；
  4. 评估 engram 缓存页的保留策略是否可延长。
- 验收判据：同一固定前缀连续两轮，第二轮 prefill 显著低于第一轮（基线测完定具体比例）；test_standalone 等既有回归不掉。
- **关联约束（用户决定 2026-12-31）：KV 量化不能动**（当前 int8）。前缀缓存方案只动缓存保留/排布，不改 KV 量化档位。

## 六 修复记录（2027-01-01，lead）

**状态：§一–§三 的 1–5 与 §五 已实施；本机宿主已重启生效。**

### 代码
- `regions.py`
  - `_sharp_query(q, lib, k=8)`：jieba 分词后按 kb 倒排的 IDF 取 top-k 拼查询（失败回退原查询）。
  - `_kb_wanted(q, public)`：`tool_router.route(log=False)` 已有非知识型任务选择且不含 `search_notes` → 跳过 kb（空选择/路由异常保守查 kb）。
  - `recall_candidates`：kb 命中后按 `idf_ratio >= recall_min_idf_ratio(0.5)` 过滤；kb 搜索走 `_call_with_timeout`（剩余 deadline，超时丢弃该源不阻塞）；缓存 key 含新开关。
  - 前缀：`self_awareness` 只保留日期（天粒度）；`dynamic_tail()` 给 L3 末尾的精确时点；`build_resident` 支持 `regions.render_order`（静态在前：self_awareness→knowledge→user_profile→workspace）。
- `tf_dca_core/context_config.py` 默认值补：`scoring.relevance_scale=300`、`render_order`、`recall_sharp_query/query_topk/min_idf_ratio/skip_other_intent`。
- 宿主侧（wb_pcapi，非本仓）：`context_manager.py` 的 `_norm_relevance(raw, scale)` 可配（yaml `scoring.relevance_scale: 300`）、`assemble_l3` 按 `render_order` 渲染并在 L3 末尾追加动态时点；`context_regions.py` 透出 `dynamic_tail()`；`config/context.yaml` 加对应键。**KV 量化未动（仍 int8）；slot 数未动（仍单槽）。**

### 验收实测（2027-01-01，暖进程，真实 kb）

| 项 | 修复前 | 修复后 |
|---|---|---|
| q1「接着写提示词吧，你有什么想法吗」 | kb 3 条全无关；recall ~0.28–0.6s | **kb 0 条**；recall **10.8 ms** |
| q2（做题/换装提示词） | kb 2 条无关 | **kb 0 条**；12.1 ms |
| q3（评价某张图） | kb 3 条无关 | **kb 0 条**；15.4 ms |
| 正向「福柯 规训 全景敞视」 | Top1 全景敞视主义.md raw 171.324 | Top1 **全景敞视主义.md raw 171.324**（idf 1.0） |

- 三条查询的 `recall_candidates` 仍返回 workspace 的 handoff 命中（各 2 条，同会话），属 handoff 源、非 kb；本文 §一 统计的 8 条 kb 噪声已为 0。
- 新单测 `tests/test_recall_runtime.py` 10/10；`test_standalone.py` 61/61；`run_robustness` 13/13；`hermes_func` 22/22；宿主 `_test_context_v1.py` 119 pass / 0 fail。

### 前缀缓存实测（真实 Strata 引擎，3 轮交替）

- 修复后两次真实 `build_turn`（不同用户句）L3 的公共前缀 **4316 字符**（约 2081 token 估算；引擎计数 2318 token）。
- 用该真实 resident 前缀做两轮连续对话（第 2 轮带第 1 轮 assistant 回复）：3 reps 冷 prefill 平均 **2449.9 ms** → 暖 **289.1 ms**（**11.8%**），`cache_n=2318/2342` 全部命中。
- 对照（把精确时间戳放回 system 开头、每轮变一秒）：冷 2271.5 ms → 暖 2033.1 ms（**89.5%**），`cache_n=0`。→ 根因（秒级时间戳在稳定前缀最前）与修法均被实测确认。
- 限制：单槽；其它请求插队仍会替换缓存（Strata slot 行为，未改配置）；pi 整条提示词 L1/L2 未单独复测。

## 七 更正与补充（2027-01-01 15:35）：pi 实际链路里重复的是「每轮新 user 消息里的 L3」

**先更正 §六 的一条**：§六 的“秒级时间戳 → 前缀失效 → 暖 prefill 89.5%”只在把 resident 放进
**system 开头**的合成 bench 里成立。查实际 pi 链路后，`wb_api._prep_rotation` 把 L3 放进
`params["_handoff"]`，`pi_engine` 再把 `handoff` 放在 `-p` 的**用户消息**里：

    prompt = handoff(L3+结构化接力) + "\n\n【本次指令】\n" + user_text

pi 会话把整条含 L3 的 user 消息存进历史，下一轮请求 = 上轮全部消息（含旧 L3）+ 上轮
assistant 回复 + **本轮新 L3**。因此：

- Strata 的前缀复用**已命中历史**：真实两轮 pi（旧式秒级时间戳 L3）实测 turn1 prompt=2804
  reused=0 → turn2 prompt=6809 **reused=4015**（=上轮 prompt+回复），只新 prefill 本轮
  L3 的 2794 token；换成无时间戳 L3 同样是 reused=3238/6023。→ 时间戳修复对 pi 路径的
  **历史复用没有影响**（对把 resident 放 system 的消费者仍有意义）。
- 真正的重复开销：**self_awareness+工具目录+resident 的约 2.5k token 在每轮新 L3 里重发一遍**，
  prefix cache 覆盖不到（它位于历史末尾的新消息，不是旧前缀），还会随 pi session 历史累积。
  生产 pi 会话 `wb-1954d63fb43e-r7.jsonl`：10/10 条 user 消息都含完整 L3；L3 合计约
  **25,199 token（均值 2,519/轮）**，四个常驻区各重复 10 次；会话上下文约 98k → 其中约 26%
  是重复的 L3。

### 修法（已实施）：pi 会话段内「首轮全量 L3 + 后续只发变化块」

- `wb_api.py` 新增 `_l3_blocks/_l3_delta/_l3_snap_load/_l3_snap_save/_pi_session_present`；
  `_prep_rotation` 组装 `_handoff` 时：
  - pi 段首轮（无快照 / ctx=0 / 换段 / pi 会话文件不在 / ctx 较上次缩水 >20% 视为压缩）→ 发完整 L3；
  - 之后每轮只发与上次不同的区（快照 `state/context/l3_snap/<pi_sid>.json`），并在 delta 头写明
    “未变区沿用本段首轮，同名区覆盖旧值”。首次即完整 L3 仍在 pi 历史里。
  - 回滚开关：`config/context.yaml → regions.l3_delta_inject: false`（默认 true）。
- **真实 pi 两轮实测**（同 session，--no-tools，2.8k L3）：
  - 每轮全量：turn2 prompt=6809 reused=4015 **read=2794** prompt_ms=2635，decode 63.7 tok/s；
  - delta：turn1 prompt=2788 read=2788；turn2 prompt=4031 reused=3526 **read=505**
    prompt_ms=953，decode 68.1 tok/s。
  → 每轮新 prefill **2794→505 token（−82%）**、prefill 时间 **2635→953 ms**；
  decode 吐字速度不受影响（64.5→68.1，属噪声范围）。

### 限制
- 只测 2 轮短会话；长会话/多次工具调用/pi 自动压缩（`compaction`）下的回退路径需线上继续观察。
- 旧轮召回在历史里仍保留（不再重发）；本轮无召回时不会显式通知“撤销旧召回”。
- 需重启 `wb_api` 加载新代码后生效。

## 八 三项追加实测（2027-01-01 15:39–15:47，真实 pi + 真实 qwen4）

### 1) 长会话 10 轮（真实 `_prep_rotation` + pi，--no-tools，同一 session）

- 第 1 轮 handoff=6136 字符（全量 L3）；第 2–10 轮全部走 delta（1409–2027 字符），无一轮回退全量；10/10 rc=0。
- 引擎逐轮：prompt **3567→15032**（历史累积），`reused` **0→13849**，每轮新 `read` 仅 **750–1196** token；
  `prompt_ms` **1.1–1.5 s**；decode **56–78 tok/s**；末轮上下文 15,089 token。
- 若不使用 delta，每轮需多预填 ~2.5k 固定 resident（按 9 轮计约 22k token 的历史膨胀）。

### 2) 多工具轮（真实 tf-dca MCP：tf_context / tf_truth_check；3 个用户轮）

- turn1 全量 L3（5716 字符），模型执行 **13 次工具调用**（tf_context / tf_truth_check），共 8 个模型请求；
  其中 7 个 `reused>0`（如 9327/9713、8508/9085），1 个请求（turn1 最后一个，prompt=4032）
  `reused=0`，原因未隔离（可能单槽被其它请求打断或 pi 重写历史，待线上观察）。
- turn2 delta 811 字符、2 次工具调用、2 个模型请求全部 reuse（11866/12202、11147/11188）；
  turn3 delta 1923 字符、无工具、1 个请求 reuse 12804/13979。→ 工具结果追加与轮间复用正常。

### 3) pi 自动压缩回退（小上下文窗口模拟，`contextWindow=8192`、reserve=1200、keep=2000）

- 为避免真把 131k 上下文跑满，只在测试 agent-dir 把 contextWindow 调小以触发真实 pi compaction；
  第 6 轮 pi 输出 `compaction_start` / `compaction_end`；第 7 轮 `_prep_rotation` **回退为全量 L3**
  （6111 字符，非 delta），验证了“压缩后必须重发首轮 L3”。
- 为可靠识别压缩，`pi_engine` 现在捕获 `compaction_start/compaction_end`，`done` 事件带
  `compacted`；`wb_api` 存在 pi 状态里；下一轮强制全量并清 flag（另保留 ctx 缩水 >20% 的兜底）。
- 该小窗测试里压缩后连续轮会反复触发压缩（8192 装不下全量 L3+摘要+历史），真实 131k 窗口不会这么极端；
  线上真实压缩后的稳定性仍需长会话观察。
