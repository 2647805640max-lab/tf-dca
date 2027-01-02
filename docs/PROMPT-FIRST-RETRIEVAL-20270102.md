# Prompt-first retrieval — corrective implementation v0.2

Branch: fix/recall-scope-and-query-plan
Parent: feat/proposition-driven-recall
Status: code changes for query-plan validation and retrieval source scoping. Pi host
wiring and resident-context gating remain separate acceptance items.

## Findings addressed

The previous test file was a script, not pytest-discoverable; its "invalid scope"
case incorrectly treated the valid "invest" scope as invalid. The query-plan
schema also lacked an explicit distinction between active task handoff and
archival handoff.

## Changes

- Query plan version 2 adds task types for investment analysis and scopes for
  active_handoff vs handoff.
- A valid "invest" scope is accepted. Unknown scopes fail closed.
- Explicit historical recall, research, project continuation, creative work,
  and current investment questions have separate conservative routing.
- Plain factual and creative tasks do not open historical sources by default.
- A gold-colour/paint ratio example is a negative control; a gold-position /
  risk-budget example is a positive investment-routing control.
- Tests are pytest-compatible and test function names are discoverable.
- Retrieval query uses structured proposition anchors if supplied. Without
  anchors it preserves raw_query, leaving Chinese segmentation to the host RAG
  tokenizer rather than pretending a full CJK run is a precise token.

## Remaining integration work (not claimed complete)

1. The Pi/Workbench caller must pass a structured query_plan into
   regions.recall_candidates(..., query_plan=plan).
2. The current task handoff must be selected by session/task identity, not by
   global latest or broad archival search.
3. workspace resident blocks currently have their own always-rendered path;
   the host must gate active handoff, active lessons and project constraints
   against the active task before composing L3.
4. Candidate-level relevance gate is not yet wired to the recall output. A
   permitted source scope only allows search; it is not injection approval.
5. End-to-end telemetry must record plan, selected scopes, source query,
   candidate IDs, relevance decision/reason, injected IDs, token cost and
   latency.

## Acceptance

Run pytest and the full existing regression suite. In Pi, replay the exact
reported T1-T8 prompts with identical KB, memories, handoff files, model and
token budget. Keep the report's original relevance labels. Require both:
- negative controls: T1/T6 and unrelated handoff cases inject no unrelated items;
- positive controls: T2/T3/T4/T5/T7 preserve the correct active handoff, investment
  evidence, historical decision, project state and requested KB material.

Do not mark accepted on zero-candidate output alone. The host run must also show
that every injected item has a source-scope and proposition-link explanation.


## Corrective branch implementation notes (v0.2)

The follow-up branch \`fix/recall-scope-and-query-plan\` makes the planner affect
\`regions.recall_candidates\` directly:

- The function accepts an optional validated \`query_plan\`; legacy callers get
  the conservative fallback plan.
- KB, investment, QA, long-term memory and archival handoff retrieval are each
  gated by their own source scope.
- The global handoff recall path is no longer executed for every private turn.
- A separate \`active_handoff\` path is available only when explicitly scoped
  and a session id is present. It matches the session filename prefix instead
  of falling back to the globally newest handoff.
- Cache identity includes task type, scopes and structured retrieval query.
- The fallback does not route on an incidental mention of "黄金" alone. It
  requires an investment intent term or a gold-plus-financial-context phrase.

### Explicit limitations

This does **not** yet complete the Pi integration. Existing host callers that
do not supply a structured plan use the conservative lexical fallback. In
particular, creative-task continuation must be identified by the Pi host and
pass \`active_handoff\` only when it can establish same-task continuity.

The workspace resident builder is a separate pre-retrieval path. It may still
place latest handoff summaries / active lessons in resident context. That path
must be inspected and gated in the host integration before the original
context-contamination issue can be considered fixed.

There is also no final candidate-to-proposition relevance gate in this patch.
Source scope is only search permission. Candidate acceptance and context
composition still need auditable proposition links.
