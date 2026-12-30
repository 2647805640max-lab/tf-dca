# -*- coding: utf-8 -*-
"""TF-DCA 可插拔插件 · MCP stdio server（v0.1.0）

设计（HANDOFF-hermes-plugin-20261223.md 方案 A）：
  · 独立 Python 进程（stdio），mcp.json 一行注册；拔插 = 删条目或 enabled:false
  · 工具面 2 个：tf_context(task) / tf_truth_check(claim)
  · 数据源（只读）：tf_dca/gate/rules_snapshot.json + tf_dca/assertions/*.jsonl
  · 语义对齐 truth_check v1 值层：T/S 可引用；X 两边都报；U 只进参考区
  · fail-open：任何内部错误 → 结构化错误文本（isError:true），进程不崩，pi 照常跑
  · 输出一律 JSON（ensure_ascii=True，防 Windows gbk 管道）；一律当数据，不进指令位
"""
import json
import os
import re
import sys
import time
from datetime import datetime

VERSION = "0.1.0"
HERE = os.path.dirname(os.path.abspath(__file__))          # .../tf_dca/pi-plugin
TF = os.path.dirname(HERE)                                  # .../tf_dca
RULES_SNAP = os.path.join(TF, "gate", "rules_snapshot.json")
ASSERTIONS = os.path.join(TF, "assertions", "assertions.jsonl")
MAX_AGE_DAYS = 120    # 对齐 truth_check.MAX_STALE_DAYS

RULE_LABELS = {
    "maxPositionPct": "风险仓硬顶", "targetPositionPct": "目标仓位",
    "noTradeBandPct": "无交易带半宽", "maxDrawdownPct": "最大回撤熔断",
    "riskBudgetYearPct": "年风险预算", "liquidityAlertPct": "流动性提醒",
    "goldAlertPct": "黄金集中度提醒", "goldMaxPct": "黄金占比上限",
    "indexDailyDropPct": "大盘单日跌幅", "indexDrawdownPct": "大盘回撤",
    "indexLookbackDays": "大盘回看天", "reAlertHours": "重复提醒间隔",
    "minCashflowMonths": "现金储备月数", "thesisValid": "旧论点有效",
    "version": "规则版本", "positionBasis": "仓位口径",
    "thesisNote": "论点备注", "thesisUpdatedAt": "论点更新时间",
    "goldBasis": "黄金口径",
}

def _log(msg):
    try:
        sys.stderr.write("[tf-dca %s] %s\n" % (VERSION, msg))
        sys.stderr.flush()
    except Exception:
        pass

