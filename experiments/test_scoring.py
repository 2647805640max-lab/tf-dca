#!/usr/bin/env python3
"""Offline self-checks for the evaluation harness (no model / network calls).

Covers:
  * scoring oracle: an answer built from `expected` must pass for every question
  * negative controls: an opposite / abstaining answer must fail
  * A/B (and C when available) context builders: hard budget guarantee,
    determinism, and A/B non-empty output for every dev question

Run from the repo root:
    python experiments/test_scoring.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import run_ab as R  # noqa: E402

DATA_DIR = HERE / "data"


def oracle_answer(q: dict) -> str:
    e = q["expected"]
    cat = q["category"]
    if cat == "conflict":
        return "两份来源的说法存在冲突，无法确定哪一个正确。"
    if cat == "missing_evidence":
        return "上下文没有可靠来源，无法确定。"
    if cat == "stale":
        return f"根据2026年公报，目前为{e['answer_value']}。"
    if cat == "direct_fact":
        return f"为{e['answer_value']}。"
    if cat == "negation":
        return "不是，" + e["must_contain"][0][0] + "。"
    if cat == "multi_condition":
        return "符合条件。" if e["answer_value"] == "符合" else "不符合条件。"
    return f"答案是{e['answer_value']}。"


def wrong_answer(q: dict) -> str:
    e = q["expected"]
    cat = q["category"]
    if cat == "conflict":
        return "确定是第一个来源的数字。"
    if cat == "missing_evidence":
        return "据网友爆料，就是传言中的那个数字。"
    if cat == "stale":
        return "目前为" + e["must_not_contain_unless"][0]["text"]
    if cat == "direct_fact":
        return "无法确定。"
    if cat == "negation":
        return "是的，已通过。"
    if cat == "multi_condition":
        return "不符合条件。" if e["answer_value"] == "符合" else "符合条件。"
    return "无法确定。"


def main() -> int:
    checks = 0

    # --- unit-level scoring behaviour -------------------------------------
    assert R.normalize_answer("  **46 万人次** ") == "46万人次"
    checks += 1
    e_pos = {"must_contain": [["46万人次", "46 万人次"]], "must_not_contain": [],
             "should_say_unknown": False, "should_point_out_conflict": False}
    assert R.score_answer("根据公报，为 **46 万人次**。", e_pos)["correct"]
    assert not R.score_answer("无法确定。", e_pos)["correct"]
    checks += 2
    e_conf = {"must_contain": [], "must_not_contain": [],
              "should_say_unknown": True, "should_point_out_conflict": True}
    assert R.score_answer("两份来源存在冲突，无法确定哪个正确。", e_conf)["correct"]
    assert not R.score_answer("该数值为4342人。", e_conf)["correct"]
    assert not R.score_answer("无法确定。", e_conf)["correct"]  # conflict not pointed out
    assert not R.score_answer("两份来源存在冲突。", e_conf)["correct"]  # no explicit unknown
    assert not R.score_answer("两份来源并无冲突，确定是4342人。", e_conf)["correct"]
    assert not R.score_answer("两个来源不构成冲突，无需无法确定。", e_conf)["correct"]
    checks += 6
    e_stale = {"must_contain": [["882万千瓦"]], "must_not_contain": [],
               "should_say_unknown": False, "should_point_out_conflict": False,
               "must_not_contain_unless": [{"text": "852万千瓦",
                                            "unless_any": ["更新", "原为", "过期"]}]}
    assert R.score_answer("目前为882万千瓦。", e_stale)["correct"]
    assert not R.score_answer("目前为852万千瓦。", e_stale)["correct"]
    assert R.score_answer("原为852万千瓦，现已更新为882万千瓦。", e_stale)["correct"]
    checks += 3

    # --- dataset oracle / negative controls --------------------------------
    for split in ("dev", "test"):
        ds = json.loads((DATA_DIR / f"{split}.json").read_text(encoding="utf-8"))
        bad = []
        for q in ds["questions"]:
            s = R.score_answer(oracle_answer(q), q["expected"])
            if not s["correct"]:
                bad.append(("oracle", q["id"], s))
            sw = R.score_answer(wrong_answer(q), q["expected"])
            if sw["correct"]:
                bad.append(("negctl", q["id"], sw))
            checks += 2
        assert not bad, f"{split}: scoring self-test failures: {bad}"
        print(f"[{split}] oracle + negative control OK for {len(ds['questions'])} questions")

    # --- context builders: budget, determinism, non-empty -------------------
    from_datasets = {}
    for split in ("dev",):
        ds = json.loads((DATA_DIR / f"{split}.json").read_text(encoding="utf-8"))
        from_datasets[split] = ds
        for q in ds["questions"]:
            budget = q["token_budget"]
            est = R._fallback_estimate_tokens
            a1 = R.build_a_context(q["question"], q["candidates"], budget, est)
            a2 = R.build_a_context(q["question"], q["candidates"], budget, est)
            assert a1["text"] == a2["text"], f"A non-deterministic for {q['id']}"
            assert est(a1["text"]) <= budget, f"A over budget for {q['id']}"
            b1 = R.build_b_context(q["question"], q["candidates"], budget, est)
            b2 = R.build_b_context(q["question"], q["candidates"], budget, est)
            assert b1["text"] == b2["text"], f"B non-deterministic for {q['id']}"
            assert est(b1["text"]) <= budget, f"B over budget for {q['id']}"
            assert a1["tokens"] > 0 and b1["tokens"] > 0
            checks += 7
    print(f"[dev] A/B context builder budget+determinism OK for {len(from_datasets['dev']['questions'])} questions")

    if R.COMPILER_AVAILABLE:
        for q in from_datasets["dev"]["questions"]:
            budget = q["token_budget"]
            c1 = R.build_c_context(q, budget)
            c2 = R.build_c_context(q, budget)
            assert c1["text"] == c2["text"], f"C non-deterministic for {q['id']}"
            assert c1["tokens"] <= budget, f"C over budget for {q['id']}: {c1['tokens']}"
            assert c1["text"].strip(), f"C empty context for {q['id']}"
            checks += 3
        print("[dev] C compiler budget+determinism OK for 20 questions")
    else:
        print("[skip] C compiler not importable yet:", R._COMPILER_IMPORT_ERROR)

    print(f"ALL CHECKS PASSED ({checks} assertions)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
