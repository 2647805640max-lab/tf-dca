# -*- coding: utf-8 -*-
"""真值核验器（确定性，不经过模型）。

为什么要有它：提示词能让模型"显得"在核验，但真值判断必须可复现。
这个脚本只做一件事 —— 拿「断言」去「事实源」现场比对，输出真值与证据。

v1.0（2026-12-21）多态真值：U 不再是一个筐，细分 9 态
    T         断言与事实源当前值一致，且源比断言新或同版
    F         断言被事实源否定（如 file.contains 找不到 / 明确否证）
    X         冲突：不一致；同一 subject 多值；不静默择一
    S         一致但源已过期（> MAX_STALE_DAYS）→ 可用须标日期
    U_NOREF   事实源/文件/路径不存在（无指称）
    U_UNPARSED 断言自身写坏（未知 source、缺 key、表达式解析失败）
    U_UNCOVERED 源里没有覆盖这条断言（如 rules.json 没有该 key）
    U_STALE   源不可读/已失效但可追溯
    U_TIMEOUT 判定超时（由 truth_gate 层包超时）

2026-12-30 安全修订（P0/P1，审计后）：
  · operation 显式语义：`lookup` 只查当前值；`verify` 才比较真假。
    旧 shape（带 value 无 operation）按 verify；不带 value 的按 lookup（不再误判 X）。
  · as_of 贯穿 load_rules / resolve_gate / check_all_gate：规则与文件的年龄统一用冻结时间。
  · 文件 hash 统一 normalized_sha256（utf8-lf-v1，跨平台一致）；凭证带 hash_spec。
  · verification_record：由本模块签发/核验，绑定 assertion_id、claim_hash、source_hash、
    rules_version、verified_at；内核验时**重新判定**，候选自带的 status 永远不算数。
  · 注意：verification_record 的信任来自"绑定可信断言库 + 现场重算"，不是来自字符串本身。

兼容：resolve() 仍返回旧的 T/S/U/X（U_* → U）；新代码用 resolve_gate()/check_all_gate()。
"""
import argparse
import hashlib
import io
import json
import os
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

# 2026-12-30 抽 core：本文件移入 tf_dca_core/（唯一实现；宿主 truth_check.py 变 facade）。
#   WB 只用于默认数据路径（claims.jsonl 在宿主 state/truth/）；都可用环境变量覆盖：
#   WB_PCAPI_ROOT / WB_CLAIMS_PATH / WB_RULES_PATH。
WB = Path(os.environ.get("WB_PCAPI_ROOT") or r"<WB_ROOT>")
CLAIMS = Path(os.environ.get("WB_CLAIMS_PATH") or (WB / "state" / "truth" / "claims.jsonl"))
RULES = Path(os.environ.get("WB_RULES_PATH") or os.path.expanduser(r"~\.dsh\finwatch\rules.json"))
MAX_STALE_DAYS = 120          # 事实源超过这么久没动，即便数值一致也只给 S

# 公开仓里路径已脱敏成 <TF_DCA>/...；把 <TF_DCA> 解析回仓库根，让 file 锚点可复现。
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ASSERTION_STORE = REPO_ROOT / "assertions" / "assertions.jsonl"

# ---------------- 核验凭证（verification_record）----------------
VERIFIER_ID = "tf_dca_core.truth_check"
VERIFICATION_VERSION = "1.0"
HASH_SPEC = {"algorithm": "sha256", "normalization": "utf8-lf-v1"}
MAX_VERIFY_AGE_DAYS = 30      # 凭证超过这么久未重核 → 失效
VERIFICATION_FIELDS = ("assertion_id", "status", "verifier", "source_hash",
                       "rules_version", "verified_at", "verification_version")


def expand_path(p):
    """展开公开仓占位符：<TF_DCA> → 仓库根（可用 TF_DCA_ROOT 覆盖）。其余 <...> 原样保留。"""
    s = str(p or "")
    root = os.environ.get("TF_DCA_ROOT") or str(REPO_ROOT)
    return s.replace("<TF_DCA>", root)


def _as_of_ts(as_of):
    """把 as_of 统一成 epoch 秒。None=真实当前时间；接受 epoch/date/datetime/ISO 字符串。"""
    if as_of is None:
        return time.time()
    if isinstance(as_of, (int, float)):
        return float(as_of)
    if isinstance(as_of, datetime):
        return as_of.timestamp()
    if isinstance(as_of, date):
        return datetime(as_of.year, as_of.month, as_of.day).timestamp()
    s = str(as_of).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    d = datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.astimezone()
    return d.timestamp()


