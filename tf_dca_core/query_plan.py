# -*- coding: utf-8 -*-
"""Prompt-first retrieval planning (v0.1).

Conservative deterministic fallback. A host-side LLM may provide the same
validated plan schema; uncertain plans narrow retrieval instead of opening
historical domains by keyword coincidence.
"""
import re

PLAN_VERSION = 1
TASK_TYPES = ("answer", "research", "historical_recall", "project_continuation",
              "creative", "unknown")
SCOPES = ("kb", "invest", "qa", "memory", "handoff")
_STOP = set("""请帮我帮忙一下这个那个有关关于针对进行做一下做出给出提供
什么怎么如何为什么是否能不能可以吗呢吧啊呀的了着过和与及或并且但是
然后以及现在当前本次这次这里那里一个一些相关需要想法建议分析评价说明
解释总结整理生成写作写一个继续接着完成处理看看告诉我""".split())
_RECALL = ("之前", "上次", "历史会话", "历史记录", "以前", "还记得", "记得",
           "我们谈过", "曾经", "之前的决定", "历史决策")
_RESEARCH = ("搜索", "检索", "查找", "查阅", "找资料", "找证据", "文献",
             "来源", "引用", "资料", "研究现状", "最新研究")
_PROJECT = ("项目", "仓库", "代码", "提交", "分支", "继续开发", "接着做")
_CREATIVE = ("提示词", "写作", "创作", "画", "生图", "图片", "故事", "文案")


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
    terms = plan.get("focus_terms")
    if not isinstance(terms, list) or any(not isinstance(x, str) or not x.strip() for x in terms):
        errs.append("focus_terms must be list[str]")
    scopes = plan.get("source_scopes")
    if not isinstance(scopes, list) or any(x not in SCOPES for x in scopes):
        errs.append("source_scopes must be list of allowed scopes")
    if not isinstance(plan.get("raw_query"), str) or not plan["raw_query"].strip():
        errs.append("raw_query required")
    if not isinstance(plan.get("explicit_recall"), bool):
        errs.append("explicit_recall must be bool")
    return errs


def compile_query_plan(query, supplied=None):
    """Build a conservative plan or validate a host-supplied plan."""
    if supplied is not None:
        p = dict(supplied) if isinstance(supplied, dict) else {}
        if not p.get("raw_query"):
            p["raw_query"] = str(query or "")
        errors = validate_query_plan(p)
        if errors:
            return {"version": PLAN_VERSION, "raw_query": str(query or ""),
                    "task_type": "unknown", "focus_terms": _terms(query),
                    "source_scopes": [], "explicit_recall": False,
                    "confidence": 0.0, "errors": errors}
        p["focus_terms"] = list(dict.fromkeys(p["focus_terms"]))[:16]
        p["source_scopes"] = list(dict.fromkeys(p["source_scopes"]))
        return p

    q = " ".join(str(query or "").split())
    recall = any(x in q for x in _RECALL)
    research = any(x in q for x in _RESEARCH)
    project = any(x in q for x in _PROJECT)
    creative = any(x in q for x in _CREATIVE)
    terms = _terms(q)
    if recall:
        task_type, scopes = "historical_recall", ["memory", "qa", "handoff"]
    elif research:
        task_type, scopes = "research", ["kb"]
    elif project:
        task_type, scopes = "project_continuation", ["handoff"]
    elif creative:
        task_type, scopes = "creative", []
    else:
        task_type, scopes = "answer", []
    return {"version": PLAN_VERSION, "raw_query": q, "task_type": task_type,
            "focus_terms": terms, "source_scopes": scopes,
            "explicit_recall": bool(recall), "confidence": 0.65 if scopes else 0.8,
            "propositions": [], "constraints": [], "time_scope": None}


def retrieval_query(plan):
    """Build bounded search text from proposition anchors and focus terms."""
    if not isinstance(plan, dict) or validate_query_plan(plan):
        return ""
    anchors = []
    props = plan.get("propositions") or []
    if isinstance(props, list):
        for prop in props:
            if not isinstance(prop, dict):
                continue
            for key in ("subject", "predicate", "object"):
                value = prop.get(key)
                if isinstance(value, (str, int, float)) and str(value).strip():
                    anchors.append(str(value).strip())
    anchors.extend(plan.get("focus_terms") or [])
    return " ".join(list(dict.fromkeys(anchors))[:12])
