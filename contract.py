# -*- coding: utf-8 -*-
"""兼容层（2026-12-30 抽 core）—— 实现已移到 `tf_dca_core/contract.py`。

本文件只为旧入口不断：`import contract`（tf_dca 目录在 sys.path）。
**新代码请用 `from tf_dca_core import contract`**。
"""
try:
    from .tf_dca_core import contract as _impl
except ImportError:
    from tf_dca_core import contract as _impl


def __getattr__(name):
    return getattr(_impl, name)


def __dir__():
    return dir(_impl)
