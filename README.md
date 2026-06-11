# organ-pa-memory-retrieval

A pure, stdlib-only **decision organ** extracted from discovery-engine's
`app/services/pa_memory_retrieval.py`.

Given a session topic and a list of memory candidates, it decides — in two
stages — which memories load **always** and which load **on demand**, scored and
packed against a token budget. The original service mixed this pure ranking
policy with the PA skill's context-loading plumbing; this organ extracts **only**
the pure policy. It makes **no** database, network or LLM calls.

## Contract

`decide(state, context) -> {output, rationale, self_metric}`

The organ reads `{state, context}` JSON on stdin (or via the `ORGAN_INPUT` env
var — a literal JSON value or a path to a `.json` file) and writes
`{output, rationale, self_metric}` JSON on stdout.

### Ports (`ports.json`)

| Direction | Name | Type | Required |
|-----------|------|------|----------|
| input  | `operator_id`   | string  | yes |
| input  | `session_topic` | string  | yes |
| input  | `candidates`    | array   | no  |
| output | `always_loaded`     | array   | — |
| output | `on_demand`         | array   | — |
| output | `tokens_estimated`  | integer | — |
| output | `truncated`         | boolean | — |

`context.max_tokens` (integer, default `500`) is a **budget knob**, not a port —
it configures the packing budget rather than carrying data.

> **Vendored vocabulary.** The canonical type vocabulary at
> `Data-Flow-Advisory/orchestrator@feat/drift-gate/types.json` was **unreachable
> (HTTP 404)** when this organ was authored (2026-06-11), as was
> `CONNECTORS.md`. Following the connection-standard rollout playbook, a local
> `types.json` vendors the standard JSON-primitive vocabulary so the conformance
> check is self-contained and green. **Reconcile these type names against the
> canonical vocabulary once it is readable** (no new types were invented — all
> ports use plain JSON primitives: `string` / `integer` / `boolean` / `array`).

### Input

```json
{
  "state": {
    "operator_id": "jules",
    "session_topic": "fleet pacing",
    "candidates": [
      {"id": "m1", "content": "...", "importance": 5,
       "topic_set": ["fleet", "pacing"], "recency_days": 2, "source": "handoff"}
    ]
  },
  "context": {"max_tokens": 500}
}
```

Each candidate: `id`, `content`, `importance` (int), `topic_set` (list of
strings), `recency_days` (number), `source` (string). Candidates missing
`id`/`content`, or that are not objects, are skipped (fail-safe).

### Output

```json
{
  "output": {
    "always_loaded": [{"id": "m1", "content": "...", "importance": 5, "source": "handoff"}],
    "on_demand":     [{"id": "m2", "content": "...", "score": 0.71, "source": "pr"}],
    "tokens_estimated": 42,
    "truncated": false
  },
  "rationale": "3 candidate(s) for session topic 'fleet pacing'; ...",
  "self_metric": {"confidence": 0.95, "candidates_in": 3, "always_loaded": 1, "on_demand": 1, "tokens_estimated": 42}
}
```

## Decision logic (faithful to the source)

1. **Stage 1 — always-loaded.** Any candidate with `importance >= 4` loads
   unconditionally (no scoring, no budget gate).
2. **Stage 2 — scored remainder.** The rest are scored
   `importance*0.4 + recency*0.3 + topic_relevance*0.3`, sorted descending, and
   greedily packed into `on_demand` until `max_tokens` is exceeded (`truncated`
   flips true when an item is dropped for budget).
   - **recency**: exponential decay, `1.0` at 0 days, `~0.5` at 30 days, `0.0` at
     ≥90 days.
   - **topic relevance**: rapidfuzz ratio when installed; otherwise the source's
     exact/containment Dice-coefficient keyword fallback (so this brick stays
     stdlib-only).
   - **importance factor**: `min(1.0, importance/5)`.
3. **tokens** estimated at ~4 chars/token.

Fails safe to an empty result (`always_loaded=[]`, `on_demand=[]`,
`tokens_estimated=0`, `truncated=false`, `confidence=0.0`) on malformed input.

## Conformance

`.github/workflows/conformance.yml` runs on every push/PR:

- **`check_contract.py`** — `decide()` emits `{output, rationale,
  self_metric.confidence∈[0,1]}` on every sample + empty state.
- **`check_ports.py`** — `ports.json` parses; every port type is in the
  vocabulary; `decide()` reads every declared input name and writes **exactly**
  the declared output names (checked statically and at runtime on every sample).
- **`pytest`** — the unit + CLI suite.

Run locally:

```bash
python3 check_contract.py
python3 check_ports.py
python -m pytest -q
```
