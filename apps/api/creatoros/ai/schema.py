import json
from typing import Any

from pydantic import BaseModel

_DROP = {"title", "default", "examples"}
# Validation-only keywords that not every provider accepts (Anthropic rejects numeric and
# length constraints; Gemini silently ignores some). They are removed from the schema sent
# to the provider, described in words instead, and still enforced locally by Pydantic.
_CONSTRAINTS = (
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "pattern",
    "maxItems",
    "uniqueItems",
    "minProperties",
    "maxProperties",
)


def strict_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Portable JSON Schema for structured output across providers.

    Every property is required and objects forbid extra properties (required by OpenAI
    strict mode and Anthropic). Optional fields stay nullable (`anyOf` with null) rather
    than omittable. Titles/defaults are dropped; constraints become descriptions.
    """

    def fix(node: Any) -> Any:
        if isinstance(node, list):
            return [fix(v) for v in node]
        if not isinstance(node, dict):
            return node
        out = {k: fix(v) for k, v in node.items() if k not in _DROP and k not in _CONSTRAINTS}
        if isinstance(node.get("properties"), dict):  # property names are data, keep them all
            out["properties"] = {k: fix(v) for k, v in node["properties"].items()}
        notes = [f"{k}={json.dumps(node[k])}" for k in _CONSTRAINTS if k in node]
        if isinstance(node.get("minItems"), int) and node["minItems"] > 1:
            notes.append(f"minItems={node['minItems']}")  # Anthropic allows only 0 or 1
            out["minItems"] = 1
        if notes:
            note = "Constraints: " + ", ".join(notes) + "."
            out["description"] = f"{out['description']} {note}" if out.get("description") else note
        if out.get("type") == "object" and "properties" in out:
            out["additionalProperties"] = False
            out["required"] = list(out["properties"].keys())
        return out

    result: dict[str, Any] = fix(model.model_json_schema())
    return result


def schema_instruction(schema: dict[str, Any]) -> str:
    """For providers without native schema enforcement; output is validated afterwards anyway."""
    return (
        "Respond with a single JSON object and nothing else (no prose, no code fences). "
        "It must conform to this JSON Schema:\n" + json.dumps(schema, sort_keys=True)
    )
