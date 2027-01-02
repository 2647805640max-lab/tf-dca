# -*- coding: utf-8 -*-
"""四大长期记忆区的**常驻层** + 本轮候选召回（v1.0, 2026-12-21）。

原则（方案 §3 / §5）：
  · 常驻只放索引、约束、快照、目录；正文按需召回。聊天区不常驻。
  · knowledge  : 书单/主题索引/版本日期/标签 + 检索入口（不放书摘长文）
  · workspace  : 最新 handoff 槽位摘要 + 活跃任务 + 活跃失败教训 Top-N
  · user_profile: 当前持仓快照（当前值，不含历史流水）+ 规则约束 + 脱敏/权限
  · self_awareness: 角色/设备/模型/能力边界/工具目录索引（最高优先级，稳定前缀）
  · chat       : 不常驻；本模块不产出常驻块。

每个条目带：observed_at / source / version / truth_status / score / pointer /
sensitivity / permissions（能带则带），渲染时把日期+来源+真值态写进注入块。
"""
import json
import os
import platform
import socket
import time
import hashlib
import threading
from pathlib import Path
import sys as _sys

# 2026-12-23 自 wb-workbench/context_regions.py 搬入 tf-dca（迁移后为唯一实现）。
# ROOT 仍指宿主：wb-workbench 提供采集与运行目录，本模块负责怎么排/怎么标/怎么裁。
# 2026-12-30 修：宿主路径必须在 `import context_config` **之前**注入（同 truth_gate.py）。
_HOST_ROOT = os.environ.get("WB_PCAPI_ROOT") or "<WB_ROOT>"
if _HOST_ROOT not in _sys.path:
    _sys.path.insert(0, _HOST_ROOT)
ROOT = Path(_HOST_ROOT)

# 2026-12-30 抽 core：context_config / contract 的唯一实现在 tf_dca_core/（纯 stdlib）；
#   本文件仍留仓根 = **宿主适配层**（要读宿主的 rag_index/handoff_store/tasks/tools...）。
try:                              # 作为包 import（宿主 facade 走 tf_dca.regions）
    from .tf_dca_core import context_config as cc
    from .tf_dca_core import contract as ct
except ImportError:               # 直接跑：tf_dca 目录在 sys.path
    from tf_dca_core import context_config as cc
    from tf_dca_core import contract as ct
REGION_TITLES = {
    "self_awareness": "自我认知区",
    "user_profile": "用户画像区",
    "workspace": "工作区",
    "knowledge": "知识库区",
}

# 主题域 → 关键词（首个命中决定额外检索哪个库；kb 始终查）
_INVEST_WORDS = ("持仓", "仓位", "股票", "黄金", "基金", "规则", "风险", "策略", "资产",
                 "回撤", "交易", "指数", "债券", "现金", "目标仓", "止盈", "止损")
_QA_WORDS = ("上次", "之前", "历史会话", "还记得", "记得", "问答", "上次问")
# 只有出现这些词才去查长期记忆（冷加载 ~3–7s，不能每轮无条件付；hot 之后才快）
_MEM_WORDS = ("记忆", "偏好", "之前", "上次", "历史决策", "约定", "习惯", "记得",
              "教训", "以前怎么", "之前的决定")

# 同一 query 短时间重复（手机重试/双击）直接命中缓存，避免重复付 1s+ 的 RAG 检索
_RECALL_CACHE = {}
_RECALL_TTL = 30.0

# rules.json 标量 → 人话标签（只取常驻需要的；和 tools._RULE_LABELS 同源语义）
_RULE_LABELS = {
    "maxPositionPct": "风险仓硬顶%", "targetPositionPct": "目标仓位%",
    "noTradeBandPct": "无交易带±%", "maxDrawdownPct": "最大回撤熔断%",
    "riskBudgetYearPct": "年风险预算%", "liquidityAlertPct": "流动性提醒%",
    "goldAlertPct": "黄金集中度提醒%", "goldMaxPct": "黄金占比上限%",
    "indexDailyDropPct": "大盘单日跌幅%", "indexDrawdownPct": "大盘回撤%",
    "indexLookbackDays": "大盘回看天", "reAlertHours": "重复提醒间隔h",
    "minCashflowMonths": "现金储备月数", "thesisValid": "旧论点有效",
}


def _iso(ts=None):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts if ts else time.time()))


def _safe_id(s):
    """候选 id 规整：空白→_（contract 要求 id 无空白、≤128）。

    真实知识库文件名常带空格/括号（如 `_meta_... (大卫·哈维).md`），
    直接用路径拼 id 会被 contract.validate_item 判非法。
    超长时截断并追加短哈希保持唯一。
    """
    s = "".join("_" if ch.isspace() else ch for ch in str(s))
    if len(s) > 120:
        import hashlib as _hl
        return s[:96] + "#" + _hl.sha1(s.encode("utf-8")).hexdigest()[:16]
    return s


def _date_from_ts(ts):
    try:
        if isinstance(ts, str) and ts[:2] == "20" and "-" in ts:
            return ts[:10]          # 已是 ISO 日期/时间串
        t = float(ts)
        if t > 1e12:          # ms
            t /= 1000.0
        return time.strftime("%Y-%m-%d", time.localtime(t))
    except Exception:
        return ""


def _mtime_iso(p):
    try:
        return _iso(Path(p).stat().st_mtime)
    except Exception:
        return ""


def _load_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return default


