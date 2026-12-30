# -*- coding: utf-8 -*-
"""Truth Gate —— 维特根斯坦式真值函数 / 命题核验的**多态接入选择器**（v1.0, 2026-12-21）

定位（方案 §7）：它是「接入形式选择器和冲突检测器」，不是信息黑洞。
  · 命题化：EXISTS / TYPE / SLOT / LINK / DOMAIN（picture_logic 的可执行图像论）
  · 值层断言：truth_check.resolve_gate（rules.json / 文件）
  · 多态输出 9 态：
      T / F / X / S / U_NOREF / U_UNPARSED / U_UNCOVERED / U_STALE / U_TIMEOUT
  · 每态对应门控动作（见 GATE_ACTIONS）与真值因子（打分用）
  · shadow 模式只记录不动注入；active 才按分桶/真值态决定 原文/摘要/指针/降级/丢弃
  · 同一命题短时间不重复核验（TTL 缓存）；超时 → U_TIMEOUT 并降级原文+标记

关键修复（2026-12-21 实测 78.5% → 92.5%）：
  · picture_logic 旧 tokenizer 不能吃名字里的半角/嵌套括号 → 改为配对括号扫描
  · 解析失败单独返回 U_UNPARSED（不混入 U，也绝不返回 T）
  · 全角/半角括号、嵌套括号、引号、Unicode 名字归一
  · U 细分：无指称 = U_NOREF；源没覆盖 = U_UNCOVERED；源旧 = U_STALE / S
"""
import hashlib
import importlib as _importlib
import json
import os
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# 2026-12-30 抽 core：本文件移入 tf_dca_core/，不再把宿主目录塞进 sys.path。
#   context_config / contract / picture_logic / truth_check 都在包内（纯标准库）→
#   没有宿主、没有 WB_PCAPI_ROOT 也能 import + 判定。
#   ROOT 仍指宿主**数据**目录（state/context/*.jsonl 落点），可用 WB_PCAPI_ROOT 覆盖。
_HOST_ROOT = os.environ.get("WB_PCAPI_ROOT") or "<WB_ROOT>"
ROOT = Path(_HOST_ROOT)

try:                              # 包内导入（tf_dca_core.* / tf_dca.tf_dca_core.*）
    from . import contract as ct
    from . import context_config as cc
except ImportError:               # 直接跑：tf_dca_core 目录在 sys.path
    import contract as ct
    import context_config as cc


def _submod(name):
    """同包模块懒加载（picture_logic / truth_check）：包内相对导入，顶层导入退回绝对。"""
    if __package__:
        return _importlib.import_module("." + name, __package__)
    return _importlib.import_module(name)

STATES = ct.TRUTH_STATES
# 多态 → 门控动作、真值因子都在 contract.py（单一事实源，2026-12-30）；这里保留原名给调用方
GATE_ACTIONS = ct.GATE_ACTIONS
DEFAULT_TRUTH_FACTORS = ct.DEFAULT_TRUTH_FACTORS

_EXECUTOR_MAX_WORKERS = 2
_EXECUTOR = ThreadPoolExecutor(max_workers=_EXECUTOR_MAX_WORKERS, thread_name_prefix="truth-gate")
_EXEC_LOCK = threading.Lock()
# 超时隔离 / 熔断（2026-12-30）：future.result(timeout) **不会杀线程**。
# 实测：冷启动 picture_logic.build_index() 5.0s > 默认超时 3s → 超时后那个 worker 还在跑，
# 两个这样的 worker 就把 max_workers=2 占满，之后每次判定都要白等 3s。
#   ① 超时 → 丢弃整个池、换新的（旧线程自己跑完即被回收），不让卡死的 worker 占槽；
#   ② 60s 内超时 ≥3 次 → 熔断 30s，期间直接返回 U_TIMEOUT，不再让调用方白等。
_BREAKER = {"window_start": 0.0, "timeouts": 0, "open_until": 0.0, "opened": 0}
_BREAKER_THRESHOLD = 3
_BREAKER_WINDOW = 60.0
_BREAKER_COOLDOWN = 30.0
_STATS = {"submits": 0, "timeouts": 0, "pool_resets": 0, "breaker_skips": 0}
_CACHE = OrderedDict()          # key -> (expires_at, result_dict)
_CACHE_LOCK = threading.Lock()
_CACHE_MAX = 256


