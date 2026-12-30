"""Works out what to test by reading the app's own description of itself.

FastAPI apps (and many others) publish a file called openapi.json that
lists every address the app answers on and what data each one expects.
This module reads that file and builds a sample request for every action
that could change data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import httpx

from .config import Request

# Only these kinds of request change data. GET only reads, so it cannot
# cause the bugs we look for.
CHANGING_METHODS = ("post", "put", "patch", "delete")

# PUT and DELETE are defined by the web standard as safe to repeat.
REPEATABLE_METHODS = ("PUT", "DELETE")

# Words in an address that suggest messages from another service, which
# are often delivered more than once.
REPEATABLE_PATH_WORDS = ("webhook", "callback", "hook", "event", "notify", "notification")

# Field names that exist for the purpose of spotting a repeated message.
REPEATABLE_FIELD_NAMES = (
    "event_id",
    "idempotency_key",
    "request_id",
    "message_id",
    "delivery_id",
    "transaction_id",
)


class DiscoveryError(Exception):
    pass


@dataclass
class Candidate:
    """One action found in the app, with a sample request for it."""

    request: Request
    should_be_repeatable: bool
    why_repeatable: str = ""

    @property
    def name(self) -> str:
        return f"{self.request.method} {self.request.path}"


def fetch_description(base_url: str, path: str = "/openapi.json") -> dict:
    """Download the app's description of itself."""
    url = base_url.rstrip("/") + path
    try:
        response = httpx.get(url, timeout=10.0)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise DiscoveryError(
            f"Could not read the app's description at {url} ({error}). "
            "If the app does not publish one, list the requests in a settings file "
            "and use 'twicecheck run' instead."
        )


# ----------------------------------------------------------------------
# Making sample data
# ----------------------------------------------------------------------


def _resolve(schema: dict, spec: dict) -> dict:
    """Follow a '$ref' pointer to the real definition it points at."""
    seen = 0
    while isinstance(schema, dict) and "$ref" in schema and seen < 20:
        target = spec
        for part in schema["$ref"].lstrip("#/").split("/"):
            target = target.get(part, {})
        schema = target
        seen += 1
    return schema if isinstance(schema, dict) else {}


def sample_value(schema: dict, spec: dict, depth: int = 0):
    """Make up one value that fits the given description."""
    schema = _resolve(schema, spec)

    # Prefer values the app's author already supplied.
    if "example" in schema:
        return schema["example"]
    if schema.get("examples"):
        return schema["examples"][0]
    if "default" in schema and schema["default"] is not None:
        return schema["default"]
    if schema.get("enum"):
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]

    # "one of these" or "any of these": take the first that is not "nothing".
    for key in ("anyOf", "oneOf"):
        if key in schema:
            options = [_resolve(option, spec) for option in schema[key]]
            real = [option for option in options if option.get("type") != "null"]
            return sample_value(real[0] if real else {}, spec, depth + 1)

    # "all of these together": merge the parts.
    if "allOf" in schema:
        merged: dict = {}
        for part in schema["allOf"]:
            value = sample_value(part, spec, depth + 1)
            if isinstance(value, dict):
                merged.update(value)
        return merged

    kind = schema.get("type")
    if isinstance(kind, list):  # e.g. ["string", "null"]
        kind = next((k for k in kind if k != "null"), None)

    if kind == "object" or "properties" in schema:
        if depth > 5:
            return {}
        return {
            name: sample_value(prop, spec, depth + 1)
            for name, prop in schema.get("properties", {}).items()
        }
    if kind == "array":
        if depth > 5:
            return []
        return [sample_value(schema.get("items", {}), spec, depth + 1)]
    if kind == "integer":
        return max(1, int(schema.get("minimum", 1)))
    if kind == "number":
        return float(max(1, schema.get("minimum", 1)))
    if kind == "boolean":
        return True
    if kind == "string":
        style = schema.get("format")
        if style == "email":
            return "user@example.com"
        if style == "uuid":
            return "00000000-0000-4000-8000-000000000001"
        if style == "date-time":
            return "2026-01-01T00:00:00Z"
        if style == "date":
            return "2026-01-01"
        if style in ("uri", "url"):
            return "https://example.com"
        text = "sample"
        return text.ljust(int(schema.get("minLength", 0)), "x")
    return "sample"


# ----------------------------------------------------------------------
# Deciding which actions must be safe to repeat
# ----------------------------------------------------------------------


def _repeatable_reason(method: str, path: str, body, header_names: list[str]) -> str:
    """Return why this action should be safe to repeat, or '' if unknown."""
    if method in REPEATABLE_METHODS:
        return f"{method} requests are meant to be safe to repeat"

    lowered = path.lower()
    for word in REPEATABLE_PATH_WORDS:
        if word in lowered:
            return f"its address contains '{word}'"

    for header in header_names:
        if "idempotency" in header.lower():
            return f"it accepts an '{header}' header"

    if isinstance(body, dict):
        for name in body:
            if name.lower() in REPEATABLE_FIELD_NAMES:
                return f"it has a '{name}' field"
    return ""


# ----------------------------------------------------------------------
# Building the list
# ----------------------------------------------------------------------


def find_candidates(spec: dict, exclude: str | None = None) -> list[Candidate]:
    """Build one sample request for every data-changing action in the app."""
    skip = re.compile(exclude) if exclude else None
    candidates = []

    for path, actions in sorted(spec.get("paths", {}).items()):
        if skip and skip.search(path):
            continue
        shared_params = actions.get("parameters", [])

        for method in CHANGING_METHODS:
            action = actions.get(method)
            if not action:
                continue

            params = [
                _resolve(p, spec) for p in shared_params + action.get("parameters", [])
            ]

            # Fill in the blanks in the address, e.g. /orders/{order_id}.
            filled_path = path
            query = []
            headers = {}
            header_names = []
            for param in params:
                name, where = param.get("name", ""), param.get("in")
                value = sample_value(param.get("schema", {}), spec)
                if where == "path":
                    filled_path = filled_path.replace("{" + name + "}", str(value))
                elif where == "query" and param.get("required"):
                    query.append(f"{name}={value}")
                elif where == "header":
                    header_names.append(name)
                    if param.get("required"):
                        headers[name] = str(value)
            if query:
                filled_path += "?" + "&".join(query)

            # Build the data sent with the request, if it takes any.
            body = None
            content = action.get("requestBody", {}).get("content", {})
            if "application/json" in content:
                body = sample_value(content["application/json"].get("schema", {}), spec)

            reason = _repeatable_reason(method.upper(), path, body, header_names)
            candidates.append(
                Candidate(
                    request=Request(
                        method=method.upper(),
                        path=filled_path,
                        json=body,
                        headers=headers,
                    ),
                    should_be_repeatable=bool(reason),
                    why_repeatable=reason,
                )
            )
    return candidates
