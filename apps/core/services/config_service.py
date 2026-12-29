import asyncio
import json
import weakref

try:
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import Session
except ImportError:
    select = AsyncSession = Session = None  # type: ignore

import sys as _sys

from core.models.system_config import SystemConfig
from core.monitoring.logging_config import logger
from core.services.config_errors import UnknownConfigKey
from core.services.config_registry import get_definition, validate_value

# Dual-namespace self-alias: `core.<mod>` and `<mod>` must be one module object.
_sys.modules.setdefault("services.config_service", _sys.modules[__name__])
_sys.modules.setdefault("core.services.config_service", _sys.modules[__name__])
_parent_pkg = _sys.modules.get("services") or _sys.modules.get("core.services")
if _parent_pkg is not None:
    _sys.modules.setdefault("services", _parent_pkg)
    _sys.modules.setdefault("core.services", _parent_pkg)


_MISSING = object()


def _to_json_value(value: object) -> object:
    """Registry may normalize lists to tuples — JSONB wants lists."""
    if isinstance(value, tuple):
        return [_to_json_value(v) for v in value]
    return value


class ConfigService:
    """Resilient L1-L4 configuration service.

    L1 is Redis, L2 is PostgreSQL, L3 is the process-local last-known-good
    snapshot, and L4 is the immutable registry default.
    """

    CACHE_PREFIX = "sys_config:"
    DEFAULT_TTL = 300
    _last_known_good: dict[str, object] = {}

    # A SQLAlchemy AsyncSession cannot execute overlapping operations. Several
    # startup/config-sync paths can legitimately ask for different keys using
    # the same session, so protect only the DB section per session rather than
    # serializing Redis lookups or all sessions globally.
    _db_locks: "weakref.WeakKeyDictionary[AsyncSession, asyncio.Lock]" = weakref.WeakKeyDictionary()

    @classmethod
    def _get_db_lock(cls, db: AsyncSession) -> asyncio.Lock:
        lock = cls._db_locks.get(db)
        if lock is None:
            lock = asyncio.Lock()
            cls._db_locks[db] = lock
        return lock

    @classmethod
    async def get_config(cls, db: AsyncSession, key: str, default: any = None) -> any:
        """Read a config value through the L1-L4 fallback chain."""
        definition = get_definition(key)
        fallback = default if default is not None else (definition.default if definition else None)
        cache_key = f"{cls.CACHE_PREFIX}{key}"
        redis = None

        try:
            from core.optimization.optimized_redis_client import get_redis_client

            redis = await get_redis_client()
            if redis:
                cached_val = await redis.execute_with_retry("get", cache_key)
                if cached_val is not None:
                    try:
                        value = json.loads(cached_val)
                    except json.JSONDecodeError:
                        value = cached_val
                    try:
                        value = validate_value(key, value) if definition else value
                    except (KeyError, ValueError):
                        value = None
                    if value is not None:
                        cls._last_known_good[key] = value
                        return value
        except Exception as e:
            logger.warning(f"Redis cache error when getting config {key}: {e}")

        if db is None:
            return cls._last_known_good.get(key, fallback)

        try:
            async with cls._get_db_lock(db):
                result = await db.execute(
                    select(SystemConfig).where(SystemConfig.key == key, SystemConfig.is_active)
                )
                config = result.scalars().first()
                val = config.value if config is not None else fallback
                if definition and config is not None:
                    val = validate_value(key, val)
            cls._last_known_good[key] = val
            if redis and config is not None:
                try:
                    # বাংলা মন্তব্য: setex deprecated; SET ... EX দিয়ে ক্যাশে লিখি।
                    await redis.execute_with_retry(
                        "set",
                        cache_key,
                        json.dumps(val) if not isinstance(val, str) else val,
                        ex=cls.DEFAULT_TTL,
                    )
                except Exception as e:
                    logger.warning(f"Failed to cache config {key} in Redis: {e}")
            return val
        except (KeyError, ValueError) as e:
            logger.error(f"Invalid config value for {key}: {e}")
            return cls._last_known_good.get(key, fallback)
        except Exception as e:
            logger.error(f"DB error fetching config {key}: {e}")
            return cls._last_known_good.get(key, fallback)

    @classmethod
    def get_config_sync(cls, db: Session, key: str, default: any = None) -> any:
        """Synchronous version for when async is not available, bypasses Redis caching for simplicity."""
        if db is None:
            return default

        try:
            config = (
                db.query(SystemConfig)
                .filter(SystemConfig.key == key, SystemConfig.is_active)
                .first()
            )
            if config is not None:
                return config.value
            return default
        except Exception as e:
            logger.error(f"DB error fetching config sync {key}: {e}")
            return default

    # ------------------------------------------------------------------ writes
    # বাংলা: Phase 0 — আগে ConfigService শুধু পড়তে পারত; লেখার কোনো পথ ছিল না, তাই
    # admin PUT-এর পরেও Redis-এ পুরনো মান ৩০০ সেকেন্ড পর্যন্ত থেকে যেত এবং process-local
    # last-known-good চিরকাল পুরনো থাকত। এখন write = validate → atomic RPC
    # (version bump + config_audit) → invalidate।

    @classmethod
    def validate_for_write(cls, key: str, value: object) -> object:
        """Registry validation, fail closed: unknown keys are rejected."""
        if get_definition(key) is None:
            raise UnknownConfigKey(
                f"Unknown configuration key: {key} — declare it in core/services/config_registry.py"
            )
        return validate_value(key, value)

    @classmethod
    async def invalidate(cls, key: str, new_value: object = _MISSING) -> None:
        """Drop the L1 Redis entry and refresh/drop the L3 snapshot for ``key``.

        Cross-process note: other workers' L3 snapshot is only consulted when
        Redis *and* the DB are unavailable, and their L1 is the same shared
        Redis — so deleting the Redis key is what makes the change visible
        fleet-wide on the next read.
        """
        if new_value is _MISSING:
            cls._last_known_good.pop(key, None)
        else:
            cls._last_known_good[key] = new_value
        # বাংলা: in-process sync reader (control_plane_client snapshot ইত্যাদি) সাথে সাথে
        # বাদ; অন্য worker-এর snapshot TTL (30s) পেরোলে নিজে থেকেই reload হয়।
        try:
            from core.services.config_cache_subscriber import notify_config_changed

            notify_config_changed(key)
        except Exception as e:
            logger.warning(f"In-process config invalidation failed for {key}: {e}")
        try:
            from core.optimization.optimized_redis_client import get_redis_client

            redis = await get_redis_client()
            if redis:
                await redis.execute_with_retry("delete", f"{cls.CACHE_PREFIX}{key}")
        except Exception as e:
            logger.warning(f"Redis invalidation failed for config {key}: {e}")

    @classmethod
    async def set_config(
        cls,
        key: str,
        value: object,
        *,
        actor: str,
        expected_version: int | None = None,
        writer=None,
    ) -> dict:
        """Validate, persist atomically (version bump + audit), then invalidate.

        ``writer`` defaults to ``database.supabase_client.db.set_config``; it must
        accept ``(key, value, category, *, actor, expected_version, description)``
        and raise ``core.services.config_errors`` types on failure.
        """
        validated = cls.validate_for_write(key, value)
        definition = get_definition(key)
        if writer is None:
            from database.supabase_client import db as supabase_db

            writer = supabase_db.set_config
        result = await asyncio.to_thread(
            writer,
            key,
            _to_json_value(validated),
            definition.category,
            actor=actor,
            expected_version=expected_version,
            description=definition.description,
        )
        await cls.invalidate(key, validated)
        return result or {}
