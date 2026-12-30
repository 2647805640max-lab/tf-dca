# PRE-FIX 归档（红队评审前）

本目录是 **2026-12-31 00:10–00:20** 用旧 harness + 修复前 compiler 跑出的 dev 20 题 × A/B/C，仅留档，
**不得作为最终结论**。

- `ab_dev_20261231-001046_prefix.json`：原始结果（60 条 = 20×3，0 error，wall 611.5s）
- `summary_dev_20261231-001046_prefix.md`：当次自动汇总
- `RESULTS-dev-prefix.md`：当次纪要

为什么作废：

1. compiler 随后被红队指出 4 个缺陷：去重合并后不重算 assessment / 反对证据被吞；T 挂到未核验转载来源；
   support 误标已核验；信任调用方自带 T。compiler 修复后必须重跑。
2. 旧 harness 的公平性问题：三臂 system prompt 没有当前日期（只有 C 上下文带时效标签）；
   `max_tokens=256` 导致 A 在 `numeric_time-02` 上 reasoning 用尽 256 tokens、content 为空。
   公平性修订（`fairness-v2`）：三臂 prompt 统一加 `当前日期：<as_of>。`、`max_tokens=512`、
   C 臂不再由 harness 预填 assessment（compiler 自己重算）。

版本信息：旧 harness 未记录 compiler 文件 sha256。当时（运行开始 00:10:46 前）的
`tf_dca_core/context_compiler.py` 为 32667 bytes、mtime 2026-12-31 00:08:48，`assessment.py` 为
19343 bytes、mtime 00:02:04；与后来公平性冒烟时记录的 sha256
（context_compiler `fc738cf889d4f64b6edbbc310bf72ebeaac3708026f7084d7bfa8a97e0dfc438`，
assessment `0e66db0656bfa4ac4d9eb4ed19daa22bd2aaa9bd4fa4d6286cd537ad05f8ebd0`）一致，
但旧 JSON 无 sha 字段，属事后推断而非运行时证据。

test 集未运行；`results/` 下没有 test 结果文件。
