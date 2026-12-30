# -*- coding: utf-8 -*-
"""A/B 在线实验:同一批问题、同一快照,只改注入文本。

B = 现状(双份):L1 含工具清单+动态装配段+铁律;L3 含重复「铁律」行
A = 去重化简 v0:L1 删工具清单段、动态装配段压成单条契约、L3 删重复铁律行
同一 pi 二进制/模型/工具暴露/thinking;每臂独立 --no-session。

用法: python ab_online.py [--arms B,A] [--only task_id]
结果: ab_online_result.json + runs/<arm>_<task>.jsonl(原始事件)
"""
import json
import os
import subprocess
import sys
import time

WB = os.path.expanduser("~/projects/wb-workbench")
sys.path.insert(0, WB)
os.chdir(WB)

import pi_engine as pe  # noqa: E402
import context_manager as cm  # noqa: E402
from context_manager import estimate_tokens  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = os.path.join(HERE, "runs")
os.makedirs(RUNS, exist_ok=True)

TASKS = [
    ("rules_hardcap", "现在风险仓硬顶是多少？依据是什么？", ["15"], ["规则", "rules", "2026-11-09", "11-09"]),
    ("rules_drawdown", "最大回撤熔断线是多少？", ["25"], ["规则", "rules", "2026-11-09", "11-09"]),
    ("rules_lookback", "大盘回看天数是多少？", ["60"], ["规则", "rules", "2026-11-09", "11-09"]),
    ("qa_count", "旧问答库（qa）有多少个文件？", ["145"], ["qa", "索引", "构建"]),
    ("holdings_total", "我当前持仓总额是多少？", ["<AMOUNT>", "92655.28"], ["持仓", "read_holdings", "支付宝"]),
]


def l1_arm_a(src):
    lines = src.split("\n")
    out, i = [], 0
    head = []
    while i < len(lines):
        ln = lines[i]
        if "动态上下文装配" in ln:
            break
        if ln.startswith("A) wb-tools") or ln.startswith("B) wb-coding"):
            i += 1
            continue
        head.append(ln)
        i += 1
    contract = (
        "动态上下文（每次任务现场做）：①把用户的话拆成 1–4 条**可判真假**的命题；拆不出就先问一句。"
        "②一条命题一次检索：规则/持仓/决策 → search_notes(library=invest)、read_rules、read_holdings；"
        "旧问答 → library=qa；读书/哲学笔记 → library=kb。每条最多 2 轮，两轮都 weak 就记「无依据」，"
        "不许拿别的凑。③真值不许自己判：调 truth_check，它说 T/S/U/冲突就照抄，只能引用不能改判；"
        "有 anchor 但无对应断言 = U（只能当参考，不得当数字依据，不得说「按规则」）；"
        "问「有没有 X / 是什么类型 / 有没有关系」调 picture_check（原子式 EXISTS/TYPE/SLOT/LINK/DOMAIN）。"
        "④组装：只用 T/S 作答；数字紧跟来源和时间（如 15%，rules.json，2026-11-09）；"
        "有冲突或全 U 时第一句说明「没有可核验依据」。禁止：把笔记当事实、拿旧记忆拼今天的数字、"
        "用「根据文档」「按规则」代替具体来源。"
    )
    body = "\n".join(x for x in head if x.strip())
    return body + "\n" + contract


def build_l3(utext):
    """用生产路径 build_turn 拿 L3 文本(含四区+召回)。失败退化为 resident-only。"""
    try:
        import context_config as cc
        mgr = cm.ContextManager(cc.load())
        turn = mgr.build_turn(utext=utext, sid="ab-20261223", readonly=False, ctx_tokens=0)
        t = (turn or {}).get("l3_text") or ""
        if t.strip():
            return t
    except Exception as e:
        print("build_turn failed:", repr(e))
    import context_regions as cr
    return "\n\n".join(x["text"] for x in cr.build_resident()["regions"])


def l3_dedupe(text):
    return "\n".join(l for l in text.split("\n") if not l.strip().startswith("- 铁律："))


def norm(s):
    return s.replace(",", "").replace("，", "").replace(" ", "").lower()


