#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tf_dca M3 测量：动态上下文装配消耗 -> assembly_log.jsonl。
对应 tf_dca_design_v1.md §9 / §12-M3。仅标准库；C 盘只读，日志落本脚本目录。
用法: python measure_assembly.py [--server URL] [--dump FILE] [--no-log]
"""
import argparse, json, math, re, statistics, urllib.request
from collections import Counter
from datetime import datetime
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

_CJK = re.compile(r"[⺀-鿿豈-﫿　-〿＀-￯]")
ZONE_RE = re.compile(r"^【(.+?)】")


def heur(text):
    """heuristic-v1：与 context_manager.estimate_tokens 同公式。"""
    if not text:
        return 0
    cjk = len(_CJK.findall(text))
    return int(math.ceil(cjk * 0.65 + (len(text) - cjk) / 3.6))


def http_json(url, payload=None, timeout=8):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def tokenize_exact(text, server):
    try:
        d = http_json(server.rstrip("/") + "/tokenize", {"content": text}, timeout=20)
        toks = d.get("tokens")
        return len(toks) if isinstance(toks, list) else None
    except Exception:
        return None


def probe_server(server):
    last = "unreachable"
    for path in ("/props", "/health"):
        try:
            http_json(server.rstrip("/") + path, timeout=5)
            return True, {"endpoint": path}
        except Exception as e:
            last = str(e)[:120]
    return False, {"error": last}


def agg(vals):
    vals = [float(v) for v in vals if isinstance(v, (int, float))]
    if not vals:
        return {"n": 0}
    s = sorted(vals)
    q = lambda p: s[min(len(s) - 1, max(0, int(round(p * (len(s) - 1)))))]
    return {"n": len(vals), "avg": round(statistics.fmean(vals), 1),
            "p50": q(0.5), "p95": q(0.95), "max": s[-1]}


def load_turns(path):
    try:
        return _load_turns(path)
    except OSError as e:
        print("  [skip] unreadable:", path, "-", type(e).__name__)
        return []


def _load_turns(path):
    rows = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get("event") == "turn_prepare":
            rows.append(d)
    return rows


def sessions_stats(sessions_dir):
    try:
        return _sessions_stats(sessions_dir)
    except OSError as e:
        print("  [skip] unreadable:", sessions_dir, "-", type(e).__name__)
        return [], Counter(), 0


def _sessions_stats(sessions_dir):
    per, tool_tot, ts_turns = [], Counter(), 0
    if not sessions_dir.exists():
        return per, tool_tot, ts_turns
    for f in sorted(sessions_dir.glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
        msgs = d.get("messages") or []
        n_user = sum(1 for m in msgs if m.get("role") == "user")
        calls = 0
        for m in msgs:
            if m.get("role") != "assistant":
                continue
            tools = (m.get("meta") or {}).get("tools") or []
            calls += len(tools)
            tool_tot.update(tools)
            if "tool_search" in tools:
                ts_turns += 1
        if n_user or calls:
            per.append({"sid": d.get("id") or f.stem, "n_user": n_user, "tool_calls": calls})
    return per, tool_tot, ts_turns


def dump_zones(path, server):
    text = path.read_text(encoding="utf-8", errors="replace")
    zones, cur, buf = [], "(头部)", []
    for line in text.splitlines(keepends=True):
        m = ZONE_RE.match(line)
        if m:
            if buf:
                zones.append((cur, "".join(buf)))
            cur, buf = m.group(1), [line]
        else:
            buf.append(line)
    if buf:
        zones.append((cur, "".join(buf)))
    out = []
    for name, zt in zones:
        ex = tokenize_exact(zt, server) if server else None
        out.append({"zone": name, "chars": len(zt), "tokens_exact": ex,
                    "tokens_heur": heur(zt),
                    "tokens": ex if ex is not None else heur(zt),
                    "is_est": ex is None})
    return out


def main():
    ap = argparse.ArgumentParser(description="tf_dca M3 装配消耗测量")
    ap.add_argument("--wb-root", default="<WB_ROOT>")
    ap.add_argument("--server", default="http://127.0.0.1:18102")
    ap.add_argument("--out", default=None)
    ap.add_argument("--dump", default=None)
    ap.add_argument("--snapshot", default=None)
    ap.add_argument("--no-log", action="store_true")
    a = ap.parse_args()
    wb = Path(a.host_root)
    out = Path(a.out) if a.out else Path(__file__).resolve().parent / "assembly_log.jsonl"
    here = datetime.now().astimezone().isoformat(timespec="seconds")

    ok, info = probe_server(a.server)
    sample = "动态上下文装配测量样本：持仓 <AMOUNT> 元（holdings.json，2026-12-22）。The quick brown fox 16.384k tokens."
    ex_s = tokenize_exact(sample, a.server) if ok else None
    he_s = heur(sample)
    if ok and ex_s is None:
        ok = False
        info = {"note": "/props 可达但 /tokenize 不可用（404，2026-12-23 实测）", **info}
    print("== 1) /tokenize 验证 ==")
    print(json.dumps({"server": a.server, "reachable": ok, "probe": info,
                      "sample_exact": ex_s, "sample_heur": he_s,
                      "exact_over_heur": round(ex_s / he_s, 3) if ex_s else None},
                     ensure_ascii=False))

    turns = load_turns(wb / "state/context/metrics.jsonl")
    real = [r for r in turns if r.get("sid") not in ("sim-sid", "", None)]
    sim = len(turns) - len(real)
    snap_fb = None
    if not real and a.snapshot:
        try:
            snap_fb = json.loads(Path(a.snapshot).read_text(encoding="utf-8"))
            print("  [info] using staged snapshot:", a.snapshot)
        except Exception as e:
            print("  [warn] snapshot read failed:", e)

    def lay(key):
        return agg([r.get(key) for r in real if isinstance(r.get(key), (int, float))])

    layers = {k: lay(k) for k in ("l1_static", "l2_tools", "l3_injected", "l3_resident",
                                  "l3_recall", "projected_upper", "build_ms", "recall_n")}

    def getv(r, key):
        led = r.get("ledger")
        if isinstance(led, dict) and key in led:
            return led.get(key)
        return r.get(key)

    def lay_pos(key):
        vals = [float(getv(r, key)) for r in real
                if isinstance(getv(r, key), (int, float)) and getv(r, key) > 0]
        return agg(vals)

    actual = {"actual_ctx_last_turn": lay_pos("actual_ctx_last_turn"),
              "projected_upper_gt0": lay_pos("projected_upper")}
    handoff_chars = lay("handoff_chars")
    tpt = agg([len(r.get("tools_selected") or []) for r in real])
    gate = Counter()
    for r in real:
        gate.update(((r.get("gate_counts") or {}).get("counts") or {}))
    print("== 2) metrics 各层分布（heuristic-v1 估算）==")
    print(json.dumps({"n_turns_real": len(real), "n_turns_sim": sim, "layers": layers, "actual_gt0": actual,
                      "handoff_chars": handoff_chars, "tools_selected_per_turn": tpt,
                      "gate_counts": dict(gate)}, ensure_ascii=False))

    per, tool_tot, ts_turns = sessions_stats(wb / "state/sessions")
    calls = [p["tool_calls"] for p in per]
    per_task = [p["tool_calls"] / p["n_user"] for p in per if p["n_user"]]
    print("== 3) sessions 工具调用统计 ==")
    print(json.dumps({"n_sessions": len(per), "tool_calls_total": sum(calls),
                      "per_session": agg(calls), "per_user_task": agg(per_task),
                      "tool_search_turns": ts_turns,
                      "top_tools": tool_tot.most_common(10)}, ensure_ascii=False))

    cal = None
    hdir = wb / "state/handoff"
    try:
        hfiles = sorted(hdir.glob("*.md"), key=lambda p: p.stat().st_mtime) if hdir.exists() else []
    except OSError:
        hfiles = []
    if hfiles:
        t = hfiles[-1].read_text(encoding="utf-8", errors="replace")
        ex = tokenize_exact(t, a.server) if ok else None
        cal = {"file": hfiles[-1].name, "chars": len(t), "tokens_exact": ex,
               "tokens_heur": heur(t),
               "exact_over_heur": round(ex / heur(t), 3) if ex else None}
    print("== 4) handoff 实文校准 ==")
    print(json.dumps(cal, ensure_ascii=False))

    zone_rows = dump_zones(Path(a.dump), a.server if ok else None) if a.dump else None
    if zone_rows:
        print("== 5) 每区真实分布（--dump）==")
        for z in zone_rows:
            print(json.dumps(z, ensure_ascii=False))

    if not a.no_log:
        out.parent.mkdir(parents=True, exist_ok=True)
        rec = {
            "ts": here,
            "task_id": "AGG-" + datetime.now().strftime("%Y%m%d"),
            "task_type": "meta-measure",
            "n_props": None,
            "n_recalls": layers["recall_n"].get("avg"),
            "tier_dist": None,
            "per_zone_tokens": {
                "l1_static_avg": layers["l1_static"].get("avg"),
                "l2_tools_avg": layers["l2_tools"].get("avg"),
                "l3_resident_avg": layers["l3_resident"].get("avg"),
                "l3_recall_avg": layers["l3_recall"].get("avg"),
                "handoff_chars_avg": handoff_chars.get("avg"),
                **({"dump_zones": {z["zone"]: z["tokens"] for z in zone_rows}} if zone_rows else {}),
            },
            "tool_calls": {"per_turn_avg": tpt.get("avg"),
                           "per_session_avg": agg(calls).get("avg"),
                           "per_user_task_avg": agg(per_task).get("avg"),
                           "total": sum(calls)},
            "total_tokens": actual["actual_ctx_last_turn"].get("avg") or layers["projected_upper"].get("avg") or ((snap_fb.get("context") or {}).get("avg_context_tokens") if snap_fb else None),
            "total_tokens_basis": ("ledger.actual_ctx_last_turn avg>0（msgs_tokens 估算链，写入端未核验→U）" if actual["actual_ctx_last_turn"].get("avg") else ("projected_upper_avg（heuristic-v1 估算）" if layers["projected_upper"].get("avg") else "snapshot.json context.avg_context_tokens（msgs_tokens 估算，context_metrics.py:100+agent.py:1129）")),
            "tokens_is_est": zone_rows is None,
            "node": "pi",
            "latency_ms": {"build_p50": layers["build_ms"].get("p50"),
                           "build_p95": layers["build_ms"].get("p95")},
            "extras": {"tokenize_ok": ok, "probe": info, "calibration": cal,
                       "n_turns_real": len(real), "n_sessions": len(per),
                       "metrics_src": str(wb / "state/context/metrics.jsonl")},
        }
        with out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print("== 6) 已写入 ==", str(out))


if __name__ == "__main__":
    main()
