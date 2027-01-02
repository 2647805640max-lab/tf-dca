# -*- coding: utf-8 -*-
"""Offline tests for prompt-first retrieval planning."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tf_dca_core.query_plan import compile_query_plan, retrieval_query, validate_query_plan


def check(name, cond):
    if not cond:
        raise AssertionError(name)


def main():
    p = compile_query_plan("帮我分析这张图片的服装提示词")
    check("creative prompt does not open historical stores",
          p["task_type"] == "creative" and p["source_scopes"] == [])
    p = compile_query_plan("请回忆我们上次讨论过的项目决定")
    check("explicit history recall opens only history scopes",
          p["task_type"] == "historical_recall" and set(p["source_scopes"]) == {"memory", "qa", "handoff"})
    p = compile_query_plan("查找这项技术的最新研究和来源")
    check("research opens KB only", p["task_type"] == "research" and p["source_scopes"] == ["kb"])
    p = compile_query_plan("解释黄金价格变化与15%的关系")
    check("domain words alone do not open investment memory",
          p["task_type"] == "answer" and p["source_scopes"] == [])
    check("raw query preserved", p["raw_query"].startswith("解释黄金"))
    check("query anchors bounded", len(p["focus_terms"]) <= 16)
    supplied = {"version": 1, "raw_query": "Q", "task_type": "research",
                "focus_terms": ["retrieval"], "source_scopes": ["kb"],
                "explicit_recall": False}
    check("valid host plan accepted", not validate_query_plan(supplied))
    bad = dict(supplied, source_scopes=["invest"])
    check("invalid source scope rejected", bool(validate_query_plan(bad)))
    check("retrieval query derived from anchors", retrieval_query(supplied) == "retrieval")
    malformed = compile_query_plan("Q", supplied=bad)
    check("malformed host plan fails closed", malformed["source_scopes"] == [])
    print("query_plan: 10/10 PASS")


if __name__ == "__main__":
    main()
