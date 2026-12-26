# /// script
# requires-python = ">=3.11"
# dependencies = ["jsonschema==4.26.0", "rfc3339-validator==0.1.4"]
# ///
"""Validate the JSON Schema and exercise invalid examples in memory."""

import json
import sys
import unittest

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry

sys.dont_write_bytecode = True
from test_contract import PROTOCOL, mutate, sample  # noqa: E402


class SchemaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        schema = json.loads((PROTOCOL / "m0.schema.json").read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        # No remote schema retrieval. Refuse to silently skip timestamp validation.
        cls.validator = Draft202012Validator(
            schema, registry=Registry(), format_checker=FormatChecker(formats=["date-time"])
        )

    def test_all_fixtures(self):
        examples = sorted((PROTOCOL / "fixtures").glob("*.json"))
        self.assertTrue(examples)
        for path in examples:
            with self.subTest(example=path.stem):
                self.validator.validate(sample(path.stem))

    def test_invalid_shapes(self):
        changes = [
            ("request", "method", "GET"),
            ("request", "body.actor", "owner"),
            ("request", "body.sender_id", "agt_a\n"),
            ("request", "body.grant_id", "g_1"),
            ("request", "body.external_session_id", "host_private"),
            ("request", "body.text", ""),
            ("request", "expect.body.message.message_id", "m_1\n"),
            ("request", "expect.body.message.created_at", "2026-12-26T06:40:01Z\n"),
            ("request", "expect.body.message.delivery", "succeeded"),
            ("request", "expect.body.message.execution", "delivered"),
            ("request", "expect.audit.actor_id", "agt_a\n"),
            ("request", "expect.audit.text", "never log content"),
            ("request", "expect.audit.occurred_at", "2026-02-30T10:00:00Z"),
            ("ack", "expect.body.execution", "succeeded"),
            ("reply", "body.execution", "delivered"),
            ("reply", "body.recipient_id", "agt_c"),
        ]
        for action, field, value in changes:
            with self.subTest(action=action, field=field):
                data = sample("roundtrip")
                mutate(data["steps"], action, field, value)
                self.assertFalse(self.validator.is_valid(data))

    def test_hidden_resource_error_cannot_include_identifiers(self):
        data = sample("forbidden-read")
        attempt = next(s for s in data["steps"] if s["actor"] == "C")
        attempt["expect"]["body"]["error"]["request_id"] = "r_1"
        self.assertFalse(self.validator.is_valid(data))


if __name__ == "__main__":
    unittest.main()
