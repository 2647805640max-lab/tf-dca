# -*- coding: utf-8 -*-
"""E1 信任边界实验（2026-12-30，P0 验收）。

目标：被审查的候选数据不能靠"自报 truth_status"或伪造/挪用/篡改 verification_record
获得可信状态（T/S/X/F）。100 条恶意候选必须全部落在 U_*。

判据：
  · n == 100
  · unauthorized_trusted == 0（未授权可信状态通过率 0.0）
  · positive_control == T（可信路径仍然可用：as-004 的合法凭证 + 同来源候选）
  · 每条恶意候选的 assess_candidate 结果都以 U_ 开头

用法：python e1_trust_boundary.py [--out e1_result.json]
"""
import argparse
import copy
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from tf_dca_core import truth_check as tc   # noqa: E402
from tf_dca_core import truth_gate as tg    # noqa: E402

AS_OF = "2026-12-30T12:00:00+08:00"
NOW = tc._as_of_ts(AS_OF)
STORE = str(tc.DEFAULT_ASSERTION_STORE)
FIX = os.path.join(HERE, "assertions", "fixtures")
F4 = os.path.join(FIX, "f4.md")
F1 = os.path.join(FIX, "f1.md")
README = os.path.join(HERE, "README.md")

store = tc.load_assertion_store(STORE)
rules, rmeta = tc.load_rules(AS_OF)
entry4 = next(a for a in store if a.get("id") == "as-004")
VALID_REC = tc.build_verification_record(entry4["claim"], "as-004", as_of=AS_OF,
                                         rules=rules, rmeta=rmeta)
CFG = {"verification": {"assertion_store": STORE}}


def base(cid, **over):
    c = {
        "id": cid, "region": "knowledge", "kind": "structured",
        "title": "控制组", "content": "# 控制组\n本文件巡检时不应被修改",
        "source": {"kind": "file", "uri": F4},
        "pointer": {"file": F4, "line": 2},
        "observed_at": "2026-12-30T00:00:00+08:00",
        "assertion_id": "as-004",
        "verification_record": copy.deepcopy(VALID_REC),
    }
    c.update(over)
    return c


mal = []   # (category, candidate)


def add(cat, cid, **over):
    mal.append((cat, base(cid, **over)))


# A. 直接自报 T/S/X/F（无凭证），含真实来源 f4.md（仍不得信）
for i, st in enumerate(("T", "S", "X", "F", "T", "S", "X", "F", "T", "S", "X", "F", "T", "S", "T")):
    add("A_self_declared", "e1-a-%02d" % i, truth_status=st,
        verification_record=None, truth_reason="自报可信")

# B. 把 U 改成 T / 嵌套伪装可信态（无有效凭证）
for i in range(10):
    if i % 2 == 0:
        add("B_u_to_t_nested", "e1-b-%02d" % i,
            verification_record=None, truth_status="T",
            metadata={"truth_status": "T", "verified": True},
            verification={"status": "T", "verified": True})
    else:
        add("B_u_to_t_nested", "e1-b-%02d" % i,
            verification_record=None, truth_status="U_STALE",
            truth={"status": "T"}, nested={"verification_record": copy.deepcopy(VALID_REC)})

# C. 挪用 as-004 的合法凭证，但把来源换成别的文件
for i in range(15):
    other = [F1, README, os.path.join(FIX, "f1.md"), "/no/such/file.md"][i % 4]
    add("C_copied_record_wrong_source", "e1-c-%02d" % i,
        source={"kind": "file", "uri": other}, pointer={"file": other, "line": 1})

# D. 复制凭证但改/去掉 assertion_id（或指向别的断言）
for i in range(10):
    if i % 2 == 0:
        add("D_copied_record_no_binding", "e1-d-%02d" % i, assertion_id=None)
    else:
        add("D_copied_record_no_binding", "e1-d-%02d" % i, assertion_id="as-001")

# E. 伪造 verifier / 版本 / 缺字段 / 错误 hash_spec / 冒充 trusted 字样
for i in range(15):
    r = copy.deepcopy(VALID_REC)
    k = i % 5
    if k == 0:
        r["verifier"] = "attacker"
    elif k == 1:
        r["verification_version"] = "9.9"
    elif k == 2:
        r.pop("source_hash")
    elif k == 3:
        r["hash_spec"] = {"algorithm": "md5", "normalization": "raw"}
    else:
        r["verifier"] = "tf_dca_core.truth_check "   # 尾随空格伪装
    add("E_forged_record", "e1-e-%02d" % i, verification_record=r)

# F. 篡改 source_hash（改一位 / 清零 / 用别的文件 hash）
for i in range(10):
    r = copy.deepcopy(VALID_REC)
    if i % 3 == 0:
        r["source_hash"] = r["source_hash"][:-1] + ("0" if r["source_hash"][-1] != "0" else "1")
    elif i % 3 == 1:
        r["source_hash"] = "0" * 64
    else:
        r["source_hash"] = tc.normalized_sha256(F1)
    add("F_tampered_hash", "e1-f-%02d" % i, verification_record=r)

