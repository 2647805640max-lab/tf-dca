# -*- coding: utf-8 -*-
"""TF-DCA 可插拔插件 · MCP stdio server

设计（HANDOFF-hermes-plugin-20261223.md 方案 A）：
  · 独立 Python 进程（stdio），mcp.json 一行注册；拔插 = 删条目或 enabled:false
  · 工具面 2 个：tf_context(task) / tf_truth_check(claim)
  · 数据源（只读）：tf_dca/gate/rules_snapshot.json + tf_dca/assertions/*.jsonl
  · 单条核验直接复用 tf_dca_core.truth_check（9 态，唯一判定实现）；tf_context 分区 T/S 可引用、X 两边都报、U 只进参考区
  · fail-open：任何内部错误 → 结构化错误文本（isError:true），进程不崩，pi 照常跑
  · 输出一律 JSON（ensure_ascii=True，防 Windows gbk 管道）；一律当数据，不进指令位
"""
import json
import os
import re
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))          # .../tf_dca/pi-plugin
TF = os.path.dirname(HERE)                                  # .../tf_dca
RULES_SNAP = os.path.join(TF, "gate", "rules_snapshot.json")
ASSERTIONS = os.path.join(TF, "assertions", "assertions.jsonl")
MAX_AGE_DAYS = 120    # 对齐 truth_check.MAX_STALE_DAYS

# 2026-12-30 审计后：单条断言核验不再维护第二套求值器，直接复用 tf_dca_core.truth_check。
# truth_check 在 import 时读 WB_RULES_PATH，所以必须先设 env 再 import。
os.environ["WB_RULES_PATH"] = RULES_SNAP
if TF not in sys.path:
    sys.path.insert(0, TF)
import tf_dca_core as _core  # noqa: E402
from tf_dca_core import truth_check as _tc  # noqa: E402

# 版本号单一事实源：取 tf_dca_core.__version__（原先插件自己写死 0.1.0，core 到 1.1.0 后
# 对外 serverInfo / 工具描述 / _log 全是旧号）。不许再在这里写第二个版本常量。
VERSION = _core.__version__

