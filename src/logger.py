"""Logging setup aligned with text-to-sql-building."""

import logging
import os
from datetime import datetime, timedelta, timezone
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from threading import RLock


SHANGHAI_TZ = timezone(timedelta(hours=8))
_LOCK = RLock()
_CONFIGURED = False


class ShanghaiFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):
        value = datetime.fromtimestamp(record.created, tz=SHANGHAI_TZ)
        if datefmt:
            return value.strftime(datefmt)
        return value.strftime("%Y-%m-%d %H:%M:%S") + f".{int(record.msecs):03d}"


def setup_logging(log_filename: str = "text_to_cypher.log", console: bool = True):
    global _CONFIGURED
    with _LOCK:
        if _CONFIGURED:
            return
        log_dir = Path(os.getenv("LOG_DIR", "log"))
        log_dir.mkdir(parents=True, exist_ok=True)
        formatter = ShanghaiFormatter(
            "%(asctime)s [%(name)s] %(levelname)s: %(message)s"
        )
        root = logging.getLogger()
        root.setLevel(logging.INFO)
        file_handler = TimedRotatingFileHandler(
            filename=log_dir / log_filename,
            when="midnight",
            backupCount=int(os.getenv("LOG_BACKUP_DAYS", "7")),
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
        if console:
            console_handler = logging.StreamHandler()
            console_handler.setFormatter(formatter)
            root.addHandler(console_handler)
        _CONFIGURED = True
