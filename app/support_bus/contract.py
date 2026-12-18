"""Validate support bus events against the shared contract.

The schema is vendored from sf-workspace/contracts/support-events by sync.py.
Edit the canonical copy there, never app/contracts/support-events.schema.json.
"""

from __future__ import annotations

import copy
import json
from functools import cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

SCHEMA_PATH = (
    Path(__file__).resolve().parent.parent
    / "contracts"
    / ("support-events.schema.json")
)


def load_contract() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _close_objects(node: Any) -> Any:
    """Reject fields the contract does not list, in every nested object."""
    if isinstance(node, list):
        return [_close_objects(item) for item in node]
    if not isinstance(node, dict):
        return node
    closed = {key: _close_objects(value) for key, value in node.items()}
    if isinstance(node.get("properties"), dict) and "additionalProperties" not in node:
        closed["additionalProperties"] = False
    return closed


@cache
def _validator(strict: bool) -> Draft202012Validator:
    schema = load_contract()
    if strict:
        # The root lists only v and event_type, so it stays open; each event's
        # own fields are checked by its definition.
        schema = copy.deepcopy(schema)
        schema["$defs"] = _close_objects(schema["$defs"])
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def contract_errors(event: object, *, strict: bool = False) -> list[str]:
    """Contract violations for one event; empty when it conforms.

    Runtime callers leave strict off so either side can deploy first when a
    field is added. Tests use strict so a producer cannot add or rename a field
    without changing the contract.
    """
    errors = sorted(
        _validator(strict).iter_errors(event),
        key=lambda error: [str(part) for part in error.path],
    )
    messages = (
        f"/{'/'.join(str(part) for part in error.absolute_path)} {error.message}"
        for error in errors
    )
    # The root and an event definition can report the same missing field.
    return list(dict.fromkeys(messages))
