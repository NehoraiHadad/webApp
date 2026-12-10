"""Logging for the web service and worker processes."""

import json
import logging
import logging.config
import os
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from time import gmtime

from flask import g, has_request_context


class DiagnosticFormatter(logging.Formatter):
    converter = gmtime

    def format(self, record):
        text = super().format(record)
        if has_request_context() and (request_id := getattr(g, "request_id", None)):
            top, separator, continuation = text.partition("\n")
            return f"{top} [request={request_id}]{separator}{continuation}"
        return text


class ProcessLogHandler(logging.Handler):
    """Write independent files so processes never rotate the same file."""

    def __init__(self, filename):
        super().__init__()
        self.filename = Path(filename)
        self._pid = None
        self._writer = None

    def emit(self, record):
        try:
            pid = os.getpid()
            if self._pid != pid:
                if self._writer is not None:
                    self._writer.close()
                filename = self.filename.with_name(
                    f"{self.filename.stem}.{pid}{self.filename.suffix}"
                )
                self._writer = TimedRotatingFileHandler(
                    filename,
                    when="midnight",
                    backupCount=30,
                    encoding="utf-8",
                    delay=True,
                    utc=True,
                )
                self._pid = pid
            self._writer.setFormatter(self.formatter)
            self._writer.emit(record)
        except Exception:
            self.handleError(record)

    def close(self):
        if self._writer is not None:
            self._writer.close()
            self._writer = None
            self._pid = None
        super().close()


class LoggerManager:
    log_file = "logs/agent.log"
    _configured = False
    _instance = None

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self, config_file=None, log_file=None):
        if config_file and not self._configured:
            path = Path(__file__).with_name("config") / config_file
            config = json.loads(path.read_text(encoding="utf-8"))
            self.log_file = log_file or config["handlers"]["file"]["filename"]
            Path(self.log_file).parent.mkdir(parents=True, exist_ok=True)
            config["handlers"]["file"]["filename"] = str(self.log_file)
            logging.config.dictConfig(config)
            self._configured = True

    def get_logger(self):
        return logging.getLogger("agent")