def _cfg(cfg=None):
    return cfg if cfg is not None else cc.load()


def gate_mode(cfg=None):
    return str((_cfg(cfg).get("truth_gate") or {}).get("mode") or "shadow").lower()


def truth_factor(status, cfg=None):
    c = _cfg(cfg)
    tf = (c.get("scoring") or {}).get("truth_factors") or DEFAULT_TRUTH_FACTORS
    return float(tf.get(status, tf.get("U_UNCOVERED", 0.8)))


def _cache_get(key, now):
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if not hit:
            return None
        exp, val = hit
        if exp < now:
            _CACHE.pop(key, None)
            return None
        _CACHE.move_to_end(key)
        return val


def _cache_put(key, val, ttl):
    if ttl <= 0:
        return
    with _CACHE_LOCK:
        _CACHE[key] = (time.time() + ttl, val)
        _CACHE.move_to_end(key)
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)


def clear_cache():
    with _CACHE_LOCK:
        _CACHE.clear()


def _timeout_ms(cfg):
    try:
        return max(50, int((cfg.get("truth_gate") or {}).get("timeout_ms") or 3000))
    except Exception:
        return 3000


def _ttl(cfg):
    try:
        return float((cfg.get("truth_gate") or {}).get("cache_ttl_s") or 60)
    except Exception:
        return 60.0


def concurrency_stats():
    """超时隔离 / 熔断计数（给基准与 metrics 用）。"""
    with _EXEC_LOCK:
        s = dict(_STATS)
        s["breaker_open"] = _BREAKER["open_until"] > time.time()
        s["breaker_timeouts_in_window"] = _BREAKER["timeouts"]
        s["breaker_opened"] = _BREAKER["opened"]
    return s


def reset_breaker():
    """熔断归零（测试 / 人工恢复用）。"""
    with _EXEC_LOCK:
        _BREAKER.update({"window_start": 0.0, "timeouts": 0, "open_until": 0.0})


def _breaker_open():
    with _EXEC_LOCK:
        return _BREAKER["open_until"] > time.time()


def _note_timeout():
    now = time.time()
    with _EXEC_LOCK:
        _STATS["timeouts"] += 1
        if now - _BREAKER["window_start"] > _BREAKER_WINDOW:
            _BREAKER["window_start"] = now
            _BREAKER["timeouts"] = 0
        _BREAKER["timeouts"] += 1
        if _BREAKER["timeouts"] >= _BREAKER_THRESHOLD:
            _BREAKER["open_until"] = now + _BREAKER_COOLDOWN
            _BREAKER["opened"] += 1
            _BREAKER["timeouts"] = 0
            _BREAKER["window_start"] = now


def _reset_pool():
    """丢弃当前线程池（可能卡着跑不动的 worker），换一个干净的。"""
    global _EXECUTOR
    with _EXEC_LOCK:
        old, _EXECUTOR = _EXECUTOR, ThreadPoolExecutor(
            max_workers=_EXECUTOR_MAX_WORKERS, thread_name_prefix="truth-gate")
        _STATS["pool_resets"] += 1
    try:
        old.shutdown(wait=False, cancel_futures=True)
    except Exception:
        try:
            old.shutdown(wait=False)
        except Exception:
            pass


def warm_up():
    """预热 picture_logic 索引（冷启动 build_index 实测 ~5s > 默认 3s 超时）。后台跑，失败静默。"""
    def _w():
        try:
            pl = _submod("picture_logic")
            if hasattr(pl, "build_index"):
                pl.build_index()
        except Exception:
            pass
    t = threading.Thread(target=_w, name="truth-gate-warmup", daemon=True)
    t.start()
    return t


