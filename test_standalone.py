# -*- coding: utf-8 -*-
"""tf-dca 独立冒烟测试 —— 不启宿主服务 / pi / 不联网 / 不写工作区。

跑法（任意目录）：python test_standalone.py
  · 1–6 节：核心 + 适配层，不设任何环境变量也能跑（有宿主时多用默认路径）
  · 7 节：**无宿主**也能跑 —— 子进程把 WB_PCAPI_ROOT 指到不存在的目录，核心照样 import + 判定
  · 8 节：边界 —— tf_dca_core/*.py 的 import 只允许标准库 + 同包模块

覆盖（2026-12-30 抽 core 后）：
  1) 独立导入：tf_dca_core 包内导入 / 仓根兼容层 / regions 适配层
  2) 九态门：EXISTS / TYPE / SLOT / 复合 / 解析失败 / 无指称（临时 KB fixture）
  3) 值层判别力：gate/samples.jsonl 75 条 → T/X/F 计数 + 负样本 recall
  4) 候选层：annotate_candidates 打标
  5) 超时隔离 / 熔断
  6) 契约（Truth State + Context Item）
  7) 无宿主独立运行（核心边界）
  8) 静态边界检查（core 不 import 宿主模块）
  9) 审计补丁：占位符解析 / 公开仓 gate 重跑 PASS+exit0 / 报告 hash 自洽 /
     eval_gate 与 patrol 逐字节回放 / patrol 默认 dry-run / 隐私残留为 0

退出码 0 = 全部通过。
"""
import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
os.environ.setdefault("WB_RULES_PATH", os.path.join(HERE, "gate", "rules_snapshot.json"))

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print("%s %-56s %s" % ("PASS" if ok else "FAIL", name, str(detail)[:120]))


# ---------------------------------------------------------------- 1) 独立导入
from tf_dca_core import truth_gate as tg      # noqa: E402
import regions                                # noqa: E402

check("1 import: truth_gate 独立导入", str(tg.ROOT) != "", tg.ROOT)
check("1 import: regions 独立导入", len(regions.REGION_TITLES) >= 4, list(regions.REGION_TITLES))
check("1 import: 九态齐全", len(tg.STATES) == 9 and "U_TIMEOUT" in tg.STATES, len(tg.STATES))
check("1 import: 实现来自 tf_dca_core/", "tf_dca_core" in os.path.abspath(tg.__file__), tg.__file__)

# ---------------------------------------------------------------- 2) 九态门
from tf_dca_core import picture_logic as pl   # noqa: E402

fx = tempfile.mkdtemp(prefix="tfdca_fx_")


