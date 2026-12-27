"""Offline fixtures only. Run from the source root with an isolated interpreter."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from swarmtrail import receiver as rx


def fresh():
    return "r_" + secrets.token_hex(16)


def row(key, share=True):
    return dict(id="d_" + secrets.token_hex(8), key=key, share=share)


ALLOW = rx.Permissions(True, True, True, True)


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "sample"
        self.folder.mkdir()
        self.source = self.folder / "records.json"
        parent = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, parent)
        self.receiver = rx.Receiver(parent, "sample")
        self.key = "k_" + secrets.token_hex(6)
        self.request = fresh()

    def lookup(self, request=None, scope="sample", key=None, permissions=ALLOW):
        return self.receiver.lookup(request or self.request, scope,
                                    self.key if key is None else key, permissions)

    def last(self):
        return self.receiver.events()[-1]

    def test_minimal_match_is_derived_and_read_only(self):
        shared = row(self.key)
        rows = [row(self.key, False), row("other"), shared, row(self.key)]
        original = json.dumps(rows).encode()
        self.source.write_bytes(original)
        self.source.chmod(0o400)
        result = self.lookup()
        self.assertEqual(asdict(result), dict(request_id=self.request, record_id=shared["id"]))
        self.assertEqual(original, self.source.read_bytes())
        self.assertEqual(list(self.folder.iterdir()), [self.source])
        event = self.last()
        self.assertEqual(event.request_id, self.request)
        self.assertEqual(event.state, "matched")
        self.assertLessEqual(event.started_ns, event.ended_ns)
        self.assertTrue(event.attempt_id)
        self.assertRegex(event.input_tag, r"^[0-9a-f]{64}$")
        for item in [self.key, *(r["id"] for r in rows)]:
            self.assertNotIn(item, repr(event))

    def test_missing_unshared_and_out_of_scope_are_silent(self):
        for rows in ([], [row("other")], [row(self.key, False)]):
            self.source.write_text(json.dumps(rows))
            self.assertIsNone(self.lookup(fresh()))
            self.assertEqual(self.last().state, "no_match")
        self.source.write_text(json.dumps([row(self.key)]))
        with patch.object(rx, "_read") as read:
            for scope in ("other", "../sample", ".", "", None):
                self.assertIsNone(self.lookup(fresh(), scope=scope))
                self.assertEqual(self.last().state, "scope_denied")
                self.assertIsNone(self.last().attempt_id)
            for key in ("*", "../sample", "", "a\x00", "a" * 49, 1):
                self.assertIsNone(self.lookup(fresh(), key=key))
            read.assert_not_called()

    def test_no_import_or_start_without_every_right(self):
        with patch.object(rx, "_read") as read, patch.object(rx.Receiver, "_execute") as run:
            for right in ("receive", "wake", "execute", "read"):
                for value in (False, None, 1, "true"):
                    self.assertIsNone(self.lookup(fresh(), permissions=replace(ALLOW, **{right: value})))
                    self.assertEqual(self.last().state, right + "_denied")
                    self.assertIsNone(self.last().started_ns)
                    self.assertIsNone(self.last().attempt_id)
                    self.assertTrue(self.last().ended_ns)
            self.assertIsNone(self.lookup(fresh(), permissions={"read": True}))
            with self.assertRaisesRegex(ValueError, "^invalid request id$"):
                self.lookup("bad")
            run.assert_not_called()
            read.assert_not_called()

    def test_wake_changes_require_fresh_requests(self):
        self.source.write_text("[]")
        off = rx.Permissions(receive=True)
        with patch.object(rx, "_read", wraps=rx._read) as read:
            for permissions in (off, ALLOW, off, ALLOW):
                request = fresh()
                self.assertIsNone(self.lookup(request, permissions=permissions))
                self.assertIsNone(self.lookup(request))
            self.assertEqual(read.call_count, 2)
        events = self.receiver.events()
        self.assertEqual([e.state for e in events], ["wake_denied", "no_match"] * 2)
        self.assertEqual(len({e.input_tag for e in events}), 4)
        self.assertEqual(len({e.instance_id for e in events}), 1)
        self.assertEqual(len({e.attempt_id for e in events if e.attempt_id}), 2)

    def test_duplicate_during_and_after_execution(self):
        self.source.write_text(json.dumps([row(self.key)]))
        entered, release = threading.Event(), threading.Event()
        original = rx._read

        def slow(*args):
            entered.set()
            if not release.wait(4):
                raise TimeoutError
            return original(*args)

        with patch.object(rx, "_read", side_effect=slow) as read, ThreadPoolExecutor(1) as pool:
            first = pool.submit(self.lookup)
            try:
                self.assertTrue(entered.wait(3))
                started = self.last()
                self.assertTrue(started.attempt_id)
                self.assertIsNone(started.ended_ns)
                self.assertEqual(started.state, "unknown")
                self.assertIsNone(self.lookup())
            finally:
                release.set()
            self.assertIsInstance(first.result(), rx.Match)
            self.assertIsNone(self.lookup())
            self.assertIsNone(self.lookup(key="different"))
            self.assertIsNone(self.lookup(permissions=rx.Permissions()))
            read.assert_called_once()
        self.assertEqual(len(self.receiver.events()), 1)
        self.assertEqual(self.last().attempt_id, started.attempt_id)

    def test_failures_never_mark_completed_or_retry(self):
        self.assertIsNone(self.lookup())
        self.assertEqual(self.last().state, "source_missing")
        self.source.write_text(json.dumps([row(self.key)]))
        self.assertIsNone(self.lookup())
        for error, state in [(PermissionError(), "read_failed"),
                             (RuntimeError(self.key), "execution_failed"),
                             (KeyboardInterrupt(), "unknown")]:
            request = fresh()
            with patch.object(rx, "_read", side_effect=error) as read:
                if isinstance(error, KeyboardInterrupt):
                    with self.assertRaises(KeyboardInterrupt):
                        self.lookup(request)
                else:
                    self.assertIsNone(self.lookup(request))
                self.assertIsNone(self.lookup(request))
                read.assert_called_once()
            self.assertEqual(self.last().state, state)
            self.assertTrue(self.last().attempt_id)
            self.assertTrue(self.last().ended_ns)
            self.assertNotIn(self.key, repr(self.last()))

    def test_entire_import_must_be_valid(self):
        good = row(self.key)
        malformed = [
            b"\xff", b"{", b" " * 65536 + b"[]", b'[{"id":1,"id":2}]',
            *[json.dumps(obj).encode() for obj in (
                {}, [good, None], [good, good], [dict(good, share=1)],
                [dict(good, id="text")], [dict(good, extra=True)], [dict(good, key="*")],
            )],
        ]
        for raw in malformed:
            self.source.write_bytes(raw)
            self.assertIsNone(self.lookup(fresh()))
            self.assertEqual(self.last().state, "invalid_source")

    def test_links_and_special_files_never_read(self):
        alternate = self.root / "alternate"
        alternate.write_text(json.dumps([row(self.key)]))
        with patch.object(rx.os, "fdopen") as stream:
            for create in (lambda: self.source.symlink_to(alternate),
                           lambda: self.source.hardlink_to(alternate),
                           lambda: os.mkfifo(self.source)):
                create()
                self.assertIsNone(self.lookup(fresh()))
                self.assertEqual(self.last().state, "unsafe_source")
                self.source.unlink()
            self.folder.rmdir()
            self.folder.symlink_to(self.root)
            self.assertIsNone(self.lookup(fresh()))
            self.assertEqual(self.last().state, "read_failed")
            stream.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
