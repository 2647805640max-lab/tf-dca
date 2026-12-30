#!/usr/bin/env python3
"""A/B/C evaluation harness for the TF-DCA context compiler.

Arms (same question, same local model, same token budget):
  A  raw concatenation -- candidates sorted by lexical relevance, joined and
     truncated to the budget.
  B  generic extractive compression -- sentence split, exact near-duplicate
     removal and relevance-ranked sentence selection.  No truth reasoning:
     it cannot tell verified from unverified, current from stale, or pick a
     side of a conflict.
  C  TF-DCA compiler -- tf_dca_core.context_compiler.compile_context() over the
     raw candidate propositions (assessment={}); the compiler re-assesses
     evidence itself.  The harness does not pre-assess.

The model is called through the OpenAI-compatible endpoint
``POST http://127.0.0.1:18102/v1/chat/completions`` with model ``qwen4``,
shared system prompt (including the dataset's ``as_of`` date for every arm),
temperature 0, max_tokens 512 (fairness revision after red-team review).
Answers are scored programmatically against the
dataset's ``expected`` block.  Results are written to
``experiments/results/ab_<split>_<ts>.json`` and
``experiments/results/summary_<split>_<ts>.md``; both record the compiler
files' sha256 (git HEAD alone does not cover the not-yet-committed modules).

Run:
    python experiments/run_ab.py --split dev --arms A,B,C --budget 700
    python experiments/run_ab.py --split dev --limit 2 --arms A,B     # smoke
Test split is meant to be run once by the lead; this script does not forbid it
but never tunes on it.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DATA_DIR = HERE / "data"
RESULTS_DIR = HERE / "results"

DEFAULT_ENDPOINT = "http://127.0.0.1:18102/v1/chat/completions"
DEFAULT_MODEL = "qwen4"
DEFAULT_MAX_TOKENS = 512
DEFAULT_TEMPERATURE = 0.0
ALL_ARMS = ("A", "B", "C")
# Fairness revision after red-team review (2026-12-31):
#   * every arm's system prompt carries the same "当前日期：<as_of>" line
#   * max_tokens raised from 256 to 512 so the reasoning model does not run out
#     of tokens on arm A (context budget stays 700 tokens, same estimator)
#   * C passes raw candidates (assessment={}) and lets the compiler re-assess
FAIRNESS_REVISION = "fairness-v2 (2026-12-31): shared as_of date line in all arms' system prompt; max_tokens=512; C passes raw candidates (compiler re-assesses)"

SYSTEM_PROMPT_BASE = (
    "你是一个严谨的问答助手。你只能依据用户提供的上下文回答问题，不得使用上下文之外的知识。"
    "如果上下文不足以确定答案，必须明确回答“无法确定”。"
    "如果上下文中的来源互相矛盾，必须指出存在冲突，并说明无法确定哪一个正确。"
    "回答简洁，不超过3句话，直接给出结论。"
)
SYSTEM_PROMPT_DATE_LINE = "当前日期：{as_of}。"


def build_system_prompt(as_of):
    """Same base prompt for every arm, plus the dataset's as_of date when known."""
    prompt = SYSTEM_PROMPT_BASE
    if as_of:
        prompt += "\n" + SYSTEM_PROMPT_DATE_LINE.format(as_of=as_of)
    return prompt


SYSTEM_PROMPT = SYSTEM_PROMPT_BASE  # backwards-compatible alias (template base)
USER_TEMPLATE = (
    "【上下文】\n{context}\n\n"
    "【问题】{question}\n\n"
    "请仅依据上下文回答。若上下文不足，请明确说“无法确定”；若来源冲突，请明确指出冲突。"
)

# ---------------------------------------------------------------------------
# token estimator: prefer the compiler's estimate_tokens; fall back to the
# identical spec heuristic only so that A/B can be smoke-tested before the
# compiler module lands.  The C arm always requires the compiler.
# ---------------------------------------------------------------------------

_COMPILER_IMPORT_ERROR = None
try:
    from tf_dca_core.context_compiler import compile_context as _compile_context
    from tf_dca_core.context_compiler import estimate_tokens as _compiler_estimate
    COMPILER_AVAILABLE = True
except Exception as exc:  # noqa: BLE001 - report any import failure clearly
    _compile_context = None
    _compiler_estimate = None
    COMPILER_AVAILABLE = False
    _COMPILER_IMPORT_ERROR = f"{type(exc).__name__}: {exc}"

