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
  - `truth_check.py` — value-level claim check (rules snapshot / file anchors) → the nine
    states. `expand_path()` resolves the publication placeholder `<TF_DCA>` to the repo root.
  - `context_config.py` — context-assembly config; built-in `DEFAULTS` fall back when the
    host's `config/context.yaml` is absent.
- `regions.py` — **host adapter**: the four always-resident blocks plus on-demand recall.
  It reads the host's rag / handoff / tasks / facts stores, so it needs `WB_PCAPI_ROOT`
  pointed at that workbench; the pure logic it uses is in `tf_dca_core/`.
- `truth_gate.py`, `contract.py` at the repo root are one-line **compatibility shims**
  (attribute forwarding) for old import paths.

### Proposition compiler (v0.1, 2026-12-31)

`tf_dca_core/` also carries the first version of the information-compiler layer; it is
pure stdlib and does not depend on any host:

| module | what it does |
|---|---|
| `proposition.py` | 命题 is the unit: raw span + normalized `(subject, predicate, object, polarity, scope, time_scope, conditions)`; numeric intervals; `compare_props` → equivalent / contradicts / implies / implied_by / compatible / unrelated |
| `logic.py` | truth-functional layer (Wittgenstein-style): 3-valued Kleene AND / OR / NOT / IMPLIES / IFF, formula parser, truth tables; `X`/conflict never becomes F, it maps to U at the logic level |
| `assessment.py` | orthogonal dimensions (`logical_relation`, `evidence_status`, `verification_status`, `temporal_status`) → legacy nine-state projection; only trusted+verified evidence can yield T; unverified support stays `U_UNCOVERED`; unknown is not false |
| `context_compiler.py` | five regions (core / support / conflict / unknown / supplement) + deterministic `estimate_tokens` + greedy budget + dedupe + conflict-pair atomicity + manifest; never truncates a proposition; never writes U as F |

Design contract: `docs/COMPILER-SPEC-20261231.md`. Tests:

    python tests/test_proposition_logic.py    # 236
    python tests/test_assessment.py           # 156
    python tests/test_context_compiler.py     # 192
    python tests/test_redteam_compiler.py     # 164 independent red-team properties
    python experiments/test_scoring.py        # offline harness checks (292 assertions)

Real-machine A/B/C evaluation (same local model, same token budget) lives in `experiments/`:
see `experiments/README.md`, `experiments/results/`.

### Real-machine results so far (2026-12-31, qwen4-local / Qwen4-35B, budget 700 tokens)

| arm | dev (20 Q) | test (20 Q, run once) |
|---|---|---|
| A raw concatenation | 0.80 | 0.85 |
| B generic compression | 0.85 | 0.95 |
| C TF-DCA compiler | 1.00 | **1.00** |

Caveat: the 20-question test set is synthetic (template-generated, 12 non-investment domains,
held-out entities) and 5 of 7 categories hit a ceiling for all arms; C's advantage over B on
test is 1 question (stale: 3/3 vs 2/3). This is **not** proof of open-world generalization or
statistical superiority — see `experiments/results/RESULTS-test.md`. Dev was used for
debugging; the test split was frozen and run once by the lead.

Supporting material:

| path | what | runs without a host? |
|---|---|---|
| `assertion_patrol.py`, `assertions/` | assertion store (append-only), fixtures, patrol report. **Default is dry-run**; `--apply` writes; `--as-of YYYY-MM-DD` freezes the clock | yes |
| `gate/` | offline gate evaluation: samples, rules snapshot, provenance hashes, report (`eval_gate.py`) | yes |
| `bench_gate.py` | repeatable baseline (import / expression / claims / candidate latency) → `bench_gate_result.json` | yes |
| `measure_assembly.py` | measures assembly size / section breakdown against a live workbench | no (host) |
| `fts_compare.py` | FTS tokenizer comparison (unicode61 vs trigram) over `<KB_DIR>` | no (host corpus) |
| `ab/` | A/B runs (with / without the gate) and `AB-REPORT-20261223.md`; scripts import `pi_engine` / `context_manager` | no (host) |
| `gate/gen_samples.py` | archival generator for `samples.jsonl` (paths assume the old `tf_dca/` layout) | no (host) |
| `pi-plugin/` | optional MCP server exposing `tf_context` / `tf_truth_check`; install steps in `pi-plugin/INSTALL.md` | yes |
| `e1_trust_boundary.py` | E1 信任边界实验：100 条恶意候选（自报 T / 伪造/挪用/篡改凭证）→ `e1_result.json` | yes |
| `SECURITY-TRUST-MODEL.md`, `EXPERIMENTS-20261230.md` | 核验凭证的信任模型 / E1–E4 实验记录 | — |
| `HANDOFF-*.md`, `RESPONSE-*.md` | the review notes this was built against (historical; see "Status" below) | — |

Notes: paths, account names, personal amounts and host identifiers in the published material
have been replaced with placeholders (`<WB_ROOT>`, `<AMOUNT>`, `<TF_DCA>`, `~`, ...) before
publication. `<TF_DCA>` is resolved by `truth_check.expand_path()` (override: env
`TF_DCA_ROOT`). Other placeholders (`<SANDBOX>`, `<KB_DIR>`, `<INVESTMENT_OS>`) point at data
that is not shipped, so those anchors stay `U_NOREF` / `U_STALE` by design.

## Running the pieces

    python test_standalone.py        # 57 checks, exit 0 on pass — no host, no network
    python gate/eval_gate.py         # 75 evaluated / 0 skipped, verdict PASS, exit 0
    python assertion_patrol.py       # dry-run; add --apply to write, --as-of to freeze time
    python bench_gate.py             # writes bench_gate_result.json
    python e1_trust_boundary.py      # 100 malicious candidates, 0 trusted, exit 0

