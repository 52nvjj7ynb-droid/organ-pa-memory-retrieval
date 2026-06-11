#!/usr/bin/env python3
"""Connection-standard ports check for organ-pa-memory-retrieval.

Asserts three things, all required by the CONNECTORS.md connection standard:

  1. ports.json parses and is structurally valid
     ({"inputs":[{name,type,required}], "outputs":[{name,type}]}).
  2. Every declared port type exists in the type vocabulary (types.json).
     types.json is a VENDORED local copy of the standard JSON-primitive
     vocabulary because the canonical
     ``orchestrator@feat/drift-gate/types.json`` was 404 when this organ was
     authored — see the file's ``_comment`` and the PR notes.
  3. ``decide()`` actually READS every declared input name from ``state`` and
     WRITES EXACTLY the declared output names under ``output`` — verified both
     statically (input names appear as quoted literals in organ.py) and at
     runtime (the output dict keys equal the declared output set on every
     sample, including empty state).

Exits non-zero on any violation so the conformance Action goes RED if the
organ ever drifts from its declared ports.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

_VALID_PRIMITIVE_KINDS = {"string", "integer", "number", "boolean", "object", "array"}


def _fail(msg: str) -> None:
    print(f"::error::{msg}")
    sys.exit(1)


def _load_vocab() -> set:
    p = Path("types.json")
    if not p.exists():
        _fail("types.json (port-type vocabulary) is missing")
    try:
        data = json.loads(p.read_text())
    except json.JSONDecodeError as e:
        _fail(f"types.json is not valid JSON: {e}")
    types = data.get("types")
    if not isinstance(types, dict) or not types:
        _fail("types.json must contain a non-empty 'types' object")
    return set(types.keys())


def _load_ports() -> dict:
    p = Path("ports.json")
    if not p.exists():
        _fail("ports.json is missing — this organ does not declare its ports")
    try:
        data = json.loads(p.read_text())
    except json.JSONDecodeError as e:
        _fail(f"ports.json is not valid JSON: {e}")
    if not isinstance(data, dict):
        _fail("ports.json top-level must be an object")
    for key in ("inputs", "outputs"):
        if not isinstance(data.get(key), list):
            _fail(f"ports.json must have a list under {key!r}")
    return data


def _check_structure(ports: dict, vocab: set) -> None:
    for port in ports["inputs"]:
        if not isinstance(port, dict):
            _fail("each inputs[] entry must be an object")
        if not isinstance(port.get("name"), str) or not port["name"]:
            _fail(f"input port missing a string 'name': {port!r}")
        if port.get("type") not in vocab:
            _fail(f"input port {port.get('name')!r} type {port.get('type')!r} "
                  f"not in vocabulary {sorted(vocab)}")
        if "required" not in port or not isinstance(port["required"], bool):
            _fail(f"input port {port['name']!r} must declare boolean 'required'")
    for port in ports["outputs"]:
        if not isinstance(port, dict):
            _fail("each outputs[] entry must be an object")
        if not isinstance(port.get("name"), str) or not port["name"]:
            _fail(f"output port missing a string 'name': {port!r}")
        if port.get("type") not in vocab:
            _fail(f"output port {port.get('name')!r} type {port.get('type')!r} "
                  f"not in vocabulary {sorted(vocab)}")
    # Defensive: every vendored type name is a recognised JSON primitive kind.
    unknown = vocab - _VALID_PRIMITIVE_KINDS
    if unknown:
        print(f"::warning::vendored types not in the standard primitive set "
              f"(propose upstream): {sorted(unknown)}")


def _check_reads_inputs(ports: dict) -> None:
    src = Path("organ.py").read_text()
    for port in ports["inputs"]:
        name = port["name"]
        # decide() must reference the input name as a quoted literal, e.g.
        # state.get("operator_id").
        if not re.search(r"""['"]%s['"]""" % re.escape(name), src):
            _fail(f"organ.py never reads declared input port {name!r}")


def _run_organ(payload: str) -> dict:
    env = os.environ.copy()
    env["ORGAN_INPUT"] = payload
    result = subprocess.run(
        ["python3", "organ.py"], env=env, capture_output=True, text=True
    )
    if result.returncode != 0:
        _fail(f"organ.py exited {result.returncode} on input {payload!r}: "
              f"{result.stderr}")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as e:
        _fail(f"organ.py emitted invalid JSON on {payload!r}: {e}")


def _check_writes_outputs(ports: dict) -> None:
    declared = {p["name"] for p in ports["outputs"]}
    payloads = ['{"state":{}}']
    for sample in sorted(Path("samples").glob("*.json")):
        payloads.append(sample.read_text())
    for payload in payloads:
        data = _run_organ(payload)
        out = data.get("output")
        if not isinstance(out, dict):
            _fail(f"organ.py output is not an object on {payload[:60]!r}")
        got = set(out.keys())
        if got != declared:
            _fail(f"output keys {sorted(got)} != declared output ports "
                  f"{sorted(declared)} on {payload[:60]!r}")


def main() -> None:
    vocab = _load_vocab()
    ports = _load_ports()
    _check_structure(ports, vocab)
    _check_reads_inputs(ports)
    _check_writes_outputs(ports)
    print("✓ ports.json valid; all types in vocabulary; decide() reads all "
          "declared inputs and writes exactly the declared outputs")


if __name__ == "__main__":
    main()
