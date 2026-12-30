# -*- coding: utf-8 -*-
"""A/B 离线实验:现状(B, 双份: 四区+L1装配指令+tf-dca 两工具) vs 去重化简(A, tf-dca 单一来源).

同一份快照、同一时刻，只改注入文本。
度量：注入 chars / estimate_tokens(heuristic-v1) / 重复提到的工具名次数 / 事实覆盖断言。
"""
import json
import os
import subprocess
import sys

WB = os.path.expanduser("~/projects/wb-workbench")
sys.path.insert(0, WB)

import pi_engine as pe  # noqa: E402
import context_regions as cr  # noqa: E402
from context_manager import estimate_tokens  # noqa: E402


def l1_arm_b():
    return pe.SYSTEM_PROMPT


def l1_arm_a():
    lines = pe.SYSTEM_PROMPT.split("\n")
    out = []
    for ln in lines:
        if "动态上下文装配" in ln:
            break
        if ln.startswith("A) wb-tools") or ln.startswith("B) wb-coding"):
            continue
        out.append(ln)
    # 公网只读那句保留、去掉多余空行
    body = "\n".join(x for x in out if x.strip())
    contract = ("上下文与真值由工具返回，按其档位作答:T/F/X/S/U 的结论只能引用不能自己判;"
                "给数字必须紧跟来源和日期;有冲突或全 U 时第一句就说明「没有可核验依据」。")
    return body + "\n" + contract


def resident(arm):
    regs = cr.build_resident()["regions"]
    parts = []
    for x in regs:
        t = x["text"]
        if arm == "A":
            t = "\n".join(l for l in t.split("\n") if not l.strip().startswith("- 铁律："))
        parts.append({"region": x["region"], "text": t})
    return parts


def mcp_tool_tokens():
    """tf_dca MCP server tools/list 的 schema 估 token(逐工具)。"""
    srv = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "pi-plugin", "tf_dca_mcp.py")
    p = subprocess.Popen([sys.executable, srv], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         text=True, encoding="utf-8")
    def send(o):
        p.stdin.write(json.dumps(o) + "\n"); p.stdin.flush()
        return json.loads(p.stdout.readline())
    send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "ab", "version": "1"}}})
    r = send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    p.terminate()
    out = {}
    for t in r["result"]["tools"]:
        out[t["name"]] = estimate_tokens(json.dumps(t, ensure_ascii=False))
    return out


def dup_probe(probe, texts):
    return sum(t.count(probe) for t in texts)


def main():
    b1, a1 = l1_arm_b(), l1_arm_a()
    rb, ra = resident("B"), resident("A")
    rb_txt = "\n\n".join(x["text"] for x in rb)
    ra_txt = "\n\n".join(x["text"] for x in ra)

    tools = mcp_tool_tokens()

    res = {
        "ts": "snapshot-20261223",
        "arm_B": {"l1_chars": len(b1), "l1_tokens": estimate_tokens(b1),
                  "l3_chars": len(rb_txt), "l3_tokens": estimate_tokens(rb_txt), "tf_tools_tokens": sum(tools.values())},
        "arm_A": {"l1_chars": len(a1), "l1_tokens": estimate_tokens(a1),
                  "l3_chars": len(ra_txt), "l3_tokens": estimate_tokens(ra_txt), "tf_tools_tokens": tools.get("tf_context", 0)},
        "tf_tools": tools,
    }
    B = res["arm_B"]; A = res["arm_A"]
    B["inject_tokens"] = B["l1_tokens"] + B["l3_tokens"]
    A["inject_tokens"] = A["l1_tokens"] + A["l3_tokens"]
    res["delta"] = {
        "l1_tokens_saved": B["l1_tokens"] - A["l1_tokens"],
        "l3_tokens_saved": B["l3_tokens"] - A["l3_tokens"],
        "inject_tokens_saved": B["inject_tokens"] - A["inject_tokens"],
        "inject_pct_saved": round(100.0 * (1 - A["inject_tokens"] / B["inject_tokens"]), 1),
        "tool_schema_tokens_saved": B["tf_tools_tokens"] - A["tf_tools_tokens"],
    }

    # 重复探针: 同一名字在注入文本里出现几次(去重前/后)
    probes = ["read_holdings", "truth_check", "picture_check", "search_notes", "铁律", "根据文档"]
    res["dup"] = {p: {"B": dup_probe(p, [b1, rb_txt]), "A": dup_probe(p, [a1, ra_txt])} for p in probes}

    # 事实覆盖断言:去重不能丢数值 / 丢工具 / 丢关键约束
    rules_line = [l for l in rb_txt.split("\n") if l.startswith("- 当前规则")][0]
    pairs = [kv for kv in rules_line.split("；") if "=" in kv]
    res["coverage"] = {
        "rule_pairs_total": len(pairs),
        "rule_pairs_kept_A": sum(1 for kv in pairs if kv.split("=")[-1].strip("；") in ra_txt),
        "tools_listed_B": rb_txt.count("(") + rb_txt.count("、"),
    }
    res["coverage"]["rules_all_kept"] = res["coverage"]["rule_pairs_kept_A"] == len(pairs)
    res["coverage"]["l1_ironlaw_kept"] = all(x in a1 for x in ["原生工具调用", "工具返回什么就说什么", "只能引用，不能改判"])

    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ab_offline_result.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    print("WROTE", out)
    print("--- arm A L1 (preview) ---")
    print(a1[:900])


if __name__ == "__main__":
    main()