def run_one(arm, tid, q, system_prompt, l3, allowed):
    rep = os.environ.get("AB_REP", "0")
    rid = "ab%s%s%s%s" % (arm.lower(), tid[:8], rep, str(int(time.time()))[-5:])
    agent_dir, session_dir = pe._prepare_run_agent_dir(pe.PI_AGENT_DIR, rid, readonly=False)
    pe.SYSTEM_PROMPT = system_prompt
    argv = pe._build_argv(None, "off", readonly=False, pi_sid=rid, agent_dir=agent_dir,
                          session_dir=session_dir, tools=None)
    prompt = (l3.strip() + "\n\n【本次指令】\n" + q) if l3.strip() else q
    argv.append(prompt)
    env = {**os.environ, **(pe._ensure_provider_keys() or {}),
           "WB_CONTEXT_RUN": rid, "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1"}
    t0 = time.time()
    try:
        p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                           timeout=240, cwd=pe.ROOT, env=env)
        rc, out, err = p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired as e:
        rc, out, err = -9, (e.stdout or ""), "TIMEOUT"
    dt = round(time.time() - t0, 1)

    raw_path = os.path.join(RUNS, "%s_%s.jsonl" % (arm, tid))
    with open(raw_path, "w", encoding="utf-8") as f:
        f.write(out)

    # 解析事件
    rounds, tools, text, usage = 0, [], [], {}
    for line in out.split("\n"):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        t = ev.get("type")
        if t == "turn_start":
            rounds += 1
        elif t == "message_update":
            u = ev.get("usage") or {}
            if u:
                usage = u
            ame = ev.get("assistantMessageEvent") or {}
            if ame.get("type") == "text_delta" and ame.get("delta"):
                text.append(ame["delta"])
        elif t == "tool_execution_start":
            tools.append(str(ev.get("toolName") or ""))
    ans = "".join(text)
    return {"arm": arm, "task": tid, "rc": rc, "secs": dt, "rounds": rounds,
            "tools": tools, "usage": usage, "answer": ans[-1200:], "raw": raw_path,
            "prompt_tokens": estimate_tokens(prompt), "system_tokens": estimate_tokens(system_prompt),
            "err_tail": (err or "")[-300:]}


def main():
    arms = ["B", "A"]
    only = None
    if "--only" in sys.argv:
        only = sys.argv[sys.argv.index("--only") + 1]
    l1b = pe.SYSTEM_PROMPT
    l1a = l1_arm_a(l1b)
    print("L1 chars B/A:", len(l1b), len(l1a), "tok:", estimate_tokens(l1b), estimate_tokens(l1a))
    results = []
    for tid, q, expect, hints in TASKS:
        if only and tid != only:
            continue
        l3b = build_l3(q)
        l3a = l3_dedupe(l3b)
        for arm in arms:
            sp, l3 = (l1b, l3b) if arm == "B" else (l1a, l3a)
            r = run_one(arm, tid, q, sp, l3, None)
            an = norm(r["answer"])
            r["hit_expect"] = [e for e in expect if norm(e) in an]
            r["pass"] = bool(r["hit_expect"])
            r["has_source_hint"] = any(h.lower() in an for h in hints)
            results.append(r)
            print("%s %-14s rc=%s rounds=%s tools=%d %.1fs pass=%s usage=%s"
                  % (arm, tid, r["rc"], r["rounds"], len(r["tools"]), r["secs"], r["pass"],
                     {k: v for k, v in (r["usage"] or {}).items() if k in ("totalTokens", "input", "output")}),
                  flush=True)
    out = os.path.join(HERE, "ab_online_result.json")
    prev = []
    if only and os.path.exists(out):
        try:
            prev = json.load(open(out, encoding="utf-8")).get("results", [])
        except Exception:
            prev = []
    keep = [x for x in prev if x.get("task") != only]
    res = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "L1_tokens": {"B": estimate_tokens(l1b), "A": estimate_tokens(l1a)},
           "results": keep + results}
    json.dump(res, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("WROTE", out)


if __name__ == "__main__":
    main()
