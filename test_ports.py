"""Tests for the connection-standard ports layer (ports.json + check_ports.py)."""

import json
import os
import subprocess
from pathlib import Path

import organ


def _run_cli(payload):
    env = os.environ.copy()
    env["ORGAN_INPUT"] = payload
    return subprocess.run(["python3", "organ.py"], env=env, capture_output=True, text=True)


def test_ports_json_parses_and_is_structured():
    ports = json.loads(Path("ports.json").read_text())
    assert isinstance(ports["inputs"], list) and ports["inputs"]
    assert isinstance(ports["outputs"], list) and ports["outputs"]
    for p in ports["inputs"]:
        assert isinstance(p["name"], str) and p["name"]
        assert isinstance(p["type"], str)
        assert isinstance(p["required"], bool)
    for p in ports["outputs"]:
        assert isinstance(p["name"], str) and p["name"]
        assert isinstance(p["type"], str)


def test_every_port_type_in_vocabulary():
    vocab = set(json.loads(Path("types.json").read_text())["types"].keys())
    ports = json.loads(Path("ports.json").read_text())
    for p in ports["inputs"] + ports["outputs"]:
        assert p["type"] in vocab, p


def test_declared_inputs_match_state_keys_decide_reads():
    # The declared input ports are exactly the state keys decide() consumes.
    declared = {p["name"] for p in json.loads(Path("ports.json").read_text())["inputs"]}
    assert declared == {"operator_id", "session_topic", "candidates"}
    src = Path("organ.py").read_text()
    for name in declared:
        assert f'"{name}"' in src or f"'{name}'" in src


def test_output_keys_exactly_declared_outputs_on_all_samples():
    declared = {p["name"] for p in json.loads(Path("ports.json").read_text())["outputs"]}
    payloads = ['{"state":{}}'] + [s.read_text() for s in Path("samples").glob("*.json")]
    for payload in payloads:
        r = _run_cli(payload)
        assert r.returncode == 0, payload
        out = json.loads(r.stdout)["output"]
        assert set(out.keys()) == declared, payload


def test_check_ports_script_passes():
    r = subprocess.run(["python3", "check_ports.py"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
