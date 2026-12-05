from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from open_mechanic.local_store import (
    PROFILE_PATH,
    SESSIONS_DIR,
    SessionLog,
    VehicleProfile,
    ensure_local_dirs,
    load_vehicle_profile,
    save_vehicle_profile,
)


def test_vehicle_profile_label_omits_empty_parts() -> None:
    profile = VehicleProfile(year=2018, make=" Ford ", model=" F-150 ", mileage=85000)

    assert profile.label == "2018 Ford F-150"


def test_load_vehicle_profile_returns_none_for_missing_or_invalid_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    assert load_vehicle_profile() is None

    ensure_local_dirs()
    PROFILE_PATH.write_text("{", encoding="utf-8")
    assert load_vehicle_profile() is None

    PROFILE_PATH.write_text(json.dumps([]), encoding="utf-8")
    assert load_vehicle_profile() is None

    PROFILE_PATH.write_text(
        json.dumps({"year": "2018", "make": "Ford", "model": "F-150"}), encoding="utf-8"
    )
    assert load_vehicle_profile() is None

    PROFILE_PATH.write_text(
        json.dumps({"year": 2018, "make": "Ford", "model": "F-150", "mileage": "bad"}),
        encoding="utf-8",
    )
    assert load_vehicle_profile() == VehicleProfile(2018, "Ford", "F-150", None)


def test_save_and_load_vehicle_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    profile = VehicleProfile(year=2018, make="Ford", model="F-150", mileage=85000)

    save_vehicle_profile(profile)

    assert load_vehicle_profile() == profile


def test_session_log_writes_json_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    profile = VehicleProfile(year=2018, make="Ford", model="F-150")

    log = SessionLog("health snapshot", profile)
    log.write("event", {"ok": True})

    rows = [json.loads(line) for line in log.path.read_text(encoding="utf-8").splitlines()]
    assert log.path.parent == SESSIONS_DIR
    assert log.path.name.endswith("-health-snapshot.jsonl")
    assert rows[0]["event"] == "session_started"
    assert rows[0]["payload"]["vehicle"]["model"] == "F-150"
    assert rows[1]["event"] == "event"
    assert rows[1]["payload"] == {"ok": True}


class _FakeRecorder:
    def __init__(self, errors: list[str | None] | None = None) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.closed = False
        self._errors = errors or []

    def record(self, event: str, payload: dict[str, Any]) -> None:
        self.events.append((event, payload))

    def close(self) -> None:
        self.closed = True

    def pop_error(self) -> str | None:
        return self._errors.pop(0) if self._errors else None


def _read_rows(log: SessionLog) -> list[dict[str, Any]]:
    return [json.loads(line) for line in log.path.read_text(encoding="utf-8").splitlines()]


def test_session_log_forwards_events_to_recorder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    profile = VehicleProfile(year=2018, make="Ford", model="F-150")
    recorder = _FakeRecorder()

    log = SessionLog("dtcs", profile, recorder)
    log.write("dtcs", {"codes": []})

    assert [event for event, _ in recorder.events] == ["session_started", "dtcs"]
    assert recorder.events[1][1] == {"codes": []}
    assert [row["event"] for row in _read_rows(log)] == ["session_started", "dtcs"]


def test_session_log_writes_database_error_once_without_forwarding_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    recorder = _FakeRecorder([None, "OperationalError: no such table"])

    log = SessionLog("dtcs", None, recorder)
    log.write("dtcs", {"codes": []})
    log.write("after", {})

    rows = _read_rows(log)
    assert [row["event"] for row in rows] == [
        "session_started",
        "dtcs",
        "database_error",
        "after",
    ]
    assert rows[2]["payload"] == {"error": "OperationalError: no such table"}
    assert [event for event, _ in recorder.events] == ["session_started", "dtcs", "after"]


def test_session_log_reports_error_from_recorder_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    recorder = _FakeRecorder(["OSError: read-only"])

    log = SessionLog("dtcs", None, recorder)

    rows = _read_rows(log)
    assert [row["event"] for row in rows] == ["session_started", "database_error"]
    assert rows[1]["payload"] == {"error": "OSError: read-only"}


def test_session_log_close_closes_recorder_and_reports_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    recorder = _FakeRecorder([None, "OperationalError: locked"])
    log = SessionLog("dtcs", None, recorder)

    log.close()

    assert recorder.closed is True
    rows = _read_rows(log)
    assert [row["event"] for row in rows] == ["session_started", "database_error"]
    assert rows[1]["payload"] == {"error": "OperationalError: locked"}


def test_session_log_close_without_recorder_is_a_no_op(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    log = SessionLog("dtcs", None)

    log.close()

    assert [row["event"] for row in _read_rows(log)] == ["session_started"]
