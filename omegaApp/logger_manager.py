"""Shared logging configuration used by Flask and the CLI worker."""

import json
import logging
import logging.config
from pathlib import Path


class LoggerManager:
    log_file = "logs/agent.log"
    _configured = False
    _instance = None

    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self, config_file=None):
        if config_file and not self._configured:
            path = Path(__file__).with_name("config") / config_file
            config = json.loads(path.read_text(encoding="utf-8"))
            for handler in config["handlers"].values():
                if "filename" in handler:
                    Path(handler["filename"]).parent.mkdir(parents=True, exist_ok=True)
            logging.config.dictConfig(config)
            self.log_file = config["handlers"]["file"]["filename"]
            self._configured = True

    def get_logger(self):
        return logging.getLogger("agent")
