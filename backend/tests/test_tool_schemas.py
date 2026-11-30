"""Every strict tool schema must be one Anthropic's strict mode accepts.

The Anthropic adapter sends a house tool exactly as written (`translate_schema(..., "anthropic")`
is a deep copy), and strict mode answers a keyword it does not support with a 400 BEFORE the
model runs. Nothing else fails loudly: the caller gets an LLMError, the usage row says failed
with 0 tokens, and the reason is only in the api log. That is how the copilot's
`maxItems: 4` failed every operator draft from the feature's first commit (2026-07) until
2026-11-30, while every other chat call worked.

The list mirrors what the SDK's own `transform_schema` refuses to pass through (anthropic
2.14: it keeps `minItems` only when it is 0 or 1, and moves every other constraint into the
description) and the structured-outputs documentation ("Array `minItems` (only values 0 and 1
supported)"; numerical and string constraints are not supported). A bound the model must honour
goes in the description and is enforced in code after the call.
"""
import importlib
import pkgutil

import pytest

import app.services as services_pkg
from app.services import chat, crm_extract

# Keywords strict mode rejects wherever they appear.
_REJECTED = frozenset({
    "maxItems", "uniqueItems", "contains", "minContains", "maxContains",
    "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
    "minLength", "maxLength",
    "minProperties", "maxProperties", "patternProperties",
})


def _problems(node, path="input_schema") -> list[str]:
    out: list[str] = []
    if isinstance(node, list):
        for i, item in enumerate(node):
            out += _problems(item, f"{path}[{i}]")
        return out
    if not isinstance(node, dict):
        return out
    for key in sorted(_REJECTED & node.keys()):
        out.append(f"{path}.{key}")
    if "minItems" in node and node["minItems"] not in (0, 1):
        out.append(f"{path}.minItems={node['minItems']} (only 0 or 1)")
    for key, value in node.items():
        if key in ("enum", "const", "description", "title"):
            continue
        out += _problems(value, f"{path}.{key}")
    return out


def _strict_tools() -> list[tuple[str, dict]]:
    """Every module-level tool definition under app.services, plus the CRM form's tool, which is
    built per form. Discovered rather than listed, so a new analyser cannot be forgotten."""
    found: dict[str, tuple[str, dict]] = {}
    for info in pkgutil.walk_packages(services_pkg.__path__, prefix="app.services."):
        module = importlib.import_module(info.name)
        for attr, value in vars(module).items():
            if isinstance(value, dict) and "input_schema" in value and "name" in value:
                found.setdefault(f"{value['name']}@{id(value)}",
                                 (f"{info.name}.{attr}", value))
    tool = crm_extract._tool(["a", "b"])
    found["fill_form"] = ("app.services.crm_extract._tool()", tool)
    return sorted((where, t) for where, t in found.values() if t.get("strict"))


_TOOLS = _strict_tools()


def test_the_walk_finds_the_known_tools():
    # A broken discovery would make the check below pass vacuously.
    names = {t["name"] for _, t in _TOOLS}
    assert {"submit_suggestions", "submit_triage", "submit_handoff_summary",
            "submit_analysis", "fill_form", "submit_scores"} <= names


@pytest.mark.parametrize("where,tool", _TOOLS, ids=[w for w, _ in _TOOLS])
def test_a_strict_tool_uses_only_what_strict_mode_accepts(where, tool):
    assert _problems(tool["input_schema"]) == [], (
        f"{where} ({tool['name']}) uses schema keywords Anthropic's strict mode rejects with a "
        f"400. Move the bound into the description and enforce it in code.")


def test_the_checker_catches_the_copilot_bug():
    # The exact shape that broke every operator draft, so the checker itself stays honest.
    bad = {"type": "object", "properties": {"suggestions": {
        "type": "array", "minItems": 1, "maxItems": 4, "items": {"type": "string"}}}}
    assert _problems(bad) == ["input_schema.properties.suggestions.maxItems"]
    assert _problems({"type": "array", "minItems": 2}) == ["input_schema.minItems=2 (only 0 or 1)"]
    # Words inside a description or an enum are text, not schema.
    assert _problems({"type": "string", "description": "maxItems", "enum": ["minimum"]}) == []


def test_drafts_beyond_the_requested_count_are_dropped():
    # With no maxItems the model may return more drafts than asked; code keeps `count`.
    raw = [{"kind": "answer", "text": "One."}, {"kind": "clarify", "text": "Two?"},
           {"kind": "escalate", "text": "Three."}, {"kind": "answer", "text": "Four."},
           {"kind": "answer", "text": "Five."}]
    out = chat._normalize_suggestions(raw, [], 2)
    assert [s["text"] for s in out] == ["One.", "Two?"]
    assert [s["index"] for s in out] == [0, 1]
