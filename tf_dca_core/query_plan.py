# -*- coding: utf-8 -*-
"""Validated task/query plan for scoped context retrieval.

This module deliberately separates routing permission from evidence relevance.
A scope permits searching a source; it never permits injecting a result.
"""
import re

PLAN_VERSION = 2
TASK_TYPES = ("answer", "research", "historical_recall", "project_continuation",
              "investment_analysis", "creative", "unknown")
SCOPES = ("kb", "invest", "qa", "memory", "handoff", "active_handoff")
_STOP = set("""请帮我帮忙一下这个那个有关关于针对进行做一下做出给出提供
什么怎么如何为什么是否能不能可以吗呢吧啊呀的了着过和与及或并且但是
然后以及现在当前本次这次这里那里一个一些相关需要想法建议分析评价说明
解释总结整理生成写作写一个继续接着完成处理看看告诉我""".split())
_RECALL = ("之前", "上次", "历史会话", "历史记录", "以前", "还记得", "记得",
           "我们谈过", "曾经", "之前的决定", "历史决策", "历史仓位", "当时决定")
_RESEARCH = ("搜索", "检索", "查找", "查阅", "找资料", "找证据", "文献",
             "来源", "引用", "资料", "研究现状", "最新研究")
_PROJECT = ("项目", "仓库", "代码", "提交", "分支", "继续开发", "接着做")
_CREATIVE = ("提示词", "写作", "创作", "画", "生图", "图片", "故事", "文案")
_INVEST_TERMS = ("投资", "持仓", "仓位", "基金", "股票", "债券",
                 "回撤", "止盈", "止损", "资产配置", "风险预算", "目标仓位")
_GOLD_FINANCE_TERMS = ("价格", "仓位", "配置", "投资", "持仓", "基金", "风险")


def _terms(text):
    s = str(text or "").lower()
    raw = re.findall(r"[\u3400-\u9fff]{2,}|[a-z][a-z0-9_.+-]{1,}|\d+(?:\.\d+)?%?", s)
    out, seen = [], set()
    for term in raw:
        if term not in _STOP and len(term) >= 2 and term not in seen:
            seen.add(term)
            out.append(term)
    return out[:16]


def validate_query_plan(plan):
    if not isinstance(plan, dict):
        return ["plan must be an object"]
    errs = []
    if plan.get("version") != PLAN_VERSION:
        errs.append("unsupported plan version")
    if plan.get("task_type") not in TASK_TYPES:
        errs.append("invalid task_type")
    if not isinstance(plan.get("raw_query"), str) or not plan["raw_query"].strip():
        errs.append("raw_query required")
    if not isinstance(plan.get("explicit_recall"), bool):
        errs.append("explicit_recall must be bool")
    terms = plan.get("focus_terms")
    if not isinstance(terms, list) or len(terms) > 16 or any(
            not isinstance(x, str) or not x.strip() for x in terms):
        errs.append("focus_terms must be bounded list[str]")
    scopes = plan.get("source_scopes")
    if not isinstance(scopes, list) or len(scopes) > len(SCOPES) or any(
            not isinstance(x, str) or x not in SCOPES for x in scopes):
        errs.append("source_scopes must be list of allowed scopes")
    props = plan.get("propositions", [])
    if not isinstance(props, list) or len(props) > 32:
        errs.append("propositions must be a bounded list")
    else:
        for p in props:
            if not isinstance(p, dict):
                errs.append("each proposition must be an object")
                break
            if any(k in p and not isinstance(p[k], str) for k in ("subject", "predicate")):
                errs.append("proposition subject/predicate must be strings")
                break
    constraints = plan.get("constraints", [])
    if not isinstance(constraints, list) or len(constraints) > 32:
        errs.append("constraints must be a bounded list")
    return errs


def compile_query_plan(query, supplied=None):
    """Validate a host plan; otherwise use conservative lexical fallback."""
    q = " ".join(str(query or "").split())
    if supplied is not None:
        p = dict(supplied) if isinstance(supplied, dict) else {}
        p.setdefault("raw_query", q)
        errors = validate_query_plan(p)
        if errors:
            return {"version": PLAN_VERSION, "raw_query": q, "task_type": "unknown",
                    "focus_terms": _terms(q), "source_scopes": [],
                    "explicit_recall": False, "confidence": 0.0, "errors": errors,
                    "propositions": [], "constraints": [], "time_scope": None}
        p["focus_terms"] = list(dict.fromkeys(p["focus_terms"]))[:16]
        p["source_scopes"] = list(dict.fromkeys(p["source_scopes"]))
        return p

    recall = any(x in q for x in _RECALL)
    research = any(x in q for x in _RESEARCH)
    project = any(x in q for x in _PROJECT)
    creative = any(x in q for x in _CREATIVE)
    invest = (any(x in q for x in _INVEST_TERMS)
              or ("黄金" in q and any(x in q for x in _GOLD_FINANCE_TERMS)))
    # Explicit historical intent takes precedence over topic routing. Add the
    # domain store only when the current recall request identifies that domain.
    if recall:
        scopes = ["memory", "qa"]
        if invest:
            scopes.append("invest")
        if any(x in q for x in ("项目", "接力", "handoff")):
            scopes.append("handoff")
        task_type = "historical_recall"
    elif research:
        task_type, scopes = "research", ["kb"]
    elif project:
        task_type, scopes = "project_continuation", ["active_handoff", "handoff"]
    elif creative:
        task_type, scopes = "creative", []
    elif invest:
        task_type, scopes = "investment_analysis", ["invest"]
    else:
        task_type, scopes = "answer", []
    return {"version": PLAN_VERSION, "raw_query": q, "task_type": task_type,
            "focus_terms": _terms(q), "source_scopes": scopes,
            "explicit_recall": bool(recall), "confidence": 0.65 if scopes else 0.8,
            "propositions": [], "constraints": [], "time_scope": None}


def retrieval_query(plan):
    """Use explicit structured proposition anchors when supplied; otherwise raw query.

    Chinese lexical segmentation belongs to the host/RAG tokenizer. This function
    must not treat an entire unsegmented CJK sentence as one supposedly precise term.
    """
    if not isinstance(plan, dict) or validate_query_plan(plan):
        return ""
    anchors = []
    for prop in plan.get("propositions") or []:
        if not isinstance(prop, dict):
            continue
        for key in ("subject", "predicate", "object"):
            value = prop.get(key)
            if isinstance(value, (str, int, float)) and str(value).strip():
                anchors.append(str(value).strip())
    if anchors:
        return " ".join(list(dict.fromkeys(anchors))[:12])
    return plan.get("raw_query", "")
