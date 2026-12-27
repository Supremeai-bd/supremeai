"""Telemetry consent/redaction + schema catalog/migrations + attachments-এর test।"""
import tempfile
import unittest
from pathlib import Path

from core.observability.telemetry_redaction import (
    ConsentManager,
    InMemoryTransport,
    TelemetryPipeline,
    redact_text,
)
from core.storage.attachments import FileAttachmentStore, IntegrityError
from core.storage.schema_catalog import SchemaCatalog, SchemaError, SchemaVersion


class TestTelemetry(unittest.TestCase):
    def test_redact_secret_patterns(self):
        out = redact_text("key sk-abcdefgh12345678 আর email user@example.com ip 192.168.0.1 token=abc123")
        self.assertNotIn("sk-abcdefgh", out)
        self.assertNotIn("user@example.com", out)
        self.assertNotIn("192.168.0.1", out)
        self.assertIn("REDACTED", out)

    def test_no_consent_drops_event(self):
        tr = InMemoryTransport()
        pipe = TelemetryPipeline(ConsentManager(opt_in=False), tr)
        self.assertFalse(pipe.emit("turn.done", {"n": 1}))
        self.assertEqual(tr.events, [])
        self.assertEqual(pipe.dropped_count, 1)

    def test_consent_allows_but_redaction_seam_scrubs(self):
        tr = InMemoryTransport()
        pipe = TelemetryPipeline(ConsentManager(opt_in=True), tr)
        ok = pipe.emit("chat.fail", {"error": "key sk-secretsecret999 failed", "nested": {"mail": "a@b.com"}})
        self.assertTrue(ok)
        sent = tr.events[0].properties
        self.assertNotIn("sk-secretsecret", str(sent))
        self.assertNotIn("a@b.com", str(sent))

    def test_category_opt_out(self):
        consent = ConsentManager(opt_in=True)
        consent.set_category("diagnostics", False)
        pipe = TelemetryPipeline(consent, InMemoryTransport())
        self.assertFalse(pipe.emit("x", {}, category="diagnostics"))
        self.assertTrue(pipe.emit("x", {}, category="usage"))


def build_catalog():
    cat = SchemaCatalog("agent_session_event")
    cat.register(SchemaVersion(1, {"id": "str", "state": "str"}))
    cat.register(SchemaVersion(2, {"id": "str", "state": "str", "goal": "str"}))
    cat.register_migration(1, 2, lambda p: {**p, "goal": ""}, "goal field যোগ")
    return cat


class TestSchemaCatalog(unittest.TestCase):
    def test_validate_ok_and_errors(self):
        cat = build_catalog()
        self.assertEqual(cat.validate({"id": "1", "state": "Idle"}, 1), [])
        errs = cat.validate({"id": "1"}, 1)
        self.assertTrue(any("state" in e for e in errs))

    def test_unknown_version_fail_closed(self):
        cat = build_catalog()
        errs = cat.validate({"id": "1"}, 99)
        self.assertTrue(errs)

    def test_migration_v1_to_v2(self):
        cat = build_catalog()
        out = cat.migrate({"id": "1", "state": "Idle"}, from_version=1)
        self.assertEqual(out, {"id": "1", "state": "Idle", "goal": ""})

    def test_missing_migration_path_rejected(self):
        cat = SchemaCatalog("orphan")
        cat.register(SchemaVersion(1, {"a": "str"}))
        cat.register(SchemaVersion(2, {"a": "str", "b": "str"}))
        with self.assertRaises(SchemaError):
            cat.migrate({"a": "x"}, from_version=1)

    def test_breaking_change_detection_added_field_not_breaking(self):
        cat = build_catalog()
        self.assertEqual(cat.breaking_changes(1, 2), [])  # শুধু যোগ = non-breaking
        cat2 = SchemaCatalog("shrinking")
        cat2.register(SchemaVersion(1, {"a": "str", "b": "int"}))
        cat2.register(SchemaVersion(2, {"a": "str"}))
        br = cat2.breaking_changes(1, 2)
        self.assertTrue(any("b" in x for x in br))


class TestAttachments(unittest.TestCase):
    def test_put_get_roundtrip_and_dedup(self):
        with tempfile.TemporaryDirectory() as td:
            store = FileAttachmentStore(Path(td) / "att")
            m1 = store.put(b"hello attachment", "text/plain")
            m2 = store.put(b"hello attachment", "text/plain")
            self.assertEqual(m1.attachment_id, m2.attachment_id)
            self.assertTrue(m2.deduplicated)
            self.assertEqual(store.get(m1.attachment_id), b"hello attachment")
            self.assertEqual(store.meta(m1.attachment_id)["mime_type"], "text/plain")

    def test_distinct_content_distinct_id(self):
        with tempfile.TemporaryDirectory() as td:
            store = FileAttachmentStore(Path(td) / "att")
            a = store.put(b"one")
            b = store.put(b"two")
            self.assertNotEqual(a.attachment_id, b.attachment_id)

    def test_corruption_detected(self):
        with tempfile.TemporaryDirectory() as td:
            store = FileAttachmentStore(Path(td) / "att")
            m = store.put(b"original")
            blob = store.root / "blobs" / m.attachment_id[:2] / m.attachment_id
            blob.write_bytes(b"tampered!")
            with self.assertRaises(IntegrityError):
                store.get(m.attachment_id)

    def test_missing_attachment_raises(self):
        with tempfile.TemporaryDirectory() as td:
            store = FileAttachmentStore(Path(td) / "att")
            with self.assertRaises(FileNotFoundError):
                store.get("0" * 64)


if __name__ == "__main__":
    unittest.main()
