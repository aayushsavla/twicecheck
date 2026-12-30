"""Tests for reading an app's description and building sample requests."""

from twicecheck.discover import find_candidates, sample_value

SPEC = {
    "paths": {
        "/webhooks/payment": {
            "post": {
                "requestBody": {
                    "content": {
                        "application/json": {
                            "schema": {"$ref": "#/components/schemas/PaymentEvent"}
                        }
                    }
                }
            }
        },
        "/tickets/buy": {
            "post": {
                "requestBody": {
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "properties": {"customer": {"type": "string"}},
                            }
                        }
                    }
                }
            }
        },
        "/orders/{order_id}": {
            "get": {},
            "delete": {
                "parameters": [
                    {"name": "order_id", "in": "path", "schema": {"type": "integer"}}
                ]
            },
        },
        "/health": {"get": {}},
    },
    "components": {
        "schemas": {
            "PaymentEvent": {
                "type": "object",
                "properties": {
                    "event_id": {"type": "string"},
                    "amount": {"type": "integer"},
                    "note": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                },
            }
        }
    },
}


def by_name(candidates):
    return {candidate.name: candidate for candidate in candidates}


def test_only_data_changing_actions_are_found():
    names = set(by_name(find_candidates(SPEC)))
    assert names == {"POST /webhooks/payment", "POST /tickets/buy", "DELETE /orders/1"}


def test_sample_data_follows_the_description():
    payment = by_name(find_candidates(SPEC))["POST /webhooks/payment"]
    assert payment.request.json == {"event_id": "sample", "amount": 1, "note": "sample"}


def test_address_blanks_are_filled_in():
    delete = by_name(find_candidates(SPEC))["DELETE /orders/1"]
    assert delete.request.path == "/orders/1"
    assert delete.request.json is None


def test_webhook_is_expected_to_be_repeatable():
    payment = by_name(find_candidates(SPEC))["POST /webhooks/payment"]
    assert payment.should_be_repeatable
    assert "webhook" in payment.why_repeatable


def test_delete_is_expected_to_be_repeatable():
    delete = by_name(find_candidates(SPEC))["DELETE /orders/1"]
    assert delete.should_be_repeatable


def test_plain_action_is_not_assumed_repeatable():
    buy = by_name(find_candidates(SPEC))["POST /tickets/buy"]
    assert not buy.should_be_repeatable


def test_exclude_pattern_skips_addresses():
    names = set(by_name(find_candidates(SPEC, exclude="^/tickets")))
    assert "POST /tickets/buy" not in names


def test_author_examples_and_formats_are_used():
    assert sample_value({"type": "string", "example": "evt_123"}, {}) == "evt_123"
    assert sample_value({"type": "string", "format": "email"}, {}) == "user@example.com"
    assert sample_value({"type": "string", "enum": ["card", "cash"]}, {}) == "card"
    assert sample_value({"type": "array", "items": {"type": "integer"}}, {}) == [1]
    assert sample_value({"type": "integer", "minimum": 5}, {}) == 5
