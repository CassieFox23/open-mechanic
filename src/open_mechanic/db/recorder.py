"""Record CLI session events into the SQLite database."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from open_mechanic.db.models import (
    DiagnosisResult,
    DiagnosticSession,
    DTCRecord,
    SensorReading,
    get_session,
)
from open_mechanic.db.models import VehicleProfile as VehicleRow
from open_mechanic.local_store import VehicleProfile


class SessionDatabase:
    """Writes one diagnostic session, its readings, fault codes and diagnoses to SQLite.

    Recording is skipped when there is no vehicle profile. A database failure
    switches recording off for the rest of the session and keeps the error text
    for :meth:`pop_error`, so a read-only scan is never interrupted.

    Args:
        engine: The SQLAlchemy engine returned by :func:`~open_mechanic.db.models.init_db`.
        profile: The local vehicle profile, or ``None`` to record nothing.
        port: The serial port used for the session.
        protocol: The OBD protocol name, if known.
    """

    def __init__(
        self,
        engine: Engine,
        profile: VehicleProfile | None,
        port: str,
        protocol: str | None,
    ) -> None:
        self._engine = engine
        self._session_id: int | None = None
        self._error: str | None = None
        if profile is None:
            return
        try:
            self._session_id = self._start(profile, port, protocol)
        except (SQLAlchemyError, OSError) as exc:
            self._disable(exc)

    def pop_error(self) -> str | None:
        """Return the pending database error text once, then clear it."""
        error = self._error
        self._error = None
        return error

    def record(self, event: str, payload: dict[str, Any]) -> None:
        """Store the rows for a JSONL event; events without a table are ignored."""
        session_id = self._session_id
        if session_id is None:
            return
        try:
            with get_session(self._engine) as session:
                if event == "sensor_snapshot":
                    _add_snapshot_readings(session, session_id, payload)
                elif event == "dtcs":
                    _add_dtcs(session, session_id, payload.get("codes", []))
                elif event == "health_snapshot":
                    _add_health_rows(session, session_id, payload.get("sensors", []))
                    _add_dtcs(session, session_id, payload.get("dtcs", []))
                elif event == "diagnosis":
                    _add_diagnosis(session, session_id, payload)
        except (SQLAlchemyError, OSError) as exc:
            self._disable(exc)

    def close(self) -> None:
        """Mark the session as ended and stop recording."""
        session_id = self._session_id
        if session_id is None:
            return
        try:
            with get_session(self._engine) as session:
                row = session.get(DiagnosticSession, session_id)
                if row is not None:
                    row.ended_at = _utc_now()
        except (SQLAlchemyError, OSError) as exc:
            self._disable(exc)
        self._session_id = None

    def _start(self, profile: VehicleProfile, port: str, protocol: str | None) -> int:
        with get_session(self._engine) as session:
            vehicle_id = session.scalars(
                select(VehicleRow.id)
                .where(
                    VehicleRow.year == profile.year,
                    VehicleRow.make == profile.make,
                    VehicleRow.model == profile.model,
                    VehicleRow.mileage == profile.mileage,
                    VehicleRow.vin.is_(None),
                )
                .order_by(VehicleRow.id)
                .limit(1)
            ).first()
            if vehicle_id is None:
                vehicle = VehicleRow(
                    year=profile.year,
                    make=profile.make,
                    model=profile.model,
                    mileage=profile.mileage,
                    vin=None,
                )
                session.add(vehicle)
                session.flush()
                vehicle_id = vehicle.id
            diagnostic = DiagnosticSession(
                vehicle_id=vehicle_id,
                port_used=port,
                protocol=protocol,
                ended_at=None,
            )
            session.add(diagnostic)
            session.flush()
            diagnostic_id = diagnostic.id
        return diagnostic_id

    def _disable(self, exc: Exception) -> None:
        self._session_id = None
        self._error = f"{type(exc).__name__}: {exc}"


def _utc_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _add_snapshot_readings(session: Session, session_id: int, payload: dict[str, Any]) -> None:
    for name, reading in payload.items():
        if reading.get("supported"):
            session.add(
                SensorReading(
                    session_id=session_id,
                    sensor_name=name,
                    value=str(reading.get("value")),
                    unit=reading.get("unit"),
                )
            )


def _add_health_rows(session: Session, session_id: int, rows: list[dict[str, Any]]) -> None:
    for row in rows:
        if row.get("status") == "ok":
            session.add(
                SensorReading(
                    session_id=session_id,
                    sensor_name=str(row.get("name")),
                    value=str(row.get("value")),
                    unit=row.get("unit") or None,
                )
            )


def _add_diagnosis(session: Session, session_id: int, payload: dict[str, Any]) -> None:
    session.add(
        DiagnosisResult(
            session_id=session_id,
            severity=str(payload.get("severity")),
            summary=str(payload.get("summary")),
            raw_json=json.dumps(payload, sort_keys=True, default=str),
            disclaimer=str(payload.get("disclaimer")),
        )
    )


def _add_dtcs(session: Session, session_id: int, codes: list[dict[str, Any]]) -> None:
    for code in codes:
        session.add(
            DTCRecord(
                session_id=session_id,
                code=str(code.get("code")),
                description=code.get("description"),
                status=str(code.get("status")),
                severity=code.get("severity"),
                category=code.get("category"),
            )
        )