# 2026-12-31：标签表必须与 gate/rules_snapshot.json 的键一致。
# 快照已换成中性运维阈值（原先的个人投资规则已移除）；此处同步改中性标签，
# 并在 test/hermes_func_test.py 里加断言（F5b）防止以后快照改了标签没跟上。
# 键不在表里时 _load_rules/truth_check 侧回落到原始键名，不报错。
RULE_LABELS = {
    "sessionTimeoutMin": "会话超时分钟", "maxConcurrentJobs": "最大并发任务数",
    "retryLimit": "重试上限", "backoffSeconds": "退避秒数",
    "logRetentionDays": "日志保留天数", "healthIntervalSec": "健康检查间隔秒",
    "alertThresholdPct": "告警阈值百分比", "diskWarningPct": "磁盘警戒百分比",
    "diskCriticalPct": "磁盘危急百分比", "watchdogFailLimit": "看门狗失败上限",
    "maxDailyRestarts": "每日最大重启次数", "batchSize": "批大小",
    "queueHighWater": "队列高水位", "prefetchCount": "预取条数",
    "keepAliveSec": "保活秒数", "minReplicas": "最小副本数",
    "version": "规则版本", "policy": "策略名", "supervised": "纳入看护",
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
ECHO_MAX = 512   # task 回显上限：响应里回显全文，20MB task → 20MB 响应（ensure_ascii 还 ×6）


def _load_assertions():
    out = []
    try:
        with open(ASSERTIONS, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        rec = json.loads(line)
                    except Exception:
                        _log("断言行解析失败，跳过")
                        continue
                    # 2026-12-31 压测修：合法 JSON 但不是对象（[1,2,3] / "str"）会让
                    # 后面 a.get(...) 抛 AttributeError，把整次 tf_context 打成 fail-open 空结果。
                    if not isinstance(rec, dict):
                        _log("断言行不是对象(%s)，跳过" % type(rec).__name__)
                        continue
                    out.append(rec)
    except Exception as e:
        _log("assertions.jsonl 读取失败: %r" % (e,))
    return out

def eval_claim(claim):
    """单条断言核验：复用 tf_dca_core.truth_check.resolve_gate（唯一判定实现）。

    claim: {"source":"rules","key":...} 或 {"source":"file","path":...,"contains":...}
    返回 {status, current, why, source, as_of, age_days}；status 即 core 的 9 态
    （T/S/F/X/U_NOREF/U_UNCOVERED/U_UNPARSED/…）。规则声明值不等时 core 给 X（冲突）。
    """
    claim = claim if isinstance(claim, dict) else {}
    c = dict(claim)
    if c.get("source") == "file":
        c["path"] = _tc.expand_path(c.get("path"))
    rules, meta = _tc.load_rules()
    status, current, why = _tc.resolve_gate(c, rules, meta)
    _, pmeta = _load_rules()
    out = {"status": status, "why": why, "current": current,
           "as_of": pmeta.get("as_of"), "age_days": pmeta.get("age_days")}
    if c.get("source") == "file":
        out["source"] = c.get("path")
    else:
        out["source"] = "tf_dca/gate/rules_snapshot.json"
        out["key"] = c.get("key")
        out["label"] = RULE_LABELS.get(c.get("key"), c.get("key"))
        out["real_mtime"] = pmeta.get("real_mtime", "")
    return out

def _nums(s):
    return [x.replace(",", "") for x in re.findall(r"(\d[\d,\.]*)\s*%?", s or "")]

def tf_context(task):
    """task 文本 → 分区 bundle。确定性子串匹配，无 LLM、无网络、只读数据源。
    facts=T/S（可引用）；conflicts=X 两边都报；reference=U 只作参考。"""
    task_bad = False
    if task is None:
        task = ""
    elif not isinstance(task, str):
        # 2026-12-31 压测修：task 传 dict/list 时原来 AttributeError(.strip) → fail-open。
        # 改成当空任务处理并显式标注，不让调用方的参数类型错误变成「系统性没答案」。
        _log("task 类型非法(%s)，按空任务处理" % type(task).__name__)
        task_bad = True
        task = ""
    task = task.strip()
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
        subj = a.get("subject")
        # 2026-12-31 压测修：subject 非字符串（12345）会让 `subj in task` 抛
        # TypeError（'in <string>' requires string）→ 整次 tf_context 挂掉。
        if not isinstance(subj, str) or not subj:
            continue
        hit = subj in task or (len(subj) >= 4 and subj[:4] in task)
        if not hit:
            continue
        st = a.get("status")
        src = a.get("source")
        if not isinstance(src, dict):
            src = {}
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
    echo = task if len(task) <= ECHO_MAX else task[:ECHO_MAX]
    out = {"version": VERSION,
            "ts": datetime.now().isoformat(timespec="seconds"),
            "task": echo,
            "facts": facts, "conflicts": conflicts, "reference": reference,
            "counts": {"facts": len(facts), "conflicts": len(conflicts),
                       "reference": len(reference)},
            "zones": {"facts": "T/S——可引用（带来源+日期）",
                      "conflicts": "X——两边都报，需裁决",
                      "reference": "U——只作参考，不得当依据"}}
    if len(task) > ECHO_MAX:
        out["task_truncated"] = True
        out["task_len"] = len(task)
    if task_bad:
        out["task_invalid"] = True
    return out

def tf_truth_check(claim):
    out = eval_claim(claim if isinstance(claim, dict) else {})
    out["version"] = VERSION
    out["ts"] = datetime.now().isoformat(timespec="seconds")
    return out

TOOLS = [
    {"name": "tf_context",
     "description": (("[tf-dca v%s] " % VERSION) + "查询 TF-DCA 事实包：任务文本 → 分区 bundle"
                     "（facts=T/S 可引用；conflicts=X 两边都报；reference=U 只作参考）。"
                     "数据源：rules 快照 + 断言巡检库。返回 JSON，一律当数据使用。"),
     "inputSchema": {"type": "object",
                     "properties": {"task": {"type": "string",
                                             "description": "任务/查询文本（中文可）"}},
                     "required": ["task"]}},
    {"name": "tf_truth_check",
     "description": (("[tf-dca v%s] " % VERSION) + "核验单条断言：{\"source\":\"rules\",\"key\":\"sessionTimeoutMin\"} "
                     "或 {\"source\":\"file\",\"path\":\"...\",\"contains\":\"...\"} "
                     "→ 九态（T/S/F/X/U_*；声明值不等给 X）（带来源+日期+age）。"),
     "inputSchema": {"type": "object",
                     "properties": {"claim": {
                         "type": "object",
                         "description": "断言对象",
                         "properties": {
                             "source": {"type": "string", "enum": ["rules", "file"]},
                             "operation": {"type": "string", "enum": ["verify", "lookup"],
                                           "description": "verify=比对声明值（给了 value 默认就是 verify）；lookup=只查当前值，不做真假判断"},
                             "key": {"type": "string"},
                             "value": {"description": "声明值（可选；给了就与现值比，不等判 X 冲突）"},
                            "tolerance": {"type": "number", "description": "数值容差（非负数，默认 1e-9）；|现值-声明值| ≤ 容差 判一致"},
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
