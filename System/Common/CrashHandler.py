from __future__ import annotations

import os
import sys
import random
import threading
import traceback

from loguru import logger

from System.Common    import Utils
from System.Interface import Windows

is_processing_exception = False

def handle_exception(
        exception_type:      type[BaseException],
        exception_value:     BaseException,
        exception_traceback: object
    ) -> None:

    global is_processing_exception

    if is_processing_exception:
        return

    is_processing_exception = True

    try:
        if issubclass(exception_type, KeyboardInterrupt):
            sys.__excepthook__(exception_type, exception_value, exception_traceback)
            os._exit(0)

        logger.opt(
            exception = (
                exception_type,
                exception_value,
                exception_traceback
            )
        ).critical("Fatal crash: Uncaught exception in main thread")

        error_message = "".join(
            traceback.format_exception(
                exception_type,
                exception_value,
                exception_traceback
            )
        )

        title = (
            f"Fatal Error: {exception_value}"
            if random.random() > 0.005
            else "0x000000DEAD"
        )

        Windows.ErrorWindow(
            title,
            error_message,
            "OH WELL",
            True
        ).exec()

    except Exception as failure:
        logger.critical(f"Critical failure in error handler: {failure}")

    finally:
        is_processing_exception = False

def handle_thread_exception(arguments: threading.ExceptHookArgs) -> None:
    logger.opt(
        exception = (
            arguments.exc_type,
            arguments.exc_value,
            arguments.exc_traceback
        )
    ).critical(f"Fatal crash in background thread '{arguments.thread.name}'")

def install_crash_handlers() -> None:
    sys.excepthook       = handle_exception
    threading.excepthook = handle_thread_exception

    Utils.setup_exe_logging()