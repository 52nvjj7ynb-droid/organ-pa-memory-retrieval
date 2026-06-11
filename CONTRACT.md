# CONTRACT — organ-pa-memory-retrieval

`decide(state, context) -> {output, rationale, self_metric}`

Pure, deterministic, stdlib-only. No DB / network / LLM. Faithful extraction of
the ranking policy in `app/services/pa_memory_retrieval.py::get_pa_context`.

## Ports

Declared in `ports.json`, validated by `check_ports.py` against the (vendored)
`types.json` vocabulary.

- **Inputs** (read from `state`): `operator_id` (string, required),
  `session_topic` (string, required), `candidates` (array, optional).
- **Outputs** (written under `output`): `always_loaded` (array), `on_demand`
  (array), `tokens_estimated` (integer), `truncated` (boolean).
- **Config (not a port)**: `context.max_tokens` (integer, default 500).

## Assertions

- **A1** `importance >= 4` ⇒ candidate in `always_loaded` (no budget gate).
- **A2** remainder scored `importance*0.4 + recency*0.3 + topic*0.3`, sorted
  descending into `on_demand`.
- **A3** `on_demand` packed greedily; `truncated=true` iff an item is dropped
  because it would exceed `max_tokens`.
- **A4** `always_loaded` token cost counts toward the budget before packing.
- **A5** recency decay: `1.0`@0d, `~0.5`@30d, `0.0`@≥90d.
- **A6** importance factor capped at `1.0` (importance ≥ 5 ⇒ factor 1.0).
- **A7** topic relevance ∈ `[0,1]`; rapidfuzz when present, keyword/Dice
  fallback otherwise (organ never requires rapidfuzz).
- **A8** malformed candidate (non-dict, or missing `id`/`content`) is skipped,
  never raised.
- **A9** invalid `max_tokens` (negative / bool / non-int) ⇒ default 500.
- **A10** output dict keys are EXACTLY the four declared output ports, always.
- **A11** fail-safe: malformed/empty state ⇒ empty result, `confidence=0.0`.
- **A12** `self_metric.confidence ∈ [0.0, 1.0]` on every input.
