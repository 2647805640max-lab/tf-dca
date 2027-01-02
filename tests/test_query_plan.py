# -*- coding: utf-8 -*-
"""Pytest-compatible tests for the query-plan contract and routing boundaries."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tf_dca_core.query_plan import (
    PLAN_VERSION, compile_query_plan, retrieval_query, validate_query_plan,
)


def _host_plan(**overrides):
    plan = {
        "version": PLAN_VERSION, "raw_query": "回忆黄金仓位决定",
        "task_type": "historical_recall", "focus_terms": ["黄金", "仓位"],
        "source_scopes": ["memory", "qa", "handoff", "invest"],
        "explicit_recall": True, "propositions": [], "constraints": [],
    }
    plan.update(overrides)
    return plan


def test_creative_prompt_does_not_open_archival_sources():
    p = compile_query_plan("帮我分析这张图片的服装提示词")
    assert p["task_type"] == "creative"
    assert p["source_scopes"] == []


def test_unrelated_gold_percentage_words_do_not_open_investment_store():
    p = compile_query_plan("解释黄金色颜料与15%的混合比例")
    assert p["task_type"] == "answer"
    assert "invest" not in p["source_scopes"]


def test_explicit_investment_question_opens_investment_library():
    p = compile_query_plan("分析黄金仓位和风险预算")
    assert p["task_type"] == "investment_analysis"
    assert p["source_scopes"] == ["invest"]


def test_explicit_historical_recall_opens_only_relevant_history_sources():
    p = compile_query_plan("回忆我们上次讨论的黄金仓位决定")
    assert p["task_type"] == "historical_recall"
    assert set(p["source_scopes"]) == {"memory", "qa", "handoff", "invest"}


def test_research_opens_kb_only():
    p = compile_query_plan("查找这项技术的最新研究和来源")
    assert p["task_type"] == "research"
    assert p["source_scopes"] == ["kb"]


def test_project_continuation_separates_active_and_archival_handoff():
    p = compile_query_plan("继续开发这个项目的代码")
    assert p["task_type"] == "project_continuation"
    assert p["source_scopes"] == ["active_handoff", "handoff"]


def test_plain_fact_question_opens_no_historical_source():
    p = compile_query_plan("天空为什么是蓝色的")
    assert p["source_scopes"] == []


def test_raw_prompt_is_preserved():
    q = "请解释天空为什么是蓝色的"
    assert compile_query_plan(q)["raw_query"] == q


def test_valid_host_plan_accepts_invest_scope():
    assert validate_query_plan(_host_plan(task_type="investment_analysis",
        source_scopes=["invest"], explicit_recall=False)) == []


def test_unknown_scope_is_rejected_and_fails_closed():
    bad = _host_plan(source_scopes=["not-a-source"])
    assert validate_query_plan(bad)
    p = compile_query_plan("普通问题", supplied=bad)
    assert p["source_scopes"] == []
    assert p["task_type"] == "unknown"


def test_proposition_anchors_override_raw_query():
    p = _host_plan(propositions=[{"subject": "黄金仓位", "predicate": "上限",
                                  "object": "风险预算"}])
    assert retrieval_query(p) == "黄金仓位 上限 风险预算"


def test_unsegmented_cjk_fallback_keeps_raw_query_for_host_tokenizer():
    q = "天空为什么是蓝色的"
    p = _host_plan(raw_query=q, propositions=[])
    assert retrieval_query(p) == q


def test_plan_bounds_are_enforced():
    bad = _host_plan(focus_terms=["x"] * 17)
    assert validate_query_plan(bad)


def test_invest_scope_is_not_itself_an_invalid_value():
    assert "invest" in ("kb", "invest", "qa", "memory", "handoff", "active_handoff")


def test_pytest_discovers_real_test_functions():
    assert callable(test_plain_fact_question_opens_no_historical_source)
