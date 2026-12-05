"""The tenant model is the point of the app, so validation gets the most tests."""

import pytest

from daybook.tenants import ValidationError, normalise_fields, primary_key_for, validate_meta

FIELDS = [
    {"key": "project", "type": "select", "label": "project", "options": ["courtroom", "prr"], "required": False},
    {"key": "status", "type": "select", "label": "status", "options": ["done", "wip"], "required": False},
    {"key": "effort", "type": "number", "label": "effort", "options": [], "required": False},
]


def test_accepts_valid_values():
    assert validate_meta(FIELDS, {"project": "courtroom", "status": "done"}) == {
        "project": "courtroom", "status": "done"
    }


def test_rejects_value_outside_options():
    with pytest.raises(ValidationError, match="status must be one of"):
        validate_meta(FIELDS, {"status": "shipped"})


def test_rejects_field_belonging_to_another_tenant():
    with pytest.raises(ValidationError, match="unknown field"):
        validate_meta(FIELDS, {"mood": "great"})


def test_coerces_numbers_and_rejects_junk():
    assert validate_meta(FIELDS, {"effort": "3"}) == {"effort": 3}
    with pytest.raises(ValidationError, match="effort must be a number"):
        validate_meta(FIELDS, {"effort": "heavy"})


def test_required_field_is_enforced():
    required = [{"key": "project", "type": "text", "label": "p", "options": [], "required": True}]
    with pytest.raises(ValidationError, match="project is required"):
        validate_meta(required, {})


def test_blank_values_are_dropped_not_stored():
    assert validate_meta(FIELDS, {"project": "", "status": "wip"}) == {"status": "wip"}


def test_select_with_no_options_accepts_free_text():
    open_field = [{"key": "topic", "type": "select", "label": "t", "options": [], "required": False}]
    assert validate_meta(open_field, {"topic": "anything"}) == {"topic": "anything"}


def test_normalise_rejects_duplicate_keys():
    with pytest.raises(ValidationError, match="duplicate field key"):
        normalise_fields([{"key": "a"}, {"key": "a"}])


def test_normalise_rejects_unknown_type():
    with pytest.raises(ValidationError, match="unknown field type"):
        normalise_fields([{"key": "a", "type": "colour"}])


def test_primary_key_prefers_hint_then_first_select():
    assert primary_key_for("work", FIELDS) == "project"
    assert primary_key_for("unknown-tenant", FIELDS) == "project"
