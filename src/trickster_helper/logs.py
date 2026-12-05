"""Application logging for bug reports.

``helper.log`` (rotating text log) records start-up, user actions, every
status message, stops and crashes. ``status.json`` is the latest engine
snapshot. JSONL files keep structured loot / death traces. Everything lives in
:data:`trickster_helper.paths.LOG_DIR`.
"""

import json
import logging
import platform
import sys
import threading
from logging.handlers import RotatingFileHandler

from trickster_helper import __version__
from trickster_helper.paths import FROZEN, LOG_DIR

log = logging.getLogger("trickster_helper")
log.addHandler(logging.NullHandler())  # silent until setup() adds the file handler
JSONL_LIMIT = 5_000_000


def setup(name="helper"):
    """Attach a rotating file handler (2 MB x 5) and log uncaught exceptions."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = LOG_DIR / f"{name}.log"
    if not any(getattr(h, "baseFilename", None) == str(path) for h in log.handlers):
        handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=5, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s [%(threadName)s] %(message)s"))
        log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.info(
        "==== %s %s 시작 (python %s, %s, exe=%s)",
        name,
        __version__,
        platform.python_version(),
        platform.platform(),
        FROZEN,
    )

    def excepthook(kind, value, tb):
        log.critical("처리되지 않은 예외", exc_info=(kind, value, tb))
        sys.__excepthook__(kind, value, tb)

    def thread_excepthook(args):
        log.critical(
            "스레드 %s 예외",
            args.thread.name if args.thread else "?",
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = excepthook
    threading.excepthook = thread_excepthook
    return path


def write_status(path, report):
    """Replace the status snapshot; never let a full disk stop the engine."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    except OSError as exc:
        log.warning("상태 파일 기록 실패: %s", exc)


def append_jsonl(name, entry, limit=JSONL_LIMIT):
    """Append one JSON line to ``LOG_DIR/name``, keeping one rotated backup."""
    path = LOG_DIR / name
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > limit:
            path.replace(path.with_suffix(path.suffix + ".1"))
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except OSError as exc:
        log.warning("%s 기록 실패: %s", name, exc)
