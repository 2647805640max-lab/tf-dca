# tf-dca

Context assembly + truth gate for a local agent workbench. Extracted from a larger private
server so the decision logic can be read, run and tested on its own:

- `tf_dca_core/` — the **core**, host-free (standard library only, no `sys.path` hacks):
  - `contract.py` — single source for the nine truth states (9 internal → 5 outward), gate
    actions, truth factors, and the Context Item schema (`normalize_item` / `validate_item`).
  - `truth_gate.py` — a **nine-state truth gate** (`T/S/U/X` outward, `U_NOREF / U_UNPARSED /
    U_UNCOVERED / U_STALE / U_TIMEOUT` internally) with timeout isolation (a timed-out pool is
    replaced) and a circuit breaker (3 timeouts in 60 s → 30 s fail-open to `U_TIMEOUT`).
  - `picture_logic.py` — executable picture theory over an Obsidian vault
    (`EXISTS / TYPE / SLOT / LINK / DOMAIN`, composed with truth functions).
  - `truth_check.py` — value-level claim check (rules.json / file anchors) → the nine states.
  - `context_config.py` — context-assembly config; built-in `DEFAULTS` fall back when the
    host's `config/context.yaml` is absent.
- `regions.py` — **host adapter**: the four always-resident blocks plus on-demand recall.
  It reads the host's rag / handoff / tasks / facts stores, so it needs `WB_PCAPI_ROOT`
  pointed at that workbench; the pure logic it uses is in `tf_dca_core/`.
- `truth_gate.py`, `contract.py` at the repo root are one-line **compatibility shims**
  (attribute forwarding) for old import paths.

Supporting material:

| path | what |
|---|---|
| `assertion_patrol.py`, `assertions/` | assertion store (append-only), fixtures and patrol report |
| `gate/` | offline gate evaluation: samples, rules snapshot, provenance hashes, report |
| `ab/` | A/B runs (with / without the gate) and the report `AB-REPORT-20261223.md` |
| `measure_assembly.py` | measures assembly size / section breakdown |
| `bench_gate.py` | repeatable baseline (import / expression / claims / candidate latency) → `bench_gate_result.json` |
| `fts_compare.py` | FTS tokenizer comparison (unicode61 vs trigram) for CJK recall |
| `pi-plugin/` | optional MCP server exposing `tf_context` / `tf_truth_check` to a pi agent |
| `HANDOFF-*.md`, `RESPONSE-*.md` | the review notes this was built against |

Notes: paths, account names, personal amounts and host identifiers in the published material
have been replaced with placeholders (`<WB_ROOT>`, `<AMOUNT>`, `~`, ...) before publication.

## Running the pieces

    python test_standalone.py        # 45 checks, exit 0 on pass — no host, no network

The smoke test covers: package import; the nine-state gate (T / F / X / U_NOREF / U_UNPARSED /
U_UNCOVERED); the value-level claim check over `gate/samples.jsonl` (75 claims; the public copy
skips the 25 file-anchored ones, whose fixture is not shipped, and runs 50); candidate
annotation; timeout isolation + breaker; the truth-state / Context Item contract; a subprocess
run with `WB_PCAPI_ROOT` pointing at a nonexistent directory (proves the core needs no host);
and an AST check that `tf_dca_core/*.py` imports only the standard library (plus an optional
`yaml`, which falls back to `DEFAULTS` when missing).

`regions.py` is the one piece that wants a host: with `WB_PCAPI_ROOT` set to the workbench,
its resident/recall blocks are filled from real state and validated against the contract;
without it those two checks are skipped with a NOTE.
`bench_gate.py` writes the latency baseline to `bench_gate_result.json`.
The `gate/` and `ab/` harnesses now import `tf_dca_core` directly (no mirrored copy of the
modules is needed).

State is fail-open by design: if the gate cannot answer, callers are told "unknown", never
"untrue".
