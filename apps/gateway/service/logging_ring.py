"""বাংলা মন্তব্য: gateway LiveLogs-এর thread-safe ring buffer।"""

from __future__ import annotations

import logging
import os
import sys
from collections import deque
from datetime import datetime, timezone
from typing import Optional


class RingBufferLogHandler(logging.Handler):
    """In-memory ring buffer for recent gateway log records."""

    def __init__(self, maxlen: int = 1000):
        super().__init__()
        self.buffer: deque = deque(maxlen=maxlen)
        self.subscribers: set = set()
        # বাংলা মন্তব্য: shutdown-এ os None হলেও bound urandom-এর উপর নির্ভর করবে।
        self._urandom = os.urandom

    def emit(self, record: logging.LogRecord):
        try:
            msg = self.format(record)
            entry = {
                "id": f"log-{int(record.created * 1000)}-{self._urandom(2).hex()}",
                "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
                "time": record.created,
                "level": record.levelname,
                "name": record.name,
                "message": msg,
            }
            self.buffer.append(entry)
            if self.subscribers:
                for queue in list(self.subscribers):
                    try:
                        queue.put_nowait(entry)
                    except Exception:
                        self.subscribers.discard(queue)
        except Exception:
            # বাংলা মন্তব্য: finalizing হলে handleError পুনরাবৃত্ত exception এড়াবে।
            if not sys.is_finalizing():
                self.handleError(record)

    def get_logs(self, limit: int = 100, level: Optional[str] = None, search: Optional[str] = None) -> list:
        items = list(self.buffer)
        if level:
            items = [item for item in items if item["level"].upper() == level.upper()]
        if search:
            search = search.lower()
            items = [
                item
                for item in items
                if search in item["message"].lower() or search in item["name"].lower()
            ]
        return items[-limit:]
