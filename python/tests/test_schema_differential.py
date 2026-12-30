"""JSON Schema side of the shared zod ↔ JSON Schema differential contract (T12-f).

Validates every case in ``schema/differential-cases.json`` with
``jsonschema.Draft202012Validator`` against ``schema/agentplay-v1.schema.json``,
checks that recorded ``jsonSchemaValid`` values never drift from the live
library verdict, and enforces the divergence policy: all JSON Schema ``null``
positions MUST be accepted by zod without a note, and any divergence between
``expectZod`` and ``jsonSchemaValid`` requires a non-empty ``note`` justification.
The viewer half (``viewer/src/core/schemaDifferential.test.ts``) asserts zod's
live verdict equals every case's ``expectZod``.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest

_REPO = Path(__file__).resolve().parents[2]
_SCHEMA_DIR = _REPO / "schema"
if not (_SCHEMA_DIR / "agentplay-v1.schema.json").is_file() or not (_SCHEMA_DIR / "differential-cases.json").is_file():
    pytest.skip("schema/ is only in a repo checkout, not the sdist", allow_module_level=True)

SCHEMA = json.loads((_SCHEMA_DIR / "agentplay-v1.schema.json").read_text(encoding="utf-8"))
DATA = json.loads((_SCHEMA_DIR / "differential-cases.json").read_text(encoding="utf-8"))

_MISSING = object()


def _tokens(pointer: str) -> list[str]:
    if pointer == "":
        return []
    assert pointer.startswith("/"), pointer
    return [t.replace("~1", "/").replace("~0", "~") for t in pointer[1:].split("/")]


def apply_op(doc: dict[str, Any], op: str, pointer: str, value: Any = _MISSING) -> dict[str, Any]:
    out = copy.deepcopy(doc)
    toks = _tokens(pointer)
    assert toks, "cases never target document root"
    parent: Any = out
    for t in toks[:-1]:
        parent = parent[int(t)] if isinstance(parent, list) else parent[t]
    last = toks[-1]
    if op == "remove":
        if isinstance(parent, list):
            parent.pop(int(last))
        else:
            assert last in parent, f"remove missing key {pointer}"
            del parent[last]
    elif op in ("replace", "add"):
        if isinstance(parent, list):
            idx = int(last)
            if op == "add" and idx == len(parent):
                parent.append(value)
            else:
                parent[idx] = value
        else:
            parent[last] = value
    else:
        raise AssertionError(f"unsupported op {op!r}")
    return out


def test_base_and_every_jsonschema_expectation_match_live_validator():
    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    validator = jsonschema.Draft202012Validator(SCHEMA)
    base = DATA["base"]
    assert not list(validator.iter_errors(base)), "base document must be JSON Schema valid"

    for case in DATA["cases"]:
        doc = apply_op(base, case["op"], case["path"], case.get("value", _MISSING))
        errors = list(validator.iter_errors(doc))
        actual = not errors
        assert actual is case["jsonSchemaValid"], (
            f"{case['name']}: jsonschema.is_valid={actual} but file says {case['jsonSchemaValid']}; "
            f"errors={[e.message for e in errors[:3]]}"
        )


def test_divergence_policy_nulls_unconditional_and_notes_justified():
    cases = DATA["cases"]
    names = [c["name"] for c in cases]
    assert len(names) == len(set(names))
    assert sum(1 for c in cases if c["group"] == "nullable") >= 100
    assert sum(1 for c in cases if c["group"] == "positive") >= 4

    for c in cases:
        if c["group"] == "nullable":
            # Every JSON Schema-allowed explicit null MUST be accepted by zod, never excused by a note.
            assert c["jsonSchemaValid"] is True and c["expectZod"] is True, c["name"]
            assert "note" not in c, f"nullable case must not carry divergence note: {c['name']}"
        if c["group"] == "positive":
            assert c["jsonSchemaValid"] is True and c["expectZod"] is True, c["name"]

        if c["expectZod"] == c["jsonSchemaValid"]:
            assert "note" not in c, f"stale note on parity case {c['name']}"
        else:
            assert isinstance(c.get("note"), str) and len(c["note"]) >= 30, f"divergence without justification: {c['name']}"
