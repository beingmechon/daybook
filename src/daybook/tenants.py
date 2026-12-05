"""Tenant definitions and per-tenant field validation.

A tenant owns the *shape* of its entries. ``validate_meta`` is what makes a
tenant more than a tag: an entry logged to Work is rejected if its status is
not one of Work's own options, and Health's fields are meaningless there.
"""

from __future__ import annotations

from typing import Any

FieldType = str  # "text" | "number" | "select"


class ValidationError(ValueError):
    """Raised when submitted field values do not match a tenant's schema."""


STARTER_TENANTS: list[dict[str, Any]] = [
    {
        "slug": "work",
        "name": "Work",
        "color": "#2F5FD8",
        "prompt": "What did you ship, break, or unblock?",
        "fields": [
            {"key": "project", "type": "select", "label": "project", "options": [], "required": False},
            {"key": "status", "type": "select", "label": "status",
             "options": ["done", "wip", "blocked"], "required": False},
        ],
    },
    {
        "slug": "personal",
        "name": "Personal",
        "color": "#C2622D",
        "prompt": "How was the day, honestly?",
        "fields": [
            {"key": "mood", "type": "select", "label": "mood",
             "options": ["great", "good", "flat", "tired", "rough"], "required": False},
            {"key": "tag", "type": "text", "label": "tag", "options": [], "required": False},
        ],
    },
    {
        "slug": "health",
        "name": "Health",
        "color": "#1F7A5C",
        "prompt": "Movement, sleep, food, energy.",
        "fields": [
            {"key": "kind", "type": "select", "label": "kind",
             "options": ["run", "gym", "walk", "ride", "sleep", "food"], "required": False},
        ],
    },
    {
        "slug": "learning",
        "name": "Learning",
        "color": "#7B4BA8",
        "prompt": "What did you learn? What clicked?",
        "fields": [
            {"key": "topic", "type": "select", "label": "topic", "options": [], "required": False},
            {"key": "review", "type": "select", "label": "review",
             "options": ["1d", "3d", "7d", "14d", "30d", "60d", "90d"], "required": False},
        ],
    },
]

#: Field key each tenant groups its statistics by, when not otherwise set.
PRIMARY_KEY_HINTS = {"work": "project", "learning": "topic", "health": "kind", "personal": "tag"}


def normalise_fields(fields: Any) -> list[dict[str, Any]]:
    """Coerce a submitted field schema into the canonical shape."""
    if not isinstance(fields, list):
        raise ValidationError("fields must be a list")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in fields:
        if not isinstance(raw, dict):
            raise ValidationError("each field must be an object")
        key = str(raw.get("key", "")).strip()
        if not key:
            raise ValidationError("every field needs a key")
        if key in seen:
            raise ValidationError(f"duplicate field key: {key}")
        seen.add(key)
        ftype = raw.get("type", "text")
        if ftype not in ("text", "number", "select"):
            raise ValidationError(f"unknown field type for {key}: {ftype}")
        options = raw.get("options") or []
        if not isinstance(options, list):
            raise ValidationError(f"options for {key} must be a list")
        out.append({
            "key": key,
            "type": ftype,
            "label": str(raw.get("label") or key),
            "options": [str(o) for o in options],
            "required": bool(raw.get("required", False)),
        })
    return out


def validate_meta(fields: list[dict[str, Any]], meta: dict[str, Any]) -> dict[str, Any]:
    """Check ``meta`` against a tenant's field schema and return it cleaned.

    Unknown keys are rejected rather than silently dropped -- a typo in a field
    name should be loud, not quietly lose data.
    """
    if not isinstance(meta, dict):
        raise ValidationError("meta must be an object")

    by_key = {f["key"]: f for f in fields}
    unknown = set(meta) - set(by_key)
    if unknown:
        allowed = ", ".join(sorted(by_key)) or "none"
        raise ValidationError(
            f"unknown field(s) for this tenant: {', '.join(sorted(unknown))} (allowed: {allowed})"
        )

    cleaned: dict[str, Any] = {}
    for key, field in by_key.items():
        if key not in meta or meta[key] in (None, ""):
            if field["required"]:
                raise ValidationError(f"{key} is required for this tenant")
            continue
        value = meta[key]
        if field["type"] == "number":
            try:
                value = int(value)
            except (TypeError, ValueError) as exc:
                raise ValidationError(f"{key} must be a number") from exc
        else:
            value = str(value).strip()
            # An empty option list means "free text, but remember what I used"
            # so the UI can offer past values without rejecting new ones.
            if field["type"] == "select" and field["options"] and value not in field["options"]:
                raise ValidationError(
                    f"{key} must be one of: {', '.join(field['options'])}"
                )
        cleaned[key] = value
    return cleaned


def primary_key_for(slug: str, fields: list[dict[str, Any]]) -> str | None:
    """Pick the field a tenant's stats should group by."""
    hinted = PRIMARY_KEY_HINTS.get(slug)
    keys = [f["key"] for f in fields]
    if hinted and hinted in keys:
        return hinted
    for field in fields:
        if field["type"] == "select":
            return field["key"]
    return keys[0] if keys else None
