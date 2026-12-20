"""In-memory session store for valuation results."""

from __future__ import annotations

import uuid
from threading import BoundedSemaphore, RLock
from time import monotonic
from dataclasses import dataclass, field

from fastapi import HTTPException

from engine.data_dictionary import CompanyValuationInput
from engine.orchestrator import ValuationReport
from engine.source_tracker import SourceTracker
from data_sources.damodaran_store import DamodaranStore


@dataclass
class Session:
    id: str
    inputs: CompanyValuationInput
    report: ValuationReport
    reference_store: DamodaranStore
    source_tracker: SourceTracker | None = None
    unresolved_fields: list[dict] = field(default_factory=list)
    valuation_proxy: dict | None = None
    database_origin: bool = False
    last_access: float = field(default_factory=monotonic)


_sessions: dict[str, Session] = {}
MAX_SESSIONS = 128
SESSION_IDLE_SECONDS = 3600
_lock = RLock()
_reserved = 0
_calculations = BoundedSemaphore(4)


def _expire_sessions() -> None:
    cutoff = monotonic() - SESSION_IDLE_SECONDS
    for sid in [sid for sid, session in _sessions.items() if session.last_access <= cutoff]:
        del _sessions[sid]


def calculation_slot():
    """Bound concurrent public calculations without queuing more work."""
    if not _calculations.acquire(blocking=False):
        raise HTTPException(status_code=503, detail='Calculation capacity reached; retry later')
    try:
        yield
    finally:
        _calculations.release()


def new_session_slot():
    """Reserve capacity before fetching inputs or running a new valuation."""
    global _reserved
    with _lock:
        _expire_sessions()
        if len(_sessions) + _reserved >= MAX_SESSIONS:
            raise HTTPException(status_code=503, detail='Session capacity reached; delete a session or retry after expiry')
        _reserved += 1
    try:
        yield
    finally:
        with _lock:
            _reserved -= 1


def create_session(
    inputs: CompanyValuationInput,
    report: ValuationReport,
    source_tracker: SourceTracker | None = None,
    unresolved_fields: list[dict] | None = None,
    *, reference_store: DamodaranStore,
) -> Session:
    sid = uuid.uuid4().hex[:12]
    session = Session(
        id=sid,
        inputs=inputs,
        report=report,
        reference_store=reference_store,
        source_tracker=source_tracker or SourceTracker(),
        unresolved_fields=unresolved_fields or [],
    )
    with _lock:
        _expire_sessions()
        if len(_sessions) >= MAX_SESSIONS:
            raise HTTPException(status_code=503, detail='Session capacity reached; delete a session or retry after expiry')
        _sessions[sid] = session
    return session


def get_session(sid: str) -> Session | None:
    with _lock:
        _expire_sessions()
        session = _sessions.get(sid)
        if session is not None:
            session.last_access = monotonic()
        return session


def delete_session(sid: str) -> bool:
    with _lock:
        _expire_sessions()
        return _sessions.pop(sid, None) is not None


def list_sessions() -> list[str]:
    with _lock:
        _expire_sessions()
        return list(_sessions.keys())
