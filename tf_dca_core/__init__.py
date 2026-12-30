# -*- coding: utf-8 -*-
"""tf-dca 核心包 —— **无宿主依赖**（2026-12-30 抽 core）。

边界（一句话）：能独立 import、独立判定、只用标准库；不 import 宿主任何模块。

| 模块 | 干什么 | 外部数据（只读） |
|---|---|---|
| `contract.py`        | 9 内态→5 对外态 / 门控动作 / 真值因子；Context Item 契约（normalize/validate） | 无 |
| `context_config.py`  | 上下文拼接配置：内置 DEFAULTS 兜底，宿主 `config/context.yaml` 可选 | yaml（缺则回退） |
| `picture_logic.py`   | 可执行图像论：EXISTS / TYPE / SLOT / LINK / DOMAIN，复合真值函数 | Obsidian vault（`KB_ROOT`） |
| `truth_check.py`     | 值层断言核验：rules.json / 文件锚点 → 9 态 | `rules.json`、`claims.jsonl` |
| `truth_gate.py`      | 多态九态接入选择器：超时隔离 + 熔断 + 候选打标 | 同上（fail-open） |
| `proposition.py`     | 命题模型：规范化 / 校验 / 规范化键 / 数值区间比较 / 命题关系 | 无 |
| `logic.py`           | 维特根斯坦式真值函数：三值 AND/OR/NOT/IMPLIES/IFF、真值表 | 无 |
| `assessment.py`      | 证据/时间/多维评估 → 旧九态投影（可信证据才产出 T） | 无 |
| `context_compiler.py`| 五区上下文编译 + 预算 + 去重/冲突成对 + 序列化 | 无 |

不属于核心（留在仓根 `regions.py`，属**宿主适配层**）：四区常驻 + 本轮召回，
要读宿主的 rag_index / handoff_store / tasks / tools / tool_router / memory_store。

用法（不需要宿主、不需要 WB_PCAPI_ROOT）：
    from tf_dca_core import truth_gate as tg
    tg.evaluate_expression("EXISTS(全景敞视主义)")

注：包内模块不在 `__init__` 里预导入 —— `truth_check` 在模块级读 `WB_RULES_PATH`
等环境变量，调用方必须先设环境变量再 import（懒导入保住这个顺序）。
"""
__version__ = "1.1.0"
__all__ = ["assessment", "context_compiler", "contract", "context_config", "logic",
           "picture_logic", "proposition", "truth_check", "truth_gate"]
