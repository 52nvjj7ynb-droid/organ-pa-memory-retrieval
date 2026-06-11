#!/usr/bin/env python3
"""
PA-Memory-Retrieval Organ — pure two-stage context-ranking logic extracted
from discovery-engine's ``app/services/pa_memory_retrieval.py``.

A pure, stdlib-only decider that reads ``{state, context}`` JSON on stdin (or
via the ``ORGAN_INPUT`` env var) and writes ``{output, rationale, self_metric}``
on stdout. It makes NO database, network or LLM calls — given a list of memory
candidates it deterministically decides which load *always* and which load
*on demand*, scored and packed against a token budget.

Faithful mapping from ``pa_memory_retrieval.py``:
  - two-stage partition (``importance >= 4`` always-loaded; remainder scored)
  - scoring ``importance*0.4 + recency*0.3 + topic_relevance*0.3``
  - exponential recency decay (half-life ≈ 30d, 0.0 at ≥90d)
  - fuzzy / keyword topic relevance (rapidfuzz when available, else the source's
    Dice-coefficient keyword fallback — so the brick is stdlib-only)
  - greedy token packing of the scored remainder against ``max_tokens``

The original function signature was::

    get_pa_context(operator_id, session_topic, candidates, max_tokens=500)
        -> {always_loaded, on_demand, tokens_estimated, truncated}

In organ form:
  - ``operator_id``, ``session_topic``, ``candidates`` are STATE inputs (ports).
  - ``max_tokens`` is a CONTEXT config knob (NOT a port — it's a budget, not data).
  - the four result keys are the OUTPUT ports.

The organ is pure, deterministic, and fails safe to an empty result
(``always_loaded=[]``, ``on_demand=[]``) on malformed or empty state.
"""

import json
import math
import os
import sys
from typing import Any, Dict, List, Optional

# rapidfuzz is used when present (matches the source) but is NEVER required:
# the keyword/Dice fallback keeps this brick stdlib-only for CI conformance.
try:  # pragma: no cover - exercised only when rapidfuzz is installed
    from rapidfuzz import fuzz
except ImportError:  # the conformance path
    fuzz = None


_DEFAULT_MAX_TOKENS = 500
_ALWAYS_LOAD_IMPORTANCE = 4  # importance >= this loads unconditionally


