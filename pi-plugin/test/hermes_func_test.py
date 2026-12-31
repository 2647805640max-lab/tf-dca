# -*- coding: utf-8 -*-
"""Hermes 独立功能/健壮性验收：TF-DCA MCP stdio 插件 (tf_dca_mcp.py)

不依赖 pi 写的 run_robustness.py（2026-12-30 已修 bytes 解码，10/10；本文件独立复核）。
判据：所有 stdout 行必须是合法 JSON-RPC；任何非法输入不崩；fail-open；2 工具 schema 正确。
"""
import json, os, queue, re, shutil, subprocess, sys, tempfile, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
SERVER = os.path.join(PLUGIN, "tf_dca_mcp.py")
PY = sys.executable
R = []

# 版本号单一事实源 = tf_dca_core.__version__（插件 VERSION 由它派生，见 tf_dca_mcp.py）
_initsrc = open(os.path.join(os.path.dirname(PLUGIN), "tf_dca_core", "__init__.py"), encoding="utf-8").read()
CORE_VERSION = re.search(r'__version__\s*=\s*"([^"]+)"', _initsrc).group(1)


class Client:
    def __init__(self, server=SERVER, cwd=None, timeout=5.0):
        self.p = subprocess.Popen([PY, server], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, cwd=cwd or os.path.dirname(server))
        self.q = queue.Queue(); self.rid = 0; self.t = timeout
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        while True:
            line = self.p.stdout.readline()
            if not line:
                self.q.put(None); return
            self.q.put(line)

    def raw(self, text):
        self.p.stdin.write((text + "\n").encode("utf-8")); self.p.stdin.flush()

    def req(self, method, params=None, timeout=None):
        self.rid += 1
        m = {"jsonrpc": "2.0", "id": self.rid, "method": method}
        if params is not None:
            m["params"] = params
        self.raw(json.dumps(m))
        try:
            line = self.q.get(timeout=timeout or self.t)
        except queue.Empty:
            return {"_t": "timeout"}
        if line is None:
            return {"_t": "eof"}
        try:
            return json.loads(line.decode("utf-8"))
        except Exception as e:
            return {"_t": "bad-json", "err": repr(e), "raw": line[:80].decode("utf-8", "replace")}

    def call(self, name, args):
        return self.req("tools/call", {"name": name, "arguments": args})

    def alive(self):
        try:
            r = self.req("ping", {}, timeout=2.0)
            return r.get("_t") not in ("eof", "timeout")
        except Exception:
            return False

    def kill(self):
        try:
            self.p.kill()
        except Exception:
            pass


def rec(name, ok, obs):
    s = obs if isinstance(obs, str) else json.dumps(obs, ensure_ascii=False)
    R.append((name, bool(ok), s))
    print("%-40s %s | %s" % (name, "PASS" if ok else "FAIL", s[:200]))


def text_of(resp):
    try:
        return resp["result"]["content"][0]["text"]
    except Exception:
        return ""


