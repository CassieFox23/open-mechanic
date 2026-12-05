from __future__ import annotations

import json
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine

from open_mechanic.db import recorder
from open_mechanic.db.models import (
    Base,
    DiagnosisResult,
    DiagnosticSession,
    DTCRecord,
    SensorReading,
    get_session,
    init_db,
)
from open_mechanic.db.models import VehicleProfile as VehicleRow
from open_mechanic.db.recorder import SessionDatabase
from open_mechanic.local_store import VehicleProfile


@pytest.fixture
def engine(tmp_path: Path) -> Generator[Engine, None, None]:
    db_engine = init_db(str(tmp_path / "sessions.db"))
    yield db_engine
    db_engine.dispose()


def _profile(mileage: int | None = 85000) -> VehicleProfile:
    return VehicleProfile(year=2018, make="Ford", model="F-150", mileage=mileage)


def _database(engine: Engine, profile: VehicleProfile | None = None) -> SessionDatabase:
    return SessionDatabase(engine, profile or _profile(), "/dev/ttyUSB0", "ISO 15765-4 CAN")


def _rows(engine: Engine, model: type[Any]) -> list[Any]:
    with get_session(engine) as session:
        rows = list(session.query(model).order_by(model.id))
        session.expunge_all()
    return rows


def _snapshot() -> dict[str, Any]:
    return {
        "RPM": {
            "value": "750",
            "unit": "rpm",
            "supported": True,
            "timestamp": "2026-05-22T01:02:03",
        },
        "SPEED": {
            "value": "N/A",
            "unit": None,
            "supported": False,
            "timestamp": "2026-05-22T01:02:03",
        },
        "COOLANT_TEMP": {
            "value": "88",
            "unit": None,
            "supported": True,
            "timestamp": "2026-05-22T01:02:03",
        },
    }


def _failing_session(db_engine: Engine) -> object:
    raise OSError("disk full")


def _dtc(code: str = "P0420") -> dict[str, str]:
    return {
        "code": code,
        "description": "Catalyst system efficiency below threshold",
        "status": "confirmed",
        "severity": "warning",
        "category": "emissions",
    }


def test_no_profile_records_nothing(engine: Engine) -> None:
    database = SessionDatabase(engine, None, "/dev/ttyUSB0", None)

    database.record("sensor_snapshot", _snapshot())
    database.record("dtcs", {"codes": [_dtc()]})
    database.close()

    assert database.pop_error() is None
    for model in (VehicleRow, DiagnosticSession, SensorReading, DTCRecord):
        assert _rows(engine, model) == []


def test_start_inserts_vehicle_and_session_and_close_sets_ended_at(engine: Engine) -> None:
    database = _database(engine)

    vehicles = _rows(engine, VehicleRow)
    sessions = _rows(engine, DiagnosticSession)
    assert [(v.year, v.make, v.model, v.mileage, v.vin) for v in vehicles] == [
        (2018, "Ford", "F-150", 85000, None)
    ]
    assert len(sessions) == 1
    assert sessions[0].vehicle_id == vehicles[0].id
    assert sessions[0].port_used == "/dev/ttyUSB0"
    assert sessions[0].protocol == "ISO 15765-4 CAN"
    assert sessions[0].started_at is not None
    assert sessions[0].ended_at is None

    database.close()

    assert _rows(engine, DiagnosticSession)[0].ended_at is not None
    assert database.pop_error() is None


def test_close_stops_recording_and_is_repeatable(engine: Engine) -> None:
    database = _database(engine)
    database.close()
    ended_at = _rows(engine, DiagnosticSession)[0].ended_at

    database.record("dtcs", {"codes": [_dtc()]})
    database.close()

    assert _rows(engine, DTCRecord) == []
    assert _rows(engine, DiagnosticSession)[0].ended_at == ended_at


def test_existing_vehicle_is_reused(engine: Engine) -> None:
    first = _database(engine)
    second = _database(engine)
    first.close()
    second.close()

    vehicles = _rows(engine, VehicleRow)
    sessions = _rows(engine, DiagnosticSession)
    assert len(vehicles) == 1
    assert [s.vehicle_id for s in sessions] == [vehicles[0].id, vehicles[0].id]


def test_unknown_mileage_vehicle_is_reused(engine: Engine) -> None:
    _database(engine, _profile(None)).close()
    _database(engine, _profile(None)).close()

    vehicles = _rows(engine, VehicleRow)
    assert len(vehicles) == 1
    assert vehicles[0].mileage is None
    assert len(_rows(engine, DiagnosticSession)) == 2


def test_different_mileage_or_vin_inserts_new_vehicle(engine: Engine) -> None:
    with get_session(engine) as session:
        session.add(VehicleRow(year=2018, make="Ford", model="F-150", mileage=85000, vin="VIN123"))

    _database(engine).close()
    _database(engine, _profile(90000)).close()

    vehicles = _rows(engine, VehicleRow)
    assert [(v.mileage, v.vin) for v in vehicles] == [
        (85000, "VIN123"),
        (85000, None),
        (90000, None),
    ]


def test_sensor_snapshot_records_supported_sensors_as_strings(engine: Engine) -> None:
    database = _database(engine)

    database.record("sensor_snapshot", _snapshot())

    readings = _rows(engine, SensorReading)
    session_id = _rows(engine, DiagnosticSession)[0].id
    assert [(r.sensor_name, r.value, r.unit) for r in readings] == [
        ("RPM", "750", "rpm"),
        ("COOLANT_TEMP", "88", None),
    ]
    assert {r.session_id for r in readings} == {session_id}
    assert readings[0].timestamp is not None