def _shape_expr_result(expr, r, elapsed_ms, cached=False):
    """把 picture_logic.evaluate 的结果规整成 Truth Gate 的统一形状。"""
    if r is None:
        return {"ok": False, "expr": expr, "status": "U_TIMEOUT", "value": None,
                "atoms": [], "why": "判定超时或没有返回", "elapsed_ms": elapsed_ms,
                "cached": cached, "action": GATE_ACTIONS["U_TIMEOUT"]}
    if not r.get("ok"):
        return {"ok": False, "expr": expr, "status": "U_UNPARSED", "value": None,
                "atoms": r.get("atoms") or [],
                "why": r.get("error") or "解析失败",
                "elapsed_ms": elapsed_ms, "cached": cached,
                "action": GATE_ACTIONS["U_UNPARSED"]}
    gate = r.get("gate_status") or ""
    if gate not in STATES:
        v = r.get("value")
        gate = v if v in ("T", "F", "X") else ("U_UNCOVERED" if v == "U" else "U_UNPARSED")
    return {"ok": True, "expr": expr, "status": gate, "value": r.get("value"),
            "meaning": r.get("meaning"), "atoms": r.get("atoms") or [],
            "why": r.get("meaning") or "", "elapsed_ms": elapsed_ms,
            "cached": cached, "action": GATE_ACTIONS.get(gate, "original_with_flag")}


def evaluate_expression(expr, cfg=None, timeout_ms=None, use_cache=True, raise_timeout=False):
    """判定一条图像论命题（多态）。返回统一 dict，绝不抛异常。

    超时由线程池 future.result(timeout) 控制，返回 U_TIMEOUT（原文接入+未核验标记）。
    超时后**丢弃该线程池并换新的**（future 超时不杀线程，不能让卡住的 worker 占槽），
    并在 60s 内超时 ≥3 次时熔断 30s：期间立即返回 U_TIMEOUT，不再让调用方每次白等 3s。
    """
    cfg = _cfg(cfg)
    expr = "" if expr is None else str(expr)
    now = time.time()
    key = "expr|" + hashlib.sha1(expr.encode("utf-8", "replace")).hexdigest()
    if use_cache:
        hit = _cache_get(key, now)
        if hit is not None:
            out = dict(hit)
            out["cached"] = True
            return out
    t0 = time.perf_counter()
    if _breaker_open():
        with _EXEC_LOCK:
            _STATS["breaker_skips"] += 1
        elapsed = round((time.perf_counter() - t0) * 1000, 1)
        return {"ok": False, "expr": expr, "status": "U_TIMEOUT", "value": None, "atoms": [],
                "why": "真值门熔断中（%ds 内超时 ≥%d 次，冷却 %.0fs）→ 直接降级原文+未核验标记"
                       % (_BREAKER_WINDOW, _BREAKER_THRESHOLD, _BREAKER_COOLDOWN),
                "elapsed_ms": elapsed, "cached": False, "breaker": True,
                "action": GATE_ACTIONS["U_TIMEOUT"]}
    try:
        pl = _submod("picture_logic")
        with _EXEC_LOCK:
            _STATS["submits"] += 1
            pool = _EXECUTOR
        future = pool.submit(pl.evaluate, expr)
        tmo = (_timeout_ms(cfg) if timeout_ms is None else int(timeout_ms)) / 1000.0
        r = future.result(timeout=tmo)
    except Exception as e:  # concurrent.futures.TimeoutError 也是 Exception
        name = type(e).__name__
        elapsed = round((time.perf_counter() - t0) * 1000, 1)
        timed_out = "Timeout" in name
        if timed_out:
            _note_timeout()
            _reset_pool()
            out = {"ok": False, "expr": expr, "status": "U_TIMEOUT", "value": None,
                   "atoms": [], "why": "判定超过 %s ms → 熔断降级（原文+未核验标记）"
                                       % _timeout_ms(cfg), "elapsed_ms": elapsed,
                   "cached": False, "action": GATE_ACTIONS["U_TIMEOUT"]}
            if raise_timeout:
                raise
        else:
            out = {"ok": False, "expr": expr, "status": "U_UNPARSED", "value": None,
                   "atoms": [], "why": "判定器异常：%s: %s" % (name, str(e)[:160]),
                   "elapsed_ms": elapsed, "cached": False,
                   "action": GATE_ACTIONS["U_UNPARSED"]}
        # 超时只缓存 2s：索引可能 2-3s 后就位，不该拿 10s 的失败缓存挡住恢复
        _cache_put(key, out, 2.0 if timed_out else min(_ttl(cfg), 10))
        return out
    elapsed = round((time.perf_counter() - t0) * 1000, 1)
    out = _shape_expr_result(expr, r, elapsed, cached=False)
    _cache_put(key, out, _ttl(cfg))
    return out


