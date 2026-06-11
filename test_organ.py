"""Tests for organ-pa-memory-retrieval — the pure PA two-stage context ranker."""

import json
import subprocess
import os
from pathlib import Path

import organ


# --- decide() behaviour -------------------------------------------------------

def _state(**kw):
    return {"operator_id": kw.get("operator_id", "jules"),
            "session_topic": kw.get("session_topic", "topic"),
            "candidates": kw.get("candidates", [])}


def test_always_loaded_partition_by_importance():
    cands = [
        {"id": "h", "content": "high", "importance": 5, "topic_set": [], "recency_days": 0},
        {"id": "m", "content": "mid", "importance": 4, "topic_set": [], "recency_days": 0},
        {"id": "l", "content": "low", "importance": 3, "topic_set": [], "recency_days": 0},
    ]
    out = organ.decide(_state(candidates=cands), {})["output"]
    ids_always = {b["id"] for b in out["always_loaded"]}
    ids_on = {b["id"] for b in out["on_demand"]}
    assert ids_always == {"h", "m"}  # importance >= 4
    assert ids_on == {"l"}


def test_output_has_exactly_declared_ports():
    out = organ.decide(_state(candidates=[]), {})["output"]
    assert set(out.keys()) == {"always_loaded", "on_demand", "tokens_estimated", "truncated"}


def test_empty_candidates_is_empty_result():
    res = organ.decide(_state(candidates=[]), {})
    out = res["output"]
    assert out["always_loaded"] == []
    assert out["on_demand"] == []
    assert out["tokens_estimated"] == 0
    assert out["truncated"] is False
    assert res["self_metric"]["confidence"] == 0.6


def test_token_budget_truncation():
    cands = [
        {"id": "a", "content": "x" * 40, "importance": 1, "topic_set": [], "recency_days": 0},
        {"id": "b", "content": "y" * 40, "importance": 1, "topic_set": [], "recency_days": 0},
    ]
    out = organ.decide(_state(candidates=cands), {"max_tokens": 12})["output"]
    # each is ~10 tokens; budget 12 fits one then truncates.
    assert len(out["on_demand"]) == 1
    assert out["truncated"] is True


def test_scoring_orders_on_demand_by_score():
    cands = [
        {"id": "near", "content": "c", "importance": 3, "topic_set": ["fleet pacing"], "recency_days": 0},
        {"id": "far", "content": "c", "importance": 1, "topic_set": ["unrelated"], "recency_days": 80},
    ]
    out = organ.decide(_state(session_topic="fleet pacing", candidates=cands), {})["output"]
    assert [b["id"] for b in out["on_demand"]] == ["near", "far"]
    assert out["on_demand"][0]["score"] >= out["on_demand"][1]["score"]


def test_importance_5_caps_factor_at_1():
    # importance 5 and 9 both cap at factor 1.0 → identical scoring contribution.
    s5 = organ._score_candidate({"importance": 5, "topic_set": [], "recency_days": 0}, "t")
    s9 = organ._score_candidate({"importance": 9, "topic_set": [], "recency_days": 0}, "t")
    assert s5 == s9


def test_recency_decay_bounds():
    assert organ._recency_factor(0) == 1.0
    assert organ._recency_factor(90) == 0.0
    assert organ._recency_factor(120) == 0.0
    assert 0.4 < organ._recency_factor(30) < 0.6


def test_topic_relevance_exact_match_fallback():
    # exercises the stdlib keyword fallback (rapidfuzz not required)
    if organ.fuzz is None:
        assert organ._topic_relevance(["pacing"], "pacing") == 1.0
        assert organ._topic_relevance([], "pacing") == 0.0


def test_malformed_candidate_skipped_not_raised():
    cands = [
        {"id": "ok", "content": "fine", "importance": 1, "topic_set": [], "recency_days": 0},
        {"no_id": True},          # missing id/content
        "not a dict",            # wrong type
    ]
    out = organ.decide(_state(candidates=cands), {})["output"]
    assert [b["id"] for b in out["on_demand"]] == ["ok"]


def test_non_dict_input_normalised_to_empty():
    # A non-dict input is normalised to empty state (a valid empty result),
    # not crashed. The 0.0 failsafe is reserved for genuine exceptions.
    res = organ.run_organ("garbage")
    assert res["output"]["always_loaded"] == []
    assert res["output"]["on_demand"] == []
    assert 0.0 <= res["self_metric"]["confidence"] <= 1.0


def test_invalid_max_tokens_falls_back_to_default():
    cands = [{"id": "a", "content": "z" * 4000, "importance": 1, "topic_set": [], "recency_days": 0}]
    # negative / bool / non-int max_tokens -> default 500 -> the 1000-token item is truncated
    out = organ.decide(_state(candidates=cands), {"max_tokens": -5})["output"]
    assert out["on_demand"] == []
    assert out["truncated"] is True


def test_source_passthrough_default_unknown():
    cands = [{"id": "a", "content": "c", "importance": 5, "topic_set": [], "recency_days": 0}]
    out = organ.decide(_state(candidates=cands), {})["output"]
    assert out["always_loaded"][0]["source"] == "unknown"


# --- CLI / contract -----------------------------------------------------------

def _run_cli(payload):
    env = os.environ.copy()
    env["ORGAN_INPUT"] = payload
    r = subprocess.run(["python3", "organ.py"], env=env, capture_output=True, text=True)
    return r


def test_cli_emits_contract_shape():
    r = _run_cli('{"state":{"operator_id":"j","session_topic":"t","candidates":[]}}')
    assert r.returncode == 0
    data = json.loads(r.stdout)
    assert set(data.keys()) == {"output", "rationale", "self_metric"}
    assert 0.0 <= data["self_metric"]["confidence"] <= 1.0


def test_cli_empty_state():
    r = _run_cli('{"state":{}}')
    assert r.returncode == 0
    data = json.loads(r.stdout)
    assert data["output"]["always_loaded"] == []


def test_cli_invalid_json_fails_safe():
    r = _run_cli('{not json')
    assert r.returncode == 1
    data = json.loads(r.stdout)
    assert data["self_metric"]["confidence"] == 0.0
