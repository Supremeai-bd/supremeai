# backend/core/tenant_db.py
"""বাংলা মন্তব্য: Tenant-aware Firestore client with hard-isolated subcollections.

Fixes Applied (Autonomous Architecture Audit):
- 🔴 [CRITICAL] ImportError-এ firestore undefined থেকে NameError হওয়ার রিস্ক fixed
- 🔴 [CRITICAL] try/except ব্লকে fallback `firestore.Client()` কল করার আগে existence check যোগ করা
"""

from __future__ import annotations

from fastapi import HTTPException, status

from core.errors.error_bus import with_error_bus
from core.monitoring.logging_config import logger

# বাংলা মন্তব্য: Safe import with proper fallback — আর undefined NameError হবে না
try:
    from google.cloud import firestore

    _HAS_FIRESTORE = True
except ImportError:
    _HAS_FIRESTORE = False
    firestore = None  # type: ignore[assignment]
    logger.warning("google.cloud.firestore not available — tenant DB will use mock/test mode only")
import sys as _sys

# Dual-namespace self-alias: `core.<mod>` and `<mod>` must be one module object.
_sys.modules.setdefault("database.tenant_db", _sys.modules[__name__])
_sys.modules.setdefault("core.database.tenant_db", _sys.modules[__name__])
_parent_pkg = _sys.modules.get("database") or _sys.modules.get("core.database")
if _parent_pkg is not None:
    _sys.modules.setdefault("database", _parent_pkg)
    _sys.modules.setdefault("core.database", _parent_pkg)



class TenantAwareFirestore:
    """
    Hard-Isolated Multi-tenant Database Client.
    Forces all queries and writes into a specific user's subcollection.
    """

    def __init__(self, tenant_id: str, *, workspace_id: str | None = None):
        if not tenant_id:
            logger.critical("🚨 SECURITY BREACH: Attempted to initialize DB without a tenant_id!")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Database access denied: Missing tenant isolation context.",
            )

        self.tenant_id = tenant_id
        # Workspace is an additional cache partition, never the storage owner.
        self.workspace_id = workspace_id
        # বাংলা (2026-12-06, live golden-eval root cause): Firestore client এখন lazy।
        # production core image-এ google-cloud-firestore নেই, তাই আগে constructor-এই
        # RuntimeError হত — get_tenant_db-নির্ভর প্রতিটি route (যেমন /api/chat/get_completion,
        # যেটা শুধু tenant_id/workspace_id পড়ে) LLM-এ পৌঁছানোর আগেই 500 দিত। এখন client
        # তৈরি হয় প্রথমবার কোনো collection/tenant_root ছোঁয়া হলে — Firestore সত্যিই
        # দরকার এমন route আগের মতোই স্পষ্ট RuntimeError পায় (নীরব mock নয়)।
        self._db_client = None
        self._tenant_root = None

    @property
    def _db(self):
        if self._db_client is None:
            from core.utils.environment import is_test_environment

            if is_test_environment():
                self._db_client = self._create_mock_db()
            else:
                self._db_client = self._resolve_db_client()
        return self._db_client

    @property
    def tenant_root(self):
        """🛡️ হার্ড-আইসোলেটেড রুট রেফারেন্স (lazy)."""
        if self._tenant_root is None:
            self._tenant_root = self._db.collection("tenants").document(self.tenant_id)
        return self._tenant_root

    @staticmethod
    def _create_mock_db():
        class MockQuery:
            """Minimal chainable query surface (order_by/limit/stream) so
            tenant-scoped list endpoints can run in test environments."""

            def order_by(self, *args, **kwargs):
                return self

            def limit(self, *args, **kwargs):
                return self

            def where(self, *args, **kwargs):
                return self

            def stream(self):
                return iter(())

        class MockFirestore:
            def collection(self, *args, **kwargs):
                class MockCol:
                    def document(self, *args, **kwargs):
                        class MockDoc:
                            def get(self, *args, **kwargs):
                                class MockSnap:
                                    exists = False

                                    def to_dict(self):
                                        return {}

                                return MockSnap()

                            def set(self, *args, **kwargs):
                                pass

                            def collection(self, *args, **kwargs):
                                return MockCol()

                        return MockDoc()

                    # Issue #1472: expose query methods so list endpoints can
                    # be exercised in test mode without google-cloud-firestore.
                    def order_by(self, *args, **kwargs):
                        return MockQuery()

                    def limit(self, *args, **kwargs):
                        return MockQuery()

                    def where(self, *args, **kwargs):
                        return MockQuery()

                    def stream(self):
                        return iter(())

                return MockCol()

        return MockFirestore()

    @with_error_bus("_resolve_db_client")
    def _resolve_db_client(self):
        """Try to resolve a Firestore client — handling the case where google.cloud isn't installed."""
        try:
            from core.services.storage.gcp_firestore import get_firestore_client

            client = get_firestore_client()
            if client is not None:
                return client
        except Exception:
            logger.debug("get_firestore_client() failed, falling back to direct firestore.Client()")

        # বাংলা মন্তব্য: firestore module exists কিনা check করে তবেই কল
        if _HAS_FIRESTORE:
            return firestore.Client()  # type: ignore[union-attr]
        # No Firestore available — raise a clear error instead of NameError
        raise RuntimeError(
            "Firestore client not available. Install google-cloud-firestore or run in test environment."
        )

    def collection(self, collection_name: str):
        """ট্যানান্টের নিজস্ব সাব-কালেকশন রিটার্ন করবে"""
        return self.tenant_root.collection(collection_name)

    @property
    def conversations(self):
        """Tenant-scoped ``conversations`` collection (issue #1472).

        Previously the memory routes called ``db.conversations.<mongo-api>``
        which raised AttributeError — 'TenantAwareFirestore' object has no
        attribute 'conversations' — and GET /api/memory/conversations always
        returned 500. The collection is addressed through the same hard
        tenant-isolation path (tenants/<tenant_id>/conversations).
        """
        return self.collection("conversations")

    def get_tenant_profile(self):
        """ট্যানান্টের গ্লোবাল মেটাডাটা রিটার্ন করবে"""
        return self.tenant_root.get().to_dict()
