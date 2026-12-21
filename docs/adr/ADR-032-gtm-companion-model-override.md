# ADR-032 — GTM Companion Model-Override Request (for GTM Companion API owners)

**Status:** Accepted — GTM Companion honors the `model` field · **Date:** 2026-09-28 · **Related:** ADR-020 (LLM-as-judge framework), ADR-010 (model management/A/B testing) · **Requested from:** GTM Companion service owners

**Update:** confirmed working against the configured GTM Companion app — passing a `model` value on
the websocket payload measurably changes the generated response. This repo's plumbing (below)
is live, not speculative. Still open: GTM Companion does not yet echo back which model actually
answered (request item 4) — every probe run so far shows `custom_outputs` with no `model`/
`model_used` key, so callers still can't programmatically confirm which model produced a given
response; they can only infer the override took effect from response content differing.

## Context

Registry → A/B Testing added a multi-model comparison mode: pick 2+ subjects, judge
every response on DEPTH / ACCURACY / CONTEXT RELEVANCE / CLARITY (`services/llm_judge_service.py`
rubric `ab_comparison_v1`), and report a row-level + question-set-level winner
(`services/model_management_service.py::complete_multi_model_ab_test`).

The intended use case is comparing **GTM Companion's own answer under different underlying
models** — i.e. "does GTM Companion do better on model A or model B?" — not just comparing
unrelated standalone model endpoints.

Today that isn't possible. GTM Companion is called over a websocket
(`EvaluationService._fetch_gtm_companion_response`, `services/evaluation_service.py`) with a
fixed payload:

```jsonc
{
  "conversation_id": "...", "message_id": "...", "temperature": 0.0,
  "agentic_flag": false, "isWorkflow": false, "stream": true,
  "messages": [{"role": "user", "content": "<question>"}]
}
```

There is no field, header, or endpoint variant in GTM Companion's current API that lets a
caller choose which underlying LLM answers the request. Model choice today is baked into
which app URL you hit (`gtm_companion_app_url` differs for dev vs prod in `core/config.py`),
not something selectable per call.

## Request

Add an optional **`model`** field to the GTM Companion websocket request payload:

```jsonc
{
  "conversation_id": "...", "message_id": "...", "temperature": 0.0,
  "agentic_flag": false, "isWorkflow": false, "stream": true,
  "messages": [{"role": "user", "content": "<question>"}],
  "model": "claude-sonnet-4-6"   // NEW, optional
}
```

Behavior requested:

1. **When `model` is present and recognized**, GTM Companion's agent should generate its
   answer using that underlying model instead of its default.
2. **When `model` is absent**, behavior is unchanged (today's default model).
3. **When `model` is present but not recognized**, please return a clear error in the
   streamed response (e.g. a `custom_outputs.error` field) rather than silently falling back
   — so callers can tell the override didn't take effect, instead of unknowingly comparing
   the same model against itself.
4. **Echo back which model actually answered.** Add a `model` (or `model_used`) key to the
   final `custom_outputs` payload (alongside the existing `message_status`/`message_type`)
   so callers can verify which model produced a given response without guessing. This is the
   most important part of the request — without it, a caller has no way to confirm the
   override worked at all.

## Current state on our side

This repo's GTM Companion call path threads an optional `model` argument end to end
(`EvaluationService._fetch_gtm_companion_response` → `_fetch_one_gtm_response` →
`_gather_gtm_responses`/`_retry_gtm_error_responses` → `_get_responses_gtm_concurrent` →
`run_evaluation`), and `core/config.py::gtm_companion_model_override` extracts a model id from
a `gtm_companion:<model>` connection string. GTM Companion now reads and honors this field.

Selecting connections like `gtm_companion:claude-sonnet-4-5` and `gtm_companion:gpt-4o` in a
Registry A/B test live-invokes GTM Companion once per model and judges the real, model-varied
responses on DEPTH/ACCURACY/CONTEXT RELEVANCE/CLARITY
(`services/model_management_service.py::complete_multi_model_ab_test`).

## Consequences

- Multi-model A/B runs against `gtm_companion:<model>` connections now produce genuinely
  different responses per model, matching regular registry-model comparisons.
- Without the response-side echo (request item 4), there's no positive confirmation from a
  single response that a given model answered — only the inference that content changed. If
  GTM Companion ever silently falls back to a default model for an unrecognized `model` value,
  that failure mode looks identical to a working override from the caller's side. Treat this as
  a known gap until GTM Companion adds the echo field.
- No changes are required to non-GTM-Companion connections (direct model registry endpoints
  already support genuine per-model comparison today).