def test_dtcs_event_records_each_code(engine: Engine) -> None:
    database = _database(engine)

    database.record("dtcs", {"codes": [_dtc("P0420"), _dtc("P0300")]})

    records = _rows(engine, DTCRecord)
    assert [(r.code, r.status, r.severity, r.category) for r in records] == [
        ("P0420", "confirmed", "warning", "emissions"),
        ("P0300", "confirmed", "warning", "emissions"),
    ]
    assert records[0].description == "Catalyst system efficiency below threshold"


def test_dtcs_event_with_no_codes_records_nothing(engine: Engine) -> None:
    database = _database(engine)

    database.record("dtcs", {"codes": []})

    assert _rows(engine, DTCRecord) == []
    assert database.pop_error() is None


def test_health_snapshot_records_ok_sensors_and_dtcs(engine: Engine) -> None:
    database = _database(engine)

    database.record(
        "health_snapshot",
        {
            "sensors": [
                {
                    "name": "RPM",
                    "label": "Engine RPM",
                    "value": "750",
                    "unit": "rpm",
                    "status": "ok",
                },
                {
                    "name": "SPEED",
                    "label": "Vehicle Speed",
                    "value": "0",
                    "unit": "",
                    "status": "ok",
                },
                {
                    "name": "MAF",
                    "label": "Mass Air Flow",
                    "value": "N/A",
                    "unit": "",
                    "status": "unsupported",
                },
                {
                    "name": "ENGINE_LOAD",
                    "label": "Engine Load",
                    "value": "N/A",
                    "unit": "",
                    "status": "no data",
                },
            ],
            "dtcs": [_dtc()],
            "readiness": [
                {"source": "STATUS", "monitor": "MIL", "available": True, "complete": True}
            ],
        },
    )

    readings = _rows(engine, SensorReading)
    assert [(r.sensor_name, r.value, r.unit) for r in readings] == [
        ("RPM", "750", "rpm"),
        ("SPEED", "0", None),
    ]
    assert [r.code for r in _rows(engine, DTCRecord)] == ["P0420"]


@pytest.mark.parametrize(
    "event",
    ["session_started", "connection", "readiness", "freeze_frame", "unknown"],
)
def test_other_events_are_ignored(engine: Engine, event: str) -> None:
    database = _database(engine)

    database.record(event, {"rows": [{"name": "RPM", "status": "ok"}], "codes": [_dtc()]})

    assert _rows(engine, SensorReading) == []
    assert _rows(engine, DTCRecord) == []
    assert database.pop_error() is None


def test_start_failure_disables_recording_and_keeps_error(engine: Engine) -> None:
    Base.metadata.drop_all(engine)

    database = _database(engine)

    error = database.pop_error()
    assert error is not None
    assert "OperationalError" in error
    assert database.pop_error() is None
    database.record("dtcs", {"codes": [_dtc()]})
    database.close()
    assert database.pop_error() is None


def test_record_failure_disables_recording_for_the_rest_of_the_session(engine: Engine) -> None:
    database = _database(engine)
    Base.metadata.drop_all(engine)

    database.record("dtcs", {"codes": [_dtc()]})

    error = database.pop_error()
    assert error is not None
    assert "OperationalError" in error
    assert database.pop_error() is None

    Base.metadata.create_all(engine)
    database.record("dtcs", {"codes": [_dtc()]})
    database.close()
    assert database.pop_error() is None
    assert _rows(engine, DTCRecord) == []


def test_close_failure_keeps_error(engine: Engine) -> None:
    database = _database(engine)
    Base.metadata.drop_all(engine)

    database.close()

    error = database.pop_error()
    assert error is not None
    assert "OperationalError" in error


def test_os_error_is_handled_like_a_database_error(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = _database(engine)

    monkeypatch.setattr(recorder, "get_session", _failing_session)
    database.record("dtcs", {"codes": [_dtc()]})

    assert database.pop_error() == "OSError: disk full"
    database.record("dtcs", {"codes": [_dtc()]})
    assert database.pop_error() is None


def test_start_os_error_disables_recording(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(recorder, "get_session", _failing_session)

    database = _database(engine)

    assert database.pop_error() == "OSError: disk full"


def test_diagnosis_event_records_one_result_with_raw_json(engine: Engine) -> None:
    database = _database(engine)
    payload = {
        "severity": "critical",
        "summary": "Catalyst efficiency is low",
        "likely_causes": ["Failing catalytic converter"],
        "estimated_cost_usd": {"low": 100, "high": 1500},
        "disclaimer": "Informational only.",
        "timestamp": "2026-05-22T01:02:03",
    }

    database.record("diagnosis", payload)

    results = _rows(engine, DiagnosisResult)
    assert len(results) == 1
    assert results[0].session_id == _rows(engine, DiagnosticSession)[0].id
    assert (results[0].severity, results[0].summary) == (
        "critical",
        "Catalyst efficiency is low",
    )
    assert results[0].disclaimer == "Informational only."
    assert json.loads(results[0].raw_json) == payload
    assert results[0].timestamp is not None
    assert database.pop_error() is None
