"""
Structured logging utilities for bakery backoffice.

Provides enhanced logging with context and structured data.
Django-compatible (works with standard logging config).

Usage:
    from core.logging import get_logger

    logger = get_logger(__name__)

    # Simple message
    logger.info("Order created")

    # With structured context
    logger.info(
        "order_synced",
        order_id=123,
        order_number="BLU-2026-0042",
        duration_ms=250
    )

    # With exception
    try:
        sync_order()
    except SyncError as e:
        logger.error(
            "sync_failed",
            exc_info=True,
            order_id=order.id,
            order_number=order.order_number
        )
"""

import logging
from typing import Any


class StructuredLogger:
    """
    Wrapper around standard Python logger that adds structured context.

    Compatible with Django's logging configuration.
    Uses 'extra' dict for structured data (Sentry/ELK friendly).
    """

    def __init__(self, logger: logging.Logger):
        self._logger = logger

    def _log(self, level: int, msg: str, exc_info: bool = False, **context: Any) -> None:
        """Log with structured context."""
        # Filter out None values from context
        clean_context = {k: v for k, v in context.items() if v is not None}

        # Use 'extra' dict for structured data
        self._logger.log(level, msg, exc_info=exc_info, extra=clean_context)

    def debug(self, msg: str, exc_info: bool = False, **context: Any) -> None:
        """Log debug message with context."""
        self._log(logging.DEBUG, msg, exc_info, **context)

    def info(self, msg: str, exc_info: bool = False, **context: Any) -> None:
        """Log info message with context."""
        self._log(logging.INFO, msg, exc_info, **context)

    def warning(self, msg: str, exc_info: bool = False, **context: Any) -> None:
        """Log warning message with context."""
        self._log(logging.WARNING, msg, exc_info, **context)

    def error(self, msg: str, exc_info: bool = True, **context: Any) -> None:
        """Log error message with context (exc_info=True by default)."""
        self._log(logging.ERROR, msg, exc_info, **context)

    def exception(self, msg: str, **context: Any) -> None:
        """Log exception with traceback (alias for error with exc_info=True)."""
        self._log(logging.ERROR, msg, exc_info=True, **context)

    def critical(self, msg: str, exc_info: bool = True, **context: Any) -> None:
        """Log critical message with context (exc_info=True by default)."""
        self._log(logging.CRITICAL, msg, exc_info, **context)


def get_logger(name: str) -> StructuredLogger:
    """
    Get a structured logger for the given module.

    Args:
        name: Module name (typically __name__)

    Returns:
        StructuredLogger instance

    Example:
        logger = get_logger(__name__)
        logger.info("order_created", order_id=123, customer_id=456)
    """
    return StructuredLogger(logging.getLogger(name))


# Convenience function for exception logging
def log_exception(
    logger: StructuredLogger, message: str, exception: Exception, **context: Any
) -> None:
    """
    Log an exception with full context.

    Args:
        logger: StructuredLogger instance
        message: Human-readable error message
        exception: The caught exception
        **context: Additional structured context

    Example:
        try:
            process_order()
        except ServiceError as e:
            log_exception(
                logger,
                "process_failed",
                e,
                order_id=order.id
            )
    """
    # Merge exception details if it's a BakeryError
    from core.exceptions import BakeryError

    enriched_context = context.copy()
    if isinstance(exception, BakeryError):
        enriched_context.update(exception.details)

    # Add exception type
    enriched_context["exception_type"] = type(exception).__name__
    enriched_context["exception_message"] = str(exception)

    logger.error(message, exc_info=True, **enriched_context)