The smoke test covers: package import; the nine-state gate (T / F / X / U_NOREF / U_UNPARSED /
U_UNCOVERED); the value-level claim check over `gate/samples.jsonl`; candidate annotation;
timeout isolation + breaker; the truth-state / Context Item contract; a subprocess run with
`WB_PCAPI_ROOT` pointing at a nonexistent directory (proves the core needs no host); an AST
check that `tf_dca_core/*.py` imports only the standard library (plus an optional `yaml`,
which falls back to `DEFAULTS` when missing); and the audit checks below.

### What the repo reproduces (data rebuilt clean, 2026-12-31)

`gate/samples.jsonl` has **75** claims and all **75** are evaluated — no file anchor points
outside the repo: 35 positives (19 rules + 16 file anchors on `assertions/fixtures/*.md`) and
30 negatives (10 wrong-number → X, 10 mutated-needle → F, 10 conflicting pairs → X +
cross-conflict).

- gate: pos T 35/35; neg 10/10 per class; `neg_recall=1.0`, `pos_T_rate=1.0`, `u_rate=0.0`,
  `expect_mismatches=[]` → **PASS**, exit 0. The report records LF-normalized sha256 of the
  exact modules and rules snapshot used (equal to the git blob hashes), plus `repo_head`.
- `bench_gate_result.json` is a machine snapshot for the same 75 claims (T 45 / F 10 / X 20);
  import ~121 ms, `evaluate_expression` ~1.1 ms, `check_claims` ~62 ms, `annotate_candidates`
  ~177 ms / 1000 candidates.
- patrol: 5 assertions → 5 `T`, `drift_flagged=0/0`; dry-run leaves the store untouched; three
  runs with the same `--as-of` are byte-identical.
- E1 trust boundary: 100 malicious candidates → `unauthorized_trusted=0`; positive control
  (valid record) = T. Details in `SECURITY-TRUST-MODEL.md` / `EXPERIMENTS-20261230.md`.

**Why the numbers changed.** The earlier evaluation data (through 2026-12-30) was derived from
a snapshot of a private rules file (investment thresholds) plus personal anchors: every gate
sample was single-domain and the assertion store had drifted to 4/5 `U_STALE`. That made the
gate look good on one domain only. On 2026-12-31 the dataset was rebuilt clean:
`gate/rules_snapshot.json` is a neutral synthetic ops-threshold snapshot and the fixtures are
in-repo; the old holdings-domain artifacts (`ab/`, `fts_report.json`,
`snapshot_20261223.json`) were removed. Old numbers are in git history.

Host-only scripts (`measure_assembly.py`, `fts_compare.py`, `pi-plugin` host paths) still need
`WB_PCAPI_ROOT` / `<KB_DIR>` and are kept for reference only.

`regions.py` is the one piece that wants a host: with `WB_PCAPI_ROOT` set to the workbench,
its resident/recall blocks are filled from real state and validated against the contract;
without it those two checks are skipped with a NOTE.

## Plugin

`pi-plugin/tf_dca_mcp.py` is a stdio MCP server with two tools: `tf_context(task)` and
`tf_truth_check(claim)`. `tf_truth_check` and the plugin's `eval_claim()` reuse
`tf_dca_core.truth_check.resolve_gate` (single truth implementation; rule value mismatch is
returned as `X`; a rules claim without `value` is a `lookup`, with `value` a `verify`). Tests:

    python pi-plugin/test/hermes_func_test.py    # 20/20
    python pi-plugin/test/run_robustness.py      # 10/10 (spawn-fail / timeout / malformed / reconnect / injection)

Install / uninstall steps: `pi-plugin/INSTALL.md`.

## Status (2026-12-30 audit fixes)

Fixed: stale gate report hashes and FAIL-exit-0 (`eval_gate.py` now skips missing fixtures
explicitly, exits 1 on FAIL, writes LF-normalized hashes); patrol is dry-run by default,
resolves `<TF_DCA>`, supports `--as-of`; plugin robustness script (bytes decode + injection
round-trip) and core reuse; README numbers.

P0 trust boundary (2026-12-30, second pass): `assess_candidate()` never trusts a candidate's
self-declared `truth_status`; only a `verification_record` validated against the trusted
assertion store + live re-evaluation + source hash / rules version / time + candidate binding
(assertion_id, same source file, needle in content) yields T/S/X/F — otherwise U. Records are
issued by `truth_check.build_verification_record()`; see `SECURITY-TRUST-MODEL.md`.

P1 semantics: `operation=lookup` (query current value, no truth comparison) vs
`operation=verify` (requires `value`; old claim without value is now a lookup, not X);
`as_of` flows through `load_rules`/`resolve_gate`/`check_all_gate` and both harnesses so rule
and file ages use the frozen clock; file hashes are `utf8-lf-v1` everywhere
(`normalized_sha256`, `hash_spec` in records/PROVENANCE); `contract.py` now validates id
(non-empty/<=128/no whitespace/unique in batch), region, positive int version, source kind/URI,
pointer shapes, permissions/sensitivity enums, ISO observed_at, and requires a
`verification_record` for any T/S/X/F item; `normalize_item` downgrades non-U statuses lacking
one. `regions.py` resident ids switched from `hash()` to sha1 (stable across processes).

Not done / not claimed: `budget_v2.json` (needs host token ledger), `weekly_metrics.md`
(needs real answers), host-side rewiring of recall candidates to bound assertions, and the
remaining placeholder paths (`<INVESTMENT_OS>`, `<KB_DIR>`). See
`RESPONSE-hermes-review-20261223.md` for the per-item status.

State is fail-open by design: if the gate cannot answer, callers are told "unknown", never
"untrue".
