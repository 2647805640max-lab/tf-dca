# -*- coding: utf-8 -*-
"""Fault-variant stubs: dead / slow / badjson / dieafter / empty."""
import json, os, sys, time
mode = sys.argv[1] if len(sys.argv) > 1 else "dead"
def send(o):
    sys.stdout.write(json.dumps(o) + "\n"); sys.stdout.flush()
if mode == "dead":
    sys.exit(1)
if mode == "slow":
    time.sleep(5)
if mode == "badjson":
    sys.stdout.write("this is not json {{{\n"); sys.stdout.flush()
n = 0
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        msg = json.loads(line)
    except Exception:
        continue
    if mode == "dieafter":
        n += 1
        if n > 3:
            os._exit(1)
    rid = msg.get("id"); method = msg.get("method") or ""
    if rid is None:
        continue
    if mode == "empty":
        if method == "tools/list":
            send({"jsonrpc": "2.0", "id": rid, "result": {"tools": []}})
        elif method == "tools/call":
            send({"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": "{}"}], "isError": False}})
        else:
            send({"jsonrpc": "2.0", "id": rid, "result": {}})
        continue
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "stub-" + mode, "version": "0"}}})
    elif method == "ping":
        send({"jsonrpc": "2.0", "id": rid, "result": {}})
    elif method == "tools/list":
        send({"jsonrpc": "2.0", "id": rid, "result": {"tools": [{"name": "stub_tool", "description": "stub", "inputSchema": {"type": "object"}}]}})
    elif method == "tools/call":
        send({"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": '{"stub": true}'}], "isError": False}})
    else:
        send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "stub: method not found"}})