def _estimate_tokens(text: str) -> int:
    """Rough token estimate: 1 token ≈ 4 characters. Mirrors the source."""
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    return max(1, len(text) // 4)


def _topic_relevance(entry_topics: List[Any], session_topic: str) -> float:
    """Topic relevance in [0.0, 1.0]. Uses rapidfuzz when available; otherwise
    the source's exact/containment Dice-coefficient keyword fallback."""
    topics = [t for t in (entry_topics or []) if isinstance(t, str)]
    if not fuzz:
        session_lower = session_topic.lower()
        best = 0.0
        for t in topics:
            t_lower = t.lower()
            if t_lower == session_lower:
                return 1.0
            elif session_lower in t_lower or t_lower in session_lower:
                overlap = min(len(t_lower), len(session_lower))
                denom = len(t_lower) + len(session_lower)
                if denom:
                    best = max(best, 2 * overlap / denom)
        return best

    if not topics:
        return 0.0
    scores = [fuzz.ratio(session_topic.lower(), topic.lower()) for topic in topics]
    return max(scores) / 100.0


def _recency_factor(recency_days: float) -> float:
    """Decay: 1.0 at 0d, ~0.5 at 30d, 0.0 at ≥90d. Mirrors the source."""
    try:
        recency_days = float(recency_days)
    except (TypeError, ValueError):
        return 0.0
    if recency_days <= 0:
        return 1.0
    if recency_days >= 90:
        return 0.0
    return math.exp(-0.023 * recency_days)


def _score_candidate(candidate: Dict[str, Any], session_topic: str) -> float:
    """Score one remainder candidate: importance*0.4 + recency*0.3 + topic*0.3."""
    importance = candidate.get("importance", 0)
    try:
        importance_factor = min(1.0, float(importance) / 5.0)
    except (TypeError, ValueError):
        importance_factor = 0.0
    recency_factor = _recency_factor(candidate.get("recency_days", 0))
    topic_factor = _topic_relevance(candidate.get("topic_set", []), session_topic)
    return importance_factor * 0.4 + recency_factor * 0.3 + topic_factor * 0.3


def get_pa_context(
    operator_id: Optional[str],
    session_topic: str,
    candidates: Optional[List[Dict[str, Any]]] = None,
    max_tokens: int = _DEFAULT_MAX_TOKENS,
) -> Dict[str, Any]:
    """Retrieve and rank PA memory context. Pure port of the source function.

    ``operator_id`` is carried for scoping parity with the source (the caller
    pre-scopes ``candidates`` to the operator); it does not affect ranking.
    Malformed individual candidates (non-dict, missing ``id``/``content``) are
    skipped rather than raising — the organ's fail-safe deviation from the
    source's direct-key access.
    """
    if not isinstance(candidates, list):
        candidates = []
    if not isinstance(session_topic, str):
        session_topic = ""

    always_loaded: List[Dict[str, Any]] = []
    to_score: List[Dict[str, Any]] = []

    # Stage 1: partition by importance.
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        if "id" not in candidate or "content" not in candidate:
            continue
        if candidate.get("importance", 0) >= _ALWAYS_LOAD_IMPORTANCE:
            always_loaded.append({
                "id": candidate["id"],
                "content": candidate["content"],
                "importance": candidate["importance"],
                "source": candidate.get("source", "unknown"),
            })
        else:
            to_score.append(candidate)

    # Stage 2: score and greedily pack the remainder against the token budget.
    scored = [(c, _score_candidate(c, session_topic)) for c in to_score]
    scored.sort(key=lambda x: x[1], reverse=True)

    on_demand: List[Dict[str, Any]] = []
    tokens_used = sum(_estimate_tokens(b["content"]) for b in always_loaded)
    truncated = False

    for candidate, score in scored:
        candidate_tokens = _estimate_tokens(candidate["content"])
        if tokens_used + candidate_tokens > max_tokens:
            truncated = True
            break
        on_demand.append({
            "id": candidate["id"],
            "content": candidate["content"],
            "score": round(score, 2),
            "source": candidate.get("source", "unknown"),
        })
        tokens_used += candidate_tokens

    return {
        "always_loaded": always_loaded,
        "on_demand": on_demand,
        "tokens_estimated": tokens_used,
        "truncated": truncated,
    }


def decide(state: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    """Decide which PA memories to load for a session.

    Pure: no DB, no network. Deterministic. Reads the declared input ports
    ``operator_id``, ``session_topic``, ``candidates`` from ``state`` and writes
    exactly the declared output ports ``always_loaded``, ``on_demand``,
    ``tokens_estimated``, ``truncated`` under ``output``. ``context.max_tokens``
    is the budget knob (not a port).
    """
    if not isinstance(state, dict):
        state = {}
    if not isinstance(context, dict):
        context = {}

    operator_id = state.get("operator_id")
    session_topic = state.get("session_topic")
    candidates = state.get("candidates")

    max_tokens = context.get("max_tokens", _DEFAULT_MAX_TOKENS)
    if not isinstance(max_tokens, int) or isinstance(max_tokens, bool) or max_tokens < 0:
        max_tokens = _DEFAULT_MAX_TOKENS

    if not isinstance(session_topic, str):
        session_topic = ""
    if not isinstance(candidates, list):
        candidates = []

    result = get_pa_context(operator_id, session_topic, candidates, max_tokens)

    output = {
        "always_loaded": result["always_loaded"],
        "on_demand": result["on_demand"],
        "tokens_estimated": result["tokens_estimated"],
        "truncated": result["truncated"],
    }

    n_in = len([c for c in candidates if isinstance(c, dict)])
    n_always = len(output["always_loaded"])
    n_on = len(output["on_demand"])

    rationale = _build_rationale(
        operator_id=operator_id,
        session_topic=session_topic,
        n_in=n_in,
        n_always=n_always,
        n_on=n_on,
        truncated=output["truncated"],
        tokens=output["tokens_estimated"],
        max_tokens=max_tokens,
    )
    confidence = _confidence(n_in=n_in, n_loaded=n_always + n_on)

    return {
        "output": output,
        "rationale": rationale,
        "self_metric": {
            "confidence": confidence,
            "candidates_in": n_in,
            "always_loaded": n_always,
            "on_demand": n_on,
            "tokens_estimated": output["tokens_estimated"],
        },
    }


def _build_rationale(**kw: Any) -> str:
    n_in = kw.get("n_in", 0)
    if n_in == 0:
        return ("No memory candidates supplied — nothing to retrieve "
                "(always_loaded=[], on_demand=[]).")
    topic = kw.get("session_topic") or "(none)"
    parts = [
        f"{n_in} candidate(s) for session topic {topic!r}",
        f"{kw.get('n_always', 0)} always-loaded (importance ≥ "
        f"{_ALWAYS_LOAD_IMPORTANCE})",
        f"{kw.get('n_on', 0)} scored on-demand",
        f"~{kw.get('tokens', 0)}/{kw.get('max_tokens', 0)} tokens used",
    ]
    if kw.get("truncated"):
        parts.append("remainder truncated at the token budget")
    return "; ".join(parts) + "."


def _confidence(**kw: Any) -> float:
    """Deterministic ranking → high confidence when there was real input to
    rank; lower (but valid) for the trivial empty case (fail-safe is 0.0 and
    handled in run_organ)."""
    if kw.get("n_in", 0) == 0:
        return 0.6
    return 0.95


def _failsafe_payload(rationale: str) -> Dict[str, Any]:
    return {
        "output": {
            "always_loaded": [],
            "on_demand": [],
            "tokens_estimated": 0,
            "truncated": False,
        },
        "rationale": rationale,
        "self_metric": {"confidence": 0.0},
    }


def run_organ(input_data: Dict[str, Any]) -> Dict[str, Any]:
    """Top-level entry: parse {state, context}, never raise (fail-safe)."""
    try:
        if not isinstance(input_data, dict):
            input_data = {}
        state = input_data.get("state", {})
        context = input_data.get("context", {})
        return decide(state, context)
    except Exception as exc:  # fail-safe: empty retrieval
        return _failsafe_payload(
            f"Error during decision, failing safe to empty retrieval: {exc}"
        )


def main() -> None:
    """CLI entry: read JSON from ORGAN_INPUT (value or file path) or stdin."""
    try:
        input_str = os.environ.get("ORGAN_INPUT")
        if input_str:
            if os.path.isfile(input_str):
                with open(input_str, "r") as f:
                    input_str = f.read()
        else:
            input_str = sys.stdin.read()

        input_data = json.loads(input_str) if input_str.strip() else {}
        result = run_organ(input_data)
        json.dump(result, sys.stdout, indent=2)
        sys.stdout.write("\n")
    except json.JSONDecodeError as exc:
        json.dump(_failsafe_payload(f"Invalid JSON input: {exc}"), sys.stdout, indent=2)
        sys.stdout.write("\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