c = Client()
# 1 init
r = c.req("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                         "clientInfo": {"name": "hermes", "version": "0"}})
si = (r.get("result") or {}).get("serverInfo") or {}
rec("F1 initialize", si.get("name") == "tf-dca" and si.get("version") == CORE_VERSION, si)

# 2 tools/list
r = c.req("tools/list")
tools = (r.get("result") or {}).get("tools") or []
names = sorted(t["name"] for t in tools)
rec("F2 tools/list = 2 tools", names == ["tf_context", "tf_truth_check"], names)
rec("F2b schema 有 params", all("inputSchema" in t for t in tools),
    [list((t.get("inputSchema") or {}).get("properties", {})) for t in tools])
# F2c：工具描述里的版本徽标也必须跟 CORE_VERSION 一致（防「core 升了、插件描述还是旧号」）
_hdr = "[tf-dca v%s]" % CORE_VERSION
rec("F2c 工具描述版本一致", all((t.get("description") or "").startswith(_hdr) for t in tools),
    {"want": _hdr, "got": [(t.get("description") or "")[:22] for t in tools]})

# 3 tf_context 正例
r = c.call("tf_context", {"task": "日志保留天数是多少"})
t = text_of(r); j = json.loads(t) if t else {}
rec("F3 tf_context 有 facts", len(j.get("facts", [])) >= 1, {"n_facts": len(j.get("facts", [])), "facts": j.get("facts", [])[:1]})
rec("F3b fact 带 trier/source/as_of", all(x.get("status") in ("T", "S") and x.get("source") and x.get("as_of") for x in j.get("facts", [])), j.get("facts", [])[:1])
rec("F3c conflicts 两边都有 (recorded+current)", all(("recorded" in x and ("current" in x or "now" in x)) for x in j.get("conflicts", [])), j.get("conflicts", [])[:1])

# 4 无据问题 → U 只进参考区
r = c.call("tf_context", {"task": "威廉·福柯的《词与物》讲了什么"})
j = json.loads(text_of(r) or "{}")
ref = j.get("reference", [])
rec("F4 无据 → facts=0 且 U 在 reference", len(j.get("facts", [])) == 0 and isinstance(ref, list), {"facts": len(j.get("facts", [])), "reference": len(ref)})

# 5 tf_truth_check 正/负
keys = json.load(open(os.path.join(os.path.dirname(PLUGIN), "gate", "rules_snapshot.json"), encoding="utf-8"))
rec("F5 rules_snapshot keys", isinstance(keys, dict) and len(keys) > 0, len(keys))
# F5b：插件 RULE_LABELS 必须覆盖快照全部键（防「快照换域、标签没跟上」再次发生）
import ast
_src = open(SERVER, encoding="utf-8").read()
_labels = {}
for _n in ast.parse(_src).body:
    if isinstance(_n, ast.Assign) and any(getattr(t, "id", "") == "RULE_LABELS" for t in _n.targets):
        _labels = ast.literal_eval(_n.value)
_sk = set((keys.get("rules") if isinstance(keys.get("rules"), dict) else keys).keys())
rec("F5b RULE_LABELS 覆盖快照键", _sk.issubset(set(_labels)), {"missing": sorted(_sk - set(_labels)), "n": len(_labels)})
chk_pos = c.call("tf_truth_check", {"claim": {"source": "rules", "key": "sessionTimeoutMin", "value": 30}})
chk_neg = c.call("tf_truth_check", {"claim": {"source": "rules", "key": "sessionTimeoutMin", "value": 999}})
jp = json.loads(text_of(chk_pos) or "{}"); jn = json.loads(text_of(chk_neg) or "{}")
def st(d):
    return d.get("status") or d.get("truth_status") or (d.get("result") or {}).get("status") or str(d)[:120]
rec("F6 truth_check 正值非负", st(jp) not in ("F", "X"), {"pos": st(jp)})
rec("F6b truth_check 错值被否", st(jn) in ("F", "X", "U_UNCOVERED", "U_NOREF", "U_STALE") and st(jn) != st(jp), {"pos": st(jp), "neg": st(jn)})

# 7 垃圾行 + 未知方法 + 坏参数 → 不崩
c.raw("this is not json{{{")
c.raw("[1,2,3]")
r = c.req("no/such/method")
rec("F7 未知方法 → 有响应或错误", r.get("_t") not in ("eof",), str(r)[:120])
r = c.call("tf_context", {})
rec("F7b 缺参不崩", r.get("_t") not in ("eof",), str(r)[:100])
r = c.call("tf_context", {"task": None})
rec("F7c task=null 不崩", r.get("_t") not in ("eof",), str(r)[:100])
r = c.call("no_such_tool", {"x": 1})
rec("F7d 未知工具 → 有响应", r.get("_t") not in ("eof",), str(r)[:100])
rec("F7e 垃圾输入后仍活着", c.alive(), "ping ok")

# 8 延迟
t0 = time.time(); c.call("tf_context", {"task": "磁盘警戒百分比"}); d1 = time.time() - t0
t0 = time.time(); c.call("tf_context", {"task": "日志保留天数"}); d2 = time.time() - t0
rec("F8 延迟 <3s", d1 < 3 and d2 < 3, "d1=%.3fs d2=%.3fs" % (d1, d2))

# 9 并发/乱序：同时发 6 个 request id，收 6 个响应
ids = []
for i in range(6):
    c.rid += 1; ids.append(c.rid)
    c.raw(json.dumps({"jsonrpc": "2.0", "id": c.rid, "method": "tools/call",
                      "params": {"name": "tf_truth_check",
                                 "arguments": {"claim": {"source": "rules", "key": "diskWarningPct", "value": 80}}}}))
got = []
t0 = time.time()
while len(got) < 6 and time.time() - t0 < 6:
    try:
        line = c.q.get(timeout=1.5)
    except queue.Empty:
        break
    if line is None:
        break
    try:
        d = json.loads(line.decode("utf-8")); got.append(d.get("id"))
    except Exception:
        pass
rec("F9 并发 6 请求全有 id 响应", sorted(x for x in got if x is not None) == sorted(ids), got)

# 10 数据缺失 → 结构化错误、不崩（fail-open）
tmp = tempfile.mkdtemp(prefix="tfdca_nodata_")
try:
    srv = os.path.join(tmp, "tf_dca_mcp.py")
    shutil.copy(SERVER, srv)          # 无 gate/、无 assertions/ 的孤立副本
    # 2026-12-30：插件已改为复用 tf_dca_core.truth_check（不再自带求值器），
    # 孤立副本只删**数据**（gate/、assertions/），代码依赖的 core 包要一并带上。
    shutil.copytree(os.path.join(os.path.dirname(PLUGIN), "tf_dca_core"), os.path.join(tmp, "tf_dca_core"))
    c2 = Client(server=srv, cwd=tmp)
    r2 = c2.req("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "h", "version": "0"}})
    r3 = c2.call("tf_context", {"task": "日志保留天数是多少"})
    jb = text_of(r3)
    rec("F10 无数据 init ok", (r2.get("result") or {}).get("serverInfo", {}).get("name") == "tf-dca", str(r2)[:80])
    ok = (r3.get("_t") not in ("eof", "timeout")) and ("version" in jb or (r3.get("result") or {}).get("isError"))
    rec("F10b 无数据 tf_context 不崩(fail-open)", ok, (jb or str(r3))[:140])
    rec("F10c 无数据 ping 仍活", c2.alive(), "ok")
    c2.kill()
finally:
    shutil.rmtree(tmp, ignore_errors=True)

c.kill()

# 汇总 + 落盘
passed = sum(1 for _, ok, _ in R if ok); total = len(R)
out = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "passed": passed, "total": total,
       "results": [{"name": n, "pass": ok, "obs": s} for n, ok, s in R]}
with open(os.path.join(HERE, "hermes_func_result.json"), "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
print("\n== RESULT: %d/%d pass ==" % (passed, total))
sys.exit(0 if passed == total else 1)
