"""Log records as Cloud Logging reads a container's output on Cloud Run."""

from __future__ import annotations

import json
import logging


class CloudLoggingFormatter(logging.Formatter):
    """One JSON object per line: the level as `severity`, so alerts can select by it, and a
    traceback inside the message instead of spread over lines of its own."""

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if record.exc_info:
            message = f"{message}\n{self.formatException(record.exc_info)}"
        entry = {"severity": record.levelname, "message": message, "logger": record.name}
        return json.dumps(entry, ensure_ascii=False)
