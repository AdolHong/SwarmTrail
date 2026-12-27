"""Run with unittest discovery against the installed address module."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from swarmtrail import address


class Business:
    def __init__(self):
        self.identity = dict(role="a", address="origin@local", agent_id="agt_source",
                             device_id="source", target="desk@local", recipient_id="agt_target",
                             recipient_device_id="desk", grant_id="g_first", scope="sample",
                             generation=1, online=True)
        self.reply = dict(address="desk@local", agent_id="agt_target", device_id="desk",
                          generation=1, online=True, grant=dict(active=True, sender_id="agt_source",
                          recipient_id="agt_target", grant_id="g_first"))
        self.reads = self.submits = 0
        self.failure = None

    def call(self, op, **fields):
        if op == "resolve":
            self.reads += 1
            if self.failure:
                raise self.failure
            return deepcopy(self.reply)
        if op == "submit":
            self.submits += 1
            raise TimeoutError
        raise AssertionError("unexpected operation")


class AddressTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.client = Business()
        self.target = self.client.identity["target"]
        self.prompts = []
        self.fields = dict(recipient_id="agt_target", expected_grant_id="g_first",
                           payload={"scope": "sample"})

    def yes(self, value):
        self.prompts.append(value)
        return True

    def check(self, confirm=None):
        return address.check(self.home, self.client, self.target, confirm=confirm)

    def stopped(self, code, operation, *args, **kwargs):
        with self.assertRaises(address.AddressError) as caught:
            operation(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.client.submits, 0)
        return str(caught.exception)

    def test_first_check_only_displays_approved_address_and_requires_true(self):
        self.stopped("confirmation_required", self.check)
        self.stopped("confirmation_required", self.check, lambda value: 1)
        self.assertEqual(self.check(self.yes), self.target)
        self.client.identity["generation"] += 1
        self.client.reply["generation"] += 1
        self.assertEqual(self.check(self.yes), self.target)
        self.assertEqual(self.prompts, [self.target])
        self.assertEqual((self.home / ".recipient/pin").stat().st_size, 32)

    def test_unknown_inverse_missing_and_revoked_are_indistinguishable(self):
        errors = {self.stopped("not_authorized", address.check, self.home, self.client,
                               "unknown@local", confirm=self.yes)}
        self.assertEqual(self.client.reads, 0)
        self.client.failure = RuntimeError(self.target)
        errors.add(self.stopped("not_authorized", self.check, self.yes))
        self.client.failure = None
        for grant in (None, {}, dict(self.client.reply["grant"], active=False),
                      dict(self.client.reply["grant"], sender_id="agt_target",
                           recipient_id="agt_source")):
            self.client.reply["grant"] = grant
            errors.add(self.stopped("not_authorized", self.check, self.yes))
        self.assertEqual(len(errors), 1)
        self.assertNotIn(self.target, errors.pop())
        self.assertEqual(self.prompts, [])

    def test_incomplete_or_wrong_approval_never_prompts(self):
        original = self.client.identity.copy()
        for key in original:
            self.client.identity = original.copy()
            del self.client.identity[key]
            self.stopped("not_authorized", self.check, self.yes)
        self.client.identity = dict(original, role="b")
        self.stopped("not_authorized", self.check, self.yes)
        self.client.identity = dict(original, recipient_device_id="changed")
        self.stopped("target_changed", self.check, self.yes)
        self.assertFalse(self.prompts)

    def test_cannot_confirm_through_a_change(self):
        def race(value):
            self.client.reply["device_id"] = "changed"
            return True
        self.stopped("target_changed", self.check, race)
        self.assertFalse(list(self.home.iterdir()))

    def test_matching_new_approval_and_resolve_cannot_overwrite_original(self):
        self.check(self.yes)
        for key, value in (("recipient_device_id", "changed"), ("recipient_id", "agt_new"),
                           ("grant_id", "g_new"), ("agent_id", "agt_another"),
                           ("device_id", "other"), ("scope", "other")):
            self.client = Business()
            self.client.identity[key] = value
            peer = self.client.reply
            if key == "recipient_device_id":
                peer["device_id"] = value
            elif key == "recipient_id":
                peer["agent_id"] = peer["grant"]["recipient_id"] = value
            elif key == "grant_id":
                peer["grant"]["grant_id"] = value
            elif key == "agent_id":
                peer["grant"]["sender_id"] = value
            self.stopped("target_changed", self.check, self.yes)
        self.assertEqual(self.prompts, [self.target])

    def test_unusable_storage_never_prompts_for_replacement(self):
        self.check(self.yes)
        pin = self.home / ".recipient/pin"
        pin.chmod(0o644)
        self.stopped("unavailable", self.check, self.yes)
        pin.unlink()
        self.stopped("unavailable", self.check, self.yes)
        pin.symlink_to("absent")
        self.stopped("unavailable", self.check, self.yes)
        self.assertEqual(self.prompts, [self.target])

    def test_submit_checks_final_resolve_and_rejects_replacement(self):
        self.check(self.yes)
        client = address.guard(self.home, self.client, self.target)
        client.call("resolve", address=self.target)
        for change in (dict(recipient_id="agt_other"), dict(expected_grant_id="g_new"),
                       dict(payload={"scope": "other"})):
            self.stopped("target_changed", client.call, "submit", **(self.fields | change))
        self.stopped("not_authorized", client.call, "request")
        self.client.reply["online"] = False
        self.stopped("unavailable", client.call, "submit", **self.fields)
        self.client.reply.update(online=True, device_id="other")
        self.stopped("target_changed", client.call, "submit", **self.fields)

    def test_submit_unknown_is_not_retried_or_reported_as_denied(self):
        self.check(self.yes)
        client = address.guard(self.home, self.client, self.target)
        with self.assertRaises(TimeoutError):
            client.call("submit", **self.fields)
        self.assertEqual(self.client.submits, 1)