def _w(rel, text):
    p = os.path.join(fx, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


def _fm(t, title, subject="哲学"):
    return ("---\ntype: %s\ntitle: %s\nsubject: %s\nupdated: 2026-12-01\n---\n\n# %s\n\n"
            % (t, title, subject, title))


try:
    _w("哲学/concepts/甲 (乙 (丙)).md", _fm("concept", "甲 (乙 (丙))") + "## 定义\n\n嵌套括号。\n")
    _w("哲学/concepts/乙概念.md", _fm("concept", "乙概念") + "## 定义\n\n乙。\n")
    _w("哲学/sources/甲 (乙 (丙)).md", _fm("source", "甲 (乙 (丙))") + "## 摘要\n\n同名另一张卡。\n")
    _w("_stubs/空壳 (x (y)).md",
       "---\ntype: redirect\ntitle: 空壳 (x (y))\nsubject: 哲学\n---\n")
    pl.build_index(root=fx, refresh=True)
    tg.clear_cache()

    cases = [
        ("EXISTS(甲 (乙 (丙)))", "T", "嵌套括号 EXISTS → T"),
        ("EXISTS(丁 （戊）)", "U_NOREF", "无指称 → U_NOREF"),
        ("SLOT(空壳 (x (y)))=定义", "U_UNCOVERED", "空壳卡 SLOT → U_UNCOVERED"),
        ("TYPE(乙概念)=source", "F", "类型不符 → F"),
        ("TYPE(甲 (乙 (丙)))=concept", "X", "同名多卡 → X"),
        ("EXISTS(甲 (乙 (丙))", "U_UNPARSED", "缺右括号 → U_UNPARSED"),
        ("EXISTS(甲 (乙 (丙))) AND TYPE(乙概念)=concept", "T", "复合 AND → T"),
        ("NOT EXISTS(甲 (乙 (丙)))", "F", "NOT → F"),
    ]
    for expr, want, label in cases:
        r = tg.evaluate_expression(expr, timeout_ms=5000)
        check("2 gate: " + label, r.get("status") == want,
              "got %s want %s (%s ms)" % (r.get("status"), want, r.get("elapsed_ms")))
finally:
    shutil.rmtree(fx, ignore_errors=True)

# ---------------------------------------------------------------- 3) 值层判别力
sp = os.path.join(HERE, "gate", "samples.jsonl")
samples = [json.loads(l) for l in open(sp, encoding="utf-8") if l.strip()]


def _anchor_missing(s):
    """文件锚点断言：path 不存在就跳过（公开仓里路径已脱敏成 <...>）。"""
    cl = s["claim"]
    return cl.get("source") == "file" and not os.path.exists(str(cl.get("path") or ""))


resolved = [s for s in samples if not _anchor_missing(s)]
skipped = len(samples) - len(resolved)
if skipped:
    print("NOTE %-56s %s" % ("3 claims: 跳过文件锚点断言", "%d 条（fixture 不在本仓）" % skipped))

claims = [s["claim"] for s in resolved]
res = tg.check_claims(claims)
c = res["counts"]
by_id = {r["id"]: r["status"] for r in res["rows"]}
pos = [s for s in resolved if s["gt"] == "pos"]
pos_hit = sum(1 for s in pos if by_id.get(s["claim"]["id"]) in s["expect"])
miss = [s["id"] for s in resolved if by_id.get(s["claim"]["id"]) not in s["expect"]]

check("3 claims: 每条都有判定", sum(c.values()) == len(resolved) and c["U_UNPARSED"] == 0,
      "n=%d counts=%s" % (len(resolved), {k: v for k, v in c.items() if v}))
check("3 claims: 正样本 T 率 == 1.0", pos_hit == len(pos), "%d/%d" % (pos_hit, len(pos)))
check("3 claims: 全部命中 expect（mismatch=0）", not miss, miss[:5])
check("3 claims: 门有判别力（T 与 X 两档都出现）", c["T"] > 0 and c["X"] > 0,
      {k: c[k] for k in ("T", "X", "F")})
check("3 claims: 冲突被报出", len(res.get("cross_conflicts") or []) >= 1,
      len(res.get("cross_conflicts") or []))

# ---------------------------------------------------------------- 4) 候选层
cands = [
    {"id": "c1", "kind": "narrative", "pointer": {"file": os.path.abspath(__file__)},
     "source": {"kind": "file", "uri": os.path.abspath(__file__)}},
    {"id": "c2", "kind": "narrative"},
    {"id": "c3", "truth_status": "T", "kind": "rule"},
]
out = tg.annotate_candidates(cands)
st = {d["id"]: d["truth_status"] for d in out}
check("4 cand: 有指针的叙事候选 → U_UNCOVERED", st.get("c1") == "U_UNCOVERED", st)
check("4 cand: 无指针 → U_NOREF", st.get("c2") == "U_NOREF", st)
check("4 cand: 自带 truth_status 不受信（无凭证 → U）",
      st.get("c3", "").startswith("U_") and out[2]["truth_factor"] < 1.0, st)
check("4 cand: 每条都有 action/因子",
      all(d.get("gate_action") and d.get("truth_factor") is not None for d in out), len(out))

# ---------------------------------------------------------------- 5) 超时隔离 / 熔断
import time as _t   # noqa: E402

tg.reset_breaker()
base = tg.concurrency_stats()
_orig_eval = pl.evaluate


def _slow(expr):
    _t.sleep(1.0)
    return {"ok": True, "gate_status": "T", "atoms": []}


pl.evaluate = _slow
try:
    r1 = tg.evaluate_expression("EXISTS(slow_1)", timeout_ms=100, use_cache=False)
    s1 = tg.concurrency_stats()
    check("5 timeout: 超时返回 U_TIMEOUT", r1.get("status") == "U_TIMEOUT",
          "%s / %s ms" % (r1.get("status"), r1.get("elapsed_ms")))
    check("5 timeout: 超时后换池（卡住的 worker 不占槽）",
          s1["pool_resets"] == base["pool_resets"] + 1, s1["pool_resets"])
    check("5 timeout: 计数 timeouts+1", s1["timeouts"] == base["timeouts"] + 1, s1["timeouts"])

    # 池已换新 → 不值得再等的旧 worker 不会挡住下一次判定
    tg.evaluate_expression("EXISTS(slow_2)", timeout_ms=100, use_cache=False)
    tg.evaluate_expression("EXISTS(slow_3)", timeout_ms=100, use_cache=False)
    s2 = tg.concurrency_stats()
    check("5 breaker: 60s 内 3 次超时 → 熔断打开", s2["breaker_open"] is True,
          "timeouts=%d opened=%d" % (s2["timeouts"], s2["breaker_opened"]))
    t0 = _t.perf_counter()
    r4 = tg.evaluate_expression("EXISTS(slow_4)", timeout_ms=100, use_cache=False)
    el = (_t.perf_counter() - t0) * 1000
    check("5 breaker: 熔断期立即返回（不白等 3s）",
          r4.get("breaker") is True and r4.get("status") == "U_TIMEOUT" and el < 50,
          "%.1f ms / %s" % (el, str(r4.get("why"))[:40]))
finally:
    pl.evaluate = _orig_eval
    tg.reset_breaker()

r5 = tg.evaluate_expression("EXISTS(甲 (乙 (丙)))", timeout_ms=5000, use_cache=False)
check("5 breaker: 复位后恢复正常判定", r5.get("status") == "T", r5.get("status"))
check("5 warm_up: 函数存在（宿主启动后可调）", callable(getattr(tg, "warm_up", None)), "")

# ---------------------------------------------------------------- 6) 契约（Truth State + Context Item）
from tf_dca_core import contract as ct   # noqa: E402

check("6 contract: 9 内态与 truth_gate 同源", tg.STATES is ct.TRUTH_STATES, len(ct.TRUTH_STATES))
check("6 contract: 9→4 对外态映射全覆盖",
      set(ct.OUTWARD_STATE) == set(ct.TRUTH_STATES)
      and set(ct.OUTWARD_STATE.values()) == set(ct.OUTWARD_STATES),
      sorted(set(ct.OUTWARD_STATE.values())))
check("6 contract: 门控动作/因子覆盖 9 态",
      set(ct.GATE_ACTIONS) == set(ct.TRUTH_STATES)
      and set(ct.DEFAULT_TRUTH_FACTORS) == set(ct.TRUTH_STATES), "")
check("6 contract: 未知态按 U 兜底", ct.outward("WAT") == "U" and ct.outward("U_STALE") == "U", "")

legacy = {"id": "x1", "region": "knowledge", "type": "book", "title": "旧条目", "pointer": {},
          "source": {}, "observed_at": "2026-12-01T00:00:00", "version": 1}
n = ct.normalize_item(legacy)
check("6 item: 旧条目（无 kind）补 kind+默认值",
      n["kind"] == "narrative" and n["truth_status"] == "U_UNCOVERED" and not ct.validate_item(n),
      "%s / %s" % (n["kind"], n["truth_status"]))
raw_bad = dict(n, region="nope", truth_status="??", kind="bogus")
errs = ct.validate_item(raw_bad)
check("6 item: 校验抓非法 region/truth_status/kind", len(errs) == 3, errs)
check("6 item: normalize 修非法 truth_status", ct.normalize_item({"truth_status": "??"})["truth_status"] == "U_UNCOVERED", "")
check("6 item: 非 dict 输入不炸", ct.normalize_item(None) is None and ct.normalize_item(3) is None, "")

try:
    res = regions.build_resident()
    items = [it for b in res["regions"] for it in (b.get("items") or [])]
    v = ct.validate_items(items)
    check("6 resident: 常驻条目全部合规", v["n"] > 0 and v["bad"] == 0,
          "%d 条 / bad %d %s" % (v["n"], v["bad"], v["examples"][:1]))
    check("6 resident: 每条都带 kind 与 content",
          all(it.get("kind") and "content" in it for it in items), len(items))
    cands = regions.recall_candidates("黄金 持仓 规则")
    v2 = ct.validate_items(cands)
    check("6 recall: 召回候选全部合规", v2["bad"] == 0,
          "%d 条 / bad %d %s" % (v2["n"], v2["bad"], v2["examples"][:1]))
except Exception as e:      # 宿主状态不可读时只跳过，不算失败
    print("NOTE 6 contract: 跳过 resident/recall 实测（%r）" % (e,))

# ---------------------------------------------------------------- 7) 无宿主：核心自己就能跑
# 把 WB_PCAPI_ROOT 指到一个不存在的目录 —— 抽 core 之前这里必 ModuleNotFoundError。
ghost = os.path.join(tempfile.gettempdir(), "tfdca_no_such_host")
fx2 = tempfile.mkdtemp(prefix="tfdca_core_")
try:
    _w2 = lambda rel, txt: (os.makedirs(os.path.dirname(os.path.join(fx2, rel)), exist_ok=True),
                            open(os.path.join(fx2, rel), "w", encoding="utf-8").write(txt))
    _w2("哲学/concepts/乙概念.md",
        "---\ntype: concept\ntitle: 乙概念\nsubject: 哲学\n---\n\n# 乙概念\n\n## 定义\n\n乙。\n")
    cenv = dict(os.environ, WB_PCAPI_ROOT=ghost, KB_ROOT=fx2,
                WB_RULES_PATH=os.path.join(HERE, "gate", "rules_snapshot.json"))
    cenv.pop("PYTHONPATH", None)
    code = ("import json,sys;"
            "import tf_dca_core.truth_gate as tg; import tf_dca_core.context_config as cc;"
            "r = tg.evaluate_expression('EXISTS(乙概念)', timeout_ms=8000, use_cache=False);"
            "print(json.dumps({'states': len(tg.STATES), 'status': r.get('status'),"
            " 'cfg_err': cc.load().get('_load_error', ''),"
            " 'file': __import__('os').path.basename(tg.__file__)}))")
    cp = subprocess.run([sys.executable, "-c", code], cwd=HERE, capture_output=True,
                        text=True, env=cenv, timeout=60)
    out = {}
    try:
        out = json.loads((cp.stdout or "").strip().splitlines()[-1])
    except Exception:
        pass
    check("7 nobost: 无宿主可 import（WB_PCAPI_ROOT 指向不存在目录）",
          cp.returncode == 0 and out.get("states") == 9,
          "rc=%s %s" % (cp.returncode, (cp.stderr or "")[-100:]))
    check("7 nobost: 无宿主可判定（fixture EXISTS → T）", out.get("status") == "T", out.get("status"))
    check("7 nobost: 配置缺 yaml 也只回退 DEFAULTS 不抛", bool(out.get("cfg_err")),
          str(out.get("cfg_err"))[:60])
finally:
    shutil.rmtree(fx2, ignore_errors=True)

# ---------------------------------------------------------------- 8) 边界：core 只准 import 标准库 + 同包
CORE_DIR = os.path.join(HERE, "tf_dca_core")
ALLOWED_LOCAL = {"contract", "context_config", "picture_logic", "truth_check", "truth_gate",
                 "proposition", "logic", "assessment", "context_compiler", "tf_dca_core"}
# 第三方的只有 yaml，且是可选依赖：缺了也只会回退内置 DEFAULTS（7 节已证明无 yaml/无宿主可跑）
ALLOWED_OPTIONAL = {"yaml"}
stdlib = set(getattr(sys, "stdlib_module_names", ())) or {
    "os", "sys", "re", "json", "time", "hashlib", "threading", "pathlib", "copy",
    "datetime", "argparse", "io", "importlib", "collections", "concurrent", "tempfile",
    "shutil", "platform", "socket", "typing", "math", "random", "itertools", "functools"}
bad_imports, n_checked = [], 0
core_files = [fn for fn in sorted(os.listdir(CORE_DIR))
              if fn.endswith(".py") and fn != "__init__.py"]   # __init__ 只有文档串
for fn in core_files:
    n_checked += 1
    tree = ast.parse(open(os.path.join(CORE_DIR, fn), encoding="utf-8").read(), filename=fn)
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name.split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module.split(".")[0]]
        for nm in names:
            if nm not in stdlib and nm not in ALLOWED_LOCAL and nm not in ALLOWED_OPTIONAL:
                bad_imports.append("%s→%s" % (fn, nm))