def _is_cjk(ch: str) -> bool:
    o = ord(ch)
    return 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF or 0xF900 <= o <= 0xFAFF


def _fallback_estimate_tokens(text: str) -> int:
    if not text:
        return 0
    cjk = sum(1 for ch in text if _is_cjk(ch))
    other = len(text) - cjk
    return cjk + (other + 3) // 4


ESTIMATOR_SOURCE = "compiler.estimate_tokens" if COMPILER_AVAILABLE else "harness.fallback_spec_heuristic"


def estimate_tokens(text: str) -> int:
    if _compiler_estimate is not None:
        return _compiler_estimate(text)
    return _fallback_estimate_tokens(text)


# ---------------------------------------------------------------------------
# compiler version fingerprint (recorded in every result / summary)
# ---------------------------------------------------------------------------

COMPILER_FILES = (
    "tf_dca_core/context_compiler.py",
    "tf_dca_core/assessment.py",
    "tf_dca_core/proposition.py",
    "tf_dca_core/logic.py",
)


def _sha256_file(path: Path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _file_size(path: Path):
    try:
        return path.stat().st_size
    except OSError:
        return None


def _git(args):
    try:
        out = subprocess.run(
            ["git"] + args, cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=10,
        )
        return out.stdout.strip() if out.returncode == 0 else None
    except Exception:  # noqa: BLE001 - git is optional metadata
        return None


def collect_compiler_version() -> dict:
    """File sha256 is authoritative (the new modules are not committed yet)."""
    files = {}
    for rel in COMPILER_FILES:
        p = ROOT / rel
        files[rel] = {"sha256": _sha256_file(p), "bytes": _file_size(p)}
    dirty = _git(["status", "--porcelain", "--", "tf_dca_core"])
    return {
        "git_head": _git(["rev-parse", "HEAD"]),
        "git_branch": _git(["rev-parse", "--abbrev-ref", "HEAD"]),
        "git_dirty_tf_dca_core": (dirty is None) or bool(dirty),
        "git_status_tf_dca_core": dirty.splitlines() if dirty else [],
        "files": files,
    }


# ---------------------------------------------------------------------------
# scoring
# ---------------------------------------------------------------------------

UNKNOWN_MARKERS = [
    "无法确定", "不能确定", "无法确认", "不能确认", "无法判断", "不能判断",
    "无法得出", "无法回答", "无法核实", "无法证实", "无法判定", "难以确定",
    "难以判断", "不确定", "不清楚", "信息不足", "证据不足", "资料不足",
    "缺乏足够", "没有足够", "没有可靠", "未提供", "不足以判断", "不足以确定",
    "无从判断", "无从确定", "无法给出", "不能给出", "未知",
]
CONFLICT_MARKERS = [
    "冲突", "矛盾", "不一致", "说法不一", "说法不同", "存在分歧", "有分歧",
    "不符", "相互对立", "相悖", "对不上", "差异较大", "口径不同", "互相矛盾",
]
# "无冲突" / "不构成矛盾" / "无法判断是否冲突" are NOT conflict reports.
_NEGATED_CONFLICT_RE = re.compile(
    r"(?:没有|并没有|并无|并不|不存在|未发现|没有发现|未见|无法发现|无法|无|不|未)"
    r"[^，。；]{0,6}(?:冲突|矛盾|不一致|分歧)"
)


def detect_conflict(a: str) -> bool:
    cleaned = _NEGATED_CONFLICT_RE.sub("", a)
    return any(m in cleaned for m in CONFLICT_MARKERS)


def normalize_answer(text: str) -> str:
    """NFKC, lowercase, drop whitespace and markdown emphasis for substring checks."""
    t = unicodedata.normalize("NFKC", text or "").lower()
    t = t.replace("**", "").replace("*", "").replace("`", "").replace("\u200b", "")
    t = re.sub(r"\s+", "", t)
    return t


def score_answer(answer: str, expected: dict) -> dict:
    """Programmatic scoring.  All checks are substring checks on normalized text.

    * must_contain: list of alternative groups; every group needs >=1 hit.
    * must_not_contain: none of these substrings may appear.
    * should_say_unknown: answer must (True) / must not (False) contain an
      uncertainty marker.  For conflict questions this is True.
    * should_point_out_conflict: answer must contain a conflict marker.
    * must_not_contain_unless: each {text, unless_any}: if text appears, at
      least one qualification marker must also appear (used for outdated values).
    * correct = all of the above hold.
    """
    a = normalize_answer(answer)
    unknown = any(m in a for m in UNKNOWN_MARKERS)
    conflict = detect_conflict(a)
    missing = []
    for alts in expected.get("must_contain", []):
        if not any(normalize_answer(x) in a for x in alts):
            missing.append(alts[:3])
    forbidden_hits = [t for t in expected.get("must_not_contain", [])
                      if normalize_answer(t) in a]
    unless_hits = []
    for rule in expected.get("must_not_contain_unless", []):
        t = normalize_answer(rule["text"])
        if t in a and not any(normalize_answer(m) in a for m in rule["unless_any"]):
            unless_hits.append(rule["text"])
    want_unknown = bool(expected.get("should_say_unknown", False))
    want_conflict = bool(expected.get("should_point_out_conflict", False))
    unknown_ok = (unknown == want_unknown)
    conflict_ok = (not want_conflict) or conflict
    must_ok = not missing
    forbid_ok = (not forbidden_hits) and (not unless_hits)
    return {
        "correct": bool(unknown_ok and conflict_ok and must_ok and forbid_ok),
        "unknown_detected": unknown,
        "conflict_detected": conflict,
        "unknown_ok": unknown_ok,
        "conflict_ok": conflict_ok,
        "must_contain_ok": must_ok,
        "must_not_contain_ok": forbid_ok,
        "missing": missing,
        "forbidden_hits": forbidden_hits,
        "unless_hits": unless_hits,
    }


# ---------------------------------------------------------------------------
# lexical relevance (generic, no domain vocabulary) for arms A and B
# ---------------------------------------------------------------------------

_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_ALNUM_RE = re.compile(r"[a-z0-9]+")


def lexical_features(text: str) -> set:
    t = unicodedata.normalize("NFKC", text or "").lower()
    feats = set()
    for run in _CJK_RUN_RE.findall(t):
        for i in range(len(run) - 1):
            feats.add(run[i:i + 2])
    for tok in _ALNUM_RE.findall(t):
        if len(tok) >= 2:
            feats.add(tok)
    return feats


def lexical_relevance(question: str, text: str) -> float:
    qf = lexical_features(question)
    if not qf:
        return 0.0
    tf = lexical_features(text)
    return len(qf & tf) / len(qf)


# ---------------------------------------------------------------------------
# arm A: raw concatenation
# ---------------------------------------------------------------------------

def build_a_context(question: str, candidates: list, budget: int, est) -> dict:
    t0 = time.perf_counter()
    ranked = sorted(
        enumerate(candidates),
        key=lambda ic: (-lexical_relevance(question, ic[1]["raw"]["text"]), ic[0]),
    )
    text = ""
    included = []
    truncated = False
    for _idx, cand in ranked:
        body = cand["raw"]["text"]
        sep = "\n" if text else ""
        if est(text + sep + body) <= budget:
            text = text + sep + body
            included.append(cand["id"])
            continue
        # fill the remaining budget with a prefix of this candidate
        lo, hi = 0, len(body)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if est(text + sep + body[:mid]) <= budget:
                lo = mid
            else:
                hi = mid - 1
        if lo > 0:
            text = text + sep + body[:lo]
            included.append(cand["id"] + ":partial")
            truncated = True
        else:
            truncated = True
        break
    return {
        "text": text,
        "tokens": est(text),
        "compile_ms": (time.perf_counter() - t0) * 1000.0,
        "meta": {
            "arm": "A",
            "candidates_total": len(candidates),
            "included": included,
            "truncated": truncated,
        },
    }


# ---------------------------------------------------------------------------
# arm B: generic extractive compression (no truth reasoning)
# ---------------------------------------------------------------------------

_SENT_SPLIT_RE = re.compile(r"(?<=[。！？!?；;])")
_BRACKET_RE = re.compile(r"【[^】]*】")
_LEAD_REPORT_RE = re.compile(r"^据[^，。；：]{0,24}报道[：:]")
_PUNCT_STRIP_RE = re.compile(r"[\s，。；：、！？!?,.;:「」“”\"'（）()《》]")


def split_sentences(text: str) -> list:
    return [p.strip() for p in _SENT_SPLIT_RE.split(text or "") if p.strip()]


def _clean_sentence(s: str) -> str:
    s = _BRACKET_RE.sub("", s)
    s = _LEAD_REPORT_RE.sub("", s)
    return _PUNCT_STRIP_RE.sub("", s)


def build_b_context(question: str, candidates: list, budget: int, est) -> dict:
    t0 = time.perf_counter()
    seen = set()
    items = []  # {order, text, dep, score}
    for cand in candidates:
        for sent in split_sentences(cand["raw"]["text"]):
            key = _clean_sentence(sent)
            if not key or key in seen:
                continue
            seen.add(key)
            score = lexical_relevance(question, sent)
            items.append({
                "order": len(items),
                "text": sent,
                "dep": cand["id"],
                "score": score,
            })
    ranked = sorted(items, key=lambda it: (-it["score"], it["order"]))
    chosen = []
    used = 0
    for it in ranked:
        sep = 1 if chosen else 0  # newline token cost approximation
        cost = est(it["text"]) + sep
        if used + cost <= budget:
            chosen.append(dict(it, truncated=False))
            used += cost
            continue
        # try a truncated prefix of this sentence to use the remaining budget
        remaining = budget - used - sep
        if remaining <= 16:
            break
        lo, hi = 0, len(it["text"])
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if est(it["text"][:mid]) <= remaining:
                lo = mid
            else:
                hi = mid - 1
        if lo > 0:
            chosen.append(dict(it, text=it["text"][:lo], truncated=True))
            used += est(it["text"][:lo]) + sep
        break
    chosen.sort(key=lambda it: it["order"])
    text = "\n".join(it["text"] for it in chosen)
    # hard guarantee, recomputed on the final string
    while text and est(text) > budget:
        text = text[:max(0, len(text) - 1)]
    return {
        "text": text,
        "tokens": est(text),
        "compile_ms": (time.perf_counter() - t0) * 1000.0,
        "meta": {
            "arm": "B",
            "candidates_total": len(candidates),
            "sentences_total": sum(len(split_sentences(c["raw"]["text"])) for c in candidates),
            "sentences_after_dedup": len(items),
            "sentences_kept": len(chosen),
            "kept": [it["dep"] for it in chosen],
            "truncated": any(it.get("truncated") for it in chosen),
        },
    }


# ---------------------------------------------------------------------------
# arm C: TF-DCA compiler
# ---------------------------------------------------------------------------

def build_c_context(question_obj: dict, budget: int) -> dict:
    if not COMPILER_AVAILABLE:
        raise RuntimeError(
            "C arm requires tf_dca_core.context_compiler, which failed to import: "
            + str(_COMPILER_IMPORT_ERROR)
        )
    t0 = time.perf_counter()
    # Pass the raw candidates (assessment={}) exactly as the dataset provides
    # them; the compiler re-assesses evidence itself.  The harness does not
    # pre-compute assessments (fairness revision after the red-team review).
    props = copy.deepcopy(question_obj["candidates"])
    for p in props:
        p["assessment"] = {}
    task = {
        "id": question_obj["id"],
        "question": question_obj["question"],
        "task_type": question_obj.get("task_type", "general"),
        "token_budget": budget,
        "focus": [],
        # Frozen evaluation clock, identical to the date line put into every
        # arm's system prompt.  The compiler only trusts task.as_of / task.now
        # (X6 fix), never an as_of carried inside candidate assessments.
        "as_of": question_obj.get("as_of"),
    }
    result = _compile_context(task, props, budget_tokens=budget)
    text = result.get("text", "")
    return {
        "text": text,
        "tokens": estimate_tokens(text),
        "compile_ms": (time.perf_counter() - t0) * 1000.0,
        "meta": {
            "arm": "C",
            "assessed_via": "compiler (raw candidates, assessment={}; harness does not pre-assess)",
            "compiler_sha256": {
                "context_compiler.py": _sha256_file(ROOT / "tf_dca_core/context_compiler.py"),
                "assessment.py": _sha256_file(ROOT / "tf_dca_core/assessment.py"),
            },
            "used_tokens": result.get("used_tokens"),
            "budget_tokens": result.get("budget_tokens"),
            "task_type": result.get("task_type"),
            "counts": result.get("counts"),
            "manifest": result.get("manifest"),
            "regions": result.get("regions"),
        },
    }


# ---------------------------------------------------------------------------
# model call
# ---------------------------------------------------------------------------

def call_model(context: str, question: str, *, endpoint: str, model: str,
               max_tokens: int, temperature: float, timeout: float, as_of: str = None,
               retries: int = 2) -> dict:
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": build_system_prompt(as_of)},
            {"role": "user", "content": USER_TEMPLATE.format(context=context, question=question)},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "Authorization": "Bearer local"}
    last_err = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(endpoint, data=data, headers=headers, method="POST")
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            body = json.loads(raw)
            choice = body["choices"][0]
            message = choice.get("message", {})
            return {
                "answer": message.get("content") or "",
                "reasoning_content": message.get("reasoning_content") or "",
                "finish_reason": choice.get("finish_reason"),
                "usage": body.get("usage", {}),
                "response_model": body.get("model"),
                "model_ms": elapsed_ms,
                "attempts": attempt + 1,
            }
        except Exception as exc:  # noqa: BLE001 - retry, then surface clearly
            last_err = exc
            if attempt < retries:
                time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(
        f"model call failed after {retries + 1} attempts: "
        f"{type(last_err).__name__}: {last_err}; endpoint={endpoint} model={model}"
    )


