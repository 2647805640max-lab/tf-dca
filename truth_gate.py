# -*- coding: utf-8 -*-
"""兼容层（2026-12-30 抽 core）—— 实现已移到 `tf_dca_core/truth_gate.py`。

本文件只为旧入口不断：`import truth_gate`（tf_dca 目录在 sys.path）与宿主 facade
的 `tf_dca.truth_gate`。**新代码请用 `from tf_dca_core import truth_gate`**。
不做任何复制/包装逻辑，属性访问一律透传给实现模块（同一个模块对象、同一个缓存/线程池）。
"""
try:
    from .tf_dca_core import truth_gate as _impl
except ImportError:
    from tf_dca_core import truth_gate as _impl


def __getattr__(name):
    return getattr(_impl, name)


def __dir__():
    return dir(_impl)