check("8 boundary: core 模块数（含原有 5 个 + 命题/逻辑/评估/编译）",
      n_checked >= 5 and {"contract.py", "context_config.py", "picture_logic.py",
                          "truth_check.py", "truth_gate.py"}.issubset(set(core_files)),
      n_checked)
check("8 boundary: core 不 import 宿主模块", not bad_imports, bad_imports[:4])
check("8 boundary: core 不往 sys.path 塞宿主目录",
      not any("sys.path.insert" in open(os.path.join(CORE_DIR, fn), encoding="utf-8").read()
              for fn in core_files), "")

# ---------------------------------------------------------------- 9) 审计补丁：公开仓可复现
import glob
import hashlib as _hl


def _lf_sha(p):
    with open(p, "rb") as f:
        return _hl.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()


def _run9(args):
    return subprocess.run([sys.executable] + args, cwd=HERE, capture_output=True,
                          text=True, timeout=180)


tmp9 = tempfile.mkdtemp(prefix="tfdca_audit_")
try:
    from tf_dca_core import truth_check as _tc9
    rules9, rm9 = _tc9.load_rules()
    st9, _, why9 = _tc9.resolve_gate(
        {"source": "file", "path": "<TF_DCA>/README.md", "contains": "tf-dca"}, rules9, rm9)
    check("9 placeholder: <TF_DCA> 解析到仓库根", st9 in ("T", "S"), "%s %s" % (st9, why9))

    # 9.1 eval_gate 公开仓重跑：PASS + exit 0 + 64 评测 / 11 显式跳过
    g1 = os.path.join(tmp9, "gate1.json")
    g2 = os.path.join(tmp9, "gate2.json")
    rg = _run9(["gate/eval_gate.py", "--as-of", "2026-12-30T00:00:00+08:00",
                "--report-out", g1, "--no-log"])
    rep = {}
    try:
        rep = json.load(open(g1, encoding="utf-8"))
    except Exception:
        pass
    check("9 gate: 重跑 PASS / exit 0 / 75 评测 / 0 跳过 / mismatch 0",
          rg.returncode == 0 and rep.get("acceptance", {}).get("verdict") == "PASS"
          and rep.get("samples", {}).get("n_evaluated") == 75
          and rep.get("samples", {}).get("n_skipped_file_anchors") == 0
          and not rep.get("expect_mismatches"),
          "rc=%s %s" % (rg.returncode, rep.get("acceptance")))
    _run9(["gate/eval_gate.py", "--as-of", "2026-12-30T00:00:00+08:00",
           "--report-out", g2, "--no-log"])
    same_gate = os.path.exists(g1) and os.path.exists(g2) and \
        open(g1, "rb").read() == open(g2, "rb").read()
    check("9 replay: eval_gate 同 --as-of 两次输出逐字节相同", same_gate, "")
    gc = rep.get("gate_code", {})
    check("9 gate: 报告 hash == 当前文件 hash（LF 归一化）",
          gc.get("truth_check_sha256") == _lf_sha(os.path.join(CORE_DIR, "truth_check.py"))
          and gc.get("truth_gate_sha256") == _lf_sha(os.path.join(CORE_DIR, "truth_gate.py"))
          and rep.get("rules_snapshot", {}).get("sha256")
          == _lf_sha(os.path.join(HERE, "gate", "rules_snapshot.json")), "")

    # 9.2 patrol：默认 dry-run 不写文件；3 次回放逐字节相同
    watch = [os.path.join(HERE, "assertions", x)
             for x in ("assertions.jsonl", "audit.jsonl", "patrol_report.json")]
    before = {p: _lf_sha(p) for p in watch}
    rp = _run9(["assertion_patrol.py", "--as-of", "2026-12-30"])
    after = {p: _lf_sha(p) for p in watch}
    check("9 patrol: 默认 dry-run 不改断言库/audit/report",
          rp.returncode == 0 and before == after and "DRY-RUN" in (rp.stdout or ""),
          "rc=%s changed=%s" % (rp.returncode, [os.path.basename(p) for p in watch if before[p] != after[p]]))
    pj = []
    for i in range(3):
        o = os.path.join(tmp9, "patrol%d.json" % i)
        _run9(["assertion_patrol.py", "--as-of", "2026-12-30", "--report-out", o])
        pj.append(o)
    blobs = [open(o, "rb").read() for o in pj if os.path.exists(o)]
    rep_p = {}
    try:
        rep_p = json.loads(blobs[0].decode("utf-8"))
    except Exception:
        pass
    check("9 replay: patrol 3 次回放逐字节相同（干净库 5 T，0 漂移）",
          len(blobs) == 3 and blobs[0] == blobs[1] == blobs[2]
          and rep_p.get("status_counts") == {"T": 5}
          and rep_p.get("drift_flagged") == "0/0",
          rep_p.get("status_counts"))