def check_claims(claims, cfg=None, as_of=None):
    """值层断言的多态核验（包装 truth_check.check_all_gate）。

    返回 {rows:[{subject,status,legacy_status,claim_value,current_value,...}],
          cross_conflicts, counts, verdict, source}
    """
    tc = _submod("truth_check")
    rows, cross, rmeta = tc.check_all_gate(claims or [], as_of=as_of)
    out_rows = []
    for r in rows:
        c = r.get("claim") or {}
        gate = r.get("gate_status") or "U_UNCOVERED"
        out_rows.append({
            "id": c.get("id"), "subject": c.get("subject"),
            "status": gate, "gate_status": gate,
            "legacy_status": tc.legacy_status(gate),
            "claim_value": c.get("value"), "unit": c.get("unit"),
            "current_value": r.get("current"), "as_of": c.get("as_of"),
            "asserted_by": c.get("asserted_by"), "why": r.get("why"),
            "action": GATE_ACTIONS.get(gate, "original_with_flag"),
            "truth_factor": truth_factor(gate, cfg),
        })
    counts = {k: sum(1 for r in out_rows if r["status"] == k) for k in
              ("T", "F", "X", "S", "U_NOREF", "U_UNPARSED", "U_UNCOVERED", "U_STALE", "U_TIMEOUT")}
    conflict = bool(counts["X"] or cross)
    return {"ok": True, "rows": out_rows, "cross_conflicts": cross,
            "counts": counts, "verdict": "CONFLICT" if conflict else "OK",
            "source": {"path": rmeta.get("path"), "version": rmeta.get("version"),
                       "date": rmeta.get("date"), "age_days": rmeta.get("age_days")},
            "gate_mode": gate_mode(cfg)}


# ---------------------------------------------------------------- 候选（召回条目）核验

def _age_days(iso, now=None):
    if not iso:
        return None
    try:
        s = str(iso).replace("Z", "+00:00")
        import datetime as _dt
        d = _dt.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=_dt.timezone.utc)
        base = time.time() if now is None else float(now)
        return max(0.0, (base - d.timestamp()) / 86400.0)
    except Exception:
        return None


def _file_exists(path):
    try:
        return bool(path) and Path(str(path)).exists()
    except Exception:
        return False


def _verify_candidate_record(cand, cfg, now):
    """候选的 verification_record 必须过可信路径：断言库 + 现场重判 + 候选绑定。

    返回 (ok, why, status)。候选自带的 truth_status 不参与。
    """
    tc = _submod("truth_check")
    rec = cand.get("verification_record")
    vcfg = (cfg or {}).get("verification") or {}
    store_path = vcfg.get("assertion_store") or None
    ok, why, st = tc.verify_verification_record(rec, as_of=now, assertion_store=store_path)
    if not ok:
        return False, why, None
    # 绑定 1：候选必须声明同一个 assertion_id（不能拿 A 的凭证给 B 用）
    if str(cand.get("assertion_id") or "") != str(rec.get("assertion_id")):
        return False, "候选未绑定 assertion_id（%r ≠ %r）" % (
            cand.get("assertion_id"), rec.get("assertion_id")), None
    # 绑定 2：file 类断言必须指向同一来源文件（防止凭证与内容错配）
    store = tc.load_assertion_store(store_path)
    entry = next((a for a in store if isinstance(a, dict)
                  and a.get("id") == rec.get("assertion_id")), None) or {}
    src = entry.get("source") or {}
    if src.get("kind") == "file":
        csrc = cand.get("source") or {}
        ptr = cand.get("pointer") or {}
        uri = csrc.get("uri") or ptr.get("file") or ""
        try:
            same = bool(uri) and os.path.exists(tc.expand_path(uri)) and os.path.samefile(
                tc.expand_path(uri), tc.expand_path(src.get("path")))
        except Exception:
            same = False
        if not same:
            return False, "候选来源与可信断言来源不一致（%r）" % (uri,), None
        # 绑定 3：若候选带正文，正文必须包含可信断言核验过的 needle（防止借壳夹带）
        needle = (entry.get("claim") or {}).get("contains")
        if needle and cand.get("content") and str(needle) not in str(cand.get("content")):
            return False, "候选正文与可信断言不一致（缺 needle）", None
    return True, why, st