def normalized_sha256(path):
    """utf8-lf-v1：CRLF→LF 后取 sha256（与 git blob 归一键一致，跨平台稳定）。"""
    with open(path, "rb") as f:
        data = f.read()
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def hash_descriptor(path):
    """来源协议里的 hash 描述（算法 + 归一规范 + 摘要）。"""
    return {"algorithm": HASH_SPEC["algorithm"], "normalization": HASH_SPEC["normalization"],
            "digest": normalized_sha256(path)}


def claim_digest(claim):
    """断言对象的规范化指纹（键排序、紧凑 JSON、UTF-8）。"""
    s = json.dumps(claim, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


try:                          # 9 态顺序的唯一事实源在 contract.py（2026-12-30 起不各写一份）
    from . import contract as _ct
except ImportError:
    import contract as _ct
_GATE_STATES = _ct.TRUTH_STATES


def legacy_status(gate):
    """多态 → 旧粗粒度。"""
    if gate in ("T", "F", "X", "S"):
        return gate
    return "U"


def load_rules(as_of=None):
    """运行时规则（引擎实际执行的那份）。返回 (dict, meta)。年龄按 as_of 计。"""
    try:
        raw = json.loads(RULES.read_text(encoding="utf-8"))
    except Exception as e:
        return {}, {"ok": False, "error": "rules.json 读不到：%s" % e,
                    "gate": "U_NOREF" if not RULES.exists() else "U_STALE"}
    r = raw.get("rules", raw)
    if not isinstance(r, dict):
        return {}, {"ok": False, "error": "rules.json 结构不认识", "gate": "U_UNPARSED"}
    mt = RULES.stat().st_mtime
    now = _as_of_ts(as_of)
    return r, {"ok": True, "path": str(RULES), "mtime": mt,
               "date": time.strftime("%Y-%m-%d", time.localtime(mt)),
               "age_days": round(max(0.0, (now - mt) / 86400.0), 1),
               "version": r.get("version")}


def _rule_age_days(rmeta, now):
    mt = rmeta.get("mtime")
    if mt is not None:
        return max(0.0, (now - float(mt)) / 86400.0)
    return float(rmeta.get("age_days") or 0.0)


def resolve_gate(claim, rules, rmeta, as_of=None):
    """唯一判定入口（多态）。返回 (gate_status, 当前值, 说明)。

    operation:
      · "lookup" —— 只查询当前值/来源，不做真假比较（返回 T/S 表示源新鲜度）。
      · "verify" —— 与事实源比较，返回 T/F/X/S。规则类需要 value。
      · 缺省：带 value → verify；不带 value → lookup（旧调用者的只读语义）。
    as_of: 冻结时间；规则与文件年龄都用它。
    """
    if not isinstance(claim, dict):
        return "U_UNPARSED", None, "断言不是 JSON 对象"
    now = _as_of_ts(as_of)
    src = (claim.get("source") or "rules").strip().lower()
    op = str(claim.get("operation") or "").strip().lower()

    if src == "rules":
        key = claim.get("key") or ""
        if not key:
            return "U_UNPARSED", None, "断言缺少 key"
        if not rmeta.get("ok"):
            return rmeta.get("gate") or "U_STALE", None, rmeta.get("error") or "rules.json 不可用"
        if key not in rules:
            return "U_UNCOVERED", None, "rules.json 里没有键 %s，无法赋值" % key
        cur = rules[key]
        age = _rule_age_days(rmeta, now)
        mt = rmeta.get("mtime")
        src_date = (time.strftime("%Y-%m-%d", time.localtime(mt))
                    if mt is not None else rmeta.get("date"))
        src_desc = "rules.json v%s（%s，age %.1f 天）" % (rmeta.get("version"), src_date, age)
        if not op:
            op = "verify" if "value" in claim else "lookup"
        if op in ("lookup", "get", "query"):
            return ("S" if age > MAX_STALE_DAYS else "T"), cur, \
                "查询当前值（lookup，不做真假比较）← %s" % src_desc
        if op not in ("verify", "check"):
            return "U_UNPARSED", None, "未知 operation：%r（应为 lookup / verify）" % op
        if "value" not in claim:
            return "U_UNPARSED", cur, "verify 缺少 value（只查当前值请用 operation=lookup）"
        want = claim.get("value")
        # 数值容差：2026-12-31 修。插件 schema 一直宣告 tolerance，但这一层原先写死 1e-9，
        # 导致「声明值在容差内」也被判 X（假冲突）。缺省/None → 1e-9（行为不变）。
        tol = 1e-9
        tol_raw = claim.get("tolerance")
        if tol_raw is not None:
            if isinstance(tol_raw, bool) or not isinstance(tol_raw, (int, float)) or tol_raw < 0:
                return "U_UNPARSED", cur, "tolerance 必须是非负数，收到 %r" % (tol_raw,)
            tol = float(tol_raw)
        if isinstance(want, (int, float)) and isinstance(cur, (int, float)) \
                and not isinstance(want, bool) and not isinstance(cur, bool):
            same = abs(float(cur) - float(want)) <= tol
        else:
            same = (str(cur).strip() == str(want).strip())
        if same:
            if age > MAX_STALE_DAYS:
                return "S", cur, "一致，但源已 %.1f 天没更新（%s）" % (age, src_desc)
            return "T", cur, "一致 ← %s" % src_desc
        return "X", cur, "断言 %s ≠ 现值 %s ← %s" % (want, cur, src_desc)

    if src == "file":
        p = Path(expand_path(claim.get("path") or ""))
        if not claim.get("path") or not p.exists():
            return "U_NOREF", None, "文件不存在：%s" % p
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            return "U_NOREF", None, "读不了：%s" % e
        needle = claim.get("contains") or ""
        if needle and needle not in txt:
            return "F", None, "文件里找不到该断言原文（%s）" % p
        mt = p.stat().st_mtime
        age = max(0.0, (now - mt) / 86400.0)
        desc = "%s（mtime %s，age %.1f 天）" % (
            p.name, time.strftime("%Y-%m-%d", time.localtime(mt)), age)
        return ("S" if age > MAX_STALE_DAYS else "T"), None, "原文命中 ← " + desc

    return "U_UNPARSED", None, "未知 source：%s" % src


def resolve(claim, rules, rmeta, as_of=None):
    """旧接口：返回 (T/S/U/X, 当前值, 说明)。多态状态折回 U。"""
    st, cur, why = resolve_gate(claim, rules, rmeta, as_of=as_of)
    return legacy_status(st), cur, why


def check_all_gate(claims, as_of=None):
    """多态版 check_all：rows[i] 带 gate_status（另带 status=旧粗粒度）。"""
    rules, rmeta = load_rules(as_of)
    rows = []
    for c in claims:
        st, cur, why = resolve_gate(c, rules, rmeta, as_of=as_of)
        rows.append({"claim": c, "status": legacy_status(st), "gate_status": st,
                     "current": cur, "why": why})

    # 交叉冲突：同一个 subject 的两条断言，值不同且都声称有效
    by_subj = {}
    for r in rows:
        if r["gate_status"] in ("T", "S", "X", "F"):
            by_subj.setdefault(r["claim"].get("subject") or "", []).append(r)
    cross = []
    for subj, group in by_subj.items():
        vals = {json.dumps(g["claim"].get("value"), ensure_ascii=False) for g in group}
        if len(vals) > 1:
            cross.append({"subject": subj,
                          "values": [{"value": g["claim"].get("value"),
                                      "as_of": g["claim"].get("as_of"),
                                      "by": g["claim"].get("asserted_by")} for g in group]})
    return rows, cross, rmeta


def check_all(claims, as_of=None):
    """旧接口：rows[i]["status"] ∈ T/S/U/X（保持不变）。"""
    rows, cross, rmeta = check_all_gate(claims, as_of=as_of)
    for r in rows:
        r.pop("gate_status", None)
    return rows, cross, rmeta


# ---------------------------------------------------------------- 核验凭证
def _iso_from_ts(ts):
    return datetime.fromtimestamp(ts, timezone.utc).astimezone().isoformat(timespec="seconds")


def _parse_iso(s):
    if not isinstance(s, str) or not s.strip():
        return None
    t = s.strip()
    if t.endswith("Z"):
        t = t[:-1] + "+00:00"
    try:
        d = datetime.fromisoformat(t)
    except Exception:
        try:
            d = datetime.strptime(t[:10], "%Y-%m-%d")
        except Exception:
            return None
    if d.tzinfo is None:
        d = d.astimezone()
    return d.timestamp()


def source_hash_for(claim_or_source, as_of=None):
    """按来源类型计算 source_hash（rules → 规则快照；file → 文件内容）。"""
    c = claim_or_source or {}
    src = c.get("source")
    kind = src.get("kind") if isinstance(src, dict) else src
    if kind in (None, "rules"):
        try:
            return normalized_sha256(str(RULES))
        except Exception:
            return ""
    if kind == "file":
        raw = c.get("path")
        if not raw and isinstance(src, dict):
            raw = src.get("path") or src.get("uri") or src.get("file")
        p = expand_path(raw)
        try:
            return normalized_sha256(p) if p and os.path.exists(p) else ""
        except Exception:
            return ""
    return ""


def build_verification_record(claim, assertion_id, as_of=None, rules=None, rmeta=None):
    """由可信判定路径签发核验凭证（唯一签发口）。

    绑定：assertion_id + claim_hash + source_hash + rules_version + verified_at。
    注意：凭证本身不是可信来源；验证时仍会加载可信断言库并**重新判定**。
    """
    if rules is None or rmeta is None:
        rules, rmeta = load_rules(as_of)
    now = _as_of_ts(as_of)
    st, cur, why = resolve_gate(claim, rules, rmeta, as_of=now)
    src = (claim or {}).get("source") or "rules"
    sh = source_hash_for(claim, as_of=now)
    return {
        "assertion_id": assertion_id,
        "status": st,
        "verifier": VERIFIER_ID,
        "source_hash": sh,
        "hash_spec": dict(HASH_SPEC),
        "source_kind": src,
        "rules_version": rmeta.get("version"),
        "verified_at": _iso_from_ts(now),
        "verification_version": VERIFICATION_VERSION,
        "claim_hash": claim_digest(claim),
    }


def load_assertion_store(path=None):
    """读取可信断言库（assertions/assertions.jsonl）。返回 list[dict]。"""
    p = path or os.environ.get("TF_DCA_ASSERTION_STORE") or str(DEFAULT_ASSERTION_STORE)
    out = []
    try:
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except Exception:
                        continue
    except Exception:
        return []
    return out


def verify_verification_record(record, as_of=None, assertion_store=None,
                               rules=None, rmeta=None, max_age_days=MAX_VERIFY_AGE_DAYS):
    """核验凭证：只看可信路径（断言库 + 现场重判），不信 record 里的 status 字样。

    返回 (ok: bool, why: str, status: str|None)。任何一项不满足 → (False, reason, None)。
    """
    now = _as_of_ts(as_of)
    if not isinstance(record, dict):
        return False, "verification_record 不是对象", None
    missing = [k for k in VERIFICATION_FIELDS if k not in record]
    if missing:
        return False, "verification_record 缺字段：%s" % ",".join(missing), None
    if record.get("verifier") != VERIFIER_ID:
        return False, "verifier 不是可信判定器：%r" % (record.get("verifier"),), None
    if str(record.get("verification_version")) != VERIFICATION_VERSION:
        return False, "verification_version 不支持：%r" % (record.get("verification_version"),), None
    if record.get("hash_spec") != HASH_SPEC:
        return False, "hash_spec 不是 %s" % json.dumps(HASH_SPEC, ensure_ascii=False), None
    st = record.get("status")
    if st not in _GATE_STATES:
        return False, "凭证 status 非法：%r" % (st,), None
    if rules is None or rmeta is None:
        rules, rmeta = load_rules(now)
    if not rmeta.get("ok"):
        return False, "规则不可用：%s" % rmeta.get("error"), None

    store = assertion_store if isinstance(assertion_store, list) else load_assertion_store(assertion_store)
    entry = next((a for a in store if isinstance(a, dict) and a.get("id") == record.get("assertion_id")), None)
    if entry is None:
        return False, "assertion_id 不在可信断言库：%r" % (record.get("assertion_id"),), None
    claim = entry.get("claim")
    if not isinstance(claim, dict):
        return False, "可信断言没有 claim", None
    if record.get("claim_hash") != claim_digest(claim):
        return False, "claim_hash 与可信断言不符（凭证不是为这条断言签发的）", None
    if record.get("rules_version") != rmeta.get("version"):
        return False, "rules_version 已变：凭证 %r ≠ 当前 %r" % (
            record.get("rules_version"), rmeta.get("version")), None

    # 来源哈希：按可信断言的 source 现算（不看候选提供的 hash）
    src = entry.get("source") or {}
    if src.get("kind") == "file":
        p = expand_path(src.get("path"))
        if not p or not os.path.exists(p):
            return False, "可信断言的源文件不存在：%s" % src.get("path"), None
        cur_hash = normalized_sha256(p)
    elif src.get("kind") == "rules":
        cur_hash = source_hash_for({"source": "rules"}, now)
    else:
        return False, "可信断言来源类型不支持核验：%r" % (src.get("kind"),), None
    if not record.get("source_hash") or record.get("source_hash") != cur_hash:
        return False, "source_hash 与当前来源不符（源已变化）", None

    vts = _parse_iso(record.get("verified_at"))
    if vts is None:
        return False, "verified_at 不是合法时间", None
    if vts > now + 300:
        return False, "verified_at 晚于核验时间（未来时间）", None
    if (now - vts) / 86400.0 > max_age_days:
        return False, "核验凭证已过期（%.1f 天 > %s 天）" % ((now - vts) / 86400.0, max_age_days), None
    ra = entry.get("revalidate_at")
    if ra:
        try:
            if datetime.fromtimestamp(now).date() > datetime.strptime(str(ra)[:10], "%Y-%m-%d").date():
                return False, "可信断言已过 revalidate_at（%s）" % ra, None
        except Exception:
            pass

    # 现场重判：凭证 status 必须等于重判结果，且等于断言库里的可信状态
    st2, _, why2 = resolve_gate(claim, rules, rmeta, as_of=now)
    if st != st2:
        return False, "凭证 status=%s 与现场重判 %s 不符（%s）" % (st, st2, str(why2)[:80]), None
    if entry.get("status") != st2:
        return False, "断言库状态 %r 与现场重判 %s 不符（需先跑 assertion_patrol）" % (
            entry.get("status"), st2), None
    return True, "凭证有效：%s 现场重判=%s" % (record.get("assertion_id"), st2), st2


def _load_claims(path):
    claims = []
    for line in io.open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("//"):
            continue
        try:
            claims.append(json.loads(line))
        except Exception:
            # v1.0：坏行单独记 U_UNPARSED，不再静默丢弃
            claims.append({"_parse_error": line[:120]})
    return claims


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--claims", default=str(CLAIMS))
    ap.add_argument("--as-of", default=None)
    a = ap.parse_args()

    p = Path(a.claims)
    if not p.exists():
        print("没有断言文件：%s" % p)
        print("先用 --seed 生成，或手写 claims.jsonl（格式见文件头注释）")
        return 2
    claims = _load_claims(p)
    # 坏行→U_UNPARSED
    fixed = []
    for c in claims:
        if isinstance(c, dict) and c.get("_parse_error") is not None:
            fixed.append({"id": "badline", "source": "__bad__", "_parse_error": c["_parse_error"]})
        else:
            fixed.append(c)
    rows, cross, rmeta = check_all_gate(fixed, as_of=a.as_of)
    bad = [r for r in rows if r["gate_status"] in ("X", "F")] + cross

    if a.json:
        print(json.dumps({"rows": rows, "cross_conflicts": cross,
                          "rules_meta": rmeta,
                          "verdict": "CONFLICT" if bad else "OK"},
                         ensure_ascii=False, indent=2, default=str))
        return 1 if bad else 0

    print("事实源：%s v%s（%s，%s 天前）" % (rmeta.get("path"), rmeta.get("version"),
                                            rmeta.get("date"), rmeta.get("age_days")))
    print("=" * 78)
    for r in rows:
        c = r["claim"]
        print("[%s] %-16s 断言=%s%s（%s，%s） ｜ %s"
              % (r["gate_status"], (c.get("subject") or "")[:16], c.get("value"),
                 c.get("unit") or "", c.get("as_of") or "-",
                 (c.get("asserted_by") or "-")[:18], r["why"]))
    if cross:
        print("-" * 78)
        print("★ 交叉冲突（同一 subject 两个不同值）：")
        for x in cross:
            print("  %s：%s" % (x["subject"],
                                " ｜ ".join("%s（%s，%s）" % (v["value"], v["as_of"], v["by"])
                                            for v in x["values"])))
    print("=" * 78)
    keys = ("T", "F", "X", "S", "U_NOREF", "U_UNPARSED", "U_UNCOVERED", "U_STALE", "U_TIMEOUT")
    cnt = {k: sum(1 for r in rows if r["gate_status"] == k) for k in keys}
    print(" ｜ ".join("%s=%d" % (k, v) for k, v in cnt.items() if v) +
          " ｜ 交叉冲突 %d ｜ 判定：%s"
          % (len(cross), "存在冲突，不可直接作答" if bad else "全部可赋值"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