def _short(s, n=160):
    t = " ".join(str(s or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def _item(region, typ, title, summary="", pointer=None, source=None, observed_at="",
          truth_status="T", sensitivity="public", permissions=None, pinned=True,
          score=1.0, **kw):
    # 2026-12-30：id 改用 sha1（Python hash() 受 PYTHONHASHSEED 影响，跨进程不稳定）
    _seed = "%s|%s|%s" % (region, title, json.dumps(pointer or {}, sort_keys=True, default=str))
    d = {"id": "res_%s_%s" % (region, hashlib.sha1(_seed.encode("utf-8")).hexdigest()[:10]),
         "region": region, "type": typ, "title": title, "summary": summary,
         "pointer": pointer or {}, "source": source or {"kind": "system"},
         "observed_at": observed_at or _iso(), "version": 1,
         "truth_status": truth_status, "score": score, "pinned": pinned,
         "sensitivity": sensitivity, "permissions": permissions or ["owner"],
         "tags": []}
    d.update(kw)
    # 常驻条目由可信适配层（本函数）从宿主状态直接构建；非 U 状态附核验记录，
    # 与"候选自报不受信"区分开（候选必须走 verification_record 验证路径）。
    if d.get("truth_status") in ("T", "S", "X", "F") and not isinstance(d.get("verification_record"), dict):
        sh = ""
        try:
            src = d.get("source") or {}
            p = src.get("uri") or src.get("path") or (d.get("pointer") or {}).get("file")
            if p and os.path.exists(p):
                with open(p, "rb") as _f:
                    sh = hashlib.sha256(_f.read().replace(b"\r\n", b"\n")).hexdigest()
        except Exception:
            sh = ""
        d["verification_record"] = {
            "assertion_id": "resident:%s" % d["id"],
            "status": d["truth_status"],
            "verifier": "wb-workbench.regions",
            "source_hash": sh,
            "hash_spec": {"algorithm": "sha256", "normalization": "utf8-lf-v1"},
            "rules_version": None,
            "verified_at": _iso(),
            "verification_version": "1.0",
        }
    return ct.normalize_item(d)


# ---------------------------------------------------------------- 知识库区

def knowledge_resident(cfg=None):
    cfg = cfg or cc.load()
    items, lines = [], []
    try:
        import rag_index
        for lib, label in (("kb", "知识库"), ("invest", "投资文档"), ("qa", "旧问答")):
            try:
                inf = rag_index.info(lib)
            except Exception:
                inf = None
            if not inf:
                continue
            built = str(inf.get("built") or "")
            lines.append("- %s[%s]：%s 文件 / %s 块，构建 %s，根目录 %s" % (
                label, lib, inf.get("files"), inf.get("chunks"), built or "?",
                _short(inf.get("root"), 70)))
            items.append(_item("knowledge", "book", "%s 索引(%s)" % (label, lib),
                               "%s 文件/%s 块" % (inf.get("files"), inf.get("chunks")),
                               pointer={"schema_ref": "rag:%s" % lib},
                               source={"kind": "tool", "uri": "rag_index.info:%s" % lib},
                               observed_at=built.replace(" ", "T") if built else _iso(),
                               sensitivity="public", permissions=["owner"]))
    except Exception as e:
        lines.append("- （rag_index 不可用：%s）" % _short(e, 80))
    # 主题目录（只列顶层域的名字，极小、稳定）
    try:
        kb_root = Path((rag_index.info("kb") or {}).get("root") or r"<KB_DIR>")
        doms = [d.name for d in kb_root.iterdir()
                if d.is_dir() and not d.name.startswith((".", "_"))]
        doms = sorted(doms)[:14]
        if doms:
            lines.append("- 主题域：%s" % "、".join(doms))
    except Exception:
        pass
    lines.append("- 入口：search_notes(library=kb|invest|qa) / search_memory / search_timeline；"
                 "正文/书摘/经验全文**按需召回**，不常驻。")
    lines.append("- 策略：叙事类经验弱命题化（不强制 T/F）；引用须带路径+日期。")
    text = "【知识库区·常驻索引】\n" + "\n".join(lines)
    return {"region": "knowledge", "title": REGION_TITLES["knowledge"], "text": text,
            "items": items}


# ---------------------------------------------------------------- 工作区

def _latest_handoff(sid=""):
    """返回最新 handoff 的摘要（优先新 JSON；旧 .md 兼容读）。"""
    try:
        import handoff_store as hs
        if hasattr(hs, "latest"):
            return hs.latest(sid=sid)
        d = Path(hs.DIR)
        files = sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        if sid:
            pref = hs._name(sid, "").rsplit("-r", 1)[0]
            files = [f for f in files if f.name.startswith(pref)] or files
        if files:
            doc = _load_json(files[0], {}) or {}
            slots = doc.get("slots") or {}
            return {"path": str(files[0]), "doc": doc, "summary": _slots_brief(slots),
                    "updated_at": doc.get("updated_at") or _mtime_iso(files[0])}
        mds = sorted(d.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
        if sid:
            mds = [f for f in mds if f.name.startswith(str(sid))] or mds
        if mds:
            body = mds[0].read_text(encoding="utf-8", errors="replace")
            # 旧 md 的 front-matter 不进摘要（2026-12-21 实测：之前摘要以 '--- sid:' 开头很难看）
            if body.startswith("---"):
                _end = body.find("\n---", 3)
                if _end > 0:
                    body = body[_end + 4:]
            return {"path": str(mds[0]), "doc": None, "summary": _short(body, 320),
                    "updated_at": _mtime_iso(mds[0])}
    except Exception:
        pass
    return None


def _slots_brief(slots):
    """handoff 槽位 → 一行摘要（按槽位优先级，不按字符切片）。"""
    if not isinstance(slots, dict):
        return ""
    parts = []
    for key, label in (("goal_acceptance", "目标"), ("hard_constraints", "约束"),
                       ("done_artifacts", "已完成"), ("open_issues", "未决"),
                       ("key_numbers", "关键数字")):
        arr = slots.get(key) or []
        txts = [str(x.get("text") if isinstance(x, dict) else x) for x in arr][:2]
        if txts:
            parts.append("%s:%s" % (label, " / ".join(_short(t, 70) for t in txts)))
    return " ｜ ".join(parts) or "（空槽位）"


def _active_tasks():
    """tasks.db：只取 运行/等待 中的任务标题（最多 5 条），读失败静默。"""
    try:
        import tasks as _tasks
        rows = _tasks.listing(state="running", limit=5) + _tasks.listing(state="waiting", limit=5)
        out = []
        for r in (rows or [])[:5]:
            out.append("%s（%s，%s）" % (_short(r.get("title") or r.get("id"), 40),
                                          r.get("id"), r.get("state")))
        return out
    except Exception:
        return []


def _lessons(limit=5, sid=""):
    """活跃失败教训：state/context/lessons.jsonl（人工/收束时写入的小账本）。
    schema: {text, trigger, fix, project, ts, pinned, pointer}。没有文件=暂无。"""
    p = ROOT / "state" / "context" / "lessons.jsonl"
    if not p.exists():
        return []
    out = []
    try:
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("status") in ("closed", "archived", "resolved"):
                continue
            out.append(d)
    except Exception:
        return []
    out.sort(key=lambda d: (bool(d.get("pinned")), float(d.get("ts") or 0)), reverse=True)
    return out[: max(1, int(limit))]


_FT_MOD = {"tried": False, "m": None}


def _facts_ttl_mod():
    if _FT_MOD["tried"]:
        return _FT_MOD["m"]
    _FT_MOD["tried"] = True
    try:
        import importlib.util
        p = ROOT / "tools" / "facts_ttl.py"
        spec = importlib.util.spec_from_file_location("_wb_facts_ttl_ctx", str(p))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        _FT_MOD["m"] = m
    except Exception:
        _FT_MOD["m"] = None
    return _FT_MOD["m"]


def _facts_snapshot(limit=3):
    """state/facts.jsonl → (新鲜 facts, 过期条数)。

    ★ 2026-12-22 晚复核发现的四区断点：memory_contract.write('fact') 把事实写到
      state/facts.jsonl（契约/体检都数它），但**四区读侧没人读它** → 写进去常驻看不见，
      成了只写不读的账本。这里接上 facts_ttl 的 freshness（只注入未过期 facts；
      过期不注入、只报数，决策前须先按 recheck 重验）。
    """
    p = ROOT / "state" / "facts.jsonl"
    fresh, stale = [], 0
    if not p.exists():
        return fresh, stale
    ft = _facts_ttl_mod()
    if ft is None:
        return fresh, stale
    try:
        now = ft.datetime.now(ft.CST)
    except Exception:
        now = None
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("//"):
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if not isinstance(rec, dict) or rec.get("kind") != "fact":
            continue
        try:
            st, detail = ft.classify(rec, now)
        except Exception:
            continue
        if st == "FRESH":
            fresh.append((rec, detail))
        elif st == "STALE":
            stale += 1
    return fresh[:max(0, int(limit))], stale


def workspace_resident(cfg=None, sid="", public=False):
    cfg = cfg or cc.load()
    reg = cfg.get("regions") or {}
    items, lines = [], []
    lines.append("【工作区·当前状态】")
    if public and reg.get("public_excludes_private", True):
        lines.append("- 公网/只读会话：不注入私有 handoff / 任务账本。")
        return {"region": "workspace", "title": REGION_TITLES["workspace"],
                "text": "\n".join(lines), "items": []}
    h = _latest_handoff(sid)
    if h:
        lines.append("- 最新 handoff（%s，%s）：%s" % (
            _date_from_ts(h.get("updated_at")), Path(h["path"]).name, _short(h.get("summary"), 260)))
        items.append(_item("workspace", "handoff", "最新 handoff", _short(h.get("summary"), 200),
                           pointer={"file": h["path"]},
                           source={"kind": "file", "uri": h["path"]},
                           observed_at=h.get("updated_at") or _iso(),
                           truth_status="T", permissions=["owner"]))
    else:
        lines.append("- 暂无 handoff（state/handoff/ 为空）")
    try:
        act = _active_tasks()
        lines.append("- 活跃任务：%s" % ("；".join(act) if act else "0 running / 0 waiting"))
    except Exception:
        pass
    less = _lessons(int(reg.get("workspace_lessons_top_n") or 5))
    if less:
        lines.append("- 活跃失败教训 Top-%d：" % len(less))
        for d in less:
            lines.append("  · [%s] 触发:%s → 修复:%s%s" % (
                _short(d.get("project") or "global", 16),
                _short(d.get("trigger") or d.get("text") or "", 60),
                _short(d.get("fix") or "", 60),
                ("  (%s)" % _short(d.get("pointer"), 60)) if d.get("pointer") else ""))
    else:
        lines.append("- 活跃失败教训：暂无（state/context/lessons.jsonl 未建立）")
    # ★ 2026-12-22 晚复核：接上 facts.jsonl（memory_contract.write('fact') 的读侧）
    try:
        fr, n_stale = _facts_snapshot(int(reg.get("workspace_facts_top_n") or 3))
        if fr:
            lines.append("- 新鲜事实（facts.jsonl，未过期）：")
            for rec, det in fr:
                lines.append("  · %s（%s）" % (_short(rec.get("claim"), 110), _short(det, 40)))
                items.append(_item("workspace", "fact", _short(rec.get("claim"), 40),
                                   _short(rec.get("claim"), 200),
                                   pointer={"file": str(ROOT / "state" / "facts.jsonl")},
                                   source={"kind": "file", "uri": str(ROOT / "state" / "facts.jsonl")},
                                   observed_at=rec.get("as_of") or _iso(),
                                   truth_status="T", permissions=["owner"]))
        elif n_stale:
            lines.append("- 新鲜事实：0 条（%d 条已过期，未注入；先按 recheck 重验）" % n_stale)
    except Exception:
        pass
    lines.append("- 入口：handoff_store.recall / 旧项目详情 / 完整复盘 → RAG 按需召回。")
    return {"region": "workspace", "title": REGION_TITLES["workspace"],
            "text": "\n".join(lines), "items": items}


# ---------------------------------------------------------------- 用户画像区

def _holdings_snapshot():
    """当前持仓快照 —— 复用 tools.t_read_holdings 的**去重口径**。

    ★ 2026-12-21 实测踩坑：自己「每平台取最新再相加」得到 <AMOUNT> 元，但
      「支付宝」与「支付宝-基金黄金」是同一账户的新旧快照，正确 answer_total
      是 <AMOUNT> 元。常驻快照如果和权威工具口径不一致，模型会被带错。
      所以这里直接调 t_read_holdings()（只读、已含同账户分组 + 组内取最新）。
    """
    p = Path(os.path.expanduser(r"~\.dsh\finwatch\holdings.json"))
    try:
        import tools as _tools
        r = _tools.t_read_holdings()
    except Exception as e:
        return {"error": str(e)[:120], "platforms": [], "total": 0.0, "top": [],
                "warnings": [], "path": str(p), "mtime": _mtime_iso(p)}
    if not isinstance(r, dict) or not r.get("ok"):
        return {"error": str((r or {}).get("error") if isinstance(r, dict) else r)[:120],
                "platforms": [], "total": 0.0, "top": [], "warnings": [],
                "path": str(p), "mtime": _mtime_iso(p)}
    rows, top = [], []
    for pl in (r.get("platforms") or []):
        if not pl.get("count_in_total"):
            continue                     # 同账户旧快照不参与当前值、不相加
        rows.append((pl.get("platform"), pl.get("date"), float(pl.get("total") or 0)))
        for h in (pl.get("holdings") or []):
            try:
                top.append((float(h.get("marketValue") or 0), h.get("name"), pl.get("platform")))
            except Exception:
                pass
    top.sort(reverse=True)
    total = r.get("answer_total")
    if total is None:
        total = r.get("grand_total")
    return {"path": str(p), "mtime": _mtime_iso(p), "platforms": rows,
            "total": round(float(total or 0), 2), "top": top[:3],
            "warnings": list(r.get("must_mention") or [])[:2],
            "naive": r.get("grand_total_if_naive_sum")}


def user_profile_resident(cfg=None, public=False):
    cfg = cfg or cc.load()
    reg = cfg.get("regions") or {}
    items, lines = [], []
    lines.append("【用户画像区·当前值】")
    if public and reg.get("public_excludes_private", True):
        lines.append("- 公网/只读会话：持仓、规则等私有画像不注入（sensitivity=private）。")
        return {"region": "user_profile", "title": REGION_TITLES["user_profile"],
                "text": "\n".join(lines), "items": []}
    if reg.get("user_profile_include_holdings", True):
        # 2026-12-23：用户「持仓不必常驻占那么重」→ 默认 pointer：常驻只留一行指针，金额按需调 read_holdings
        # （实测 full 快照 5 行 403 字 / 187 token，占本区 939 token 的 20%，且含两条内容重复的 ⚠）。
        if str(reg.get("user_profile_holdings_mode", "pointer")).lower() != "full":
            hp = Path(os.path.expanduser(r"~\.dsh\finwatch\holdings.json"))
            lines.append("- 持仓：不常驻（按需调 read_holdings 工具取当前值；口径=answer_total，同账户多快照取组内最新）")
            items.append(_item("user_profile", "holding", "持仓按需查询",
                               "持仓快照不常驻，按需调 read_holdings",
                               pointer={"file": str(hp)},
                               source={"kind": "file", "uri": str(hp)},
                               observed_at=_mtime_iso(hp), truth_status="T",
                               sensitivity="private", permissions=["owner"]))
        else:
            try:
                hs = _holdings_snapshot()
                if hs["platforms"]:
                    parts = "；".join("%s %s 元(%s)" % (p, ("%.0f" % v), d)
                                     for p, d, v in hs["platforms"][:6])
                    lines.append("- 当前持仓快照（同账户多快照只取组内最新，合计 %.0f 元，权威口径=answer_total）：%s" % (
                        hs["total"], parts))
                    if hs["top"]:
                        lines.append("  · 前三大：%s" % "、".join(
                            "%s %.0f" % (_short(n, 28), v) for v, n, _ in hs["top"]))
                    for w in (hs.get("warnings") or [])[:2]:
                        lines.append("  · ⚠ %s" % _short(w, 180))
                    lines.append("  · 源：holdings.json（mtime %s）→ 趋势/历史流水才按需查" % hs["mtime"])
                    items.append(_item("user_profile", "holding", "当前持仓快照",
                                       "合计 %.0f 元；%s" % (hs["total"], parts),
                                       pointer={"file": hs["path"]},
                                       source={"kind": "file", "uri": hs["path"]},
                                       observed_at=hs["mtime"], truth_status="T",
                                       sensitivity="private", permissions=["owner"]))
                else:
                    lines.append("- 当前持仓快照：holdings.json 读取为空")
            except Exception as e:
                lines.append("- 持仓快照不可用：%s" % _short(e, 80))
    if reg.get("user_profile_include_rules", True):
        try:
            rp = Path(os.path.expanduser(r"~\.dsh\finwatch\rules.json"))
            doc = _load_json(rp, {}) or {}
            rr = doc.get("rules") if isinstance(doc.get("rules"), dict) else doc
            vals = []
            for k, label in _RULE_LABELS.items():
                if k in rr and isinstance(rr[k], (int, float, bool)):
                    vals.append("%s=%s" % (label, rr[k]))
            if vals:
                lines.append("- 当前规则（rules.json 运行时真值，mtime %s）：%s" % (
                    _mtime_iso(rp), "；".join(vals)))
                items.append(_item("user_profile", "constraint", "当前规则快照",
                                   "；".join(vals), pointer={"file": str(rp)},
                                   source={"kind": "file", "uri": str(rp)},
                                   observed_at=_mtime_iso(rp),
                                   truth_status="T", sensitivity="private",
                                   permissions=["owner"], pinned=True))
            else:
                lines.append("- 当前规则：rules.json 无标量规则可读")
        except Exception as e:
            lines.append("- 规则快照不可用：%s" % _short(e, 80))
    # 2026-12-21 真实验收发现：用户画像区只有持仓+规则，缺「稳定偏好/最近在做的事」——
    # 设计里用户画像区还应包含偏好、长期目标、当前项目。这里接入 memcore 的 profile摘要
    # （只读 ~/.dsh/memcore/profile.json；尊重 injectExclude；标注可能过期）。
    if reg.get("user_profile_include_profile", True):
        try:
            pf = Path(os.path.expanduser(r"~\.dsh\memcore\profile.json"))
            pdoc = _load_json(pf, {}) or {}
            _excl = [str(x) for x in (pdoc.get("injectExclude") or []) if x]

            def _ptexts(section, n, width):
                out = []
                for e in (pdoc.get(section) or []):
                    t = str(e.get("text") or "").strip() if isinstance(e, dict) else str(e).strip()
                    if not t or any(x in t for x in _excl):
                        continue
                    out.append(_short(t, width))
                    if len(out) >= n:
                        break
                return out

            _st = _ptexts("static", 14, 80)
            _dy = _ptexts("dynamic", 8, 90)
            _upd = _date_from_ts(pdoc.get("updatedAt")) or _mtime_iso(pf)
            if _st:
                lines.append("- 稳定偏好/画像（memcore profile，更新 %s，可能过期）：%s"
                             % (_upd, "；".join(_st)))
            if _dy:
                lines.append("- 近期/在做的事（动态，可能过期）：%s" % "；".join(_dy))
            if _st or _dy:
                items.append(_item("user_profile", "profile", "memcore 用户画像摘要",
                                   "；".join(_st[:4] + _dy[:3]),
                                   pointer={"file": str(pf)},
                                   source={"kind": "file", "uri": str(pf)},
                                   observed_at=_upd, truth_status="T",
                                   sensitivity="private", permissions=["owner"]))
        except Exception as e:
            lines.append("- 用户画像摘要不可用：%s" % _short(e, 80))
    lines.append("- 叙事偏好/长期记忆：search_memory 按需；私人数据 sensitivity=private，需 owner 权限。")
    return {"region": "user_profile", "title": REGION_TITLES["user_profile"],
            "text": "\n".join(lines), "items": items}


# ---------------------------------------------------------------- 自我认知区

_RUNTIME_CACHE = {"ts": 0.0, "val": None}


def _os_label():
    """实测 OS 版本标签。Windows 11 的 platform.release() 仍返回 '10'（API 兼容谎言），
    所以按 build 号判：build ≥ 22000 是 11。声明类字段必须能被实测验证。"""
    try:
        if os.name == "nt":
            import sys as _sys
            b = getattr(_sys.getwindowsversion(), "build", 0)
            return "Windows %d" % (11 if b >= 22000 else 10)
    except Exception:
        pass
    return "%s %s" % (platform.system(), platform.release())


def _runtime_snapshot(cfg=None):
    now = time.time()
    if _RUNTIME_CACHE["val"] is not None and now - _RUNTIME_CACHE["ts"] < 60:
        return _RUNTIME_CACHE["val"]
    out = {"model": "", "n_ctx": None, "source": ""}
    try:
        c = _load_json(ROOT / "config.json", {}) or {}
        out["model"] = str(((c.get("llm") or {}).get("model") or
                            ((c.get("agent") or {}).get("engine") and "")) or "")
    except Exception:
        pass
    try:
        # 轻量问一次 /props（0.6s 超时）；失败不影响
        import urllib.request
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with op.open("http://127.0.0.1:18102/props", timeout=0.6) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        dgs = d.get("default_generation_settings") or {}
        out["n_ctx"] = dgs.get("n_ctx") or d.get("n_ctx") or out["n_ctx"]
        mp = str(d.get("model_path") or "")
        if mp:
            out["model_file"] = os.path.basename(mp)
        out["source"] = "127.0.0.1:18102 /props"
    except Exception:
        pass
    _RUNTIME_CACHE.update({"ts": now, "val": out})
    return out


def self_awareness_resident(cfg=None, readonly=False):
    cfg = cfg or cc.load()
    items, lines = [], []
    lines.append("【自我认知区·常驻（最高优先/稳定前缀）】")
    # 只放日期（天粒度）：稳定前缀。精确到秒的时间移到 L3 末尾的 dynamic_tail()。
    lines.append("- 日期/时区：%s（Asia/Shanghai，UTC+8）" % time.strftime("%Y-%m-%d"))
    lines.append("- 角色：用户的私人助理，运行在用户自己的 Windows 电脑上；"
                 "循环=pi，工具/闸门=本机 MCP（wb-tools / wb-coding）。")
    try:
        host = socket.gethostname()
    except Exception:
        host = "?"
    lines.append("- 设备/路径：%s / %s / 工作区 %s" % (_os_label(), host, ROOT))
    try:
        rt = _runtime_snapshot(cfg)
        if rt.get("model") or rt.get("n_ctx"):
            lines.append("- 本地模型：%s%s（n_ctx=%s，%s）" % (
                rt.get("model") or rt.get("model_file") or "?",
                (" / " + rt["model_file"]) if rt.get("model_file") and rt.get("model") else "",
                rt.get("n_ctx") or "?", rt.get("source") or "config.json"))
    except Exception:
        pass
    if readonly:
        lines.append("- 能力边界（公网只读）：只挂 wb-tools 只读白名单；无写/无执行/无 coding 工具；"
                     "敏感画像不注入。")
    else:
        lines.append("- 能力边界：无内置 bash/edit/write（--no-builtin-tools）；"
                     "改文件/执行走 wb-coding 沙箱与审批闸门；写持仓等高风险工具默认隐藏/需确认。")
    # 工具目录索引
    try:
        import tool_router as tr
        cat = tr.catalog_lines(readonly=readonly)
        if cat:
            lines.append("- 工具目录（仅索引；完整 schema 选中才注入 L2，缺工具走 tool_search）：")
            lines.extend(cat)
            items.append(_item("self_awareness", "tool_catalog", "工具目录索引",
                               "共 %d 个工具（索引，不含完整 schema）" % len(tr.load_catalog(readonly=readonly)),
                               pointer={"schema_ref": "state/context/tool_catalog.json"},
                               source={"kind": "tool", "uri": "tool_router.catalog"},
                               observed_at=_iso(), truth_status="T",
                               permissions=["owner"], sensitivity="public"))
    except Exception as e:
        lines.append("- 工具目录：暂不可用（%s）" % _short(e, 80))
    # 2026-12-23 去重：原「- 铁律：只用原生 tool call；数字带来源+日期；U 不作依据、X 报冲突」
    # 与 L1 SYSTEM_PROMPT 铁律/装配契约重复，删这一行（L1 是唯一来源）。
    return {"region": "self_awareness", "title": REGION_TITLES["self_awareness"],
            "text": "\n".join(lines), "items": items}


# ---------------------------------------------------------------- 汇总常驻块

def build_resident(cfg=None, sid="", readonly=False, order=None):
    cfg = cfg or cc.load()
    _reg = cfg.get("regions") or {}
    # 2026-12-31 前缀缓存：静态块在前、动态块在后；显式 render_order 优先于旧 enabled。
    order = order or _reg.get("render_order") or _reg.get("enabled") or \
        ["self_awareness", "knowledge", "user_profile", "workspace"]
    blocks = []
    for region in order:
        try:
            if region == "knowledge":
                b = knowledge_resident(cfg)
            elif region == "workspace":
                b = workspace_resident(cfg, sid=sid, public=readonly)
            elif region == "user_profile":
                b = user_profile_resident(cfg, public=readonly)
            elif region == "self_awareness":
                b = self_awareness_resident(cfg, readonly=readonly)
            else:
                continue
            blocks.append(b)
        except Exception as e:
            blocks.append({"region": region, "title": REGION_TITLES.get(region, region),
                           "text": "【%s】暂不可用：%s" % (REGION_TITLES.get(region, region), _short(e, 80)),
                           "items": []})
    return {"regions": blocks}


# ---------------------------------------------------------------- 本轮候选召回

def _pick_libs(q):
    libs = ["kb"]
    if any(w in q for w in _INVEST_WORDS):
        libs.append("invest")
    if any(w in q for w in _QA_WORDS):
        libs.append("qa")
    return libs


def _norm_rel(path):
    return str(path or "").replace("\\", "/")


def dynamic_tail(now=None):
    """L3 末尾的本轮时点（易变，放在静态前缀之后；见 docs/RUNTIME-RECALL-20261231.md §五）。"""
    return "【本轮时点】当前时间：%s（Asia/Shanghai，UTC+8）" % _iso(now)


def _sharp_query(q, lib="kb", k=8):
    """查询归一化：jieba 分词后取 IDF 最高的 k 个词。

    长整句里大量低 IDF 词既拖慢 postings 扫描，又把 idf_ratio 摊平（「接着写提示词吧…」
    19 词 → matched 7/19、idf 0.25）。只取高 IDF 词后，同一语义意图的检索更准、更快。
    任一步失败返回原查询（fail-open，不因优化让召回整体失败）。
    """
    try:
        import rag_index
        toks = []
        for t in rag_index.tokenize(q):
            if t not in toks:
                toks.append(t)
        if not toks:
            return ""
        if len(toks) <= k:
            return q
        import sqlite3
        import math
        p = Path(rag_index.db_path(lib))
        if not p.exists():
            return q
        con = sqlite3.connect(str(p))
        try:
            row = con.execute("SELECT value FROM meta WHERE key='chunks'").fetchone()
            N = int(row[0]) if row else 0
            ph = ",".join("?" * len(toks))
            df = dict(con.execute(
                "SELECT token, COUNT(*) FROM postings WHERE token IN (%s) GROUP BY token" % ph,
                toks).fetchall())
        finally:
            con.close()
        idf = {}
        for t in toks:
            d = int(df.get(t) or 0)
            if d <= 0 or (N and d > N * 0.5):
                continue
            idf[t] = math.log(1 + (N - d + 0.5) / (d + 0.5))
        if not idf:
            return q
        ranked = sorted(idf.items(), key=lambda kv: (-kv[1], kv[0]))[:k]
        return " ".join(t for t, _ in ranked)
    except Exception:
        return q


def _kb_wanted(q, public=False):
    """非知识型任务跳过 kb 召回（用 tool_router 的选择判断；无路由/无选择时保守查 kb）。"""
    try:
        import tool_router as tr
        r = tr.route(q, readonly=bool(public), log=False)
        sel = [s.get("name") for s in (r.get("selected") or []) if isinstance(s, dict)]
        if sel and "search_notes" not in sel:
            return False
        return True
    except Exception:
        return True


def _call_with_timeout(fn, timeout_s):
    """硬超时：query/搜索在子线程执行，超时返回 None（线程自行跑完，不阻塞本轮）。"""
    res = {}

    def _w():
        try:
            res["val"] = fn()
        except Exception as e:      # noqa: BLE001
            res["err"] = e

    t = threading.Thread(target=_w, daemon=True, name="tf-dca-recall")
    t.start()
    t.join(max(0.0, float(timeout_s)))
    if t.is_alive() or "err" in res:
        return None
    return res.get("val")


def _file_obs(uri, fallback=None):
    try:
        return _iso(Path(uri).stat().st_mtime)
    except Exception:
        return fallback or _iso()


def recall_candidates(query, cfg=None, sid="", public=False, top_k=None, timeout_ms=None,
                      query_plan=None):
    """本轮候选召回：kb/invest/qa RAG + memory + handoff 目录。

    每源独立 try/except（一个源炸不拖垮整轮）。超时/失败 → 少一个来源，不抛错。
    候选字段齐全（见 schema/memory_item.json 的子集）。
    """
    cfg = cfg or cc.load()
    reg = cfg.get("regions") or {}
    q = " ".join(str(query or "").split())
    if len(q) < 4:
        return []
    # Query Plan 决定“允许搜索哪些来源”；它不是候选相关性证明，更不是注入许可。
    try:
        from tf_dca_core.query_plan import compile_query_plan, retrieval_query
    except ImportError:
        from .tf_dca_core.query_plan import compile_query_plan, retrieval_query
    plan = compile_query_plan(q, supplied=query_plan)
    scopes = set(plan.get("source_scopes") or [])
    # 不把一个无法解释来源范围的旧字符串请求退化成全源搜索。
    if not scopes:
        return []
    search_q = retrieval_query(plan) or q
    # 2026-12-31 召回质量/速度（docs/RUNTIME-RECALL-20261231.md）：
    #   查询归一化（高 IDF k 词）+ idf_ratio 相关性门 + 非知识型任务跳过 kb + kb 搜索硬超时。
    sharp = bool(reg.get("recall_sharp_query", True))
    qk = int(reg.get("recall_query_topk") or 8)
    min_idf = float(reg.get("recall_min_idf_ratio") or 0.5)
    skip_other = bool(reg.get("recall_skip_other_intent", True))
    ck = (q, search_q, plan.get("task_type"), tuple(sorted(scopes)),
          bool(public), sharp, qk, min_idf, skip_other, str(sid or ""))
    _hit = _RECALL_CACHE.get(ck)
    if _hit and time.time() - _hit[0] < _RECALL_TTL:
        return [dict(x) for x in _hit[1]]
    k_total = int(top_k or reg.get("recall_top_k") or 4)
    max_chars = int(reg.get("recall_max_chars") or 220)
    deadline = time.time() + float(timeout_ms or reg.get("recall_timeout_ms") or 1500) / 1000.0
    out = []

    def _left():
        return max(0.0, deadline - time.time())

    # ---- knowledge: rag_index
    try:
        import rag_index
        libs = [lib for lib, scope in (("kb", "kb"), ("invest", "invest"), ("qa", "qa"))
                if scope in scopes]
        per = max(1, k_total - 1) if len(libs) == 1 else 2
        kb_ok = _kb_wanted(search_q, public) if skip_other else True
        for lib in libs:
            if time.time() > deadline:
                break
            try:
                if lib == "kb" and not kb_ok:
                    continue
                q_lib = _sharp_query(search_q, lib, qk) if sharp else search_q
                if not q_lib:
                    continue
                rem = deadline - time.time()
                if rem <= 0:
                    break
                hits = _call_with_timeout(
                    lambda _lib=lib, _q=q_lib, _top=per: rag_index.search(
                        _lib, _q, top=_top, max_chars=max_chars), rem) or []
                if lib == "kb" and min_idf > 0:
                    # rag_index 的 idf_ratio 是「命中词 IDF 和 / 查询词 IDF 和」（相对归一化后查询）。
                    hits = [h for h in hits
                            if h.get("idf_ratio") is None
                            or float(h.get("idf_ratio") or 0) >= min_idf]
            except Exception:
                continue
            for h in hits[:per]:
                rel = _norm_rel(h.get("path"))
                root = str((rag_index.info(lib) or {}).get("root") or "")
                uri = str(Path(root) / rel) if root and not os.path.isabs(rel) else rel
                out.append({
                    "id": _safe_id("rag:%s:%s:%s" % (lib, rel, h.get("line") or "")),
                    "region": "knowledge", "type": "chunk", "kind": "narrative",
                    "title": os.path.basename(rel),
                    "summary": _short(h.get("text"), max_chars),
                    "content": h.get("text") or "",
                    "pointer": {"file": uri, "line": h.get("line")},
                    "source": {"kind": "file", "uri": uri, "library": lib},
                    "observed_at": _file_obs(uri, _iso()),
                    "relevance_raw": h.get("score"),
                    "tags": [lib],
                    "sensitivity": "public", "permissions": ["owner"],
                    "version": 1,
                })
    except Exception:
        pass

    # ---- memory_store（长期记忆；有热缓存；仅出现「记忆/偏好/之前/…」时才查）
    if time.time() < deadline and "memory" in scopes:
        try:
            deadline += 6.0          # 首次冷加载要 ~3–7s：给记忆源单独宽限，别让 kb 吃掉它
            import memory_store as ms
            hits, meta = ms.search(search_q, top=2, max_chars=max_chars)
            for i, h in enumerate(hits or []):
                key = h.get("key") or ""
                out.append({
                    "id": _safe_id("mem:%s" % key),
                    "region": "user_profile" if any(w in key for w in ("偏好", "用户", "画像", "持仓"))
                    else "workspace",
                    "type": "memory", "kind": "narrative",
                    "title": key[:80], "summary": _short(h.get("value"), max_chars),
                    "content": h.get("value") or "",
                    "pointer": {"entry_id": key,
                                "file": str(getattr(ms, "DEFAULT_PATH", "memcore.jsonl"))},
                    "source": {"kind": "inference", "uri": "memcore:%s" % key},
                    "observed_at": (h.get("date") or _iso())[:10] + "T00:00:00",
                    "relevance_raw": h.get("score"), "tags": list(h.get("tags") or []),
                    "sensitivity": "private", "permissions": ["owner"], "version": 1,
                })
        except Exception:
            pass

    # ---- handoff 目录层（只作定位线索）
    if not public and time.time() < deadline and "handoff" in scopes:
        try:
            import handoff_store as hs
            for hh in (hs.recall(search_q, top=2) or []):
                p = str(Path(hs.DIR) / hh.get("file"))
                out.append({
                    "id": _safe_id("handoff:%s" % hh.get("file")),
                    "region": "workspace", "type": "handoff", "kind": "handoff",
                    "title": hh.get("file"), "summary": _short(hh.get("text"), max_chars),
                    "content": hh.get("text") or "",
                    "pointer": {"file": p},
                    "source": {"kind": "file", "uri": p},
                    "observed_at": _file_obs(p),
                    "relevance_raw": hh.get("score"),
                    "sensitivity": "private", "permissions": ["owner"], "version": 1,
                })
        except Exception:
            pass

    # 当前任务 handoff 是独立来源：仅在宿主明确授予 active_handoff scope 时，
    # 且必须有 session id；绝不从全局目录挑“最新”记录冒充当前任务状态。
    if not public and time.time() < deadline and "active_handoff" in scopes and sid:
        try:
            import handoff_store as hs
            d = Path(hs.DIR)
            pref = hs._name(sid, "").rsplit("-r", 1)[0]
            files = sorted(
                [p for p in d.glob("*.json") if p.name.startswith(pref)],
                key=lambda p: p.stat().st_mtime, reverse=True)
            if files:
                doc = _load_json(files[0], {}) or {}
                slots = doc.get("slots") or {}
                summary = _slots_brief(slots)
                p = str(files[0])
                out.append({
                    "id": _safe_id("active-handoff:%s" % files[0].name),
                    "region": "workspace", "type": "handoff", "kind": "active_handoff",
                    "title": files[0].name, "summary": _short(summary, max_chars),
                    "content": summary, "pointer": {"file": p},
                    "source": {"kind": "file", "uri": p},
                    "observed_at": _file_obs(p),
                    "sensitivity": "private", "permissions": ["owner"], "version": 1,
                    "tags": ["active_handoff"],
                })
        except Exception:
            pass

    # 2026-12-21 真实需求验收踩到的严重 bug：OCR/mobi 垃圾 chunk 带 \x00/\x08 进 L3 →
    # pip argv ValueError: embedded null character → 整轮请求失败。
    # 读不了的知识不是知识：控制符占比高的 chunk 直接不注入；其余文本清掉控制符。
    try:
        from context_manager import clean_text, control_ratio
        kept = []
        for c in out:
            raw = str(c.get("summary") or "")
            if "\x00" in raw or control_ratio(raw) >= 0.02:
                continue
            c["title"] = clean_text(c.get("title") or "")
            c["summary"] = clean_text(raw)
            c["content"] = clean_text(c.get("content") or "")
            kept.append(c)
        out = kept
    except Exception:
        pass

    # 去重（同 id 只留最高 relevance_raw）+ 截断到 top_k
    best = {}
    for c in out:
        cid = c["id"]
        if cid not in best or float(c.get("relevance_raw") or 0) > float(best[cid].get("relevance_raw") or 0):
            best[cid] = c
    cands = list(best.values())
    cands = [ct.normalize_item(c) for c in cands[: max(k_total, 1) * 2]]   # 交给打分后再截
    _RECALL_CACHE[ck] = (time.time(), [dict(x) for x in cands])
    if len(_RECALL_CACHE) > 64:
        for k in sorted(_RECALL_CACHE, key=lambda k: _RECALL_CACHE[k][0])[:32]:
            _RECALL_CACHE.pop(k, None)
    return cands


def prewarm():
    """后台预热：rag 索引 + memory 词表 + picture_logic 索引（首请求不付冷启动）。"""
    out = {}
    for name, fn in (
        ("rag", lambda: __import__("rag_index").search("kb", "预热", top=1, max_chars=20)),
        ("memory", lambda: __import__("memory_store").search("预热 记忆", top=1)),
        ("picture", lambda: __import__("picture_logic").build_index(refresh=False)),
    ):
        t0 = time.time()
        try:
            fn()
            out[name] = round(time.time() - t0, 2)
        except Exception as e:
            out[name] = "ERR:%s" % e
    return out


def render_recall(cands, cfg=None, mode="shadow"):
    """把（已打分分桶的）候选渲染成 L3 注入块文字。"""
    cfg = cfg or cc.load()
    if not cands:
        return ""
    lines = ["【本轮召回·L3 注水（%s；每条带 区/真值态/分数/日期；原文或摘要按门控）】" % (
        "shadow 记录" if mode == "shadow" else "active 门控")]
    for c in cands:
        bucket = c.get("bucket") or "summary_pointer"
        if bucket == "drop":
            continue
        head = "- [%s·%s·%s s=%.2f %s] %s" % (
            {"knowledge": "知", "workspace": "工", "user_profile": "画",
             "self_awareness": "我", "chat": "聊"}.get(c.get("region"), c.get("region") or "?"),
            c.get("truth_status") or "U_UNCOVERED", bucket, float(c.get("score") or 0),
            (c.get("observed_at") or "")[:10], _short(c.get("title"), 60))
        ptr = c.get("pointer") or {}
        ref = ""
        if ptr.get("file"):
            ref = " ⟨%s%s⟩" % (_short(ptr.get("file"), 90),
                               (":%s" % ptr.get("line")) if ptr.get("line") else "")
        if bucket in ("full_inject", "summary_pointer", "original_with_flag"):
            body = c.get("summary") or _short(c.get("content"), 200)
            lines.append(head + " " + body + ref)
        else:                                       # pointer_only
            lines.append(head + " （仅指针）" + ref)
    if len(lines) == 1:
        return ""
    return "\n".join(lines)