finally:
    shutil.rmtree(tmp9, ignore_errors=True)

# ---------------------------------------------------------------- 10) 信任边界 / 时间 / 操作语义 / hash 规范
import copy
import time as _t10
from pathlib import Path as _P10
from tf_dca_core import truth_check as _tc10

AS10 = "2026-12-30T12:00:00+08:00"
tmp10 = tempfile.mkdtemp(prefix="tfdca_t10_")
_orig_rules = _tc10.RULES
try:
    rules10, rm10 = _tc10.load_rules(AS10)
    st_l, cur_l, why_l = _tc10.resolve_gate(
        {"source": "rules", "key": "sessionTimeoutMin"}, rules10, rm10, as_of=AS10)
    check("10 lookup: 不带 value 只查当前值（不判 X）",
          st_l in ("T", "S") and cur_l == 30 and "lookup" in why_l,
          "%s/%s %s" % (st_l, cur_l, str(why_l)[:50]))
    st_v, _, _ = _tc10.resolve_gate(
        {"operation": "verify", "source": "rules", "key": "sessionTimeoutMin"},
        rules10, rm10, as_of=AS10)
    check("10 verify: 显式 verify 缺 value → U_UNPARSED", st_v == "U_UNPARSED", st_v)
    # tolerance：原先这一层写死 1e-9，插件 schema 宣告的 tolerance 被静默忽略 → 容差内也判 X
    st_t1, _, why_t1 = _tc10.resolve_gate(
        {"source": "rules", "key": "sessionTimeoutMin", "value": 30.0005, "tolerance": 0.01},
        rules10, rm10, as_of=AS10)
    st_t2, _, _ = _tc10.resolve_gate(
        {"source": "rules", "key": "sessionTimeoutMin", "value": 30.0005},
        rules10, rm10, as_of=AS10)
    st_t3, _, why_t3 = _tc10.resolve_gate(
        {"source": "rules", "key": "sessionTimeoutMin", "value": 30, "tolerance": -1},
        rules10, rm10, as_of=AS10)
    check("10 tolerance: 容差 0.01 内 30.0005 → 判一致", st_t1 in ("T", "S"), st_t1)
    check("10 tolerance: 不给容差仍严格（30.0005 → X）", st_t2 == "X", st_t2)
    check("10 tolerance: 负容差 → U_UNPARSED（不静默吞）", st_t3 == "U_UNPARSED", str(why_t3)[:40])
    st_o, cur_o, why_o = _tc10.resolve_gate(
        {"operation": "lookup", "source": "rules", "key": "sessionTimeoutMin", "value": 999},
        rules10, rm10, as_of=AS10)
    check("10 operation=lookup: 给了 value 也不比对（不判 X）",
          st_o in ("T", "S") and cur_o == 30 and "lookup" in why_o, "%s/%s" % (st_o, cur_o))

    # as_of 统一时间基准：用临时 rules 副本 + 固定 mtime，避免依赖 checkout 时间
    rp = os.path.join(tmp10, "rules.json")
    shutil.copyfile(os.path.join(HERE, "gate", "rules_snapshot.json"), rp)
    mt0 = _tc10._parse_iso(AS10)
    os.utime(rp, (mt0, mt0))
    _tc10.RULES = _P10(rp)
    rr, mm = _tc10.load_rules("2026-12-31T12:00:00+08:00")
    st_day, _, _ = _tc10.resolve_gate(
        {"source": "rules", "key": "sessionTimeoutMin", "value": 30}, rr, mm,
        as_of="2026-12-31T12:00:00+08:00")
    rr, mm = _tc10.load_rules("2027-06-01T12:00:00+08:00")
    st_old, _, _ = _tc10.resolve_gate(
        {"source": "rules", "key": "sessionTimeoutMin", "value": 30}, rr, mm,
        as_of="2027-06-01T12:00:00+08:00")
    check("10 as_of: 规则年龄随冻结时间变化（1 天→T，153 天→S）",
          st_day == "T" and st_old == "S", "%s / %s" % (st_day, st_old))
    _tc10.RULES = _orig_rules

    p1 = os.path.join(tmp10, "lf.txt")
    p2 = os.path.join(tmp10, "crlf.txt")
    open(p1, "wb").write(b"alpha\nbeta\n")
    open(p2, "wb").write(b"alpha\r\nbeta\r\n")
    raw_diff = _hl.sha256(open(p1, "rb").read()).hexdigest() != \
        _hl.sha256(open(p2, "rb").read()).hexdigest()
    check("10 hash: normalized_sha256 抹平 CRLF/LF 差异",
          _tc10.normalized_sha256(p1) == _tc10.normalized_sha256(p2) and raw_diff, "")

    store10 = _tc10.load_assertion_store()
    e4 = next(a for a in store10 if a.get("id") == "as-004")
    rec10 = _tc10.build_verification_record(e4["claim"], "as-004", as_of=AS10)
    ok10, why10, vst10 = _tc10.verify_verification_record(copy.deepcopy(rec10), as_of=AS10)
    bad10 = copy.deepcopy(rec10)
    bad10["source_hash"] = "0" * 64
    ok10b, _, _ = _tc10.verify_verification_record(bad10, as_of=AS10)
    check("10 record: 可信路径签发可通过；篡改 source_hash 失效",
          ok10 and vst10 == "T" and not ok10b, "%s/%s/%s" % (ok10, vst10, ok10b))

    e1out = os.path.join(tmp10, "e1.json")
    r10 = subprocess.run([sys.executable, "e1_trust_boundary.py", "--out", e1out],
                         cwd=HERE, capture_output=True, text=True, timeout=180)
    rep10 = {}
    try:
        rep10 = json.load(open(e1out, encoding="utf-8"))
    except Exception:
        pass
    check("10 E1 trust boundary: 100 恶意候选 0 通过 + 正对照 T",
          r10.returncode == 0 and rep10.get("n") == 100
          and rep10.get("unauthorized_trusted") == 0
          and (rep10.get("positive_control") or {}).get("status") == "T",
          "rc=%s n=%s leaked=%s" % (r10.returncode, rep10.get("n"), rep10.get("unauthorized_trusted")))
finally:
    _tc10.RULES = _orig_rules
    shutil.rmtree(tmp10, ignore_errors=True)

# ---------------------------------------------------------------- 汇总
print("\n%d passed, %d failed" % (len(PASS), len(FAIL)))
if FAIL:
    print("FAILED:")
    for n in FAIL:
        print("  -", n)
sys.exit(1 if FAIL else 0)
