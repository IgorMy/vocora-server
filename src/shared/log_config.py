import logging

from src.shared.config import settings


def configure_logging() -> None:
    logging.basicConfig(level=settings.log_level)
    logging.getLogger().setLevel(settings.log_level)