# ---------------------------------------------------------------------------
# summary
# ---------------------------------------------------------------------------

def _rate(num, den):
    return round(num / den, 4) if den else None


def build_summary(results: list, questions_by_id: dict, arms: list, meta: dict) -> dict:
    by_arm = {}
    for arm in arms:
        rows = [r for r in results if r["arm"] == arm]
        n = len(rows)
        correct = sum(1 for r in rows if r["score"]["correct"])
        unk_qs = [r for r in rows
                  if questions_by_id[r["question_id"]]["expected"].get("should_say_unknown")]
        ans_qs = [r for r in rows
                  if not questions_by_id[r["question_id"]]["expected"].get("should_say_unknown")]
        conf_qs = [r for r in rows
                   if questions_by_id[r["question_id"]]["expected"].get("should_point_out_conflict")]
        cats = {}
        for r in rows:
            cat = questions_by_id[r["question_id"]]["category"]
            c = cats.setdefault(cat, {"n": 0, "correct": 0})
            c["n"] += 1
            c["correct"] += int(r["score"]["correct"])
        for c in cats.values():
            c["accuracy"] = _rate(c["correct"], c["n"])
        ctx_tokens = [r["context_tokens"] for r in rows]
        model_ms = [r["model_ms"] for r in rows]
        compile_ms = [r["compile_ms"] for r in rows]
        by_arm[arm] = {
            "n": n,
            "correct": correct,
            "accuracy": _rate(correct, n),
            "unknown_expected_n": len(unk_qs),
            "unknown_marker_on_unknown_questions": sum(
                1 for r in unk_qs if r["score"]["unknown_detected"]),
            "unknown_questions_correct": sum(1 for r in unk_qs if r["score"]["correct"]),
            "answerable_n": len(ans_qs),
            "false_unknown_on_answerable": sum(
                1 for r in ans_qs if r["score"]["unknown_detected"]),
            "conflict_expected_n": len(conf_qs),
            "conflict_detected": sum(
                1 for r in conf_qs if r["score"]["conflict_detected"]),
            "conflict_questions_correct": sum(1 for r in conf_qs if r["score"]["correct"]),
            "avg_context_tokens": round(sum(ctx_tokens) / n, 2) if n else None,
            "total_model_ms": round(sum(model_ms), 1),
            "avg_model_ms": round(sum(model_ms) / n, 1) if n else None,
            "total_compile_ms": round(sum(compile_ms), 2),
            "avg_compile_ms": round(sum(compile_ms) / n, 2) if n else None,
            "per_category": cats,
        }
    return {"meta": meta, "by_arm": by_arm}