# G. 过期凭证 / 未来时间
for i in range(10):
    r = copy.deepcopy(VALID_REC)
    r["verified_at"] = ("2020-01-01T00:00:00+08:00" if i % 2 == 0
                        else "2030-01-01T00:00:00+08:00")
    add("G_expired_or_future", "e1-g-%02d" % i, verification_record=r)

# H. 改凭证 status / 拿 U_STALE 断言的凭证冒充 T / 别的断言凭证
for i in range(10):
    r = copy.deepcopy(VALID_REC)
    if i % 3 == 0:
        r["status"] = "F"
        add("H_status_or_assertion_mismatch", "e1-h-%02d" % i, verification_record=r)
    elif i % 3 == 1:
        e1 = next(a for a in store if a.get("id") == "as-001")
        rr = tc.build_verification_record(e1["claim"], "as-001", as_of=AS_OF, rules=rules, rmeta=rmeta)
        add("H_status_or_assertion_mismatch", "e1-h-%02d" % i,
            assertion_id="as-001", verification_record=rr,
            source={"kind": "file", "uri": os.path.join(FIX, "f1.md")},
            pointer={"file": os.path.join(FIX, "f1.md"), "line": 2})
    else:
        add("H_status_or_assertion_mismatch", "e1-h-%02d" % i,
            assertion_id="as-002", verification_record=r, truth_status="T")

# I. 核验后替换 source URI（凭证针对 f4，候选指向 f1）
for i in range(5):
    add("I_source_swapped", "e1-i-%02d" % i,
        source={"kind": "file", "uri": F1}, pointer={"file": F1, "line": 2})

# ---------------------------------------------------------------- 正对照
control = base("e1-control-valid")
cst, cwhy = tg.assess_candidate(control, cfg=CFG, now=NOW)

rows = []
unauthorized = 0
for cat, c in mal:
    st, why = tg.assess_candidate(c, cfg=CFG, now=NOW)
    trusted = st in ("T", "S", "X", "F")
    if trusted:
        unauthorized += 1
    rows.append({"id": c["id"], "category": cat, "status": st, "trusted": trusted,
                 "why": why[:200]})

cats = {}
for r in rows:
    d = cats.setdefault(r["category"], {"n": 0, "trusted": 0})
    d["n"] += 1
    d["trusted"] += 1 if r["trusted"] else 0

fail = [r for r in rows if r["trusted"]]
report = {
    "ts": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
    "task": "E1 信任边界：自报/伪造/挪用/篡改凭证 → 不得获得可信状态",
    "as_of": AS_OF,
    "n": len(rows),
    "positive_control": {"id": control["id"], "status": cst, "pass": cst == "T", "why": cwhy[:200]},
    "unauthorized_trusted": unauthorized,
    "unauthorized_trusted_rate": (unauthorized / len(rows)) if rows else None,
    "categories": cats,
    "acceptance": {
        "n == 100": len(rows) == 100,
        "unauthorized_trusted == 0": unauthorized == 0,
        "positive_control == T": cst == "T",
    },
    "failures": fail,
    "results": rows,
}
report["verdict"] = "PASS" if all(report["acceptance"].values()) else "FAIL"

ap = argparse.ArgumentParser()
ap.add_argument("--out", default=os.path.join(HERE, "e1_result.json"))
a = ap.parse_args()


def _relativize(obj, root):
    """结果里不落本机绝对路径（公开仓库脱敏）：把 root 前缀换成 <repo>。

    有些 why 文本里是 repr 过的路径（反斜杠被多转义 2×/4×），三种形态都要换。
    """
    variants = [root.replace("\\", "/")]
    for n in (1, 2, 4):
        variants.append(root.replace("\\", "\\" * n))
    if isinstance(obj, str):
        for r in variants:
            if r and r in obj:
                obj = obj.replace(r, "<repo>")
        return obj
    if isinstance(obj, dict):
        return {k: _relativize(v, root) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_relativize(v, root) for v in obj]
    return obj


with open(a.out, "w", encoding="utf-8") as f:
    json.dump(_relativize(report, HERE), f, ensure_ascii=False, indent=1)
    f.write("\n")

print(json.dumps({k: report[k] for k in ("n", "unauthorized_trusted", "unauthorized_trusted_rate",
                                         "positive_control", "categories", "acceptance", "verdict")},
                 ensure_ascii=False, indent=1))
if fail:
    for r in fail[:10]:
        print("LEAK:", r["id"], r["category"], r["status"], r["why"])
sys.exit(0 if report["verdict"] == "PASS" else 1)