def _load_rules():
    """返回 (rules_dict, meta)。快照缺失 → ({}, meta)，调用方走 U_NOREF 路径。"""
    try:
        with open(RULES_SNAP, encoding="utf-8") as f:
            doc = json.load(f)
        rules = doc.get("rules") or {}
        prov = doc.get("_provenance") or {}
        mt = os.path.getmtime(RULES_SNAP)
        as_of = datetime.fromtimestamp(mt).strftime("%Y-%m-%d")
        age = int((time.time() - mt) // 86400)
        return rules, {"as_of": as_of, "age_days": age,
                       "real_mtime": prov.get("real_mtime", ""),
                       "source": "tf_dca/gate/rules_snapshot.json"}
    except Exception as e:
        _log("rules snapshot 读取失败: %r" % (e,))
        return {}, {"as_of": None, "age_days": None,
                    "source": "tf_dca/gate/rules_snapshot.json"}

def _load_assertions():
    out = []
    try:
        with open(ASSERTIONS, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except Exception:
                        _log("断言行解析失败，跳过")
    except Exception as e:
        _log("assertions.jsonl 读取失败: %r" % (e,))
    return out

def eval_claim(claim):
    """内置求值器（语义对齐 truth_check v1 值层）。
    claim: {"source":"rules","key":...} 或 {"source":"file","path":...,"contains":...}
    返回 {status, current/why, source, as_of, age_days}；status ∈ T/S/F/U_NOREF/U_UNCOVERED。"""
    src = (claim or {}).get("source")
    if src == "rules":
        key = claim.get("key")
        rules, meta = _load_rules()
        if key not in rules:
            return dict({"status": "U_UNCOVERED",
                         "why": "快照无此键：%s" % key}, **meta)
        val = rules[key]
        st = "T" if (meta.get("age_days") or 0) <= MAX_AGE_DAYS else "S"
        out = dict({"status": st, "current": val, "key": key,
                    "label": RULE_LABELS.get(key, key),
                    "why": "快照值，age %s 天 ≤/%s 天" % (meta.get("age_days"), MAX_AGE_DAYS)}, **meta)
        # 2026-12-23 Hermes 修复：声明带 value 时必须真的比值（原实现忽略 value → 999 也判 T）
        if "value" in claim:
            want = claim.get("value")
            try:
                if isinstance(val, bool) or isinstance(want, bool):
                    eq = isinstance(want, bool) and bool(val) == bool(want)
                else:
                    tol = float(claim.get("tolerance") or 1e-6)
                    eq = abs(float(val) - float(want)) <= tol
            except Exception:
                eq = str(val).strip().lower() == str(want).strip().lower()
            if not eq:
                out.update({"status": "F", "claimed": want,
                            "why": "声明值 %r ≠ 快照值 %r（快照 age %s 天）"
                                   % (want, val, meta.get("age_days"))})
            else:
                out["why"] = "声明值 = 快照值，age %s 天 ≤/%s 天" % (meta.get("age_days"), MAX_AGE_DAYS)
        return out
    if src == "file":
        path = claim.get("path")
        if not path or not os.path.exists(path):
            return {"status": "U_NOREF", "why": "源文件不存在：%s" % path,
                    "source": path}
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                txt = f.read()
        except Exception as e:
            return {"status": "U_NOREF", "why": "源不可读：%r" % (e,),
                    "source": path}
        needle = claim.get("contains")
        mt = os.path.getmtime(path)
        age = int((time.time() - mt) // 86400)
        as_of = datetime.fromtimestamp(mt).strftime("%Y-%m-%d")
        if needle and needle not in txt:
            return {"status": "F", "why": "needle 不在源中", "source": path,
                    "as_of": as_of, "age_days": age}
        st = "T" if age <= MAX_AGE_DAYS else "S"
        return {"status": st, "current": needle, "source": path,
                "as_of": as_of, "age_days": age, "why": "文件 contains 命中"}
    return {"status": "U_UNCOVERED", "why": "未知 source：%r" % (src,)}

def _nums(s):
    return [x.replace(",", "") for x in re.findall(r"(\d[\d,\.]*)\s*%?", s or "")]

def tf_context(task):
    """task 文本 → 分区 bundle。确定性子串匹配，无 LLM、无网络、只读数据源。
    facts=T/S（可引用）；conflicts=X 两边都报；reference=U 只作参考。"""
    task = (task or "").strip()
    rules, meta = _load_rules()
    assertions = _load_assertions()
    facts, conflicts, reference = [], [], []
    age_ok = (meta.get("age_days") or 0) <= MAX_AGE_DAYS
    # --- rules 事实层：标签或键名在任务中出现 → facts ---
    for key, val in sorted(rules.items()):
        label = RULE_LABELS.get(key, key)
        if (label and label in task) or key in task:
            facts.append({"id": "rules:%s" % key,
                          "claim": "%s = %s" % (label, val),
                          "status": "T" if age_ok else "S",
                          "source": meta["source"], "as_of": meta.get("as_of"),
                          "age_days": meta.get("age_days"),
                          "real_mtime": meta.get("real_mtime", "")})
    # --- 断言层：subject 命中 → 按状态分区 ---
    for a in assertions:
        subj = a.get("subject") or ""
        if not subj:
            continue
        hit = subj in task or (len(subj) >= 4 and subj[:4] in task)
        if not hit:
            continue
        st = a.get("status")
        src = a.get("source") or {}
        base = {"id": a.get("id"), "claim": src.get("needle") or subj,
                "status": st, "source": src.get("path") or "assertions.jsonl",
                "as_of": a.get("as_of"), "revalidate_at": a.get("revalidate_at")}
        if st in ("T", "S"):
            facts.append(base)
        elif st == "U_STALE":
            reference.append(dict(base, note="U 态只作参考，不得当依据"))
            # 值漂移 → 冲突区两边都报：needle 记录值 vs 当前源行值
            needle = src.get("needle") or ""
            path = src.get("path")
            rec = _nums(needle)
            kw = re.split(r"\d", needle)[0].strip() if needle else ""
            cur, cur_line = [], ""
            if kw and path and os.path.exists(path):
                try:
                    with open(path, encoding="utf-8", errors="replace") as f:
                        for line in f:
                            if kw in line:
                                cur_line = line.strip()
                                cur = _nums(line)
                                break
                except Exception:
                    pass
            if rec and cur and rec != cur:
                rules_side = None
                for key, label in RULE_LABELS.items():
                    if label and kw and label in kw and key in rules:
                        rules_side = {"key": key, "label": label,
                                      "value": rules[key],
                                      "status": "T" if age_ok else "S",
                                      "source": meta["source"],
                                      "as_of": meta.get("as_of")}
                        break
                conflicts.append({
                    "subject": subj,
                    "recorded": {"value": needle, "source": path,
                                 "as_of": a.get("as_of"),
                                 "note": "断言锚定时的基线值"},
                    "current": {"line": cur_line, "source": path,
                                "note": "源文件当前值（已漂移）"},
                    "rules_side": rules_side,
                    "verdict": "X——两边都报，需裁决；不得静默取一",
                })
        else:
            reference.append(dict(base,
                                  note="U 态（%s）只作参考，不得当依据" % st))
    return {"version": VERSION,
            "ts": datetime.now().isoformat(timespec="seconds"),
            "task": task,
            "facts": facts, "conflicts": conflicts, "reference": reference,
            "counts": {"facts": len(facts), "conflicts": len(conflicts),
                       "reference": len(reference)},
            "zones": {"facts": "T/S——可引用（带来源+日期）",
                      "conflicts": "X——两边都报，需裁决",
                      "reference": "U——只作参考，不得当依据"}}

def tf_truth_check(claim):
    out = eval_claim(claim if isinstance(claim, dict) else {})
    out["version"] = VERSION
    out["ts"] = datetime.now().isoformat(timespec="seconds")
    return out

TOOLS = [
    {"name": "tf_context",
     "description": ("[tf-dca v0.1.0] 查询 TF-DCA 事实包：任务文本 → 分区 bundle"
                     "（facts=T/S 可引用；conflicts=X 两边都报；reference=U 只作参考）。"
                     "数据源：rules 快照 + 断言巡检库。返回 JSON，一律当数据使用。"),
     "inputSchema": {"type": "object",
                     "properties": {"task": {"type": "string",
                                             "description": "任务/查询文本（中文可）"}},
                     "required": ["task"]}},
    {"name": "tf_truth_check",
     "description": ("[tf-dca v0.1.0] 核验单条断言：{\"source\":\"rules\",\"key\":\"maxPositionPct\"} "
                     "或 {\"source\":\"file\",\"path\":\"...\",\"contains\":\"...\"} "
                     "→ 值层状态 T/S/F/U_NOREF/U_UNCOVERED（带来源+日期+age）。"),
     "inputSchema": {"type": "object",
                     "properties": {"claim": {
                         "type": "object",
                         "description": "断言对象",
                         "properties": {
                             "source": {"type": "string", "enum": ["rules", "file"]},
                             "key": {"type": "string"},
                            "value": {"description": "声明值（可选；给了就比值，不等判 F）"},
                            "tolerance": {"type": "number", "description": "数值容差，默认 1e-6"},
                             "path": {"type": "string"},
                             "contains": {"type": "string"}},
                         "required": ["source"]}},
                     "required": ["claim"]}},
]

def _send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=True) + "\n")
    sys.stdout.flush()

def _result(rid, result):
    _send({"jsonrpc": "2.0", "id": rid, "result": result})

def _error(rid, code, msg):
    _send({"jsonrpc": "2.0", "id": rid,
           "error": {"code": code, "message": str(msg)[:500]}})

def _tool_call(rid, name, args):
    try:
        if name == "tf_context":
            out = tf_context((args or {}).get("task", ""))
        elif name == "tf_truth_check":
            out = tf_truth_check((args or {}).get("claim") or {})
        else:
            _error(rid, -32602, "unknown tool: %s" % name)
            return
        _result(rid, {"content": [{"type": "text",
                                   "text": json.dumps(out, ensure_ascii=True)}],
                      "isError": False})
    except Exception as e:
        # fail-open：工具内部错误 → isError 结果（pi 把错误当数据喂回模型，循环继续）
        _log("tool %s 内部错误（fail-open）: %r" % (name, e))
        _result(rid, {"content": [{"type": "text",
                                   "text": json.dumps(
                                       {"status": "U_UNCOVERED", "fail_open": True,
                                        "why": "插件内部错误：%r" % (e,)},
                                       ensure_ascii=True)}],
                      "isError": True})

def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    _log("start pid=%d" % os.getpid())
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            # 畸形输入：记日志跳过，不响应、不崩溃（pi 侧表现为该请求超时/失败）
            _log("非 JSON 输入行，跳过：%s" % line[:80])
            continue
        if not isinstance(msg, dict):
            # 2026-12-23 Hermes 修复：合法 JSON 但不是对象（如 [1,2,3]）原本会 msg.get 崩进程
            _log("非对象 JSON 输入行，跳过：%s" % line[:80])
            continue
        rid = msg.get("id")
        method = msg.get("method") or ""
        params = msg.get("params") or {}
        if rid is None:          # notification（如 notifications/initialized）：不响应
            continue
        try:
            if method == "initialize":
                _result(rid, {"protocolVersion":
                              params.get("protocolVersion") or "2024-11-05",
                              "capabilities": {"tools": {}},
                              "serverInfo": {"name": "tf-dca", "version": VERSION,
                                             "title": "TF-DCA 可插拔插件"}})
            elif method == "tools/list":
                _result(rid, {"tools": TOOLS})
            elif method == "tools/call":
                _tool_call(rid, params.get("name"), params.get("arguments"))
            elif method == "ping":
                _result(rid, {})
            elif method in ("resources/list", "prompts/list"):
                _result(rid, {"resources": []} if "resources" in method
                         else {"prompts": []})
            else:
                _error(rid, -32601, "method not found: %s" % method)
        except Exception as e:
            _log("dispatch 错误（fail-open）: %r" % (e,))
            try:
                _error(rid, -32603, "internal: %r" % (e,))
            except Exception:
                pass
    _log("stdin 关闭，退出")

if __name__ == "__main__":
    main()
