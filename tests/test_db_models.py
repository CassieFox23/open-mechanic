from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine

from open_mechanic.db.models import VehicleProfile, get_session, init_db


@pytest.fixture
def make_engine() -> Iterator[Callable[[Path], Engine]]:
    engines: list[Engine] = []

    def _make(db_path: Path) -> Engine:
        engine = init_db(str(db_path))
        engines.append(engine)
        return engine

    yield _make
    for engine in engines:
        engine.dispose()


def test_init_db_creates_parent_directory_and_tables(
    tmp_path: Path, make_engine: Callable[[Path], Engine]
) -> None:
    db_path = tmp_path / "nested" / "sessions.db"

    engine = make_engine(db_path)

    assert db_path.exists()
    with engine.connect() as connection:
        table_names = engine.dialect.get_table_names(connection)
    assert sorted(table_names) == sorted(
        [
            "diagnostic_sessions",
            "diagnosis_results",
            "dtc_records",
            "sensor_readings",
            "vehicle_profiles",
        ]
    )


def test_get_session_commits_on_success(
    tmp_path: Path, make_engine: Callable[[Path], Engine]
) -> None:
    engine = make_engine(tmp_path / "sessions.db")

    with get_session(engine) as session:
        session.add(VehicleProfile(year=2018, make="Ford", model="F-150", mileage=85000, vin=None))

    with get_session(engine) as session:
        profile = session.query(VehicleProfile).one()
        assert profile.created_at.tzinfo is None


def test_get_session_rolls_back_on_error(
    tmp_path: Path, make_engine: Callable[[Path], Engine]
) -> None:
    engine = make_engine(tmp_path / "sessions.db")

    with pytest.raises(RuntimeError), get_session(engine) as session:
        session.add(VehicleProfile(year=2018, make="Ford", model="F-150", mileage=85000, vin=None))
        raise RuntimeError("boom")

    with get_session(engine) as session:
        assert session.query(VehicleProfile).count() == 0


def test_vehicle_profile_allows_unknown_mileage(tmp_path: Path) -> None:
    engine = init_db(str(tmp_path / "sessions.db"))
    try:
        with get_session(engine) as session:
            session.add(
                VehicleProfile(year=2018, make="Ford", model="F-150", mileage=None, vin=None)
            )

        with get_session(engine) as session:
            assert session.query(VehicleProfile).one().mileage is None
    finally:
        engine.dispose()
