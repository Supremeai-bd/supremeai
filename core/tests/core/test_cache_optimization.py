from unittest.mock import AsyncMock, patch

import pytest

from core.cache.redis_manager import (
    IdempotencyUnavailableError,
    acquire_idempotency_lock,
)

# বাংলা মন্তব্য: মডিউল ৩-এর নতুন অপ্টিমাইজেশনগুলো টেস্ট করার জন্য ইউনিট টেস্ট।


@pytest.mark.anyio
async def test_idempotency_lock_fail_closed():
    # Test Redis unavailable with fail_closed=True raises exception
    with patch(
        "core.cache.redis_manager.SecureRedisManager.get_client_async",
        new_callable=AsyncMock,
    ) as mock_get_client:
        mock_get_client.return_value = None
        with pytest.raises(IdempotencyUnavailableError) as exc_info:
            await acquire_idempotency_lock("payment:key", fail_closed=True)
        assert "Idempotency lock unavailable" in str(exc_info.value)

        # Test fail_closed=False passes through
        res = await acquire_idempotency_lock("noncritical:key", fail_closed=False)
        assert res is True
