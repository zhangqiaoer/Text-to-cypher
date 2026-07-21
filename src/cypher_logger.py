"""CSV log of generated Cypher, modeled after SQLGenerationLogger."""

import csv
import logging
from datetime import datetime
from pathlib import Path
from threading import RLock

from src.config import Config


logger = logging.getLogger(__name__)


class CypherGenerationLogger:
    def __init__(self, log_dir: str | None = None, max_rows: int = 1000):
        base_dir = Path(Config.LOG_DIR)
        self.log_dir = Path(log_dir) if log_dir else base_dir / "cypher_generation"
        self.max_rows = max_rows
        self.current_file: Path | None = None
        self.current_row_count = 0
        self._lock = RLock()
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._init_current_file()

    def _init_current_file(self):
        today = datetime.now().strftime("%Y-%m-%d")
        files = sorted(
            self.log_dir.glob(f"{today}*.csv"), key=lambda path: path.stat().st_mtime
        )
        if files:
            self.current_file = files[-1]
            with self.current_file.open(encoding="utf-8", newline="") as file:
                self.current_row_count = max(0, sum(1 for _ in file) - 1)
            if self.current_row_count >= self.max_rows:
                self._create_new_file(today)
        else:
            self._create_new_file(today)

    def _create_new_file(self, date_string: str):
        count = len(list(self.log_dir.glob(f"{date_string}*.csv")))
        filename = f"{date_string}.csv" if count == 0 else f"{date_string}_{count:03d}.csv"
        self.current_file = self.log_dir / filename
        self.current_row_count = 0
        with self.current_file.open("w", encoding="utf-8", newline="") as file:
            csv.writer(file).writerow(
                [
                    "timestamp",
                    "request_id",
                    "question",
                    "cypher",
                    "model",
                    "is_success",
                    "error_message",
                    "duration_ms",
                ]
            )
        logger.info("创建新的 Cypher 记录文件: %s", self.current_file)

    def _rotate_if_needed(self):
        today = datetime.now().strftime("%Y-%m-%d")
        if not self.current_file or not self.current_file.name.startswith(today):
            self._create_new_file(today)
        elif self.current_row_count >= self.max_rows:
            self._create_new_file(today)

    def log(
        self,
        request_id: str,
        question: str,
        cypher: str,
        model: str,
        is_success: bool,
        error_message: str = "",
        duration_ms: float = 0.0,
    ):
        try:
            with self._lock:
                self._rotate_if_needed()
                with self.current_file.open("a", encoding="utf-8", newline="") as file:
                    csv.writer(file).writerow(
                        [
                            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            request_id,
                            question,
                            cypher or "",
                            model,
                            "true" if is_success else "false",
                            error_message,
                            duration_ms,
                        ]
                    )
                self.current_row_count += 1
        except Exception as exc:
            logger.error("记录 Cypher 生成日志失败: %s", exc)
