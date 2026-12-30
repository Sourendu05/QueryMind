"""Which cases are being worked on right now, and which one a person asked to stop.

shortcut: known only to this one process; save it in the database if the API ever runs as
several. A case started with `python -m app.agents` runs elsewhere and cannot be stopped here.
"""

import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar


class Stopped(Exception):
    """A person asked to stop this investigation."""


class _Run:
    def __init__(self):
        self.holders = 0      # work on a case can be started inside other work on it
        self.stop = threading.Event()
        self.can_stop = False  # only an investigation without a result can be stopped


_lock = threading.Lock()
_runs: dict[str, _Run] = {}
# The case this thread works on, so that code deep inside can ask without being told.
_current: ContextVar[str | None] = ContextVar("current_case", default=None)


def begin(case_id: str, can_stop: bool = False) -> None:
    with _lock:
        run = _runs.setdefault(case_id, _Run())
        run.holders += 1
        run.can_stop = run.can_stop or can_stop


def end(case_id: str) -> None:
    with _lock:
        run = _runs[case_id]
        run.holders -= 1
        if not run.holders:
            del _runs[case_id]


@contextmanager
def working(case_id: str, can_stop: bool = False):
    begin(case_id, can_stop)
    token = _current.set(case_id)
    try:
        yield
    finally:
        _current.reset(token)
        end(case_id)


def all_cases() -> list[str]:
    with _lock:
        return sorted(_runs)


def is_working(case_id: str) -> bool:
    return case_id in _runs


def is_stopping(case_id: str) -> bool:
    run = _runs.get(case_id)
    return run is not None and run.stop.is_set()


# --- stopping -------------------------------------------------------------------

def ask_to_stop(case_id: str) -> bool:
    """False when it is too late: nothing runs, or the result is already there."""
    with _lock:
        run = _runs.get(case_id)
        if run is None or not run.can_stop:
            return False
        run.stop.set()
        return True


def decide(case_id: str) -> bool:
    """End the time in which a person can stop. Returns True if someone did.

    One lock for both, so a stopped case can never go on to a fix.
    """
    with _lock:
        run = _runs.get(case_id)
        if run is None:
            return False
        run.can_stop = False
        return run.stop.is_set()


def check() -> None:
    """Raise Stopped if the case of this thread should stop."""
    case_id = _current.get()
    if case_id and is_stopping(case_id):
        raise Stopped


def current_case() -> str | None:
    """The case this thread works on."""
    return _current.get()


def pause(seconds: float) -> None:
    """Sleep, but wake up when a person stops the case."""
    run = _runs.get(_current.get())
    if run is None:
        time.sleep(seconds)
    elif run.stop.wait(seconds):
        raise Stopped