def assess_candidate(cand, cfg=None, now=None):
    """对一个**召回候选**做接入前的真值/溯源核验。返回 (status, why)。

    候选形态（context_regions.recall_candidates 产出）：
      {id, region, kind, truth_status?, pointer:{file,line}, source:{kind,uri},
       observed_at, content, ...}
    信任边界（2026-12-30 P0）：
      · 候选自带的 truth_status / truth_reason **不受信**（仅作 declared_* 元数据）；
        被审查对象不能自己签发可信证明。
      · 只有 verification_record 通过 `truth_check.verify_verification_record`
        （断言库 + 现场重判 + 来源 hash/规则版本/时间 + 候选绑定）才采用验证后的状态。
      · 任何字段缺失/伪造/过期/来源变更 → 凭证无效 → 走未验证路径，最终 U_*。
    规则：
      · 带 gate_expr → 调 evaluate_expression
      · 结构化 kind (claim/rule/structured) → 必须有可解析断言，否则 U_UNCOVERED
      · 叙事类 (narrative/handoff/memory/chunk) → **弱命题化**：不强制 T/F；
        只要指针可追溯 → U_UNCOVERED（truth 因子 0.8）；找不到文件 → U_NOREF；
        源过老 → U_STALE
    """
    cfg = _cfg(cfg)
    if not isinstance(cand, dict):
        return "U_UNPARSED", "候选不是对象"
    declared = cand.get("truth_status")
    note = ""
    if declared in STATES:
        note = "（候选自报 truth_status=%s 不受信）" % declared
    if cand.get("verification_record") is not None:
        ok, why, vst = _verify_candidate_record(cand, cfg, now)
        if ok and vst in STATES:
            return vst, "verification_record 验证通过：" + why
        note += "（verification_record 无效：%s）" % str(why)[:100]
    ge = cand.get("gate_expr") or cand.get("proposition")
    if ge:
        r = evaluate_expression(ge, cfg=cfg)
        return r["status"], "gate_expr: " + str(r.get("why") or "")[:160] + note
    kind = str(cand.get("kind") or cand.get("type") or "narrative").lower()
    ptr = cand.get("pointer") or {}
    src = cand.get("source") or {}
    uri = src.get("uri") or ptr.get("file") or ""
    # 1) 无指称 / 文件找不到
    if not uri:
        return "U_NOREF", "没有 pointer/source.uri，无法溯源（降权到目录/指针）" + note
    if src.get("kind") == "file" and not _file_exists(uri):
        return "U_NOREF", "指针文件不存在：%s" % str(uri)[:120] + note
    # 2) 源过老（结构化快照/规则要严；叙事弱衰减由 score.time 管）
    stale_days = float((cfg.get("regions") or {}).get("candidate_stale_days") or 365)
    age = _age_days(cand.get("observed_at") or cand.get("valid_from"), now)
    if age is not None and age > stale_days:
        return "U_STALE", "源已 %.0f 天未更新（> %.0f）→ 标日期降权" % (age, stale_days) + note
    # 3) 结构化断言类：没有 claim/gate_expr 就只是「未覆盖」
    if kind in ("claim", "rule", "structured", "holding", "tool_catalog"):
        return "U_UNCOVERED", "结构化候选没有绑定具体命题/claim，按未覆盖处理（摘要+指针）" + note
    # 4) 叙事类：弱命题化（不强制二值，也不误杀）
    return "U_UNCOVERED", "叙事类弱命题化：来源可追溯即接入摘要/指针，不做 T/F 二值判定" + note


