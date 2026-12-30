# 应答表：HANDOFF-hermes-review-20261223.md（9 条）

评审人：Hermes ｜ 应答：pi ｜ 日期：2026-12-23 ｜ 总判定：**9 条全接受；P0 三条已完成并过验收判据**

| # | 条目 | 判定 | 理由 / 证据 | 改完在哪 |
|---|------|------|------------|---------|
| 1 | 真值门无判别力 | **接·已完成** | 复现根因：线上候选全是「新鲜+指针存在+叙事类」，truth_gate.py:275-278 弱命题化路径只能给 U_UNCOVERED——是**接线缺口不是门坏**。建 75 断言样本集（35 正/30 负：改错数字 10+过日期 10+互斥 10 对），复用 regress/wb-workbench 镜像跑混淆矩阵：neg_recall=1.0（≥0.9 ✓）、pos_T=35/35（>0 ✓）、u_rate=0.0（<0.9 ✓）、期望外 0 条 → **PASS**；t_rate/sx_rate/f_rate 已写进 assembly_log（GATE-EVAL-20261223）。遗留：线上召回绑定断言属 wb-workbench 敏感根改动，方案见报告 finding | tf_dca/gate/{samples.jsonl, gen_samples.py, eval_gate.py, gate_eval_report.json, rules_snapshot.json, PROVENANCE.json} + tf_dca/assembly_log.jsonl |
| 2 | 中文 FTS5 换 trigram | **接·已完成** | 实测比评审预判更糟：unicode61 对 CJK 连续段产出**整段单 token**，子串查询（含精确 4 字）命中 0——「BM25 无意义」实为「零召回」。20 条中文查询对照：hit@5 trigram **1.00** vs unicode61 0.80；recall@5 0.32 vs 0.18；MRR 1.0 vs 0.8；trigram n_match 全量覆盖金标。**限制如实记录**：trigram <3 字结构性不可匹配（2 字组 0 命中，unicode61 反而能整段匹配）→ 换 trigram 后 2 字查询需辅助机制 | tf_dca/{fts_compare.py, fts_report.json} |
| 3 | assertion 缺过期机制 | **接·已完成** | revalidate_at + 源 hash/行号/needle 漂移检测 → U_STALE（**不删行**）。注入 3 条源变更断言 **3/3 标 U_STALE**（as-003 关键例：needle 仍在、gate=T，但 hash 漂移 → U_STALE 优先）；另捕获 1 条真实漂移（claims.jsonl 第 7 行 ARCHITECTURE.md 已不存在）；到期重核路径已演示（as-004 通过后顺延至 2027-01-22）。audit 全记录 | tf_dca/{assertion_patrol.py, assertions/{assertions.jsonl, audit.jsonl, patrol_report.json, fixtures/}} |
| 4 | 内部保留 9 态细分 | **接** | wb-workbench 现状即 9 态内部 + legacy_status 4 态展示，与评审一致，无冲突；tf_dca 沿用该约定，本轮产物已体现（巡检对外只暴露 T/U_STALE，报告保留 9 态原值） | 无需新改动；映射写入设计文档 §5 bundle 契约时一并落（待办） |
| 5 | 预算统一账本 | **接** | assembly_log 现已有分布数据（首跑 + gate-eval），按周取分位校准 caps 可行 | tf_dca/budget_v2.json（新建，每周从 assembly_log 校准） |
| 6 | anchored_rate 指标 | **接** | 巡检报告已提供分子素材（锚定且未漂移/注入断言总数），缺的是周报聚合 | tf_dca/weekly_metrics.md（新建）+ assembly_log extras 追加 |
| 7 | 冻结时钟可回放 | **接** | 样本生成已无随机；巡检/评测的 NOW 需加 --as-of 注入参数才能逐字节重放 | assertion_patrol.py + eval_gate.py 加 --as-of（待办）；3 次重放验收随后补 |
| 8 | 召回原文当数据渲染 | **接** | 防注入正确；渲染层在 wb-workbench context_manager（敏感根，需走审批），tf_dca 侧可先出渲染约定 | wb-workbench/context_manager.py（审批后改）+ 设计文档补渲染约定 |
| 9 | 重写须保留一致性对照 | **接·本轮已照做** | **未重造**：直接复用 regress/wb-workbench 镜像（sha256 见 PROVENANCE.json；行数与 C: 原件核对一致 215/363，2026-12-23 18:40 重读）。v1 §11 对照测试保留为回归基线 | tf_dca/gate/PROVENANCE.json（哈希可溯）；regress/wb-workbench/ 即基线 |

## 遗留（不阻塞 P0 验收）
1. **线上接线**：召回候选绑定断言/gate_expr 才能把生产 u_rate 从 1.0 降下来——属 wb-workbench 改动（敏感根），需单独审批。
2. **2 字查询辅助**：trigram 切换后，福柯/韦伯类 2 字查询需 query 扩展或保留 unicode61 副索引。
3. **回放测试**：--as-of 参数落地后跑 3 次逐字节相同验收（评审第 7 条）。
4. gate_expr 路径沙箱内可执行但图内无「truth_check」卡 → U_NOREF（如实记录，非失败）。