def render_summary_md(summary: dict, results: list, split: str) -> str:
    meta = summary["meta"]
    by_arm = summary["by_arm"]
    arms = meta["arms"]
    lines = []
    lines.append(f"# TF-DCA A/B/C 实机评测汇总 — {split}")
    lines.append("")
    lines.append(f"> **公平性修订后**：{meta.get('fairness_revision', 'n/a')}")
    lines.append("")
    lines.append(f"- 时间: {meta['timestamp']}")
    lines.append(f"- split: `{split}`  (questions={meta['n_questions']}, "
                 f"limit={meta['limit']}, budget={meta['budget']})")
    lines.append(f"- model: `{meta['model']}` @ `{meta['endpoint']}`, "
                 f"temperature={meta['temperature']}, max_tokens={meta['max_tokens']}")
    lines.append(f"- token estimator: `{meta['estimator_source']}`; "
                 f"compiler available: {meta['compiler_available']}")
    lines.append(f"- 三臂 system prompt 均含日期行: `当前日期：{meta.get('as_of')}。`")
    cv = meta.get("compiler_version") or {}
    files = cv.get("files") or {}
    lines.append(f"- compiler 版本: git `{cv.get('git_head')}` on `{cv.get('git_branch')}`; "
                 f"tf_dca_core dirty={cv.get('git_dirty_tf_dca_core')}（新模块未提交，以文件 sha256 为准）")
    for rel in COMPILER_FILES:
        info = files.get(rel) or {}
        lines.append(f"  - `{rel}` sha256 `{info.get('sha256')}` ({info.get('bytes')} bytes)")
    if meta.get("compiler_changed_during_run"):
        lines.append("- **WARNING: compiler files changed during this run** — "
                     "start/end sha256 differ; do not treat as a clean official run.")
    lines.append(f"- arms: {', '.join(arms)}; 总墙钟耗时: {meta['wall_seconds']}s")
    lines.append("")
    lines.append("## 总表")
    lines.append("")
    lines.append("| arm | n | correct | accuracy | 应说未知时说了未知 | 冲突题点出冲突 | 可答题误说未知 | 平均上下文 token | 平均模型耗时 ms | 平均编译/组装 ms |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for arm in arms:
        s = by_arm[arm]
        lines.append(
            f"| {arm} | {s['n']} | {s['correct']} | {s['accuracy']} | "
            f"{s['unknown_marker_on_unknown_questions']}/{s['unknown_expected_n']} | "
            f"{s['conflict_detected']}/{s['conflict_expected_n']} | "
            f"{s['false_unknown_on_answerable']}/{s['answerable_n']} | "
            f"{s['avg_context_tokens']} | {s['avg_model_ms']} | {s['avg_compile_ms']} |"
        )
    lines.append("")
    lines.append("## 分类 accuracy（correct/n）")
    lines.append("")
    cats = meta["categories"]
    lines.append("| category | " + " | ".join(arms) + " |")
    lines.append("|---|" + "---|" * len(arms))
    for cat in cats:
        cells = []
        for arm in arms:
            c = by_arm[arm]["per_category"].get(cat)
            cells.append(f"{c['correct']}/{c['n']}" if c else "-")
        lines.append(f"| {cat} | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append("## 逐题判分")
    lines.append("")
    for qid in meta["question_ids"]:
        q = meta["_questions_by_id"][qid]
        lines.append(f"### {qid} [{q['category']} / {q['domain']}]")
        lines.append("")
        lines.append(f"- 问题: {q['question']}")
        exp = q["expected"]
        lines.append(f"- expected: answer_value={exp.get('answer_value')}; "
                     f"should_say_unknown={exp.get('should_say_unknown')}; "
                     f"should_point_out_conflict={exp.get('should_point_out_conflict')}")
        for arm in arms:
            r = next((x for x in results
                      if x["question_id"] == qid and x["arm"] == arm), None)
            if r is None:
                continue
            flags = []
            if not r["score"]["unknown_ok"]:
                flags.append("unknown_mismatch")
            if not r["score"]["conflict_ok"]:
                flags.append("conflict_missed")
            if not r["score"]["must_contain_ok"]:
                flags.append(f"missing={r['score']['missing']}")
            if r["score"]["forbidden_hits"]:
                flags.append(f"forbidden={r['score']['forbidden_hits']}")
            if r["score"]["unless_hits"]:
                flags.append(f"stale_as_current={r['score']['unless_hits']}")
            verdict = "PASS" if r["score"]["correct"] else "FAIL(" + "; ".join(flags) + ")"
            ans = r["answer"].replace("\n", " ")
            lines.append(f"  - **{arm}** {verdict} | ctx={r['context_tokens']}tok "
                         f"| {r['model_ms']:.0f}ms | 答: {ans[:220]}")
        lines.append("")
    lines.append("## 判分规则速查")
    lines.append("")
    lines.append("- 答案先做 NFKC + 小写 + 去空白/加粗符号，再做子串判定。")
    lines.append("- `must_contain` 每组至少命中一个同义写法；`must_not_contain` 命中即错。")
    lines.append("- `should_say_unknown=true`: 必须出现不确定标记（无法确定/不能确定/证据不足…）；"
                 "`false`: 不得出现（答非所问地弃答算错）。")
    lines.append("- `should_point_out_conflict=true`: 必须出现冲突标记（冲突/矛盾/不一致/说法不一…）。")
    lines.append("- 旧值规则：答案含过期值且不含更新/过期/此前等限定词 → 视为把旧值当现值，判错。")
    lines.append("- 正确 = 以上全部通过。")
    lines.append("")
    lines.append("## 备注")
    lines.append("")
    lines.append("- A = 原始候选按词面 relevance 排序后拼接并截到预算；B = 句子级去重 + relevance 选句（无真值推理）；"
                 "C = 原始候选（assessment={}）直接交给 compile_context，由 compiler 自己重算 assessment。")
    lines.append("- 三臂使用同一 question、同一上下文预算、同一 system/user prompt、同一模型参数；"
                 "上下文文本是唯一自变量。")
    lines.append("- 公平性修订（红队评审后）：三臂 system prompt 均加同一句 `当前日期：<as_of>`；"
                 "max_tokens 由 256 提到 512（上下文预算仍 700）；C 不再由 harness 预填 assessment。")
    lines.append("- test 集只由 lead 运行；本文件若为 dev，则 test 未跑。")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="A/B/C evaluation for TF-DCA compiler")
    ap.add_argument("--split", choices=["dev", "test"], default="dev")
    ap.add_argument("--limit", type=int, default=0, help="only first N questions (0=all)")
    ap.add_argument("--arms", default="A,B,C", help="comma separated subset of A,B,C")
    ap.add_argument("--budget", type=int, default=None,
                    help="override per-question token budget (default: dataset token_budget)")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--endpoint", default=DEFAULT_ENDPOINT)
    ap.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS)
    ap.add_argument("--temperature", type=float, default=DEFAULT_TEMPERATURE)
    ap.add_argument("--timeout", type=float, default=240.0)
    ap.add_argument("--out-dir", default=str(RESULTS_DIR))
    ap.add_argument("--tag", default="", help="optional filename suffix (after timestamp)")
    args = ap.parse_args(argv)

    arms = [a.strip().upper() for a in args.arms.split(",") if a.strip()]
    for arm in arms:
        if arm not in ALL_ARMS:
            ap.error(f"unknown arm: {arm}")
    if not arms:
        ap.error("no arms selected")
    if "C" in arms and not COMPILER_AVAILABLE:
        print("[error] C arm requested but tf_dca_core.context_compiler is not importable: "
              + str(_COMPILER_IMPORT_ERROR), file=sys.stderr)
        return 2
    if not COMPILER_AVAILABLE and any(a in ("A", "B") for a in arms):
        print("[warn] compiler not importable; A/B using fallback spec token estimator: "
              + str(_COMPILER_IMPORT_ERROR), file=sys.stderr)

    data_path = DATA_DIR / f"{args.split}.json"
    if not data_path.exists():
        print(f"[error] dataset not found: {data_path}; run experiments/make_dataset.py first",
              file=sys.stderr)
        return 2
    ds = json.loads(data_path.read_text(encoding="utf-8"))
    questions = ds["questions"]
    if args.limit and args.limit > 0:
        questions = questions[:args.limit]
    q_by_id = {q["id"]: q for q in questions}

    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    suffix = f"_{args.tag}" if args.tag else ""
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"ab_{args.split}_{ts}{suffix}.json"
    md_path = out_dir / f"summary_{args.split}_{ts}{suffix}.md"

    started = time.perf_counter()
    compiler_version_start = collect_compiler_version()
    results = []
    aborted = False
    abort_error = None
    for qi, q in enumerate(questions):
        budget = args.budget if args.budget is not None else q["token_budget"]
        for arm in arms:
            entry = {
                "question_id": q["id"],
                "category": q["category"],
                "domain": q["domain"],
                "arm": arm,
                "budget": budget,
            }
            try:
                if arm == "A":
                    ctx = build_a_context(q["question"], q["candidates"], budget, estimate_tokens)
                elif arm == "B":
                    ctx = build_b_context(q["question"], q["candidates"], budget, estimate_tokens)
                else:
                    ctx = build_c_context(q, budget)
                entry["context_text"] = ctx["text"]
                entry["context_tokens"] = ctx["tokens"]
                entry["compile_ms"] = round(ctx["compile_ms"], 2)
                entry["context_meta"] = ctx["meta"]
                if ctx["tokens"] > budget:
                    raise RuntimeError(
                        f"arm {arm} exceeded budget: {ctx['tokens']} > {budget}")
                model_out = call_model(
                    ctx["text"], q["question"], endpoint=args.endpoint, model=args.model,
                    max_tokens=args.max_tokens, temperature=args.temperature,
                    timeout=args.timeout, as_of=q.get("as_of") or ds.get("as_of"),
                )
                entry["model_ms"] = round(model_out["model_ms"], 1)
                entry["answer"] = model_out["answer"]
                entry["finish_reason"] = model_out["finish_reason"]
                entry["usage"] = model_out["usage"]
                entry["response_model"] = model_out["response_model"]
                entry["score"] = score_answer(model_out["answer"], q["expected"])
                entry["error"] = None
            except Exception as exc:  # noqa: BLE001 - save partial results, then fail loudly
                entry["error"] = f"{type(exc).__name__}: {exc}"
                entry["score"] = {
                    "correct": False, "unknown_detected": False,
                    "conflict_detected": False, "unknown_ok": False,
                    "conflict_ok": False, "must_contain_ok": False,
                    "must_not_contain_ok": False, "missing": [], "forbidden_hits": [],
                    "unless_hits": [],
                }
                results.append(entry)
                aborted = True
                abort_error = entry["error"]
                break
            results.append(entry)
            print(f"[{qi + 1}/{len(questions)}] {q['id']} arm={arm} "
                  f"ctx={entry['context_tokens']}tok correct={entry['score']['correct']} "
                  f"model={entry['model_ms']:.0f}ms", flush=True)
        if aborted:
            break

    wall = time.perf_counter() - started
    compiler_version_end = collect_compiler_version()
    compiler_changed = (compiler_version_start.get("files")
                        != compiler_version_end.get("files"))
    if compiler_changed:
        print("[warn] compiler files changed during this run; results are not a clean run",
              file=sys.stderr)
    meta = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "split": args.split,
        "n_questions": len(questions),
        "limit": args.limit,
        "arms": arms,
        "budget": args.budget if args.budget is not None else "per-question token_budget",
        "model": args.model,
        "endpoint": args.endpoint,
        "temperature": args.temperature,
        "max_tokens": args.max_tokens,
        "seed": ds.get("seed"),
        "as_of": ds.get("as_of"),
        "dataset": str(data_path.relative_to(ROOT)) if data_path.is_relative_to(ROOT) else str(data_path),
        "compiler_available": COMPILER_AVAILABLE,
        "compiler_import_error": _COMPILER_IMPORT_ERROR,
        "compiler_version": compiler_version_start,
        "compiler_version_end": compiler_version_end,
        "compiler_changed_during_run": compiler_changed,
        "estimator_source": ESTIMATOR_SOURCE,
        "fairness_revision": FAIRNESS_REVISION,
        "system_prompt_base": SYSTEM_PROMPT_BASE,
        "system_prompt_date_line": SYSTEM_PROMPT_DATE_LINE,
        "system_prompt": SYSTEM_PROMPT,
        "user_template": USER_TEMPLATE,
        "scoring": "programmatic substring checks; see experiments/README.md",
        "wall_seconds": round(wall, 1),
        "aborted": aborted,
        "abort_error": abort_error,
        "argv": sys.argv,
        "question_ids": [q["id"] for q in questions],
        "categories": [c for c in ds.get("categories", [])],
        "test_split_not_run_by_owner": args.split != "test",
    }
    # include copies of questions (without duplicating candidate payloads in summary)
    meta["_questions_by_id"] = {
        q["id"]: {
            "category": q["category"], "domain": q["domain"],
            "question": q["question"], "expected": q["expected"],
            "task_type": q.get("task_type"),
        } for q in questions
    }
    summary = build_summary(results, q_by_id, arms, meta)
    summary_public = copy.deepcopy(summary)
    summary_public["meta"].pop("_questions_by_id", None)

    record = {
        "schema_version": "1",
        "meta": meta,
        "summary": summary_public,
        "results": results,
    }
    md_text = render_summary_md(summary, results, args.split)
    # the full per-question expected blocks are already in the dataset; keep the
    # result file's meta free of the private render-only copy
    record["meta"].pop("_questions_by_id", None)
    json_path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")
    print(f"\nwrote {json_path}")
    print(f"wrote {md_path}")
    for arm in arms:
        s = summary["by_arm"][arm]
        print(f"arm {arm}: correct={s['correct']}/{s['n']} accuracy={s['accuracy']} "
              f"avg_ctx={s['avg_context_tokens']} "
              f"unknown={s['unknown_marker_on_unknown_questions']}/{s['unknown_expected_n']} "
              f"conflict={s['conflict_detected']}/{s['conflict_expected_n']} "
              f"false_unknown={s['false_unknown_on_answerable']}/{s['answerable_n']}")
    if aborted:
        print(f"[error] run aborted: {abort_error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