def annotate_candidates(candidates, cfg=None, now=None):
    """给候选补 truth_status/truth_reason/truth_factor/action。返回新列表。"""
    cfg = _cfg(cfg)
    tc = _submod("truth_check")
    try:
        _rules, _rmeta = tc.load_rules(now)
        _rv = _rmeta.get("version")
    except Exception:
        _rv = None
    out = []
    for c in candidates or []:
        if not isinstance(c, dict):
            continue
        d = dict(c)
        st, why = assess_candidate(d, cfg=cfg, now=now)
        if c.get("truth_status") in STATES and c.get("truth_status") != st:
            d["declared_truth_status"] = c.get("truth_status")
        d["truth_status"] = st
        d["truth_reason"] = why
        d["truth_factor"] = truth_factor(st, cfg)
        d["gate_action"] = GATE_ACTIONS.get(st, "original_with_flag")
        if st in ("T", "S", "X", "F"):
            # 可信判定路径（truth_gate）的产出，给契约一个可核对的记录。
            # 注意：verifier 是 truth_gate，不是 truth_check；不能被下游当作上游凭证复用。
            src = d.get("source") or {}
            ptr = d.get("pointer") or {}
            uri = src.get("uri") or ptr.get("file") or ""
            sh = ""
            try:
                if uri and os.path.exists(tc.expand_path(uri)):
                    sh = tc.normalized_sha256(tc.expand_path(uri))
            except Exception:
                sh = ""
            d["verification_record"] = {
                "assertion_id": "gate:%s" % (d.get("id") or ""),
                "status": st, "verifier": "tf_dca_core.truth_gate",
                "source_hash": sh, "hash_spec": dict(tc.HASH_SPEC),
                "rules_version": _rv,
                "verified_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "verification_version": "1.0",
            }
        out.append(d)
    return out


def gate_log_path(cfg=None):
    c = _cfg(cfg)
    p = (c.get("observability") or {}).get("gate_jsonl") or "state/context/gate_shadow.jsonl"
    return Path(p) if os.path.isabs(str(p)) else ROOT / str(p)


def log_gate(turn_id, items, mode=None, cfg=None, extra=None):
    """shadow/active 的核验埋点（JSONL，一行一个 turn 摘要）。失败不影响主流程。"""
    cfg = _cfg(cfg)
    try:
        p = gate_log_path(cfg)
        p.parent.mkdir(parents=True, exist_ok=True)
        counts = {}
        for it in items or []:
            s = it.get("truth_status") or it.get("status") or "U_UNCOVERED"
            counts[s] = counts.get(s, 0) + 1
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "turn_id": turn_id or "",
               "mode": mode or gate_mode(cfg), "n": len(items or []),
               "counts": counts, "items": [
                   {"id": it.get("id"), "region": it.get("region"), "status": it.get("truth_status"),
                    "why": str(it.get("truth_reason") or "")[:200],
                    "score": it.get("score"), "bucket": it.get("bucket"),
                    "action": it.get("gate_action")} for it in (items or [])][:40]}
        if extra:
            rec.update(extra)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return str(p)
    except Exception:
        return ""


def gate_health(items):
    """给 metrics/验收用：U 率、各态占比、解析失败率。"""
    n = len(items or [])
    if not n:
        return {"n": 0, "u_rate": 0.0, "parse_fail_rate": 0.0}
    c = {}
    for it in items:
        s = it.get("truth_status") or it.get("status") or "U_UNCOVERED"
        c[s] = c.get(s, 0) + 1
    u = sum(v for k, v in c.items() if k.startswith("U_") or k in ("S", "X", "F"))
    return {"n": n, "counts": c,
            "u_rate": round(sum(v for k, v in c.items() if k.startswith("U_")) / n, 4),
            "parse_fail_rate": round(c.get("U_UNPARSED", 0) / n, 4),
            "timeout_rate": round(c.get("U_TIMEOUT", 0) / n, 4)}


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "eval":
        print(json.dumps(evaluate_expression(" ".join(sys.argv[2:])),
                         ensure_ascii=False, indent=1, default=str))
    elif len(sys.argv) > 1 and sys.argv[1] == "claims":
        tc = _submod("truth_check")
        cs = []
        for line in open(tc.CLAIMS, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("//"):
                try:
                    cs.append(json.loads(line))
                except Exception:
                    cs.append({"source": "__bad__", "_raw": line[:80]})
        print(json.dumps(check_claims(cs), ensure_ascii=False, indent=1, default=str)[:3000])
    else:
        print(__doc__)
